"""I task e il loro registro degli eventi, in `tasks.db` nella directory dei dati (docs/tasks/T1_CONTRACT.md, "Dati").

- `tasks`: un task per riga, con la conversazione e il canale di partenza, la richiesta, la modalità, gli argomenti del
  turno (`options_json`), il provider risolto, lo stato A2A e il motivo, l'etichetta e i tempi.
- `task_events`: si aggiunge e basta. `status` (cambi di stato), `step` (inizio e fine dei passi), `approval`
  (richieste di conferma), `note` (le note dell'utente, T2_CONTRACT punto 1). Di una nota si scrive solo, una volta,
  quando l'esecutore la legge (`read_at`) e se l'ha applicata (`applied`: False in un piano, che non cambia i passi).
  `effect` (le modifiche fatte dal task, con l'inversa, T3_CONTRACT punto 1) e `revert` (l'esito dell'inversa di un
  effetto, con `effect` l'id del suo evento; `by: "rollback"` se l'ha annullato il rollback di un piano).

`summary` costruisce il `TaskSummary` delle API: `steps_done` conta i passi finiti bene, `current_step` è il passo
cominciato e non ancora chiuso, `effects` conta gli effetti e quelli reversibili non ancora annullati, `reverted_at` è
quando è partito il ritorno indietro.
"""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core.config import settings

SUBMITTED, WORKING, PAUSED, INPUT_REQUIRED = "submitted", "working", "paused", "input_required"
COMPLETED, FAILED, CANCELED, REJECTED = "completed", "failed", "canceled", "rejected"
ACTIVE = (SUBMITTED, WORKING, PAUSED, INPUT_REQUIRED)
FINISHED = (COMPLETED, FAILED, CANCELED, REJECTED)

# Un task finito resta nella conversazione (GET /v1/threads/{id}) per questo tempo
RECENT_FINISHED = timedelta(hours=1)

_COLUMNS = ("task_id", "thread_id", "origin_channel", "origin_chat", "request", "mode", "options_json", "provider",
            "status", "cancel_requested", "status_reason", "tag_json", "result_message_id", "created_at", "started_at",
            "finished_at", "reverted_at")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_task_id() -> str:
    return f"tsk_{secrets.token_hex(6)}"


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.tasks_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                origin_channel TEXT,
                origin_chat TEXT,
                request TEXT NOT NULL,
                mode TEXT NOT NULL,
                options_json TEXT NOT NULL,
                provider TEXT,
                status TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                status_reason TEXT,
                tag_json TEXT,
                result_message_id TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                reverted_at TEXT
            )
        """)
        # Database creati prima di T3
        if "reverted_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}:
            conn.execute("ALTER TABLE tasks ADD COLUMN reverted_at TEXT")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                type TEXT NOT NULL,
                data_json TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_thread ON tasks (thread_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events (task_id, id)")


def _row(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    task = dict(row)
    task["options"] = json.loads(task.pop("options_json") or "{}")
    raw_tag = task.pop("tag_json")
    task["tag"] = json.loads(raw_tag) if raw_tag else None
    task["cancel_requested"] = bool(task["cancel_requested"])
    return task


def create(thread_id: str, request: str, mode: str, options: Dict[str, Any], provider: Optional[str],
           tag: Optional[Dict[str, Any]], origin_channel: Optional[str] = None,
           origin_chat: Optional[str] = None) -> Dict[str, Any]:
    """Un task nuovo, `submitted`, con il suo primo evento di stato."""
    task_id = new_task_id()
    created = now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, thread_id, origin_channel, origin_chat, request, mode, options_json, provider, "
            "status, cancel_requested, tag_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (task_id, thread_id, origin_channel, origin_chat, request, mode,
             json.dumps(options, ensure_ascii=False, default=str), provider, SUBMITTED,
             json.dumps(tag, ensure_ascii=False) if tag else None, created))
        _insert_event(conn, task_id, "status", {"status": SUBMITTED})
    return get(task_id)


def get(task_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        return _row(conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone())


def update(task_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """Cambia le colonne indicate (`tag` e `options` come dizionari)."""
    values: Dict[str, Any] = {}
    for key, value in fields.items():
        if key == "tag":
            values["tag_json"] = json.dumps(value, ensure_ascii=False) if value else None
        elif key == "options":
            values["options_json"] = json.dumps(value, ensure_ascii=False, default=str)
        elif key == "cancel_requested":
            values[key] = 1 if value else 0
        elif key in _COLUMNS and key != "task_id":
            values[key] = value
        else:
            raise ValueError(f"Colonna sconosciuta: {key}")
    if values:
        with _connect() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in values)} WHERE task_id = ?",
                         (*values.values(), task_id))
    return get(task_id)


def set_status(task_id: str, status: str, reason: Optional[str] = None, **fields: Any) -> Optional[Dict[str, Any]]:
    """Nuovo stato con il suo evento; uno stato finale scrive `finished_at`, `working` la prima volta `started_at`."""
    with _connect() as conn:
        current = conn.execute("SELECT started_at FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if current is None:
            return None
        if status == WORKING and not current["started_at"]:
            fields.setdefault("started_at", now())
        if status in FINISHED:
            fields.setdefault("finished_at", now())
        _insert_event(conn, task_id, "status", {"status": status, **({"reason": reason} if reason else {})})
    return update(task_id, status=status, status_reason=reason, **fields)


def _insert_event(conn: sqlite3.Connection, task_id: str, event_type: str, data: Dict[str, Any]) -> int:
    return conn.execute("INSERT INTO task_events (task_id, ts, type, data_json) VALUES (?, ?, ?, ?)",
                 (task_id, now(), event_type, json.dumps(data, ensure_ascii=False, default=str))).lastrowid


def add_event(task_id: str, event_type: str, data: Dict[str, Any]) -> int:
    with _connect() as conn:
        return _insert_event(conn, task_id, event_type, data)


def events(task_id: str) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT id, ts, type, data_json FROM task_events WHERE task_id = ? ORDER BY id",
                            (task_id,)).fetchall()
    return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "data": json.loads(r["data_json"])} for r in rows]


def take_notes(task_id: str, applied: bool = True) -> List[Dict[str, Any]]:
    """Le note del task non ancora lette, in ordine, segnate come lette ora (`applied`: l'esecutore le ha applicate).
    Lettura e segno nella stessa transazione: due letture insieme non danno due volte la stessa nota."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT id, data_json FROM task_events WHERE task_id = ? AND type = 'note' ORDER BY id",
                            (task_id,)).fetchall()
        notes = []
        for row in rows:
            data = json.loads(row["data_json"])
            if data.get("read_at"):
                continue
            data.update(read_at=now(), applied=applied)
            conn.execute("UPDATE task_events SET data_json = ? WHERE id = ?",
                         (json.dumps(data, ensure_ascii=False, default=str), row["id"]))
            notes.append({"id": row["id"], **data})
    return notes


