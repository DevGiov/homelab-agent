"""Le impostazioni del contesto della conversazione (W23): sezione `memory`, modificabile dalla Web UI.

- `autocompact`: il riassunto della parte vecchia della conversazione si aggiorna da solo quando il prompt si avvicina
  alla finestra del modello. Spento, i messaggi più vecchi non si ripiegano mai da soli: la finestra dei messaggi
  recenti resta tagliata al suo budget, ma non c'è un nuovo riassunto (la UI lo dice nel misuratore).
- `autocompact_threshold`: la quota della finestra del modello oltre la quale si ripiega (0,5-0,95; predefinito 0,8).
  Senza una finestra nota valgono i limiti fissi di `retrieve_memory` (20 messaggi, circa 6000 token).

Valgono dal turno successivo: li legge ogni turno a `conversation_window`.
"""
import logging
from typing import Any, Tuple

from app.core import runtime_settings as rs

logger = logging.getLogger("context")

MIN_THRESHOLD, MAX_THRESHOLD = 0.5, 0.95
DEFAULT_THRESHOLD = 0.8


def _enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("'autocompact' vuole sì o no.")
    return value


def _threshold(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not MIN_THRESHOLD <= value <= MAX_THRESHOLD:
        raise rs.invalid(f"'autocompact_threshold' vuole un numero tra {MIN_THRESHOLD} e {MAX_THRESHOLD} (la quota della finestra).")
    return float(value)


def _env_threshold(raw: Any) -> float:
    value = float(raw)
    if not MIN_THRESHOLD <= value <= MAX_THRESHOLD:
        raise ValueError(f"MEMORY_AUTOCOMPACT_THRESHOLD fuori da {MIN_THRESHOLD}-{MAX_THRESHOLD}")
    return value


MEMORY = rs.Section(
    id="memory",
    fields=(rs.Field("autocompact", _enabled, attr="memory_autocompact", default=True),
            rs.Field("autocompact_threshold", _threshold, attr="memory_autocompact_threshold",
                     from_env=_env_threshold, default=DEFAULT_THRESHOLD)),
)

SECTIONS = (MEMORY,)


def autocompact_settings() -> Tuple[bool, float]:
    """(attiva, quota della finestra) effettive. Se le impostazioni non si leggono valgono i predefiniti."""
    try:
        resolved = rs.snapshot("memory")
        return bool(resolved.value("autocompact")), float(resolved.value("autocompact_threshold"))
    except Exception as e:
        logger.warning(f"Impostazioni del contesto non lette, valgono i predefiniti: {e}")
        return True, DEFAULT_THRESHOLD
