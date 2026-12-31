"""Ciò che la revisione ha letto e trovato, nel database delle proposte (`perception.db`)."""
import json
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence

from app.memory import chat_modes, thread_store
from app.perception import store as db
from app.review.find import Found

KEEP_DAYS = 90  # problemi, e ciò che si è già proposto
TYPES = ("rule", "fix")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS review_problems (id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL,"
    " message_id TEXT NOT NULL, kind TEXT NOT NULL, quote TEXT NOT NULL, summary TEXT NOT NULL, tools_json TEXT NOT NULL,"
    " found_at TEXT NOT NULL, proposal_id TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_review_problems_thread ON review_problems (thread_id)",
    # Fin dove si è letta ogni conversazione: quanti messaggi e quale era l'ultimo
    "CREATE TABLE IF NOT EXISTS review_read (thread_id TEXT PRIMARY KEY, messages INTEGER NOT NULL, last_id TEXT NOT NULL)",
    # Ciò che una proposta ha in più. Resta anche quando la proposta scade, per non rifarla; `counted`: regge anche da sola,
    # su errori contati e non su una conversazione
    "CREATE TABLE IF NOT EXISTS review_proposals (proposal_id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL,"
    " tool TEXT NOT NULL, counted INTEGER NOT NULL, created_at TEXT NOT NULL)",
)


def init_db() -> None:
    with db.connect() as conn:
        for statement in _SCHEMA:
            conn.execute(statement)


def state(key: str) -> Optional[str]:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM state WHERE key = ?", (f"review_{key}",)).fetchone()
    return row["value"] if row and row["value"] else None


def set_state(**values: Any) -> None:
    with db.connect() as conn:
        conn.executemany("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)",
                         [(f"review_{k}", "" if v is None else str(v)) for k, v in values.items()])


# --- Lettura -----------------------------------------------------------------------------------------

def readable(thread_id: str) -> bool:
    """La conversazione c'è ancora e non è isolata."""
    return thread_store.conversation_exists(thread_id) and not chat_modes.of_thread(thread_id).isolated


def next_thread(since: datetime, until: datetime) -> Optional[str]:
    """La prima conversazione con qualcosa di nuovo tra `since` e `until`. Quelle dei task (`task:<id>`) non sono della persona."""
    conn = thread_store._get_conn()
    try:
        rows = conn.execute(
            "SELECT thread_id, MAX(created_at) AS last, MIN(sender) != MAX(sender) AS answered FROM thread_messages"
            " WHERE thread_id NOT LIKE 'task:%' GROUP BY thread_id HAVING last >= ? AND last < ? AND answered ORDER BY last",
            tuple(at.strftime("%Y-%m-%d %H:%M:%S") for at in (since, until))).fetchall()
        last = {r[0]: conn.execute("SELECT message_id, (SELECT COUNT(*) FROM thread_messages WHERE thread_id = ?) FROM"
                                   " thread_messages WHERE thread_id = ? ORDER BY rowid DESC LIMIT 1", (r[0], r[0])).fetchone()
                for r in rows}
    finally:
        conn.close()
    with db.connect() as conn2:
        read = {r["thread_id"]: (r["last_id"], r["messages"]) for r in conn2.execute("SELECT * FROM review_read")}
    return next((r[0] for r in rows if read.get(r[0]) != tuple(last[r[0]]) and readable(r[0])), None)


def read_until(thread_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT messages FROM review_read WHERE thread_id = ?", (thread_id,)).fetchone()
    return row["messages"] if row else 0


def save_read(thread_id: str, messages: Sequence[Dict[str, Any]], found: Iterable[Found], tools: Dict[str, List[str]],
              now: datetime) -> bool:
    """Segna la conversazione come letta e tiene i problemi nuovi. False se nel frattempo è stata cancellata o isolata: chi lo
    fa toglie i suoi problemi (`forget`) dopo averla cambiata, quindi ciò che si scrive qui prima lo vede."""
    with db.LOCK, db.connect() as conn:
        if not readable(thread_id):
            return False
        known = {r["message_id"] for r in conn.execute("SELECT message_id FROM review_problems WHERE thread_id = ?", (thread_id,))}
        for problem in found:
            if problem.message_id not in known:
                conn.execute("INSERT INTO review_problems (thread_id, message_id, kind, quote, summary, tools_json, found_at)"
                             " VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (thread_id, problem.message_id, problem.kind, problem.quote, problem.summary,
                              json.dumps(tools.get(problem.message_id, [])), db.stamp(now)))
        conn.execute("INSERT OR REPLACE INTO review_read (thread_id, messages, last_id) VALUES (?, ?, ?)",
                     (thread_id, len(messages), messages[-1]["id"]))
    return True


