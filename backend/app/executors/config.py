"""Le impostazioni degli esecutori esterni (docs/tasks/T5A_CONTRACT.md, punto 2): sezione `executors`, modificabile dalla
Web UI. Tutto vale subito: ogni task e ogni lettura rilegge i valori.

Il token del runner è una credenziale (cifrata come quella di Telegram, mai mostrata). Lo stato della sezione dice se il
runner risponde (`GET /info`, 3 s), quali CLI ha (`app.executors.clis`) e quali tetti ha la macchina: sono il tetto vero,
i limiti della UI stanno sotto. `disabled_clis` sono le CLI spente; `approved_repos` i repository il cui ramo si
pubblica da solo alla fine di un lavoro (docs/tasks/T7_1_CONTRACT.md, 3.3).

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import re
from dataclasses import asdict
from typing import Any, Dict, List

from app.core import runtime_settings as rs

# Le CLI che prima di T7.1 avevano un interruttore ciascuna
OLD_CLI_SWITCHES = ("claude", "agy", "grok")
_CLI_ID = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
MAX_LIST = 100
MAX_REPO = 200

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


def _list(key: str, value: Any, valid) -> List[str]:
    if (not isinstance(value, list) or len(value) > MAX_LIST
            or not all(isinstance(item, str) and valid(item) for item in value)):
        raise rs.invalid(f"'{key}' vuole una lista di al massimo {MAX_LIST} voci valide.")
    return list(dict.fromkeys(value))


def _disabled_clis(value: Any) -> List[str]:
    return _list("disabled_clis", value, _CLI_ID.match)


def _approved_repos(value: Any) -> List[str]:
    return _list("approved_repos", value, lambda item: 0 < len(item) <= MAX_REPO and item == item.strip())


def _check_approved(before: rs.Resolved, after: rs.Resolved) -> None:
    """Un repository approvato deve essere fra quelli del runner quando si salva."""
    from app.executors import client

    wanted = after.value("approved_repos")
    if not wanted or wanted == before.value("approved_repos"):
        return
    url, token = after.value("runner_url"), after.secret("runner_token")
    if not url or not token:
        raise rs.invalid("Per approvare un repository servono l'indirizzo e il token del runner.")
    try:
        repos = {r.get("path") for r in client.RunnerClient(url, token).repos()}
    except client.RunnerError as e:
        raise rs.SettingsError(502, "runner_unreachable", f"I repository approvati non si possono controllare: {e}") from None
    unknown = [repo for repo in wanted if repo not in repos]
    if unknown:
        raise rs.invalid(f"Non sono fra i repository del runner: {', '.join(unknown)}.")


def _expire_clis() -> None:
    from app.executors import clis

    clis.expire()


def ready(r: rs.Resolved) -> bool:
    """Pronta: attiva, con l'indirizzo e il token del runner."""
    return bool(r.value("enabled") and r.value("runner_url") and r.secret("runner_token"))


def is_ready() -> bool:
    return ready(rs.snapshot("executors"))


def _status(r: rs.Resolved) -> Dict[str, Any]:
    """Il runner: raggiungibile, con quali CLI, i tetti della macchina e i job di oggi. Senza indirizzo o token, o
    se non risponde, `reachable` è falso, `error` dice perché e le CLI sono quelle della copia."""
    from app.executors import client, clis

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
            clis.remember(info)
            runner.update(reachable=True, limits=info.get("limits"), jobs_today=info.get("jobs_today") or {})
    runner["clis"] = [asdict(cli) for cli in clis.listed()]
    return {"runner": runner}


EXECUTORS = rs.Section(
    id="executors",
    fields=(rs.Field("enabled", _enabled, attr="executors_enabled", default=False),
            rs.Field("runner_url", _runner_url, attr="executors_runner_url", default=""),
            rs.Field("disabled_clis", _disabled_clis, default=lambda _: []),
            rs.Field("approved_repos", _approved_repos, default=lambda _: []),
            *(rs.Field(key, _limit(key), default=default) for key, (_, _, default) in LIMITS.items())),
    secrets={"runner_token": "executors_runner_token"},
    secret_validators={"runner_token": _runner_token},
    before_save=_check_approved,
    apply=_expire_clis,
    status=_status,
)

def _disabled_from_switches(old: Dict[str, Any]) -> Dict[str, Any]:
    return {"disabled_clis": [cli for cli in OLD_CLI_SWITCHES if old.get(cli) is False]}


def migrate_settings() -> None:
    """Gli interruttori `claude`, `agy` e `grok` salvati prima diventano `disabled_clis`, una volta sola."""
    rs.convert(EXECUTORS.id, OLD_CLI_SWITCHES, _disabled_from_switches)


SECTIONS = (EXECUTORS,)
