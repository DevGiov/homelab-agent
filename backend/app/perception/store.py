"""Archivio della percezione, in `perception.db` nella directory dei dati.

- `observations`: solo ciò che le regole hanno tenuto. `pending` aspetta il filtro, `passed` è in un episodio, `failed` non
  si è riuscita a lavorare. Ciò che il filtro scarta si cancella subito: `secure_delete` sovrascrive le pagine, il testo non
  resta nel file.
- `seen`: per ogni id ricevuto da ogni fonte, senza testo (un'impronta per i doppioni): l'idempotenza vale anche per gli scartati.
- `sources`: modalità, orari di silenzio, soglie di ogni fonte. `readings`: l'ultimo valore di ogni misura.
- `episodes`: `open`, `closed` (da estrarre), `done`, `failed`.
- `proposals`: `pending`, `accepting`, `accepted`, `dismissed`. `proposal_notes`: gli appunti di una proposta di progetto.
  `proposal_mail`: mittente e oggetto di una proposta nata da un'email.
- `mailboxes`: le caselle di posta (app.perception.mail): se si leggono e fin dove.
- `counts`: quanti per giorno e per passo (mai testo). `state`: l'ultimo errore.

Gli istanti sono UTC in ISO 8601, sempre con la stessa forma: si confrontano come testo.
"""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core.config import settings
from app.perception.contract import LOCAL_ZONE, Observation

# Una scrittura alla volta nel processo: controllo e scrittura delle regole vanno insieme
LOCK = threading.RLock()

_SCHEMA = (
    # L'id vale dentro la sua fonte: due fonti possono usare lo stesso
    "CREATE TABLE IF NOT EXISTS observations (source_id TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL,"
    " received_at TEXT NOT NULL, payload_json TEXT NOT NULL, state TEXT NOT NULL, categories_json TEXT,"
    " gate_failed INTEGER NOT NULL DEFAULT 0, episode_id INTEGER, PRIMARY KEY (source_id, id))",
    "CREATE INDEX IF NOT EXISTS idx_observations_state ON observations (state, at)",
    "CREATE INDEX IF NOT EXISTS idx_observations_episode ON observations (episode_id, at)",
    "CREATE TABLE IF NOT EXISTS seen (source_id TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL,"
    " received_at TEXT NOT NULL, digest TEXT NOT NULL, kept INTEGER NOT NULL, PRIMARY KEY (source_id, id))",
    "CREATE INDEX IF NOT EXISTS idx_seen_source ON seen (source_id, at)",
    "CREATE TABLE IF NOT EXISTS sources (source_id TEXT PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'on_request',"
    " enabled INTEGER NOT NULL DEFAULT 1, quiet_hours TEXT NOT NULL DEFAULT '',"
    " scheduled_hours TEXT NOT NULL DEFAULT '',"
    " thresholds_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, last_seen TEXT)",
    "CREATE TABLE IF NOT EXISTS readings (source_id TEXT NOT NULL, name TEXT NOT NULL, value REAL NOT NULL,"
    " passed_value REAL, zone TEXT NOT NULL, PRIMARY KEY (source_id, name))",
    "CREATE TABLE IF NOT EXISTS episodes (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT NOT NULL,"
    " state TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL, last_added_at TEXT NOT NULL,"
    " size INTEGER NOT NULL DEFAULT 0, chars INTEGER NOT NULL DEFAULT 0, closed_reason TEXT,"
    " attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_episodes_state ON episodes (state, source_id)",
    "CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, type TEXT NOT NULL, status TEXT NOT NULL,"
    " title TEXT NOT NULL, details TEXT NOT NULL, quote TEXT NOT NULL, date_said TEXT NOT NULL, date TEXT NOT NULL,"
    " reason TEXT NOT NULL, source_id TEXT NOT NULL, observed_at TEXT NOT NULL, created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL, decided_at TEXT, merged INTEGER NOT NULL DEFAULT 0,"
    " interrupt INTEGER NOT NULL DEFAULT 0, result_json TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals (status, created_at)",
    "CREATE TABLE IF NOT EXISTS proposal_notes (proposal_id TEXT PRIMARY KEY, note_ids_json TEXT NOT NULL,"
    " project_slug TEXT NOT NULL, project_title TEXT NOT NULL, label TEXT NOT NULL, untrusted INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS proposal_mail (proposal_id TEXT PRIMARY KEY, sender TEXT NOT NULL,"
    " subject TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS mailboxes (integration_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,"
    " folder TEXT NOT NULL DEFAULT 'INBOX', include_bulk INTEGER NOT NULL DEFAULT 0, uidvalidity INTEGER,"
    " last_uid INTEGER NOT NULL DEFAULT 0, checked_at TEXT, error TEXT NOT NULL DEFAULT '',"
    " read_count INTEGER NOT NULL DEFAULT 0, bulk_count INTEGER NOT NULL DEFAULT 0,"
    " proposal_count INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS counts (day TEXT NOT NULL, name TEXT NOT NULL, value INTEGER NOT NULL,"
    " PRIMARY KEY (day, name))",
    "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # La revisione di sé (app.review.store): i problemi trovati nelle conversazioni
    "CREATE TABLE IF NOT EXISTS review_problems (id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL,"
    " message_id TEXT NOT NULL, kind TEXT NOT NULL, quote TEXT NOT NULL, summary TEXT NOT NULL, tools_json TEXT NOT NULL,"
    " found_at TEXT NOT NULL, proposal_id TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_review_problems_thread ON review_problems (thread_id)",
    # Fin dove si è letta ogni conversazione: quanti messaggi, e com'era (`mark` cambia anche se un messaggio si riscrive)
    "CREATE TABLE IF NOT EXISTS review_read (thread_id TEXT PRIMARY KEY, messages INTEGER NOT NULL, mark TEXT NOT NULL)",
    # Ciò che una proposta ha in più: `threads_json` sono tutte le conversazioni da cui nasce il suo testo, `counted` dice che
    # si regge su errori contati. Resta anche quando la proposta scade, per non rifarla
    "CREATE TABLE IF NOT EXISTS review_proposals (proposal_id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL,"
    " tool TEXT NOT NULL, counted INTEGER NOT NULL, threads_json TEXT NOT NULL, created_at TEXT NOT NULL)",
)


