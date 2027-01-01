"""Scheduler, lavoratori e comandi dei task del nostro loop (docs/tasks/T1_CONTRACT.md).

- **Nascita.** Il nodo `delegate` del grafo chiama `create_task`: il task è `submitted` nel database. Parte con
  `schedule`, che il turno che lo ha creato chiama dopo aver salvato la risposta fissa, così il risultato arriva sempre
  dopo di lei nella conversazione.
- **Quanti alla volta.** Uno sul provider locale (quello di ripiego), fino a `tasks.cloud_parallel` sugli altri. Gli
  altri restano `submitted` e partono in ordine di creazione. Un task in attesa di un'approvazione non occupa il posto.
- **Dove gira.** Lo stesso grafo, con la modalità già decisa e la decisione del router riusata, sulla chiave
  `task:<id>` (checkpointer e `StreamSession`); cronologia e memoria dalla conversazione di partenza
  (`context_thread_id`). Le chiamate al provider locale hanno la classe "task" del semaforo (app.tasks.gate).
- **Fine.** Il risultato è un messaggio dell'agente nella conversazione di partenza, con `task_id`; un'approvazione
  porta il task a `input_required` con la scheda nella conversazione, e la risoluzione lo riprende qui
  (`resume_from_approval`). Un task nato da un canale manda lì la notifica (`ChannelHub.notify`).
- **Comandi.** Pausa (solo per un task che lavora: 409 `not_working` negli altri stati) e ripresa con la sessione del task; l'annullamento è cooperativo: `cancel_requested`, stop della
  sessione, e lo stato `canceled` lo scrive il lavoratore quando si ferma davvero (subito, se il task non gira).
- **Note** (T2_CONTRACT, punto 1). `add_note` salva l'evento `note` e il messaggio "Nota per il task: ..." nella
  conversazione, e alza il tag del task come un messaggio dell'utente. Chi esegue la legge dal registro
  (`store.take_notes`): l'agent loop prima del passo successivo (anche dopo una pausa o un'approvazione), un piano la
  registra come non applicata, un task ancora in coda la trova in fondo alla richiesta quando parte. Una nota arrivata
  dopo l'ultimo passo finisce in fondo al risultato. Una nota che non può arrivare a un esecutore esterno (livello dei
  dati sopra quello della CLI, runner che non risponde) lo dice a chi l'ha scritta (`note_notice`).
- **Tornare indietro** (T3_CONTRACT, punto 2). `revert` su un task finito con effetti reversibili: un lavoratore esegue
  le inverse dall'ultima alla prima, attraverso il registry (guardrail, controllo delle uscite, audit) con il task
  marcato `Annulla: <richiesta>`. Un'inversa che chiederebbe una conferma non si esegue (la richiesta si chiude, ISS-43)
  e l'effetto resta da sistemare a mano; un oggetto già sparito conta come annullato. Ogni effetto scrive un evento
  `revert`; l'esito è un messaggio nella conversazione di partenza (e la notifica al canale, se il task è nato lì).
- **Task esterni** (T5A_CONTRACT). Un task con `executor` (una CLI del runner, `app.executors.clis`) lo esegue il runner: un lavoratore
  diverso (app.tasks.external) che non chiama modelli, con i suoi posti nello scheduler (`executors.max_parallel_total` e
  `max_parallel_per_cli`). Non si mette in pausa (409 `not_pausable`); le note e l'annullamento vanno al job.
- **Progetti** (T4B_CONTRACT). Un task nato nella conversazione di un progetto ne prende lo slug (`project`); un task che è
  un lavoro del piano (`project_item`) avvisa `app.projects.execution` quando chiude (`_finished`): il lavoro diventa
  `done`, `failed` o `canceled` e il piano va avanti.
- **Riavvio.** `recover`: i task che giravano diventano `failed` (un task esterno con il suo job riprende a seguirlo),
  quelli in attesa di un'approvazione ancora valida e con il suo checkpoint restano (se la approvi, ripartono dal
  checkpoint come un turno di chat: `resume_from_approval`), i `submitted` ripartono; poi i progetti `running`
  riprendono il loro piano.
- **Scadenza dell'approvazione.** Un'approvazione dura un'ora (`approvals.APPROVAL_TTL_SECONDS`). Un task che la
  aspetta non ha nessuno che clicchi: `watch_expiry` (un thread, ogni `EXPIRY_CHECK_SECONDS`) e `recover` guardano la
  scadenza, e alla scadenza il task passa a `failed` con "approvazione scaduta", come uno finito (messaggio nella
  conversazione, notifica al canale, progetto avvisato).
"""
import contextvars
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.agent import tool_catalog, turn_checkpoints
from app.agent.llm_calls import (
    channel_style_var,
    rich_answer_var,
    stream_queue,
    stream_reasoning_phase_count,
    turn_instruction_var,
)
from app.agent.stream_session import StreamSession, create_session, current_session_var, get_session, remove_session
from app.channels.base import VOICE
from app.core import runtime_settings
from app.devices import origin
from app.llm import gpu_reservation, providers
from app.memory import thread_store
from app.observability.turns import observe_turn
from app.projects import execution as project_execution
from app.projects import store as projects_store
from app.security import flows
from app.tasks import external, gate, store
from app.tasks.external import ExternalWorker
from app.tasks.store import CANCELED, COMPLETED, FAILED, FINISHED, INPUT_REQUIRED, PAUSED, SUBMITTED, WORKING
from app.ui import surfaces

logger = logging.getLogger("tasks")