def failing_tools(since: datetime, least: int, share: float) -> List[Dict[str, Any]]:
    """Gli strumenti che falliscono spesso nelle conversazioni dell'amministratore non isolate: `tool`, `errors`, `calls` e
    l'errore più recente. Le chiamate in incognito e degli altri utenti non contano."""
    conn = thread_store._get_conn()
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT a.tool_name AS tool, COUNT(*) AS calls, SUM(a.is_error) AS errors, MAX(CASE WHEN a.is_error THEN a.id END) AS last"
            " FROM audit_log a JOIN thread_metadata t ON t.thread_id = a.thread_id WHERE a.timestamp >= ? AND"
            " COALESCE(t.isolated, 0) = 0 AND a.automation_id IS NULL AND COALESCE(a.arguments_json, '') NOT LIKE '{\"incognito\": true%'"
            " GROUP BY a.tool_name HAVING errors >= ? AND errors >= calls * ? ORDER BY errors DESC LIMIT 5",
            (since.isoformat(), least, share)).fetchall()
        return [{"tool": r["tool"], "errors": r["errors"], "calls": r["calls"],
                 "error": conn.execute("SELECT result_summary FROM audit_log WHERE id = ?", (r["last"],)).fetchone()[0] or ""}
                for r in rows]
    finally:
        conn.close()


# --- Problemi e proposte -----------------------------------------------------------------------------

def loose_problems(limit: int) -> List[Dict[str, Any]]:
    """I problemi non ancora in una proposta, i più recenti, in ordine di arrivo."""
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM review_problems WHERE proposal_id IS NULL ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "tools": json.loads(r["tools_json"])} for r in reversed(rows)]


def count_loose() -> int:
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM review_problems WHERE proposal_id IS NULL").fetchone()[0]


def already_proposed() -> List[Dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT type, title, tool, counted FROM review_proposals ORDER BY created_at DESC LIMIT 40")]


def save_proposal(kind: str, title: str, details: str, reason: str, tool: str, problem_ids: Sequence[int], counted: bool,
                  now: datetime) -> Optional[str]:
    """None se le prove non ci sono più (una conversazione cancellata mentre il modello rispondeva)."""
    marks = ",".join("?" * len(problem_ids))
    with db.LOCK, db.connect() as conn:
        left = conn.execute(f"SELECT COUNT(*) FROM review_problems WHERE proposal_id IS NULL AND id IN ({marks})", tuple(problem_ids)).fetchone()[0]
        if left < len(problem_ids):
            return None
        proposal_id, at = f"prp_{secrets.token_hex(8)}", db.stamp(now)
        conn.execute("INSERT INTO proposals (id, type, status, title, details, quote, date_said, date, reason, source_id,"
                     " observed_at, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?, '', '', '', ?, 'review', ?, ?, ?)",
                     (proposal_id, kind, title, details, reason, at, at, at))
        conn.execute("INSERT INTO review_proposals VALUES (?, ?, ?, ?, ?, ?)", (proposal_id, kind, title, tool, int(counted), at))
        conn.execute(f"UPDATE review_problems SET proposal_id = ? WHERE id IN ({marks})", (proposal_id, *problem_ids))
        db.count(conn, "proposals_created")
    return proposal_id


def extra(conn: sqlite3.Connection, proposal_id: str) -> Dict[str, Any]:
    """Ciò che la vista di una proposta mostra in più: le prove che ci sono ancora e lo strumento di una regola."""
    rows = conn.execute("SELECT thread_id, quote, summary FROM review_problems WHERE proposal_id = ? ORDER BY id", (proposal_id,)).fetchall()
    out: Dict[str, Any] = {"evidence": [{"thread_id": r["thread_id"], "title": thread_store.get_thread_title(r["thread_id"]) or "Conversazione",
                                         "quote": r["quote"], "summary": r["summary"]} for r in rows]}
    row = conn.execute("SELECT type, tool FROM review_proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
    if row and row["type"] == "rule":
        out["tool"] = row["tool"]
    return out


def forget(thread_id: Optional[str] = None) -> None:
    """La conversazione (o tutte) è stata cancellata o isolata: via i suoi problemi, e le proposte in attesa che reggevano solo
    su di loro. Si chiama dopo averla cambiata."""
    init_db()  # cancellare una conversazione non deve fallire perché queste tabelle non ci sono ancora
    where, params = (" WHERE thread_id = ?", (thread_id,)) if thread_id else ("", ())
    with db.LOCK, db.connect() as conn:
        touched = [r[0] for r in conn.execute(f"SELECT DISTINCT proposal_id FROM review_problems{where}", params) if r[0]]
        conn.execute(f"DELETE FROM review_problems{where}", params)
        conn.execute(f"DELETE FROM review_read{where}", params)
        for proposal_id in touched:
            conn.execute("DELETE FROM proposals WHERE id = ? AND status = 'pending' AND NOT EXISTS"
                         " (SELECT 1 FROM review_problems WHERE proposal_id = proposals.id) AND NOT EXISTS"
                         " (SELECT 1 FROM review_proposals r WHERE r.proposal_id = proposals.id AND r.counted)", (proposal_id,))
            # Il titolo nasce anche da quella conversazione: se la proposta non c'è più, non resta neanche lui
            conn.execute("DELETE FROM review_proposals WHERE proposal_id = ? AND proposal_id NOT IN (SELECT id FROM proposals)", (proposal_id,))


def purge(now: datetime) -> None:
    before = db.stamp(now - timedelta(days=KEEP_DAYS))
    with db.LOCK, db.connect() as conn:
        conn.execute("DELETE FROM review_problems WHERE found_at < ?", (before,))
        conn.execute("DELETE FROM review_proposals WHERE created_at < ? AND proposal_id NOT IN (SELECT id FROM proposals)", (before,))
