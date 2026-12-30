"""Ciò che un utente chiede all'amministratore (U4_ROLES_CONTRACT, 3). Il turno non si sospende: la richiesta resta qui e la
decisione può arrivare dopo ore. Approvarla esegue quegli argomenti, una volta. Il risultato dello strumento non va
all'utente: gli arriva una frase fissa."""
import json
import logging
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional

from app.security import audit_log, flows
from app.security.approval_question import question
from app.users import chats, grants, roles, store

logger = logging.getLogger("users")

LASTS = timedelta(hours=24)
MAX_PENDING = 5
_SWEEP_SECONDS = 6 * 3600
MAX_DETAIL_CHARS = 4000
PENDING, RUNNING, DONE, FAILED, DENIED, EXPIRED = "pending", "running", "done", "failed", "denied", "expired"
SAID = {DONE: "Fatto.", FAILED: "Approvata, ma non è riuscita.", DENIED: "L'amministratore non l'ha approvata.",
        EXPIRED: "Nessuno ha risposto in tempo."}
# Nella conversazione: per l'utente e per il modello del turno dopo, che altrimenti la crede ancora in attesa
TOLD = {DONE: "è stata approvata ed eseguita.", FAILED: "è stata approvata, ma non è riuscita.", DENIED: "non è stata approvata."}
EXIT_WARNING = "Può contenere dati riservati letti da un altro strumento, che questo servizio di norma non riceve."
INTERRUPTED = "Interrotta da un riavvio: controlla se è stata fatta."


class Full(Exception):
    """L'utente ha già troppe richieste in attesa."""


class Unshowable(Exception):
    """Gli argomenti non si possono mostrare interi: non diventano una richiesta. Chi approva vede tutto ciò che parte."""


# Per Python si stampano, ma non si vedono: riempitivi e selettori di variante
_UNSEEN = frozenset(map(chr, (0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                              *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0))))


def _plain(text: str) -> str:
    """I caratteri che non si vedono, o che cambiano il verso del testo, scritti per esteso."""
    return "".join(c if c == "\n" or (c.isprintable() and c not in _UNSEEN) else f"\\u{ord(c):04x}" for c in text)


def detail(args: Mapping[str, Any]) -> str:
    try:
        text = _plain(json.dumps(dict(args), ensure_ascii=False, indent=1, sort_keys=True))
    except (RecursionError, TypeError, ValueError):
        raise Unshowable from None
    if len(text) > MAX_DETAIL_CHARS:
        raise Unshowable
    return text


def recover() -> None:
    """All'avvio: di un'esecuzione interrotta non si sa l'esito, e non si ripete."""
    with closing(store._connect()) as conn, conn:
        conn.execute("UPDATE user_requests SET status = ?, outcome = ? WHERE status = ?", (FAILED, INTERRUPTED, RUNNING))


def _clean(stop: threading.Event) -> None:
    while True:
        try:
            store.sweep_chats()
        except Exception as e:
            logger.error(f"Pulizia delle conversazioni degli utenti non riuscita: {type(e).__name__}")
        if stop.wait(_SWEEP_SECONDS):
            return


_cleaner_stop: Optional[threading.Event] = None


def start_cleaner() -> None:
    """Le conversazioni scadute se ne vanno anche se il loro utente non torna: subito e poi ogni sei ore, in un thread solo."""
    global _cleaner_stop
    if _cleaner_stop is None:
        _cleaner_stop = threading.Event()
        threading.Thread(target=_clean, args=(_cleaner_stop,), daemon=True, name="user-chats-cleaner").start()


def stop_cleaner() -> None:
    global _cleaner_stop
    if _cleaner_stop is not None:
        _cleaner_stop.set()
        _cleaner_stop = None


def _expire(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE user_requests SET status = ?, outcome = ? WHERE status = ? AND expires_at <= ?",
                 (EXPIRED, SAID[EXPIRED], PENDING, store._iso(store._now())))