def claim_revert(task_id: str) -> bool:
    """Segna l'inizio del ritorno indietro; False se era già segnato (una seconda richiesta non lo ripete)."""
    with _connect() as conn:
        return conn.execute("UPDATE tasks SET reverted_at = ? WHERE task_id = ? AND reverted_at IS NULL",
                            (now(), task_id)).rowcount == 1


def effects(task_events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Gli eventi `effect`, in ordine, ciascuno con `undone`: un `revert` riuscito ha annullato il suo effetto."""
    undone = {e["data"].get("effect") for e in task_events if e["type"] == "revert" and e["data"].get("ok")}
    return [{**e, "undone": e["id"] in undone} for e in task_events if e["type"] == "effect"]


def pending_reversible(task_events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Gli effetti reversibili non ancora annullati."""
    return [e for e in effects(task_events) if e["data"].get("reversible") and not e["undone"]]


def list_tasks(status: str = "active", thread_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """I task, i più recenti prima; `status` è `active` (non finiti) o `all`."""
    where, args = [], []
    if status == "active":
        where.append(f"status IN ({', '.join('?' for _ in ACTIVE)})")
        args.extend(ACTIVE)
    if thread_id:
        where.append("thread_id = ?")
        args.append(thread_id)
    sql = "SELECT * FROM tasks" + (f" WHERE {' AND '.join(where)}" if where else "") + " ORDER BY created_at DESC, rowid DESC"
    with _connect() as conn:
        return [_row(r) for r in conn.execute(sql, args).fetchall()]


def by_status(*statuses: str) -> List[Dict[str, Any]]:
    """I task negli stati indicati, in ordine di creazione (la coda dello scheduler)."""
    with _connect() as conn:
        rows = conn.execute(f"SELECT * FROM tasks WHERE status IN ({', '.join('?' for _ in statuses)}) "
                            "ORDER BY created_at, rowid", statuses).fetchall()
    return [_row(r) for r in rows]


def thread_tasks(thread_id: str) -> List[Dict[str, Any]]:
    """I task della conversazione non finiti, più quelli finiti nell'ultima ora."""
    since = (datetime.now(timezone.utc) - RECENT_FINISHED).isoformat()
    return [t for t in list_tasks("all", thread_id)
            if t["status"] in ACTIVE or (t["finished_at"] or "") >= since]


def steps(task_events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Dai `step`: i passi finiti bene (`done`, i loro `summary` in ordine) e quello in corso (`current`, o None)."""
    open_steps: List[Dict[str, Any]] = []
    done: List[str] = []
    for event in task_events:
        if event["type"] != "step":
            continue
        data = event["data"]
        if data.get("phase") == "start":
            open_steps.append(data)
        elif data.get("phase") == "end":
            match = next((s for s in reversed(open_steps)
                          if s.get("index") == data.get("index") and s.get("tool") == data.get("tool")), None)
            if match is not None:
                open_steps.remove(match)
            if data.get("ok"):
                done.append(data.get("summary") or data.get("tool") or "")
    return {"done": done, "current": open_steps[-1].get("summary") if open_steps else None}


def summary(task: Dict[str, Any], task_events: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Il `TaskSummary` delle API."""
    task_events = task_events if task_events is not None else events(task["task_id"])
    progress = steps(task_events)
    return {
        "task_id": task["task_id"],
        "thread_id": task["thread_id"],
        "request": task["request"],
        "mode": task["mode"],
        "status": task["status"],
        "status_reason": task["status_reason"],
        "cancel_requested": task["cancel_requested"],
        "provider": task["provider"],
        "created_at": task["created_at"],
        "started_at": task["started_at"],
        "finished_at": task["finished_at"],
        "steps_done": len(progress["done"]),
        "current_step": progress["current"],
        "reverted_at": task.get("reverted_at"),  # quando il ritorno indietro è partito (blocca un secondo clic)
        "revert_done": any(e["type"] == "revert_done" for e in task_events),
        "effects": {"total": len(effects(task_events)), "reversible": len(pending_reversible(task_events))},
    }