KEY_PREFIX = "task:"
FAILED_TEXT = "Il task non è andato a buon fine: {reason}"
CANCELED_TEXT = "Task annullato. Ciò che aveva già fatto resta: {steps}"
NO_STEPS = "nessun passo eseguito."
RESTART_REASON = "interrotto dal riavvio del servizio"
EXPIRED_REASON = "approvazione scaduta"
# Ogni quanto si controlla la scadenza delle approvazioni dei task in attesa
EXPIRY_CHECK_SECONDS = 30.0
NOTE_MESSAGE = "Nota per il task: {text}"
NOTE_IN_REQUEST = "Nota dell'utente: {text}"
NOTES_UNREAD = "Note arrivate dopo l'ultimo passo, non lette dal task:"
NOTE_MAX_LENGTH = 2000
REVERT_TASK = "Annulla: {request}"
REVERT_UNDONE = "Ho annullato quello che il task aveva fatto:"
REVERT_NOTHING = "nessuna modifica."
REVERT_MANUAL = "Da sistemare a mano:"
REVERT_NEEDS_CONFIRMATION = "Serve una conferma: va annullato a mano"
REVERT_WITHHELD = "Ho annullato le modifiche del task: l'esito è nell'app."
REVERTIBLE = (COMPLETED, FAILED, CANCELED)
# Un'inversa che non trova più l'oggetto: era già stato tolto, conta come annullata
_GONE = re.compile(r"not found|non trovat|does not exist|non esiste", re.IGNORECASE)


def task_key(task_id: str) -> str:
    """La chiave del task per il checkpointer di LangGraph e per la `StreamSession`."""
    return f"{KEY_PREFIX}{task_id}"


def is_task_key(key: Optional[str]) -> bool:
    return bool(key) and key.startswith(KEY_PREFIX)


class TaskCommandError(Exception):
    """Un comando che il task nel suo stato non accetta: 409 con `code` (`task_finished`, `not_paused`, ...)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class _Run:
    task_id: str
    session: StreamSession
    local: bool
    executor: Optional[str] = None  # la CLI di un task esterno: occupa un posto a parte (T5A_CONTRACT, 6.1)


@dataclass(frozen=True)
class _Resume:
    checkpoint: Dict[str, Any]
    request_id: str
    approved: bool


def _gone(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("status") == "not_found":
        return True
    error = result.get("error")
    # "Tool non trovato" è del registry, non dell'oggetto
    return bool(error) and not result.get("tool_not_found") and not result.get("blocked_by_guardrail") \
        and bool(_GONE.search(str(error)))


def revert_text(undone: List[str], manual: List[str]) -> str:
    """Il messaggio con l'esito del ritorno indietro: gli effetti annullati, poi quelli da sistemare a mano."""
    lines = [REVERT_UNDONE, *(f"- {s}" for s in undone)] if undone else [f"{REVERT_UNDONE} {REVERT_NOTHING}"]
    if manual:
        lines += ["", REVERT_MANUAL, *(f"- {s}" for s in manual)]
    return "\n".join(lines)


def _cancel_text(task_events: List[Dict[str, Any]]) -> str:
    done = store.steps(task_events)["done"]
    return CANCELED_TEXT.format(steps="\n" + "\n".join(f"- {s}" for s in done) if done else NO_STEPS)


# I campi di un passo salvati nel registro del task. Quelli oltre i primi cinque ci sono solo se il passo li ha: `note` è
# ciò che il modello ha scritto prima delle chiamate (ISS-64), `args_preview`, `result_preview` (accorciate e controllate
# come il riassunto, mai l'argomento o il risultato interi) e `duration_ms` servono alla pagina del task (W17);
# `images` è quante immagini ha restituito il tool
STEP_FIELDS = ("phase", "index", "tool", "summary", "ok")
STEP_OPTIONAL_FIELDS = ("note", "args_preview", "result_preview", "duration_ms", "images")


def _step_data(event: Dict[str, Any]) -> Dict[str, Any]:
    return {**{k: event.get(k) for k in STEP_FIELDS},
            **{k: event[k] for k in STEP_OPTIONAL_FIELDS if event.get(k) is not None and event.get(k) != ""}}


