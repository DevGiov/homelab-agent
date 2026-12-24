"""I progetti (docs/tasks/T4A_CONTRACT.md, punti 2-6): lo stato nel database dell'agente, i file nel repository dei progetti del
runner. Le route (`/v1/projects`), i tool (registry `projects`) e il lavoratore dei task esterni passano tutti da qui.

Un errore è un `ProjectError` con lo status HTTP e il codice: le route lo rendono come risposta, i tool come `{"error", "code"}`.
La scrittura di un file dalla Web UI e la creazione di un progetto passano dal controllo delle uscite verso `projects:files`
(`_exit_check`, lo stesso di un task esterno). Quelle dei tool no: le controlla il registry sugli argomenti della chiamata,
e l'approvazione dell'utente vale come conferma.
"""
import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional

from app.core import runtime_settings
from app.executors import client
from app.executors.config import ready
from app.executors.service import ExecutorError
from app.projects import names, store
from app.security import detectors, flows
from app.tasks import store as task_store

logger = logging.getLogger("projects")

SLUG_MAX_DERIVED = 40
EVENTS_FOR_TOOL = 20
UNAVAILABLE = ("I progetti non sono disponibili: gli agenti esterni non sono attivi (servono l'interruttore, l'indirizzo e "
               "il token del runner, in Impostazioni › Task).")
NO_REPO = "Il runner non ha un repository dei progetti: si configura sulla sua macchina (`projects_repo`)."


class ProjectError(ExecutorError):
    """Un rifiuto con lo status HTTP e il `code` per la UI; `extra` entra nel `detail`."""


# --- Il runner ---------------------------------------------------------------------------------------

def _runner_error(e: client.RunnerError) -> ProjectError:
    """Un errore del runner come lo vede l'utente: gli errori suoi passano con status e `code`, il resto è `runner_unreachable`."""
    if e.code == "projects_disabled":
        return ProjectError(409, "projects_unavailable", NO_REPO)
    if e.status is not None and e.status >= 500 and e.code:
        # Il runner ha risposto, con un errore suo (per esempio `commit_failed`): il codice resta quello del runner
        return ProjectError(502, e.code, f"Il runner non è riuscito a completare l'operazione: {e}")
    if e.status is None or e.status in (401, 403) or e.status >= 500:
        return ProjectError(502, "runner_unreachable", str(e))
    extra = {k: v for k, v in e.detail.items() if k not in ("code", "message")}
    return ProjectError(e.status, e.code or "runner_error", str(e), **extra)


def _client() -> client.RunnerClient:
    """Il client del runner; 409 `projects_unavailable` se la sezione `executors` non è pronta. Non chiama il runner."""
    if not ready(runtime_settings.snapshot("executors")):
        raise ProjectError(409, "projects_unavailable", UNAVAILABLE)
    try:
        return client.from_settings()
    except client.RunnerError as e:
        raise _runner_error(e) from None


def _run(fn):
    """`fn(client)` con il client del runner; un errore del runner diventa un `ProjectError`."""
    rc = _client()
    try:
        return fn(rc)
    except client.RunnerError as e:
        raise _runner_error(e) from None


def _require_projects() -> tuple:
    """`(client, projects_repo)`: come `_client`, e controlla da `/info` che il runner abbia un repository dei progetti
    (409 `projects_unavailable`)."""
    rc = _client()
    try:
        info = rc.info()
    except client.RunnerError as e:
        raise _runner_error(e) from None
    if not info.get("projects_repo"):
        raise ProjectError(409, "projects_unavailable", NO_REPO)
    return rc, info["projects_repo"]


def projects_repo() -> str:
    """Il repository dei progetti del runner, da `/info`."""
    return _run(lambda rc: rc.info()).get("projects_repo") or ""


# --- Le righe ----------------------------------------------------------------------------------------

