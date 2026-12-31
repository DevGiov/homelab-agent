"""Stato di un lavoro sospeso in attesa di un'approvazione: il loop, il piano o lo step di automazione che l'ha chiesta.

Sta nel database, indicizzato dall'id della richiesta, così la ripresa sopravvive a un riavvio del backend. Si cancella
quando il lavoro riprende; i record mai risolti scadono dopo MAX_AGE_HOURS. Quello di un turno in incognito sta in memoria
(app.memory.incognito_store).
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Set

from app.agent.stream_session import current_session_var
from app.memory import chat_modes, incognito_store, thread_store

logger = logging.getLogger("turn_checkpoints")

# Supera la scadenza più lunga di una richiesta (24 ore per le run delle automazioni)
MAX_AGE_HOURS = 48


def _conn():
    conn = thread_store._get_conn()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS turn_checkpoints (
            request_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            state TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    return conn


def save(request_id: str, kind: str, state: Dict[str, Any]) -> bool:
    """False se lo stato non si può salvare: la richiesta resta valida, ma il lavoro non riprenderà."""
    now = datetime.now(timezone.utc)
    # Le fasi già fatte: il messaggio del turno ripreso deve mostrare anche quelle
    sess = current_session_var.get()
    if sess is not None:
        state = {**state, "reasoning_used": sess.reasoning_used.snapshot()}
    if chat_modes.incognito_turn():
        # In memoria, con la sua conversazione: mai su disco. La copia è quella che si leggerebbe dal database
        if sess is None or sess.deleted:
            return False
        frozen = json.loads(json.dumps(state, ensure_ascii=False, default=str))
        return incognito_store.save_pending(sess.thread_id, request_id, {"kind": kind, "state": frozen})
    try:
        conn = _conn()
        try:
            conn.execute("DELETE FROM turn_checkpoints WHERE created_at < ?", ((now - timedelta(hours=MAX_AGE_HOURS)).isoformat(),))
            conn.execute("INSERT OR REPLACE INTO turn_checkpoints (request_id, kind, state, created_at) VALUES (?, ?, ?, ?)",
                         (request_id, kind, json.dumps(state, ensure_ascii=False, default=str), now.isoformat()))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        logger.warning(f"Stato della richiesta '{request_id}' non salvato: {e}")
        return False


def load(request_id: str) -> Optional[Dict[str, Any]]:
    """{"kind", "state"} del lavoro sospeso su questa richiesta, o None."""
    pending = incognito_store.load_pending(request_id)
    if pending is not None:
        return pending
    conn = _conn()
    try:
        row = conn.execute("SELECT kind, state FROM turn_checkpoints WHERE request_id = ?", (request_id,)).fetchone()
    finally:
        conn.close()
    return {"kind": row[0], "state": json.loads(row[1])} if row else None


def delete(request_id: str) -> bool:
    """False se non c'era più. Chi riprende un turno lo prende così: una volta sola, e mai quello di una conversazione
    eliminata nel frattempo."""
    pending = incognito_store.delete_pending(request_id)
    conn = _conn()
    try:
        deleted = conn.execute("DELETE FROM turn_checkpoints WHERE request_id = ?", (request_id,)).rowcount
        conn.commit()
    finally:
        conn.close()
    return pending or deleted > 0


def delete_of_threads(thread_ids: Optional[Set[str]] = None) -> None:
    """Butta i turni di chat sospesi di quelle conversazioni (tutte, senza `thread_ids`), anche quelli con la richiesta
    appena decisa. Restano quelli delle automazioni."""
    from app.agent.turn_resume import meta_of

    conn = _conn()
    try:
        rows = conn.execute("SELECT request_id, kind, state FROM turn_checkpoints WHERE kind IN ('loop', 'plan')").fetchall()
        gone = [(request_id,) for request_id, kind, state in rows
                if thread_ids is None or meta_of({"kind": kind, "state": json.loads(state)}).get("thread_id") in thread_ids]
        conn.executemany("DELETE FROM turn_checkpoints WHERE request_id = ?", gone)
        conn.commit()
    finally:
        conn.close()
