"""Le impostazioni degli esecutori esterni (docs/tasks/T5A_CONTRACT.md, punto 2): sezione `executors`, modificabile dalla
Web UI. Tutto vale subito: ogni task e ogni lettura rilegge i valori.

Il token del runner è una credenziale (cifrata come quella di Telegram, mai mostrata). Lo stato della sezione dice se il
runner risponde (`GET /info`, 3 s) e quali tetti ha la macchina: sono il tetto vero, i limiti della UI stanno sotto.

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import re
from typing import Any, Dict

from app.core import runtime_settings as rs

CLIS = ("claude", "agy", "grok")
# I nomi per l'utente: una costante qui e una nel frontend
CLI_NAMES = {"claude": "Claude Code", "agy": "agy (Gemini)", "grok": "Grok"}

# Limite -> (minimo, massimo, default)
LIMITS = {"max_parallel_total": (1, 4, 2), "max_parallel_per_cli": (1, 3, 1),
          "max_jobs_per_day_per_cli": (1, 100, 10), "max_minutes_per_job": (5, 240, 45)}
MIN_TOKEN = 16
STATUS_TIMEOUT = 3.0
# http(s)://host[:porta], senza percorso
_URL = re.compile(r"^https?://[^\s/?#]+/?$")


def _enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise rs.invalid("Il campo vuole sì o no.")
    return value


def _runner_url(value: Any) -> str:
    if not isinstance(value, str):
        raise rs.invalid("'runner_url' vuole un indirizzo http:// o https:// senza percorso, oppure vuoto.")
    value = value.strip()
    if value and not _URL.match(value):
        raise rs.invalid("'runner_url' vuole un indirizzo http:// o https:// senza percorso, oppure vuoto.")
    return value.rstrip("/")


def _limit(key: str):
    low, high, _ = LIMITS[key]

    def validate(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise rs.invalid(f"'{key}' vuole un numero intero tra {low} e {high}.")
        return value
    return validate


def _runner_token(value: str) -> str:
    if len(value) < MIN_TOKEN:
        raise rs.invalid(f"Il token del runner vuole almeno {MIN_TOKEN} caratteri.")
    return value


def ready(r: rs.Resolved) -> bool:
    """Pronta: attiva, con l'indirizzo e il token del runner."""
    return bool(r.value("enabled") and r.value("runner_url") and r.secret("runner_token"))


def is_ready() -> bool:
    return ready(rs.snapshot("executors"))


def _status(r: rs.Resolved) -> Dict[str, Any]:
    """Il runner: raggiungibile, con quali CLI, i tetti della macchina e i job di oggi. Senza indirizzo o token, o
    se non risponde, `reachable` è falso e `error` dice perché."""
    from app.executors import client

    runner: Dict[str, Any] = {"reachable": False, "error": None, "clis": [], "limits": None, "jobs_today": {}}
    url, token = r.value("runner_url"), r.secret("runner_token")
    if r.secrets_unreadable:
        runner["error"] = "Il token salvato non si legge (API_SECRET_KEY cambiata?): scrivilo di nuovo."
    elif not url:
        runner["error"] = "Indirizzo del runner non impostato."
    elif not token:
        runner["error"] = "Token del runner non impostato."
    else:
        try:
            info = client.RunnerClient(url, token).info(timeout=STATUS_TIMEOUT)
        except client.RunnerError as e:
            runner["error"] = str(e)
        else:
            runner.update(reachable=True, clis=info.get("clis") or [], limits=info.get("limits"),
                          jobs_today=info.get("jobs_today") or {})
    return {"runner": runner}


EXECUTORS = rs.Section(
    id="executors",
    fields=(rs.Field("enabled", _enabled, attr="executors_enabled", default=False),
            rs.Field("runner_url", _runner_url, attr="executors_runner_url", default=""),
            *(rs.Field(cli, _enabled, default=True) for cli in CLIS),
            *(rs.Field(key, _limit(key), default=default) for key, (_, _, default) in LIMITS.items())),
    secrets={"runner_token": "executors_runner_token"},
    secret_validators={"runner_token": _runner_token},
    status=_status,
)

SECTIONS = (EXECUTORS,)