class TaskManager:
    def __init__(self) -> None:
        # Le decisioni dello scheduler e i comandi passano da qui: chi parte, chi si ferma, chi occupa un posto
        self._lock = threading.RLock()
        self._runs: Dict[str, _Run] = {}
        self._watch_stop = threading.Event()
        self._watcher: Optional[threading.Thread] = None

    # --- nascita e scheduling ------------------------------------------------------------------

    def create_task(self, thread_id: str, request: str, mode: str, options: Dict[str, Any],
                    tag: Optional[Dict[str, Any]], executor: Optional[str] = None,
                    repo: Optional[str] = None, project: Optional[str] = None,
                    project_item: Optional[str] = None, base_ref: Optional[str] = None,
                    publish: bool = False, model: Optional[str] = None) -> Dict[str, Any]:
        """Un task `submitted` con gli argomenti del turno (`options`: provider, modello, ricerca web, immagini,
        sicurezza, livello, canale e chat di partenza). Non parte finché qualcuno non chiama `schedule`.
        `executor` e `repo`: un task per un esecutore esterno (T5A_CONTRACT); `project`: il suo progetto (T4A_CONTRACT),
        che se manca è quello di cui `thread_id` è la conversazione (T4B_CONTRACT, punto 3); `project_item`: il lavoro del
        piano di cui è il task. `base_ref`, `publish`: il ramo di partenza di un lavoro esterno e l'autorizzazione a
        pubblicarlo (T7_1_CONTRACT, 3.3); `model`: il modello chiesto (T7_4_CONTRACT, 4.1)."""
        options = dict(options)
        channel, chat = options.pop("channel", None), options.pop("channel_chat", None)
        project = project or projects_store.slug_for_thread(thread_id)
        task = store.create(thread_id, request, mode, options, options.get("provider"), tag, channel, chat, executor, repo,
                            project, project_item, base_ref, publish, model)
        how = f"esecutore {executor} su {repo}" if executor else f"{mode}, provider {task['provider']}"
        logger.info(f"Task '{task['task_id']}' creato dal thread '{thread_id}' ({how})")
        return task

    def _is_local(self, task: Dict[str, Any]) -> bool:
        return (task["provider"] or providers.default_provider_name()) == providers.fallback_provider_name()

    def schedule(self) -> List[str]:
        """Fa partire i task `submitted` che hanno un posto, in ordine di creazione. Restituisce quelli partiti."""
        started = []
        with self._lock:
            local_busy = any(r.local for r in self._runs.values())
            cloud_busy = sum(1 for r in self._runs.values() if not r.local and not r.executor)
            cloud_limit = runtime_settings.get("tasks", "cloud_parallel")
            external_busy = [r.executor for r in self._runs.values() if r.executor]
            external_limits = runtime_settings.snapshot("executors")
            for task in store.by_status(SUBMITTED):
                if task["task_id"] in self._runs:
                    continue
                if task["executor"]:
                    # Un task esterno non occupa i posti del locale né del cloud: ha i suoi, totali e per CLI
                    if len(external_busy) >= external_limits.value("max_parallel_total") or \
                            external_busy.count(task["executor"]) >= external_limits.value("max_parallel_per_cli"):
                        continue
                    external_busy.append(task["executor"])
                    self._start(task, False)
                    started.append(task["task_id"])
                    continue
                local = self._is_local(task)
                if local:
                    if local_busy or gpu_reservation.postpones(task["provider"]):
                        continue
                    local_busy = True
                else:
                    if cloud_busy >= cloud_limit:
                        continue
                    cloud_busy += 1
                self._start(task, local)
                started.append(task["task_id"])
        return started

    def _start(self, task: Dict[str, Any], local: bool, resume: Optional[_Resume] = None) -> StreamSession:
        task_id = task["task_id"]
        key = task_key(task_id)
        sess = create_session(key, task=task["request"], mode=task["mode"])
        sess.pause_waits_forever = True
        sess.on_step = lambda event: store.add_event(task_id, "step", _step_data(event))
        self._runs[task_id] = _Run(task_id, sess, local, task["executor"])
        store.set_status(task_id, WORKING)
        sess.broadcast({"type": "status", "status": WORKING})
        # Un thread nuovo parte con un contesto vuoto: il lavoratore imposta il suo
        target, args = (self._work_external, (task, sess)) if task["executor"] else (self._work, (task, sess, resume))
        threading.Thread(target=target, args=args, name=f"task-{task_id}", daemon=True).start()
        how = (f"esterno, {task['executor']}" if task["executor"] else
               "ripresa dopo l'approvazione" if resume else "locale" if local else "cloud")
        logger.info(f"Task '{task_id}' avviato ({how})")
        return sess

    # --- il lavoratore -------------------------------------------------------------------------

    def _initial_state(self, task: Dict[str, Any]) -> Dict[str, Any]:
        options = task["options"]
        # Le note arrivate mentre il task era in coda si aggiungono alla richiesta, con la loro etichetta
        notes = store.take_notes(task["task_id"])
        request = "\n\n".join([task["request"], *(NOTE_IN_REQUEST.format(text=n["text"]) for n in notes)])
        tag = flows.join(task["tag"] or flows.PUBLIC_TAG.to_dict(), *(n.get("tag") for n in notes))
        state = {
            "task": request,
            "images": options.get("images"),
            "thread_id": task_key(task["task_id"]),
            "context_thread_id": task["thread_id"],
            "task_id": task["task_id"],
            "force_mode": task["mode"],
            "preset_route": options.get("route_decision") or {"mode": task["mode"]},
            "reasoning_effort": options.get("reasoning_effort"),
            "provider": task["provider"],
            "model": options.get("model"),
            "execute": bool(options.get("execute")),
            "web_search": options.get("web_search", "auto"),
            "web_prefetch_data": None,
            "web_prefetch_metadata": None,
            "memory_context": None,
            "mode": "",
            "plan": {},
            "tool_result": None,
            "final_response": "",
            "incognito": False,
            "security_mode": options.get("security_mode") or "auto",
            "tag": tag.to_dict(),
        }
        if task["origin_channel"]:
            state["channel"] = task["origin_channel"]
        state["device"] = options.get("device")
        return state

    def _resumed_state(self, task: Dict[str, Any], resume: _Resume) -> Dict[str, Any]:
        from app.agent.nodes.respond import respond_node
        from app.agent.turn_resume import meta_of, resume_checkpoint

        meta = meta_of(resume.checkpoint)
        result = resume_checkpoint(resume.checkpoint, resume.request_id, resume.approved)
        state = {"task": meta.get("task", task["request"]), "thread_id": task_key(task["task_id"]),
                 "context_thread_id": task["thread_id"], "task_id": task["task_id"], "mode": meta.get("mode") or task["mode"],
                 "provider": task["provider"], "model": meta.get("model"), "incognito": False,
                 "security_mode": meta.get("security_mode", "auto"), **result}
        state.update(respond_node(state))
        return state

    def _work(self, task: Dict[str, Any], sess: StreamSession, resume: Optional[_Resume]) -> None:
        from app.api import agent_runner

        task_id, key = task["task_id"], task_key(task["task_id"])
        stream_queue.set(sess)
        stream_reasoning_phase_count.set(0)
        current_session_var.set(sess)
        channel_style_var.set(task["options"].get("style_hint") or None)
        origin.device_var.set(task["options"].get("device"))
        origin.channel_var.set(task["origin_channel"])
        surfaces.surface_var.set(surfaces.surface_of(task["origin_channel"], task["options"].get("device")))
        rich_answer_var.set(task["origin_channel"] in (None, VOICE))  # solo la Web UI disegna i blocchi `chart` e `mermaid`
        turn_instruction_var.set(project_execution.thread_instruction(task["thread_id"]))
        providers.turn_provider_var.set(task["provider"])
        gate.task_id_var.set(task_id)
        try:
            try:
                with observe_turn(key, "task", stopped=sess.is_stopped) as turn:
                    turn.mode = task["mode"]
                    if resume is not None:
                        state = self._resumed_state(task, resume)
                    else:
                        state = agent_runner.get_app_graph().invoke(self._initial_state(task),
                                                                    config={"configurable": {"thread_id": key}})
                self._conclude(task_id, state, sess)
            except Exception as e:
                logger.error(f"Task '{task_id}' non riuscito: {e}", exc_info=True)
                self._end_with_error(task_id, str(e), sess)
        finally:
            sess.put(None)
            if get_session(key) is sess:
                remove_session(key)
            with self._lock:
                self._runs.pop(task_id, None)
            self.schedule()

    def _work_external(self, task: Dict[str, Any], sess: StreamSession) -> None:
        """Il lavoratore di un task esterno (app.tasks.external): non chiama nessun modello."""
        task_id, key = task["task_id"], task_key(task["task_id"])
        try:
            ExternalWorker(self).run(task, sess)
        finally:
            sess.put(None)
            if get_session(key) is sess:
                remove_session(key)
            with self._lock:
                self._runs.pop(task_id, None)
            self.schedule()

    def _response(self, task: Dict[str, Any], state: Dict[str, Any], sess: StreamSession) -> Dict[str, Any]:
        from app.api import agent_runner

        options = task["options"]
        resp = agent_runner._chat_response(state, task["thread_id"], task["mode"], task["provider"], options.get("model"),
                                           options.get("security_mode") or "auto", sess).model_dump()
        resp["task_id"] = task["task_id"]
        return resp

    def _conclude(self, task_id: str, state: Dict[str, Any], sess: StreamSession) -> None:
        task = store.get(task_id)
        if task is None:  # la conversazione è stata eliminata intanto
            return
        if task["cancel_requested"] or sess.is_stopped():
            self._end_canceled(task, sess)
            return
        resp = self._response(task, state, sess)
        if state.get("approval_required"):
            message_id = self._save_message(task, resp)
            store.add_event(task_id, "approval", {"request_id": state.get("request_id"), "message_id": message_id,
                                                  "approval_prompt": state.get("approval_prompt"),
                                                  "expires_at": state.get("expires_at")})
            store.set_status(task_id, INPUT_REQUIRED, tag=resp.get("sensitivity"))
            self._announce(task_id, sess, INPUT_REQUIRED, resp)
            self._ask_approval(task, state.get("request_id"), resp.get("sensitivity"))
            return
        self._append_unread_notes(task_id, resp)
        message_id = self._save_message(task, resp)
        store.set_status(task_id, COMPLETED, tag=resp.get("sensitivity"), result_message_id=message_id)
        self._share_plan(task, state)
        self._announce(task_id, sess, COMPLETED, resp)
        self._notify(task, resp.get("response") or "", resp.get("sensitivity"))
        self._finished(task_id)

    def _append_unread_notes(self, task_id: str, resp: Dict[str, Any]) -> None:
        """Le note arrivate quando il task non aveva più passi da fare: in fondo al risultato, che ne prende l'etichetta."""
        notes = store.take_notes(task_id, applied=False)
        if not notes:
            return
        lines = "\n".join(f"- {n['text']}" for n in notes)
        resp["response"] = f"{resp.get('response') or ''}\n\n{NOTES_UNREAD}\n{lines}".strip()
        resp["sensitivity"] = flows.join(resp.get("sensitivity"), *(n.get("tag") for n in notes)).to_dict()

    def _end_with_error(self, task_id: str, reason: str, sess: Optional[StreamSession]) -> None:
        task = store.get(task_id)
        if task is None:
            return
        if task["cancel_requested"] or (sess is not None and sess.is_stopped()):
            self._end_canceled(task, sess)
            return
        text = FAILED_TEXT.format(reason=reason)
        resp = {"response": text, "error": True, "mode": task["mode"], "task_id": task_id, "sensitivity": task["tag"]}
        message_id = self._save_message(task, resp)
        store.set_status(task_id, FAILED, reason=reason, result_message_id=message_id)
        self._announce(task_id, sess, FAILED, resp)
        self._notify(task, text, task["tag"])
        self._finished(task_id)

    def _end_canceled(self, task: Dict[str, Any], sess: Optional[StreamSession]) -> None:
        text = _cancel_text(store.events(task["task_id"]))
        # I passi elencati vengono dagli argomenti dei tool: il messaggio porta l'etichetta del task
        resp = {"response": text, "mode": task["mode"], "task_id": task["task_id"], "sensitivity": task["tag"]}
        message_id = self._save_message(task, resp)
        store.set_status(task["task_id"], CANCELED, reason="annullato dall'utente", result_message_id=message_id)
        self._announce(task["task_id"], sess, CANCELED, resp)
        self._notify(task, text, task["tag"])
        self._finished(task["task_id"])

    def _finished(self, task_id: str, after_report: bool = False) -> None:
        """Il task è finito: se è un lavoro del piano di un progetto, il progetto lo sa (T4B_CONTRACT, punto 4). Un errore
        lì finisce nel log: non cambia l'esito del task. Un task esterno con il lavoratore ancora in corso avvisa dopo aver
        scritto il suo `report.md` nel progetto (`after_report`): i lavori che partono dopo lo trovano."""
        task = store.get(task_id)
        if task is None or not task.get("project_item") or task["status"] not in FINISHED:
            return
        if task["executor"] and not after_report and task_id in self._runs:
            return
        try:
            project_execution.task_finished(task)
        except Exception as e:
            logger.error(f"Task '{task_id}': il progetto '{task.get('project')}' non è stato avvisato: {e}", exc_info=True)

    def _save_message(self, task: Dict[str, Any], resp: Dict[str, Any]) -> str:
        """Il messaggio dell'agente nella conversazione di partenza. L'id porta il task: due messaggi salvati nello stesso
        millisecondo (la risposta fissa e un task velocissimo) non si sovrascrivono."""
        return thread_store.save_assistant_message(task["thread_id"], resp,
                                                   ast_msg_id=f"msg_{int(time.time() * 1000)}_{task['task_id']}")

    def _announce(self, task_id: str, sess: Optional[StreamSession], status: str, resp: Dict[str, Any]) -> None:
        if sess is None:
            return
        sess.broadcast({"type": "status", "status": status})
        sess.put({"type": "final", "response": resp, "task": self.summary(task_id)})

    def _share_plan(self, task: Dict[str, Any], state: Dict[str, Any]) -> None:
        """Un piano steso dal task si esegue dalla conversazione ("Esegui il piano"): il piano strutturato va nello stato
        del thread di partenza, dove il turno che lo esegue lo cerca."""
        plan_structure = state.get("plan_structure")
        if task["mode"] != "plan" or not plan_structure:
            return
        from app.api import agent_runner
        try:
            agent_runner.get_app_graph().update_state({"configurable": {"thread_id": task["thread_id"]}},
                                                      {"plan_structure": plan_structure, "plan": state.get("plan") or {}},
                                                      as_node="respond")
        except Exception as e:
            logger.warning(f"Piano del task '{task['task_id']}' non copiato nella conversazione: {e}")

    def _notify(self, task: Dict[str, Any], text: str, tag: Optional[Dict[str, Any]], withheld: Optional[str] = None) -> None:
        """Il task nato da un canale manda lì l'esito, con il controllo della risposta di un turno (`withheld`: l'avviso
        se il livello del canale non lo lascia passare)."""
        # A un dispositivo (`voice` con una chat) non si scrive: il risultato è nella conversazione, e una chiamata lo dice
        if not task["origin_channel"] or not task["origin_chat"] or task["origin_channel"] == VOICE:
            return
        from app.channels.hub import get_hub
        try:
            get_hub().notify(task["origin_channel"], task["origin_chat"], text, tag, thread_id=task["thread_id"],
                             task_id=task["task_id"], request=task.get("request"),
                             **({"withheld": withheld} if withheld else {}))
        except Exception as e:
            logger.error(f"Notifica del task '{task['task_id']}' al canale '{task['origin_channel']}' non riuscita: {e}")

    def _ask_approval(self, task: Dict[str, Any], request_id: Optional[str], tag: Optional[Dict[str, Any]]) -> None:
        """Il task nato da un canale chiede lì l'approvazione, con i pulsanti (C2); l'anteprima passa il controllo con
        l'etichetta del task in quel momento."""
        if not task["origin_channel"] or not task["origin_chat"] or not request_id:
            return
        if task["origin_channel"] == VOICE:  # chiesta a un dispositivo: la conferma va al telefono
            from app.devices import phone
            phone.ask(request_id, tag, task["thread_id"], task_id=task["task_id"], request=task.get("request"))
            return
        from app.channels.hub import get_hub
        try:
            get_hub().ask_approval(task["origin_channel"], task["origin_chat"], request_id, tag,
                                   thread_id=task["thread_id"], task_id=task["task_id"], request=task.get("request"))
        except Exception as e:
            logger.error(f"Approvazione del task '{task['task_id']}' al canale '{task['origin_channel']}' non inviata: {e}")

    # --- approvazioni ------------------------------------------------------------------------------

    def waiting_on(self, task_id: str) -> bool:
        task = store.get(task_id)
        return bool(task) and task["status"] == INPUT_REQUIRED and task_id not in self._runs

    def resume_from_approval(self, checkpoint: Dict[str, Any], request_id: str, approved: bool) -> Dict[str, Any]:
        """La decisione su un'approvazione chiesta dal task: lo riprende nel suo lavoratore, con la sua sessione.
        Parte subito, anche se un altro task occupa il posto: le chiamate passano comunque una alla volta dal semaforo."""
        from app.agent.turn_resume import meta_of

        task_id = meta_of(checkpoint)["task_id"]
        with self._lock:
            task = store.get(task_id)
            if task is None or not self.waiting_on(task_id):
                raise TaskCommandError("task_not_waiting")
            turn_checkpoints.delete(request_id)
            store.add_event(task_id, "approval", {"request_id": request_id, "decision": "approved" if approved else "denied"})
            self._start(task, self._is_local(task), _Resume(checkpoint, request_id, approved))
        return self.summary(task_id)

    def fail_waiting(self, task_id: str, reason: str = EXPIRED_REASON) -> None:
        """Il task aspettava un'approvazione che non arriverà più (scaduta): `failed`, con il motivo. La richiesta si
        chiude e il suo checkpoint si toglie."""
        with self._lock:
            if not self.waiting_on(task_id):
                return
            request_id = self._pending_request(task_id)
            if request_id:
                turn_checkpoints.delete(request_id)
                store.add_event(task_id, "approval", {"request_id": request_id, "decision": "expired"})
            self._end_with_error(task_id, reason, None)

    def expire_waiting(self) -> List[str]:
        """I task `input_required` la cui approvazione è scaduta, e che non hanno un lavoratore, passano a `failed`
        (decisione del 6/12/2026: nessun task resta in attesa oltre la scadenza). Restituisce quelli chiusi."""
        from app.security import approvals

        expired = []
        for task in store.by_status(INPUT_REQUIRED):
            task_id = task["task_id"]
            request_id = self._pending_request(task_id)
            if request_id and task_id not in self._runs and approvals.expire_if_past_deadline(request_id):
                self.fail_waiting(task_id)
                expired.append(task_id)
        return expired

    def watch_expiry(self, interval: float = EXPIRY_CHECK_SECONDS) -> None:
        """Avvia il controllo periodico della scadenza (un thread, una volta sola)."""
        with self._lock:
            if self._watcher is not None and self._watcher.is_alive():
                return
            self._watch_stop.clear()
            self._watcher = threading.Thread(target=self._watch, args=(interval,), name="task-expiry", daemon=True)
            self._watcher.start()

    def stop_watching(self) -> None:
        self._watch_stop.set()
        watcher = self._watcher
        if watcher is not None:
            watcher.join(timeout=5)

    def _watch(self, interval: float) -> None:
        while not self._watch_stop.wait(interval):
            try:
                self.expire_waiting()
                # Un task rimandato per un gioco riparte da qui: la fine della partita non avvisa nessuno
                self.schedule()
            except Exception as e:
                logger.error(f"Controllo della scadenza delle approvazioni dei task non riuscito: {e}", exc_info=True)
            try:
                from app.automations.runner import AutomationRunner
                AutomationRunner().expire_waiting()
            except Exception as e:
                logger.error(f"Controllo della scadenza delle approvazioni delle run non riuscito: {e}", exc_info=True)

    def _pending_request(self, task_id: str) -> Optional[str]:
        """La richiesta di approvazione che il task aspetta (l'ultima chiesta)."""
        for event in reversed(store.events(task_id)):
            if event["type"] == "approval" and event["data"].get("request_id") and "decision" not in event["data"]:
                return event["data"]["request_id"]
        return None

    # --- comandi -------------------------------------------------------------------------------------

    def summary(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = store.get(task_id)
        return store.summary(task) if task else None

    def _active(self, task_id: str) -> Dict[str, Any]:
        task = store.get(task_id)
        if task is None:
            raise LookupError(task_id)
        if task["status"] in FINISHED:
            raise TaskCommandError("task_finished")
        return task

    def pause(self, task_id: str) -> Dict[str, Any]:
        """Pausa del task che lavora: si ferma al prossimo passo e aspetta la ripresa. 409 `not_pausable` per un task
        esterno, `not_working` se non sta lavorando (in coda, in attesa di un'approvazione, già in pausa, in
        annullamento): niente cambia e la risposta non finge un successo."""
        with self._lock:
            task = self._active(task_id)
            if task["executor"]:
                raise TaskCommandError("not_pausable")  # il job gira sul runner: non si mette in pausa
            run = self._runs.get(task_id)
            if task["status"] != WORKING or run is None or task["cancel_requested"]:
                raise TaskCommandError("not_working")
            run.session.pause()
            store.set_status(task_id, PAUSED)
        return self.summary(task_id)

    def resume(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            task = self._active(task_id)
            if task["status"] != PAUSED:
                raise TaskCommandError("not_paused")
            run = self._runs.get(task_id)
            if run is not None:
                run.session.resume()
            store.set_status(task_id, WORKING)
        return self.summary(task_id)

    def cancel(self, task_id: str) -> Dict[str, Any]:
        """Annullamento cooperativo. Un task che gira si ferma al prossimo punto di controllo e il lavoratore scrive
        `canceled`; uno in coda o in attesa di un'approvazione non ha un lavoratore, e lo diventa subito."""
        from app.security import approvals

        job_id = None
        with self._lock:
            task = self._active(task_id)
            store.update(task_id, cancel_requested=True)
            run = self._runs.get(task_id)
            if run is not None:
                run.session.stop()
                logger.info(f"Task '{task_id}': annullamento chiesto, il lavoratore si ferma al prossimo passo")
                job_id = task["job_id"] if task["executor"] else None
            else:
                if task["status"] == INPUT_REQUIRED:
                    request_id = self._pending_request(task_id)
                    if request_id:
                        # La richiesta non vale più: chi la approva dopo riceve "già risolta" e il task non riparte
                        approvals.resolve_approval(request_id, action="deny", resolved_by="task_canceled")
                        turn_checkpoints.delete(request_id)
                        store.add_event(task_id, "approval", {"request_id": request_id, "decision": "canceled"})
                self._end_canceled(store.get(task_id), None)
        if job_id:
            # Un task esterno col job già sul runner: lo annulla anche lì (il lavoratore lo rifà se il job non c'era ancora)
            external.cancel_job(task_id, job_id)
        return self.summary(task_id)

    def add_note(self, task_id: str, text: str, source: str = "web", tag: Optional[flows.Tag] = None) -> Dict[str, Any]:
        """Una nota per il task attivo (T2_CONTRACT, punto 1): passa dagli stessi controlli di un messaggio dell'utente,
        alza il tag del task e compare nella conversazione. Chi esegue la legge dal registro (`store.take_notes`).
        `tag`: l'etichetta di chi l'ha scritta, se non è l'utente ma il modello in un turno (`background_task_note`)."""
        from app.api import agent_runner

        text = (text or "").strip()
        if not text or len(text) > NOTE_MAX_LENGTH:
            raise ValueError("La nota vuole da 1 a 2000 caratteri.")
        with self._lock:
            task = self._active(task_id)
            # L'etichetta di un messaggio dell'utente: il livello della conversazione e i rilevatori
            note_tag = flows.join(agent_runner._input_tag(task["thread_id"], text, None, None, False), tag)
            note_id = store.add_event(task_id, "note", {"text": text, "source": source, "label": note_tag.label.key,
                                                        "tag": note_tag.to_dict()})
            store.update(task_id, tag=flows.join(task["tag"], note_tag).to_dict())
            thread_store.save_user_message(task["thread_id"], NOTE_MESSAGE.format(text=text),
                                           user_msg_id=f"user_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
                                           sensitivity=note_tag.label.key, task_id=task_id)
            job_id = task["job_id"] if task["executor"] else None
        logger.info(f"Task '{task_id}': nota aggiunta ({source})")
        not_sent: Dict[int, str] = {}
        if job_id:
            # Un task esterno col job già sul runner: la nota va subito al job (prima del job resta nel registro ed entra
            # nel brief)
            not_sent = external.forward_notes(task_id, job_id)
        # `note_notice`: la nota è salvata ma non è arrivata all'esecutore, e il motivo (T-4); None se è andata
        return {**self.summary(task_id), "note_notice": not_sent.get(note_id)}

    # --- tornare indietro -----------------------------------------------------------------------------

    def revert(self, task_id: str) -> Dict[str, Any]:
        """Il ritorno indietro di un task finito: parte in background e restituisce subito il `TaskSummary`. 409
        `task_active` se il task non è finito, `already_reverted` se è già partito, `nothing_to_revert` senza effetti
        reversibili."""
        with self._lock:
            self.revert_check(task_id)
            if not store.claim_revert(task_id):
                raise TaskCommandError("already_reverted")
        # Un contesto vuoto: il lavoratore non è il task (le inverse non sono effetti) né il turno di chi chiama
        worker = threading.Thread(target=contextvars.Context().run, args=(self._revert_work, task_id),
                                  name=f"task-revert-{task_id}", daemon=True)
        worker.start()
        logger.info(f"Task '{task_id}': ritorno indietro avviato")
        return self.summary(task_id)

    def revert_check(self, task_id: str) -> List[Dict[str, Any]]:
        """Gli effetti che il ritorno indietro annullerebbe; `TaskCommandError` con il codice se non si può."""
        task = store.get(task_id)
        if task is None:
            raise LookupError(task_id)
        if task["status"] not in FINISHED:
            raise TaskCommandError("task_active")
        if task["reverted_at"]:
            raise TaskCommandError("already_reverted")
        pending = store.pending_reversible(store.events(task_id)) if task["status"] in REVERTIBLE else []
        if not pending:
            raise TaskCommandError("nothing_to_revert")
        return pending

    def _revert_work(self, task_id: str) -> None:
        task = store.get(task_id)
        if task is None:
            return
        undone: List[str] = []
        manual: List[str] = []
        try:
            for effect in reversed(store.effects(store.events(task_id))):
                if effect["undone"]:
                    continue
                data = effect["data"]
                inverse = data.get("inverse")
                result: Any = None
                if data.get("reversible") and inverse:
                    ok, error, result = self._run_inverse(task, inverse)
                else:
                    ok, error = False, data.get("note") or tool_catalog.MANUAL_NOTE
                store.add_event(task_id, "revert", {"tool": (inverse or {}).get("tool") or data.get("tool"), "ok": ok,
                                                    "error": error, "effect": effect["id"]})
                summary = data.get("summary") or data.get("tool") or ""
                if ok and (inverse or {}).get("tool") == store.DELETE_BRANCH_TOOL:
                    summary = self._with_remote(task_id, summary, result, manual)
                if ok:
                    undone.append(summary)
                else:
                    manual.append(summary if error == tool_catalog.MANUAL_NOTE else f"{summary} ({error})")
        except Exception as e:
            logger.error(f"Ritorno indietro del task '{task_id}' interrotto: {e}", exc_info=True)
            manual.append(f"ritorno indietro interrotto ({e})")
        text = revert_text(undone, manual)
        # Gli effetti elencati vengono dagli argomenti dei tool: il messaggio porta l'etichetta del task
        resp = {"response": text, "mode": task["mode"], "task_id": task_id, "sensitivity": task["tag"]}
        thread_store.save_assistant_message(task["thread_id"], resp,
                                            ast_msg_id=f"msg_{int(time.time() * 1000)}_{task_id}_revert")
        self._notify(task, text, task["tag"], withheld=REVERT_WITHHELD)
        store.add_event(task_id, "revert_done", {"undone": len(undone), "manual": len(manual)})
        logger.info(f"Task '{task_id}': ritorno indietro finito ({len(undone)} annullati, {len(manual)} a mano)")

    @staticmethod
    def _with_remote(task_id: str, summary: str, result: Any, manual: List[str]) -> str:
        """Il ramo di un task esterno che l'utente aveva pubblicato (T5B_CONTRACT, punto 2): il messaggio del ritorno
        indietro dice che si è eliminato anche quello sul remoto; se non si è eliminato, va tolto a mano."""
        published = (store.external(store.get(task_id) or {}, store.events(task_id)) or {}).get("published")
        if not published:
            return summary
        remote = published.get("remote") or "origin"
        remote_deleted = result.get("remote_deleted") if isinstance(result, dict) else None
        if remote_deleted is True:
            return f"{summary}, anche il ramo pubblicato su {remote}"
        if remote_deleted is False:
            manual.append(f"{summary}: il ramo pubblicato su {remote} non si è eliminato "
                          f"({result.get('remote_error') or 'errore sconosciuto'}), va eliminato a mano")
        else:  # il ramo locale non c'era più (404): il runner non ha toccato il remoto
            manual.append(f"{summary}: il ramo pubblicato su {remote}, se c'è ancora, va eliminato a mano")
        return summary

    def _run_inverse(self, task: Dict[str, Any], inverse: Dict[str, Any]) -> tuple:
        """(annullato, errore, risultato del tool) di un'inversa eseguita dal registry come compensazione, con la sicurezza del task."""
        from app.agent.mode_policy import get_mode_policy
        from app.registry.manager import get_registry_manager
        from app.security import approvals

        try:
            result = get_registry_manager().execute_tool(
                inverse["tool"], inverse.get("args") or {}, get_mode_policy("act").allowed_registries,
                # L'utente ha chiesto il ritorno indietro e l'ha confermato vedendo le modifiche: vale come conferma delle
                # inverse, che il codice ha calcolato (non il modello). Restano i blocchi delle impostazioni dei tool e le
                # approvazioni per le uscite di dati, che nessuna modalità salta
                thread_id=task["thread_id"], mode="revert", security_mode="dangerous",
                task=REVERT_TASK.format(request=task["request"]),
                tag=flows.join(task["tag"] or flows.PUBLIC_TAG.to_dict()), compensation=True)
        except Exception as e:
            return False, str(e), None
        if isinstance(result, dict) and result.get("approval_required"):
            if result.get("request_id"):
                approvals.resolve_approval(result["request_id"], action="deny", resolved_by="system:revert")
            return False, REVERT_NEEDS_CONFIRMATION, None
        if _gone(result):
            return True, None, result
        if isinstance(result, dict) and result.get("error"):
            return False, str(result["error"]), result
        return True, None, result

    # --- riavvio ---------------------------------------------------------------------------------

    def recover(self) -> None:
        """All'avvio: chi girava è perso (`failed`), chi aspetta un'approvazione ancora valida e con il checkpoint resta
        (se la approvi riparte dal checkpoint), chi la aspettava oltre la scadenza è `failed` ("approvazione scaduta"),
        la coda riparte. Un task esterno con il job sul runner riprende a seguirlo: il job continua anche se il backend
        si è fermato."""
        from app.security import approvals

        for task in store.by_status(WORKING, PAUSED, INPUT_REQUIRED):
            if task["status"] == INPUT_REQUIRED:
                request_id = self._pending_request(task["task_id"])
                if request_id and approvals.expire_if_past_deadline(request_id):
                    logger.warning(f"Task '{task['task_id']}': {EXPIRED_REASON}")
                    self.fail_waiting(task["task_id"])
                    continue
                if request_id and turn_checkpoints.load(request_id) is not None:
                    continue
            if task["executor"] and task["job_id"] and task["status"] == WORKING:
                logger.info(f"Task '{task['task_id']}': riprendo a seguire il job '{task['job_id']}'")
                with self._lock:
                    self._start(task, False)
                continue
            logger.warning(f"Task '{task['task_id']}' ({task['status']}): {RESTART_REASON}")
            self._end_with_error(task["task_id"], RESTART_REASON, None)
        project_execution.recover()
        self.schedule()

    def external_running(self) -> Dict[str, int]:
        """I task esterni che girano, per CLI."""
        with self._lock:
            counts: Dict[str, int] = {}
            for run in self._runs.values():
                if run.executor:
                    counts[run.executor] = counts.get(run.executor, 0) + 1
            return counts

    def running(self) -> List[str]:
        with self._lock:
            return list(self._runs)

    def session(self, task_id: str) -> Optional[StreamSession]:
        with self._lock:
            run = self._runs.get(task_id)
            return run.session if run else None


_manager: Optional[TaskManager] = None
_manager_lock = threading.Lock()


def get_manager() -> TaskManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = TaskManager()
        return _manager


def create_task(thread_id: str, request: str, mode: str, options: Dict[str, Any],
                tag: Optional[Dict[str, Any]], executor: Optional[str] = None,
                repo: Optional[str] = None, project: Optional[str] = None,
                project_item: Optional[str] = None, base_ref: Optional[str] = None,
                publish: bool = False, model: Optional[str] = None) -> Dict[str, Any]:
    return get_manager().create_task(thread_id, request, mode, options, tag, executor, repo, project, project_item,
                                     base_ref, publish, model)


def schedule() -> List[str]:
    return get_manager().schedule()


def task_summaries(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [store.summary(t) for t in tasks]
