"""Esecuzione del grafo LangGraph per le richieste API (sincrona e in streaming)."""
import contextvars
import inspect
import json
import logging
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from app.agent import context_usage, turn_checkpoints
from app.agent.graph import build_graph, get_checkpointer
from app.agent.llm_calls import (
    channel_style_var,
    rich_answer_var,
    stream_queue,
    stream_reasoning_phase_count,
    turn_instruction_var,
)
from app.agent.nodes.respond import INTERRUPTED_NOTE, respond_node
from app.agent.stream_session import (
    SSE_HEADERS,
    StreamSession,
    create_session,
    current_session_var,
    get_session,
    iter_sse,
    remove_session,
)
from app.agent.turn_resume import meta_of, resume_checkpoint
from app.api.deps import refuse_incognito, stops_listening
from app.api.schemas import (
    ChatResponse,
)
from app.channels.base import VOICE
from app.devices import origin
from app.llm import providers
from app.mcp.images import arrived as images_arrived
from app.memory import chat_modes, incognito_store, thread_store
from app.observability.turns import observe_turn
from app.projects import execution as project_execution
from app.security import detectors, flows, provider_grant
from app.security.flows import Tag
from app.trips import horizon
from app.ui import blocks, choices, surfaces
from app.users import roles as user_roles

logger = logging.getLogger("api")


@lru_cache(maxsize=1)
def get_app_graph():
    """Grafo compilato condiviso dalle richieste API."""
    return build_graph()


@lru_cache(maxsize=1)
def get_incognito_graph():
    return build_graph(persistent=False)


def turn_selection(thread_id: Optional[str], provider: Optional[str], model: Optional[str]) -> Tuple[str, Optional[str]]:
    """Provider e modello di un turno (docs/providers/PROVIDERS_DESIGN.md, 5.8.6). Senza né provider né modello, una
    conversazione esistente continua con la coppia salvata con lei (anche un canale che prosegue un thread); altrimenti,
    o senza coppia salvata, vale il provider predefinito."""
    if not provider and not model:
        provider, model = thread_store.saved_thread_model(thread_id)
    return provider or providers.default_provider_name(), model


def _turn_model(provider: str, model: Optional[str]) -> Optional[str]:
    """Il modello da mostrare per il turno: quello scelto, altrimenti il predefinito del provider del turno."""
    if model:
        return model
    try:
        return providers.default_model_name(provider)
    except providers.ProviderUnavailableError:
        return None


def _chat_response(final_state: dict, thread_id: str, force_mode: Optional[str], provider: str, model: Optional[str],
                   security_mode: str, sess) -> ChatResponse:
    plan_dict = final_state.get("plan", {})
    plan_dict = plan_dict if isinstance(plan_dict, dict) else {}
    return ChatResponse(
        thread_id=thread_id,
        mode=final_state.get("mode", force_mode or "plan"),
        provider=provider,
        model=_turn_model(provider, model),
        response=final_state.get("final_response", ""),
        error=final_state.get("error"),
        isError=bool(final_state.get("error")),
        tool_used=plan_dict.get("tool_name"),
        plan_steps=plan_dict.get("plan_steps"),
        plan_structure=final_state.get("plan_structure") or plan_dict.get("plan_structure"),
        execution_trace=final_state.get("execution_trace") or plan_dict.get("execution_log"),
        ui_blocks=blocks.public(blocks.stored_blocks(final_state.get("execution_trace") or plan_dict.get("execution_log")))
        or None,
        rollback_trace=final_state.get("rollback_trace"),
        reasoning_content=final_state.get("reasoning_content"),
        web_prefetch=final_state.get("web_prefetch_metadata") or final_state.get("web_prefetch_data"),
        metrics=sess.get_metrics(),
        thread_title=thread_store.get_thread_title(thread_id),
        approval_required=final_state.get("approval_required"),
        request_id=final_state.get("request_id"),
        approval_prompt=final_state.get("approval_prompt"),
        command_preview=final_state.get("command_preview"),
        command_prefix=final_state.get("command_prefix"),
        risk_reason=final_state.get("risk_reason"),
        expires_at=final_state.get("expires_at"),
        question=_question(final_state),
        auto_review=final_state.get("auto_review"),
        security_mode=final_state.get("security_mode", security_mode),
        sensitivity=flows.join(final_state.get("tag")).to_dict(),
        fallbacks=list(sess.fallbacks) or None,
        memory_withheld=final_state.get("memory_withheld"),
        task=final_state.get("delegated_task"),
        incognito_lost=sess.incognito_lost or None,
    )


def _question(state: Dict[str, Any]) -> Optional[str]:
    """La domanda della richiesta che ha sospeso il turno: sta nel passo della traccia che la porta."""
    if not state.get("approval_required"):
        return None
    trace = state.get("execution_trace") or []
    return next((step.get("question") for step in reversed(trace) if isinstance(step, dict) and step.get("approval_required")), None)


def _input_tag(thread_id: str, task: str, images: Optional[List[str]], sensitivity: Optional[str], incognito: bool) -> Tag:
    """Tag del messaggio dell'utente: il livello della conversazione (salvato con il thread se l'utente lo sceglie
    ora), alzato dai rilevatori; le immagini allegate possono contenere testo scritto da altri.

    Un segreto che l'utente scrive lui stesso resta `private` (lo vede il modello locale, non esce): `secret` è per i
    segreti che il codice tiene fuori da ogni prompt."""
    if user_roles.current() is not None:
        # Ciò che scrive un ospite è contenuto di altri; niente si legge dalla memoria o dal database
        found = detectors.tag_for(task or "", "messaggio", [])
        if found.label == flows.Label.SECRET:
            found = flows.Tag(flows.Label.PRIVATE, found.untrusted, found.reasons)
        return flows.join(flows.tag_of(flows.Label.PUBLIC, "ospite", untrusted=True), found)
    if sensitivity and not incognito:
        previous = thread_store.get_thread_sensitivity(thread_id)
        if previous != sensitivity:
            thread_store.set_thread_sensitivity(thread_id, sensitivity)
            logger.info(f"Livello del thread '{thread_id}': {previous or 'public'} -> {sensitivity}")
    level = sensitivity or incognito_store.level(thread_id) or thread_store.get_thread_sensitivity(thread_id) or "public"
    floor = flows.tag_of(level, f"conversazione:{level}") if level != "public" else flows.PUBLIC_TAG
    try:
        from app.memory import facts
        persons = [e["name"] for e in facts.list_entities(entity_type="person") if e.get("name")]
    except Exception:
        persons = []
    found = detectors.tag_for(task or "", "messaggio", persons)
    if found.label == flows.Label.SECRET:
        found = flows.Tag(flows.Label.PRIVATE, found.untrusted, found.reasons)
    image_tag = flows.tag_of(flows.Label.PUBLIC, "immagine", untrusted=True) if images else None
    return flows.join(floor, found, image_tag)


