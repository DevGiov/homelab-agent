"""Come nasce un task esterno (docs/tasks/T5A_CONTRACT.md, punto 5): dalla Web UI (`create_from_ui`) e dalla conversazione
(`start_from_tool`, il tool `start_external_task`). Le due strade passano dalla stessa validazione (`create`): sezione
pronta, CLI, repository del runner, limite giornaliero, uscita dei dati; un errore è un `ExecutorError` con lo status
HTTP e il codice, che le route rendono come risposta e il tool come `{"error": ...}`.
"""
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core import runtime_settings
from app.executors import client
from app.executors.config import CLI_NAMES, CLIS, ready
from app.memory import chat_modes, incognito_store
from app.registry.base import current_thread_var
from app.security import detectors, flows
from app.tasks import store

MAX_REQUEST = 8000
TITLE_REQUEST = 60


class ExecutorError(Exception):
    """Un rifiuto con lo status HTTP e il `code` per la UI; `extra` entra nel `detail` (flow_denied)."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.detail = {"code": code, "message": message, **extra}


def snapshot() -> runtime_settings.Resolved:
    """Le impostazioni degli esecutori; 409 `executors_disabled` se la sezione non è pronta."""
    snap = runtime_settings.snapshot("executors")
    if not ready(snap):
        raise ExecutorError(409, "executors_disabled", "Gli agenti esterni non sono attivi: servono l'interruttore, "
                            "l'indirizzo e il token del runner nelle impostazioni.")
    return snap


def runner_call(fn):
    """`fn(client)` con il client del runner; un errore del runner diventa 502 `runner_unreachable`."""
    try:
        return fn(client.from_settings())
    except client.RunnerError as e:
        raise ExecutorError(502, "runner_unreachable", str(e)) from None


def _local_day_start() -> str:
    """L'inizio del giorno locale del servizio, in UTC come le date di `tasks.db`."""
    local = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc).isoformat()


