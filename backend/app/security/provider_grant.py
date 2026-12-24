"""«Rifai con il provider scelto»: il consenso dell'utente per una sola risposta (SENSITIVITY_DESIGN 9.10).

Una chiamata del turno passa al provider di ripiego quando quello scelto non può ricevere i dati (`label`) o ha raggiunto
il tetto di spesa (`budget`). L'utente può rifare quella risposta con il provider scelto, un motivo alla volta: il
consenso sta sulla sessione del turno e finisce con lei. Non cambia il livello del provider, non vale per i task, per il
lavoro in background né per il revisore della modalità auto, e non allarga la memoria richiamata, che resta quella che
quel provider può ricevere. Un segreto resta fuori (decisione dell'utente del 24/12/2026): `can_flow` nega l'etichetta
`secret` a qualunque livello, e i segreti che i rilevatori riconoscono in un testo privato (una chiave scritta in chat ha
etichetta `private`, l'output di un comando pure) si tolgono dai messaggi prima dell'invio (`without_secrets`).

Lo dà solo l'utente, con la richiesta HTTP: il modello e i canali non hanno modo di chiederlo."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from typing import Any, Dict, FrozenSet, Iterable, List, Optional

from app.security import audit_log, detectors
from app.security.flows import Destination, Label, Tag

logger = logging.getLogger("security")

LABEL, BUDGET = "label", "budget"  # gli stessi motivi di un ripiego (app.agent.llm_calls)
EXIT_TOOL_NAME = "provider_answer"


@dataclass
class ProviderGrant:
    provider: str
    reasons: FrozenSet[str]
    recorded: bool = False  # l'invio di dati oltre il livello è già nell'audit


def grant(provider: str, reasons: Optional[Iterable[str]]) -> Optional[ProviderGrant]:
    known = frozenset(reasons or ()) & {LABEL, BUDGET}
    return ProviderGrant(provider, known) if known else None


def _current(provider: str, reason: str) -> Optional[ProviderGrant]:
    """Il consenso del turno in corso per questo provider e questo motivo. Un turno finito o fermato non ne ha più: un
    lavoro nato da lui, che ne ha copiato il contesto, non lo eredita."""
    from app.agent.stream_session import current_session_var
    sess = current_session_var.get()
    given = sess.provider_grant if sess is not None and sess.is_active() else None
    return given if given is not None and given.provider == provider and reason in given.reasons else None


def granted(provider: str, reason: str) -> bool:
    return _current(provider, reason) is not None


def reasons() -> List[str]:
    """I motivi concessi al turno in corso, per riprenderlo dopo un'approvazione."""
    from app.agent.stream_session import current_session_var
    sess = current_session_var.get()
    return sorted(sess.provider_grant.reasons) if sess is not None and sess.provider_grant is not None else []


def call_destination(provider: str, destination: Destination, tag: Tag) -> Destination:
    """La destinazione di una chiamata al modello: con il consenso arriva a `private`."""
    if tag.label <= destination.clearance or tag.label > Label.PRIVATE or not granted(provider, LABEL):
        return destination
    return replace(destination, clearance=Label.PRIVATE)


def without_secrets(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """I messaggi di una chiamata che esce per il consenso, senza i segreti riconosciuti: nel testo, nel ragionamento e
    negli argomenti dei tool. Le immagini passano: nessun rilevatore le legge."""
    return [_clean(m) for m in messages]


def _clean(value: Any, field: str = "") -> Any:
    if isinstance(value, str):
        if field == "url" and value.startswith("data:image/"):
            return value
        return _clean_arguments(value) if field == "arguments" else detectors.redact_secrets(value)[0]
    if isinstance(value, dict):
        return {k: _clean(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _clean_arguments(text: str) -> str:
    """Gli argomenti di un tool, che viaggiano come testo JSON: si puliscono i valori, non il testo, o il provider
    riceverebbe un JSON rotto. Un campo che si chiama come un segreto vale per intero, anche corto."""
    def clean(value: Any, name: str = "") -> Any:
        if isinstance(value, str):
            return detectors.REMOVED if value and detectors.is_secret_name(name) else detectors.redact_secrets(value)[0]
        if isinstance(value, dict):
            return {k: clean(v, str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v, name) for v in value]
        return value
    try:
        return json.dumps(clean(json.loads(text)), ensure_ascii=False)
    except ValueError:
        return "{}"


def record_exit(provider: str, destination: Destination, tag: Tag) -> None:
    """Il primo invio del turno oltre il livello del provider finisce nell'audit, come ogni uscita di dati confermata
    dall'utente (non in incognito, che non scrive niente)."""
    from app.agent.stream_session import current_session_var
    given = _current(provider, LABEL)
    if given is None or given.recorded:
        return
    given.recorded = True
    sess = current_session_var.get()
    logger.info(f"Dati {tag.label.key} verso {destination.id} per una risposta: consenso dell'utente")
    if sess is None or not sess.keep:
        return
    audit_log.log_tool_call(
        EXIT_TOOL_NAME, {"summary": f"una risposta rifatta con {destination.id}, scelto dall'utente"},
        thread_id=sess.thread_id, registry="provider", result={"outcome": "approved"},
        flow={"label": tag.label.key, "destination": destination.id, "flow": "approved"})
