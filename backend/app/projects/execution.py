"""La conversazione del progetto e l'esecuzione del piano (docs/tasks/T4B_CONTRACT.md, punti 3 e 4).

- **Conversazione.** `ensure_thread` crea una sola volta la conversazione del progetto (titolo "Progetto: <titolo>", un
  messaggio introduttivo). I task che nascono lì prendono il progetto (`TaskManager.create_task`), i turni hanno una riga in
  più (`thread_instruction`), e i messaggi dell'esecuzione si scrivono lì (`post_message`).
- **Approvazione.** Solo `approve` porta un progetto in `running` (con almeno un lavoro); poi parte `advance`.
- **`advance(slug)`.** Con la fase `running` e sotto il lock del progetto avvia i lavori `planned` le cui dipendenze sono tutte
  `done` o `skipped`: un lavoro `local` è un task del nostro loop (`create_task`), uno esterno passa dalla validazione di
  `executors.service.create` con `allow_exit=True` (l'approvazione del piano vale come conferma dell'uscita, fino a `private`;
  un segreto non esce mai). Quando tutti i lavori sono `done` o `skipped` porta il progetto a `verify`.
- **La fine di un task del piano.** `task_finished` (chiamato dal `TaskManager` dove il task chiude) porta il lavoro a `done`,
  `failed` o `canceled`; un lavoro fallito ferma solo i suoi dipendenti, e `retry` o `skip` lo sbloccano.
- **Riavvio.** `recover` chiude i lavori `running` il cui task è finito e fa ripartire i progetti `running`.
"""
import logging
import threading
import time
import uuid
from typing import Any, Dict, Optional

from app.executors.service import ExecutorError
from app.memory import thread_store
from app.projects import names, plan, service, store
from app.projects.service import ProjectError
from app.security import flows
from app.tasks import store as task_store

logger = logging.getLogger("projects.execution")

THREAD_TITLE = "Progetto: {title}"
INTRO_ID = "msg_project_intro"
INTRO = ("Questa è la conversazione del progetto «{title}». Qui descrivi all'agente cosa vuoi ottenere: l'agente legge e "
         "scrive i file del progetto e può scrivere il piano dei lavori (project_set_plan). Quando il piano è pronto lo "
         "approvi dalla pagina del progetto e i lavori partono da soli, ciascuno quando i suoi precedenti sono finiti: gli "
         "esiti arrivano qui.")
INSTRUCTION = ("Questa è la conversazione del progetto {slug} (fase {phase}). Il contesto è nei file del progetto: usa "
               "project_read.")
ITEM_FOOTER = "Lavoro {key} del progetto {slug}. Il contesto è nei file del progetto (project_read)."
ALL_DONE = "Tutti i lavori del piano sono finiti: controlla il risultato e porta il progetto a Fatto."
ITEM_FAILED = "Il lavoro {title} non è riuscito: {reason}. Riprovalo o saltalo dalla pagina del progetto."
UNKNOWN_REASON = "motivo sconosciuto"
READY = ("done", "skipped")

_locks: Dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def project_lock(slug: str) -> threading.RLock:
    """Il lock del progetto: `advance`, `approve`, `stop`, `retry`, `skip`, il cambio di fase e la fine di un task non si
    accavallano."""
    with _locks_guard:
        return _locks.setdefault(slug, threading.RLock())



# --- La conversazione del progetto ---------------------------------------------------------------------

def _seed_thread(thread_id: str, row: Dict[str, Any]) -> None:
    """Il titolo e il messaggio introduttivo. L'id del messaggio è fisso: scriverlo due volte non lo raddoppia."""
    thread_store.set_thread_title(thread_id, THREAD_TITLE.format(title=row["title"]))
    thread_store.save_assistant_message(
        thread_id, {"response": INTRO.format(title=row["title"]), "sensitivity": flows.PUBLIC_TAG.to_dict()},
        ast_msg_id=INTRO_ID)