def summary(row: Dict[str, Any], counts: Optional[Dict[str, Dict[str, int]]] = None,
            item_counts: Optional[Dict[str, Dict[str, int]]] = None) -> Dict[str, Any]:
    """Il `ProjectSummary`: `thread_id` è la conversazione del progetto (o None), `items` il numero di lavori del piano per
    stato (T4B_CONTRACT, punto 1)."""
    counts = task_store.project_counts() if counts is None else counts
    item_counts = store.item_counts() if item_counts is None else item_counts
    return {"slug": row["slug"], "title": row["title"], "phase": row["phase"], "code_repo": row["code_repo"],
            "code_branch": row["code_branch"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "thread_id": row.get("thread_id"), "tasks": counts.get(row["slug"], {"total": 0, "active": 0}),
            "items": item_counts.get(row["slug"]) or store.empty_counts()}


def _import(remote: List[Dict[str, Any]]) -> None:
    """Le cartelle del runner che il database non conosce diventano progetti in `draft`, con il titolo del runner."""
    for item in remote:
        slug = item.get("slug")
        if names.slug_problem(slug) or store.get(slug):
            continue
        title = str(item.get("title") or slug)[:200]
        if store.create(slug, title, created_at=None, updated_at=item.get("updated_at")):
            store.add_event(slug, "created", {"title": title, "by": "runner", "imported": True})
            logger.info(f"Progetto '{slug}' importato dalla cartella del runner")


def _lookup(slug: str) -> Dict[str, Any]:
    """Il progetto; se il database non lo conosce guarda se il runner ne ha la cartella (e la importa). 404 `project_not_found`."""
    row = store.get(slug)
    if row is None and not names.slug_problem(slug):
        try:
            _import(_require_projects()[0].projects().get("projects") or [])
        except (ProjectError, client.RunnerError):
            pass
        row = store.get(slug)
    if row is None:
        raise ProjectError(404, "project_not_found", f"Il progetto '{slug}' non esiste.")
    return row


def get_summary(slug: str) -> Dict[str, Any]:
    """Il `ProjectSummary`; una cartella del runner che il database non conosce si importa. 404 `project_not_found`."""
    return summary(_lookup(slug))


def known(slug: str) -> bool:
    """Il database conosce il progetto (per un task che lo indica)."""
    return store.get(slug) is not None


def list_projects() -> Dict[str, Any]:
    """`GET /v1/projects`: le righe del database (con le cartelle nuove del runner importate in `draft`). Se i progetti non
    sono disponibili le righe ci sono lo stesso. `repo` è il repository dei progetti del runner (da `/info`), `None` se non
    disponibile."""
    available, reason, repo = True, None, None
    try:
        rc, repo = _require_projects()
        _import(rc.projects().get("projects") or [])
    except ProjectError as e:
        available, reason, repo = False, e.message, None
    except client.RunnerError as e:
        available, reason, repo = False, _runner_error(e).message, None
    counts, item_counts = task_store.project_counts(), store.item_counts()
    return {"available": available, "reason": reason, "repo": repo,
            "projects": [summary(r, counts, item_counts) for r in store.list_all()]}


def detail(slug: str) -> Dict[str, Any]:
    """`GET /v1/projects/{slug}`: il `ProjectSummary` con i file, i lavori del piano (`items`, le righe complete), i task
    (`TaskSummary`) e gli ultimi 50 eventi."""
    row = _lookup(slug)
    files: Optional[List[Dict[str, Any]]] = None
    files_error: Optional[str] = None
    try:
        files = _run(lambda rc: rc.project_files(slug)).get("files") or []
    except ProjectError as e:
        files_error = e.message
    base = summary(row)
    # Nel dettaglio `items` sono le righe complete del piano; i conteggi per stato restano in `item_counts`
    return {**base, "item_counts": base["items"], "items": store.items(slug), "files": files, "files_error": files_error,
            "tasks": [task_store.summary(t) for t in task_store.project_tasks(slug)], "events": store.events(slug)}


# --- Creare ------------------------------------------------------------------------------------------

def slugify(title: str) -> str:
    """Lo slug dal titolo: minuscole, accenti tolti, tutto il resto diventa `-`, al massimo 40 caratteri."""
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX_DERIVED].strip("-")


