"""Gli episodi: le osservazioni passate, raggruppate per origine. Si chiudono per silenzio, per dimensione, allo
spegnimento; quelli rimasti aperti si recuperano all'avvio. La fonte è solo la chiave del raggruppamento."""
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Sequence

from app.perception import store
from app.perception.contract import Observation, body

SILENCE = timedelta(minutes=5)
MAX_SIZE = 60
MAX_CHARS = 16_000  # anche il testo ha un tetto: il prompt dell'estrazione deve stare nel contesto del modello
MAX_ATTEMPTS = 3  # risposte non valide; un modello che non risponde non ne consuma
RETRY_AFTER = timedelta(minutes=5)


def _close(conn: sqlite3.Connection, episode_id: int, reason: str) -> None:
    conn.execute("UPDATE episodes SET state = 'closed', closed_reason = ? WHERE id = ?", (reason, episode_id))
    store.count(conn, "episodes_closed")


def add(observation: Observation, categories: Sequence[str], gate_failed: bool, now: datetime) -> int:
    """L'osservazione è passata: entra nell'episodio aperto della sua origine, o ne apre uno. Un messaggio è sempre un
    episodio suo, chiuso subito. Restituisce l'episodio."""
    alone = observation.kind == "message"
    start, end = store.stamp(observation.at), store.stamp(observation.until or observation.at)
    with store.LOCK, store.connect() as conn:
        row = None if alone else conn.execute("SELECT * FROM episodes WHERE source_id = ? AND state = 'open'",
                                              (observation.source_id,)).fetchone()
        if row and (observation.at - datetime.fromisoformat(row["ended_at"]) > SILENCE
                    or datetime.fromisoformat(row["started_at"]) - (observation.until or observation.at) > SILENCE):
            _close(conn, row["id"], "silence")
            row = None
        episode_id = row["id"] if row else conn.execute(
            "INSERT INTO episodes (source_id, state, started_at, ended_at, last_added_at) VALUES (?, 'open', ?, ?, ?)",
            (observation.source_id, start, end, store.stamp(now))).lastrowid
        conn.execute("UPDATE episodes SET started_at = MIN(started_at, ?), ended_at = MAX(ended_at, ?),"
                     " last_added_at = ?, size = size + 1, chars = chars + ? WHERE id = ?",
                     (start, end, store.stamp(now), len(body(observation)), episode_id))
        conn.execute("UPDATE observations SET state = 'passed', categories_json = ?, gate_failed = ?, episode_id = ?"
                     " WHERE source_id = ? AND id = ?",
                     (json.dumps(list(categories)), int(gate_failed), episode_id, observation.source_id, observation.id))
        size, chars = conn.execute("SELECT size, chars FROM episodes WHERE id = ?", (episode_id,)).fetchone()
        if alone or size >= MAX_SIZE or chars >= MAX_CHARS:
            _close(conn, episode_id, "message" if alone else "size")
    return episode_id


def close_due(now: datetime) -> int:
    """Chiude gli episodi a cui non si aggiunge nulla da `SILENCE` e che non hanno osservazioni in attesa del filtro."""
    with store.LOCK, store.connect() as conn:
        rows = conn.execute(
            "SELECT id FROM episodes e WHERE state = 'open' AND last_added_at <= ? AND NOT EXISTS"
            " (SELECT 1 FROM observations o WHERE o.state = 'pending' AND o.source_id = e.source_id)",
            (store.stamp(now - SILENCE),)).fetchall()
        for row in rows:
            _close(conn, row["id"], "silence")
    return len(rows)


def close_all(reason: str) -> int:
    """Allo spegnimento (`shutdown`) e, per quelli rimasti aperti, all'avvio (`restart`)."""
    with store.LOCK, store.connect() as conn:
        rows = conn.execute("SELECT id FROM episodes WHERE state = 'open'").fetchall()
        for row in rows:
            _close(conn, row["id"], reason)
    return len(rows)


def next_to_extract(now: datetime) -> Optional[Dict[str, Any]]:
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM episodes WHERE state = 'closed' AND (next_attempt_at IS NULL OR"
                           " next_attempt_at <= ?) ORDER BY ended_at, id LIMIT 1", (store.stamp(now),)).fetchone()
    return dict(row) if row else None


def finish(conn: sqlite3.Connection, episode_id: int) -> None:
    conn.execute("UPDATE episodes SET state = 'done' WHERE id = ?", (episode_id,))


def set_aside(episode_id: int) -> None:
    """L'episodio non si riesce a lavorare, e riprovare non cambierebbe nulla: resta `failed` fino alla conservazione."""
    with store.LOCK, store.connect() as conn:
        store.count(conn, "extraction_failed",
                    conn.execute("UPDATE episodes SET state = 'failed' WHERE id = ?", (episode_id,)).rowcount)


def postpone(episode_id: int, now: datetime, *, invalid: bool) -> None:
    """L'estrazione non è riuscita: si riprova dopo. `invalid`: il modello ha risposto male, e dopo `MAX_ATTEMPTS` volte
    l'episodio si abbandona."""
    with store.LOCK, store.connect() as conn:
        attempts = conn.execute("SELECT attempts FROM episodes WHERE id = ?", (episode_id,)).fetchone()
        if attempts is None:
            return
        attempts = attempts[0] + int(invalid)
        failed = attempts >= MAX_ATTEMPTS
        conn.execute("UPDATE episodes SET attempts = ?, next_attempt_at = ?, state = ? WHERE id = ?",
                     (attempts, store.stamp(now + RETRY_AFTER), "failed" if failed else "closed", episode_id))
        if failed:
            store.count(conn, "extraction_failed")
