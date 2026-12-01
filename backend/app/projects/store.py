"""I progetti e il loro registro (docs/tasks/T4A_CONTRACT.md, punto 2), nello stesso `tasks.db` dei task.

- `projects`: lo stato di un progetto (fase, repository di codice collegato). I file stanno nel repository dei progetti del
  runner, non qui.
- `project_events`: si aggiunge e basta. `created`, `phase` (`{from, to, by}`, `by` è `user` o `agent`), `file`
  (`{path, commit, by}`), `linked` (`{code_repo, code_branch}`) ed `exit_confirmed` (l'utente ha confermato l'uscita dei dati).
"""
import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from app.projects.names import PHASES
from app.tasks import store as task_store

EVENTS_SHOWN = 50
_UPDATABLE = ("title", "phase", "code_repo", "code_branch")


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    with task_store._connect() as conn:
        yield conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                phase TEXT NOT NULL,
                code_repo TEXT,
                code_branch TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL,
                ts TEXT NOT NULL,
                type TEXT NOT NULL,
                data TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_project_events_slug ON project_events (slug, id)")


def now() -> str:
    return task_store.now()


def get(slug: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    return dict(row) if row else None


def list_all() -> List[Dict[str, Any]]:
    """I progetti, l'ultimo modificato prima."""
    with _connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY updated_at DESC, slug").fetchall()]


def create(slug: str, title: str, code_repo: Optional[str] = None, code_branch: Optional[str] = None,
           created_at: Optional[str] = None, updated_at: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Il progetto nuovo, in `draft`; `None` se lo slug c'è già (anche se un altro l'ha creato un attimo prima)."""
    created = created_at or now()
    with _connect() as conn:
        done = conn.execute(
            "INSERT OR IGNORE INTO projects (slug, title, phase, code_repo, code_branch, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (slug, title, PHASES[0], code_repo, code_branch, created, updated_at or created)).rowcount
    return get(slug) if done else None


def update(slug: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """Cambia le colonne indicate (titolo, fase, repository e ramo di codice) e `updated_at`."""
    for key in fields:
        if key not in _UPDATABLE:
            raise ValueError(f"Colonna sconosciuta: {key}")
    values = {**fields, "updated_at": now()}
    with _connect() as conn:
        conn.execute(f"UPDATE projects SET {', '.join(f'{k} = ?' for k in values)} WHERE slug = ?", (*values.values(), slug))
    return get(slug)


def touch(slug: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE projects SET updated_at = ? WHERE slug = ?", (now(), slug))


def add_event(slug: str, event_type: str, data: Dict[str, Any]) -> int:
    with _connect() as conn:
        return conn.execute("INSERT INTO project_events (slug, ts, type, data) VALUES (?, ?, ?, ?)",
                            (slug, now(), event_type, json.dumps(data, ensure_ascii=False, default=str))).lastrowid


def events(slug: str, limit: int = EVENTS_SHOWN) -> List[Dict[str, Any]]:
    """Gli ultimi `limit` eventi, in ordine."""
    with _connect() as conn:
        rows = conn.execute("SELECT id, ts, type, data FROM project_events WHERE slug = ? ORDER BY id DESC LIMIT ?",
                            (slug, limit)).fetchall()
    return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "data": json.loads(r["data"])} for r in reversed(rows)]
