"""Richieste di approvazione Human-in-the-Loop: creazione, risoluzione con scope, elenco delle pendenti.

Le richieste vivono in memoria (con scadenza) e sono specchiate su automations.db, così una richiesta
sopravvive al riavvio del backend. Le approvazioni "per questa chat" / "sempre" diventano permessi
del Permission Engine. Qui stanno anche le approvazioni emerse a runtime (`ApprovalRequired`), quando
il bisogno di conferma si scopre durante l'esecuzione del tool.
"""

import contextvars
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from app.automations.db import approvals as approvals_db
from app.devices import origin
from app.security import permissions
from app.security.approval_question import question
from app.users import roles

logger = logging.getLogger("approvals")

APPROVAL_TTL_SECONDS = 24 * 3600  # un giorno: una richiesta fatta di notte si decide la mattina dopo
RUN_APPROVAL_TTL_SECONDS = 24 * 3600  # una run può partire di notte: la decisione arriva quando l'utente c'è

# Una richiesta che vale per una sola esecuzione, chiesta ogni volta (le cose protette, app.connectors.guard). Il segno è
# nel suo `command_prefix`, che arriva ovunque si mostri la richiesta: chi la mostra non offre "per questa chat" e "sempre"
ONCE_PREFIX = "once:"
ONCE_TTL_SECONDS = 120
# Dopo il "Sì" l'azione deve partire subito: un lavoro in coda che riprende più tardi chiede di nuovo
ONCE_USE_SECONDS = 30
# Tool che partono solo con il "Sì" di una persona, ogni volta (docs/tasks/T7_1_CONTRACT.md, 1.3): nessuna modalità di
# sicurezza, permesso o revisore li fa partire, e "per questa chat" e "sempre" valgono per quella chiamata sola
ALWAYS_ASK = frozenset({"start_external_task"})


@dataclass
class ApprovalRequest:
    request_id: str
    tool_name: str
    arguments: Dict[str, Any]
    thread_id: Optional[str]
    mode: Optional[str]
    command_preview: Optional[str] = None
    risk_reason: Optional[str] = None
    command_prefix: Optional[str] = None
    task: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    # pending | approved | denied | expired; `reviewing` mentre la modalità auto la sottopone al revisore (W15): non è
    # nell'elenco delle pendenti e non si può risolvere finché il revisore non la passa all'utente o la decide lui
    status: str = "pending"
    resolved_by: Optional[str] = None
    # La scadenza è created_at + ttl_seconds, la stessa di expires_at sul database (il ripristino la ricava da lì)
    ttl_seconds: int = APPROVAL_TTL_SECONDS
    # Scheda unica (W8, punto 3): la stessa chiamata chiedeva anche l'uscita di dati con questa capability (`flow:...`);
    # il "Sì" vale per entrambe. Solo in memoria: dopo un riavvio l'uscita si chiede di nuovo, a parte
    flow_capability: Optional[str] = None
    # Impronta di una verifica dei ricordi già passata per questa uscita (memory_disclosure.check_key): l'esecuzione
    # dopo il "Sì" non la ripete. Solo in memoria: dopo un riavvio la verifica si rifà
    flow_verified: Optional[str] = None
    # La decisione del revisore della modalità auto (app.security.auto_review): {decision, reason, rule, phase, model,
    # class, model_decision}. None se la richiesta non è passata dal revisore
    auto_review: Optional[Dict[str, Any]] = None
    # L'impronta di ciò che la richiesta approva, quando gli argomenti da soli non lo dicono (app.connectors.guard). Solo in
    # memoria: dopo un riavvio una richiesta `once:` non approva più niente
    bound_to: Optional[str] = None
    approved_at: Optional[float] = None
    used: bool = False
    # Con quale scelta l'utente l'ha decisa (approve, approve_thread, approve_always, deny). Solo in memoria: per la traccia
    decision: Optional[str] = None


# Chi ha risolto una richiesta decisa dal revisore della modalità auto (resolved_by)
AUTO_REVIEWER = approvals_db.AUTO_REVIEWER
REVIEWING = "reviewing"
# Stati in cui la richiesta non è ancora decisa: la scheda unica e la verifica dei ricordi si possono ancora aggiungere
_OPEN = ("pending", REVIEWING)

