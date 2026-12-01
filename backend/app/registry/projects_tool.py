"""Registry dei progetti (docs/tasks/T4A_CONTRACT.md, punto 5): un lavoro lungo ha una cartella di file di testo nel repository
dei progetti del runner (ogni modifica è un commit con push) e uno stato nel database dell'agente (fase, repository di codice).

- `project_list`, `project_read` (sola lettura): lo stato, i file e i task; con `path`, il contenuto di un file. I file li possono
  aver scritti gli agenti esterni: i risultati sono `internal` e non attendibili (`flows`).
- `project_create`, `project_write_file`, `project_set_phase`: chiedono l'approvazione. Scrivere è un'uscita di dati verso
  `projects:files`, che il controllo delle uscite del registry (`flows`) vale come per ogni tool. `project_write_file` è
  reversibile (`tool_catalog.REVERSALS`): l'inversa riscrive il contenuto di prima. L'agente non può dare le fasi `approved`,
  `running` e `done`: `project_set_phase` risponde `phase_needs_user`.

Tool interno, non esposto al modello: `project_restore_file` riscrive un file com'era (lo usa solo il ritorno indietro dei task).

`ProjectsReadRegistry` ("projects_read") è lo stesso registry con i soli due tool di lettura: sta nella modalità `ask`.
"""
import logging
from typing import Any, Dict, List

from app.projects import names, service
from app.projects.service import ProjectError
from app.registry.base import BaseToolRegistry

logger = logging.getLogger("registry.projects")

LIST, READ, CREATE, WRITE, SET_PHASE, RESTORE = ("project_list", "project_read", "project_create", "project_write_file",
                                                 "project_set_phase", "project_restore_file")
READ_TOOLS = (LIST, READ)
# Di un file letto al modello arriva al massimo questo (un file può arrivare a 512 KiB)
READ_MAX_CHARS = 60000


def _error(e: ProjectError) -> Dict[str, Any]:
    return {"error": e.message, "code": e.code, **{k: v for k, v in e.detail.items() if k not in ("code", "message")}}


def _arg(args: Dict[str, Any], key: str) -> str:
    return str(args.get(key) or "").strip()


class ProjectsRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "projects"

    def get_tools(self) -> List[Dict[str, Any]]:
        slug = {"type": "string", "description": "Lo slug del progetto (per esempio 'ricerca-nas')."}
        return [{
            "name": LIST,
            "description": "Elenca i progetti (lavori lunghi con un obiettivo, un contesto e un piano): slug, titolo, fase, "
                           "repository di codice collegato e task.",
            "parameters": {"type": "object", "properties": {}},
        }, {
            "name": READ,
            "description": "Legge un progetto. Senza `path` dà lo stato, i file, i task e gli ultimi eventi; con `path` "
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
        }]

    def internal_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": RESTORE,
            "description": "Riscrive un file di un progetto com'era.",
            "parameters": {"type": "object", "properties": {"slug": {"type": "string"}, "path": {"type": "string"},
                                                            "content": {"type": "string"}},
                           "required": ["slug", "path", "content"]},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        try:
            if tool_name == LIST:
                return self._list()
            if tool_name == READ:
                return self._read(args)
            if tool_name == CREATE:
                return self._create(args)
            if tool_name == WRITE:
                return self._write(args)
            if tool_name == SET_PHASE:
                return self._set_phase(args)
            if tool_name == RESTORE:
                return self._restore(args)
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
            data = service.read_file(slug, path)
            content = data.get("content") or ""
            return {"slug": slug, "path": data.get("path", path), "content": content[:READ_MAX_CHARS],
                    "truncated": len(content) > READ_MAX_CHARS, "size": data.get("size"), "etag": data.get("etag")}
        state = service.detail(slug)
        return {**{k: state[k] for k in ("slug", "title", "phase", "code_repo", "code_branch", "created_at", "updated_at")},
                "files": state["files"], "files_error": state["files_error"],
                "tasks": [{k: t.get(k) for k in ("task_id", "request", "status", "executor", "repo", "created_at")}
                          for t in state["tasks"]],
                "events": state["events"][-service.EVENTS_FOR_TOOL:]}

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
