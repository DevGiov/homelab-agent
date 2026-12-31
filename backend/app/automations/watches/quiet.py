"""Le ore in cui gli avvisi non scrivono (`WATCH_QUIET_HOURS`, ora di casa): i controlli girano, i messaggi aspettano."""
import logging
from datetime import datetime

from app.core.config import Settings, settings
from app.core.local_time import local_iso
from app.core.runtime_settings import SettingsError
from app.perception.config import quiet_hours
from app.perception.rules import within

logger = logging.getLogger("watches")


def hours() -> str:
    """`HH:MM-HH:MM` o vuoto. Un valore che non si legge vale quello predefinito."""
    try:
        return quiet_hours(settings.watch_quiet_hours, "WATCH_QUIET_HOURS")
    except SettingsError as e:
        default = Settings.model_fields["watch_quiet_hours"].default
        logger.error(f"{e} Vale {default}.")
        return default


def covers(at: datetime) -> bool:
    return within(hours(), local_iso(at)[11:16])


def end() -> str:
    """L'ora in cui finiscono; vuota se non ce ne sono."""
    return hours().partition("-")[2]