_APPROVALS: Dict[str, ApprovalRequest] = {}
_approval_lock = threading.Lock()


class NotForGuests(RuntimeError):
    """Il turno di un ospite non chiede mai niente all'amministratore: ciò che vorrebbe una conferma è rifiutato."""


def create_approval_request(
    tool_name: str,
    arguments: Dict[str, Any],
    thread_id: Optional[str] = None,
    mode: Optional[str] = None,
    risk_reason: Optional[str] = None,
    task: Optional[str] = None,
    command_preview: Optional[str] = None,
    command_prefix: Optional[str] = None,
    reviewing: bool = False,
    bound_to: Optional[str] = None,
    ttl_seconds: int = APPROVAL_TTL_SECONDS,
) -> ApprovalRequest:
    """Crea e registra una nuova richiesta di approvazione interattiva.

    `reviewing`: la modalità auto la passa prima al revisore (stato `reviewing`, fuori dall'elenco delle pendenti):
    `conclude_review` la consegna all'utente o la decide. `risk_reason`: per una richiesta fatta a un dispositivo comincia
    da chi la chiede.

    `NotForGuests` nel turno di un ospite: da qui passa ogni richiesta, di qualunque tool o controllo."""
    if roles.current() is not None:
        raise NotForGuests(tool_name)
    risk_reason = " ".join(filter(None, (origin.asked_by(), risk_reason))) or None
    cmd_preview = command_preview or arguments.get("command") or arguments.get("cmd") or None

    req = ApprovalRequest(
        request_id=f"apr_{uuid.uuid4().hex[:12]}",
        tool_name=tool_name,
        arguments=arguments,
        thread_id=thread_id,
        mode=mode,
        command_preview=str(cmd_preview) if cmd_preview else None,
        risk_reason=risk_reason,
        command_prefix=command_prefix or permissions.extract_command_prefix(arguments),
        task=task,
        status=REVIEWING if reviewing else "pending",
        bound_to=bound_to,
        ttl_seconds=ttl_seconds,
    )

    with _approval_lock:
        now = time.time()
        req.created_at = now
        # Anche le richieste rimaste in revisione oltre la scadenza (revisione di W15, S4)
        expired = [k for k, v in _APPROVALS.items() if v.status in _OPEN and _is_past_deadline(v, now)]
        for k in expired:
            _APPROVALS[k].status = "expired"
        _APPROVALS[req.request_id] = req
    _mark_expired(expired)

    # Sincronizzazione persistente su automations.db (mai per un turno in incognito: la richiesta resta in memoria)
    _persist({
        "request_id": req.request_id,
        "run_id": thread_id or "chat_session",
        "tool_name": tool_name,
        "arguments": arguments,
        "command_preview": req.command_preview,
        "command_prefix": req.command_prefix,
        "risk_reason": risk_reason,
        "status": req.status,
        "created_at": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
        "expires_at": datetime.fromtimestamp(_deadline(req), tz=timezone.utc).isoformat()
    })

    logger.info(f"Approval request creata: {req.request_id} per tool '{tool_name}' ({risk_reason})")
    return req


def granted(tool_name: str, arguments: Dict[str, Any]) -> ApprovalRequest:
    """L'approvazione che l'amministratore ha già dato fuori da qui: mettendo uno strumento «Libero» in un ruolo, o
    approvando la richiesta di un utente (app.users). Vale per questa chiamata e solo per il tool: senza prefisso, quindi non
    copre un'uscita di dati né una capability, qualunque cosa dicano gli argomenti. Non si registra tra le richieste."""
    return ApprovalRequest(request_id=f"apr_{uuid.uuid4().hex[:12]}", tool_name=tool_name, arguments=arguments, thread_id=None,
                           mode=None, status="approved", resolved_by="user", decision="approve", approved_at=time.time())


def _persist(row: Dict[str, Any]) -> None:
    from app.memory import chat_modes

    if chat_modes.incognito_turn():
        return
    try:
        approvals_db.create_automation_approval(row)
    except Exception as e:
        logger.debug(f"Salvataggio approval su DB automazioni non eseguito: {e}")