def ensure_thread(slug: str) -> str:
    """La conversazione del progetto: la crea alla prima chiamata, le altre restituiscono la stessa. 404 `project_not_found`."""
    row = service._lookup(slug)
    thread_id = row.get("thread_id")
    if not thread_id:
        candidate = f"thread_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        if store.claim_thread(slug, candidate):
            thread_id = candidate
            _seed_thread(thread_id, row)
            logger.info(f"Progetto '{slug}': conversazione '{thread_id}' creata")
        else:
            thread_id = store.get(slug)["thread_id"]
    elif not thread_store.get_thread_messages(thread_id):
        _seed_thread(thread_id, row)  # la conversazione è stata eliminata: si riapre con il suo messaggio
    return thread_id


def post_message(slug: str, text: str, tag: Optional[flows.Tag] = None) -> None:
    """Un messaggio dell'agente nella conversazione del progetto (si crea se manca). Un errore finisce nel log: non ferma
    l'esecuzione."""
    try:
        thread_id = ensure_thread(slug)
        thread_store.save_assistant_message(
            thread_id, {"response": text, "sensitivity": (tag or flows.PUBLIC_TAG).to_dict()},
            ast_msg_id=f"msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}")
    except Exception as e:
        logger.error(f"Progetto '{slug}': messaggio non scritto nella conversazione: {e}", exc_info=True)


def thread_instruction(thread_id: Optional[str]) -> Optional[str]:
    """La riga in più dei turni nella conversazione di un progetto (fase compresa); None per le altre conversazioni. Il
    contenuto dei file non si inietta: l'agente lo legge con `project_read`."""
    slug = store.slug_for_thread(thread_id)
    row = store.get(slug) if slug else None
    return INSTRUCTION.format(slug=row["slug"], phase=row["phase"]) if row else None


# --- L'approvazione ------------------------------------------------------------------------------------

def approve(slug: str) -> Dict[str, Any]:
    """`POST /v1/projects/{slug}/approve`. Da una fase prima di `approved`: con dei lavori il progetto va in `running` e parte
    `advance`, senza resta `approved`. Da `approved`: con dei lavori va in `running` (per esempio dopo `stop`), senza è
    409 `already_approved`. Da `running` in poi è sempre 409 `already_approved`."""
    with project_lock(slug):
        row = service._lookup(slug)
        has_items = bool(store.items(slug))
        position, approved = names.PHASES.index(row["phase"]), names.PHASES.index("approved")
        if position > approved or (position == approved and not has_items):
            raise ProjectError(409, "already_approved", "Il piano è già approvato.")
        target = "running" if has_items else "approved"
        service._move_phase(row, target, "user")
    if target == "running":
        advance(slug)
    return service.summary(store.get(slug))


def approve_check(slug: str) -> Dict[str, int]:
    """`GET /v1/projects/{slug}/approve-check`: cosa sta per approvare l'utente. `external`: i lavori esterni ancora da
    fare; `exits_above_internal`: quelli che riceveranno testo sopra `internal` (e non `secret`); `secrets`: quelli con un
    segreto, che non partiranno."""
    service._lookup(slug)
    items = store.items(slug)
    todo = [i for i in items if i["executor"] != plan.LOCAL and i["status"] in ("planned", "failed", "canceled")]
    labels = [flows.Tag.from_dict(i["tag"]).label for i in todo]
    return {"items": len(items), "external": len(todo),
            "exits_above_internal": sum(1 for label in labels if flows.Label.INTERNAL < label < flows.Label.SECRET),
            "secrets": sum(1 for label in labels if label == flows.Label.SECRET)}


# --- Far partire i lavori ------------------------------------------------------------------------------

def _fail_item(row: Dict[str, Any], item: Dict[str, Any], reason: str) -> None:
    store.update_item(item["id"], status="failed", reason=reason)
    post_message(row["slug"], ITEM_FAILED.format(title=item["title"], reason=reason),
                 flows.join(item["tag"], flows.tag_of(flows.Label.INTERNAL, "esito del lavoro")))


