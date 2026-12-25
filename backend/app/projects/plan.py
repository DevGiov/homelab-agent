"""Il piano eseguibile di un progetto (docs/tasks/T4B_CONTRACT.md, punto 2): un elenco di lavori con le dipendenze e
l'esecutore di ciascuno (`local`, o una CLI del runner, `app.executors.clis`). Si scrive per intero (`set_plan` sostituisce tutto) e solo prima
dell'approvazione; dopo (`approved` e fasi successive) il piano è chiuso: 409 `plan_locked`, e con dei lavori `running`
non si sostituisce: 409 `items_running`. Il `title` di un lavoro è facoltativo: se manca è l'inizio della richiesta.

La validazione dà 422 `bad_plan` con il motivo in italiano, così lo legge chi ha scritto il piano (l'agente o l'utente).
Ogni lavoro porta il `tag` della chiamata che l'ha scritto: all'esecuzione un lavoro esterno esce verso la CLI con quella
etichetta (T4B_CONTRACT, decisione 3).
"""
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.executors import clis
from app.projects import names, service, store
from app.projects.service import ProjectError
from app.security import detectors, flows

logger = logging.getLogger("projects.plan")

MIN_ITEMS, MAX_ITEMS = 1, 30
MAX_TITLE, MAX_REQUEST = 200, 8000
LOCAL = "local"
MODES = ("act", "ask")
DEFAULT_MODE = "act"
LOCKED = "Il piano è approvato: per cambiarlo riporta il progetto alla fase Piano."
RUNNING = "Ci sono lavori in corso: per cambiare il piano ferma prima il progetto."
# Il titolo di un lavoro senza titolo: l'inizio della richiesta
DERIVED_TITLE = 60


def executors(listed: List[clis.Cli]) -> Tuple[str, ...]:
    """Chi può eseguire un lavoro del piano: l'agente locale e le CLI dell'elenco."""
    return (LOCAL, *(c.id for c in listed if c.id != LOCAL))


def _bad(reason: str) -> ProjectError:
    return ProjectError(422, "bad_plan", reason)


def is_locked(row: Dict[str, Any]) -> bool:
    """Dalla fase `approved` in poi il piano è chiuso."""
    return names.PHASES.index(row["phase"]) >= names.PHASES.index("approved")


def _text(item: Dict[str, Any], field: str, maximum: int, label: str) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise _bad(f"{label}: '{field}' è obbligatorio.")
    value = value.strip()
    if len(value) > maximum:
        raise _bad(f"{label}: '{field}' arriva al massimo a {maximum} caratteri.")
    return value


def derived_title(request: str) -> str:
    """Il titolo di un lavoro senza titolo: i primi caratteri della richiesta, a spazi compressi, tagliati a una parola."""
    text = " ".join(request.split())
    if len(text) <= DERIVED_TITLE:
        return text
    cut = text[:DERIVED_TITLE]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,;:.-") + "…"


def _find_cycle(deps: Dict[str, List[str]]) -> Optional[List[str]]:
    """Un ciclo di dipendenze (le chiavi, in ordine, con la prima ripetuta in fondo), o None."""
    state: Dict[str, int] = {}  # 1 = sulla strada, 2 = finito
    path: List[str] = []

    def visit(key: str) -> Optional[List[str]]:
        state[key] = 1
        path.append(key)
        for dep in deps[key]:
            if state.get(dep) == 1:
                return path[path.index(dep):] + [dep]
            if dep not in state:
                found = visit(dep)
                if found:
                    return found
        path.pop()
        state[key] = 2
        return None

    for key in deps:
        if key not in state:
            found = visit(key)
            if found:
                return found
    return None


def _clis() -> List[clis.Cli]:
    """L'elenco delle CLI per un piano. Se non se n'è mai sentito uno, lo si chiede adesso: senza runner l'errore è il suo,
    non "esecutore sconosciuto"."""
    if not clis.current():
        service._run(lambda rc: clis.remember(rc.info()))
    return clis.listed()


