"""Registry dei task in background (docs/channels/VOICE_DESIGN.md, punto 4): l'agente sa a che punto sono i lavori che ha
preso in carico, in qualunque conversazione siano nati.

- `background_tasks` (sola lettura): i task attivi e quelli finiti nelle ultime 24 ore, con i passi fatti e quello in corso;
  con `task_id` anche tutti i passi e il risultato.
- `background_task_note`, `background_task_stop`: una nota per un task che lavora, e l'annullamento. Chiedono la conferma come
  ogni modifica, e un task non li può usare su un altro task.

Ogni riga porta l'etichetta del suo task (`sensitivity`, `untrusted`): `flows.result_tag` tiene la più alta. Di un task con dati
segreti il testo non esce da qui. `TasksReadRegistry` ("tasks_read") ha il solo tool di lettura: sta nella modalità `ask`.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.memory import chat_modes, thread_store
from app.registry.base import BaseToolRegistry
from app.registry.search_security import GUARD_CLOSE, GUARD_OPEN, escape_guard_delimiters
from app.security import flows
from app.tasks import gate, store
from app.tasks.manager import NOTE_MAX_LENGTH, TaskCommandError, get_manager

STATUS, NOTE, STOP = "background_tasks", "background_task_note", "background_task_stop"
RECENT = timedelta(hours=24)
RECENT_IN_CALL = timedelta(hours=1)
PROMPT_HEADER = ("### I tuoi lavori in background, com'è la situazione adesso (per dire a che punto sono basta questo, senza strumenti; "
                 "gli id servono solo agli strumenti):")
MAX_TASKS = 10
REQUEST_CHARS = 300
RESULT_CHARS = 2000
LAST_STEPS = 3
SECRET_TEXT = "(contiene dati segreti: si vede solo nella pagina del task)"

STATUS_TEXT = {
    store.SUBMITTED: "in coda: non è ancora partito",
    store.WORKING: "al lavoro",
    store.PAUSED: "in pausa",
    store.INPUT_REQUIRED: "fermo: aspetta che l'utente approvi o rifiuti un'azione dalla scheda nella conversazione",
    store.COMPLETED: "finito",
    store.FAILED: "fallito",
    store.CANCELED: "annullato",
    store.REJECTED: "rifiutato",
}
COMMAND_ERRORS = {"task_finished": "Il task è già finito."}


def _minutes_since(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    return max(0, round((datetime.now(timezone.utc) - datetime.fromisoformat(value)).total_seconds() / 60))


def _short(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _result(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Il messaggio con il risultato di un task finito, com'è nella conversazione."""
    message_id = task.get("result_message_id")
    if not message_id:
        return None
    return next((m for m in thread_store.get_thread_messages(task["thread_id"]) if m["id"] == message_id), None)


