"""Archivio degli avvisi, in `automations.db`.

- `watches`: la chiamata approvata (strumento, argomenti, etichetta, uscita), `found_label` dell'ultimo risultato, la condizione, il ritmo e l'ultimo esito.
  `status`: `active`, `paused` (dall'utente), `halted` (dal codice, con il motivo), `expired`.
- `watch_items`: le voci già viste. `seen` non soddisfa la condizione, `pending` aspetta il giudizio del modello, `fits` è da
  dire, `told` è già detta, `unjudged` il modello non ha saputo valutarla. `baseline`: c'era già alla prima risposta della sua
  fonte. `data`, il testo per il modello, resta solo finché serve. Lo stato di una cosa sola in attesa del modello è la voce `STATE_KEY`.
- `watch_notices`: i messaggi che non sono novità (un guaio, l'avviso fermato o scaduto) in attesa della fine delle ore di
  silenzio, uno per tipo. Le novità in attesa sono le voci `fits`.

Gli istanti sono UTC in ISO 8601, sempre con la stessa forma: si confrontano come testo."""
import json
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Mapping, Optional

from app.automations.db.connection import get_db_connection

ACTIVE, PAUSED, HALTED, EXPIRED = "active", "paused", "halted", "expired"
SEEN, PENDING, FITS, TOLD, UNJUDGED = "seen", "pending", "fits", "told", "unjudged"
STATE_KEY = "stato"
FORGET_AFTER = timedelta(days=60)

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS watches (id TEXT PRIMARY KEY, what TEXT NOT NULL, tool TEXT NOT NULL,"
    " args_json TEXT NOT NULL, server_key TEXT NOT NULL, kind TEXT NOT NULL, shape TEXT NOT NULL,"
    " field TEXT NOT NULL DEFAULT '', op TEXT NOT NULL DEFAULT '', value REAL,"
    " currency TEXT NOT NULL DEFAULT 'EUR', sources_json TEXT NOT NULL DEFAULT '{}', condition TEXT NOT NULL DEFAULT '',"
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
    " currency TEXT NOT NULL DEFAULT '', baseline INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, tried_at TEXT,"
    " first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, told_at TEXT, PRIMARY KEY (watch_id, key))",
    "CREATE INDEX IF NOT EXISTS idx_watch_items_state ON watch_items (watch_id, state)",
    "CREATE TABLE IF NOT EXISTS watch_notices (watch_id TEXT NOT NULL REFERENCES watches(id) ON DELETE CASCADE,"
    " kind TEXT NOT NULL, text TEXT NOT NULL, tag_json TEXT NOT NULL, PRIMARY KEY (watch_id, kind))",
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
    out["sources"] = json.loads(out.pop("sources_json"))
    return out


def insert(values: Mapping[str, Any]) -> str:
    row = {"id": f"wch_{secrets.token_hex(5)}", **values}
    row["args_json"] = json.dumps(row.pop("args"), ensure_ascii=False, sort_keys=True)
    row["tag_json"] = json.dumps(row.pop("tag"), ensure_ascii=False)
    row["sources_json"] = json.dumps(row.pop("sources", {}), ensure_ascii=False)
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


def _update(conn: Any, watch_id: str, values: Mapping[str, Any]) -> None:
    conn.execute(f"UPDATE watches SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), watch_id))


def update(watch_id: str, **values: Any) -> None:
    with connect() as conn:
        _update(conn, watch_id, values)


def save_sources(watch_id: str, sources: Mapping[str, Any]) -> None:
    update(watch_id, sources_json=json.dumps(sources, ensure_ascii=False))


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
    """Dalla più vecchia; quelle da giudicare da chi aspetta da più tempo, senza che una fermi le altre; quelle dette dalla
    più recente, e in fondo quelle che c'erano già."""
    order = {TOLD: "baseline, told_at DESC, rowid DESC", PENDING: "COALESCE(tried_at, ''), first_seen, rowid"}.get(
        state or "", "first_seen, rowid")
    where, params = (" AND state = ?", (state,)) if state else ("", ())
    with connect() as conn:
        rows = conn.execute(f"SELECT * FROM watch_items WHERE watch_id = ?{where} ORDER BY {order} LIMIT ?",
                            (watch_id, *params, limit)).fetchall()
    return [dict(r) for r in rows]


_ITEM = {"key": "", "state": SEEN, "title": "", "url": "", "source": "", "data": "", "fingerprint": "", "judged": 0, "value": None,
         "currency": "", "baseline": 0, "attempts": 0, "tried_at": None, "told_at": None}


def save_items(watch_id: str, rows: List[Mapping[str, Any]], now: datetime) -> None:
    """Le righe con i campi di `_ITEM`; ciò che manca vale il predefinito. Poi si dimentica ciò che la fonte non mostra più da
    `FORGET_AFTER`."""
    at, names = stamp(now), list(_ITEM)
    changes = ", ".join(f"{n} = excluded.{n}" for n in [*names[1:], "last_seen"])
    with connect() as conn:
        conn.executemany(
            f"INSERT INTO watch_items (watch_id, {', '.join(names)}, first_seen, last_seen) VALUES (?, {', '.join('?' * len(names))}, ?, ?)"
            f" ON CONFLICT (watch_id, key) DO UPDATE SET {changes}",
            [(watch_id, *(r.get(n, default) for n, default in _ITEM.items()), at, at) for r in rows])
        conn.execute("DELETE FROM watch_items WHERE watch_id = ? AND last_seen < ? AND state IN ('seen', 'told', 'unjudged')",
                     (watch_id, stamp(now - FORGET_AFTER)))


def last_told(watch_id: str) -> int:
    """Quante voci aveva l'ultimo messaggio."""
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM watch_items WHERE watch_id = ? AND baseline = 0 AND told_at ="
                            " (SELECT MAX(told_at) FROM watch_items WHERE watch_id = ? AND baseline = 0)", (watch_id, watch_id)).fetchone()[0]


def tried(watch_id: str, key: str, now: datetime, attempts: int, state: str) -> None:
    """Un giudizio che non è riuscito: la voce passa in fondo alla fila."""
    with connect() as conn:
        conn.execute("UPDATE watch_items SET tried_at = ?, attempts = ?, state = ? WHERE watch_id = ? AND key = ?",
                     (now.isoformat(), attempts, state, watch_id, key))


def set_state(watch_id: str, keys: List[str], state: str, *, judged: Optional[int] = None, told_at: Optional[str] = None) -> None:
    with connect() as conn:
        conn.executemany("UPDATE watch_items SET state = ?, judged = COALESCE(?, judged), told_at = COALESCE(?, told_at)"
                         " WHERE watch_id = ? AND key = ?", [(state, judged, told_at, watch_id, k) for k in keys])


def delete_item(watch_id: str, key: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM watch_items WHERE watch_id = ? AND key = ?", (watch_id, key))


# --- Ciò che aspetta --------------------------------------------------------------------------------

def hold(watch_id: str, kind: str, text: str, tag: Mapping[str, Any], **changes: Any) -> None:
    """Tiene un messaggio per dopo. `changes`: ciò che cambia nell'avviso con lui, nella stessa transazione."""
    with connect() as conn:
        if changes:
            _update(conn, watch_id, changes)
        conn.execute("INSERT OR REPLACE INTO watch_notices (watch_id, kind, text, tag_json)"
                     " SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM watches WHERE id = ?)",  # non se è appena stato eliminato
                     (watch_id, kind, text, json.dumps(tag, ensure_ascii=False), watch_id))


def held(watch_id: str) -> List[Dict[str, Any]]:
    """I messaggi tenuti, nell'ordine in cui sono nati."""
    with connect() as conn:
        rows = conn.execute("SELECT kind, text, tag_json FROM watch_notices WHERE watch_id = ? ORDER BY rowid", (watch_id,)).fetchall()
    return [{"kind": r["kind"], "text": r["text"], "tag": json.loads(r["tag_json"])} for r in rows]


def drop_held(watch_id: str, kind: Optional[str] = None) -> bool:
    """Toglie un messaggio tenuto, o tutti. False se non ce n'era."""
    where, params = (" AND kind = ?", (kind,)) if kind else ("", ())
    with connect() as conn:
        return bool(conn.execute(f"DELETE FROM watch_notices WHERE watch_id = ?{where}", (watch_id, *params)).rowcount)


def waiting() -> List[Dict[str, Any]]:
    """Gli avvisi con qualcosa da dire che non è ancora partito. Uno in pausa non dice niente."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM watches w WHERE status != ? AND (EXISTS (SELECT 1 FROM watch_notices n WHERE n.watch_id = w.id)"
            " OR EXISTS (SELECT 1 FROM watch_items i WHERE i.watch_id = w.id AND i.state = ?))", (PAUSED, FITS)).fetchall()
    return [_row(r) for r in rows]
