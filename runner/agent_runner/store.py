"""Job store: SQLite in `data_dir`. Jobs, their events and their notes.

All access happens on the event loop thread; the writes are small.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TERMINAL = ("completed", "failed", "canceled")
# Columns added to `jobs` after the first version: a database from before gets them at start, with NULL (`offline`: 0)
# for its old jobs
ADDED_COLUMNS = {"published_at": "TEXT", "base_used": "TEXT", "base_date": "TEXT", "fetched": "INTEGER",
                 "fetch_error": "TEXT", "left_out": "INTEGER", "project": "TEXT", "offline": "INTEGER NOT NULL DEFAULT 0",
                 "model": "TEXT"}
STATUSES = ("submitted", "working", *TERMINAL)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    cli TEXT NOT NULL,
    repo TEXT NOT NULL,
    brief TEXT NOT NULL,
    base_ref TEXT,
    base_sha TEXT,
    test_command TEXT,
    minutes INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    day TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    session_id TEXT,
    branch TEXT NOT NULL,
    branch_deleted INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    published_at TEXT,
    base_used TEXT,
    base_date TEXT,
    fetched INTEGER,
    fetch_error TEXT,
    left_out INTEGER,
    project TEXT,
    offline INTEGER NOT NULL DEFAULT 0,
    model TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs (status, seq);
CREATE INDEX IF NOT EXISTS jobs_day ON jobs (cli, day);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_job ON events (job_id, id);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delivered_at TEXT
);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def today() -> str:
    """The day the daily caps count: local date of the machine."""
    return datetime.now().astimezone().date().isoformat()


def valid(text: str) -> str:
    """Without the halves of characters that JSON lets in: they cannot be written as UTF-8, and break whoever reads them."""
    return text.encode("utf-8", "replace").decode()


def _dump(value: Any) -> str:
    return valid(json.dumps(value, ensure_ascii=False))


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        present = {row["name"] for row in self.db.execute("PRAGMA table_info(jobs)")}
        for column, kind in ADDED_COLUMNS.items():
            if column not in present:
                self.db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
        self.listeners: list[Callable[[dict], None]] = []

    def close(self) -> None:
        self.db.close()

    # ── jobs ──────────────────────────────────────────────────────────────────

    def create_job(self, job: dict[str, Any]) -> None:
        row = dict(job, test_command=json.dumps(job["test_command"]) if job.get("test_command") else None)
        cols = ", ".join(row)
        marks = ", ".join(f":{key}" for key in row)
        self.db.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks})", row)

    def get(self, job_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _job(row) if row else None

    def list(self, status: str | None = None, limit: int = 200) -> list[dict]:
        if status:
            rows = self.db.execute("SELECT * FROM jobs WHERE status = ? ORDER BY seq DESC LIMIT ?", (status, limit))
        else:
            rows = self.db.execute("SELECT * FROM jobs ORDER BY seq DESC LIMIT ?", (limit,))
        return [_job(row) for row in rows]

    def by_status(self, status: str) -> list[dict]:
        """Oldest first: the FIFO order of the queue."""
        return [_job(row) for row in self.db.execute("SELECT * FROM jobs WHERE status = ? ORDER BY seq", (status,))]

    def count_day(self, cli: str, day: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM jobs WHERE cli = ? AND day = ?", (cli, day)).fetchone()[0]

    def update(self, job_id: str, **fields: Any) -> None:
        if "result" in fields and fields["result"] is not None:
            fields["result"] = _dump(fields["result"])
        fields = {key: valid(value) if isinstance(value, str) else value for key, value in fields.items()}
        sets = ", ".join(f"{key} = :{key}" for key in fields)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = :_id", {**fields, "_id": job_id})

    # ── events ────────────────────────────────────────────────────────────────

    def add_event(self, job_id: str, kind: str, data: dict | None = None) -> dict:
        event = {"job_id": job_id, "ts": now(), "kind": kind, "data": data or {}}
        cur = self.db.execute(
            "INSERT INTO events (job_id, ts, kind, data) VALUES (?, ?, ?, ?)",
            (job_id, event["ts"], kind, _dump(event["data"])),
        )
        event["id"] = cur.lastrowid
        for listener in list(self.listeners):
            listener(event)
        return event

    def events(self, job_id: str, after: int = 0) -> list[dict]:
        rows = self.db.execute("SELECT * FROM events WHERE job_id = ? AND id > ? ORDER BY id", (job_id, after))
        return [
            {"id": row["id"], "job_id": row["job_id"], "ts": row["ts"], "kind": row["kind"], "data": json.loads(row["data"])}
            for row in rows
        ]

    # ── notes ─────────────────────────────────────────────────────────────────

    def add_note(self, job_id: str, text: str) -> int:
        cur = self.db.execute("INSERT INTO notes (job_id, text, created_at) VALUES (?, ?, ?)", (job_id, text, now()))
        return int(cur.lastrowid or 0)

    def pending_notes(self, job_id: str) -> list[dict]:
        rows = self.db.execute("SELECT id, text FROM notes WHERE job_id = ? AND delivered_at IS NULL ORDER BY id", (job_id,))
        return [dict(row) for row in rows]

    def mark_delivered(self, note_ids: list[int]) -> None:
        stamp = now()
        self.db.executemany("UPDATE notes SET delivered_at = ? WHERE id = ?", [(stamp, note_id) for note_id in note_ids])

    def notes(self, job_id: str) -> list[dict]:
        rows = self.db.execute("SELECT id, text, created_at, delivered_at FROM notes WHERE job_id = ? ORDER BY id", (job_id,))
        return [dict(row) for row in rows]


def _job(row: sqlite3.Row) -> dict:
    job = dict(row)
    job.pop("seq")
    job["test_command"] = json.loads(job["test_command"]) if job["test_command"] else None
    job["result"] = json.loads(job["result"]) if job["result"] else None
    job["branch_deleted"] = bool(job["branch_deleted"])
    job["offline"] = bool(job["offline"])
    if job["fetched"] is not None:
        job["fetched"] = bool(job["fetched"])
    return job
