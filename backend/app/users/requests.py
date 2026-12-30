"""Ciò che un utente chiede all'amministratore (U4_ROLES_CONTRACT, 3). Il turno non si sospende: la richiesta resta qui e la
decisione può arrivare dopo ore. Approvarla esegue quegli argomenti, una volta. Il risultato dello strumento non va
all'utente: gli arriva una frase fissa."""
import json
import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import timedelta
from typing import Any, Dict, List, Mapping, Optional

from app.security.approval_question import question
from app.users import chats, grants, roles, store

logger = logging.getLogger("users")

LASTS = timedelta(hours=24)
MAX_PENDING = 5
MAX_DETAIL_CHARS = 1500
PENDING, RUNNING, DONE, FAILED, DENIED, EXPIRED = "pending", "running", "done", "failed", "denied", "expired"
SAID = {DONE: "Fatto.", FAILED: "Approvata, ma non è riuscita.", DENIED: "L'amministratore non l'ha approvata.",
        EXPIRED: "Nessuno ha risposto in tempo."}
INTERRUPTED = "Interrotta da un riavvio: controlla se è stata fatta."


class Full(Exception):
    """L'utente ha già troppe richieste in attesa."""


def recover() -> None:
    """All'avvio: di un'esecuzione interrotta non si sa l'esito, e non si ripete."""
    with closing(store._connect()) as conn, conn:
        conn.execute("UPDATE user_requests SET status = ?, outcome = ? WHERE status = ?", (FAILED, INTERRUPTED, RUNNING))


def _expire(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE user_requests SET status = ?, outcome = ? WHERE status = ? AND expires_at <= ?",
                 (EXPIRED, SAID[EXPIRED], PENDING, store._iso(store._now())))


def ask(user_id: str, chat_id: Optional[str], tool: str, args: Mapping[str, Any]) -> str:
    """L'id della richiesta: quella uguale già in attesa, se c'è."""
    text, now = json.dumps(dict(args), ensure_ascii=False, sort_keys=True, default=str), store._now()
    with closing(store._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")  # il conto e la scrittura insieme
        _expire(conn)
        rows = conn.execute("SELECT id, tool, arguments_json FROM user_requests WHERE user_id = ? AND status = ?",
                            (user_id, PENDING)).fetchall()
        same = next((r["id"] for r in rows if (r["tool"], r["arguments_json"]) == (tool, text)), None)
        if same:
            return same
        if len(rows) >= MAX_PENDING:
            raise Full
        request_id = uuid.uuid4().hex
        conn.execute("INSERT INTO user_requests (id, user_id, chat_id, tool, arguments_json, status, created_at, expires_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (request_id, user_id, chat_id, tool, text, PENDING, store._iso(now), store._iso(now + LASTS)))
    return request_id


def _rows(where: str, params: tuple) -> List[Dict[str, Any]]:
    with closing(store._connect()) as conn, conn:
        _expire(conn)
        found = conn.execute("SELECT r.*, u.name AS user_name, u.role AS user_role FROM user_requests r JOIN users u ON u.id = r.user_id "
                             f"WHERE {where} ORDER BY r.created_at DESC, r.rowid DESC LIMIT 200", params)
        return [dict(row) for row in found]


def _question(row: Mapping[str, Any]) -> str:
    return question(row["tool"], json.loads(row["arguments_json"]))


def _for_admin(row: Mapping[str, Any]) -> Dict[str, Any]:
    detail = json.dumps(json.loads(row["arguments_json"]), ensure_ascii=False, indent=1)
    if len(detail) > MAX_DETAIL_CHARS:
        detail = detail[:MAX_DETAIL_CHARS] + "\n… (tagliato: gli argomenti sono più lunghi)"
    return {"id": row["id"], "user_name": row["user_name"], "role_label": roles.role_of(row["user_role"]).label, "tool": row["tool"],
            "question": _question(row), "detail": detail,
            **{k: row[k] for k in ("status", "outcome", "created_at", "expires_at", "decided_at")}}


def for_admin(everything: bool) -> List[Dict[str, Any]]:
    return [_for_admin(row) for row in (_rows("1", ()) if everything else _rows("r.status = ?", (PENDING,)))]


def of_user(user_id: str) -> List[Dict[str, Any]]:
    return [{"id": r["id"], "question": _question(r), "status": r["status"], "outcome": r["outcome"], "created_at": r["created_at"]}
            for r in _rows("r.user_id = ?", (user_id,))]


def get(request_id: str) -> Optional[Dict[str, Any]]:
    found = _rows("r.id = ?", (request_id,))
    return _for_admin(found[0]) if found else None


def decide(request_id: str, approve: bool) -> bool:
    """False se non è più in attesa. Il passaggio da `pending` è una sola istruzione: due «Approva» insieme eseguono una volta."""
    with closing(store._connect()) as conn, conn:
        _expire(conn)
        if not conn.execute("UPDATE user_requests SET status = ?, outcome = ?, decided_at = ? WHERE id = ? AND status = ?",
                            (RUNNING if approve else DENIED, None if approve else SAID[DENIED], store._iso(store._now()),
                             request_id, PENDING)).rowcount:
            return False
    row = _rows("r.id = ?", (request_id,))[0]
    if approve:
        status = DONE if _run(row) else FAILED
        with closing(store._connect()) as conn, conn:
            conn.execute("UPDATE user_requests SET status = ?, outcome = ? WHERE id = ?", (status, SAID[status], request_id))
    else:
        status = DENIED
    if row["chat_id"]:
        chats.append(row["user_id"], row["chat_id"], "assistant", f"{_question(row)} {SAID[status]}", "public")
    return True


def _run(row: Mapping[str, Any]) -> bool:
    """Esegue come amministratore ciò che l'amministratore ha appena approvato. Restano i blocchi, e gli argomenti sono di un
    altro: un'uscita di dati si giudica come testo non attendibile. Nell'audit c'è che lo strumento è partito, non le parole
    dell'utente (come in incognito): l'audit lo leggono anche i lavori che imparano dall'uso dell'amministratore."""
    from app.memory import chat_modes
    from app.registry.manager import get_registry_manager
    from app.security import approvals, flows

    tool, args = row["tool"], json.loads(row["arguments_json"])
    if grants.nature(tool) is None:
        logger.warning(f"Richiesta {row['id']}: '{tool}' non si può più eseguire per un utente")
        return False
    unseen = chat_modes.incognito_var.set(True)
    try:
        result = get_registry_manager().execute_tool(
            tool, args, ["web", "mcp"], mode="act", security_mode="normal", approved_request=approvals.granted(tool, args),
            tag=flows.tag_of(flows.Label.PUBLIC, "richiesta di un utente", untrusted=True))
    except Exception as e:
        logger.error(f"Richiesta {row['id']}: '{tool}' ha sollevato {type(e).__name__}")
        return False
    finally:
        chat_modes.incognito_var.reset(unseen)
    return not (isinstance(result, dict) and (result.get("error") or result.get("isError") or result.get("approval_required")))