def _incognito_message(thread_id: str, task: str, tag: Tag, sensitivity: Optional[str], keep: Optional[int],
                       chosen: bool = False) -> bool:
    """Il messaggio dell'utente di un turno in incognito, in memoria, dopo i `keep` che restano (`incognito_keep`). True se
    il server ne ha meno di `keep` (`incognito_lost` della risposta)."""
    lost = incognito_store.truncate(thread_id, keep)
    incognito_store.add(thread_id, "user", task, tag=tag.to_dict(), chosen=chosen)
    if sensitivity:
        incognito_store.set_level(thread_id, sensitivity)
    return lost


def _incognito_answer(thread_id: str, sess: StreamSession, resp: ChatResponse) -> None:
    """La risposta di un turno in incognito, in memoria; di un turno fermato, il testo già scritto con la nota dello stop.
    Un errore non si tiene: il client non lo conta tra i messaggi (`incognito_keep`). Non fa nulla per un turno normale o
    per una conversazione eliminata. Si chiama con il lock del thread."""
    if not sess.incognito or sess.deleted or not incognito_store.has(thread_id):
        return
    text = (resp.response or "").strip()
    if sess.is_stopped() and text != INTERRUPTED_NOTE:
        text = f"{text}\n\n{INTERRUPTED_NOTE}" if text and not resp.isError else INTERRUPTED_NOTE
    elif resp.isError:
        return
    incognito_store.add(thread_id, "assistant", text, tag=flows.join(resp.sensitivity).to_dict(), mode=resp.mode,
                        tool_used=resp.tool_used, ui_blocks=blocks.stored_blocks(resp.execution_trace),
                        awaiting=bool(resp.approval_required), trips=horizon.trips_in(resp.execution_trace),
                        tool_images=images_arrived(resp.execution_trace))


def _resolve_choice(thread_id: str, choice: Optional[Tuple[str, str]], incognito: bool) -> Optional[choices.Choice]:
    """Il pulsante scelto, dal blocco salvato in questa conversazione (`(block_id, option_id)`): 404 se non c'è, 409 se la
    conversazione è andata avanti. Si chiama con il lock del thread, dopo aver visto che non ci sono turni in corso."""
    if choice is None:
        return None
    rows = (incognito_store if incognito else thread_store).choice_rows(thread_id)
    try:
        return choices.resolve(rows, *choice)
    except choices.ChoiceError as e:
        raise HTTPException(status_code=e.status, detail=choices.detail(e.code)) from e


# --- Coda dei messaggi per thread (T0, ISS-41) -----------------------------------------------------------------
# Un thread ha al massimo un turno alla volta. Un messaggio che arriva a turno in corso aspetta in memoria (non è
# salvato nella conversazione finché il suo turno non parte, così la cronologia resta utente 1, agente 1, utente 2...).
# Ogni stato di un thread (turno in corso, coda) si legge e si cambia sotto il lock del thread; ogni percorso che
# esegue un turno chiude con `_finish_turn`, che sotto lo stesso lock avvia il primo della coda: finché la coda ha
# messaggi nessun messaggio nuovo può partire prima di loro.

MAX_QUEUED_PER_THREAD = 5


class ThreadBusyError(Exception):
    """`start_turn` su un thread che ha già un turno in corso: chi vuole accodare usa `submit_turn`."""


@dataclass(eq=False)
class QueuedTurn:
    """Un messaggio in coda con gli argomenti con cui è stato mandato (modalità, modello, provider, immagini, ...)."""
    queue_id: str
    thread_id: str
    task: str
    images: Optional[List[str]]
    created_at: str
    position: int  # da 1, al momento dell'accodamento
    options: Dict[str, Any] = field(default_factory=dict)  # gli altri argomenti di `start_turn`
    session: Optional[StreamSession] = None
    removed: bool = False
    _started: threading.Event = field(default_factory=threading.Event)

    def wait_started(self, timeout: Optional[float] = None) -> Optional[StreamSession]:
        """Blocca fino alla partenza del turno e ne restituisce la sessione; None se il messaggio è stato tolto dalla
        coda, se il turno non è riuscito a partire o se scade il timeout."""
        self._started.wait(timeout)
        return self.session

    def settled(self) -> bool:
        """Il messaggio non è più in attesa: il turno è partito, oppure non partirà."""
        return self._started.is_set()


@dataclass
class Submission:
    """Esito di `submit_turn`: il turno è partito (`session`) oppure il messaggio aspetta in coda (`queued`)."""
    session: Optional[StreamSession] = None
    queued: Optional[QueuedTurn] = None


_locks_guard = threading.Lock()
_thread_locks: Dict[str, threading.RLock] = {}
_running: Dict[str, StreamSession] = {}  # il turno in corso di ogni thread, fino alla chiusura (anche dopo uno stop)
_queues: Dict[str, List[QueuedTurn]] = {}
_deletion_lock = threading.Lock()
_deleting: List[Optional[str]] = []  # le conversazioni che si stanno eliminando (None: tutte)


