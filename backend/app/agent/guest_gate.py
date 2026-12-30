"""Il turno di un ospite in corso: uno alla volta, e lascia il posto a chi amministra (U3_GUEST_CONTRACT, 3).

`lock` lo tiene chi avvia il turno di un ospite, dal controllo «è libero?» fino a `register`: un turno
dell'amministratore nato nel frattempo aspetta quel momento in `preempt` e poi lo ferma, così non passa mai inosservato."""
import threading
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.agent.stream_session import StreamSession

# Il motivo per cui il server ferma il turno di un ospite (`StreamSession.halted`)
BUSY, TIMEOUT, REVOKED = "busy", "timeout", "revoked"

# L'id della conversazione di un ospite comincia così, e nessun'altra
THREAD_PREFIX = "guest-"

lock = threading.RLock()
_current: Optional["StreamSession"] = None


def is_guest_thread(thread_id: Optional[str]) -> bool:
    return bool(thread_id) and thread_id.startswith(THREAD_PREFIX)


def current() -> Optional["StreamSession"]:
    """L'ultimo turno registrato, anche finito."""
    with lock:
        return _current


def register(sess: "StreamSession") -> None:
    global _current
    with lock:
        _current = sess


def halt(sess: "StreamSession", reason: str) -> None:
    """Ferma il turno e dice perché: chi ascolta riceve la frase di quel motivo."""
    if sess.is_active():
        sess.halted = reason
        sess.stop()


def preempt(everyone: bool = False, model: Optional[str] = None) -> None:
    """Arriva un turno dell'amministratore: quello di un utente si ferma subito, a meno che possa andare avanti accanto
    (`guest_alongside`, U5_TELEGRAM_CONTRACT). Con `everyone` si ferma comunque: una chiamata a voce, un task che
    non avrebbe posto. Lo ferma anche un altro `model`: i due si toglierebbero la memoria a vicenda."""
    with lock:
        if _current is None:
            return
        beside = _current.guest_alongside
        if everyone or not beside or (model is not None and model != beside):
            halt(_current, BUSY)
