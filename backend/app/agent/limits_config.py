"""La sezione `agent` delle impostazioni (Web UI, scheda "Agente", riquadro "Limiti e modelli").

- `observation_limit`: i caratteri di ogni risultato di tool che i passi di selezione rileggono.
- `truncation_limit`: il tetto ai risultati che arrivano alla risposta, mai sotto `observation_limit`.
- `interleaved_thinking`: se l'agent loop rimanda al modello il pensiero dei passi precedenti (`auto` = dal profilo).
- `watchdog_url`: il servizio che dice quali modelli si possono usare ora; vuoto = nessuna restrizione.

Valgono subito: il loop li legge quando parte, gli altri quando servono. Questo modulo dichiara e legge; le modifiche
passano solo dalle API dell'utente (app.core.runtime_settings).
"""
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from app.core import runtime_settings as rs
from app.core.config import Settings

SECTION_ID = "agent"
MIN_OBSERVATION, MAX_OBSERVATION = 500, 50_000
MIN_TRUNCATION, MAX_TRUNCATION = 5_000, 400_000
INTERLEAVED = ("auto", "on", "off")


def _default(attr: str) -> Any:
    return Settings.model_fields[attr].default


def _integer(key: str, low: int, high: int):
    def validate(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise rs.invalid(f"'{key}' vuole un numero intero tra {low} e {high}.")
        return value
    return validate


def _interleaved(value: Any) -> str:
    if value not in INTERLEAVED:
        raise rs.invalid("'interleaved_thinking' vuole auto, on o off.")
    return value


def _watchdog(value: Any) -> str:
    return rs.http_url("watchdog_url", value)


def _from_env(validate):
    """Il valore del `.env` passa dallo stesso controllo: se non vale, `ValueError` e vale il predefinito."""
    def parse(raw: Any) -> Any:
        try:
            return validate(raw)
        except rs.SettingsError as e:
            raise ValueError(str(e)) from None
    return parse


def _env_interleaved(raw: Any) -> str:
    return _from_env(_interleaved)(str(raw).strip().lower())


def _field(key: str, validate, attr: str, from_env=None) -> rs.Field:
    return rs.Field(key, validate, attr=attr, from_env=from_env or _from_env(validate), default=_default(attr))


def _check(values: Mapping[str, Any]) -> Optional[rs.Conflict]:
    observation = values["observation_limit"]
    if values["truncation_limit"] >= observation:
        return None
    return rs.Conflict(("observation_limit", "truncation_limit"), "truncation_limit",
                       max(observation, _default("truncation_limit")),
                       "'truncation_limit' non può stare sotto 'observation_limit': alzalo, o abbassa l'altro.")


def _apply() -> None:
    from app.llm import model_availability
    model_availability.clear_cache()


def _status(r: rs.Resolved) -> Dict[str, Any]:
    url = r.value("watchdog_url")
    if not url:
        return {"watchdog_reachable": None}
    from app.observability import health
    target = health.Target("watchdog", f"{url}/v1/availability", require_200=True)
    return {"watchdog_reachable": health.probe(target, timeout=health.STATUS_TIMEOUT_SECONDS)["ok"]}


AGENT = rs.Section(
    id=SECTION_ID,
    fields=(_field("observation_limit", _integer("observation_limit", MIN_OBSERVATION, MAX_OBSERVATION),
                   "agent_observation_limit"),
            _field("truncation_limit", _integer("truncation_limit", MIN_TRUNCATION, MAX_TRUNCATION), "truncation_limit"),
            _field("interleaved_thinking", _interleaved, "agent_interleaved_thinking", _env_interleaved),
            _field("watchdog_url", _watchdog, "watchdog_url")),
    check=_check,
    apply=_apply,
    status=_status,
)

SECTIONS = (AGENT,)


@dataclass(frozen=True)
class AgentLimits:
    observation_limit: int
    truncation_limit: int


def agent_limits() -> AgentLimits:
    values = rs.effective(SECTION_ID)
    return AgentLimits(values["observation_limit"], values["truncation_limit"])


def interleaved_thinking() -> str:
    return rs.effective(SECTION_ID)["interleaved_thinking"]


def watchdog_url() -> str:
    return rs.effective(SECTION_ID)["watchdog_url"]
