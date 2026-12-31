"""Ciò che la revisione ha letto e trovato, nel database delle proposte (`perception.db`)."""
import json
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.memory import chat_modes, thread_store
from app.perception import store as db
from app.review.find import Found, quoted
from app.security.audit_log import AUTO_REVIEW_REGISTRY

KEEP_DAYS = 90  # problemi, e ciò che si è già proposto
TYPES = ("rule", "fix")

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


def next_thread(since: datetime, until: datetime) -> Optional[Tuple[str, str]]:
    """La prima conversazione con qualcosa di nuovo tra `since` e `until`, e com'è adesso. Quelle dei task (`task:<id>`) non sono
    della persona."""
    conn = thread_store._get_conn()
    try:
        rows = conn.execute(
            "SELECT thread_id, COUNT(*) || ':' || MAX(rowid) AS mark, MAX(created_at) AS last FROM thread_messages"
            " WHERE thread_id NOT LIKE 'task:%' GROUP BY thread_id HAVING last >= ? AND last < ? AND MIN(sender) != MAX(sender)"
            " ORDER BY last", tuple(at.strftime("%Y-%m-%d %H:%M:%S") for at in (since, until))).fetchall()
    finally:
        conn.close()
    with db.connect() as conn:
        read = {r["thread_id"]: r["mark"] for r in conn.execute("SELECT thread_id, mark FROM review_read")}
    return next(((thread_id, mark) for thread_id, mark, _ in rows if read.get(thread_id) != mark and readable(thread_id)), None)


def read_until(thread_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT messages FROM review_read WHERE thread_id = ?", (thread_id,)).fetchone()
    return row["messages"] if row else 0


def _mark(conn: sqlite3.Connection, thread_id: str, mark: str) -> None:
    conn.execute("INSERT OR REPLACE INTO review_read (thread_id, messages, mark) VALUES (?, ?, ?)",
                 (thread_id, int(mark.partition(":")[0]), mark))


def set_aside(thread_id: str, mark: str) -> None:
    """Non si riesce a leggere: si riprova solo se cambia (o se `unread` la rimette)."""
    with db.LOCK, db.connect() as conn:
        if readable(thread_id):
            _mark(conn, thread_id, mark)


def unread(thread_ids: Iterable[str]) -> None:
    with db.connect() as conn:
        conn.executemany("DELETE FROM review_read WHERE thread_id = ?", [(t,) for t in thread_ids])


def save_read(thread_id: str, mark: str, found: Iterable[Found], tools: Mapping[str, List[str]], now: datetime,
              texts: Callable[[], Mapping[str, str]]) -> bool:
    """Segna la conversazione come letta e tiene i problemi nuovi. `texts`: i messaggi come sono adesso, dopo la risposta del
    modello; una frase che non c'è più (messaggio riscritto o tolto) non si tiene. False se la conversazione è stata cancellata
    o isolata: chi lo fa chiama `forget` dopo averla cambiata, quindi ciò che si scrive qui prima lo vede."""
    with db.LOCK, db.connect() as conn:
        current = texts() if readable(thread_id) else {}
        if not current:
            return False
        for row in conn.execute("SELECT id, message_id, quote FROM review_problems WHERE thread_id = ? AND proposal_id IS NULL",
                                (thread_id,)).fetchall():
            if not quoted(row["quote"], current.get(row["message_id"], "")):
                conn.execute("DELETE FROM review_problems WHERE id = ?", (row["id"],))
        known = {r["message_id"] for r in conn.execute("SELECT message_id FROM review_problems WHERE thread_id = ?", (thread_id,))}
        for problem in found:
            if problem.message_id not in known and quoted(problem.quote, current.get(problem.message_id, "")):
                conn.execute("INSERT INTO review_problems (thread_id, message_id, kind, quote, summary, tools_json, found_at)"
                             " VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (thread_id, problem.message_id, problem.kind, problem.quote, problem.summary,
                              json.dumps(tools.get(problem.message_id, [])), db.stamp(now)))
        _mark(conn, thread_id, mark)
    return True


