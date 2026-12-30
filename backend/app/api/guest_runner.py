"""Il turno di chi non è l'amministratore (docs/users/U3_GUEST_CONTRACT.md, 3 e 4; U4_ROLES_CONTRACT.md), deciso tutto qui:
dall'utente arrivano il testo, quanti messaggi tenere e quale delle sue conversazioni; provider, modalità e limiti li sceglie il
server dal ruolo. Durante il turno la conversazione sta solo in memoria (`incognito_store`) e si dimentica quando la sessione si
chiude; se il ruolo le conserva, i testi vanno anche nel database dell'utente (`app.users.chats`)."""
import asyncio
import logging
import queue
import re
import threading
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException

from app.agent import background_gate, guest_gate
from app.agent.stream_session import HEARTBEAT_SECONDS, StreamSession, sse_data
from app.api import agent_runner
from app.channels import call
from app.llm import providers
from app.memory import incognito_store
from app.security import flows
from app.tasks import gate
from app.users import chats, grants, roles, store
from app.users.auth import Caller

logger = logging.getLogger("guest")

BUSY_MESSAGE = "L'assistente è occupato: riprova tra poco."
FAILED_MESSAGE = "Non sono riuscito a rispondere: riprova."
NO_LOCAL_MODEL_MESSAGE = "Il modello di casa ora non è disponibile per gli ospiti."
QUOTA_MESSAGE = "Per oggi i messaggi sono finiti: torna domani."
# Ogni quanto si guarda se il turno ha passato il suo tempo o la sua sessione si è chiusa
_CHECK_SECONDS = 1.0
_POLL_SECONDS = 0.25
# Quanto si aspetta che un turno fermato finisca di chiudersi, prima di salvarne la risposta
_SAVE_WAIT_SECONDS = 15.0
_SAVED_WAIT_SECONDS = 2.0
_MODE_PREFIX = re.compile(r"^\[Mode:\s*[A-Za-z]+\]\n?")


def conversation_id(session_id: str) -> str:
    """Sempre dalla sessione, mai dalla richiesta: un ospite non può nominarne un'altra."""
    return f"{guest_gate.THREAD_PREFIX}{session_id}"