def _thread_lock(thread_id: str) -> threading.RLock:
    with _locks_guard:
        lock = _thread_locks.get(thread_id)
        if lock is None:
            lock = _thread_locks[thread_id] = threading.RLock()
        return lock


def _turn_in_progress(thread_id: str) -> bool:
    """Un turno è in corso se è registrato come tale (resta tale finché il lavoratore non chiude, anche dopo uno
    stop) o se il registro delle sessioni ne ha una attiva."""
    if thread_id in _running:
        return True
    sess = get_session(thread_id)
    return bool(sess and sess.is_active())


def _begin_turn(thread_id: str, sess: StreamSession, incognito: bool = False) -> None:
    sess.incognito = incognito
    _running[thread_id] = sess


def thread_has_active_turn(thread_id: Optional[str]) -> bool:
    return bool(thread_id) and _turn_in_progress(thread_id)


def _finish_turn(thread_id: str, sess: StreamSession) -> None:
    """La chiusura di ogni turno (lavoratore di `start_turn`, di `start_turn_resume`, turno sincrono): toglie il turno
    dai registri e, sotto il lock del thread, avvia il primo messaggio in coda. Chi arriva in quel momento trova già il
    turno nuovo attivo e si mette in fondo alla coda."""
    with _thread_lock(thread_id):
        if _running.get(thread_id) is sess:
            del _running[thread_id]
            if sess.deleted and not sess.incognito:  # il grafo può aver scritto il suo stato anche dopo
                get_checkpointer().delete_thread(thread_id)
        # Di un incognito eliminato o scaduto non resta la sessione, che ha domanda e risposta
        if sess.incognito and get_session(thread_id) is sess and not incognito_store.has(thread_id):
            remove_session(thread_id)
        if thread_id in _running:
            return
        pending = _queues.get(thread_id)
        while pending:
            item = pending.pop(0)
            if not pending:
                _queues.pop(thread_id, None)
            try:
                item.session = start_turn(item.task, thread_id, **item.options)
            except Exception as e:
                logger.error(f"Messaggio in coda '{item.queue_id}' del thread '{thread_id}' non partito: {e}", exc_info=True)
                item._started.set()
                continue
            item._started.set()
            return


def queued_turns(thread_id: str) -> List[Dict[str, Any]]:
    """I messaggi in coda del thread, nell'ordine di partenza."""
    with _thread_lock(thread_id):
        return [{"queue_id": q.queue_id, "task": q.task, "created_at": q.created_at, "images": len(q.images or [])}
                for q in _queues.get(thread_id, [])]


def thread_state(thread_id: str) -> Tuple[Optional[StreamSession], List[Dict[str, Any]]]:
    """Sessione del thread e messaggi in coda letti insieme, sotto il lock: il passaggio da un turno al primo della coda
    avviene sotto lo stesso lock, quindi chi legge non vede mai "nessun turno attivo e coda vuota" a metà passaggio."""
    with _thread_lock(thread_id):
        return get_session(thread_id), queued_turns(thread_id)


def queued_count(thread_id: str) -> int:
    with _thread_lock(thread_id):
        return len(_queues.get(thread_id, []))


def remove_queued(thread_id: str, queue_id: str) -> bool:
    """Toglie un messaggio dalla coda. False se non c'è più (già partito o già tolto): chi lo aspetta riceve None."""
    with _thread_lock(thread_id):
        pending = _queues.get(thread_id, [])
        item = next((q for q in pending if q.queue_id == queue_id), None)
        if item is None:
            return False
        pending.remove(item)
        if not pending:
            _queues.pop(thread_id, None)
        item.removed = True
        item._started.set()
        return True


def withdraw(submission: Submission) -> None:
    """Toglie dalla coda un messaggio mandato con `submit_turn`, o ferma il suo turno."""
    queued, session = submission.queued, submission.session
    if queued is not None and not remove_queued(queued.thread_id, queued.queue_id):
        session = queued.session
    if session is not None and session.is_active():
        stop_turn(session.thread_id)


@contextmanager
def deleting(thread_id: Optional[str] = None):
    """Racchiude l'eliminazione di una conversazione (o di tutte, senza `thread_id`): il turno in corso si ferma
    (`forget_thread`) e finché dura non ne riparte uno sospeso. Dopo, il sospeso non c'è più (`close_for_deleted`)."""
    with _deletion_lock:
        _deleting.append(thread_id)
    try:
        forget_thread(thread_id)
        yield
    finally:
        with _deletion_lock:
            _deleting.remove(thread_id)


def forget_thread(thread_id: Optional[str] = None) -> None:
    """La conversazione (o tutte, senza `thread_id`) sta per essere eliminata: via i messaggi in coda, e il turno in corso si
    ferma senza più scrivere niente. Senza, la sua risposta la farebbe ricomparire."""
    clear_queue(thread_id)
    for tid in [thread_id] if thread_id else list(_running):
        with _thread_lock(tid):
            sess = _running.get(tid)
            if sess is not None:
                sess.deleted = True
                if sess.is_active():
                    sess.stop()


def clear_queue(thread_id: Optional[str] = None) -> int:
    """Toglie tutti i messaggi in coda di un thread (o di tutti, senza `thread_id`): si usa quando la conversazione viene
    eliminata, così un messaggio in coda non parte dopo su un thread che non esiste più. Restituisce quanti ne ha tolti."""
    ids = [thread_id] if thread_id else list(_queues)
    removed = 0
    for tid in ids:
        with _thread_lock(tid):
            for item in _queues.pop(tid, []):
                item.removed = True
                item._started.set()
                removed += 1
    return removed


