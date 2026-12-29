"""Audit log persistente di ogni tool call (Fase 0.4)."""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.sqlite_utils import ensure_columns
from app.memory import chat_modes
from app.users import roles

logger = logging.getLogger("audit_log")

# Le righe delle decisioni del revisore della modalità auto (auto_approved, auto_denied, auto_asked, auto_shadow): non
# sono chiamate a tool, e i conteggi delle chiamate le escludono
AUTO_REVIEW_REGISTRY = "auto_review"


def _get_conn():
    return sqlite3.connect(settings.checkpoint_db_path)


def init_audit_db():
    conn = _get_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                thread_id TEXT,
                mode TEXT,
                tool_name TEXT NOT NULL,
                registry TEXT,
                arguments_json TEXT,
                result_summary TEXT,
                is_error INTEGER DEFAULT 0,
                duration_ms INTEGER,
                automation_id TEXT,
                run_id TEXT,
                step_run_id TEXT
            )
        """)
        # Sensibilità dei dati (app.security.flows): etichetta degli argomenti, destinazione, esito del controllo
        ensure_columns(conn, "audit_log", {"label": "TEXT", "destination": "TEXT", "flow": "TEXT"})
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_thread ON audit_log(thread_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_auto ON audit_log(automation_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_log(run_id)")
        conn.commit()
    finally:
        conn.close()


def log_tool_call(
    tool_name: str,
    arguments: Dict[str, Any],
    *,
    thread_id: Optional[str] = None,
    mode: Optional[str] = None,
    registry: Optional[str] = None,
    result: Any = None,
    is_error: bool = False,
    duration_ms: Optional[int] = None,
    automation_id: Optional[str] = None,
    run_id: Optional[str] = None,
    step_run_id: Optional[str] = None,
    flow: Optional[Dict[str, Any]] = None,
) -> None:
    """Registra in modo persistente una chiamata a un tool. Mai bloccante.

    `flow`: {"label", "destination", "flow"} del controllo di sensibilità: allow, clean (argomenti riscritti),
    memory_not_disclosed (fermata solo da parti riservate che il modello locale dice non rivelate, design 9.8 e 9.9),
    ask, approved (approvata rispondendo alla sua conferma), permitted (coperta da un permesso già dato per la chat),
    deny."""
    if chat_modes.incognito_turn():
        # Resta che un tool è stato chiamato, non con cosa né con che risultato
        arguments, result = {"incognito": True}, None
    if roles.current() is not None:
        # Il turno di un ospite: resta anche chi era, mai il testo
        arguments, result = {"incognito": True, "guest": roles.actor_var.get()}, None
    try:
        if isinstance(result, (dict, list)):
            result_str = json.dumps(result, ensure_ascii=False, default=str)[:2000]
        else:
            result_str = str(result)[:2000] if result is not None else None

        conn = _get_conn()
        conn.execute(
            """INSERT INTO audit_log
               (timestamp, thread_id, mode, tool_name, registry, arguments_json, result_summary, is_error, duration_ms,
                automation_id, run_id, step_run_id, label, destination, flow)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                datetime.now(timezone.utc).isoformat(),
                thread_id,
                mode,
                tool_name,
                registry,
                json.dumps(arguments, ensure_ascii=False, default=str),
                result_str,
                1 if is_error else 0,
                duration_ms,
                automation_id,
                run_id,
                step_run_id,
                (flow or {}).get("label"),
                (flow or {}).get("destination"),
                (flow or {}).get("flow"),
            ),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning(f"Impossibile scrivere audit log: {e}")


def get_recent(
    limit: int = 100,
    thread_id: Optional[str] = None,
    automation_id: Optional[str] = None,
    run_id: Optional[str] = None,
):
    """Restituisce le ultime N voci di audit (per endpoint diagnostico o run inspector)."""
    try:
        conn = _get_conn()
        conn.row_factory = sqlite3.Row
        conditions = []
        params = []
        if thread_id:
            conditions.append("thread_id = ?")
            params.append(thread_id)
        if automation_id:
            conditions.append("automation_id = ?")
            params.append(automation_id)
        if run_id:
            conditions.append("run_id = ?")
            params.append(run_id)

        query = "SELECT * FROM audit_log"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(query, tuple(params)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.warning(f"Impossibile leggere audit log: {e}")
        return []


def count_calls(key: str, since: str) -> Tuple[int, int]:
    """(chiamate, errori) dei tool di un turno: `key` è il thread della chat o la run dell'automazione."""
    conn = _get_conn()
    try:
        calls, errors = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(is_error), 0) FROM audit_log WHERE (thread_id = ? OR run_id = ?) AND timestamp >= ? "
            "AND COALESCE(registry, '') != ?",
            (key, key, since, AUTO_REVIEW_REGISTRY),
        ).fetchone()
        return int(calls), int(errors)
    finally:
        conn.close()


