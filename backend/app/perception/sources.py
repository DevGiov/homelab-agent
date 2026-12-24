"""Le fonti: nascono alla prima osservazione con i valori di base, l'utente ne cambia modalità, orari, soglie o le
spegne. La modalità la applicano le regole (app.perception.rules), con ciò che il dispositivo dichiara (`requested`)."""
import json
import sqlite3
from dataclasses import asdict
from typing import Any, Dict, List, Mapping, Optional

from app.perception import store
from app.perception.rules import SourcePolicy, Threshold

MODES = ("on_request", "scheduled", "continuous")


def _policy(row: sqlite3.Row) -> SourcePolicy:
    thresholds = {name: Threshold(**values) for name, values in json.loads(row["thresholds_json"]).items()}
    return SourcePolicy(bool(row["enabled"]), row["mode"], row["quiet_hours"], row["scheduled_hours"], thresholds)


def _view(row: sqlite3.Row) -> Dict[str, Any]:
    policy = _policy(row)
    return {"source_id": row["source_id"], "mode": policy.mode, "enabled": policy.enabled,
            "quiet_hours": policy.quiet_hours, "scheduled_hours": policy.scheduled_hours,
            "thresholds": {k: asdict(v) for k, v in policy.thresholds.items()},
            "created_at": row["created_at"], "last_seen": row["last_seen"]}


def touch(conn: sqlite3.Connection, source_id: str, seen_at: str) -> SourcePolicy:
    """La fonte (creata se è nuova) ha mandato qualcosa: le sue regole."""
    conn.execute("INSERT INTO sources (source_id, created_at, last_seen) VALUES (?, ?, ?)"
                 " ON CONFLICT(source_id) DO UPDATE SET last_seen = excluded.last_seen", (source_id, seen_at, seen_at))
    return _policy(conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone())


def get(source_id: str) -> Optional[Dict[str, Any]]:
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
    return _view(row) if row else None


def list_sources() -> List[Dict[str, Any]]:
    with store.connect() as conn:
        rows = conn.execute("SELECT * FROM sources ORDER BY source_id").fetchall()
    return [_view(r) for r in rows]


def update(source_id: str, changes: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """`changes`: `mode`, `enabled`, `quiet_hours`, `scheduled_hours`, `thresholds` (tutte, al posto di quelle di prima),
    già validati. None se la fonte non c'è."""
    columns = {key: changes[key] for key in ("mode", "quiet_hours", "scheduled_hours") if key in changes}
    if "enabled" in changes:
        columns["enabled"] = int(changes["enabled"])
    if "thresholds" in changes:
        columns["thresholds_json"] = json.dumps(changes["thresholds"], ensure_ascii=False)
    if columns:
        with store.connect() as conn:
            conn.execute(f"UPDATE sources SET {', '.join(f'{k} = ?' for k in columns)} WHERE source_id = ?",
                         (*columns.values(), source_id))
    return get(source_id)