def discard_thread(thread_id: str) -> None:
    """Toglie le richieste di una conversazione che non esiste più (quelle in incognito, solo in memoria)."""
    with _approval_lock:
        for request_id in [k for k, v in _APPROVALS.items() if v.thread_id == thread_id]:
            del _APPROVALS[request_id]


def get_approval_request(request_id: str) -> Optional[ApprovalRequest]:
    with _approval_lock:
        return _APPROVALS.get(request_id)


def bind_to_run(request_id: str, run_id: str, step_run_id: str, db_path: Optional[str] = None) -> None:
    """Lega al passo di una run una richiesta nata dal guardrail, con la scadenza delle run; una richiesta `once:` tiene la
    sua."""
    deadline = time.time() + RUN_APPROVAL_TTL_SECONDS
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if req and is_once(req.command_prefix):
            deadline = _deadline(req)
        elif req:
            # In memoria la stessa scadenza della riga: 24 ore da adesso, non dalla creazione
            req.ttl_seconds = int(deadline - req.created_at)
    expires_at = datetime.fromtimestamp(deadline, tz=timezone.utc).isoformat()
    if not approvals_db.bind_approval_to_run(request_id, run_id, step_run_id, expires_at, db_path=db_path):
        logger.warning(f"Richiesta '{request_id}' non trovata: non legata alla run '{run_id}'")


def is_once(command_prefix: Optional[str]) -> bool:
    return (command_prefix or "").startswith(ONCE_PREFIX)


def from_screen(resolved_by: Optional[str]) -> bool:
    """Chi risolve vede la richiesta: la Web UI (`user`) o i pulsanti di un canale (`<canale>:<id utente>`). Una chiamata,
    un dispositivo o il codice no."""
    if resolved_by == "user":
        return True
    channel_id, _, user_id = (resolved_by or "").partition(":")
    from app.channels.hub import get_hub
    channel = get_hub().get(channel_id)
    return bool(user_id and channel is not None and channel.capabilities.buttons)


def needs_screen(request_id: str, action: Optional[str], resolved_by: Optional[str]) -> bool:
    """Si sta approvando una richiesta `once:` senza uno schermo. Rifiutarla si può da ovunque."""
    if str(action or "approve").lower().strip() in _DENY_ACTIONS or from_screen(resolved_by):
        return False
    req = get_approval_request(request_id)
    if req is not None:
        return is_once(req.command_prefix)
    try:
        row = approvals_db.get_automation_approval(request_id)
    except Exception as e:
        logger.warning(f"Lettura approval '{request_id}' non riuscita: {e}")
        return True
    return is_once((row or {}).get("command_prefix"))


# `detail` della risposta HTTP 403 quando `needs_screen`
NEEDS_SCREEN = {"code": "needs_screen", "message": "Questa azione si approva solo dalla Web UI o dai pulsanti di un canale."}


def approves(request_id: str, bound_to: str) -> bool:
    """La richiesta approvata vale per questa azione. Una che non è legata a niente (il gate di un'automazione), o che un
    riavvio ha tolto dalla memoria, vale come per ogni altro tool."""
    req = get_approval_request(request_id)
    return req is None or (req.status == "approved" and req.bound_to in (None, bound_to))


def use_once(request_id: str, bound_to: str) -> bool:
    """Consuma l'approvazione di una richiesta `once:`: vera una volta sola, per la stessa azione, se l'ha data uno schermo
    da meno di `ONCE_USE_SECONDS`. Conta solo ciò che è in memoria."""
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if (req is None or req.status != "approved" or req.used or req.bound_to != bound_to
                or not is_once(req.command_prefix) or time.time() > (req.approved_at or 0) + ONCE_USE_SECONDS):
            return False
        req.used = True
        resolved_by = req.resolved_by
    return from_screen(resolved_by)


def approved_request_for(request_id: str, tool_name: str, arguments: Dict[str, Any], thread_id: Optional[str], mode: Optional[str]) -> ApprovalRequest:
    """La richiesta già approvata con cui eseguire il tool. Dopo un riavvio può non essere più in memoria: la decisione è
    comunque presa e registrata."""
    return get_approval_request(request_id) or ApprovalRequest(
        request_id=request_id, tool_name=tool_name, arguments=arguments, thread_id=thread_id, mode=mode, status="approved")