def discard_incognito(thread_id: str) -> None:
    """Elimina subito una conversazione in incognito: via i suoi messaggi in coda, il turno in corso si ferma senza
    scrivere, e con i messaggi vanno richieste, permessi e la sessione del turno. Se non c'è, non fa nulla."""
    with _thread_lock(thread_id):
        for item in [q for q in _queues.get(thread_id, []) if q.options.get("incognito")]:
            remove_queued(thread_id, item.queue_id)
        sess = _running.get(thread_id)
        if sess is not None and sess.incognito:
            sess.deleted = True
            if sess.is_active():
                sess.stop()
        last = get_session(thread_id)
        if last is not None and last.incognito:  # anche finita, resterebbe per chi si riaggancia
            remove_session(thread_id)
        incognito_store.delete(thread_id)


def submit_turn(task: str, thread_id: Optional[str], *args, **kwargs) -> Submission:
    """Il punto d'ingresso dei messaggi (stessi argomenti di `start_turn`). Se il thread è libero il turno parte subito;
    se ha un turno in corso, o messaggi che aspettano, il messaggio va in coda (al massimo `MAX_QUEUED_PER_THREAD`: oltre,
    429 `queue_full`). Controllo e creazione della sessione avvengono sotto il lock del thread."""
    effective_thread_id = thread_id or thread_store.new_thread_id()
    options = dict(_START_TURN_SIGNATURE.bind(task, effective_thread_id, *args, **kwargs).arguments)
    options.pop("task"), options.pop("thread_id")
    with _thread_lock(effective_thread_id):
        if not options.get("incognito"):
            refuse_incognito(effective_thread_id)  # prima di accodare
        pending = _queues.get(effective_thread_id)
        if pending or _turn_in_progress(effective_thread_id):
            # Una scelta non si accoda: quando partirebbe, la conversazione sarebbe già andata avanti
            if options.get("choice"):
                raise HTTPException(status_code=409, detail=choices.detail("thread_busy"))
            pending = _queues.setdefault(effective_thread_id, [])
            if len(pending) >= MAX_QUEUED_PER_THREAD:
                raise HTTPException(status_code=429, detail={"code": "queue_full"})
            item = QueuedTurn(
                queue_id=f"q_{uuid.uuid4().hex[:12]}", thread_id=effective_thread_id, task=task, images=options.get("images"),
                created_at=datetime.now(timezone.utc).isoformat(), position=len(pending) + 1, options=options)
            pending.append(item)
            return Submission(queued=item)
        return Submission(session=start_turn(task, effective_thread_id, **options))


def start_turn_resume(checkpoint: dict, request_id: str, approved: bool) -> str:
    """Riprende in background il turno sospeso su `request_id`, nella sessione di streaming del suo thread (la UI ci si
    aggancia con /v1/threads/{id}/stream), e salva la risposta come per un turno normale. Restituisce il thread."""
    meta = meta_of(checkpoint)
    thread_id, mode, model = meta["thread_id"], meta.get("mode"), meta.get("model")
    # Un turno salvato prima dei provider per richiesta non ha il suo: vale il predefinito
    provider = meta.get("provider") or providers.default_provider_name()
    incognito, security_mode = meta.get("incognito", False), meta.get("security_mode", "auto")
    # `_deletion_lock`: chi passa il controllo è già tra i turni in corso quando un'eliminazione va a fermarli
    with _thread_lock(thread_id), _deletion_lock:
        if _turn_in_progress(thread_id):
            raise HTTPException(status_code=409, detail="La chat ha un altro turno in corso: fermalo o aspetta che finisca.")
        if thread_id in _deleting or None in _deleting or not turn_checkpoints.delete(request_id):
            raise HTTPException(status_code=410, detail={
                "code": "expired", "message": "La conversazione è stata eliminata: l'azione non è stata eseguita."})
        # La risposta prende il posto della richiesta, se nel frattempo l'utente non ha scritto altro
        replaces = None if incognito else thread_store.last_request_message(thread_id, request_id)
        sess = create_session(thread_id, task=meta.get("task", ""), mode=mode)
        sess.provider_grant = provider_grant.grant(provider, meta.get("provider_grant"))
        _begin_turn(thread_id, sess, incognito)

    def worker():
        chat_modes.incognito_var.set(incognito)
        stream_queue.set(sess)
        stream_reasoning_phase_count.set(0)
        current_session_var.set(sess)
        turn_instruction_var.set(project_execution.thread_instruction(thread_id))
        providers.turn_provider_var.set(provider)
        context_usage.begin_turn(sess, model, meta.get("task", ""))
        try:
            with observe_turn(thread_id, "chat", stopped=sess.is_stopped,
                              answered_at=lambda: sess.first_answer_at) as turn:
                turn.mode = mode
                result = resume_checkpoint(checkpoint, request_id, approved)
                state = {"task": meta.get("task", ""), "thread_id": thread_id, "mode": mode, "provider": provider,
                         "model": model, "incognito": incognito, "security_mode": security_mode, **result}
                state.update(respond_node(state))
            resp = _chat_response(state, thread_id, mode, provider, model, security_mode, sess)
            _save_answer(thread_id, sess, resp, replaces)
            sess.put({"type": "final", "response": resp.model_dump(), "queued_next": queued_count(thread_id) > 0,
                      **({"replaces_message_id": replaces} if replaces else {})})
        except Exception as e:
            logger.error(f"Ripresa del turno dopo l'approvazione '{request_id}' non riuscita: {e}", exc_info=True)
            _save_note(thread_id, sess, {"response": f"[Errore durante la ripresa: {str(e)}]", "error": True}, replaces)
            sess.put({"type": "error", "error": str(e)})
        finally:
            sess.put(None)
            _finish_turn(thread_id, sess)

    threading.Thread(target=contextvars.copy_context().run, args=(worker,), daemon=True).start()
    return thread_id


