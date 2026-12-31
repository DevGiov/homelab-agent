"""Archivio degli avvisi, in `automations.db`.

- `watches`: la chiamata approvata (strumento, argomenti, etichetta, uscita), `found_label` dell'ultimo risultato, la condizione, il ritmo e l'ultimo esito.
  `status`: `active`, `paused` (dall'utente), `halted` (dal codice, con il motivo), `expired`.
- `watch_items`: le voci già viste. `seen` non soddisfa la condizione, `pending` aspetta il giudizio del modello, `fits` è da
  dire, `told` è già detta. Lo stato di una cosa sola in attesa del modello è la voce `STATE_KEY`.

Gli istanti sono UTC in ISO 8601, sempre con la stessa forma: si confrontano come testo."""
import json
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Mapping, Optional

from app.automations.db.connection import get_db_connection

ACTIVE, PAUSED, HALTED, EXPIRED = "active", "paused", "halted", "expired"
SEEN, PENDING, FITS, TOLD = "seen", "pending", "fits", "told"
STATE_KEY = "stato"
FORGET_AFTER = timedelta(days=60)

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS watches (id TEXT PRIMARY KEY, what TEXT NOT NULL, tool TEXT NOT NULL,"
    " args_json TEXT NOT NULL, server_key TEXT NOT NULL, kind TEXT NOT NULL, shape TEXT NOT NULL,"
    " field TEXT NOT NULL DEFAULT '', op TEXT NOT NULL DEFAULT '', value REAL, condition TEXT NOT NULL DEFAULT '',"
    " tag_json TEXT NOT NULL, found_label TEXT NOT NULL DEFAULT 'private', exit_capability TEXT, net_capability TEXT, thread_id TEXT,"
    " every_minutes INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',"
    " created_at TEXT NOT NULL, expires_at TEXT NOT NULL, next_check_at TEXT NOT NULL, next_judge_at TEXT,"
    " waiting_since TEXT, last_check_at TEXT, last_outcome TEXT NOT NULL DEFAULT '', last_detail TEXT NOT NULL DEFAULT '',"
    " failures INTEGER NOT NULL DEFAULT 0, trouble_told INTEGER NOT NULL DEFAULT 0, state_fits INTEGER,"
    " state_print TEXT NOT NULL DEFAULT '', notices_day TEXT NOT NULL DEFAULT '', notices INTEGER NOT NULL DEFAULT 0,"
    " unread INTEGER NOT NULL DEFAULT 0, undelivered INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS watch_items (watch_id TEXT NOT NULL REFERENCES watches(id) ON DELETE CASCADE,"
    " key TEXT NOT NULL, state TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, source TEXT NOT NULL,"
    " data TEXT NOT NULL, fingerprint TEXT NOT NULL, judged INTEGER NOT NULL DEFAULT 0, value REAL,"
    " first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, told_at TEXT, PRIMARY KEY (watch_id, key))",
    "CREATE INDEX IF NOT EXISTS idx_watch_items_state ON watch_items (watch_id, state)",
)


def stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[Any]:
    conn = get_db_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        for statement in _SCHEMA:
            conn.execute(statement)


def _row(row: Any) -> Dict[str, Any]:
    out = dict(row)
    out["args"], out["tag"] = json.loads(out.pop("args_json")), json.loads(out.pop("tag_json"))
    return out


def insert(values: Mapping[str, Any]) -> str:
    row = {"id": f"wch_{secrets.token_hex(5)}", **values}
    row["args_json"] = json.dumps(row.pop("args"), ensure_ascii=False, sort_keys=True)
    row["tag_json"] = json.dumps(row.pop("tag"), ensure_ascii=False)
    with connect() as conn:
        conn.execute(f"INSERT INTO watches ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    return row["id"]


def get(watch_id: str) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
    return _row(row) if row else None


def all_watches() -> List[Dict[str, Any]]:
    """Prima gli attivi; dentro ogni gruppo i più recenti."""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM watches ORDER BY status != 'active', created_at DESC, rowid DESC").fetchall()
    return [_row(r) for r in rows]


def update(watch_id: str, **values: Any) -> None:
    with connect() as conn:
        conn.execute(f"UPDATE watches SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), watch_id))


def delete(watch_id: str) -> bool:
    with connect() as conn:
        return bool(conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,)).rowcount)