def ask(user_id: str, chat_id: Optional[str], tool: str, args: Mapping[str, Any], label: str) -> str:
    """L'id della richiesta: quella uguale già in attesa, se c'è. `label`: l'etichetta di ciò che gli argomenti possono
    portare. `Unshowable` se l'amministratore non li vedrebbe interi, o se portano un segreto."""
    if flows.Label.parse(label, flows.Label.SECRET) == flows.Label.SECRET:
        raise Unshowable
    detail(args)
    text, now = json.dumps(dict(args), ensure_ascii=False, sort_keys=True), store._now()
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
        conn.execute("INSERT INTO user_requests (id, user_id, chat_id, tool, arguments_json, label, status, created_at, expires_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (request_id, user_id, chat_id, tool, text, label, PENDING, store._iso(now), store._iso(now + LASTS)))
    _tell(_announce, request_id)
    return request_id


def _tell(what: Callable[..., None], *args: Any) -> None:
    """Un messaggio su Telegram, fuori dal turno: se non parte la richiesta è comunque nella pagina."""
    def run() -> None:
        try:
            what(*args)
        except Exception as e:
            logger.warning(f"Messaggio per la richiesta di un utente non inviato: {type(e).__name__}")
    threading.Thread(target=run, daemon=True, name="user-request-notice").start()


def _announce(request_id: str) -> None:
    from app.channels import user_chat
    found = _rows("r.id = ? AND r.status = ?", (request_id, PENDING))
    if found:
        user_chat.ask_admin(_for_admin(found[0]), _tag(found[0]))


def _tell_user(user_id: str, text: str, tag: flows.Tag) -> None:
    from app.channels import user_chat
    user_chat.tell_user(user_id, text, tag)


def _rows(where: str, params: tuple) -> List[Dict[str, Any]]:
    with closing(store._connect()) as conn, conn:
        _expire(conn)
        found = conn.execute("SELECT r.*, u.name AS user_name, u.role AS user_role FROM user_requests r JOIN users u ON u.id = r.user_id "
                             f"WHERE {where} ORDER BY r.created_at DESC, r.rowid DESC LIMIT 200", params)
        return [dict(row) for row in found]


def _question(row: Mapping[str, Any]) -> str:
    return _plain(question(row["tool"], json.loads(row["arguments_json"])))


def _tag(row: Mapping[str, Any]) -> flows.Tag:
    return flows.tag_of(row["label"], "richiesta di un utente", untrusted=True)


def _exit(row: Mapping[str, Any]) -> Optional[flows.Destination]:
    """Il servizio, se riceverebbe dati sopra il livello che gli è ammesso: la pagina lo dice, e approvare vale anche per questo."""
    dest = flows.destination_for_tool(row["tool"], json.loads(row["arguments_json"]))
    return None if dest is None or flows.can_flow(_tag(row), dest).allowed else dest


def _for_admin(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {"id": row["id"], "user_name": row["user_name"], "role_label": roles.role_of(row["user_role"]).label, "tool": row["tool"],
            "question": _question(row), "detail": detail(json.loads(row["arguments_json"])), "warning": EXIT_WARNING if _exit(row) else None,
            **{k: row[k] for k in ("status", "outcome", "created_at", "expires_at", "decided_at")}}


def for_admin(everything: bool) -> List[Dict[str, Any]]:
    return [_for_admin(row) for row in (_rows("1", ()) if everything else _rows("r.status = ?", (PENDING,)))]


def of_user(user_id: str) -> List[Dict[str, Any]]:
    return [{"id": r["id"], "question": _question(r), "status": r["status"], "outcome": r["outcome"], "created_at": r["created_at"]}
            for r in _rows("r.user_id = ?", (user_id,))]


def get(request_id: str) -> Optional[Dict[str, Any]]:
    found = _rows("r.id = ?", (request_id,))
    return _for_admin(found[0]) if found else None


def decide(request_id: str, approve: bool, by: str) -> bool:
    """`by`: da dove ha deciso l'amministratore, per l'audit. False se non è più in attesa. Il passaggio da `pending` è una sola
    istruzione: due «Approva» insieme eseguono una volta."""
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
    audit_log.log_tool_call("user_request", {"id": request_id, "tool": row["tool"], "user": row["user_name"], "approved": approve,
                                             "by": by}, registry="auth")
    told = f"Risposta dell'amministratore: la richiesta «{_question(row)}» {TOLD[status]}"
    if row["chat_id"]:
        chats.append(row["user_id"], row["chat_id"], "assistant", told, row["label"])
    _tell(_tell_user, row["user_id"], told, _tag(row))
    return True


def _run(row: Mapping[str, Any]) -> bool:
    """Esegue come amministratore ciò che l'amministratore ha appena approvato. Restano i blocchi, e gli argomenti sono di un
    altro: un'uscita di dati si giudica come testo non attendibile. Nell'audit c'è che lo strumento è partito, non le parole
    dell'utente (come in incognito): l'audit lo leggono anche i lavori che imparano dall'uso dell'amministratore."""
    from app.memory import chat_modes
    from app.registry.manager import get_registry_manager
    from app.security import approvals

    tool, args, role = row["tool"], json.loads(row["arguments_json"]), store.role_of_user(row["user_id"])
    if role is None or grants.access(role, tool) is None or not grants.is_own(role, tool, args):
        logger.warning(f"Richiesta {row['id']}: '{tool}' non è più tra gli strumenti di chi l'ha chiesto")
        return False
    approved, dest = approvals.granted(tool, args), _exit(row)
    if dest is not None:
        approved.flow_capability = flows.flow_capability(dest, _tag(row))
    unseen = chat_modes.incognito_var.set(True)
    try:
        result = get_registry_manager().execute_tool(
            tool, args, ["web", "mcp"], mode="act", security_mode="normal", approved_request=approved,
            tag=_tag(row))
    except Exception as e:
        logger.error(f"Richiesta {row['id']}: '{tool}' ha sollevato {type(e).__name__}")
        return False
    finally:
        chat_modes.incognito_var.reset(unseen)
    return not (isinstance(result, dict) and (result.get("error") or result.get("isError") or result.get("approval_required")))
