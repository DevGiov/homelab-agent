"""La sezione `perception` delle impostazioni (docs/perception/PERCEPTION_DESIGN.md): spenta di base, si cambia dalla Web UI.

- `enabled`: spenta, nessuna osservazione si accetta e nessun passo gira.
- `retention_days`: per quanti giorni resta il testo passato dal filtro (e le proposte non accettate).
- `alerts_per_day`: quanti avvisi al giorno possono interrompere.
- `quiet_hours`: `HH:MM-HH:MM` (ora di Roma) in cui nessun avviso interrompe; vuoto = nessun orario.
- `mail_minutes`: ogni quanti minuti si leggono le caselle di posta accese.
"""
import re
from typing import Any, Dict

from app.core import runtime_settings as rs
from app.core.config import Settings

SECTION_ID = "perception"
MIN_RETENTION, MAX_RETENTION = 1, 90
MAX_ALERTS = 20
MIN_MAIL_MINUTES, MAX_MAIL_MINUTES = 5, 240
_QUIET = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")


def quiet_hours(value: Any, key: str = "quiet_hours") -> str:
    """`HH:MM-HH:MM` o vuoto."""
    if isinstance(value, str):
        value = value.strip()
        if not value or _QUIET.match(value):
            return value
    raise rs.invalid(f"'{key}' vuole un orario HH:MM-HH:MM, oppure vuoto.")


def _enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("'enabled' vuole sì o no.")
    return value


def _integer(key: str, low: int, high: int):
    def validate(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise rs.invalid(f"'{key}' vuole un numero intero tra {low} e {high}.")
        return value
    return validate


def _field(key: str, validate) -> rs.Field:
    attr = f"perception_{key}"

    def from_env(raw: Any) -> Any:
        try:
            return validate(raw)
        except rs.SettingsError as e:
            raise ValueError(str(e)) from None
    return rs.Field(key, validate, attr=attr, from_env=from_env, default=Settings.model_fields[attr].default)


def _apply() -> None:
    from app.perception import pipeline
    pipeline.settings_changed()


PERCEPTION = rs.Section(
    id=SECTION_ID,
    fields=(_field("enabled", _enabled),
            _field("retention_days", _integer("retention_days", MIN_RETENTION, MAX_RETENTION)),
            _field("alerts_per_day", _integer("alerts_per_day", 0, MAX_ALERTS)),
            _field("quiet_hours", quiet_hours),
            _field("mail_minutes", _integer("mail_minutes", MIN_MAIL_MINUTES, MAX_MAIL_MINUTES))),
    apply=_apply,
)

SECTIONS = (PERCEPTION,)


def values() -> Dict[str, Any]:
    return rs.effective(SECTION_ID)


def enabled() -> bool:
    """Se la lettura fallisce la percezione è spenta."""
    try:
        return bool(rs.get(SECTION_ID, "enabled"))
    except Exception:
        return False