def _one(where: str, *params: Any) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        row = conn.execute(f"SELECT * FROM watches WHERE status = 'active' AND {where} LIMIT 1", params).fetchone()
    return _row(row) if row else None


def next_expired(now: datetime) -> Optional[Dict[str, Any]]:
    return _one("expires_at <= ? ORDER BY expires_at", stamp(now))


def next_due(now: datetime) -> Optional[Dict[str, Any]]:
    return _one("next_check_at <= ? ORDER BY next_check_at", stamp(now))


def next_to_judge(now: datetime) -> Optional[Dict[str, Any]]:
    return _one("next_judge_at <= ? ORDER BY next_judge_at", stamp(now))


def unread() -> int:
    with connect() as conn:
        return conn.execute("SELECT COALESCE(SUM(unread), 0) FROM watches").fetchone()[0]


def add_unread(watch_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE watches SET unread = unread + 1 WHERE id = ?", (watch_id,))


def mark_read() -> None:
    with connect() as conn:
        conn.execute("UPDATE watches SET unread = 0 WHERE unread > 0")


# --- Voci -------------------------------------------------------------------------------------------

def items(watch_id: str, state: Optional[str] = None, limit: int = -1) -> List[Dict[str, Any]]:
    """Dalla più vecchia; le voci dette dalla più recente."""
    order = "told_at DESC, rowid DESC" if state == TOLD else "first_seen, rowid"
    where, params = (" AND state = ?", (state,)) if state else ("", ())
    with connect() as conn:
        rows = conn.execute(f"SELECT * FROM watch_items WHERE watch_id = ?{where} ORDER BY {order} LIMIT ?",
                            (watch_id, *params, limit)).fetchall()
    return [dict(r) for r in rows]


def save_items(watch_id: str, rows: List[Mapping[str, Any]], now: datetime) -> None:
    """Ogni riga ha `key`, `state`, `title`, `url`, `source`, `data`, `fingerprint`, `judged`, `value`, `told_at`. Poi si
    dimentica ciò che la fonte non mostra più da `FORGET_AFTER`."""
    at = stamp(now)
    with connect() as conn:
        for r in rows:
            conn.execute(
                "INSERT INTO watch_items (watch_id, key, state, title, url, source, data, fingerprint, judged, value, first_seen,"
                " last_seen, told_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (watch_id, key) DO UPDATE SET"
                " state = excluded.state, title = excluded.title, url = excluded.url, source = excluded.source, data = excluded.data,"
                " fingerprint = excluded.fingerprint, judged = excluded.judged, value = excluded.value, last_seen = excluded.last_seen,"
                " told_at = excluded.told_at",
                (watch_id, r["key"], r["state"], r["title"], r["url"], r["source"], r["data"], r["fingerprint"], r["judged"],
                 r["value"], at, at, r["told_at"]))
        conn.execute("DELETE FROM watch_items WHERE watch_id = ? AND last_seen < ? AND state IN ('seen', 'told')",
                     (watch_id, stamp(now - FORGET_AFTER)))


def set_state(watch_id: str, keys: List[str], state: str, *, judged: Optional[int] = None, told_at: Optional[str] = None) -> None:
    with connect() as conn:
        conn.executemany("UPDATE watch_items SET state = ?, judged = COALESCE(?, judged), told_at = COALESCE(?, told_at)"
                         " WHERE watch_id = ? AND key = ?", [(state, judged, told_at, watch_id, k) for k in keys])


def delete_item(watch_id: str, key: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM watch_items WHERE watch_id = ? AND key = ?", (watch_id, key))