def _create_task(slug: str, item: Dict[str, Any], thread_id: str) -> Dict[str, Any]:
    """Il task del lavoro, `submitted`: un lavoro `local` è un task del nostro loop con le opzioni di default e la sicurezza
    `normal`; uno esterno passa dalla validazione degli esecutori, con l'uscita già confermata dall'approvazione del piano."""
    from app.tasks import manager

    if item["executor"] == plan.LOCAL:
        from app.api import agent_runner
        provider, model = agent_runner.turn_selection(thread_id, None, None)
        options = {"provider": provider, "model": model, "web_search": "auto", "security_mode": "auto", "execute": False}
        request = f"{item['request']}\n\n{ITEM_FOOTER.format(key=item['key'], slug=slug)}"
        return manager.create_task(thread_id, request, item["mode"] or plan.DEFAULT_MODE, options, item["tag"], project=slug,
                                   project_item=item["id"])
    from app.executors import service as executors
    # Più lavori insieme sullo stesso progetto li ha approvati l'utente con il piano (`allow_double`)
    return executors.create(thread_id, item["executor"], item["repo"], item["request"], flows.Tag.from_dict(item["tag"]),
                            allow_exit=True, project=slug, project_item=item["id"], allow_double=True)


def _start_item(row: Dict[str, Any], item: Dict[str, Any]) -> None:
    """Il lavoro diventa `running` e nasce il suo task (sotto il lock del progetto). Un errore (CLI spenta, limite
    giornaliero, segreto, runner che non risponde) lo mette in `failed` con il motivo."""
    slug = row["slug"]
    # `running` prima del task: nessun altro `advance` lo prende, e la fine del task trova il lavoro già in corso
    store.update_item(item["id"], status="running", reason=None, task_id=None)
    try:
        task = _create_task(slug, item, ensure_thread(slug))
    except (ExecutorError, ProjectError) as e:
        logger.warning(f"Progetto '{slug}': il lavoro '{item['key']}' non parte: {e.message}")
        _fail_item(row, item, e.message)
        return
    except Exception as e:
        logger.error(f"Progetto '{slug}': il lavoro '{item['key']}' non parte: {e}", exc_info=True)
        _fail_item(row, item, str(e))
        return
    store.update_item(item["id"], task_id=task["task_id"])
    logger.info(f"Progetto '{slug}': il lavoro '{item['key']}' è il task '{task['task_id']}' ({item['executor']})")


def advance(slug: str) -> None:
    """Fa andare avanti il piano di un progetto `running` (con una fase diversa non fa niente): avvia i lavori pronti, poi
    chiama lo scheduler; se tutti i lavori sono finiti porta il progetto a `verify`."""
    from app.tasks import manager

    with project_lock(slug):
        row = store.get(slug)
        if row is None or row["phase"] != "running":
            return
        items = store.items(slug)
        status = {i["key"]: i["status"] for i in items}
        for item in items:
            if item["status"] == "planned" and all(status.get(dep) in READY for dep in item["depends_on"]):
                _start_item(row, item)
        if items and all(i["status"] in READY for i in store.items(slug)):
            service._move_phase(row, "verify", "agent")
            post_message(slug, ALL_DONE)
    # Lo scheduler fuori dal lock del progetto: i suoi posti hanno un lock loro, e chiude task che chiamano `task_finished`
    manager.schedule()


# --- La fine di un task --------------------------------------------------------------------------------

def task_finished(task: Dict[str, Any]) -> None:
    """Il task di un lavoro del piano è finito (`TaskManager`): il lavoro diventa `done` (poi `advance`), `failed` (con un
    messaggio nella conversazione) o `canceled` (nessun messaggio). Un lavoro che non è più `running` per quel task (fermato
    dall'utente, piano cambiato) resta com'è."""
    item_id = task.get("project_item")
    item = store.get_item(item_id) if item_id else None
    if item is None:
        return
    slug = item["slug"]
    with project_lock(slug):
        item = store.get_item(item_id)
        if item is None or item["status"] != "running" or item["task_id"] not in (None, task["task_id"]):
            return
        if task["status"] == task_store.COMPLETED:
            store.update_item(item_id, status="done", reason=None, task_id=task["task_id"])
        elif task["status"] == task_store.CANCELED:
            store.update_item(item_id, status="canceled", task_id=task["task_id"])
        else:
            store.update_item(item_id, status="failed", reason=task["status_reason"] or UNKNOWN_REASON, task_id=task["task_id"])
            post_message(slug, ITEM_FAILED.format(title=item["title"], reason=task["status_reason"] or UNKNOWN_REASON),
                         flows.join(item["tag"], flows.tag_of(flows.Label.INTERNAL, "esito del lavoro")))
            logger.info(f"Progetto '{slug}': il lavoro '{item['key']}' è fallito")
    if task["status"] == task_store.COMPLETED:
        advance(slug)


