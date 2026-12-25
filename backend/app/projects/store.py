"""I progetti e il loro registro (docs/tasks/T4A_CONTRACT.md, punto 2), nello stesso `tasks.db` dei task.

- `projects`: lo stato di un progetto (fase, repository di codice collegato). I file stanno nel repository dei progetti del
  runner, non qui.
- `project_events`: si aggiunge e basta. `created`, `phase` (`{from, to, by}`, `by` è `user` o `agent`), `file`
  (`{path, commit, by}`), `linked` (`{code_repo, code_branch}`) ed `exit_confirmed` (l'utente ha confermato l'uscita dei dati).
- `project_items` (docs/tasks/T4B_CONTRACT.md, punto 1): i lavori del piano di un progetto, con le dipendenze (per `key`),
  l'esecutore e lo stato. `projects.thread_id` è la conversazione del progetto.
"""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from app.projects.names import PHASES
from app.tasks import store as task_store

EVENTS_SHOWN = 50
_UPDATABLE = ("title", "phase", "code_repo", "code_branch")
ITEM_STATUSES = ("planned", "running", "done", "failed", "canceled", "skipped")
_ITEM_UPDATABLE = ("status", "reason", "task_id")
_ITEM_COLUMNS = ("id", "slug", "position", "key", "title", "request", "executor", "repo", "mode", "depends_on", "tag",
                 "status", "reason", "task_id", "created_at", "updated_at")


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
        # Database creati prima di T4b: la conversazione del progetto
        if "thread_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}:
            conn.execute("ALTER TABLE projects ADD COLUMN thread_id TEXT")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_items (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL,
                position INTEGER NOT NULL,
                key TEXT NOT NULL,
                title TEXT NOT NULL,
                request TEXT NOT NULL,
                executor TEXT NOT NULL,
                repo TEXT,
                mode TEXT,
                depends_on TEXT NOT NULL,
                tag TEXT,
                status TEXT NOT NULL,
                reason TEXT,
                task_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (slug, key)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_project_items_slug ON project_items (slug, position)")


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


# --- La conversazione ----------------------------------------------------------------------------------

def delete(slug: str) -> None:
    """Il progetto, il suo piano e i suoi eventi (una transazione)."""
    with _connect() as conn:
        for table in ("project_items", "project_events", "projects"):
            conn.execute(f"DELETE FROM {table} WHERE slug = ?", (slug,))


def claim_thread(slug: str, thread_id: str) -> bool:
    """Lega la conversazione al progetto se non ne ha una; False se ce n'era già una (la chiamata dopo non ne crea un'altra)."""
    with _connect() as conn:
        return conn.execute("UPDATE projects SET thread_id = ? WHERE slug = ? AND thread_id IS NULL",
                            (thread_id, slug)).rowcount == 1


def slug_for_thread(thread_id: Optional[str]) -> Optional[str]:
    """Il progetto di cui `thread_id` è la conversazione, o None. Un database senza la tabella (o senza la colonna) non ne ha."""
    if not thread_id:
        return None
    try:
        with _connect() as conn:
            row = conn.execute("SELECT slug FROM projects WHERE thread_id = ?", (thread_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row["slug"] if row else None


# --- I lavori del piano --------------------------------------------------------------------------------

def _item(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    item = dict(row)
    item["depends_on"] = json.loads(item["depends_on"] or "[]")
    item["tag"] = json.loads(item["tag"]) if item["tag"] else None
    return item


def items(slug: str) -> List[Dict[str, Any]]:
    """I lavori del progetto, nell'ordine del piano."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM project_items WHERE slug = ? ORDER BY position", (slug,)).fetchall()
    return [_item(r) for r in rows]


def get_item(item_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        return _item(conn.execute("SELECT * FROM project_items WHERE id = ?", (item_id,)).fetchone())


def new_item_id() -> str:
    return f"pi_{secrets.token_hex(6)}"


def replace_items(slug: str, new_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sostituisce l'intero piano (una transazione): ogni voce ha `key`, `title`, `request`, `executor`, `repo`, `mode`,
    `depends_on` e `tag`; nascono `planned`."""
    created = now()
    with _connect() as conn:
        conn.execute("DELETE FROM project_items WHERE slug = ?", (slug,))
        for position, item in enumerate(new_items):
            conn.execute(
                "INSERT INTO project_items (id, slug, position, key, title, request, executor, repo, mode, depends_on, tag, "
                "status, reason, task_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', NULL, NULL, ?, ?)",
                (new_item_id(), slug, position, item["key"], item["title"], item["request"], item["executor"],
                 item.get("repo"), item.get("mode"), json.dumps(item.get("depends_on") or []),
                 json.dumps(item["tag"], ensure_ascii=False) if item.get("tag") else None, created, created))
    return items(slug)


def update_item(item_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """Cambia stato, motivo e task di un lavoro (e `updated_at`)."""
    for key in fields:
        if key not in _ITEM_UPDATABLE:
            raise ValueError(f"Colonna sconosciuta: {key}")
    if fields.get("status") is not None and fields["status"] not in ITEM_STATUSES:
        raise ValueError(f"Stato sconosciuto: {fields['status']}")
    values = {**fields, "updated_at": now()}
    with _connect() as conn:
        conn.execute(f"UPDATE project_items SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), item_id))
    return get_item(item_id)


def item_counts() -> Dict[str, Dict[str, int]]:
    """Per ogni progetto con un piano, il numero di lavori per stato."""
    with _connect() as conn:
        rows = conn.execute("SELECT slug, status, COUNT(*) AS n FROM project_items GROUP BY slug, status").fetchall()
    counts: Dict[str, Dict[str, int]] = {}
    for r in rows:
        counts.setdefault(r["slug"], empty_counts())[r["status"]] = r["n"]
    return counts


def empty_counts() -> Dict[str, int]:
    return {status: 0 for status in ITEM_STATUSES}


def running_projects() -> List[str]:
    """Gli slug dei progetti in fase `running` (per la ripresa dopo un riavvio)."""
    with _connect() as conn:
        return [r["slug"] for r in conn.execute("SELECT slug FROM projects WHERE phase = 'running' ORDER BY slug").fetchall()]


def running_items() -> List[Dict[str, Any]]:
    """I lavori `running` di tutti i progetti."""
    with _connect() as conn:
        return [_item(r) for r in conn.execute("SELECT * FROM project_items WHERE status = 'running' ORDER BY slug, position").fetchall()]