def run_agent_flow(task: str, thread_id: Optional[str], force_mode: Optional[str] = None, execute: bool = False, reasoning_effort: Optional[str] = None, model: Optional[str] = None, incognito: bool = False, web_search: Union[str, bool] = "auto", images: Optional[List[str]] = None, security_mode: str = "auto", sensitivity: Optional[str] = None, provider: Optional[str] = None, *, isolated: Optional[bool] = None, clean: Optional[bool] = None, incognito_keep: Optional[int] = None, choice: Optional[Tuple[str, str]] = None) -> ChatResponse:
    """Turno sincrono. `provider`: quello della richiesta (turn_selection); vale per tutte le chiamate del turno.

    Su un thread occupato (un turno in corso o messaggi in coda) risponde 409 `thread_busy`: una richiesta sincrona non si accoda."""
    provider, model = turn_selection(thread_id, provider, model)
    effective_thread_id = thread_id or thread_store.new_thread_id()
    with _thread_lock(effective_thread_id):
        if _turn_in_progress(effective_thread_id) or _queues.get(effective_thread_id):
            raise HTTPException(status_code=409, detail={"code": "thread_busy"})
        if not incognito:
            refuse_incognito(effective_thread_id)
        chosen = _resolve_choice(effective_thread_id, choice, incognito)
        if chosen:
            task, incognito_keep = chosen.label, None
        if not incognito:
            chat_modes.set_modes(effective_thread_id, isolated=isolated, clean=clean)
        sess = create_session(effective_thread_id, task=task, mode=force_mode)
        _begin_turn(effective_thread_id, sess, incognito)
    token = chat_modes.incognito_var.set(incognito)
    try:
        return _run_sync_turn(sess, task, effective_thread_id, force_mode, execute, reasoning_effort, model, incognito,
                              web_search, images, security_mode, sensitivity, provider, incognito_keep, chosen)
    finally:
        chat_modes.incognito_var.reset(token)
        # Un turno sincrono non ha un `final` da consegnare: chiude la sessione come il lavoratore dello streaming
        sess.put(None)
        remove_session(effective_thread_id)
        _finish_turn(effective_thread_id, sess)


def _run_sync_turn(sess: StreamSession, task: str, effective_thread_id: str, force_mode: Optional[str], execute: bool,
                   reasoning_effort: Optional[str], model: Optional[str], incognito: bool, web_search: Union[str, bool],
                   images: Optional[List[str]], security_mode: str, sensitivity: Optional[str], provider: str,
                   incognito_keep: Optional[int] = None, chosen: Optional[choices.Choice] = None) -> ChatResponse:
    graph_task = task.strip() if task else ""
    if not graph_task and images:
        graph_task = "Analizza e descrivi l'immagine allegata."

    initial_state = {
        "task": graph_task,
        "images": images,
        "thread_id": effective_thread_id,
        "force_mode": force_mode,
        "reasoning_effort": reasoning_effort,
        "provider": provider,
        "model": model,
        "execute": execute,
        "web_search": web_search,
        "web_prefetch_data": None,
        "web_prefetch_metadata": None,
        "memory_context": None,
        "mode": "",
        "plan": {},
        "tool_result": None,
        "final_response": "",
        "incognito": incognito,
        "security_mode": security_mode,
        "device": None,  # lo stato resta salvato: una conversazione di un dispositivo continuata da qui non lo è più
        "request_choice": {"untrusted": chosen.untrusted} if chosen else None,
    }
    input_tag = flows.join(_input_tag(effective_thread_id, graph_task, images, sensitivity, incognito),
                           chosen.tag() if chosen else None)
    initial_state["tag"] = input_tag.to_dict()

    # Salva immediatamente il messaggio dell'utente nello store SQLite
    # Il titolo generato nasce dal testo dell'utente: un messaggio di sole immagini tiene quello provvisorio
    title_prompt = (task or "").strip()
    needs_title_generation = False
    if incognito:
        sess.incognito_lost = _incognito_message(effective_thread_id, graph_task, input_tag, sensitivity, incognito_keep,
                                                 chosen=chosen is not None)
    else:
        thread_store.save_user_message(effective_thread_id, task, images=images, sensitivity=input_tag.label.key, tag=input_tag,
                                       choice=chosen.saved() if chosen else None)
        thread_store.set_thread_model(effective_thread_id, provider, model)
        if not thread_store.get_thread_title(effective_thread_id):
            provisional_title = task.strip()[:35] if (task and task.strip()) else ("Analisi immagine" if images else "Nuova conversazione")
            thread_store.set_thread_title(effective_thread_id, provisional_title)
            needs_title_generation = bool(title_prompt)
        elif title_prompt and thread_store.title_is_provisional(effective_thread_id):
            needs_title_generation = True

    cfg = {"configurable": {"thread_id": effective_thread_id}}
    session_token = current_session_var.set(sess)
    provider_token = providers.turn_provider_var.set(provider)
    context_usage.begin_turn(sess, model, graph_task)
    instruction_token = turn_instruction_var.set(project_execution.thread_instruction(effective_thread_id))
    try:
        with observe_turn(effective_thread_id, "chat", stopped=sess.is_stopped) as turn:
            final_state = (get_incognito_graph() if incognito else get_app_graph()).invoke(initial_state, config=cfg)
            turn.mode = final_state.get("mode")

        resp = _chat_response(final_state, effective_thread_id, force_mode, provider, model, security_mode, sess)

        with _thread_lock(effective_thread_id):
            _incognito_answer(effective_thread_id, sess, resp)
        # Salva la risposta dell'assistente nello store SQLite solo se non in modalità incognito. Un turno fermato senza
        # nulla di prodotto ha come risposta la nota che `stop_turn` ha già salvato
        if not (sess.is_stopped() and resp.response == INTERRUPTED_NOTE):
            with _thread_lock(effective_thread_id):
                if sess.keep:
                    thread_store.save_assistant_message(effective_thread_id, resp.model_dump())
            if sess.keep and needs_title_generation:
                threading.Thread(
                    target=thread_store.generate_and_save_title,
                    args=(effective_thread_id, title_prompt, model, input_tag, provider),
                    daemon=True
                ).start()

        return resp
    except Exception as e:
        with _thread_lock(effective_thread_id):
            if sess.keep:
                thread_store.save_assistant_message(effective_thread_id, {"response": f"[Errore durante l'esecuzione: {str(e)}]", "error": True})
        raise HTTPException(status_code=500, detail=f"Graph execution failed: {str(e)}") from e
    finally:
        providers.turn_provider_var.reset(provider_token)
        turn_instruction_var.reset(instruction_token)
        current_session_var.reset(session_token)



