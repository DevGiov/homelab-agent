"""Come nasce un task esterno (docs/tasks/T5A_CONTRACT.md, punto 5): dalla Web UI (`create_from_ui`) e dalla conversazione
(`start_from_tool`, il tool `start_external_task`). Le due strade passano dalla stessa validazione (`create`): sezione
pronta, CLI, repository del runner, limite giornaliero, uscita dei dati, doppio lavoro; un errore è un `ExecutorError`
con lo status HTTP e il codice, che le route rendono come risposta e il tool come `{"error": ...}`.

Il ramo di un job finito lo pubblica l'utente (`publish`) oppure, se l'ha autorizzato o il repository è approvato, il
lavoratore alla fine (`auto_publish`, T7_1_CONTRACT 3.3): la stessa strada.
"""
import logging
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core import runtime_settings
from app.executors import client, clis
from app.executors.config import ready
from app.memory import chat_modes, incognito_store
from app.projects import store as projects_store
from app.registry.base import current_thread_var
from app.security import detectors, flows
from app.tasks import store

logger = logging.getLogger("executors")

MAX_REQUEST = 8000
TITLE_REQUEST = 60
# Un ramo o un commit, come li accetta il runner (runner/agent_runner/gitops.py)
_BASE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@^~{}-]*$")
MAX_BASE_REF = 200
MAX_MODEL = 200
# I file che il sito del repository esegue quando riceve un ramo, con i suoi segreti: un ramo che li cambia lo pubblica una
# persona, dopo averli guardati
CI_FILES = (".github/", ".gitlab-ci.yml", ".gitea/", ".forgejo/", ".circleci/", ".woodpecker", "azure-pipelines.yml",
            "Jenkinsfile")
CI_CHANGED = "cambia i file della CI ({files}), che il sito eseguirebbe: guardalo e pubblicalo tu."
# Il controllo del doppio lavoro e la nascita del task stanno insieme: due richieste insieme non passano entrambe
_CREATE_LOCK = threading.Lock()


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


def _cli(cli: str) -> clis.Cli:
    """La voce di una CLI nell'elenco del runner (o nella copia, se il runner è spento); 422 `unknown_cli`."""
    entry = next((c for c in clis.current() if c.id == cli), None)
    if entry is None:  # forse è nuova: si chiede di nuovo
        answered = clis.refresh()
        entry = clis.find(cli)
        if entry is None and not answered and not clis.listed():
            raise ExecutorError(502, "runner_unreachable", "Il runner non risponde e non c'è un elenco delle CLI.")
    if entry is None:
        raise ExecutorError(422, "unknown_cli", f"CLI sconosciuta: '{cli}'.")
    return entry


