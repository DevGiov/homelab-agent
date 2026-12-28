"""I task e il loro registro degli eventi, in `tasks.db` nella directory dei dati (docs/tasks/T1_CONTRACT.md, "Dati").

- `tasks`: un task per riga, con la conversazione e il canale di partenza, la richiesta, la modalità, gli argomenti del
  turno (`options_json`), il provider risolto, lo stato A2A e il motivo, l'etichetta e i tempi.
- `task_events`: si aggiunge e basta. `status` (cambi di stato), `step` (inizio e fine dei passi), `approval`
  (richieste di conferma), `note` (le note dell'utente, T2_CONTRACT punto 1). Di una nota si scrive solo, una volta,
  quando l'esecutore la legge (`read_at`) e se l'ha applicata (`applied`: False in un piano, che non cambia i passi).
  `effect` (le modifiche fatte dal task, con l'inversa, T3_CONTRACT punto 1) e `revert` (l'esito dell'inversa di un
  effetto, con `effect` l'id del suo evento; `by: "rollback"` se l'ha annullato il rollback di un piano).
  Un task esterno (T5A_CONTRACT, punto 3) ha in più `executor`, `repo` e `job_id` nella riga, e negli eventi `job` (il job
  del runner e il suo ramo), `job_result` (diff, commit e test a job finito) ed `exit_confirmed` (l'utente ha confermato
  l'uscita dei dati verso l'esecutore), `published` (l'utente ha pubblicato il ramo: `remote`, `compare_url`, `at`).
  Un task di un progetto (T4A_CONTRACT, punto 6) ha `project`, lo slug, nella riga; se è un lavoro del piano (T4B_CONTRACT)
  anche `project_item`, l'id del lavoro. `base_ref` è il ramo da cui parte un lavoro esterno, `publish` l'autorizzazione
  dell'utente a pubblicare il suo ramo alla fine (T7_1_CONTRACT, 3.3). `model` è il modello chiesto per una CLI con il
  modello in casa (vuoto: lo sceglie il runner); quello usato è nell'evento `job_result` (T7_4_CONTRACT, 4.1).

`summary` costruisce il `TaskSummary` delle API: `steps_done` conta i passi finiti bene, `current_step` è il passo
cominciato e non ancora chiuso (None se il task non è attivo), `effects` conta gli effetti e quelli reversibili non ancora annullati, `reverted_at` è
quando è partito il ritorno indietro; `external` riassume il job del runner di un task esterno.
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

# L'inversa del job di un task esterno: elimina il suo ramo (T5A_CONTRACT, punto 6.9)
DELETE_BRANCH_TOOL = "external_delete_branch"

# Un task finito resta nella conversazione (GET /v1/threads/{id}) per questo tempo
RECENT_FINISHED = timedelta(hours=1)

_COLUMNS = ("task_id", "thread_id", "origin_channel", "origin_chat", "request", "mode", "options_json", "provider",
            "status", "cancel_requested", "status_reason", "tag_json", "result_message_id", "created_at", "started_at",
            "finished_at", "reverted_at", "executor", "repo", "job_id", "project", "project_item", "base_ref", "publish",
            "model")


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
                reverted_at TEXT,
                executor TEXT,
                repo TEXT,
                job_id TEXT,
                project TEXT,
                project_item TEXT,
                base_ref TEXT,
                publish INTEGER,
                model TEXT
            )
        """)
        # Database creati prima di T3
        if "reverted_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}:
            conn.execute("ALTER TABLE tasks ADD COLUMN reverted_at TEXT")
        # Database creati prima di T5a: l'esecutore esterno, il repository e il job del runner
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        # Database creati prima di T4a: il progetto del task
        # e prima di T4b: il lavoro del piano
        # e prima di T7.1: il ramo di partenza e l'autorizzazione a pubblicare
        # e il modello chiesto per una CLI con il modello in casa
        for column in ("executor", "repo", "job_id", "project", "project_item", "base_ref", "publish", "model"):
            if column not in columns:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {'INTEGER' if column == 'publish' else 'TEXT'}")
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
    task["publish"] = bool(task.get("publish"))
    return task