def _refused(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def busy(alongside: bool = False) -> bool:
    """C'è un turno dell'amministratore (i turni degli ospiti non si contano in `background_gate`; con `alongside` non
    conta), una chiamata, o il turno di un ospite che non ha ancora finito."""
    previous = guest_gate.current()
    return (background_gate.active_turns() > 0 and not alongside or call.active()
            or (previous is not None and (previous.is_active() or not previous.guest_saved.is_set() or agent_runner.thread_has_active_turn(previous.thread_id))))


def _local_provider() -> str:
    """Il provider predefinito, solo se è in casa: gli ospiti non spendono e non si ripiega su un altro."""
    name = providers.default_provider_name()
    try:
        if providers.get_provider(name).in_house():
            return name
    except providers.ProviderUnavailableError:
        pass
    raise _refused(409, "no_local_model", NO_LOCAL_MODEL_MESSAGE)


# Quanti messaggi di una conversazione salvata tornano nel turno
MAX_RELOADED = 40


def _reload(thread_id: str, chat: Dict[str, Any]) -> None:
    """La conversazione salvata in memoria, con le etichette di allora: ciò che uno strumento aveva letto resta com'era."""
    incognito_store.delete(thread_id)
    for message in chat["messages"][-MAX_RELOADED:]:
        tag = flows.tag_of(message["label"], "conversazione", untrusted=True)
        incognito_store.add(thread_id, message["sender"], message["text"], tag=tag.to_dict())


def _alongside(role: roles.Role, name: str) -> Optional[str]:
    """Il modello con cui il turno può andare avanti accanto a quelli dell'amministratore: il ruolo lo dice e il modello
    caricato ha due posti."""
    provider = providers.get_provider(name)
    return (provider.default_model or None) if role.alongside and provider.parallel_slots() > 1 else None


def _mode(role: roles.Role) -> str:
    return "ask" if set(role.tools or ()) <= {grants.WEB_SEARCH} else "act"


def start(caller: Caller, text: str, keep: Optional[int], chat_id: Optional[str] = None) -> StreamSession:
    """Avvia il turno, o 404/409/422/429. Il controllo «è libero?», la quota e la partenza stanno sotto lo stesso lock."""
    user, role, thread_id = caller.user, caller.role, conversation_id(caller.seat)
    if len(text) > role.max_input_chars:
        raise _refused(422, "too_long", f"Il messaggio è troppo lungo: al più {role.max_input_chars} caratteri.")
    if chat_id is not None and not role.keep_days:
        raise _refused(422, "not_kept", "Con questo accesso le conversazioni non si salvano.")
    provider = _local_provider()
    alongside = _alongside(role, provider)
    started: List[StreamSession] = []
    previous = guest_gate.current()
    if previous is not None and not previous.is_active():
        previous.guest_saved.wait(_SAVED_WAIT_SECONDS)  # la risposta di prima si sta salvando: leggerebbe questa conversazione
    with guest_gate.lock:
        if busy(alongside is not None):
            raise _refused(409, "busy", BUSY_MESSAGE)
        chats.purge(user.id, role.keep_days)
        saved = chats.read(user.id, chat_id) if chat_id else None
        if chat_id and saved is None:
            raise _refused(404, "not_found", "Questa conversazione non c'è più.")
        if not store.take_turn(user.id, role.turns_per_day):
            raise _refused(429, "quota", QUOTA_MESSAGE)
        if role.keep_days:
            _reload(thread_id, saved or {"messages": []})
            chat_id, keep = chat_id or chats.create(user.id, text), None
        with roles.run_as(role, user.name, user.id, chat_id):
            # Priorità più bassa sul modello di casa: un turno dell'amministratore non si mette in coda dietro
            background = gate.background_var.set(lambda: bool(started) and started[0].is_stopped())
            try:
                # Ragionamento basso, non spento: senza, sulle ricerche sbaglia di più e a volte risponde in inglese
                sess = agent_runner.start_turn(
                    text, thread_id, _mode(role), False, "low", None, True, "auto", None, "safest", None,
                    provider=provider, delegation="never", incognito_keep=keep)
            except agent_runner.ThreadBusyError:
                raise _refused(409, "busy", BUSY_MESSAGE) from None
            finally:
                gate.background_var.reset(background)
        if chat_id:
            chats.append(user.id, chat_id, "user", text, _label(thread_id, "user"))
        started.append(sess)
        sess.guest_role, sess.guest_chat = role, chat_id
        sess.guest_alongside = alongside
        sess.guest_saved.clear()
        guest_gate.register(sess)
    threading.Thread(target=_watch, args=(sess, caller, role, chat_id), daemon=True, name="guest-watch").start()
    return sess


def _last(thread_id: str, sender: str) -> Optional[Dict[str, Any]]:
    return next((m for m in reversed(incognito_store.history(thread_id)) if m["role"] == sender), None)


def _label(thread_id: str, sender: str) -> str:
    """L'etichetta del messaggio in memoria; se non c'è più, la più alta che può avere."""
    return str((_last(thread_id, sender) or {}).get("sensitivity") or flows.Label.PRIVATE.key)


def _watch(sess: StreamSession, caller: Caller, role: roles.Role, chat_id: Optional[str]) -> None:
    try:
        _follow(sess, caller, role, chat_id)
    finally:
        sess.guest_saved.set()


def _follow(sess: StreamSession, caller: Caller, role: roles.Role, chat_id: Optional[str]) -> None:
    """Ferma il turno che dura troppo o la cui sessione non vale più (anche chiusa da un altro processo); alla fine salva la
    risposta, se il ruolo la conserva."""
    deadline = time.monotonic() + role.turn_seconds
    while not sess.delivered.wait(_CHECK_SECONDS):
        try:
            if time.monotonic() >= deadline:
                guest_gate.halt(sess, guest_gate.TIMEOUT)
            elif caller.revoked():
                sess.halted = guest_gate.REVOKED
                agent_runner.discard_incognito(sess.thread_id)
        except Exception as e:  # un errore passeggero non lascia il turno senza chi lo ferma
            logger.warning(f"Controllo del turno di un utente non riuscito, si riprova: {type(e).__name__}")
    if chat_id is None:
        return
    end = time.monotonic() + _SAVE_WAIT_SECONDS
    while agent_runner.thread_has_active_turn(sess.thread_id) and time.monotonic() < end:
        time.sleep(0.05)
    now = store.role_of_user(caller.user.id)
    if now is None or not now.keep_days:
        return  # nel frattempo l'utente non c'è più, o il suo ruolo non conserva
    history = incognito_store.history(sess.thread_id)
    # L'ultimo messaggio è la risposta solo se il turno ne ha lasciata una, anche a metà
    if history and history[-1]["role"] == "assistant":
        text = _MODE_PREFIX.sub("", history[-1]["content"]).strip()
        chats.append(caller.user.id, chat_id, "assistant", text, str(history[-1].get("sensitivity") or flows.Label.PRIVATE.key))


def stop(seat: str) -> bool:
    """False se non c'era niente da fermare."""
    return agent_runner.stop_turn(conversation_id(seat))


def forget(seat: str) -> None:
    agent_runner.discard_incognito(conversation_id(seat))


def answer(sess: StreamSession) -> Dict[str, Any]:
    """L'ultimo evento di un turno, per chi non lo segue in streaming: aspetta la fine, che `_follow` garantisce."""
    sess.delivered.wait()
    sess.guest_saved.wait(_SAVE_WAIT_SECONDS)
    return _closing(sess)


def _sessions_closed(session_ids: List[str]) -> None:
    """Logout, scadenza, utente eliminato, password rimessa: il turno si ferma e la conversazione si dimentica."""
    for session_id in session_ids:
        sess = guest_gate.current()
        if sess is not None and sess.thread_id == conversation_id(session_id):
            sess.halted = guest_gate.REVOKED
        forget(session_id)


store.on_sessions_closed(_sessions_closed)


def _answer(text: str) -> Dict[str, Any]:
    return {"type": "final", "response": {"response": text}}


def _failed(message: str = FAILED_MESSAGE) -> Dict[str, Any]:
    return {"type": "error", "error": message}


def _final(response: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    text = _MODE_PREFIX.sub("", str((response or {}).get("response") or "")).strip()
    return _failed() if (response or {}).get("isError") or not text else _answer(text)


def _visible(item: Dict[str, Any], role: roles.Role = roles.GUEST) -> Optional[Dict[str, Any]]:
    """Ciò che di un evento arriva all'ospite, o niente. Si ricostruisce da capo: un campo nuovo di un evento non passa da
    solo. Traccia, ragionamento, modello, metriche, id e testi di errore restano qui."""
    kind = item.get("type")
    if kind == "content":
        return {"type": "content", "delta": str(item.get("delta") or "")}
    if kind == "content_reset":
        return {"type": "content_reset"}
    if kind == "step" and item.get("phase") == "start" and item.get("tool") in role.tools:
        return {"type": "step", "tool": item["tool"], "title": grants.title(item["tool"])}
    if kind == "retrieval" and item.get("event") == "web_prefetch.started":
        return {"type": "step", "tool": grants.WEB_SEARCH, "title": grants.title(grants.WEB_SEARCH)}
    if kind == "final":
        return _final(item.get("response"))
    if kind == "error":
        return _failed()
    return None


def _closing(sess: StreamSession) -> Dict[str, Any]:
    """L'ultimo evento di un turno che non ha consegnato il suo: fermato dal server, dall'ospite, o finito prima
    dell'iscrizione."""
    if sess.halted == guest_gate.BUSY:
        return _failed(BUSY_MESSAGE)
    if sess.halted:
        return _failed()
    if sess.final_response is not None:
        return _final(sess.final_response)
    if sess.error:
        return _failed()
    return _answer(sess.partial_content)


async def stream(sess: StreamSession, is_disconnected: Callable[[], Awaitable[bool]]) -> AsyncIterator[str]:
    """Il flusso SSE di un turno per l'ospite. Chi si scollega non ha modo di riagganciarsi: il turno si ferma e libera il
    posto."""
    sub, snapshot = sess.attach(True)
    role = sess.guest_role or roles.GUEST
    try:
        if sess.guest_chat:
            yield sse_data({"type": "chat", "id": sess.guest_chat})
        if snapshot and snapshot.get("content"):
            yield sse_data({"type": "content", "delta": snapshot["content"]})
        last_sent = time.monotonic()
        ended = False
        while not ended and not sess.drained(sub):
            if await is_disconnected():
                return
            try:
                item = await asyncio.to_thread(sub.get, timeout=_POLL_SECONDS)
            except queue.Empty:
                if time.monotonic() - last_sent >= HEARTBEAT_SECONDS:
                    last_sent = time.monotonic()
                    yield ": ping\n\n"
                continue
            if item is None or (item.get("type") == "status" and item.get("status") == "stopped"):
                break
            event = _visible(item, role)
            if event is not None:
                last_sent = time.monotonic()
                ended = event["type"] in ("final", "error")
                yield sse_data(event)
        if not ended:
            yield sse_data(_closing(sess))
        yield "data: [DONE]\n\n"
    finally:
        sess.unsubscribe(sub)
        if sess.is_active():
            sess.stop()