def slug_for(title: str, slug: Optional[str] = None) -> str:
    given = (slug or "").strip()
    slug = given or slugify(title)
    problem = names.slug_problem(slug)
    if problem:
        raise ProjectError(422, "bad_slug", problem if given else f"Dal titolo non si ricava uno slug valido: scrivilo tu. {problem}")
    return slug


def _check_path(path: str) -> None:
    problem = names.path_problem(path)
    if problem:
        raise ProjectError(422, "bad_path", problem)


def _check_repo(rc: client.RunnerClient, repo: str) -> None:
    """422 `unknown_repo` se il repository non è fra quelli del runner."""
    try:
        paths = {r.get("path") for r in rc.repos()}
    except client.RunnerError as e:
        raise _runner_error(e) from None
    if repo not in paths:
        raise ProjectError(422, "unknown_repo", f"Il repository '{repo}' non è fra quelli del runner.")


def _exit_check(slug: str, text: str, allow_exit: bool, floor: Optional[flows.Tag] = None) -> Optional[Dict[str, Any]]:
    """Il controllo dell'uscita di una scrittura dalla Web UI (T4A_CONTRACT, punto 3): l'etichetta del testo, unita al
    rilevatore di segreti, verso `projects:files`. Come per un task esterno: un segreto è 409 `flow_denied` senza
    `can_override`, un'etichetta sopra `internal` è 409 con `can_override`, a meno di `allow_exit`: allora restituisce i dati
    dell'evento `exit_confirmed`. `floor`: l'etichetta di ciò da cui il testo nasce (per esempio degli appunti), che il
    testo da solo non dice."""
    from app.api import agent_runner

    tag = agent_runner._input_tag(f"project:{slug}", text, None, None, False)
    exit_tag = flows.join(tag, floor, detectors.tag_for(text, "messaggio", kinds=("secret",)))
    decision = flows.can_flow(exit_tag, flows.projects_destination())
    if decision.allowed:
        return None
    can_override = exit_tag.label != flows.Label.SECRET
    if not can_override or not allow_exit:
        raise ProjectError(409, "flow_denied", decision.reason, label=exit_tag.label.key,
                           destination=decision.destination.id, can_override=can_override)
    return {"label": exit_tag.label.key, "destination": decision.destination.id}


def create(title: str, goal: str = "", slug: Optional[str] = None, code_repo: Optional[str] = None,
           code_branch: Optional[str] = None, allow_exit: bool = False, check_exit: bool = True,
           by: str = "user", floor: Optional[flows.Tag] = None) -> Dict[str, Any]:
    """Un progetto nuovo: la cartella nel repository dei progetti (un commit) e la riga in `draft`. `check_exit`: il
    controllo dell'uscita di 3 (la Web UI; i tool lo hanno già fatto nel registry); `floor`: vedi `_exit_check`."""
    rc = _client()
    title, goal = title.strip(), goal or ""
    slug = slug_for(title, slug)
    if store.get(slug):
        raise ProjectError(409, "project_exists", f"Il progetto '{slug}' esiste già.")
    if code_repo:
        _check_repo(rc, code_repo)
    confirmed = _exit_check(slug, f"{title}\n{goal}", allow_exit, floor) if check_exit else None
    try:
        created = rc.create_project(slug, title, goal)
    except client.RunnerError as e:
        raise _runner_error(e) from None
    row = store.create(slug, title, code_repo or None, code_branch or None)
    if row is None:
        raise ProjectError(409, "project_exists", f"Il progetto '{slug}' esiste già.")
    store.add_event(slug, "created", {"title": title, "by": by, "commit": created.get("commit")})
    if confirmed:
        store.add_event(slug, "exit_confirmed", confirmed)
    if row["code_repo"]:
        store.add_event(slug, "linked", {"code_repo": row["code_repo"], "code_branch": row["code_branch"]})
    logger.info(f"Progetto '{slug}' creato ({by})")
    return summary(row)


