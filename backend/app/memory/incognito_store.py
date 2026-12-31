"""I messaggi delle conversazioni in incognito (docs/memory/CHAT_MODES_DESIGN.md, 4): solo nella memoria del processo.

Mai su disco né nei log. Ogni conversazione tiene i messaggi nella forma di `thread_store.get_history`, il livello scelto
dall'utente e i turni fermi su un'approvazione. Un riavvio le perde. Via una conversazione, vanno con lei le sue richieste
di approvazione e i permessi dati per quella chat.
"""
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.mcp.images import with_images_note
from app.security import approvals, permissions
from app.trips import horizon
from app.ui import blocks

MAX_CONVERSATIONS = 20
# Le conversazioni degli ospiti (app.api.guest_runner) hanno un tetto loro: non devono cacciare quelle dell'amministratore
GUEST_PREFIX = "guest-"
MAX_MESSAGES = 200
IDLE_SECONDS = 2 * 60 * 60  # senza messaggi da così tanto, la conversazione si cancella


@dataclass
class _Chat:
    messages: List[Dict[str, Any]] = field(default_factory=list)
    pending: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # richiesta di approvazione -> turno fermo
    level: Optional[str] = None
    used_at: float = field(default_factory=time.monotonic)
    dropped: int = 0  # messaggi usciti per il tetto, in testa


_lock = threading.RLock()
_chats: Dict[str, _Chat] = {}
_timer: Optional[threading.Timer] = None


def _drop(thread_id: str) -> None:
    if _chats.pop(thread_id, None) is None:
        return
    approvals.discard_thread(thread_id)
    permissions.revoke_thread_permissions(thread_id)


def _expire() -> None:
    limit = time.monotonic() - IDLE_SECONDS
    for thread_id in [t for t, chat in _chats.items() if chat.used_at <= limit]:
        _drop(thread_id)


def _sweep() -> None:
    global _timer
    with _lock:
        _timer = None
        _expire()
        _schedule()


def _schedule() -> None:
    """La scadenza vale anche se nessuno torna a chiedere: un controllo alla volta, finché c'è qualcosa in memoria."""
    global _timer
    if _timer is None and _chats:
        oldest = min(chat.used_at for chat in _chats.values())
        _timer = threading.Timer(max(oldest + IDLE_SECONDS - time.monotonic(), 1.0), _sweep)
        _timer.daemon = True
        _timer.start()


def _chat(thread_id: str) -> Optional[_Chat]:
    _expire()
    return _chats.get(thread_id)


def add(thread_id: str, role: str, content: str, *, tag: Dict[str, Any], mode: Optional[str] = None,
        tool_used: Optional[str] = None, chosen: bool = False, ui_blocks: Optional[List[Dict[str, Any]]] = None,
        awaiting: bool = False, trips: Optional[List[horizon.Planned]] = None,
        tool_images: Optional[List[Tuple[str, int]]] = None) -> None:
    """Un messaggio in fondo alla conversazione (che nasce con il primo). `tag`: l'etichetta decisa dal server.
    Si tiene anche se vuoto, perché il client conta i messaggi (`truncate`); la cronologia lo salta."""
    with _lock:
        chat = _chat(thread_id)
        if chat is None:
            guest = thread_id.startswith(GUEST_PREFIX)
            while len(same := [t for t in _chats if t.startswith(GUEST_PREFIX) == guest]) >= MAX_CONVERSATIONS:
                _drop(min(same, key=lambda t: _chats[t].used_at))
            chat = _chats[thread_id] = _Chat()
        chat.used_at = time.monotonic()
        _schedule()
        chat.messages.append({
            "role": role, "content": (content or "").strip(), "mode": mode, "tool_used": tool_used,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "sensitivity": tag.get("label"),
            "untrusted": bool(tag.get("untrusted")), "tag": dict(tag),
            # Come in `thread_store`: la scelta di un pulsante, i blocchi mostrati, una conferma in attesa
            **({"chosen": True} if chosen else {}), **({"ui_blocks": ui_blocks} if ui_blocks else {}),
            **({"awaiting": True} if awaiting else {}), **({"trips": trips} if trips else {}),
            **({"images": tool_images} if tool_images else {}),
        })
        overflow = len(chat.messages) - MAX_MESSAGES
        if overflow > 0:
            del chat.messages[:overflow]
            chat.dropped += overflow


