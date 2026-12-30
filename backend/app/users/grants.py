"""Che cosa si può mettere in un ruolo (U4_ROLES_CONTRACT, 2). Lo decide la natura dello strumento, dalle classi della modalità
auto, al salvataggio e di nuovo a ogni esecuzione: uno strumento che cambia natura segue quella di adesso."""
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

from app.security import auto_review, flows, policy
from app.security.flows import Label
from app.users.roles import ASK, FREE, Role

WEB_SEARCH = "web_search"
_NEVER = frozenset({"host", "infra_change", "shell_read", "shell_write", "external_agent", "automation_change"})
# Per nome, anche dietro un altro prefisso o con un'annotazione del server: fermare o cancellare l'infrastruttura, leggere un
# indirizzo qualunque (anche della rete di casa), eseguire codice
_NEVER_NAMES = frozenset({"stop_container", "rollback_lxc_snapshot", "release_ip", "delete_pihole_dns_record", "delete_npm_proxy_host",
                          "http_get", "inspect_image", "python_interpreter"})
_LIGHT = frozenset({"light_write", "thing_action"})


class Nature(NamedTuple):
    kind: str  # read | write
    access: Tuple[str, ...]


def nature(tool_name: str) -> Optional[Nature]:
    """None: non si dà a nessuno. Solo la ricerca web e gli strumenti dei server MCP: ogni altro strumento di questo codice
    legge o cambia ciò che è dell'amministratore. Una lettura non si chiede: l'utente non ne vedrebbe il risultato."""
    if tool_name == WEB_SEARCH:
        return Nature("read", (FREE,))
    server, _, rest = (tool_name or "").partition("__")
    if not server or not rest or policy.is_shell_tool(tool_name) or policy.is_foreign_shell_name(tool_name):
        return None
    short = rest.rpartition("__")[2]
    named = auto_review.TOOL_CLASSES.get(short) or auto_review.CATEGORY_CLASSES.get(policy.TOOL_CATEGORIES.get(short, ""))
    action, risk = auto_review.tool_class(tool_name), policy.tool_setting(tool_name).risk
    if short in _NEVER_NAMES or named in _NEVER or action in _NEVER or risk == "blocked":
        return None
    builtin = policy.builtin_tool_name(tool_name) is not None
    # Di un altro server conta ciò che dichiara o ciò che ha scelto l'amministratore, non un nome uguale a uno dei nostri
    if policy.is_view_tool(tool_name) if builtin else risk == "view" or (risk == "auto" and policy.declared_read_only(tool_name)):
        return Nature("read", (FREE,))
    # Un server può dichiarare distruttiva anche una luce: se l'amministratore l'ha messa a «Libero» per sé, la può dare
    # libera. Non vale per l'infrastruttura
    if action in _LIGHT or (risk == "free" and not builtin):
        return Nature("write", (FREE, ASK))
    return Nature("write", (ASK,))


def access(role: Role, tool_name: str) -> Optional[str]:
    """`free`, `ask` o None, adesso. Ciò che non può più partire da solo si chiede; il resto non c'è."""
    given = (role.tools or {}).get(tool_name)
    allowed = nature(tool_name) if given else None
    if allowed is None:
        return None
    return given if given in allowed.access else ASK if ASK in allowed.access else None


def refused(tools: Mapping[str, str], before: Mapping[str, str]) -> Optional[str]:
    """Il primo strumento che non si può dare così, o None. Uno che il ruolo aveva già e il cui server ora è spento resta:
    la sua natura si controlla quando si usa."""
    known = {t["name"] for t in _offered()}
    for name, given in tools.items():
        allowed = nature(name) if name in known else None
        if given not in allowed.access if allowed else name in known or before.get(name) != given:
            return name
    return None


def _offered() -> List[Dict[str, Any]]:
    from app.registry.manager import get_registry_manager
    found = get_registry_manager().get_tools_by_registry(["web", "mcp"])
    return [t for t in found.get("web", []) if t["name"] == WEB_SEARCH] + [t for t in found.get("mcp", []) if "__" in t["name"]]


def title(tool_name: str) -> str:
    """Il nome per chi legge."""
    if tool_name == WEB_SEARCH:
        return "Cerca sul web"
    return (tool_name.rpartition("__")[2] or tool_name).replace("_", " ").strip()


def catalog() -> List[Dict[str, Any]]:
    result = []
    for tool in _offered():
        name = tool["name"]
        kind = nature(name)
        if kind is None:
            continue
        reads, dest = flows.result_tag(name), flows.destination_for_tool(name, {})
        result.append({
            "name": name, "title": title(name), "description": str(tool.get("description") or "")[:300],
            "server": name.partition("__")[0] if "__" in name else None, "kind": kind.kind, "access": list(kind.access),
            "private": name != WEB_SEARCH and FREE in kind.access and reads.label > Label.PUBLIC,
            # Ciò che dà non lo può ricevere indietro: dopo la prima lettura, nella stessa conversazione, si ferma
            "one_way": name != WEB_SEARCH and dest is not None and not flows.can_flow(reads, dest).allowed})
    return result