def approval_response(req: ApprovalRequest, message: str, *, security_mode: Optional[str] = None,
                      command_prefix: Optional[str] = None) -> Dict[str, Any]:
    """Risultato del tool che chiede conferma: l'agent loop chiude il turno e la UI mostra la richiesta."""
    response = {
        "approval_required": True,
        "request_id": req.request_id,
        "tool_name": req.tool_name,
        "arguments": req.arguments,
        "command_preview": req.command_preview,
        "command_prefix": command_prefix or req.command_prefix,
        "risk_reason": req.risk_reason,
        "expires_at": _expires_at_iso(req),
        "question": question(req.tool_name, req.arguments, req.command_preview),
        "message": f"{message} ID richiesta: '{req.request_id}'.",
    }
    if security_mode:
        response["security_mode"] = security_mode
    if req.auto_review is not None:
        response["auto_review"] = req.auto_review
    return response


FLOW_REASON_PREFIX = "Uscita di dati: "


def attach_flow(response: Dict[str, Any], capability: str, reason: str) -> Dict[str, Any]:
    """Aggiunge a una richiesta del guardrail ancora in attesa l'uscita di dati che la stessa chiamata chiede: una
    scheda sola con i due motivi, su righe separate (la seconda comincia con FLOW_REASON_PREFIX). Il "Sì" approva
    entrambe; "in questa chat" e "sempre" seguono le regole di ciascuna (`resolve_approval`)."""
    request_id = response["request_id"]
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if req is None or req.status not in _OPEN:
            return response
        req.flow_capability = capability
        req.risk_reason = f"{req.risk_reason or ''}\n{FLOW_REASON_PREFIX}{reason}".strip()
        risk_reason, deadline = req.risk_reason, _deadline(req)
        row = {"request_id": req.request_id, "run_id": req.thread_id or "chat_session", "tool_name": req.tool_name,
               "arguments": req.arguments, "command_preview": req.command_preview, "command_prefix": req.command_prefix,
               "risk_reason": risk_reason, "status": req.status,
               "created_at": datetime.fromtimestamp(req.created_at, tz=timezone.utc).isoformat(),
               "expires_at": datetime.fromtimestamp(deadline, tz=timezone.utc).isoformat()}
    # Stessa richiesta: la riga esistente prende il motivo nuovo (ON CONFLICT aggiorna il motivo)
    _persist(row)
    logger.info(f"Approval request {request_id}: aggiunta l'uscita di dati '{capability}' (scheda unica)")
    return {**response, "risk_reason": risk_reason,
            "message": f"{response.get('message', '')} La stessa conferma vale per l'uscita di dati: {reason}".strip()}


def mark_flow_verified(request_id: str, key: str) -> None:
    """La verifica dei ricordi ha già detto "non rivelati" per l'uscita di questa richiesta (vedi `flow_verified`)."""
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if req is not None and req.status in _OPEN:
            req.flow_verified = key


def conclude_review(request_id: str, auto_review: Dict[str, Any], outcome: str) -> Optional[ApprovalRequest]:
    """La richiesta esce dalla revisione della modalità auto con la decisione del revisore accanto: `ask` la consegna
    all'utente (pendente, con la scadenza di sempre), `approve` la risolve a nome del revisore (`AUTO_REVIEWER`).
    Un'approvazione del revisore vale per questa sola esecuzione: nessun permesso per la chat né per
    sempre. `stop`: il turno è stato fermato durante la revisione, la richiesta scade senza essere decisa. None se la
    richiesta non è in revisione (sconosciuta o già uscita)."""
    status = {"approve": "approved", "ask": "pending", "stop": "expired"}[outcome]
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if req is None or req.status != REVIEWING:
            return None
        req.auto_review = dict(auto_review)
        req.status = status
        if status == "approved":
            req.resolved_by = AUTO_REVIEWER
    try:
        approvals_db.conclude_auto_review(request_id, status, auto_review,
                                          resolved_by=AUTO_REVIEWER if status == "approved" else None)
    except Exception as e:
        logger.debug(f"Decisione del revisore non scritta sul database per '{request_id}': {e}")
    logger.info(f"Approval {request_id}: revisore auto -> {outcome} ({auto_review.get('class')}, fase {auto_review.get('phase')})")
    return req


