"""La sezione `search` delle impostazioni (Web UI, scheda "Ricerca web"): SearXNG e Brave Search API.

SearXNG: indirizzo (vuoto = spento), motori e lingue, con il `.env` come base. Cambiare l'indirizzo verso un altro non
vuoto vuole conferma: quel server riceve il testo delle ricerche.

Brave è il primo provider della catena quando è attivo, c'è la chiave ed entra nel budget; poi SearXNG e gli altri. La
chiave è una credenziale in sola scrittura (cifrata come le altre; base: `BRAVE_SEARCH_API_KEY`). L'interruttore
`enabled` vale "acceso" solo se una chiave c'è, finché non lo si sceglie. Tutto vale subito: ogni ricerca rilegge i valori.
Lo stato della sezione dà il consumo del mese (richieste, spesa stimata, budget) e se SearXNG risponde.

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.core import runtime_settings as rs
from app.core.config import Settings
from app.registry import search_quota

PROVIDER = "brave"
SECTION_ID = "search"
MIN_KEY_CHARS = 8
MAX_KEY_CHARS = 200

DEFAULT_BUDGET_USD = 5.0
DEFAULT_PRICE_PER_1000_USD = 5.0
DEFAULT_REQUESTS_PER_SECOND = 1.0

MAX_ENGINES = 20
_ENGINE = re.compile(r"[a-z0-9 _.-]+")
_LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Z]{2})?")


def _searxng_url(value: Any) -> str:
    return rs.http_url("searxng_url", value)


def _engines(value: Any) -> List[str]:
    names = [v.strip() for v in value] if isinstance(value, list) and all(isinstance(v, str) for v in value) else None
    if names is None or len(names) > MAX_ENGINES or not all(_ENGINE.fullmatch(n) for n in names):
        raise rs.invalid(f"'searxng_engines' vuole al massimo {MAX_ENGINES} nomi di motori (lettere minuscole, numeri, "
                         "spazi, punto, trattino e trattino basso).")
    return list(dict.fromkeys(names))


def _language(key: str, empty: bool = False):
    def validate(value: Any) -> str:
        if isinstance(value, str) and (_LANGUAGE.fullmatch(value.strip()) or (empty and not value.strip())):
            return value.strip()
        raise rs.invalid(f"'{key}' vuole il codice di una lingua, come it o en.")
    return validate


def _from_env(validate):
    def parse(raw: Any) -> Any:
        try:
            return validate(raw)
        except rs.SettingsError as e:
            raise ValueError(str(e)) from None
    return parse


def _env_engines(raw: Any) -> List[str]:
    """`SEARXNG_ENGINES`: nomi separati da virgole."""
    return _from_env(_engines)([e.strip().lower() for e in str(raw or "").split(",") if e.strip()])


def _default(attr: str) -> Any:
    return Settings.model_fields[attr].default


def _searxng_field(key: str, validate, attr: str, from_env=None, default: Any = None) -> rs.Field:
    return rs.Field(key, validate, attr=attr, from_env=from_env or _from_env(validate),
                    default=_default(attr) if default is None else default)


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


@dataclass(frozen=True)
class SearxngConfig:
    url: str
    engines: List[str]
    primary_lang: str
    fallback_lang: str


def searxng_config() -> SearxngConfig:
    values = rs.effective(SECTION_ID)
    return SearxngConfig(values["searxng_url"], list(values["searxng_engines"]), values["primary_lang"],
                         values["fallback_lang"])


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
    url = r.value("searxng_url")
    reachable = None
    if url:
        from app.observability import health
        reachable = health.probe(health.Target("searxng", url), timeout=health.STATUS_TIMEOUT_SECONDS)["ok"]
    return {"usage": usage(r), "problem": problem, "searxng_reachable": reachable}


def _confirm(before: rs.Resolved, after: rs.Resolved) -> Optional[str]:
    url = after.value("searxng_url")
    if not url or url == before.value("searxng_url"):
        return None
    return "L'indirizzo di SearXNG cambia: il nuovo server riceverà il testo delle ricerche."


def _apply() -> None:
    # I risultati in cache e i motori sospesi sono del server e dei motori di prima
    from app.registry import search_cache, search_providers
    search_cache.clear()
    search_providers.reset_suspended_engines()


SEARCH = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("enabled", _enabled, default=lambda is_set: bool(is_set.get("brave_api_key"))),
            rs.Field("monthly_budget_usd", _number("monthly_budget_usd", 0, 1000), default=DEFAULT_BUDGET_USD),
            rs.Field("price_per_1000_usd", _number("price_per_1000_usd", 0, 100), default=DEFAULT_PRICE_PER_1000_USD),
            rs.Field("max_requests_per_second", _number("max_requests_per_second", 0.1, 50), default=DEFAULT_REQUESTS_PER_SECOND),
            _searxng_field("searxng_url", _searxng_url, "searxng_url"),
            _searxng_field("searxng_engines", _engines, "searxng_engines", from_env=_env_engines,
                           default=_default("searxng_engines").split(",")),
            _searxng_field("primary_lang", _language("primary_lang"), "search_primary_lang"),
            _searxng_field("fallback_lang", _language("fallback_lang", empty=True), "search_fallback_lang")),
    secrets={"brave_api_key": "brave_search_api_key"},
    secret_validators={"brave_api_key": _api_key},
    status=_status,
    confirm=_confirm,
    apply=_apply,
)

SECTIONS = (SEARCH,)
