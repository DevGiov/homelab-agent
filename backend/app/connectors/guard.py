"""La decisione su un'azione di `things_act` (docs/home/HOME_DESIGN.md, 3), chiamata da `policy.enforce_guardrails`.

Si decide la coppia **risorsa e azione**, mai il tool: un permesso dato al tool intero qui non conta. Per una cosa protetta
non conta nessun permesso, nessuna modalità di sicurezza, nessun passo già approvato di un'automazione e nessun revisore:
solo un'approvazione nata qui per questa stessa azione, data da uno schermo, usata una volta e subito.

Il risultato resta in `service.cleared`: l'esecuzione parte solo se ciò che farebbe è ancora ciò che è stato deciso, e una
chiamata che non è passata di qui non parte.
"""
import hashlib
import logging
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote

from app.connectors import service
from app.connectors.base import FREE, PROTECTED, ThingError
from app.memory import chat_modes
from app.security import approvals, permissions
from app.security.provenance import (
    AUTOMATION_INPUT_ORIGIN,
    RUN_DATA_ORIGIN,
    Carried,
    Provenance,
    carried_text,
)

logger = logging.getLogger("connectors")

LIST, READ, ACT = "things_list", "things_read", "things_act"
TOOLS = (LIST, READ, ACT)
_ARGS = ("id", "action", "value")

PROTECTED_REASON = "Cosa protetta: serve la tua conferma ogni volta, da uno schermo ed entro 2 minuti."


def capability(call: service.Call) -> str:
    """Il permesso di una coppia risorsa-azione. I permessi si confrontano in minuscolo: un id che ha maiuscole porta
    un'impronta, così due id che differiscono solo per quelle non si coprono a vicenda."""
    return f"{resource_prefix(*call.thing.entry.key)}{quote(call.action.id, safe='')}"


def resource_prefix(connector: str, resource_id: str) -> str:
    """L'inizio dei permessi di una risorsa: serve anche a toglierli quando l'utente ne cambia le regole."""
    shown = f"{quote(connector, safe='')}/{quote(resource_id, safe='')}"
    if shown != shown.lower():
        shown += f"~{hashlib.sha256(shown.encode()).hexdigest()[:12]}"
    return f"{permissions.THING_PREFIX}{shown}#"


def carried(args: Mapping[str, Any], provenance: Optional[Provenance]) -> Optional[Carried]:
    """Parole della chiamata venute da contenuto esterno. Non contano gli id letti da `things_list`: è da lì che devono
    venire, e la tabella li ha già controllati."""
    if provenance is None:
        return None
    outside = Provenance(tuple(u for u in provenance.untrusted if u[0] not in TOOLS), provenance.trusted, provenance.images)
    return carried_text({k: args.get(k) for k in _ARGS}, outside)


def enforce(args: Dict[str, Any], *, thread_id: Optional[str], mode: Optional[str], sec_mode: str, task: Optional[str],
            provenance: Optional[Provenance], tag: Optional[Any], approved_request_id: Optional[str],
            automation_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """None se l'azione può partire (o se non si può fare: l'errore lo dà l'esecuzione), altrimenti la richiesta di
    conferma."""
    from app.security import policy  # policy chiama questo modulo

    service.cleared.set(None)
    try:
        call = service.prepare(args)
    except ThingError as e:
        service.cleared.set(e)
        return None
    level = call.thing.level
    origin = _origin(automation_id, provenance, tag)

    if level == PROTECTED:
        if approved_request_id and approvals.use_once(approved_request_id, call.binding):
            logger.info(f"Azione protetta '{capability(call)}' con l'approvazione {approved_request_id}")
            return _clear(call)
        return _ask(call, PROTECTED_REASON, origin, args, thread_id, mode, sec_mode, task, once=True)

    if approved_request_id and approvals.approves(approved_request_id, call.binding):
        return _clear(call)
    isolated = chat_modes.current(thread_id).isolated
    if not isolated:
        if sec_mode in policy.DANGEROUS_MODES or (level == FREE and sec_mode not in policy.SAFEST_MODES):
            return _clear(call)
    permitted = permissions.is_command_preapproved(ACT, capability(call), thread_id, always=not isolated)
    words = carried(args, provenance)
    if permitted and words is None:
        return _clear(call)

    if isolated:
        reason = policy.ISOLATED_REASON
    elif sec_mode in policy.SAFEST_MODES:
        reason = "Modalità Massima Sicurezza (Safest): ogni azione vuole la tua conferma."
    else:
        reason = f"Azione su una cosa che chiede conferma ({call.thing.resource.kind_label})."
    return _ask(call, reason + policy.carried_note(words, permitted), origin, args, thread_id, mode, sec_mode, task,
                reviewing=sec_mode == "auto" and not isolated)


def _clear(call: service.Call) -> None:
    service.cleared.set(call.binding)


def _ask(call: service.Call, reason: str, origin: List[str], args: Dict[str, Any], thread_id: Optional[str],
         mode: Optional[str], sec_mode: str, task: Optional[str], *, once: bool = False,
         reviewing: bool = False) -> Dict[str, Any]:
    prefix = capability(call)
    req = approvals.create_approval_request(
        ACT, args, thread_id=thread_id, mode=mode, risk_reason=" ".join([reason, *origin]), task=task,
        command_preview=call.text, command_prefix=f"{approvals.ONCE_PREFIX}{prefix}" if once else prefix,
        reviewing=reviewing, bound_to=call.binding,
        ttl_seconds=approvals.ONCE_TTL_SECONDS if once else approvals.APPROVAL_TTL_SECONDS)
    return approvals.approval_response(req, f"Serve la tua conferma. {call.text}.", security_mode=sec_mode)


def _origin(automation_id: Optional[str], provenance: Optional[Provenance], tag: Optional[Any]) -> List[str]:
    """Da dove viene la richiesta, quando non è solo l'utente che la fa in questa conversazione."""
    from app.security import flows, policy
    from app.tasks import gate

    lines = []
    if automation_id:
        lines.append(f"La chiede l'automazione «{_automation_name(automation_id)}».")
    task_id = gate.task_id_var.get()
    if task_id:
        lines.append(f"La chiede un lavoro in background: {policy.task_name({'task_id': task_id})}.")
    # Le origini del testo letto; se il chiamante non le dà, quelle che restano scritte nel tag
    sources = [origin for origin, _ in provenance.untrusted] if provenance else []
    if tag is not None:
        joined = flows.join(tag)
        sources += [r.removeprefix("untrusted:").removeprefix("tool:") for r in joined.reasons if r.startswith("untrusted:")]
        if joined.untrusted and not sources:
            sources.append("origine non indicata")
    known = {*TOOLS, AUTOMATION_INPUT_ORIGIN, RUN_DATA_ORIGIN}
    sources = [s for s in dict.fromkeys(sources) if s not in known]
    if sources:
        lines.append(f"ATTENZIONE: chi la chiede ha letto contenuto che non hai scritto tu ({', '.join(sources[:5])}). "
                     "Approva solo se l'azione la vuoi tu.")
    return lines


def _automation_name(automation_id: str) -> str:
    from app.automations.db.definitions import get_definition

    try:
        name = (get_definition(automation_id) or {}).get("name")
    except Exception as e:
        logger.warning(f"Nome dell'automazione '{automation_id}' non letto: {e}")
        name = None
    return " ".join(str(name or automation_id).split())[:80]
