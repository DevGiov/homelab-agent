"""Le impostazioni dei task (docs/settings/RUNTIME_SETTINGS_DESIGN.md): sezione `tasks`, modificabile dalla Web UI.

- `delegation_web`, `delegation_telegram`, `delegation_other`: quando un turno act o plan in streaming diventa un task,
  per canale (Web UI, Telegram, ogni altro canale). `auto` (decide il modello del router), `always`, `never`
  (il turno resta nella conversazione). Un messaggio può scegliere per sé (`delegation` della richiesta).
- `cloud_parallel`: quanti task girano insieme sui provider cloud; sul provider locale uno alla volta (anche
  accanto alla conversazione, se il modello serve più richieste insieme: `gate`).

Valgono subito: le prime le legge ogni turno quando parte, la seconda lo scheduler a ogni giro.
"""
from typing import Any

from app.core import runtime_settings as rs

MIN_CLOUD_PARALLEL, MAX_CLOUD_PARALLEL = 1, 8
DELEGATION_VALUES = ("auto", "always", "never")


def _delegation(key: str):
    def validate(value: Any) -> str:
        if value not in DELEGATION_VALUES:
            raise rs.invalid(f"'{key}' vuole auto, always o never.")
        return value
    return validate


def _env_delegation(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value not in DELEGATION_VALUES:
        raise ValueError("TASKS_DELEGATION_* vuole auto, always o never")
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
    fields=(rs.Field("delegation_web", _delegation("delegation_web"), attr="tasks_delegation_web",
                     from_env=_env_delegation, default="auto"),
            rs.Field("delegation_telegram", _delegation("delegation_telegram"), attr="tasks_delegation_telegram",
                     from_env=_env_delegation, default="auto"),
            rs.Field("delegation_other", _delegation("delegation_other"), attr="tasks_delegation_other",
                     from_env=_env_delegation, default="always"),
            rs.Field("cloud_parallel", _cloud_parallel, attr="tasks_cloud_parallel", from_env=_env_cloud_parallel,
                     default=2)),
)

SECTIONS = (TASKS,)
