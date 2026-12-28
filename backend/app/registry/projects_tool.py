"""Registry dei progetti (docs/tasks/T4A_CONTRACT.md, punto 5): un lavoro lungo ha una cartella di file di testo nel repository
dei progetti del runner (ogni modifica è un commit con push) e uno stato nel database dell'agente (fase, repository di codice).

- `project_list`, `project_read` (sola lettura): lo stato, i file e i task; con `path`, il contenuto di un file. I file li possono
  aver scritti gli agenti esterni: i risultati sono `internal` e non attendibili (`flows`).
- `project_create`, `project_write_file`, `project_set_phase`, `project_set_plan`: chiedono l'approvazione. Scrivere è un'uscita di dati verso
  `projects:files`, che il controllo delle uscite del registry (`flows`) vale come per ogni tool. `project_write_file` è
  reversibile (`tool_catalog.REVERSALS`): l'inversa riscrive il contenuto di prima. L'agente non può dare le fasi `approved`,
  `running` e `done`: `project_set_phase` risponde `phase_needs_user`.
- `project_set_plan` (T4B_CONTRACT, punto 2) scrive il piano eseguibile: l'elenco dei lavori con le dipendenze e l'esecutore di
  ciascuno. Sostituisce il piano per intero, resta nel database (nessuna uscita di dati) e dall'approvazione in poi risponde
  `plan_locked`. È reversibile: l'inversa è `project_restore_plan` con il piano di prima.

Tool interni, non esposti al modello (li usa solo il ritorno indietro dei task): `project_restore_file` riscrive un file
com'era, `project_restore_plan` rimette il piano di prima.

`ProjectsReadRegistry` ("projects_read") è lo stesso registry con i soli due tool di lettura: sta nella modalità `ask`.
"""
import logging
from typing import Any, Dict, List

from app.core.local_time import localized
from app.executors import clis
from app.memory import chat_modes
from app.projects import names, plan, service
from app.projects.service import ProjectError
from app.registry.base import BaseToolRegistry
from app.security import flows
from app.tasks import store as task_store

logger = logging.getLogger("registry.projects")

LIST, READ, CREATE, WRITE, SET_PHASE, SET_PLAN, RESTORE, RESTORE_PLAN = (
    "project_list", "project_read", "project_create", "project_write_file", "project_set_phase", "project_set_plan",
    "project_restore_file", "project_restore_plan")
READ_TOOLS = (LIST, READ)
# Di un file letto al modello arriva al massimo questo (un file può arrivare a 512 KiB)
READ_MAX_CHARS = 60000


def _error(e: ProjectError) -> Dict[str, Any]:
    return {"error": e.message, "code": e.code, **{k: v for k, v in e.detail.items() if k not in ("code", "message")}}


def _arg(args: Dict[str, Any], key: str) -> str:
    return str(args.get(key) or "").strip()


def _job_of(path: str) -> str:
    """Il task di cui `path` è un file (`tasks/<id>/brief.md`, `report.md`), o ""."""
    parts = path.split("/")
    return parts[1] if len(parts) > 1 and parts[0] == "tasks" else ""


def _readable(task_id: str) -> bool:
    """Brief e rapporto di un lavoro nato in un'isolata, o chiesti da una chat pulita, non si leggono da qui."""
    task = task_store.get(task_id) if task_id else None
    return task is None or chat_modes.visible(task["thread_id"])


class ProjectsRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "projects"

    def get_tools(self) -> List[Dict[str, Any]]:
        slug = {"type": "string", "description": "Lo slug del progetto (per esempio 'ricerca-nas')."}
        listed = clis.peek()  # senza aspettare il runner: lo schema si costruisce a ogni messaggio
        agents = ", ".join(plan.executors(listed)[1:])
        return [{
            "name": LIST,
            "description": "Elenca i progetti (lavori lunghi con un obiettivo, un contesto e un piano): slug, titolo, fase, "
                           "repository di codice collegato e task.",
            "parameters": {"type": "object", "properties": {}},
        }, {
            "name": READ,
            "description": "Legge un progetto. Senza `path` dà lo stato, i file, i lavori del piano, i task e gli ultimi eventi; con `path` "
                           "il contenuto di un file della cartella del progetto (README.md, brief.md, plan.md, ...).",
            "parameters": {"type": "object", "properties": {
                "slug": slug,
                "path": {"type": "string", "description": "Il file, relativo alla cartella del progetto (facoltativo)."}},
                "required": ["slug"]},
        }, {
            "name": CREATE,
            "description": "Crea un progetto: una cartella con README.md, brief.md e plan.md nel repository dei progetti "
                           "(commit e push), in fase Bozza. L'obiettivo va scritto per esteso: chi lo legge non vede la "
                           "conversazione.",
            "parameters": {"type": "object", "properties": {
                "title": {"type": "string", "description": "Il titolo (da 1 a 200 caratteri)."},
                "goal": {"type": "string", "description": "L'obiettivo del progetto."},
                "code_repo": {"type": "string", "description": "Il repository di codice collegato, come percorso relativo "
                                                              "alla radice del workspace (facoltativo)."},
                "code_branch": {"type": "string", "description": "Il ramo di codice collegato (facoltativo)."}},
                "required": ["title", "goal"]},
        }, {
            "name": WRITE,
            "description": "Scrive un file di testo nella cartella di un progetto (commit e push nel repository dei "
                           "progetti). Sono ammessi percorsi relativi di testo (.md, .txt, .json, .yaml, .yml, .toml, .csv), "
                           "senza nomi nascosti; AGENTS.md non si scrive.",
            "parameters": {"type": "object", "properties": {
                "slug": slug,
                "path": {"type": "string", "description": "Il file, relativo alla cartella del progetto (per esempio 'plan.md')."},
                "content": {"type": "string", "description": "L'intero contenuto del file."},
                "message": {"type": "string", "description": "Il messaggio del commit (facoltativo)."}},
                "required": ["slug", "path", "content"]},
        }, {
            "name": SET_PHASE,
            "description": "Cambia la fase di un progetto. Posso portarlo in: " + ", ".join(names.AGENT_PHASES) +
                           ". Le fasi approved, running e done le dà l'utente dalla Web UI.",
            "parameters": {"type": "object", "properties": {
                "slug": slug, "phase": {"type": "string", "enum": list(names.AGENT_PHASES)}},
                "required": ["slug", "phase"]},
        }, {
            "name": SET_PLAN,
            "description": "Scrive il piano eseguibile di un progetto: l'elenco dei lavori, ciascuno con le dipendenze "
                           "e l'esecutore (local o un agente esterno). Sostituisce l'intero piano, da 1 a 30 lavori. "
                           "Quando l'utente approva il piano dalla Web UI i lavori partono da soli, ciascuno quando "
                           "quelli da cui dipende sono finiti. Dopo l'approvazione il piano non si cambia. Ogni richiesta "
                           "va scritta per esteso: chi la esegue non vede la conversazione.",
            "parameters": {"type": "object", "properties": {
                "slug": slug,
                "items": {"type": "array", "minItems": 1, "maxItems": plan.MAX_ITEMS, "items": {
                    "type": "object", "properties": {
                        "key": {"type": "string", "description": "Il nome breve del lavoro, unico nel piano: minuscole, "
                                                                 "cifre e '-' (per esempio 'ricerca-modelli')."},
                        "title": {"type": "string", "description": f"Il titolo (al massimo {plan.MAX_TITLE} caratteri); se manca "
                                                                   f"è l'inizio della richiesta."},
                        "request": {"type": "string", "description": f"Cosa fare e quando è fatto (al massimo "
                                                                     f"{plan.MAX_REQUEST} caratteri)."},
                        "executor": {"type": "string", "enum": list(plan.executors(listed)),
                                     "description": f"local = l'agente locale; {agents}: un agente esterno che lavora su "
                                                    "un repository." if agents else "local = l'agente locale."},
                        "repo": {"type": "string", "description": "Il repository (percorso relativo alla radice del "
                                                                  "workspace): obbligatorio per gli esecutori esterni."},
                        "mode": {"type": "string", "enum": list(plan.MODES),
                                 "description": "Solo per local: act (agisce, il default) o ask (solo risponde)."},
                        "depends_on": {"type": "array", "items": {"type": "string"},
                                       "description": "Le chiavi dei lavori che devono finire prima."}},
                    "required": ["key", "request", "executor"]}}},
                "required": ["slug", "items"]},
        }]

    def internal_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": RESTORE,
            "description": "Riscrive un file di un progetto com'era.",
            "parameters": {"type": "object", "properties": {"slug": {"type": "string"}, "path": {"type": "string"},
                                                            "content": {"type": "string"}},
                           "required": ["slug", "path", "content"]},
        }, {
            "name": RESTORE_PLAN,
            "description": "Rimette il piano di un progetto com'era.",
            "parameters": {"type": "object", "properties": {"slug": {"type": "string"}, "items": {"type": "array"}},
                           "required": ["slug", "items"]},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        try:
            if tool_name == LIST:
                return localized(self._list())
            if tool_name == READ:
                return localized(self._read(args))
            if tool_name == CREATE:
                return localized(self._create(args))
            if tool_name == WRITE:
                return self._write(args)
            if tool_name == SET_PHASE:
                return self._set_phase(args)
            if tool_name == SET_PLAN:
                return self._set_plan(args)
            if tool_name == RESTORE:
                return self._restore(args)
            if tool_name == RESTORE_PLAN:
                return self._restore_plan(args)
        except ProjectError as e:
            return _error(e)
        return {"error": f"Tool '{tool_name}' non gestito dal registry projects"}

    # --- i tool ----------------------------------------------------------------------------------

    @staticmethod
    def _list() -> Dict[str, Any]:
        listing = service.list_projects()
        return {"projects": listing["projects"], "available": listing["available"], "reason": listing["reason"]}

    @staticmethod
    def _read(args: Dict[str, Any]) -> Dict[str, Any]:
        slug, path = _arg(args, "slug"), _arg(args, "path")
        if not slug:
            return {"error": "Parametro 'slug' obbligatorio", "code": "bad_request"}
        if path:
            if not _readable(_job_of(path)):
                return {"error": "file inesistente", "code": "file_not_found"}
            data = service.read_file(slug, path)
            content = data.get("content") or ""
            return {"slug": slug, "path": data.get("path", path), "content": content[:READ_MAX_CHARS],
                    "truncated": len(content) > READ_MAX_CHARS, "size": data.get("size"), "etag": data.get("etag")}
        state = service.detail(slug)
        # I lavori nati in altre conversazioni che da qui non si leggono (chat isolata o pulita), con il loro esito
        tasks = [t for t in state["tasks"] if chat_modes.visible(t["thread_id"])]
        hidden = {t["task_id"] for t in state["tasks"]} - {t["task_id"] for t in tasks}
        items = [{**i, "reason": None} if i["task_id"] in hidden else i for i in map(plan.view, state["items"])]
        files = state["files"] and [f for f in state["files"] if _readable(_job_of(f["path"]))]
        events = [e for e in state["events"]
                  if _readable(e["data"].get("task_id") or _job_of(e["data"].get("path") or ""))]
        return {**{k: state[k] for k in ("slug", "title", "phase", "code_repo", "code_branch", "created_at", "updated_at")},
                "files": files, "files_error": state["files_error"], "items": items,
                "tasks": [{k: t.get(k) for k in ("task_id", "request", "status", "executor", "repo", "created_at")}
                          for t in tasks],
                "events": events[-service.EVENTS_FOR_TOOL:]}

    @staticmethod
    def _create(args: Dict[str, Any]) -> Dict[str, Any]:
        title = _arg(args, "title")
        if not title or len(title) > 200:
            return {"error": "Il titolo vuole da 1 a 200 caratteri.", "code": "bad_request"}
        # L'uscita dei dati l'ha già controllata il registry sugli argomenti della chiamata (`check_exit=False`)
        return service.create(title, str(args.get("goal") or ""), None, _arg(args, "code_repo") or None,
                              _arg(args, "code_branch") or None, allow_exit=True, check_exit=False, by="agent")

    @staticmethod
    def _write(args: Dict[str, Any]) -> Dict[str, Any]:
        slug, path, content = _arg(args, "slug"), _arg(args, "path"), args.get("content")
        if not slug or not path or not isinstance(content, str):
            return {"error": "Parametri 'slug', 'path' e 'content' obbligatori", "code": "bad_request"}
        return service.write_file(slug, path, content, "agent", message=_arg(args, "message") or None, check_exit=False)

    @staticmethod
    def _set_phase(args: Dict[str, Any]) -> Dict[str, Any]:
        return service.agent_set_phase(_arg(args, "slug"), _arg(args, "phase"))

    @staticmethod
    def _set_plan(args: Dict[str, Any]) -> Dict[str, Any]:
        slug = _arg(args, "slug")
        if not slug:
            return {"error": "Parametro 'slug' obbligatorio", "code": "bad_request"}
        # L'etichetta di ogni lavoro è quella di chi chiama (cosa aveva letto il turno che ha scritto il piano)
        items = plan.set_plan(slug, args.get("items"), flows.current_call_tag(), by="agent")
        return {"slug": slug, "count": len(items), "items": [plan.view(i) for i in items]}

    @staticmethod
    def _restore_plan(args: Dict[str, Any]) -> Dict[str, Any]:
        slug = _arg(args, "slug")
        if not slug:
            return {"error": "Parametro 'slug' obbligatorio", "code": "bad_request"}
        items = plan.restore(slug, args.get("items"))
        return {"slug": slug, "count": len(items)}

    @staticmethod
    def _restore(args: Dict[str, Any]) -> Dict[str, Any]:
        slug, path, content = _arg(args, "slug"), _arg(args, "path"), args.get("content")
        if not slug or not path or not isinstance(content, str):
            return {"error": "Parametri 'slug', 'path' e 'content' obbligatori", "code": "bad_request"}
        return service.write_file(slug, path, content, "agent", message=f"ripristina {path}", check_exit=False)


class ProjectsReadRegistry(ProjectsRegistry):
    """Solo la lettura (`project_list`, `project_read`): nella modalità `ask`."""

    @property
    def name(self) -> str:
        return "projects_read"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [t for t in super().get_tools() if t["name"] in READ_TOOLS]

    def internal_tools(self) -> List[Dict[str, Any]]:
        return []

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name not in READ_TOOLS:
            return {"error": f"Tool '{tool_name}' non consentito in sola lettura"}
        return super().execute_tool(tool_name, args)