# --- Approvazioni emerse a runtime (il bisogno di conferma si scopre durante l'esecuzione) ---

# Esecuzione del codice Python fuori dalla sandbox Firecracker, nel container backend
LOCAL_CODE_FALLBACK = "local-fallback"

_approved_capability: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("approved_capability", default=None)


class ApprovalRequired(Exception):
    """Sollevata da un registry quando un'esecuzione richiede una capability non ancora approvata.

    La capability viene registrata come `command_prefix` della richiesta: così le scelte
    "per questa chat" / "sempre" diventano permessi granulari distinti dall'approvazione del tool.
    """

    def __init__(self, capability: str, reason: str, preview: Optional[str] = None):
        super().__init__(reason)
        self.capability = capability
        self.reason = reason
        self.preview = preview


def is_capability_approved(capability: str) -> bool:
    """True solo dentro un'esecuzione esplicitamente autorizzata per questa capability (non impostabile dall'LLM)."""
    return _approved_capability.get() == capability


def run_with_approved_capability(capability: Optional[str], fn, *args, **kwargs):
    token = _approved_capability.set(capability)
    try:
        return fn(*args, **kwargs)
    finally:
        _approved_capability.reset(token)


def request_runtime_approval(
    tool_name: str,
    args: Dict[str, Any],
    exc: ApprovalRequired,
    *,
    thread_id: Optional[str] = None,
    mode: Optional[str] = None,
    task: Optional[str] = None,
    reviewing: bool = False,
) -> Dict[str, Any]:
    req = create_approval_request(
        tool_name, args, thread_id=thread_id, mode=mode, risk_reason=exc.reason, task=task,
        command_preview=exc.preview, command_prefix=exc.capability, reviewing=reviewing,
    )
    return approval_response(req, f"{exc.reason}. Serve la tua autorizzazione esplicita.")


# --- Risoluzione ed elenco ---

