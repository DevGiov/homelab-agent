"""La sezione `models` delle impostazioni (Web UI, scheda "Voce e modelli"): il modello delle chiamate di servizio.

Un campo per ruolo; vuoto = il modello della conversazione. Il valore di base è `ROLE_MODELS` (coppie `ruolo=modello`). Il
revisore della modalità auto non c'è: deve usare il modello del turno (app.security.auto_review)."""
from typing import Any, Callable, Dict

from app.channels.voice_config import clean_name
from app.core import runtime_settings as rs
from app.llm import roles

SECTION_ID = "models"

# Nell'ordine in cui la scheda li mostra
CONFIGURABLE_ROLES = (roles.TITLE, roles.ROUTE, roles.PREFETCH, roles.BRIEF, roles.HEARING, roles.SUMMARIZE,
                      roles.CONSOLIDATE, roles.REWRITE_EXIT, roles.PLAN, roles.ROLLBACK, roles.GATE, roles.EXTRACT,
                      roles.SUGGEST)


def parse_pairs(raw: Any) -> Dict[str, str]:
    """`ROLE_MODELS`: coppie `ruolo=modello` separate da virgole. Le coppie non valide si ignorano."""
    out: Dict[str, str] = {}
    for item in str(raw or "").split(","):
        role, _, model = item.partition("=")
        role, model = role.strip(), model.strip()
        if role in CONFIGURABLE_ROLES and model:
            out[role] = model
    return out


def _from_env(role: str) -> Callable[[Any], str]:
    return lambda raw: parse_pairs(raw).get(role, "")


def _status(r: rs.Resolved) -> Dict[str, Any]:
    from app.llm.providers import fallback_provider_name

    return {"provider": fallback_provider_name(),
            "roles": [{"role": role, "description": roles.ROLE_DESCRIPTIONS[role]} for role in CONFIGURABLE_ROLES]}


MODELS = rs.Section(
    id=SECTION_ID,
    fields=tuple(rs.Field(role, clean_name, attr="role_models", from_env=_from_env(role), default="") for role in CONFIGURABLE_ROLES),
    status=_status,
)

SECTIONS = (MODELS,)


def role_models() -> Dict[str, str]:
    """Ruolo -> modello, solo dove ne è stato scelto uno. Una risposta all'utente, la scelta dei tool e la visione non
    passano mai a un altro modello per configurazione."""
    r = rs.snapshot(SECTION_ID)
    return {role: r.value(role) for role in CONFIGURABLE_ROLES if r.value(role)}
