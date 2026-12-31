"""Quali strumenti un avviso può richiamare, ogni quanto, e dove vanno i suoi argomenti (WATCHES_DESIGN 4 e 5)."""
import hashlib
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

from app.agent.tool_schemas import jsonschema
from app.automations.watches.items import Reading
from app.connectors import guard as things_guard
from app.mcp import store as mcp_store
from app.security import flows, network, policy

REGISTRIES = ["mcp", "web", "things_read"]
SEARCH, PAGE, HOME = "web_search", "http_get", things_guard.READ
# Di questo codice solo questi: gli altri leggono dati dell'utente, che non sono una fonte di novità
_BUILTIN = frozenset({SEARCH, PAGE, HOME})
# Come i servizi chiamano l'ordine dal più recente
NEWEST = ("newest", "date")
# Di sola lettura, ma aspettano o preparano qualcosa
_NOT_A_SOURCE = frozenset({"wait_for_container", "generate_agy_prompt_tool", "generate_host_agy_prompt", "create_service_dry_run",
                           "show_ui", "inspect_image"})


@dataclass(frozen=True)
class Kind:
    """Minuti: il minimo tra due controlli, quanto se l'utente non lo dice, e tra un controllo e uno chiesto a mano."""
    least: int
    usual: int
    by_hand: int


KINDS: Dict[str, Kind] = {
    "home": Kind(5, 15, 1),
    "page": Kind(60, 360, 1),
    "service": Kind(60, 240, 1),
    "unofficial": Kind(180, 480, 15),
    "search": Kind(360, 1440, 15),
}


class SourceProblem(Exception):
    """Lo strumento non si può usare per un avviso. `gone`: adesso non c'è, ma può tornare (il server è spento)."""

    def __init__(self, reason: str, *, gone: bool = False):
        super().__init__(reason)
        self.reason, self.gone = reason, gone


def reads_only(tool: str) -> bool:
    """Di sola lettura davvero: `is_view_tool` da solo comprende scritture che non chiedono conferma."""
    if tool in _BUILTIN:
        return policy.is_view_tool(tool)
    if "__" not in tool or policy.is_shell_tool(tool) or policy.is_foreign_shell_name(tool):
        return False
    return (policy.normalize_tool_name(tool) not in _NOT_A_SOURCE and policy.is_view_tool(tool)
            and not policy.leaves_trace(tool))


def _catalog() -> Dict[str, Dict[str, Any]]:
    from app.registry.manager import get_registry_manager  # il registry importa gli avvisi

    return {t["name"]: t for t in get_registry_manager().get_tools_for_mode(REGISTRIES)}


def check(tool: str, args: Mapping[str, Any]) -> str:
    """Lo strumento c'è, legge soltanto e accetta questi argomenti. Restituisce l'impronta del server che lo offre: se
    cambia, dietro lo stesso nome c'è un altro servizio. Solleva `SourceProblem`."""
    catalog = _catalog()
    entry = catalog.get(tool)
    if entry is None:
        meant = [name for name in catalog if name.endswith(f"__{tool}")] if tool else []
        hint = f" Il nome completo è `{meant[0]}`." if len(meant) == 1 else ""
        raise SourceProblem(f"lo strumento `{tool}` non c'è.{hint}", gone=True)
    if policy.tool_setting(tool).risk == "blocked":
        raise SourceProblem("lo strumento è bloccato nelle impostazioni")
    if not reads_only(tool):
        raise SourceProblem("lo strumento non è tra quelli che leggono soltanto")
    declared = (entry.get("parameters") or {}).get("properties")
    if isinstance(declared, Mapping) and set(args) - set(declared):
        raise SourceProblem(f"lo strumento non ha l'argomento `{sorted(set(args) - set(declared))[0]}`")
    if not _accepts(entry.get("parameters"), args):
        raise SourceProblem("lo strumento non accetta questi argomenti")
    if tool == PAGE:
        if args.get("headers"):
            raise SourceProblem("una pagina con intestazioni proprie non si può tenere d'occhio")
        if not _host(args):
            raise SourceProblem("l'indirizzo della pagina non è valido")
    return _server(entry)


def newest_first(tool: str, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Gli argomenti con l'ordine dal più recente, se lo strumento lo ha: un elenco è corto, e una novità ordinata per prezzo
    o per pertinenza può restarne fuori."""
    properties = (_catalog().get(tool, {}).get("parameters") or {}).get("properties")
    choices = ((properties.get("sort") if isinstance(properties, Mapping) else None) or {}).get("enum") or []
    newest = next((c for c in NEWEST if c in choices), None)
    return {**args, "sort": newest} if newest else dict(args)


def _accepts(schema: Any, args: Mapping[str, Any]) -> bool:
    """Senza dire che cosa non va: l'errore di jsonschema cita gli argomenti."""
    if not isinstance(schema, Mapping):
        return True
    if jsonschema is None:
        return set(schema.get("required") or []) <= set(args)
    try:
        jsonschema.validate(instance=dict(args), schema=schema)
        return True
    except jsonschema.ValidationError:
        return False


def _server(entry: Mapping[str, Any]) -> str:
    server_id = entry.get("server")
    if not server_id:
        return "interno"
    server = mcp_store.get_server(server_id)
    return hashlib.sha256(f"{server_id}\0{server.url if server else ''}".encode()).hexdigest()[:16]


def _host(args: Mapping[str, Any]) -> str:
    try:
        parts = urlsplit(str(args.get("url") or ""))
        return (parts.hostname or "").lower() if parts.scheme in ("http", "https") else ""
    except ValueError:
        return ""


def network_capability(tool: str, args: Mapping[str, Any]) -> Optional[str]:
    """Il permesso di leggere quel sito, che la conferma dell'avviso ha mostrato. La rete locale resta chiusa lo stesso."""
    return network.capability_for(_host(args)) if tool == PAGE else None


def kind_of(tool: str, reading: Optional[Reading] = None) -> str:
    fixed = {SEARCH: "search", PAGE: "page", HOME: "home"}.get(tool)
    return fixed or ("unofficial" if reading is not None and reading.unofficial else "service")


def exit_needed(tool: str, args: Mapping[str, Any], tag: flows.Tag) -> Optional[str]:
    """La capability senza la quale questi dati non possono andare allo strumento; None se possono."""
    dest = flows.destination_for_tool(tool, args)
    return None if dest is None or flows.can_flow(tag, dest).allowed else flows.flow_capability(dest, tag)