def _check(cli: str, repo: str, tag: flows.Tag, allow_exit: bool, project: Optional[str] = None,
           base_ref: Optional[str] = None, model: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """I controlli di 5.1, nell'ordine della tabella. Restituisce i dati dell'evento `exit_confirmed` se l'utente ha
    confermato un'uscita che altrimenti sarebbe negata. `project`: lo slug del progetto del task, che deve esistere
    (T4A_CONTRACT, punto 6). `base_ref`, `model`: qui se ne guarda solo la forma, che il commit e il modello ci siano lo dice
    il runner. Un modello si chiede solo a una CLI che ha il modello in casa."""
    from app.projects import service as projects_service

    snap = snapshot()
    if project and not projects_service.known(project):
        raise ExecutorError(422, "unknown_project", f"Il progetto '{project}' non esiste.")
    entry = _cli(cli)
    name = entry.name
    if cli in snap.value("disabled_clis"):
        raise ExecutorError(422, "cli_disabled", f"{name} è spento nelle impostazioni.")
    if base_ref and (len(base_ref) > MAX_BASE_REF or ".." in base_ref or not _BASE_REF.match(base_ref)):
        raise ExecutorError(422, "bad_base_ref", "Il ramo di partenza non è un nome valido.")
    if model and not entry.local:
        raise ExecutorError(422, "model_unsupported", f"{name} usa il suo modello: non se ne sceglie un altro.")
    if model and (len(model) > MAX_MODEL or not model.isprintable()):
        raise ExecutorError(422, "bad_model", "Il modello non è un nome valido.")
    repos = runner_call(lambda c: c.repos())
    if repo not in {r.get("path") for r in repos}:
        raise ExecutorError(422, "unknown_repo", f"Il repository '{repo}' non è fra quelli del runner.")
    limit = snap.value("max_jobs_per_day_per_cli")
    if store.count_executor_since(cli, _local_day_start()) >= limit:
        raise ExecutorError(429, "daily_limit", f"Già {limit} lavori affidati a {name} oggi: il limite "
                            "giornaliero è nelle impostazioni.")
    decision = flows.can_flow(tag, flows.executor_destination(cli))
    if decision.allowed:
        return None
    can_override = tag.label != flows.Label.SECRET
    if not can_override or not allow_exit:
        raise ExecutorError(409, "flow_denied", decision.reason, label=tag.label.key,
                            destination=decision.destination.id, can_override=can_override)
    return {"label": tag.label.key, "destination": decision.destination.id}


def _refuse_double(thread_id: str, repo: str, base_ref: Optional[str], project: Optional[str]) -> None:
    """409 `already_working` se un lavoro esterno attivo ha lo stesso repository e ramo di partenza, o lo stesso progetto."""
    project = project or projects_store.slug_for_thread(thread_id)
    for task in store.list_tasks("active"):
        if not task.get("executor"):
            continue
        same_branch = task.get("repo") == repo and task.get("base_ref") == base_ref
        if same_branch or (project and task.get("project") == project):
            where = f"sul progetto '{project}'" if not same_branch else f"su {repo}" + (f" da {base_ref}" if base_ref else "")
            raise ExecutorError(409, "already_working", f"{clis.name(task['executor'])} sta già lavorando {where}.",
                                can_override=True, task_id=task["task_id"])


def create(thread_id: str, cli: str, repo: str, request: str, tag: flows.Tag, allow_exit: bool,
           exit_tag: Optional[flows.Tag] = None, project: Optional[str] = None,
           project_item: Optional[str] = None, base_ref: Optional[str] = None, publish: bool = False,
           allow_double: bool = False, channel: Optional[str] = None, chat: Optional[str] = None,
           model: Optional[str] = None) -> Dict[str, Any]:
    """Valida e crea il task `submitted` (non lo fa partire: chi chiama salva i suoi messaggi e poi chiama `schedule`).
    `tag` è l'etichetta del task; `exit_tag` (se diverso) quella che si controlla per l'uscita verso l'esecutore;
    `project`: lo slug del progetto del task; `project_item`: il lavoro del suo piano (T4B_CONTRACT). `base_ref`,
    `publish`, `allow_double`: T7_1_CONTRACT 3.3. `channel`, `chat`: il canale da cui parte, che ne riceve l'esito.
    `model`: il modello chiesto per una CLI con il modello in casa; senza, lo sceglie il runner all'avvio del job."""
    from app.tasks import manager

    project = (project or "").strip() or None
    base_ref = (base_ref or "").strip() or None
    model = (model or "").strip() or None
    confirmed = _check(cli, repo, exit_tag or tag, allow_exit, project, base_ref, model)
    options = {"channel": channel, "channel_chat": chat} if channel else {}
    with _CREATE_LOCK:
        if not allow_double:
            _refuse_double(thread_id, repo, base_ref, project)
        task = manager.create_task(thread_id, request, "act", options, tag.to_dict(), executor=cli, repo=repo,
                                   project=project, project_item=project_item, base_ref=base_ref, publish=publish,
                                   model=model)
    if confirmed:
        store.add_event(task["task_id"], "exit_confirmed", confirmed)
    return task


def create_from_ui(thread_id: Optional[str], cli: str, repo: str, request: str, allow_exit: bool,
                   project: Optional[str] = None, isolated: Optional[bool] = None,
                   clean: Optional[bool] = None, base_ref: Optional[str] = None, publish: bool = False,
                   allow_double: bool = False, channel: Optional[str] = None,
                   chat: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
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
    task = create(thread_id, cli, repo, request, tag, allow_exit, exit_tag, project, base_ref=base_ref, publish=publish,
                  allow_double=allow_double, channel=channel, chat=chat, model=model)
    name = clis.name(cli)
    thread_store.save_user_message(thread_id, f"[{name} · {repo}] {request}",
                                   user_msg_id=f"user_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
                                   sensitivity=tag.label.key, task_id=task["task_id"])
    if new_thread or not thread_store.get_thread_title(thread_id):
        thread_store.set_thread_title(thread_id, f"{name}: {request.strip()[:TITLE_REQUEST]}")
    manager.schedule()
    return store.summary(store.get(task["task_id"]))


# Gli errori del runner che la Web UI sa spiegare: passano con il loro codice e il loro status (T5B_CONTRACT, punto 2)
PUBLISH_ERRORS = {(404, "not_found"), (404, "branch_not_found"), (409, "job_running"), (409, "nothing_to_publish"),
                  (409, "no_remote"), (409, "publish_rejected"), (502, "publish_failed")}


def publish(task: Dict[str, Any]) -> Dict[str, Any]:
    """`POST /v1/tasks/{id}/publish`: il ramo del job del task va su `origin` del repository (T5B_CONTRACT, punto 2). Lo
    fa l'utente dalla Web UI, o `auto_publish` se l'ha autorizzato prima: non c'è un tool. Restituisce il `TaskSummary`."""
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


def ci_files(paths: Optional[List[str]]) -> List[str]:
    return [path for path in paths or [] if path.startswith(CI_FILES)]


def auto_publish(task_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """La pubblicazione a job finito bene (T7_1_CONTRACT, 3.3): solo con un commit, con l'etichetta del task non sopra
    `internal`, senza file della CI, e se l'utente l'ha autorizzata per questo lavoro o il repository è fra quelli approvati.
    Restituisce
    `(pubblicazione, errore)`: due None se non toccava pubblicare. Un errore non fa fallire il lavoro."""
    task = store.get(task_id)
    if task is None or not task.get("executor") or task["cancel_requested"]:
        return None, None
    external = store.external(task, store.events(task_id)) or {}
    tag = flows.Tag.from_dict(task["tag"] or flows.PUBLIC_TAG.to_dict())
    if not external.get("commit") or tag.label > flows.Label.INTERNAL:
        return None, None
    try:
        if not (task.get("publish") or task.get("repo") in runtime_settings.get("executors", "approved_repos")):
            return None, None
        if changed := ci_files(external.get("changed_paths")):
            return None, CI_CHANGED.format(files=", ".join(changed[:3]))
        published = publish(task)["external"]["published"]
    except ExecutorError as e:
        logger.warning(f"Task '{task_id}': ramo non pubblicato: {e.code}")
        return None, e.message
    except Exception as e:
        logger.error(f"Task '{task_id}': ramo non pubblicato: {type(e).__name__}", exc_info=True)
        return None, "errore interno (vedi il log)."
    return published, None


def branches(repo: str) -> Dict[str, Any]:
    """`GET /v1/executors/branches`: i rami `wip/` e `agent/` di un repository, come li dà il runner."""
    snapshot()
    try:
        return client.from_settings().branches(repo)
    except client.RunnerError as e:
        if e.status in (403, 404, 422) and e.code:  # il runner dice cosa non va nel repository
            raise ExecutorError(e.status, e.code, str(e)) from None
        raise ExecutorError(502, "runner_unreachable", str(e)) from None


def models() -> Dict[str, Any]:
    """`GET /v1/executors/models`: i modelli per le CLI con il modello in casa, come li dà il runner. Non è mai un errore: se
    non si possono sapere, l'elenco è vuoto e `reason` dice perché (il lavoro si avvia lo stesso, il modello lo sceglie il
    runner)."""
    empty: Dict[str, Any] = {"models": [], "default": None, "in_use": None}
    if not ready(runtime_settings.snapshot("executors")):
        return {**empty, "reason": "Gli agenti esterni non sono attivi."}
    try:
        answer = client.from_settings().models()
    except client.RunnerError as e:
        return {**empty, "reason": str(e)}
    return {"models": answer.get("models") or [], "default": answer.get("default"), "in_use": answer.get("in_use"),
            "reason": None}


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
    chiamata (un'uscita sopra il livello chiede la conferma dell'utente, un segreto è bloccato): qui vale come conferma.
    Il modello sceglie il ramo di partenza, non la pubblicazione né il doppio lavoro: quelli sono dell'utente."""
    from app.tasks import manager

    cli, repo, request, project, base_ref = (str(args.get(k) or "").strip()
                                             for k in ("cli", "repo", "request", "project", "base_ref"))
    try:
        if not request or len(request) > MAX_REQUEST:
            raise ExecutorError(422, "invalid_request", f"La richiesta vuole da 1 a {MAX_REQUEST} caratteri.")
        thread_id = conversation()
        if not thread_id:
            raise ExecutorError(422, "no_conversation", "Nessuna conversazione a cui legare il lavoro.")
        task = create(thread_id, cli, repo, request, flows.current_call_tag(), allow_exit=True, project=project or None,
                      base_ref=base_ref or None)
    except ExecutorError as e:
        return {"error": e.message, "code": e.code}
    manager.schedule()
    return {"task_id": task["task_id"], "status": task["status"],
            "message": f"Ho affidato il lavoro a {clis.name(cli)} su {repo}: ti scrivo qui quando ha finito."}


def overview() -> Dict[str, Any]:
    """`GET /v1/executors`: le CLI con il loro stato e i limiti effettivi. Con la sezione non pronta non chiama il runner
    (le CLI sono quelle della copia)."""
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
            clis.remember(info)
        except client.RunnerError as e:
            runner["error"] = str(e)
    caps = info.get("limits") or {}
    limits = {key: min(value, caps[key]) if isinstance(caps.get(key), int) else value
              for key, value in settings_limits.items()}
    running = get_manager().external_running()
    day_start = _local_day_start()
    today = info.get("jobs_today") or {}
    disabled = snap.value("disabled_clis")
    entries: List[Dict[str, Any]] = [{
        "id": cli.id, "name": cli.name, "enabled": cli.id not in disabled,
        "available": runner["reachable"] and cli.available, "running": running.get(cli.id, 0),
        "today": today.get(cli.id, 0) if runner["reachable"] else store.count_executor_since(cli.id, day_start),
        "commands": cli.commands, "resume": cli.resume, "local": cli.local,
    } for cli in clis.listed()]
    return {"ready": is_ready, "clis": entries, "limits": limits, "runner": runner}


def repos() -> List[Dict[str, Any]]:
    """`GET /v1/executors/repos`: i repository del runner (409 `executors_disabled`, 502 `runner_unreachable`)."""
    snapshot()
    return runner_call(lambda c: c.repos())
