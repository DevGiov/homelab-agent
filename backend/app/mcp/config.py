"""La sezione `metamcp` delle impostazioni (docs/settings/RUNTIME_SETTINGS_DESIGN.md, 12): indirizzo e chiave del server
MCP predefinito.

- **La chiave è legata al suo indirizzo**, come quelle dei provider: con un indirizzo nuovo va scritta di nuovo, e quella
  del `.env` parte solo verso l'indirizzo del `.env`.
- **Cambiare indirizzo va confermato**, e riporta ai valori di un server nuovo ciò che era stato scelto per quello di
  prima: sensibilità dei dati, impostazioni dei tool e permessi.
- Se le impostazioni non si leggono valgono quelle del `.env`: è un collegamento, non un limite.

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.core import runtime_settings as rs
from app.core.config import Settings, settings
from app.mcp import store

logger = logging.getLogger("mcp_config")

SECTION_ID = "metamcp"
_API_KEY = re.compile(r"^[!-~]{1,4096}$")  # caratteri visibili ASCII: finisce in un'intestazione HTTP

CONFIRM_TEXT = ("Il server a questo indirizzo riceve gli argomenti delle chiamate ai tool e decide quali tool ha "
                "l'agente. La sensibilità dei dati e le impostazioni dei suoi tool tornano quelle di un server nuovo, e i "
                "permessi già dati ai tool MCP, anche degli altri server, vanno ridati.")


def _url(value: Any) -> str:
    return rs.http_url("url", value)


def _api_key(value: str) -> str:
    if not _API_KEY.match(value):
        raise rs.invalid("La chiave ammette solo caratteri visibili, senza spazi.")
    return value


def _env_url_value(raw: Any) -> str:
    return str(raw or "").strip()


def _norm(url: str) -> str:
    return url.strip().rstrip("/")


def _is_env_url(url: str) -> bool:
    return _norm(url) == _norm(settings.metamcp_url)


@dataclass(frozen=True)
class Connection:
    """Dove si collega il server predefinito. `key_withheld`: c'è la chiave del `.env`, ma l'indirizzo non è il suo."""
    url: str
    api_key: str = ""
    key_withheld: bool = False


def _connection(r: rs.Resolved) -> Connection:
    url = r.value("url")
    key, source = r.secrets["api_key"]
    if source == "env" and not _is_env_url(url):
        return Connection(url, key_withheld=True)
    return Connection(url, key)


def connection() -> Connection:
    try:
        return _connection(rs.snapshot(SECTION_ID))
    except Exception as e:
        logger.warning(f"Impostazioni '{SECTION_ID}' non lette, vale il .env: {type(e).__name__}")
        return Connection(settings.metamcp_url.strip(), settings.metamcp_api_key.strip())


# --- Chiave, conferma, revoca ---------------------------------------------------------------------

def _moved(before: rs.Resolved, after: rs.Resolved) -> bool:
    """Il server predefinito diventa un altro. Restare senza indirizzo non lo è: nessuno riceve niente."""
    new = _norm(after.value("url"))
    return bool(new) and new != _norm(before.value("url"))


def _key_problem(before: rs.Resolved, after: rs.Resolved, given: frozenset) -> Optional[str]:
    """Perché la chiave va scritta di nuovo: quella che partirebbe è stata inserita per un altro indirizzo."""
    url = after.value("url")
    source = after.secrets["api_key"][1]
    if not url or source is None or "api_key" in given:
        return None
    if source == "env":
        if _is_env_url(url):
            return None
        return ("La chiave del .env vale solo per l'indirizzo del .env: per un altro indirizzo scrivi la chiave di "
                "quel server.")
    if not _moved(before, after):
        return None
    return ("Con un indirizzo nuovo la chiave va scritta di nuovo: quella salvata è legata all'indirizzo per cui è "
            "stata inserita. Scrivila o toglila.")


def _confirm(before: rs.Resolved, after: rs.Resolved) -> Optional[str]:
    return CONFIRM_TEXT if _moved(before, after) else None


def _forget_choices(before: rs.Resolved, after: rs.Resolved) -> None:
    """Prima di passare a un altro server: ciò che era stato scelto per quello di prima non vale per il nuovo. I permessi
    sono salvati senza il prefisso del server, quindi si tolgono quelli di ogni tool MCP."""
    if not _moved(before, after):
        return
    from app.security import flows, permissions
    others = [server.id for server in store.list_servers()]
    flow_rows = flows.forget_mcp_flow_settings(others)
    tool_rows = store.forget_tool_settings(others)
    grants = permissions.revoke_all_except(flows.internal_tools())
    logger.info(f"Server predefinito cambiato: tolte {flow_rows} classificazioni, {tool_rows} impostazioni dei tool "
                f"e {grants} permessi")


# --- Applicazione, stato, prova -------------------------------------------------------------------

def _apply() -> None:
    from app.mcp.hub import get_mcp_hub
    get_mcp_hub().invalidate(store.BUILTIN_SERVER_ID)


def _status(r: rs.Resolved) -> Dict[str, Any]:
    conn = _connection(r)
    out = {"ok": None, "tool_count": 0, "error": None, "key_withheld": conn.key_withheld and bool(conn.url)}
    if conn.url:
        from app.mcp.hub import get_mcp_hub
        hub = get_mcp_hub()
        hub.refresh()
        state = hub.status().get(store.BUILTIN_SERVER_ID)
        if state:
            out.update(ok=state.ok, tool_count=state.tool_count, error=state.error)
    return out


def draft_problem(before: rs.Resolved, after: rs.Resolved, given: frozenset) -> Optional[str]:
    """Perché una bozza non si prova: nessuna richiesta parte."""
    if not after.value("url"):
        return "Nessun indirizzo: scrivilo qui o in METAMCP_URL."
    problem = _key_problem(before, after, given)
    if problem:
        return problem
    if after.secrets_unreadable and after.secrets["api_key"] == ("", "ui"):
        return "La chiave salvata non si legge (API_SECRET_KEY cambiata?): scrivila di nuovo."
    return None


def probe(draft: rs.Resolved) -> Dict[str, Any]:
    """Prova usa e getta: solo `{ok, tools, error}` (l'errore è già senza la chiave, vedi app.mcp.client)."""
    from app.mcp.hub import get_mcp_hub
    conn = _connection(draft)
    result = get_mcp_hub().test(store.MCPServer(id="test", name="test", url=conn.url, token=conn.api_key))
    return {"ok": result["ok"], "tools": result.get("tool_count"), "error": result.get("error")}


METAMCP = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("url", _url, attr="metamcp_url", from_env=_env_url_value,
                     default=Settings.model_fields["metamcp_url"].default),),
    secrets={"api_key": "metamcp_api_key"},
    secret_validators={"api_key": _api_key},
    require_secret=_key_problem,
    confirm=_confirm,
    before_save=_forget_choices,
    apply=_apply,
    status=_status,
)

SECTIONS = (METAMCP,)