def start_turn(task: str, thread_id: Optional[str], force_mode: Optional[str] = None, execute: bool = False, reasoning_effort: Optional[str] = None, model: Optional[str] = None, incognito: bool = False, web_search: Union[str, bool] = "auto", images: Optional[List[str]] = None, security_mode: str = "auto", sensitivity: Optional[str] = None, *, channel: Optional[str] = None, channel_chat: Optional[str] = None, extra_tag: Optional[Tag] = None, style_hint: Optional[str] = None, provider: Optional[str] = None, delegation: Optional[str] = None, grant: Optional[List[str]] = None, isolated: Optional[bool] = None, clean: Optional[bool] = None, incognito_keep: Optional[int] = None, device: Optional[Dict[str, str]] = None, choice: Optional[Tuple[str, str]] = None) -> StreamSession:
    """Avvia un turno senza il trasporto HTTP: salva il messaggio dell'utente, crea la `StreamSession` del thread e
    fa partire il grafo in un thread di lavoro. Restituisce la sessione (il thread è `sess.thread_id`): la Web UI vi si
    iscrive con SSE (`run_agent_flow_stream`), un canale con `sess.subscribe()`.

    È la partenza vera di un turno: se il thread ne ha già uno in corso solleva `ThreadBusyError` senza salvare nulla
    (chi vuole accodare il messaggio usa `submit_turn`, che con la coda svuotata chiama questa funzione).

    `channel`: id del canale da cui arriva il messaggio (finisce nello stato del grafo). La modalità di sicurezza di un
    turno da canale è sempre `auto` (la predefinita): un account di messaggistica compromesso non deve poter chiedere `dangerous`.
    `extra_tag`: etichetta aggiunta a quella della richiesta, per contenuto scritto da altri (un messaggio inoltrato:
    pubblico e non attendibile). `style_hint`: una riga di stile che le risposte del modello ricevono (capacità del canale).
    `delegation`: la scelta del messaggio (auto | always | never) per il task in background; None = il default del canale.
    `grant`: i motivi di ripiego che l'utente ha tolto per questa risposta (`label`, `budget`: app.security.provider_grant).
    Un turno così non delega: il consenso non vale per un task.
    `provider`: il provider della richiesta (turn_selection). Il lavoratore lo imposta come provider del turno:
    ogni chiamata interna del turno lo usa, anche quando un altro turno in parallelo ne usa un altro.

    È l'unico percorso che può delegare (T1_CONTRACT, punto 1): fuori dall'incognito, un
    turno che il router manda in act o plan crea un task (agent.nodes.delegate) quando la scelta `delegation` lo vuole
    (auto: decide il modello del router) e chiude con la risposta fissa; il task parte dopo che la risposta è salvata.
    `channel_chat`: la chat del canale, dove va la notifica del task. Di un turno `voice` è l'id del dispositivo che l'ha
    chiesto (assente per la Web UI): la conferma che il turno o il suo task chiedono va al telefono (app.devices.phone).
    `isolated`, `clean`: le modalità della conversazione (app.memory.chat_modes), salvate prima del turno; None le lascia.
    `incognito_keep`: solo in incognito, quanti messaggi vengono prima di questo (rigenerazione, modifica).
    `device`: nome e stanza del dispositivo, che il modello riceve come dati.
    `choice`: (block_id, option_id) di un pulsante di `show_ui`, al posto di `task` (`_resolve_choice`)."""
    effective_thread_id = thread_id or thread_store.new_thread_id()
    # Controllo e creazione della sessione sono atomici: sotto il lock del thread (che è rientrante: `submit_turn` e la
    # chiusura di un turno lo tengono già)
    with _thread_lock(effective_thread_id):
        if _turn_in_progress(effective_thread_id):
            raise ThreadBusyError(effective_thread_id)
        # Vale da subito (log e approvazioni compresi); il lavoratore copia il contesto e lo eredita
        token = chat_modes.incognito_var.set(incognito)
        try:
            if not incognito:
                refuse_incognito(effective_thread_id)
            chosen = _resolve_choice(effective_thread_id, choice, incognito)
            if chosen:
                # Un turno nato da un pulsante resta nella conversazione: un task lo rifarebbe senza sapere che lo è
                task, incognito_keep, delegation = chosen.label, None, "never"
            if not incognito:
                chat_modes.set_modes(effective_thread_id, isolated=isolated, clean=clean)
            return _start_turn_locked(task, effective_thread_id, force_mode, execute, reasoning_effort, model, incognito,
                                      web_search, images, security_mode, sensitivity, channel, channel_chat, extra_tag,
                                      style_hint, provider, "never" if grant else delegation, grant, incognito_keep, device,
                                      chosen)
        finally:
            chat_modes.incognito_var.reset(token)


_START_TURN_SIGNATURE = inspect.signature(start_turn)  # `submit_turn` normalizza gli argomenti con questa


def _delegation_setting(channel: Optional[str], override: Optional[str]) -> str:
    """La scelta di delegazione del turno: quella del messaggio, altrimenti il default del suo canale (Web UI, Telegram,
    ogni altro canale). Se l'impostazione non si legge: `never`, il turno resta nella conversazione."""
    from app.core import runtime_settings
    from app.tasks.config import DELEGATION_VALUES
    if override in DELEGATION_VALUES:
        return override
    key = "delegation_web" if not channel else "delegation_telegram" if channel == "telegram" else "delegation_other"
    try:
        return runtime_settings.get("tasks", key)
    except Exception as e:
        logger.warning(f"Impostazione tasks.{key} non leggibile, i turni restano inline: {e}")
        return "never"


