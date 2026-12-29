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


def preempt() -> None:
    """Arriva un turno dell'amministratore o una chiamata: quello di un ospite si ferma subito."""
    with lock:
        if _current is not None:
            halt(_current, BUSY)
