"""La sezione `system` delle impostazioni (Web UI, scheda "Agente", riquadro "Metriche e automazioni").

- `metrics_sample_interval_s`: ogni quanto si controlla la salute dei servizi (0 = spento).
- `metrics_retention_days`: per quanti giorni restano le metriche; abbassarlo vuole conferma, perché cancella.
- `automation_scheduler`: se le automazioni programmate (cron) partono.

Dopo un salvataggio il campionatore e lo scheduler si fermano o ripartono da soli (`startup.apply_system_settings`).
Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.core import runtime_settings as rs
from app.core.config import Settings

SECTION_ID = "system"
MIN_INTERVAL, MAX_INTERVAL = 10, 3600
MIN_RETENTION, MAX_RETENTION = 1, 365


def _default(attr: str) -> Any:
    return Settings.model_fields[attr].default


def _interval(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or (value != 0 and not MIN_INTERVAL <= value <= MAX_INTERVAL):
        raise rs.invalid(f"'metrics_sample_interval_s' vuole 0 (spento) o un numero intero di secondi tra {MIN_INTERVAL} "
                         f"e {MAX_INTERVAL}.")
    return value


def _retention(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_RETENTION <= value <= MAX_RETENTION:
        raise rs.invalid(f"'metrics_retention_days' vuole un numero intero di giorni tra {MIN_RETENTION} e {MAX_RETENTION}.")
    return value


def _scheduler(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("'automation_scheduler' vuole sì o no.")
    return value


def _from_env(validate):
    def parse(raw: Any) -> Any:
        try:
            return validate(raw)
        except rs.SettingsError as e:
            raise ValueError(str(e)) from None
    return parse


def _env_retention(raw: Any) -> int:
    """Più di un anno vale un anno: con il predefinito (30 giorni) si cancellerebbe quello che si voleva tenere."""
    return _from_env(_retention)(min(raw, MAX_RETENTION) if isinstance(raw, int) else raw)


def _field(key: str, validate, attr: str, from_env=None) -> rs.Field:
    return rs.Field(key, validate, attr=attr, from_env=from_env or _from_env(validate), default=_default(attr))


def _confirm(before: rs.Resolved, after: rs.Resolved) -> Optional[str]:
    old, new = before.value("metrics_retention_days"), after.value("metrics_retention_days")
    if new >= old:
        return None
    return f"Le metriche si conserveranno per {new} giorni invece di {old}: quelle più vecchie saranno cancellate."


def _apply() -> None:
    from app import startup
    startup.apply_system_settings()


def _status(r: rs.Resolved) -> Dict[str, Any]:
    from app.automations.scheduler import get_scheduler
    from app.observability import health
    return {"sampler_running": health.sampler_running(), "scheduler_running": get_scheduler().is_running}


SYSTEM = rs.Section(
    id=SECTION_ID,
    fields=(_field("metrics_sample_interval_s", _interval, "metrics_sample_interval_s"),
            _field("metrics_retention_days", _retention, "metrics_retention_days", _env_retention),
            _field("automation_scheduler", _scheduler, "enable_automation_scheduler")),
    confirm=_confirm,
    apply=_apply,
    status=_status,
)

SECTIONS = (SYSTEM,)


@dataclass(frozen=True)
class SystemSettings:
    metrics_sample_interval_s: int
    metrics_retention_days: int
    automation_scheduler: bool


def system_settings() -> SystemSettings:
    return SystemSettings(**rs.effective(SECTION_ID))