def create(thread_id: str, request: str, mode: str, options: Dict[str, Any], provider: Optional[str],
           tag: Optional[Dict[str, Any]], origin_channel: Optional[str] = None,
           origin_chat: Optional[str] = None, executor: Optional[str] = None,
           repo: Optional[str] = None, project: Optional[str] = None,
           project_item: Optional[str] = None, base_ref: Optional[str] = None,
           publish: bool = False, model: Optional[str] = None) -> Dict[str, Any]:
    """Un task nuovo, `submitted`, con il suo primo evento di stato. `executor` e `repo`: un task per un esecutore
    esterno; `project`: lo slug del progetto a cui appartiene; `project_item`: il lavoro del suo piano."""
    task_id = new_task_id()
    created = now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, thread_id, origin_channel, origin_chat, request, mode, options_json, provider, "
            "status, cancel_requested, tag_json, created_at, executor, repo, project, project_item, base_ref, publish, "
            "model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task_id, thread_id, origin_channel, origin_chat, request, mode,
             json.dumps(options, ensure_ascii=False, default=str), provider, SUBMITTED,
             json.dumps(tag, ensure_ascii=False) if tag else None, created, executor, repo, project, project_item,
             base_ref, int(publish), model))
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


def unread_notes(task_id: str) -> List[Dict[str, Any]]:
    """Le note del task non ancora lette, in ordine, senza segnarle (chi le inoltra le segna dopo, con `mark_notes_read`)."""
    with _connect() as conn:
        rows = conn.execute("SELECT id, data_json FROM task_events WHERE task_id = ? AND type = 'note' ORDER BY id",
                            (task_id,)).fetchall()
    notes = [{"id": r["id"], **json.loads(r["data_json"])} for r in rows]
    return [n for n in notes if not n.get("read_at")]


def mark_notes_read(note_ids: List[int], applied: bool = True) -> None:
    """Segna lette le note indicate (come `take_notes`)."""
    with _connect() as conn:
        for note_id in note_ids:
            row = conn.execute("SELECT data_json FROM task_events WHERE id = ?", (note_id,)).fetchone()
            if row is None:
                continue
            data = json.loads(row["data_json"])
            data.update(read_at=now(), applied=applied)
            conn.execute("UPDATE task_events SET data_json = ? WHERE id = ?",
                         (json.dumps(data, ensure_ascii=False, default=str), note_id))


def count_executor_since(executor: str, since: str) -> int:
    """I task per l'esecutore creati da `since` (ISO, UTC) in poi, di qualunque stato."""
    with _connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM tasks WHERE executor = ? AND created_at >= ?",
                            (executor, since)).fetchone()[0]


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


def project_tasks(slug: str) -> List[Dict[str, Any]]:
    """I task di un progetto, i più recenti prima."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tasks WHERE project = ? ORDER BY created_at DESC, rowid DESC", (slug,)).fetchall()
    return [_row(r) for r in rows]


def unlink_project(slug: str) -> None:
    """I task di un progetto eliminato restano, senza progetto."""
    with _connect() as conn:
        conn.execute("UPDATE tasks SET project = NULL, project_item = NULL WHERE project = ?", (slug,))


def project_counts() -> Dict[str, Dict[str, int]]:
    """Per ogni progetto, `{total, active}` dei suoi task."""
    with _connect() as conn:
        rows = conn.execute("SELECT project, status, COUNT(*) AS n FROM tasks WHERE project IS NOT NULL "
                            "GROUP BY project, status").fetchall()
    counts: Dict[str, Dict[str, int]] = {}
    for r in rows:
        entry = counts.setdefault(r["project"], {"total": 0, "active": 0})
        entry["total"] += r["n"]
        if r["status"] in ACTIVE:
            entry["active"] += r["n"]
    return counts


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


def approvals(task_events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Le richieste di approvazione del task, in ordine: `request_id`, `message_id` (il messaggio che la porta nella
    conversazione) e `decision` (`approved`, `denied`, `expired`, `canceled`; None finché aspetta). La conversazione ne
    raggruppa i messaggi sotto il task (W18)."""
    asked: Dict[str, Dict[str, Any]] = {}
    for event in task_events:
        if event["type"] != "approval":
            continue
        data = event["data"]
        request_id = data.get("request_id")
        if data.get("message_id"):
            asked[request_id] = {"request_id": request_id, "message_id": data["message_id"], "decision": None}
        elif data.get("decision") and request_id in asked:
            asked[request_id]["decision"] = data["decision"]
    return list(asked.values())