def _parse_utc(value: Any) -> Optional[float]:
    """Epoch UTC da un timestamp salvato (ISO, oppure la forma senza fuso di SQLite)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _deadline(req: ApprovalRequest) -> float:
    return req.created_at + req.ttl_seconds


def _is_past_deadline(req: ApprovalRequest, now: float) -> bool:
    return now > _deadline(req)


def _expires_at_iso(req: ApprovalRequest) -> str:
    return _iso_or_none(_deadline(req))


def _mark_expired(request_ids: List[str]) -> None:
    """Allinea il database alle richieste che la pulizia in memoria ha segnato expired."""
    for request_id in request_ids:
        try:
            approvals_db.expire_automation_approval(request_id)
        except Exception as e:
            logger.debug(f"Scadenza approval '{request_id}' non scritta sul database: {e}")


def _restore_approval(request_id: str) -> Optional[ApprovalRequest]:
    """Ricarica pending o expired dal database, copiando created_at e expires_at. Non tocca approve/deny."""
    try:
        row = approvals_db.get_automation_approval(request_id)
    except Exception as e:
        logger.debug(f"Recupero fallback approval da DB non riuscito: {e}")
        return None
    if not row or row.get("status") not in ("pending", "expired"):
        return None
    created = _parse_utc(row.get("created_at"))
    expires = _parse_utc(row.get("expires_at"))
    if created is None:
        created = expires if expires is not None else time.time()
    if expires is None:
        expires = created + APPROVAL_TTL_SECONDS
    run_id = row.get("run_id")
    req = ApprovalRequest(
        request_id=row["request_id"],
        tool_name=row.get("tool_name") or "",
        arguments=row.get("arguments") or {},
        thread_id=run_id if run_id not in (None, "chat_session") else None,
        mode=None,
        command_preview=row.get("command_preview"),
        risk_reason=row.get("risk_reason"),
        command_prefix=row.get("command_prefix"),
        created_at=created,
        ttl_seconds=max(0, int(round(expires - created))),
        status=row.get("status") or "pending",
        resolved_by=row.get("resolved_by"),
        auto_review=row.get("auto_review"),
    )
    _APPROVALS[request_id] = req
    return req


# Una richiesta che non si può più decidere: codice del dettaglio -> stato HTTP della risposta
CLOSED_HTTP_STATUS = {"not_found": 404, "already_resolved": 409, "expired": 410}

_DENY_ACTIONS = ("deny", "false", "refuse")
_ACTION_LABELS = {"approved": "approvata", "denied": "rifiutata"}


def _iso_or_none(epoch: Optional[float]) -> Optional[str]:
    # Al secondo: la UI la mostra in ore e minuti
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds") if epoch is not None else None


def closed_approval(request_id: str) -> Dict[str, Any]:
    """Perché una richiesta non si può più decidere, come `detail` della risposta HTTP.

    `code` è `not_found` (id sconosciuto), `already_resolved` (con l'azione registrata e chi l'ha presa)
    oppure `expired` (con la scadenza). Legge la memoria e poi il database: dopo un riavvio vale la riga.
    """
    with _approval_lock:
        req = _APPROVALS.get(request_id)
    status, resolved_by, expires_at = None, None, None
    if req is not None and req.status != "pending":
        status, resolved_by, expires_at = req.status, req.resolved_by, _expires_at_iso(req)
    else:
        try:
            row = approvals_db.get_automation_approval(request_id)
        except Exception as e:
            logger.debug(f"Lettura approval '{request_id}' non riuscita: {e}")
            row = None
        if row:
            status = str(row.get("resolution_action") or row.get("status") or "")
            resolved_by = row.get("resolved_by")
            expires_at = _iso_or_none(_parse_utc(row.get("expires_at")))
    if status == "expired":
        return {"code": "expired", "expires_at": expires_at,
                "message": f"Richiesta '{request_id}' scaduta: il tool non è stato eseguito"}
    if status in _ACTION_LABELS:
        return {"code": "already_resolved", "action": status, "resolved_by": resolved_by,
                "message": f"Richiesta '{request_id}' già risolta: {_ACTION_LABELS[status]}"}
    return {"code": "not_found", "message": f"Richiesta '{request_id}' non trovata"}


def state_of(request_id: str) -> Dict[str, Any]:
    """Com'è adesso una richiesta, per chi rilegge la conversazione: `pending`, `approved`, `denied`, `expired`, o `gone` se
    non se ne sa più niente. Una oltre la scadenza si segna scaduta qui."""
    expire_if_past_deadline(request_id)
    with _approval_lock:
        req = _APPROVALS.get(request_id)
    try:
        row = approvals_db.get_automation_approval(request_id) or {}
    except Exception as e:
        logger.warning(f"Lettura approval '{request_id}' non riuscita: {e}")
        row = {}
    status = req.status if req is not None else row.get("status")
    if status == REVIEWING:
        status = "pending"
    known = status in ("pending", "approved", "denied", "expired")
    return {"request_id": request_id, "status": status if known else "gone",
            "action": (req.decision if req is not None else None) or {"approved": "approve", "denied": "deny"}.get(status),
            "at": _iso_or_none(_parse_utc(row.get("resolved_at"))),
            "expires_at": _expires_at_iso(req) if req is not None else _iso_or_none(_parse_utc(row.get("expires_at")))}


def user_decision(request_id: str, approved: bool) -> Dict[str, Any]:
    """La scelta dell'utente, per il passo della traccia che ha autorizzato o rifiutato."""
    state = state_of(request_id)
    return {"action": state["action"] or ("approve" if approved else "deny"), "at": state["at"]}


def expire_if_overdue(row: Dict[str, Any]) -> bool:
    """True se la riga pending ha superato la sua expires_at: la segna expired (database e memoria)."""
    deadline = _parse_utc(row.get("expires_at"))
    if row.get("status") != "pending" or deadline is None or time.time() <= deadline:
        return False
    request_id = row["request_id"]
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if req is not None and req.status == "pending":
            req.status = "expired"
    _mark_expired([request_id])
    return True