def failing_tools(since: datetime, least: int, share: float) -> List[Dict[str, Any]]:
    """Gli strumenti che falliscono spesso, in almeno due conversazioni dell'amministratore: `tool`, `errors`, `calls`, l'errore
    più recente e le conversazioni degli errori (`threads`). Non contano i rifiuti e le conferme (non sono errori dello
    strumento), le chiamate in incognito e degli altri utenti, le conversazioni isolate né quelle con un messaggio `secret`."""
    conn = thread_store._get_conn()
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT a.tool_name AS tool, COUNT(*) AS calls, SUM(a.is_error) AS errors, MAX(CASE WHEN a.is_error THEN a.id END) AS last,"
            " JSON_GROUP_ARRAY(DISTINCT CASE WHEN a.is_error THEN a.thread_id END) AS threads"
            " FROM audit_log a JOIN thread_metadata t ON t.thread_id = a.thread_id WHERE a.timestamp >= ?"
            " AND COALESCE(t.isolated, 0) = 0 AND a.automation_id IS NULL AND COALESCE(a.registry, '') != ?"
            " AND COALESCE(a.arguments_json, '') NOT LIKE '{\"incognito\": true%' AND COALESCE(a.label, '') != 'secret'"
            " AND COALESCE(a.result_summary, '') NOT LIKE '{\"approval_pending\"%'"
            " AND COALESCE(a.result_summary, '') NOT LIKE '%\"blocked%'"
            " AND NOT EXISTS (SELECT 1 FROM thread_messages m WHERE m.thread_id = a.thread_id AND m.sensitivity = 'secret')"
            " GROUP BY a.tool_name HAVING errors >= ? AND errors >= calls * ?"
            " AND COUNT(DISTINCT CASE WHEN a.is_error THEN a.thread_id END) >= 2 ORDER BY errors DESC LIMIT 5",
            (since.isoformat(), AUTO_REVIEW_REGISTRY, least, share)).fetchall()
        return [{"tool": r["tool"], "errors": r["errors"], "calls": r["calls"],
                 "threads": [t for t in json.loads(r["threads"]) if t],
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


def already_proposed(now: datetime) -> List[Dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT type, title, tool, counted FROM review_proposals WHERE created_at >= ?"
                                              " ORDER BY created_at DESC LIMIT 40", (db.stamp(now - timedelta(days=KEEP_DAYS)),))]


def save_proposal(kind: str, title: str, details: str, reason: str, tool: str, problem_ids: Sequence[int], counted: bool,
                  counted_threads: Iterable[str], now: datetime) -> Optional[str]:
    """None se una delle conversazioni da cui nasce non c'è più, o è stata isolata mentre il modello rispondeva."""
    marks = ",".join("?" * len(problem_ids))
    with db.LOCK, db.connect() as conn:
        rows = conn.execute(f"SELECT thread_id FROM review_problems WHERE proposal_id IS NULL AND id IN ({marks})",
                            tuple(problem_ids)).fetchall()
        threads = sorted({r["thread_id"] for r in rows} | set(counted_threads))
        if len(rows) < len(problem_ids) or not threads or not all(readable(t) for t in threads):
            return None
        proposal_id, at = f"prp_{secrets.token_hex(8)}", db.stamp(now)
        conn.execute("INSERT INTO proposals (id, type, status, title, details, quote, date_said, date, reason, source_id,"
                     " observed_at, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?, '', '', '', ?, 'review', ?, ?, ?)",
                     (proposal_id, kind, title, details, reason, at, at, at))
        conn.execute("INSERT INTO review_proposals VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (proposal_id, kind, title, tool, int(counted), json.dumps(threads), at))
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
    """La conversazione (o tutte) è stata cancellata o isolata: via i suoi problemi e le proposte non accettate il cui testo nasce
    anche da lei. I problemi delle altre conversazioni tornano liberi, se la proposta era in attesa. Si chiama dopo averla
    cambiata; una proposta che si sta accettando la riguarda `recheck`."""
    db.init_db()  # cancellare una conversazione non deve fallire perché queste tabelle non ci sono ancora
    where, params = (" WHERE thread_id = ?", (thread_id,)) if thread_id else ("", ())
    with db.LOCK, db.connect() as conn:
        conn.execute(f"DELETE FROM review_problems{where}", params)
        conn.execute(f"DELETE FROM review_read{where}", params)
        for row in conn.execute("SELECT proposal_id, threads_json FROM review_proposals").fetchall():
            if thread_id and thread_id not in json.loads(row["threads_json"]):
                continue
            proposal_id = row["proposal_id"]
            proposal = conn.execute("SELECT status FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
            if proposal and proposal["status"] in ("accepted", "accepting"):
                continue  # l'utente l'ha fatta sua
            if proposal and proposal["status"] == "pending":
                conn.execute("UPDATE review_problems SET proposal_id = NULL WHERE proposal_id = ?", (proposal_id,))
            conn.execute("DELETE FROM proposals WHERE id = ?", (proposal_id,))
            conn.execute("DELETE FROM review_proposals WHERE proposal_id = ?", (proposal_id,))


def recheck() -> None:
    """Un'accettazione non riuscita è tornata in attesa: se intanto una sua conversazione è sparita, sparisce anche lei."""
    with db.LOCK, db.connect() as conn:
        rows = conn.execute("SELECT r.threads_json FROM review_proposals r JOIN proposals p ON p.id = r.proposal_id"
                            " WHERE p.status = 'pending'").fetchall()
    for thread_id in {t for r in rows for t in json.loads(r["threads_json"])}:
        if not readable(thread_id):
            forget(thread_id)


def purge(now: datetime) -> None:
    before = db.stamp(now - timedelta(days=KEEP_DAYS))
    with db.LOCK, db.connect() as conn:
        conn.execute("DELETE FROM review_problems WHERE found_at < ?", (before,))
        conn.execute("DELETE FROM review_proposals WHERE created_at < ? AND proposal_id NOT IN (SELECT id FROM proposals)", (before,))