# --- Le fasi -----------------------------------------------------------------------------------------

def _move_phase(row: Dict[str, Any], phase: str, by: str) -> Dict[str, Any]:
    new = store.update(row["slug"], phase=phase)
    store.add_event(row["slug"], "phase", {"from": row["phase"], "to": phase, "by": by})
    logger.info(f"Progetto '{row['slug']}': fase {row['phase']} -> {phase} ({by})")
    return new


def _guard_phase_change(row: Dict[str, Any], phase: str) -> None:
    """Il cambio di fase fatto a mano (la Web UI o il tool dell'agente) non scavalca l'esecuzione del piano.

    - Con dei lavori `running` la fase non cambia: i task continuerebbero senza che il piano li segua, e a fine task nessun
      lavoro verrebbe aggiornato. Prima "Ferma" (`execution.stop`), che li annulla.
    - Da `running`, Verifica e Fatto li dà solo `execution.advance` (quando tutti i lavori sono finiti) o, dopo uno stop,
      chi riporta il progetto da `approved`."""
    if phase == row["phase"]:
        return
    if any(i["status"] == "running" for i in store.items(row["slug"])):
        raise ProjectError(409, "items_running", "Ci sono lavori in corso: ferma prima il progetto, poi cambia la fase.")
    if row["phase"] == "running" and phase in ("verify", "done"):
        raise ProjectError(409, "use_advance", f"Da In esecuzione la fase {names.PHASE_LABELS[phase]} arriva da sola quando i "
                                               f"lavori sono finiti. Per chiudere prima, ferma il progetto.")


def _change_phase(slug: str, phase: str, by: str) -> Dict[str, Any]:
    """Il cambio di fase di chi la sceglie (utente o agente), con le sue regole e sotto il lock del progetto."""
    from app.projects import execution
    with execution.project_lock(slug):
        row = _lookup(slug)
        _guard_phase_change(row, phase)
        return _move_phase(row, phase, by) if row["phase"] != phase else row