def expire_if_past_deadline(request_id: str) -> bool:
    """True se la richiesta è scaduta: oltre la sua scadenza (la segna `expired`, in memoria e nel database) o già
    segnata così. False se è ancora decidibile, già decisa o sconosciuta. Lo usano i task, che aspettano una decisione
    senza che nessuno clicchi: la scadenza la devono vedere da soli."""
    with _approval_lock:
        req = _APPROVALS.get(request_id)
        newly_expired = req is not None and req.status == "pending" and _is_past_deadline(req, time.time())
        if newly_expired:
            req.status = "expired"
        if req is not None:
            expired = req.status == "expired"
    if req is not None:
        if newly_expired:
            _mark_expired([request_id])
        return expired
    try:
        row = approvals_db.get_automation_approval(request_id)
    except Exception as e:
        logger.debug(f"Lettura approval '{request_id}' non riuscita: {e}")
        return False
    if not row:
        return False
    return row.get("status") == "expired" or expire_if_overdue(row)


def close_for_deleted(thread_ids: Optional[Iterable[str]] = None) -> int:
    """Chiude le richieste in attesa di conversazioni eliminate (tutte, senza `thread_ids`) e butta i loro turni sospesi,
    anche di richieste appena decise: riprenderli scriverebbe la risposta, e la conversazione tornerebbe. Restano quelle di una run di automazione, anche
    collegata a una di queste conversazioni (la run la aspetta), e quelle delle chat in incognito, che non si eliminano qui."""
    from app.agent import turn_checkpoints
    from app.automations.db import runs as runs_db
    from app.memory import incognito_store

    wanted = None if thread_ids is None else set(thread_ids)
    closed = 0
    for item in get_pending_approvals():
        request_id, thread_id = item["request_id"], item["thread_id"]
        if incognito_store.has(thread_id) if wanted is None else thread_id not in wanted:
            continue
        # La run sta solo nella riga del database: in memoria c'è la conversazione a cui è collegata, se c'è
        run_id = (approvals_db.get_automation_approval(request_id) or {}).get("run_id")
        if run_id and runs_db.get_run(run_id):
            continue
        with _approval_lock:
            req = _APPROVALS.get(request_id)
            if req is not None and req.status == "pending":
                req.status = "expired"
        _mark_expired([request_id])
        closed += 1
    turn_checkpoints.delete_of_threads(wanted)
    return closed


def resolve_approval(
    request_id: str,
    action: Optional[str] = None,
    resolved_by: str = "user",
    approved: Optional[bool] = None
) -> Optional[ApprovalRequest]:
    """
    Approva o nega una richiesta pendente applicando lo scope desiderato:
    - 'deny' / False: rifiuta l'azione
    - 'approve' / True: approva solo per questa singola volta (one-time)
    - 'approve_thread': approva per tutta la chat corrente (session-scope)
    - 'approve_always': approva in modo persistente nel database (global-scope)
    """
    resolved_by = approvals_db.user_resolver(resolved_by)
    if action is None:
        if approved is False:
            action = "deny"
        else:
            action = "approve"

    with _approval_lock:
        req = _APPROVALS.get(request_id)
        if not req:
            req = _restore_approval(request_id)

        if not req:
            return None
        # Scaduta (già segnata, o oltre la scadenza vera): il click non è un approve né un deny
        if req.status == "pending" and _is_past_deadline(req, time.time()):
            req.status = "expired"
            try:
                approvals_db.expire_automation_approval(request_id)
            except Exception:
                pass
            return req
        if req.status != "pending":
            return None

        normalized_action = str(action).lower().strip()
        if normalized_action in _DENY_ACTIONS:
            req.status = "denied"
            req.resolved_by, req.decision = resolved_by, "deny"
            try:
                approvals_db.resolve_automation_approval(request_id, "deny", resolved_by=resolved_by)
            except Exception:
                pass
            logger.info(f"Approval {request_id}: NEGATA da {resolved_by}")
            return req

        # Azioni di approvazione
        if is_once(req.command_prefix):
            if not from_screen(resolved_by):
                logger.warning(f"Approval {request_id}: '{resolved_by}' non è uno schermo, resta in attesa")
                return None
            normalized_action = "approve"
        if req.tool_name in ALWAYS_ASK:
            normalized_action = "approve"  # nessun permesso, nemmeno per l'uscita di dati della stessa scheda
        req.status = "approved"
        req.resolved_by, req.decision = resolved_by, "approve"
        req.approved_at = time.time()
        try:
            approvals_db.resolve_automation_approval(request_id, "approve", resolved_by=resolved_by)
        except Exception:
            pass

        from app.security import flows
        if normalized_action in ("approve_always", "always") and flows.is_flow_capability(req.command_prefix):
            # Un'uscita di dati non si autorizza per sempre: vale per questa chat. Il livello ammesso di una
            # destinazione si alza dalle impostazioni, non da una richiesta
            logger.info(f"Approval {request_id}: 'sempre' su un'uscita di dati vale solo per questa chat")
            normalized_action = "approve_thread"

        if req.flow_capability and req.thread_id and normalized_action in ("approve_thread", "approve_always", "always"):
            # Scheda unica: l'uscita di dati vale per questa chat, mai per sempre, come una richiesta a sé (e, come lì,
            # il permesso non vale nei turni che hanno letto contenuto non attendibile)
            permissions.grant_permission(req.tool_name, "thread", thread_id=req.thread_id,
                                         command_prefix=req.flow_capability, created_by=resolved_by)
            logger.info(f"Approval {request_id}: uscita di dati '{req.flow_capability}' autorizzata per il thread")

        if normalized_action in ("approve_thread", "approve_always", "always"):
            req.decision = "approve_thread" if normalized_action == "approve_thread" else "approve_always"

        if normalized_action == "approve_thread" and req.thread_id:
            permissions.grant_permission(req.tool_name, "thread", thread_id=req.thread_id, command_prefix=req.command_prefix, created_by=resolved_by)
            logger.info(f"Approval {request_id}: APPROVATA per l'intero thread '{req.thread_id}'")
        elif normalized_action in ("approve_always", "always"):
            from app.security import network
            host = network.host_from_capability(req.command_prefix)
            if host:
                # Un host contattato da http_get / inspect_image: "sempre" lo mette nella lista degli host ammessi,
                # che l'utente vede e modifica dalle impostazioni
                network.add_allowed_host(host, note=f"Approvato da una richiesta di {req.tool_name}", origin="approval")
            else:
                permissions.grant_permission(req.tool_name, "always", thread_id=req.thread_id, command_prefix=req.command_prefix, created_by=resolved_by)
            logger.info(f"Approval {request_id}: APPROVATA SEMPRE (persistente)")
        else:
            logger.info(f"Approval {request_id}: APPROVATA (singola esecuzione)")

        return req