def history(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """La conversazione nella forma di `thread_store.get_history`."""
    with _lock:
        chat = _chat(thread_id)
        if not chat:
            return []
        messages = [{**m, "content": blocks.with_screen_note(m["content"], m.get("ui_blocks") or [])} for m in chat.messages]
        messages = [{**m, "content": horizon.with_trip_note(m["content"], m["trips"])} if m.get("trips") and m["content"] else m
                    for m in messages]
        messages = [{**m, "content": with_images_note(m["content"], m["images"])} if m.get("images") and m["content"] else m
                    for m in messages]
        return [m for m in messages if m["content"]]


def choice_rows(thread_id: str) -> List[Dict[str, Any]]:
    """Tutti i messaggi, anche vuoti, per `app.ui.choices.resolve`."""
    with _lock:
        chat = _chat(thread_id)
        return [dict(m) for m in chat.messages] if chat else []


def truncate(thread_id: str, keep: Optional[int]) -> bool:
    """Il client dice quanti messaggi vengono prima di quello che manda: quelli restano, gli altri si dimenticano (ha
    rigenerato o modificato). True se ne ha meno di quelli (scaduta, servizio ripartito, un messaggio mai arrivato): non
    cambia nulla, come con None."""
    with _lock:
        chat = _chat(thread_id)
        if keep is None:
            return False
        count = chat.dropped + len(chat.messages) if chat else 0
        if keep >= count:
            return keep > count
        position = max(keep - chat.dropped, 0)
        del chat.messages[position:]
        # Un turno fermo di quei messaggi non riprende: via anche le sue richieste di approvazione
        chat.pending.clear()
        approvals.discard_thread(thread_id)
        return False


def level(thread_id: str) -> Optional[str]:
    """Il livello scelto dall'utente per la conversazione."""
    with _lock:
        chat = _chat(thread_id)
        return chat.level if chat else None


def set_level(thread_id: str, value: str) -> None:
    with _lock:
        chat = _chat(thread_id)
        if chat is not None:
            chat.level = value


def has(thread_id: Optional[str]) -> bool:
    with _lock:
        return _chat(thread_id) is not None


def save_pending(thread_id: str, request_id: str, checkpoint: Dict[str, Any]) -> bool:
    """Il turno fermo sull'approvazione (app.agent.turn_checkpoints); False se la conversazione non c'è più."""
    with _lock:
        chat = _chat(thread_id)
        if chat is None:
            return False
        chat.used_at = time.monotonic()
        chat.pending[request_id] = checkpoint
        return True


def load_pending(request_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        _expire()
        return next((chat.pending[request_id] for chat in _chats.values() if request_id in chat.pending), None)


def delete_pending(request_id: str) -> bool:
    with _lock:
        return any([chat.pending.pop(request_id, None) is not None for chat in _chats.values()])


def delete(thread_id: str) -> None:
    with _lock:
        _drop(thread_id)


def clear() -> None:
    global _timer
    with _lock:
        for thread_id in list(_chats):
            _drop(thread_id)
        if _timer is not None:
            _timer.cancel()
            _timer = None


def redact_logs(in_incognito: Callable[[], bool]) -> None:
    """I log di un turno in incognito dicono che c'è stato un messaggio e da quale logger, non che cosa: richieste,
    risposte e argomenti dei tool finirebbero su disco. Vale per ogni logger (idempotente)."""
    factory = logging.getLogRecordFactory()
    if getattr(factory, "redacts_incognito", False):
        return

    def make(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = factory(*args, **kwargs)
        if in_incognito():
            record.msg, record.args = "Turno in incognito: messaggio omesso", ()
            record.exc_info = record.exc_text = record.stack_info = None
        return record

    make.redacts_incognito = True
    logging.setLogRecordFactory(make)
