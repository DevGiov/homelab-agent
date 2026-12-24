"""L'archivio degli appunti (docs/tasks/T7_3_CONTRACT.md, punto 1), nello stesso `tasks.db` dei progetti.

- `notes`: gli appunti. `isolated` segna quelli che non si leggono da nessuna conversazione (nati in incognito, o in una
  conversazione isolata poi eliminata); `proposal_id` la proposta accettata da cui nascono; `claim_slug` il progetto in cui
  si stanno scrivendo (app.notes.service).
- `note_dismissals`: gli appunti di ogni proposta di progetto scartata, per non riproporli. Resta anche quando la proposta
  si cancella.
- `note_state`: dove è arrivata la ricerca dei progetti (app.notes.suggest).
"""
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

from app.tasks import store as task_store

# Una scrittura alla volta nel processo: il controllo dei doppioni e l'inserimento vanno insieme
LOCK = threading.RLock()

STATUSES = ("open", "used", "archived")
_COLUMNS = ("text", "text_key", "origin", "origin_thread", "origin_name", "label", "untrusted", "isolated", "status",
            "project_slug", "claim_slug")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, text TEXT NOT NULL, text_key TEXT NOT NULL,"
    " origin TEXT NOT NULL, origin_thread TEXT, origin_name TEXT, label TEXT NOT NULL, untrusted INTEGER NOT NULL,"
    " isolated INTEGER NOT NULL DEFAULT 0, proposal_id TEXT, status TEXT NOT NULL, project_slug TEXT, claim_slug TEXT,"
    " created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_notes_status ON notes (status, created_at)",
    "CREATE TABLE IF NOT EXISTS note_dismissals (id INTEGER PRIMARY KEY AUTOINCREMENT, note_ids_json TEXT NOT NULL,"
    " created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS note_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    with task_store._connect() as conn:
        conn.create_function("fold", 1, str.casefold, deterministic=True)
        yield conn


def init_db() -> None:
    with _connect() as conn:
        for statement in _SCHEMA:
            conn.execute(statement)


def now() -> str:
    return task_store.now()


def _row(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    note = dict(row)
    note["untrusted"], note["isolated"] = bool(note["untrusted"]), bool(note["isolated"])
    return note


def _one(sql: str, *params: Any) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        return _row(conn.execute(sql, params).fetchone())


def get(note_id: str) -> Optional[Dict[str, Any]]:
    return _one("SELECT * FROM notes WHERE id = ?", note_id)


def get_many(note_ids: Sequence[str]) -> List[Dict[str, Any]]:
    """Gli appunti che ci sono ancora, nell'ordine degli id."""
    found = [get(note_id) for note_id in note_ids]
    return [note for note in found if note is not None]


def find_open(text_key: str) -> Optional[Dict[str, Any]]:
    return _one("SELECT * FROM notes WHERE status = 'open' AND text_key = ?", text_key)


def by_proposal(proposal_id: str) -> Optional[Dict[str, Any]]:
    return _one("SELECT * FROM notes WHERE proposal_id = ?", proposal_id)


def insert(*, text: str, text_key: str, origin: str, origin_thread: Optional[str], origin_name: Optional[str], label: str,
           untrusted: bool, isolated: bool, proposal_id: Optional[str]) -> Dict[str, Any]:
    note_id, created = f"note_{secrets.token_hex(8)}", now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO notes (id, text, text_key, origin, origin_thread, origin_name, label, untrusted, isolated,"
            " proposal_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (note_id, text, text_key, origin, origin_thread, origin_name, label, int(untrusted), int(isolated),
             proposal_id, created, created))
    return get(note_id)


def update(note_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    for key in fields:
        if key not in _COLUMNS:
            raise ValueError(f"Colonna sconosciuta: {key}")
    values = {**fields, "updated_at": now()}
    with _connect() as conn:
        conn.execute(f"UPDATE notes SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), note_id))
    return get(note_id)


def delete(note_id: str) -> bool:
    with _connect() as conn:
        return conn.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount == 1


def search(status: Optional[str] = None, terms: Sequence[str] = (), limit: Optional[int] = None,
           offset: int = 0) -> Tuple[List[Dict[str, Any]], int]:
    """Dal più recente. `status` None: tutti. `terms`: parole che il testo deve contenere tutte, senza badare alle
    maiuscole."""
    clauses, params = [], []
    if status:
        clauses.append("status = ?")
        params.append(status)
    for term in terms:
        clauses.append("instr(fold(text), ?) > 0")
        params.append(term.casefold())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM notes{where}", params).fetchone()[0]
        rows = conn.execute(f"SELECT * FROM notes{where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                            (*params, -1 if limit is None else limit, offset)).fetchall()
    return [_row(r) for r in rows], total


def claim(note_ids: Iterable[str], slug: str) -> None:
    """Segna il progetto in cui gli appunti stanno per essere scritti."""
    with _connect() as conn:
        conn.executemany("UPDATE notes SET claim_slug = ? WHERE id = ?", [(slug, i) for i in note_ids])


def mark_used(note_ids: Iterable[str], slug: str) -> None:
    """Gli appunti sono nel progetto `slug`: tutti insieme o nessuno."""
    updated = now()
    with _connect() as conn:
        conn.executemany("UPDATE notes SET status = 'used', project_slug = ?, claim_slug = NULL, updated_at = ?"
                         " WHERE id = ?", [(slug, updated, i) for i in note_ids])


# --- Le conversazioni eliminate ----------------------------------------------------------------------

def detach_thread(thread_id: str, *, isolated: bool) -> None:
    """La conversazione non c'è più: gli appunti restano, senza il suo id. Quelli di un'isolata restano illeggibili dalle
    conversazioni."""
    with _connect() as conn:
        conn.execute("UPDATE notes SET origin_thread = NULL, isolated = MAX(isolated, ?) WHERE origin_thread = ?",
                     (int(isolated), thread_id))


def detach_all(isolated_threads: Iterable[str]) -> None:
    with _connect() as conn:
        conn.executemany("UPDATE notes SET isolated = 1 WHERE origin_thread = ?", [(t,) for t in isolated_threads])
        conn.execute("UPDATE notes SET origin_thread = NULL WHERE origin_thread IS NOT NULL")


# --- Proposte scartate e stato della ricerca ---------------------------------------------------------

def remember_dismissed(note_ids: Sequence[str]) -> None:
    with _connect() as conn:
        conn.execute("INSERT INTO note_dismissals (note_ids_json, created_at) VALUES (?, ?)",
                     (json.dumps(list(note_ids)), now()))


def dismissed_sets() -> List[Set[str]]:
    with _connect() as conn:
        rows = conn.execute("SELECT note_ids_json FROM note_dismissals").fetchall()
    return [set(json.loads(r["note_ids_json"])) for r in rows]


def state(key: str) -> Optional[str]:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM note_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute("INSERT OR REPLACE INTO note_state (key, value) VALUES (?, ?)", (key, value))