# --- Le azioni dell'utente -----------------------------------------------------------------------------

def _item_of(slug: str, item_id: str) -> Dict[str, Any]:
    item = store.get_item(item_id)
    if item is None or item["slug"] != slug:
        raise ProjectError(404, "item_not_found", f"Il lavoro '{item_id}' non è nel progetto '{slug}'.")
    return item


def _require_running(row: Dict[str, Any]) -> None:
    if row["phase"] not in ("running", "verify"):
        raise ProjectError(409, "not_running", "Il progetto non è in esecuzione: i lavori si riprovano e si saltano solo "
                                               "con la fase In esecuzione o Verifica.")


def retry(slug: str, item_id: str) -> Dict[str, Any]:
    """Un lavoro `failed` o `canceled` torna `planned`; con la fase `verify` il progetto torna `running`. Poi `advance`."""
    with project_lock(slug):
        row = service._lookup(slug)
        _require_running(row)
        item = _item_of(slug, item_id)
        if item["status"] not in ("failed", "canceled"):
            raise ProjectError(409, "item_not_retryable", "Si riprova solo un lavoro fallito o annullato.")
        store.update_item(item_id, status="planned", reason=None)
        if row["phase"] == "verify":
            service._move_phase(row, "running", "user")
    advance(slug)
    return store.get_item(item_id)


def skip(slug: str, item_id: str) -> Dict[str, Any]:
    """Un lavoro `planned`, `failed` o `canceled` diventa `skipped` (i suoi dipendenti possono partire). Poi `advance`."""
    with project_lock(slug):
        row = service._lookup(slug)
        _require_running(row)
        item = _item_of(slug, item_id)
        if item["status"] not in ("planned", "failed", "canceled"):
            raise ProjectError(409, "item_not_skippable", "Si salta solo un lavoro da fare, fallito o annullato.")
        store.update_item(item_id, status="skipped", reason=None)
    advance(slug)
    return store.get_item(item_id)


def stop(slug: str) -> Dict[str, Any]:
    """`POST /v1/projects/{slug}/stop`: annulla i task dei lavori `running` (che diventano `canceled`) e riporta la fase a
    `approved`; per ripartire si chiama `approve`. 409 `not_running` se il progetto non è `running`."""
    from app.tasks import manager

    with project_lock(slug):
        row = service._lookup(slug)
        if row["phase"] != "running":
            raise ProjectError(409, "not_running", "Il progetto non è in esecuzione.")
        running = [i for i in store.items(slug) if i["status"] == "running"]
        # La fase e i lavori prima dei task: la loro fine non fa partire niente e non cambia i lavori già annullati
        service._move_phase(row, "approved", "user")
        for item in running:
            store.update_item(item["id"], status="canceled", reason=None)
    for item in running:
        if item["task_id"]:
            try:
                manager.get_manager().cancel(item["task_id"])
            except (manager.TaskCommandError, LookupError) as e:
                logger.info(f"Progetto '{slug}': il task '{item['task_id']}' non si annulla ({e})")
    return service.summary(store.get(slug))


# --- Il riavvio ----------------------------------------------------------------------------------------

def recover() -> None:
    """All'avvio. I lavori `running` il cui task è finito si chiudono come da `task_finished`; poi `advance` su ogni
    progetto `running`. Un lavoro `running` senza task (il servizio si è fermato prima di crearlo) torna `planned`."""
    for item in store.running_items():
        task = task_store.get(item["task_id"]) if item["task_id"] else None
        if not item["task_id"]:
            store.update_item(item["id"], status="planned")
        elif task is None:
            store.update_item(item["id"], status="failed", reason="il task del lavoro non esiste più")
        elif task["status"] in task_store.FINISHED:
            task_finished(task)
    for slug in store.running_projects():
        try:
            advance(slug)
        except Exception as e:
            logger.error(f"Progetto '{slug}': ripresa non riuscita: {e}", exc_info=True)