def stamp(at: Optional[datetime] = None) -> str:
    """L'istante (adesso, senza argomento) nella forma dell'archivio."""
    at = at or datetime.now(timezone.utc)
    return at.astimezone(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Una transazione: tutta o niente."""
    path = Path(settings.perception_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA secure_delete = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        for statement in _SCHEMA:
            conn.execute(statement)


def observation_of(row: sqlite3.Row) -> Observation:
    return Observation.model_validate_json(row["payload_json"])


def received(conn: sqlite3.Connection, observation: Observation) -> bool:
    """Se quest'id è già arrivato dalla stessa fonte."""
    return conn.execute("SELECT 1 FROM seen WHERE source_id = ? AND id = ?",
                        (observation.source_id, observation.id)).fetchone() is not None


def add_observation(conn: sqlite3.Connection, observation: Observation, received_at: str) -> None:
    conn.execute("INSERT INTO observations (id, source_id, at, received_at, payload_json, state)"
                 " VALUES (?, ?, ?, ?, ?, 'pending')",
                 (observation.id, observation.source_id, stamp(observation.at), received_at,
                  observation.model_dump_json()))


def next_pending() -> Optional[sqlite3.Row]:
    """La riga della prossima osservazione da filtrare: si legge con `observation_of`."""
    with connect() as conn:
        return conn.execute("SELECT * FROM observations WHERE state = 'pending' ORDER BY at, rowid LIMIT 1").fetchone()


def set_aside(source_id: str, observation_id: str) -> None:
    """Un'osservazione che non si riesce a lavorare: resta fino alla conservazione, e non blocca le altre."""
    with connect() as conn:
        count(conn, "observations_failed", conn.execute(
            "UPDATE observations SET state = 'failed' WHERE source_id = ? AND id = ? AND state = 'pending'",
            (source_id, observation_id)).rowcount)


def delete_observation(source_id: str, observation_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM observations WHERE source_id = ? AND id = ?", (source_id, observation_id))


def episode_observations(episode_id: int) -> List[Observation]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM observations WHERE episode_id = ? ORDER BY at, rowid", (episode_id,)).fetchall()
    return [observation_of(r) for r in rows]


# --- Conteggi e stato --------------------------------------------------------------------------------

def count(conn: sqlite3.Connection, name: str, value: int = 1) -> None:
    if not value:
        return
    day = datetime.now(LOCAL_ZONE).date().isoformat()
    conn.execute("INSERT INTO counts (day, name, value) VALUES (?, ?, ?)"
                 " ON CONFLICT(day, name) DO UPDATE SET value = value + excluded.value", (day, name, value))


def counts(day: Optional[str] = None) -> Dict[str, int]:
    where, params = (" WHERE day = ?", (day,)) if day else ("", ())
    with connect() as conn:
        rows = conn.execute(f"SELECT name, SUM(value) AS value FROM counts{where} GROUP BY name", params).fetchall()
    return {r["name"]: r["value"] for r in rows}


def set_error(stage: str, error: str) -> None:
    """L'ultimo errore: il passo e il tipo, mai un messaggio (potrebbe ripetere il testo di un'osservazione)."""
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO state (key, value) VALUES ('last_error', ?)",
                     (json.dumps({"stage": stage, "error": error, "at": stamp()}),))


def last_error() -> Optional[Dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT value FROM state WHERE key = 'last_error'").fetchone()
    return json.loads(row["value"]) if row else None


def waiting() -> Dict[str, int]:
    queries = {"observations": "SELECT COUNT(*) FROM observations WHERE state = 'pending'",
               "episodes_open": "SELECT COUNT(*) FROM episodes WHERE state = 'open'",
               "episodes_closed": "SELECT COUNT(*) FROM episodes WHERE state = 'closed'",
               "proposals": "SELECT COUNT(*) FROM proposals WHERE status = 'pending'"}
    with connect() as conn:
        return {name: conn.execute(sql).fetchone()[0] for name, sql in queries.items()}
