"""Le impostazioni dei task (docs/settings/RUNTIME_SETTINGS_DESIGN.md): sezione `tasks`, modificabile dalla Web UI.

- `enabled`: un turno act o plan in streaming diventa un task (spento = resta nel turno, come prima dei task).
- `cloud_parallel`: quanti task girano insieme sui provider cloud; sul provider locale uno alla volta, sempre.

Entrambi valgono subito: il primo lo legge ogni turno quando parte, il secondo lo scheduler a ogni giro.
"""
from typing import Any

from app.core import runtime_settings as rs

MIN_CLOUD_PARALLEL, MAX_CLOUD_PARALLEL = 1, 8


def _enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("'enabled' vuole sì o no.")
    return value


def _cloud_parallel(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_CLOUD_PARALLEL <= value <= MAX_CLOUD_PARALLEL:
        raise rs.invalid(f"'cloud_parallel' vuole un numero intero tra {MIN_CLOUD_PARALLEL} e {MAX_CLOUD_PARALLEL}.")
    return value


def _env_cloud_parallel(raw: Any) -> int:
    value = int(raw)
    if not MIN_CLOUD_PARALLEL <= value <= MAX_CLOUD_PARALLEL:
        raise ValueError(f"TASKS_CLOUD_PARALLEL fuori da {MIN_CLOUD_PARALLEL}-{MAX_CLOUD_PARALLEL}")
    return value


TASKS = rs.Section(
    id="tasks",
    fields=(rs.Field("enabled", _enabled, attr="tasks_enabled", default=True),
            rs.Field("cloud_parallel", _cloud_parallel, attr="tasks_cloud_parallel", from_env=_env_cloud_parallel,
                     default=2)),
)

SECTIONS = (TASKS,)