def _check(cli: str, repo: str, tag: flows.Tag, allow_exit: bool, project: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """I controlli di 5.1, nell'ordine della tabella. Restituisce i dati dell'evento `exit_confirmed` se l'utente ha
    confermato un'uscita che altrimenti sarebbe negata. `project`: lo slug del progetto del task, che deve esistere
    (T4A_CONTRACT, punto 6)."""
    from app.projects import service as projects_service

    snap = snapshot()
    if project and not projects_service.known(project):
        raise ExecutorError(422, "unknown_project", f"Il progetto '{project}' non esiste.")
    if cli not in CLIS:
        raise ExecutorError(422, "unknown_cli", f"CLI sconosciuta: '{cli}'.")
    if not snap.value(cli):
        raise ExecutorError(422, "cli_disabled", f"{CLI_NAMES[cli]} è spento nelle impostazioni.")
    repos = runner_call(lambda c: c.repos())
    if repo not in {r.get("path") for r in repos}:
        raise ExecutorError(422, "unknown_repo", f"Il repository '{repo}' non è fra quelli del runner.")
    limit = snap.value("max_jobs_per_day_per_cli")
    if store.count_executor_since(cli, _local_day_start()) >= limit:
        raise ExecutorError(429, "daily_limit", f"Già {limit} lavori affidati a {CLI_NAMES[cli]} oggi: il limite "
                            "giornaliero è nelle impostazioni.")
    decision = flows.can_flow(tag, flows.executor_destination(cli))
    if decision.allowed:
        return None
    can_override = tag.label != flows.Label.SECRET
    if not can_override or not allow_exit:
        raise ExecutorError(409, "flow_denied", decision.reason, label=tag.label.key,
                            destination=decision.destination.id, can_override=can_override)
    return {"label": tag.label.key, "destination": decision.destination.id}


def create(thread_id: str, cli: str, repo: str, request: str, tag: flows.Tag, allow_exit: bool,
           exit_tag: Optional[flows.Tag] = None, project: Optional[str] = None,
           project_item: Optional[str] = None) -> Dict[str, Any]:
    """Valida e crea il task `submitted` (non lo fa partire: chi chiama salva i suoi messaggi e poi chiama `schedule`).
    `tag` è l'etichetta del task; `exit_tag` (se diverso) quella che si controlla per l'uscita verso l'esecutore;
    `project`: lo slug del progetto del task; `project_item`: il lavoro del suo piano (T4B_CONTRACT)."""
    from app.tasks import manager

    project = (project or "").strip() or None
    confirmed = _check(cli, repo, exit_tag or tag, allow_exit, project)
    task = manager.create_task(thread_id, request, "act", {}, tag.to_dict(), executor=cli, repo=repo, project=project,
                               project_item=project_item)
    if confirmed:
        store.add_event(task["task_id"], "exit_confirmed", confirmed)
    return task


def create_from_ui(thread_id: Optional[str], cli: str, repo: str, request: str, allow_exit: bool,
                   project: Optional[str] = None, isolated: Optional[bool] = None,
                   clean: Optional[bool] = None) -> Dict[str, Any]:
    """`POST /v1/tasks/external`: il `TaskSummary` del task nato, con il messaggio dell'utente nella conversazione.
    `isolated`, `clean`: le modalità della conversazione, salvate prima di tutto; None le lascia. Il lavoro chiesto da
    un'isolata è un atto dell'utente: non chiede un'altra conferma. In incognito 409 `incognito`."""
    from app.api import agent_runner
    from app.memory import thread_store
    from app.tasks import manager

    if incognito_store.has(thread_id):
        raise ExecutorError(409, "incognito", "Una conversazione in incognito non salva lavori né risposte.")
    new_thread = not thread_id
    thread_id = thread_id or f"thread_{int(time.time() * 1000)}"
    chat_modes.set_modes(thread_id, isolated=isolated, clean=clean)
    tag = agent_runner._input_tag(thread_id, request, None, None, False)
    # La richiesta che l'utente scrive passa per un messaggio come gli altri (un segreto resta `private`), ma uscire
    # verso un esecutore esterno un segreto non può mai
    exit_tag = flows.join(tag, detectors.tag_for(request, "messaggio", kinds=("secret",)))
    task = create(thread_id, cli, repo, request, tag, allow_exit, exit_tag, project)
    thread_store.save_user_message(thread_id, f"[{CLI_NAMES[cli]} · {repo}] {request}",
                                   user_msg_id=f"user_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
                                   sensitivity=tag.label.key, task_id=task["task_id"])
    if new_thread or not thread_store.get_thread_title(thread_id):
        thread_store.set_thread_title(thread_id, f"{CLI_NAMES[cli]}: {request.strip()[:TITLE_REQUEST]}")
    manager.schedule()
    return store.summary(store.get(task["task_id"]))


# Gli errori del runner che la Web UI sa spiegare: passano con il loro codice e il loro status (T5B_CONTRACT, punto 2)
PUBLISH_ERRORS = {(404, "not_found"), (404, "branch_not_found"), (409, "job_running"), (409, "nothing_to_publish"),
                  (409, "no_remote"), (409, "publish_rejected"), (502, "publish_failed")}


def publish(task: Dict[str, Any]) -> Dict[str, Any]:
    """`POST /v1/tasks/{id}/publish`: il ramo del job del task va su `origin` del repository (T5B_CONTRACT, punto 2). Lo
    fa solo l'utente, dalla Web UI: non c'è un tool. Restituisce il `TaskSummary`."""
    task_id = task["task_id"]
    if not task.get("executor"):
        raise ExecutorError(409, "not_external", "Il task non è un lavoro di un agente esterno.")
    events = store.events(task_id)
    external = store.external(task, events) or {}
    if not external.get("commit"):
        raise ExecutorError(409, "nothing_to_publish", "Il lavoro non ha fatto nessun commit: non c'è niente da pubblicare.")
    if external["branch_deleted"] or task.get("reverted_at"):
        raise ExecutorError(409, "branch_deleted", "Il ramo del lavoro è stato eliminato: non si può pubblicare.")
    snapshot()
    try:
        published = client.from_settings().publish(external["job_id"])
    except client.RunnerUnreachable as e:
        raise ExecutorError(502, "runner_unreachable", str(e)) from None
    except client.RunnerError as e:
        if (e.status, e.code) in PUBLISH_ERRORS:
            raise ExecutorError(e.status or 502, e.code or "publish_failed", str(e)) from None
        raise ExecutorError(502, "runner_unreachable", str(e)) from None
    data = {"remote": published.get("remote"), "compare_url": published.get("compare_url"),
            "at": published.get("published_at")}
    last = next((e["data"] for e in reversed(events) if e["type"] == "published"), None)
    if last != data:  # ripubblicare lo stesso ramo non aggiunge un evento uguale
        store.add_event(task_id, "published", data)
    return store.summary(store.get(task_id))


def conversation() -> Optional[str]:
    """La conversazione del tool che gira: quella di partenza se il tool gira dentro un task, altrimenti il thread."""
    from app.tasks import manager

    key = current_thread_var.get()
    if manager.is_task_key(key):
        task = store.get(key[len(manager.KEY_PREFIX):])
        return task["thread_id"] if task else None
    return key


def start_from_tool(args: Dict[str, Any]) -> Dict[str, Any]:
    """Il tool `start_external_task`. Il controllo dell'uscita dei dati l'ha già fatto il registry sugli argomenti della
    chiamata (un'uscita sopra il livello chiede la conferma dell'utente, un segreto è bloccato): qui vale come conferma."""
    from app.tasks import manager

    cli, repo, request, project = (str(args.get(k) or "").strip() for k in ("cli", "repo", "request", "project"))
    try:
        if not request or len(request) > MAX_REQUEST:
            raise ExecutorError(422, "invalid_request", f"La richiesta vuole da 1 a {MAX_REQUEST} caratteri.")
        thread_id = conversation()
        if not thread_id:
            raise ExecutorError(422, "no_conversation", "Nessuna conversazione a cui legare il lavoro.")
        task = create(thread_id, cli, repo, request, flows.current_call_tag(), allow_exit=True, project=project or None)
    except ExecutorError as e:
        return {"error": e.message, "code": e.code}
    manager.schedule()
    return {"task_id": task["task_id"], "status": task["status"],
            "message": f"Ho affidato il lavoro a {CLI_NAMES[cli]} su {repo}: ti scrivo qui quando ha finito."}


def overview() -> Dict[str, Any]:
    """`GET /v1/executors`: le CLI con il loro stato e i limiti effettivi. Con la sezione non pronta non chiama il runner."""
    from app.tasks.manager import get_manager

    snap = runtime_settings.snapshot("executors")
    is_ready = ready(snap)
    settings_limits = {key: snap.value(key) for key in ("max_parallel_total", "max_parallel_per_cli",
                                                       "max_jobs_per_day_per_cli", "max_minutes_per_job")}
    info: Dict[str, Any] = {}
    runner: Dict[str, Any] = {"reachable": False, "error": None}
    if not is_ready:
        runner["error"] = "Gli agenti esterni non sono attivi."
    else:
        try:
            info = client.from_settings().info()
            runner["reachable"] = True
        except client.RunnerError as e:
            runner["error"] = str(e)
    caps = info.get("limits") or {}
    limits = {key: min(value, caps[key]) if isinstance(caps.get(key), int) else value
              for key, value in settings_limits.items()}
    running = get_manager().external_running()
    day_start = _local_day_start()
    today = info.get("jobs_today") or {}
    clis: List[Dict[str, Any]] = [{
        "id": cli, "name": CLI_NAMES[cli], "enabled": bool(snap.value(cli)),
        "available": cli in (info.get("clis") or []), "running": running.get(cli, 0),
        "today": today.get(cli, 0) if runner["reachable"] else store.count_executor_since(cli, day_start),
    } for cli in CLIS]
    return {"ready": is_ready, "clis": clis, "limits": limits, "runner": runner}


def repos() -> List[Dict[str, Any]]:
    """`GET /v1/executors/repos`: i repository del runner (409 `executors_disabled`, 502 `runner_unreachable`)."""
    snapshot()
    return runner_call(lambda c: c.repos())