def _row(task: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    # Un task senza etichetta (creato fuori da un turno) vale `private`, come un fatto senza etichetta
    tag = flows.Tag.from_dict(task["tag"]) if task.get("tag") else flows.tag_of(flows.Label.PRIVATE, "task")
    summary = store.summary(task)
    active = task["status"] in store.ACTIVE
    status = "si sta fermando" if active and task["cancel_requested"] else STATUS_TEXT.get(task["status"], task["status"])
    row: Dict[str, Any] = {
        "task_id": task["task_id"],
        "this_conversation": task["thread_id"] == chat_modes.current_conversation(),
        "status": status,
        "steps_done": summary["steps_done"],
        "created_minutes_ago": _minutes_since(task["created_at"]),
    }
    if active:
        row["working_for_minutes"] = _minutes_since(task["started_at"])
    else:
        row["finished_minutes_ago"] = _minutes_since(task["finished_at"])
    if task.get("executor"):
        row.update(executor=task["executor"], repo=task["repo"])
    result = _result(task) if detail else None
    if result is not None:
        tag = flows.join(tag, flows.Tag.from_dict(result.get("sensitivity")))
    if tag.label >= flows.Label.SECRET:
        row["request"] = SECRET_TEXT
        tag = flows.tag_of(flows.Label.PRIVATE, "task", tag.untrusted)
    else:
        done = store.steps(store.events(task["task_id"]))["done"]
        row["request"] = _short(task["request"], NOTE_MAX_LENGTH if detail else REQUEST_CHARS)
        row["steps" if detail else "last_steps"] = done if detail else done[-LAST_STEPS:]
        if active:
            row["current_step"] = summary["current_step"]
        if task["status_reason"]:
            row["reason"] = _short(task["status_reason"], REQUEST_CHARS)
        if result is not None:
            row["result"] = _short(result["content"], RESULT_CHARS)
    row.update(sensitivity=tag.label.key, untrusted=tag.untrusted)
    return row


def state_for_prompt(destination: Optional[flows.Destination] = None) -> Tuple[str, flows.Tag]:
    """I lavori attivi e quelli finiti da poco, già pronti nel contesto di una chiamata: chiamare il tool costa un passo in più, e
    al telefono si aspetta in silenzio. `destination`: chi legge il prompt, se non può ricevere tutto."""
    lines, tags = [], []
    for task in _recent(RECENT_IN_CALL)[:MAX_TASKS]:
        row = _row(task)
        tag = flows.tag_of(row["sensitivity"], "task", row["untrusted"])
        if destination is not None and not flows.can_flow(tag, destination).allowed:
            continue
        tags.append(tag)
        now = f", ora: {row['current_step']}" if row.get("current_step") else ""
        since = f"da {row['working_for_minutes']} minuti" if row.get("working_for_minutes") is not None else (
            f"{row['finished_minutes_ago']} minuti fa" if row.get("finished_minutes_ago") is not None else "")
        line = f"- «{row['request']}» ({row['task_id']}): {row['status']} {since}, passi fatti: {row['steps_done']}{now}"
        lines.append(f"{GUARD_OPEN}\n{escape_guard_delimiters(line)}\n{GUARD_CLOSE}" if tag.untrusted else line)
    return "\n".join([PROMPT_HEADER, *(lines or ["Nessuno."])]), flows.join(*tags)


def _recent(within: timedelta) -> List[Dict[str, Any]]:
    """I task attivi e quelli finiti da meno di `within`: prima gli attivi; dentro ogni gruppo i più recenti."""
    since = (datetime.now(timezone.utc) - within).isoformat()
    own = gate.task_id_var.get()  # dentro un task: gli altri, non sé stesso
    tasks = [t for t in store.list_tasks("all") if t["task_id"] != own
             and (t["status"] in store.ACTIVE or (t["finished_at"] or "") >= since) and chat_modes.visible(t["thread_id"])]
    return sorted(tasks, key=lambda t: t["status"] not in store.ACTIVE)


class TasksRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "tasks"

    def get_tools(self) -> List[Dict[str, Any]]:
        task_id = {"type": "string", "description": f"L'id del task, come lo dà `{STATUS}` (tsk_...)."}
        return [{
            "name": STATUS,
            "description": "I lavori che l'assistente sta facendo in background, o ha finito nelle ultime 24 ore, in tutte le "
                           "conversazioni: stato, passi fatti, passo in corso, da quanto. È lo strumento per «a che punto è?», "
                           "«hai finito?», «cosa stai facendo?». Con `task_id` dà anche tutti i passi e il risultato. Non "
                           "riguarda i task di Proxmox né le automazioni. Nella risposta di' in breve cosa è fatto e cosa manca: "
                           "id, `sensitivity` e `untrusted` sono dati interni, non riportarli.",
            "parameters": {"type": "object", "properties": {"task_id": {**task_id, "description":
                           task_id["description"] + " Facoltativo: senza, l'elenco."}}},
        }, {
            "name": NOTE,
            "description": "Aggiunge una nota dell'utente a un lavoro in background non ancora finito (una correzione, un dettaglio): "
                           "chi lo esegue la legge al prossimo passo. Solo se l'utente lo chiede.",
            "parameters": {"type": "object", "properties": {
                "task_id": task_id,
                "text": {"type": "string", "description": f"La nota, da 1 a {NOTE_MAX_LENGTH} caratteri."}},
                "required": ["task_id", "text"]},
        }, {
            "name": STOP,
            "description": "Annulla un lavoro in background: si ferma al prossimo passo e non riparte. Quello che ha già fatto resta. "
                           "Solo se l'utente lo chiede.",
            "parameters": {"type": "object", "properties": {"task_id": task_id}, "required": ["task_id"]},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name not in [t["name"] for t in self.get_tools()]:
            return {"error": f"Tool '{tool_name}' non gestito dal registry {self.name}"}
        task_id = str(args.get("task_id") or "").strip()
        if tool_name == STATUS and not task_id:
            return self._list()
        task = store.get(task_id) if task_id else None
        # Un lavoro che da qui non si vede (chat isolata o pulita) è come se non ci fosse
        if task is None or not chat_modes.visible(task["thread_id"]):
            return {"error": f"Nessun task con id '{task_id}': gli id li dà `{STATUS}` senza argomenti."}
        if tool_name == STATUS:
            return {"tasks": [_row(task, detail=True)]}
        if gate.task_id_var.get():
            return {"error": "Un lavoro in background non può cambiare né fermare un altro lavoro."}
        try:
            if tool_name == NOTE:
                text = str(args.get("text") or "").strip()
                if not text or len(text) > NOTE_MAX_LENGTH:
                    return {"error": f"La nota vuole da 1 a {NOTE_MAX_LENGTH} caratteri."}
                get_manager().add_note(task_id, text, source="agent", tag=flows.current_call_tag())
            else:
                get_manager().cancel(task_id)
        except TaskCommandError as e:
            return {"error": COMMAND_ERRORS.get(e.code, e.code)}
        return {"tasks": [_row(store.get(task_id))]}

    @staticmethod
    def _list() -> Dict[str, Any]:
        tasks = _recent(RECENT)
        answer: Dict[str, Any] = {"tasks": [_row(t) for t in tasks[:MAX_TASKS]]}
        if not tasks:
            answer["note"] = "Nessun lavoro in background attivo, e nessuno finito nelle ultime 24 ore."
        elif len(tasks) > MAX_TASKS:
            answer["note"] = f"Altri {len(tasks) - MAX_TASKS} non mostrati."
        return answer


class TasksReadRegistry(TasksRegistry):
    @property
    def name(self) -> str:
        return "tasks_read"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [t for t in super().get_tools() if t["name"] == STATUS]
