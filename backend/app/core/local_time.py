"""Le ore che legge il modello: locali, al minuto, con lo scarto da UTC scritto.

Nei database le ore sono UTC (`CURRENT_TIMESTAMP` di SQLite senza fuso, o ISO 8601 con il fuso). Passate così com'erano, il
modello le raccontava come locali: «alle 17:39» un messaggio delle 18:39. Il fuso è quello del processo (`TZ`).
"""
from datetime import datetime, timezone
from typing import Any, Optional

# Le chiavi dei risultati che tengono un istante
INSTANT_KEYS = frozenset({"created_at", "updated_at", "started_at", "finished_at", "last_synced_at", "last_run_at", "ts"})
DATE_CHARS = len("2026-01-01")


def local_iso(value: Any) -> Optional[str]:
    """`2026-12-28T18:39+01:00`. Un istante senza fuso è UTC. Una data senza ora, e ciò che non è un istante, restano come
    sono; None se non c'è niente."""
    if not value:
        return None
    if isinstance(value, str):
        if len(value) <= DATE_CHARS:
            return value
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().isoformat(timespec="minutes")


def local_date(value: Any) -> str:
    """Il giorno locale di un istante (`2026-12-29` per le 23:30 UTC del 28 in Italia); stringa vuota se non c'è."""
    return str(local_iso(value) or "")[:DATE_CHARS]


def localized(result: Any) -> Any:
    """Copia di un risultato con gli istanti (`INSTANT_KEYS`, a qualunque profondità) in ora locale."""
    if isinstance(result, dict):
        return {k: local_iso(v) if k in INSTANT_KEYS and isinstance(v, str) else localized(v) for k, v in result.items()}
    if isinstance(result, list):
        return [localized(v) for v in result]
    return result
