"""La tabella dell'utente: quali cose esistono per l'assistente, con che livello e con quali azioni.

Una cosa che non è qui non esiste per il modello. Accanto al livello resta com'era la cosa quando l'utente l'ha scelta
(nome, tipo, identità, livello proposto): serve ad accorgersi che è cambiata. Sta in `checkpoints.db`, con i permessi e
l'audit. Scrive solo `table`, dalle API dell'utente.
"""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional, Tuple

from app.core.config import settings

Key = Tuple[str, str]  # (connettore, risorsa)


@dataclass(frozen=True)
class Entry:
    connector: str
    resource_id: str
    level: str
    actions: Tuple[str, ...]
    name: str
    kind: str
    proposed: str
    area: Optional[str] = None
    identity: Optional[str] = None

    @property
    def key(self) -> Key:
        return self.connector, self.resource_id


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.checkpoint_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS connector_things (
                connector TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                level TEXT NOT NULL,
                actions_json TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                proposed TEXT NOT NULL,
                area TEXT,
                identity TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (connector, resource_id)
            )
        """)


def _entry(row: sqlite3.Row) -> Entry:
    return Entry(row["connector"], row["resource_id"], row["level"], tuple(json.loads(row["actions_json"])), row["name"],
                 row["kind"], row["proposed"], row["area"], row["identity"])


def entries(connector: Optional[str] = None) -> Dict[Key, Entry]:
    """Le righe della tabella, di un connettore o di tutti, in ordine di area e nome."""
    query, params = "SELECT * FROM connector_things", ()
    if connector is not None:
        query, params = f"{query} WHERE connector = ?", (connector,)
    with _connect() as conn:
        rows = conn.execute(f"{query} ORDER BY area IS NULL, area, name, resource_id", params).fetchall()
    return {e.key: e for e in map(_entry, rows)}


def get(connector: str, resource_id: str) -> Optional[Entry]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM connector_things WHERE connector = ? AND resource_id = ?",
                           (connector, resource_id)).fetchone()
    return _entry(row) if row else None


def save(saved: Iterable[Entry], removed: Iterable[Key] = ()) -> None:
    """Tutte le modifiche insieme, o nessuna."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.executemany("DELETE FROM connector_things WHERE connector = ? AND resource_id = ?", list(removed))
        conn.executemany(
            "INSERT OR REPLACE INTO connector_things (connector, resource_id, level, actions_json, name, kind, proposed, "
            "area, identity, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(e.connector, e.resource_id, e.level, json.dumps(list(e.actions)), e.name, e.kind, e.proposed, e.area,
              e.identity, now) for e in saved])