def validate(raw: Any) -> List[Dict[str, Any]]:
    """Le voci del piano normalizzate (`key`, `title`, `request`, `executor`, `repo`, `mode`, `depends_on`), o 422 `bad_plan`.
    Il repository di un esecutore esterno si confronta con quelli del runner (una chiamata, se serve)."""
    if not isinstance(raw, list) or not all(isinstance(i, dict) for i in raw):
        raise _bad("'items' deve essere un elenco di lavori.")
    if not MIN_ITEMS <= len(raw) <= MAX_ITEMS:
        raise _bad(f"Il piano vuole da {MIN_ITEMS} a {MAX_ITEMS} lavori (ne ha {len(raw)}).")
    # L'elenco si chiede solo se il piano ha un lavoro non locale
    known = executors(_clis()) if any(i.get("executor") != LOCAL for i in raw) else (LOCAL,)
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for position, item in enumerate(raw, start=1):
        key = item.get("key")
        label = f"Lavoro {position}"
        if not isinstance(key, str) or names.slug_problem(key):
            raise _bad(f"{label}: la chiave vuole da 2 a 63 caratteri, minuscole, cifre e '-', e non comincia con '-'.")
        label = f"Lavoro '{key}'"
        if key in seen:
            raise _bad(f"{label}: la chiave è già usata da un altro lavoro.")
        seen.add(key)
        executor = item.get("executor")
        if executor not in known:
            raise _bad(f"{label}: esecutore sconosciuto ({executor!r}). Vale uno fra: {', '.join(known)}.")
        repo = item.get("repo")
        mode = item.get("mode")
        if executor == LOCAL:
            if mode is not None and mode not in MODES:
                raise _bad(f"{label}: 'mode' vale {' o '.join(MODES)}.")
            mode, repo = mode or DEFAULT_MODE, None
        else:
            if mode is not None:
                raise _bad(f"{label}: 'mode' vale solo per l'esecutore local.")
            if not isinstance(repo, str) or not repo.strip():
                raise _bad(f"{label}: l'esecutore {executor} vuole 'repo', il repository su cui lavora.")
            repo, mode = repo.strip(), None
        depends = item.get("depends_on")
        if depends is None:
            depends = []
        if not isinstance(depends, list) or not all(isinstance(d, str) for d in depends):
            raise _bad(f"{label}: 'depends_on' è un elenco di chiavi.")
        request = _text(item, "request", MAX_REQUEST, label)
        # Il titolo è facoltativo (i modelli locali lo dimenticano): se manca si ricava dalla richiesta
        title = derived_title(request) if item.get("title") is None else _text(item, "title", MAX_TITLE, label)
        normalized.append({"key": key, "title": title, "request": request, "executor": executor, "repo": repo,
                           "mode": mode, "depends_on": list(dict.fromkeys(depends))})
    for item in normalized:
        for dep in item["depends_on"]:
            if dep == item["key"]:
                raise _bad(f"Lavoro '{item['key']}': non può dipendere da sé stesso.")
            if dep not in seen:
                raise _bad(f"Lavoro '{item['key']}': dipende da '{dep}', che non è nel piano.")
    cycle = _find_cycle({i["key"]: i["depends_on"] for i in normalized})
    if cycle:
        raise _bad(f"Le dipendenze fanno un ciclo: {' -> '.join(cycle)}.")
    repos = {i["repo"] for i in normalized if i["repo"]}
    if repos:
        rc = service._client()
        for repo in sorted(repos):
            try:
                service._check_repo(rc, repo)
            except ProjectError as e:
                if e.code != "unknown_repo":
                    raise
                raise _bad(f"Il repository '{repo}' non è fra quelli del runner.") from None
    return normalized


def items_tag(slug: str, raw: List[Dict[str, Any]]) -> List[flows.Tag]:
    """L'etichetta di ogni voce scritta dalla Web UI: il testo del lavoro, come un messaggio dell'utente, unito al
    rilevatore di segreti (come la scrittura di un file: un segreto vale `secret` e non esce mai)."""
    from app.api import agent_runner

    tags = []
    for item in raw:
        text = f"{item.get('title') or ''}\n{item.get('request') or ''}"
        tag = agent_runner._input_tag(f"project:{slug}", text, None, None, False)
        tags.append(flows.join(tag, detectors.tag_for(text, "messaggio", kinds=("secret",))))
    return tags


def view(item: Dict[str, Any]) -> Dict[str, Any]:
    """Una voce del piano come la vede il modello: senza l'etichetta."""
    return {k: item[k] for k in ("key", "title", "request", "executor", "repo", "mode", "depends_on", "status", "reason",
                                 "task_id")}


def plan_of(slug: str) -> List[Dict[str, Any]]:
    """Le voci del piano come argomenti di `set_plan`/`restore` (l'etichetta compresa): lo stato di prima di una sostituzione."""
    return [{k: i[k] for k in ("key", "title", "request", "executor", "repo", "mode", "depends_on", "tag")}
            for i in store.items(slug)]


def set_plan(slug: str, raw: Any, tag: Optional[flows.Tag] = None, by: str = "user") -> List[Dict[str, Any]]:
    """Sostituisce il piano. `tag`: l'etichetta della chiamata che lo scrive (il tool); senza, la calcola dal testo di ogni
    voce (la Web UI). Restituisce le voci nuove, con id e stato."""
    row = service._lookup(slug)
    if is_locked(row):
        raise ProjectError(409, "plan_locked", LOCKED)
    if any(i["status"] == "running" for i in store.items(slug)):
        # Un piano nuovo cancellerebbe le righe dei lavori in corso: a fine task nessuno li aggiornerebbe
        raise ProjectError(409, "items_running", RUNNING)
    clean = validate(raw)
    tags = [tag] * len(clean) if tag is not None else items_tag(slug, clean)
    for item, item_tag in zip(clean, tags, strict=True):
        item["tag"] = item_tag.to_dict()
    created = store.replace_items(slug, clean)
    store.touch(slug)
    logger.info(f"Progetto '{slug}': piano di {len(created)} lavori ({by})")
    return created


def restore(slug: str, raw: Any) -> List[Dict[str, Any]]:
    """Rimette un piano com'era (il ritorno indietro di `project_set_plan`): le voci di prima, con la loro etichetta, senza
    ripetere la validazione (il runner può non rispondere); un piano vuoto è permesso. 409 `plan_locked` se il progetto
    è stato approvato intanto."""
    row = service._lookup(slug)
    if is_locked(row):
        raise ProjectError(409, "plan_locked", LOCKED)
    # L'esecutore di un piano di prima può non essere più nell'elenco: se ne guarda solo la forma
    if not isinstance(raw, list) or not all(isinstance(i, dict) and i.get("key")
                                            and clis.ID.match(str(i.get("executor") or "")) for i in raw):
        raise _bad("Il piano da ripristinare non è valido.")
    created = store.replace_items(slug, raw)
    store.touch(slug)
    logger.info(f"Progetto '{slug}': piano ripristinato ({len(created)} lavori)")
    return created