def tool_stats(since: str) -> List[Dict[str, Any]]:
    """Per tool dalla data `since`: chiamate, errori e durate (media e 95° percentile), più lenti per primi."""
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT tool_name, is_error, duration_ms FROM audit_log WHERE timestamp >= ? AND result_summary NOT LIKE '{\"approval_pending\"%' "
            "AND COALESCE(registry, '') != ?",
            (since, AUTO_REVIEW_REGISTRY),
        ).fetchall()
    finally:
        conn.close()
    by_tool: Dict[str, Dict[str, Any]] = {}
    for tool, is_error, duration in rows:
        entry = by_tool.setdefault(tool, {"tool": tool, "calls": 0, "errors": 0, "durations": []})
        entry["calls"] += 1
        entry["errors"] += int(is_error or 0)
        if duration:
            entry["durations"].append(duration)
    stats = []
    for entry in by_tool.values():
        durations = sorted(entry.pop("durations"))
        entry["avg_ms"] = round(sum(durations) / len(durations)) if durations else None
        entry["p95_ms"] = durations[min(len(durations) - 1, int(len(durations) * 0.95))] if durations else None
        stats.append(entry)
    return sorted(stats, key=lambda s: s["avg_ms"] or 0, reverse=True)


# Cose a cui l'utente può abbassare l'etichetta a mano: destinazione con cui finiscono nell'audit
LABEL_TARGETS = ("thread", "fact", "kb")


def log_label_lowered(target: str, previous: str, new: str, *, subject: Optional[str] = None,
                      thread_id: Optional[str] = None) -> bool:
    """Etichetta di una conversazione, di un fatto o di un documento abbassata a mano: resta nell'audit (alzarla è
    sempre lecito e non viene registrato). `subject` dice quale, per esempio "fatto #12"."""
    from app.security.flows import Label
    if target not in LABEL_TARGETS:
        raise ValueError(f"Destinazione non valida per un cambio di etichetta: {target!r}")
    if Label.parse(new) >= Label.parse(previous):
        return False
    args: Dict[str, Any] = {"from": previous, "to": new}
    if subject:
        args["subject"] = subject
    log_tool_call(f"{target}_sensitivity", args, thread_id=thread_id, registry="security", result={"lowered": True},
                  flow={"label": new, "destination": target, "flow": "lowered"})
    return True


# Esiti di un'uscita contati per destinazione nella vista delle uscite di dati
FLOW_OUTCOMES = ("allow", "clean", "memory_not_disclosed", "ask", "approved", "permitted", "deny", "lowered")


def flow_summary(since: str, recent: int = 20) -> Dict[str, Any]:
    """Uscite di dati dalla data `since` (app.security.flows): per destinazione quante consentite, riscritte, verificate
    dal modello locale, chieste, autorizzate rispondendo a una conferma, coperte da un permesso per la chat e negate;
    le ultime richieste di conferma e le etichette abbassate a mano (conversazioni, fatti, documenti).

    `approved_share` (design 9.9, metrica del rumore): la quota delle conferme chieste nel periodo che l'utente ha
    approvato così com'erano (approved / ask, al massimo 1; None senza conferme). Le conferme non hanno modifiche
    possibili: approvarne una vuol dire approvare il testo mostrato. Una quota vicina a 1 dice che le conferme sono
    rumore. Un'approvazione può cadere nel periodo dopo una conferma chiesta prima: da qui il limite a 1."""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT destination, label, flow, COUNT(*) AS n FROM audit_log WHERE flow IS NOT NULL AND timestamp >= ? "
            "GROUP BY destination, label, flow", (since,)).fetchall()
        latest = conn.execute(
            "SELECT timestamp, thread_id, automation_id, tool_name, label, destination, flow, arguments_json FROM audit_log "
            "WHERE flow IN ('ask', 'deny', 'lowered') AND timestamp >= ? ORDER BY id DESC LIMIT ?", (since, recent)).fetchall()
    finally:
        conn.close()
    by_destination: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        entry = by_destination.setdefault(r["destination"], {"destination": r["destination"],
                                                              **{k: 0 for k in FLOW_OUTCOMES}, "labels": {}})
        entry[r["flow"]] = entry.get(r["flow"], 0) + r["n"]
        entry["labels"][r["label"]] = entry["labels"].get(r["label"], 0) + r["n"]
    for entry in by_destination.values():
        entry["approved_share"] = round(min(entry["approved"] / entry["ask"], 1.0), 3) if entry["ask"] else None
    events = []
    for r in latest:
        item = dict(r)
        try:
            args = json.loads(item.pop("arguments_json") or "{}")
        except ValueError:
            args = {}
        # Solo cosa permette di riconoscere la richiesta: la query o l'indirizzo, accorciati
        change = f"{args.get('from')} → {args.get('to')}" if "to" in args else ""
        if change and args.get("subject"):
            change = f"{args['subject']}: {change}"
        item["summary"] = str(args.get("summary") or args.get("query") or args.get("url") or args.get("image_path_or_url") or change)[:160]
        events.append(item)
    return {"destinations": sorted(by_destination.values(), key=lambda e: -(e["ask"] + e["deny"])), "recent": events}