def get_pending_approvals(thread_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Elenca le richieste pendenti includendo dettagli sul comando e sul motivo di sicurezza."""
    with _approval_lock:
        now = time.time()
        result = []
        seen_ids = set()
        expired_ids: List[str] = []
        for req in _APPROVALS.values():
            if req.status != "pending":
                continue
            if _is_past_deadline(req, now):
                req.status = "expired"
                expired_ids.append(req.request_id)
                continue
            if thread_id and req.thread_id != thread_id:
                continue
            seen_ids.add(req.request_id)
            result.append({
                "request_id": req.request_id,
                "tool_name": req.tool_name,
                "arguments": req.arguments,
                "thread_id": req.thread_id,
                "mode": req.mode,
                "command_preview": req.command_preview,
                "risk_reason": req.risk_reason,
                "command_prefix": req.command_prefix,
                "question": question(req.tool_name, req.arguments, req.command_preview),
                "age_seconds": int(now - req.created_at),
                "auto_review": req.auto_review,
            })
        _mark_expired(expired_ids)

        # Integrazione record persistenti da DB per richieste sopravvissute al restart
        try:
            db_pending = approvals_db.list_pending_approvals()
            for d in db_pending:
                rid = d.get("request_id")
                if rid and rid not in seen_ids:
                    t_id = d.get("run_id")
                    if thread_id and t_id != thread_id:
                        continue
                    seen_ids.add(rid)
                    result.append({
                        "request_id": rid,
                        "tool_name": d.get("tool_name"),
                        "arguments": d.get("arguments", {}),
                        "thread_id": t_id if t_id != "chat_session" else None,
                        "mode": None,
                        "command_preview": d.get("command_preview"),
                        "risk_reason": d.get("risk_reason"),
                        "command_prefix": d.get("command_prefix"),
                        "question": question(d.get("tool_name") or "", d.get("arguments"), d.get("command_preview")),
                        "age_seconds": int(now - (_parse_utc(d.get("created_at")) or now)),
                        "auto_review": d.get("auto_review"),
                    })
        except Exception:
            pass

        return result
