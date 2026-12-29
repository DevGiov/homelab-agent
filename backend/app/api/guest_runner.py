"""Il turno di un ospite (docs/users/U3_GUEST_CONTRACT.md, 3 e 4), deciso tutto qui: dall'ospite arrivano il testo e quanti
messaggi tenere; conversazione, provider, modalità e limiti li sceglie il server. La conversazione sta solo in memoria
(`incognito_store`) e si dimentica quando la sessione si chiude."""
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
from app.tasks import gate
from app.users import roles, store
from app.users.auth import Caller

logger = logging.getLogger("guest")

BUSY_MESSAGE = "L'assistente è occupato: riprova tra poco."
FAILED_MESSAGE = "Non sono riuscito a rispondere: riprova."
NO_LOCAL_MODEL_MESSAGE = "Il modello di casa ora non è disponibile per gli ospiti."
QUOTA_MESSAGE = "Per oggi i messaggi sono finiti: torna domani."
# Ogni quanto si guarda se il turno ha passato il suo tempo o la sua sessione si è chiusa
_CHECK_SECONDS = 1.0
_POLL_SECONDS = 0.25
_MODE_PREFIX = re.compile(r"^\[Mode:\s*[A-Za-z]+\]\n?")


def conversation_id(session_id: str) -> str:
    """Sempre dalla sessione, mai dalla richiesta: un ospite non può nominarne un'altra."""
    return f"{guest_gate.THREAD_PREFIX}{session_id}"


def _refused(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def busy() -> bool:
    """C'è un turno dell'amministratore (i turni degli ospiti non si contano in `background_gate`), una chiamata, o il
    turno di un ospite che non ha ancora finito."""
    previous = guest_gate.current()
    return (background_gate.active_turns() > 0 or call.active()
            or (previous is not None and (previous.is_active() or agent_runner.thread_has_active_turn(previous.thread_id))))


def _local_provider() -> str:
    """Il provider predefinito, solo se è in casa: gli ospiti non spendono e non si ripiega su un altro."""
    name = providers.default_provider_name()
    try:
        if providers.get_provider(name).in_house():
            return name
    except providers.ProviderUnavailableError:
        pass
    raise _refused(409, "no_local_model", NO_LOCAL_MODEL_MESSAGE)


def start(caller: Caller, text: str, keep: Optional[int]) -> StreamSession:
    """Avvia il turno, o 409/429. Il controllo «è libero?», la quota e la partenza stanno sotto lo stesso lock."""
    user, thread_id = caller.user, conversation_id(caller.session_id)
    provider = _local_provider()
    started: List[StreamSession] = []
    with guest_gate.lock:
        if busy():
            raise _refused(409, "busy", BUSY_MESSAGE)
        if not store.take_turn(user.id, roles.GUEST.turns_per_day):
            raise _refused(429, "quota", QUOTA_MESSAGE)
        with roles.run_as(roles.GUEST, user.name):
            # Priorità più bassa sul modello di casa: un turno dell'amministratore non si mette in coda dietro
            background = gate.background_var.set(lambda: bool(started) and started[0].is_stopped())
            try:
                # Ragionamento basso, non spento: senza, sulle ricerche sbaglia di più e a volte risponde in inglese
                sess = agent_runner.start_turn(
                    text, thread_id, "ask", False, "low", None, True, "auto", None, "safest", None,
                    provider=provider, delegation="never", incognito_keep=keep)
            except agent_runner.ThreadBusyError:
                raise _refused(409, "busy", BUSY_MESSAGE) from None
            finally:
                gate.background_var.reset(background)
        started.append(sess)
        guest_gate.register(sess)
    threading.Thread(target=_watch, args=(sess, caller), daemon=True, name="guest-watch").start()
    return sess


def _watch(sess: StreamSession, caller: Caller) -> None:
    """Ferma il turno che dura troppo o la cui sessione non vale più (anche chiusa da un altro processo)."""
    deadline = time.monotonic() + roles.GUEST.turn_seconds
    while not sess.delivered.wait(_CHECK_SECONDS):
        if time.monotonic() >= deadline:
            guest_gate.halt(sess, guest_gate.TIMEOUT)
        elif caller.revoked():
            sess.halted = guest_gate.REVOKED
            agent_runner.discard_incognito(sess.thread_id)


def stop(session_id: str) -> None:
    agent_runner.stop_turn(conversation_id(session_id))


def forget(session_id: str) -> None:
    agent_runner.discard_incognito(conversation_id(session_id))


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


def _visible(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Ciò che di un evento arriva all'ospite, o niente. Si ricostruisce da capo: un campo nuovo di un evento non passa da
    solo. Traccia, ragionamento, modello, metriche, id e testi di errore restano qui."""
    kind = item.get("type")
    if kind == "content":
        return {"type": "content", "delta": str(item.get("delta") or "")}
    if kind == "content_reset":
        return {"type": "content_reset"}
    if kind == "step" and item.get("phase") == "start" and item.get("tool") in roles.GUEST.tools:
        return {"type": "step", "tool": item["tool"]}
    if kind == "retrieval" and item.get("event") == "web_prefetch.started":
        return {"type": "step", "tool": "web_search"}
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
    try:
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
            event = _visible(item)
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