def _launch_delegated(task_id: str, stopped: bool) -> None:
    """Dopo la risposta fissa salvata: il task creato dal turno parte (se ha un posto). Un turno fermato dall'utente
    non lascia partire il suo task."""
    from app.tasks import manager
    try:
        if stopped:
            manager.get_manager().cancel(task_id)
        else:
            manager.schedule()
    except Exception as e:
        logger.error(f"Task '{task_id}' non avviato: {e}", exc_info=True)


def _start_turn_locked(task: str, effective_thread_id: str, force_mode: Optional[str], execute: bool, reasoning_effort: Optional[str],
                       model: Optional[str], incognito: bool, web_search: Union[str, bool], images: Optional[List[str]],
                       security_mode: str, sensitivity: Optional[str], channel: Optional[str],
                       channel_chat: Optional[str], extra_tag: Optional[Tag], style_hint: Optional[str],
                       provider: Optional[str], delegation: Optional[str] = None, grant: Optional[List[str]] = None,
                       incognito_keep: Optional[int] = None, device: Optional[Dict[str, str]] = None,
                       chosen: Optional[choices.Choice] = None) -> StreamSession:
    provider, model = turn_selection(effective_thread_id, provider, model)
    if channel:
        # Un canale non sceglie la modalità: vale quella predefinita, `auto` (W15, 12.7)
        security_mode = "auto"
    graph_task = task.strip() if task else ""
    if not graph_task and images:
        graph_task = "Analizza e descrivi l'immagine allegata."

    initial_state = {
        "task": graph_task,
        "images": images,
        "thread_id": effective_thread_id,
        "force_mode": force_mode,
        "reasoning_effort": reasoning_effort,
        "provider": provider,
        "model": model,
        "execute": execute,
        "web_search": web_search,
        "web_prefetch_data": None,
        "web_prefetch_metadata": None,
        "memory_context": None,
        "mode": "",
        "plan": {},
        "tool_result": None,
        "final_response": "",
        "incognito": incognito,
        "security_mode": security_mode,
    }
    # Sempre presente: lo stato del grafo resta salvato, e dopo una chiamata si continua a scrivere nella stessa conversazione
    initial_state["channel"] = channel
    initial_state["device"] = device
    initial_state["request_choice"] = {"untrusted": chosen.untrusted} if chosen else None
    input_tag = flows.join(_input_tag(effective_thread_id, graph_task, images, sensitivity, incognito), extra_tag,
                           chosen.tag() if chosen else None)
    initial_state["tag"] = input_tag.to_dict()

    # Salva immediatamente il messaggio dell'utente nello store SQLite
    # Il titolo generato nasce dal testo dell'utente: un messaggio di sole immagini tiene quello provvisorio
    title_prompt = (task or "").strip()
    needs_title_generation = False
    lost = False
    if incognito:
        lost = _incognito_message(effective_thread_id, graph_task, input_tag, sensitivity, incognito_keep,
                                  chosen=chosen is not None)
    else:
        thread_store.save_user_message(effective_thread_id, task, images=images, sensitivity=input_tag.label.key, tag=input_tag,
                                       choice=chosen.saved() if chosen else None)
        thread_store.set_thread_model(effective_thread_id, provider, model)
        if not thread_store.get_thread_title(effective_thread_id):
            provisional_title = task.strip()[:35] if (task and task.strip()) else ("Analisi immagine" if images else "Nuova conversazione")
            thread_store.set_thread_title(effective_thread_id, provisional_title)
            needs_title_generation = bool(title_prompt)
        elif title_prompt and thread_store.title_is_provisional(effective_thread_id):
            needs_title_generation = True

    sess = create_session(effective_thread_id, task=graph_task, mode=force_mode)
    sess.provider_grant = provider_grant.grant(provider, grant)
    sess.incognito_lost = lost
    _begin_turn(effective_thread_id, sess, incognito)
    cfg = {"configurable": {"thread_id": effective_thread_id}}
    if not incognito:
        # Gli argomenti con cui il task rifarà il turno (agent.nodes.delegate); il config non resta nello stato salvato
        cfg["configurable"]["delegate"] = {
            "provider": provider, "model": model, "web_search": web_search, "images": images,
            "security_mode": security_mode, "sensitivity": sensitivity, "reasoning_effort": reasoning_effort,
            # Il risultato di un lavoro chiesto in una chiamata si legge nella chat: niente stile parlato
            "execute": execute, "style_hint": None if channel == VOICE else style_hint, "channel": channel, "channel_chat": channel_chat,
            "device": device,
            "delegation": _delegation_setting(channel, delegation),
        }
    delegated: Dict[str, Any] = {}

    def worker():
        stream_queue.set(sess)
        stream_reasoning_phase_count.set(0)
        current_session_var.set(sess)
        channel_style_var.set(style_hint or None)
        origin.device_var.set(device)
        origin.channel_var.set(channel)
        surfaces.surface_var.set(surfaces.surface_of(channel, device))
        rich_answer_var.set(channel is None)  # i blocchi `chart` e `mermaid` si disegnano solo nella Web UI
        turn_instruction_var.set(project_execution.thread_instruction(effective_thread_id))
        providers.turn_provider_var.set(provider)
        context_usage.begin_turn(sess, model, graph_task)
        try:
            with observe_turn(effective_thread_id, "chat", stopped=sess.is_stopped,
                              answered_at=lambda: sess.first_answer_at) as turn:
                final_state = (get_incognito_graph() if incognito else get_app_graph()).invoke(initial_state, config=cfg)
                turn.mode = final_state.get("mode")
            delegated.update(final_state.get("delegated_task") or {})
            resp = _chat_response(final_state, effective_thread_id, force_mode, provider, model, security_mode, sess)
            if _save_answer(effective_thread_id, sess, resp) and needs_title_generation:
                threading.Thread(
                    target=thread_store.generate_and_save_title,
                    args=(effective_thread_id, title_prompt, model, input_tag, provider),
                    daemon=True
                ).start()
            sess.put({"type": "final", "response": resp.model_dump(), "queued_next": queued_count(effective_thread_id) > 0})
            if channel == VOICE and channel_chat and resp.approval_required:  # chiesta a un dispositivo
                from app.devices import phone
                phone.ask(resp.request_id, resp.sensitivity, effective_thread_id)
        except Exception as e:
            _save_note(effective_thread_id, sess, {"response": f"[Errore durante l'elaborazione: {str(e)}]", "error": True})
            sess.put({"type": "error", "error": str(e)})
        finally:
            try:
                if sess.keep and not sess.is_stopped():
                    msgs = thread_store.get_thread_messages(effective_thread_id)
                    has_assistant = any(m.get("sender") == "assistant" for m in msgs)
                    if not has_assistant:
                        _save_note(effective_thread_id, sess, {"response": "[Esecuzione completata]", "error": False,
                                                               "sensitivity": flows.PUBLIC_TAG.to_dict()})
                        if needs_title_generation:
                            threading.Thread(
                                target=thread_store.generate_and_save_title,
                                args=(effective_thread_id, title_prompt, model, input_tag, provider),
                                daemon=True
                            ).start()
            finally:
                if delegated:
                    _launch_delegated(delegated["task_id"], stopped=sess.is_stopped())
                sess.put(None)
                _finish_turn(effective_thread_id, sess)

    ctx = contextvars.copy_context()
    t = threading.Thread(target=ctx.run, args=(worker,))
    t.start()
    return sess