def patch(slug: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    """`PATCH /v1/projects/{slug}` (la Web UI, `by: user`): titolo, fase, repository e ramo di codice. `changes` ha solo i
    campi indicati: `code_repo` e `code_branch` a `None` scollegano. 422 `use_approve` per `approved` e `running`."""
    from app.projects import execution
    row = _lookup(slug)
    phase = changes.get("phase")
    if phase is not None:
        if phase in ("approved", "running"):
            raise ProjectError(422, "use_approve", f"La fase {names.PHASE_LABELS[phase]} si dà solo con \"Approva il piano\".")
        if phase not in names.PHASES:
            raise ProjectError(422, "bad_phase", f"Fase sconosciuta: '{phase}'.")
    fields: Dict[str, Any] = {}
    if changes.get("title") is not None:
        fields["title"] = changes["title"]
    if "code_repo" in changes:
        repo = changes["code_repo"] or None
        if repo:
            _check_repo(_client(), repo)
        fields["code_repo"] = repo
        if repo is None:
            fields["code_branch"] = None
    if "code_branch" in changes and changes["code_branch"] is not None:
        fields["code_branch"] = changes["code_branch"] or None
    if phase is not None:
        # Prima di toccare qualsiasi campo: un cambio di fase rifiutato non lascia modifiche a metà
        with execution.project_lock(slug):
            _guard_phase_change(row, phase)
    linked = any(fields.get(k, row[k]) != row[k] for k in ("code_repo", "code_branch"))
    if fields:
        row = store.update(slug, **fields)
    if phase is not None and phase != row["phase"]:
        row = _change_phase(slug, phase, "user")
    if linked:
        store.add_event(slug, "linked", {"code_repo": row["code_repo"], "code_branch": row["code_branch"]})
    return summary(row)


def approve(slug: str) -> Dict[str, Any]:
    """`POST /v1/projects/{slug}/approve` (T4B_CONTRACT, punto 4): con dei lavori nel piano il progetto va in `running` e i
    lavori partono; senza resta `approved`. 409 `already_approved` se c'è già (e non c'è niente da avviare)."""
    from app.projects import execution
    return execution.approve(slug)


def agent_set_phase(slug: str, phase: str) -> Dict[str, Any]:
    """Il tool dell'agente: solo le fasi che gli sono ammesse (`approved` la dà l'utente, `running` e `done` non si
    impostano a mano). `phase_needs_user` per le altre."""
    if phase not in names.PHASES:
        raise ProjectError(422, "bad_phase", f"Fase sconosciuta: '{phase}'. Le fasi: {', '.join(names.PHASES)}.")
    if phase not in names.AGENT_PHASES:
        raise ProjectError(422, "phase_needs_user",
                           f"La fase {names.PHASE_LABELS[phase]} la dà l'utente dalla Web UI: io posso portare il progetto "
                           f"in {', '.join(names.PHASE_LABELS[p] for p in names.AGENT_PHASES)}.")
    return summary(_change_phase(slug, phase, "agent"))


# --- I file ------------------------------------------------------------------------------------------

def read_file(slug: str, path: str) -> Dict[str, Any]:
    """`{"path", "content", "size", "etag"}` dal runner."""
    _check_path(path)
    _lookup(slug)
    return _run(lambda rc: rc.project_file(slug, path))


def file_content(slug: str, path: str) -> Optional[str]:
    """Il contenuto di un file chiesto direttamente al runner, anche di un progetto che il database non conosce ancora;
    None se il file o il progetto non ci sono. Ogni altro errore (runner fermo) si propaga."""
    try:
        return _run(lambda rc: rc.project_file(slug, path)).get("content") or ""
    except ProjectError as e:
        if e.status == 404:
            return None
        raise


def file_before(slug: str, path: str) -> Dict[str, Any]:
    """Il file com'è ora (per lo stato di prima di una scrittura): `{"exists", "content"}`. Un errore del runner si propaga."""
    try:
        data = _run(lambda rc: rc.project_file(slug, path))
    except ProjectError as e:
        if e.status == 404 and e.code == "file_not_found":
            return {"exists": False, "content": None}
        raise
    return {"exists": True, "content": data.get("content") or "", "etag": data.get("etag")}


def write_file(slug: str, path: str, content: str, by: str = "user", etag: Any = client.NO_ETAG,
               message: Optional[str] = None, allow_exit: bool = False, check_exit: bool = True,
               floor: Optional[flows.Tag] = None) -> Dict[str, Any]:
    """Scrive un file del progetto attraverso il runner (commit e push): `{"path", "etag", "commit", "created", "pushed",
    "push_error"}`. Gli errori del runner passano con il loro status e `code`. `check_exit` e `floor`: come in `create`."""
    _check_path(path)
    _lookup(slug)
    confirmed = _exit_check(slug, content, allow_exit, floor) if check_exit else None
    result = _run(lambda rc: rc.write_project_file(slug, path, content, message, etag))
    if confirmed:
        store.add_event(slug, "exit_confirmed", {**confirmed, "path": path})
    if result.get("commit"):
        store.add_event(slug, "file", {"path": path, "commit": result["commit"], "by": by})
        store.touch(slug)
    return result


def write_task_file(slug: str, path: str, content: str, task_id: str, message: str) -> bool:
    """Un file di un task esterno nel progetto (`tasks/<id>/brief.md`, `report.md`), attraverso il runner. Non ha un controllo
    delle uscite suo: il brief è già passato da quello verso `executor:*`, che ha lo stesso livello. Un errore finisce nel
    log e non fa fallire il task."""
    try:
        result = _run(lambda rc: rc.write_project_file(slug, path, content, message))
    except Exception as e:
        logger.warning(f"Task '{task_id}': '{path}' non scritto nel progetto '{slug}': {e}")
        return False
    if result.get("commit"):
        store.add_event(slug, "file", {"path": path, "commit": result["commit"], "by": "agent", "task_id": task_id})
        store.touch(slug)
    return True
