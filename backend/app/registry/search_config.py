"""La sezione `search` delle impostazioni (Web UI, scheda "Ricerca web"): Brave Search API.

Brave è il primo provider della catena quando è attivo, c'è la chiave ed entra nel budget; poi SearXNG e gli altri. La
chiave è una credenziale in sola scrittura (cifrata come le altre; base: `BRAVE_SEARCH_API_KEY`). L'interruttore
`enabled` vale "acceso" solo se una chiave c'è, finché non lo si sceglie. Tutto vale subito: ogni ricerca rilegge i valori.
Lo stato della sezione dà il consumo del mese (richieste, spesa stimata, budget).

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import math
from dataclasses import dataclass
from typing import Any, Dict

from app.core import runtime_settings as rs
from app.registry import search_quota

PROVIDER = "brave"
SECTION_ID = "search"
MIN_KEY_CHARS = 8
MAX_KEY_CHARS = 200

DEFAULT_BUDGET_USD = 5.0
DEFAULT_PRICE_PER_1000_USD = 5.0
DEFAULT_REQUESTS_PER_SECOND = 1.0


def _enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("Il campo vuole sì o no.")
    return value


def _number(key: str, low: float, high: float):
    def validate(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise rs.invalid(f"'{key}' vuole un numero tra {low:g} e {high:g}.")
        return float(value)
    return validate


def _api_key(value: str) -> str:
    # Finisce in un header HTTP: niente spazi, a capo o caratteri non stampabili
    if not MIN_KEY_CHARS <= len(value) <= MAX_KEY_CHARS or not value.isascii() or not value.isprintable() or " " in value:
        raise rs.invalid(f"La chiave di Brave vuole da {MIN_KEY_CHARS} a {MAX_KEY_CHARS} caratteri, senza spazi.")
    return value


@dataclass(frozen=True)
class BraveConfig:
    enabled: bool
    api_key: str
    monthly_budget_usd: float
    price_per_1000_usd: float
    max_requests_per_second: float

    @property
    def ready(self) -> bool:
        return self.enabled and bool(self.api_key)


def brave_config() -> BraveConfig:
    r = rs.snapshot(SECTION_ID)
    return BraveConfig(bool(r.value("enabled")), r.secret("brave_api_key"), float(r.value("monthly_budget_usd")),
                       float(r.value("price_per_1000_usd")), float(r.value("max_requests_per_second")))


def is_ready() -> bool:
    return brave_config().ready


def usage(r: rs.Resolved) -> Dict[str, Any]:
    """Il mese in corso: richieste fatte, spesa stimata e budget."""
    count = search_quota.requests_this_month(PROVIDER)
    price, budget = float(r.value("price_per_1000_usd")), float(r.value("monthly_budget_usd"))
    return {"month": search_quota.month_key(), "requests": count, "spend_usd": search_quota.spend_usd(count, price),
            "budget_usd": budget, "exhausted": not search_quota.within_budget(count + 1, price, budget)}


def _status(r: rs.Resolved) -> Dict[str, Any]:
    problem = None
    if r.secrets_unreadable:
        problem = "La chiave salvata non si legge (API_SECRET_KEY cambiata?): scrivila di nuovo."
    return {"usage": usage(r), "problem": problem}


SEARCH = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("enabled", _enabled, default=lambda is_set: bool(is_set.get("brave_api_key"))),
            rs.Field("monthly_budget_usd", _number("monthly_budget_usd", 0, 1000), default=DEFAULT_BUDGET_USD),
            rs.Field("price_per_1000_usd", _number("price_per_1000_usd", 0, 100), default=DEFAULT_PRICE_PER_1000_USD),
            rs.Field("max_requests_per_second", _number("max_requests_per_second", 0.1, 50), default=DEFAULT_REQUESTS_PER_SECOND)),
    secrets={"brave_api_key": "brave_search_api_key"},
    secret_validators={"brave_api_key": _api_key},
    status=_status,
)

SECTIONS = (SEARCH,)