def external(task: Dict[str, Any], task_events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Il job del runner di un task esterno: `None` finché il runner non ha dato un job; i campi del risultato sono `None`
    finché il job non è finito. `branch_deleted`: il ritorno indietro ha eliminato il ramo. `published`: l'ultimo evento
    `published` (T5B_CONTRACT), o `None`."""
    job = next((e["data"] for e in task_events if e["type"] == "job"), None)
    if not task.get("executor") or job is None:
        return None
    result = next((e["data"] for e in reversed(task_events) if e["type"] == "job_result"), {})
    published = next((e["data"] for e in reversed(task_events) if e["type"] == "published"), None)
    deleted = any(e["undone"] and (e["data"].get("inverse") or {}).get("tool") == DELETE_BRANCH_TOOL
                  for e in effects(task_events))
    return {"job_id": job.get("job_id"), "branch": job.get("branch"), "diff_stat": result.get("diff_stat"),
            "changed_paths": result.get("changed_paths"), "commit": result.get("commit"), "tests": result.get("tests"),
            "seconds": result.get("seconds"), "model": result.get("model"), "branch_deleted": deleted,
            "published": ({"remote": published.get("remote"), "compare_url": published.get("compare_url"),
                           "at": published.get("at")} if published else None)}


def request_info(task: Dict[str, Any]) -> Dict[str, Any]:
    """Con che argomenti il task è partito, per la sua pagina (W17): `model`, `security_mode` (impostazione del turno),
    `delegation` (la scelta dell'utente: auto, always, never), `web_search` e la decisione del router (`route_decision`:
    `mode`, `web_search_needed`, `effort`). Solo questi campi: le opzioni contengono anche le immagini e gli stili del
    canale. Un campo che il task non ha manca."""
    options = task.get("options") or {}
    info = {k: options[k] for k in ("model", "security_mode", "delegation", "web_search")
            if isinstance(options.get(k), (str, bool)) and options[k] != ""}
    decision = options.get("route_decision")
    if isinstance(decision, dict):
        info["route_decision"] = {k: decision[k] for k in ("mode", "web_search_needed", "effort") if decision.get(k) is not None}
    return info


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
        # Un task finito non ha un passo in corso: un fallimento o un annullamento lascia l'evento di inizio senza fine
        "current_step": progress["current"] if task["status"] in ACTIVE else None,
        "reverted_at": task.get("reverted_at"),  # quando il ritorno indietro è partito (blocca un secondo clic)
        "revert_done": any(e["type"] == "revert_done" for e in task_events),
        "effects": {"total": len(effects(task_events)), "reversible": len(pending_reversible(task_events))},
        "approvals": approvals(task_events),
        "executor": task.get("executor"),
        "base_ref": task.get("base_ref"),
        "model": task.get("model"),
        "publish": bool(task.get("publish")),
        "repo": task.get("repo"),
        "project": task.get("project"),
        "project_item": task.get("project_item"),
        "external": external(task, task_events),
    }