def stop_turn(thread_id: str) -> bool:
    """Ferma il turno attivo del thread e lascia nella conversazione la nota dell'interruzione. False, senza scrivere
    nulla, se non c'è un turno attivo (ISS-37). I messaggi in coda restano e partono dopo il turno fermato."""
    with _thread_lock(thread_id):
        sess = get_session(thread_id)
        if not sess or not sess.is_active():
            return False
        sess.stop()
        if not sess.keep:
            return True
        # Un testo fisso è pubblico: senza etichetta varrebbe `private`, e da lì la conversazione non potrebbe più cercare sul web
        sess.stop_note_id = thread_store.save_assistant_message(thread_id, {"response": INTERRUPTED_NOTE, "error": False,
                                                                            "sensitivity": flows.PUBLIC_TAG.to_dict()})
        return True


def _save_answer(thread_id: str, sess: StreamSession, resp: ChatResponse, replaces: Optional[str] = None) -> bool:
    """La risposta di un turno finito nella conversazione, se si conserva; True se è una risposta intera. Di un turno fermato
    a metà il testo già scritto, con la sua etichetta, va nel messaggio della nota: chi interrompe spesso chiede proprio di
    quello («qual era il secondo?»). `replaces`: il messaggio della richiesta di approvazione di cui la risposta prende il posto."""
    with _thread_lock(thread_id):  # `stop_turn` e `forget_thread` possono essere ancora a metà
        _incognito_answer(thread_id, sess, resp)
        if not sess.keep:
            return False
        if not sess.is_stopped():
            thread_store.save_assistant_message(thread_id, resp.model_dump(), ast_msg_id=replaces)
            return True
        text = (resp.response or "").strip()
        if text and not resp.isError and text != INTERRUPTED_NOTE and sess.stop_note_id:
            thread_store.save_assistant_message(thread_id, {**resp.model_dump(), "response": f"{text}\n\n{INTERRUPTED_NOTE}"},
                                                ast_msg_id=sess.stop_note_id)
        return False


def _save_note(thread_id: str, sess: StreamSession, data: Dict[str, Any], replaces: Optional[str] = None) -> None:
    with _thread_lock(thread_id):
        if sess.keep and not sess.is_stopped():
            thread_store.save_assistant_message(thread_id, data, ast_msg_id=replaces)


def run_agent_flow_stream(task: str, thread_id: Optional[str], force_mode: Optional[str] = None, execute: bool = False, reasoning_effort: Optional[str] = None, model: Optional[str] = None, incognito: bool = False, web_search: Union[str, bool] = "auto", request: Optional[Request] = None, images: Optional[List[str]] = None, security_mode: str = "auto", sensitivity: Optional[str] = None, provider: Optional[str] = None, delegation: Optional[str] = None, grant: Optional[List[str]] = None, isolated: Optional[bool] = None, clean: Optional[bool] = None, incognito_keep: Optional[int] = None, choice: Optional[Tuple[str, str]] = None):
    """Turno web: `submit_turn` più la parte SSE, che si iscrive alla sessione e inoltra gli eventi. Su un thread
    occupato il messaggio va in coda e lo stream ha un solo evento `queued`."""
    submission = submit_turn(task, thread_id, force_mode=force_mode, execute=execute, reasoning_effort=reasoning_effort, model=model,
                             incognito=incognito, web_search=web_search, images=images, security_mode=security_mode,
                             sensitivity=sensitivity, provider=provider, delegation=delegation, grant=grant,
                             isolated=isolated, clean=clean, incognito_keep=incognito_keep, choice=choice)
    if submission.queued is not None:
        queued = submission.queued
        event = {"type": "queued", "thread_id": queued.thread_id, "queue_id": queued.queue_id, "position": queued.position}

        async def queued_generator():
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(queued_generator(), media_type="text/event-stream", headers=SSE_HEADERS)
    sess = submission.session

    async def never_disconnected() -> bool:
        return False

    # Il turno è già partito: lo snapshot c'è solo se ha già prodotto qualcosa (modalità, ragionamento, testo...)
    return StreamingResponse(
        iter_sse(sess, stops_listening(request) if request is not None else never_disconnected,
                 snapshot_always=False, label=sess.thread_id),
        media_type="text/event-stream", headers=SSE_HEADERS)
