"""Richieste di approvazione persistenti (`automation_approvals`)."""
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.automations.db.connection import get_db_connection

logger = logging.getLogger("automations.db")


def create_automation_approval(req_data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    conn = get_db_connection(db_path)
    try:
        conn.execute("""
            INSERT INTO automation_approvals (
                request_id, run_id, step_run_id, tool_name, arguments_json,
                command_preview, command_prefix, risk_reason, status,
                created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(request_id) DO UPDATE SET
                status = excluded.status,
                command_preview = excluded.command_preview,
                risk_reason = excluded.risk_reason
        """, (
            req_data["request_id"],
            req_data["run_id"],
            req_data.get("step_run_id"),
            req_data["tool_name"],
            json.dumps(req_data.get("arguments", {}), ensure_ascii=False),
            req_data.get("command_preview"),
            req_data.get("command_prefix"),
            req_data.get("risk_reason"),
            req_data.get("status", "pending"),
            req_data.get("created_at", datetime.now(timezone.utc).isoformat()),
            req_data.get("expires_at", datetime.now(timezone.utc).isoformat())
        ))
        conn.commit()
    finally:
        conn.close()
    return req_data


def _from_row(row: Any) -> Dict[str, Any]:
    """Una riga come dict: argomenti e decisione del revisore (`auto_review`, None se non c'è) decodificati."""
    d = dict(row)
    d["arguments"] = json.loads(d.pop("arguments_json", None) or "{}")
    raw = d.pop("auto_review_json", None)
    try:
        d["auto_review"] = json.loads(raw) if raw else None
    except ValueError:
        d["auto_review"] = None
    return d


def get_automation_approval(request_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM automation_approvals WHERE request_id = ?", (request_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return _from_row(row)
    finally:
        conn.close()


def conclude_auto_review(request_id: str, status: str, auto_review: Dict[str, Any], resolved_by: Optional[str] = None,
                         db_path: Optional[str] = None) -> bool:
    """La richiesta esce dalla revisione della modalità auto (W15): `pending` (decide l'utente), `approved` / `denied`
    (ha deciso il revisore, `resolved_by`) o `expired` (turno fermato). Solo da `reviewing`: una richiesta già decisa
    non cambia."""
    now = datetime.now(timezone.utc).isoformat()
    review_json = json.dumps(auto_review, ensure_ascii=False, default=str)
    conn = get_db_connection(db_path)
    try:
        if status in ("approved", "denied"):
            cur = conn.execute("""
                UPDATE automation_approvals
                SET status = ?, auto_review_json = ?, resolution_action = ?, resolved_by = ?, resolved_at = ?
                WHERE request_id = ? AND status = 'reviewing'
            """, (status, review_json, status, resolved_by, now, request_id))
        else:
            cur = conn.execute("""
                UPDATE automation_approvals SET status = ?, auto_review_json = ?
                WHERE request_id = ? AND status = 'reviewing'
            """, (status, review_json, request_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def list_auto_reviews(since: str, limit: int = 1000, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Le richieste con una decisione del revisore create dalla data `since` (ISO UTC), dalla più recente."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("""
            SELECT * FROM automation_approvals
            WHERE auto_review_json IS NOT NULL AND created_at >= ?
            ORDER BY created_at DESC LIMIT ?
        """, (since, limit)).fetchall()
        return [_from_row(r) for r in rows]
    finally:
        conn.close()


def bind_approval_to_run(request_id: str, run_id: str, step_run_id: str, expires_at: str, db_path: Optional[str] = None) -> bool:
    """Una richiesta nata dal guardrail durante una run appartiene alla run: la sua risoluzione la riprende."""
    conn = get_db_connection(db_path)
    try:
        cur = conn.execute("UPDATE automation_approvals SET run_id = ?, step_run_id = ?, expires_at = ? WHERE request_id = ?",
                           (run_id, step_run_id, expires_at, request_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def expire_automation_approval(request_id: str, db_path: Optional[str] = None) -> bool:
    """Segna una richiesta ancora pending (o rimasta in revisione) come expired. Non registra approve né deny."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE automation_approvals
            SET status = 'expired'
            WHERE request_id = ? AND status IN ('pending', 'reviewing')
        """, (request_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def clear_expired_automation_approvals(db_path: Optional[str] = None) -> int:
    """Aggiorna lo stato delle approvazioni scadute a 'expired'."""
    conn = get_db_connection(db_path)
    now = datetime.now(timezone.utc).isoformat()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE automation_approvals
            SET status = 'expired'
            WHERE status IN ('pending', 'reviewing') AND expires_at IS NOT NULL AND expires_at < ?
        """, (now,))
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def list_pending_approvals(run_id: Optional[str] = None, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    # Aggiorna automaticamente le richieste scadute prima della lettura
    clear_expired_automation_approvals(db_path=db_path)

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        if run_id:
            cursor.execute("SELECT * FROM automation_approvals WHERE run_id = ? AND status = 'pending' ORDER BY created_at ASC", (run_id,))
        else:
            cursor.execute("SELECT * FROM automation_approvals WHERE status = 'pending' ORDER BY created_at ASC")
        return [_from_row(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def delete_automation_approval(request_id: str, db_path: Optional[str] = None) -> bool:
    """Elimina definitivamente un'approvazione dal database."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM automation_approvals WHERE request_id = ?", (request_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# Il nome con cui risolve il revisore della modalità auto (app.security.approvals.AUTO_REVIEWER): solo
# `conclude_auto_review` lo scrive; una risoluzione dell'utente che lo dichiarasse conta come dell'utente
AUTO_REVIEWER = "auto_reviewer"


def user_resolver(resolved_by: Optional[str]) -> str:
    """Chi ha risolto una richiesta dalle API o da un canale: mai il revisore automatico (revisione di W15, M5)."""
    return "user" if not resolved_by or resolved_by == AUTO_REVIEWER else resolved_by


def resolve_automation_approval(request_id: str, action: str, resolved_by: str = "user", db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    resolved_by = user_resolver(resolved_by)
    conn = get_db_connection(db_path)
    now = datetime.now(timezone.utc).isoformat()
    norm_action = "approved" if action.lower() in ("approve", "approved", "true") else "denied"
    try:
        cursor = conn.cursor()
        # Oltre la scadenza la richiesta è scaduta, qualunque sia il click: nessuna decisione registrata
        cursor.execute("""
            UPDATE automation_approvals SET status = 'expired'
            WHERE request_id = ? AND status = 'pending' AND expires_at IS NOT NULL AND expires_at < ?
        """, (request_id, now))
        cursor.execute("""
            UPDATE automation_approvals
            SET status = ?, resolution_action = ?, resolved_by = ?, resolved_at = ?
            WHERE request_id = ? AND status = 'pending'
        """, (norm_action, norm_action, resolved_by, now, request_id))
        conn.commit()
        if cursor.rowcount == 0:
            return None
        return get_automation_approval(request_id, db_path=db_path)
    finally:
        conn.close()
