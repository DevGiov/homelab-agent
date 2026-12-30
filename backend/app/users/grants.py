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


def text_args(tool: Mapping[str, Any]) -> List[str]:
    """Gli argomenti di testo che lo strumento dichiara: solo questi si possono legare al nome di chi chiede."""
    declared = {} if tool["name"] == WEB_SEARCH else (tool.get("parameters") or {}).get("properties") or {}
    return sorted(k for k, v in declared.items() if isinstance(v, Mapping) and v.get("type") == "string" and "enum" not in v)


def bad_fixed(fixed: Mapping[str, str], tools: Mapping[str, str], before: Mapping[str, str]) -> Optional[str]:
    """Il primo strumento il cui argomento non si può legare così, o None. Di un server spento resta ciò che c'era."""
    known = {t["name"]: text_args(t) for t in _offered()}
    return next((name for name, arg in fixed.items()
                 if name not in tools or (arg not in known[name] if name in known else before.get(name) != arg)), None)


class NotOwn(Exception):
    """La chiamata nomina l'argomento che vale solo per chi chiede, o uno che lo strumento non dichiara."""


def own_args(role: Role, tool: Optional[Mapping[str, Any]], args: Mapping[str, Any]) -> Dict[str, Any]:
    """Gli argomenti con il nome di chi chiede al suo posto. Il modello non lo indica mai, nemmeno giusto: se lo fa crede di
    poter scegliere."""
    arg = role.fixed.get(tool["name"]) if tool else None
    if arg is None:
        return dict(args)
    declared = (tool.get("parameters") or {}).get("properties") or {}
    # Solo argomenti dichiarati: uno scritto in un altro modo il server del gioco potrebbe leggerlo lo stesso
    if not role.own_name or arg not in text_args(tool) or set(args) - (set(declared) - {arg}):
        raise NotOwn
    return {**args, arg: role.own_name}


def is_own(role: Role, tool_name: str, args: Mapping[str, Any]) -> bool:
    """Una richiesta di prima vale ancora: il nome che porta è quello di chi l'ha fatta, adesso."""
    arg = role.fixed.get(tool_name)
    return arg is None or (role.own_name is not None and args.get(arg) == role.own_name)


def without_own(role: Role, tool: Dict[str, Any]) -> Dict[str, Any]:
    """Lo strumento come lo vede il modello: senza l'argomento che mette il server."""
    arg = role.fixed.get(tool["name"])
    if arg is None:
        return tool
    parameters = dict(tool.get("parameters") or {})
    parameters["properties"] = {k: v for k, v in (parameters.get("properties") or {}).items() if k != arg}
    if "required" in parameters:
        parameters["required"] = [k for k in parameters["required"] if k != arg]
    return {**tool, "parameters": parameters,
            "description": f"{tool.get('description') or ''}\nIt always acts on {role.own_name}, the person you are talking to, "
                           f"and on nobody else: say {role.own_name} if you name who gets it. If they ask for somebody else, do not call it: "
                           "tell them you can do it only for them.".strip()}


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
            "text_args": text_args(tool),
            "private": name != WEB_SEARCH and FREE in kind.access and reads.label > Label.PUBLIC,
            # Ciò che dà non lo può ricevere indietro: dopo la prima lettura, nella stessa conversazione, si ferma
            "one_way": name != WEB_SEARCH and dest is not None and not flows.can_flow(reads, dest).allowed})
    return result
