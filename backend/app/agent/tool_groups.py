"""I tool di un turno scelti dal modello: meno contesto a ogni passo (W14).

Il primo passo di un turno costava ~9K token di prompt, di cui la metà erano le definizioni dei 29 tool. Ogni tool
appartiene a un **gruppo**: un registry (`web`, `code`, `memory`, `vision`, `email`, `automations`, `calendar`,
`executors`, `projects`, `tasks`, `things`, `notes`, `trips`, `watches`) oppure, per i tool MCP, un server (`mcp:<server>`, dal prefisso `<server>__` del nome). La
descrizione di un gruppo è una riga, con i nomi dei suoi tool, costruita dal catalogo.

**Chi sceglie.** Il router, nella chiamata che fa già a ogni turno, restituisce i nomi dei gruppi utili alla richiesta
(`RouteDecision.tool_groups`); nessuna lista di parole chiave. `narrowed_names` ne fa l'elenco dei tool da inviare:

- i tool dei gruppi scelti (con il server MCP di Home Assistant anche `things`: quel server mostra solo una parte della casa;
  con quello delle mappe, o dopo un viaggio calcolato da poco, anche `trips`: «mettilo in calendario» nomina il calendario);
- il nucleo (`CORE_TOOLS`): la lettura della memoria e la scrittura di un appunto, sempre disponibili (senza `note_add` una
  richiesta di annotare diventa una ricerca in memoria, e l'appunto va perso);
- i tool usati nei passi recenti del thread (`recent_tools`) e quelli nominati nella richiesta (confronto esatto di
  identificatori, non di significato);
- i tool che non appartengono a nessun gruppo (un registry sconosciuto non si nasconde mai).

Senza risposta del router (chiamata fallita, scorciatoia, campo mancante o senza nomi validi) la scelta è `None`: tutti
i tool, come prima. Una lista vuota è una risposta valida ("nessun gruppo"): restano il nucleo e i tool recenti.

**Ampliare.** Con l'elenco ridotto il modello riceve in coda un tool in più, `request_more_tools`: se lo chiama, da lì
il turno invia tutti i tool (`AgentLoop._widen_tools`). Un tool che esiste ma non gli è stato inviato il passo lo esegue
senza ampliare: i tool stanno nel prompt di sistema e cambiarli fa rileggere al server tutto il prompt. Dentro il turno
l'elenco non cambia tra un passo e l'altro, salvo `request_more_tools`: il prefisso del prompt resta identico e la cache
del server lo riusa.
"""
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Collection, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.users import roles as user_roles

logger = logging.getLogger("tool_groups")

# Sempre inviati (descrizioni brevi): la lettura della memoria, perché la richiesta può dipendere da ciò che l'utente ha
# detto prima, e l'appunto, che l'utente chiede in qualsiasi discorso
CORE_TOOLS = ("recall_memory", "search_conversations", "knowledge_search", "note_add")
# Il tool che il modello chiama quando quelli ricevuti non bastano: c'è solo con l'elenco ridotto
REQUEST_MORE_TOOLS = "request_more_tools"
REQUEST_MORE_TOOLS_DEFINITION: Dict[str, Any] = {"type": "function", "function": {
    "name": REQUEST_MORE_TOOLS,
    "description": "Call this when none of your tools can do what the request needs: every other tool of the "
                   "assistant is added to your tool list from the next step on.",
    "parameters": {"type": "object", "properties": {}},
}}

MCP_PREFIX = "mcp:"
CATALOG_TTL_SECONDS = 180
MAX_TOOL_NAMES_LISTED = 6

TASKS_GROUP = "tasks"
# Registry -> cosa fa, in una riga. Un registry nuovo senza riga ha una descrizione fatta dei nomi dei suoi tool
REGISTRY_DESCRIPTIONS: Dict[str, str] = {
    "web": "search the web and fetch web pages",
    "code": "run Python code in a sandbox (calculations, data transformation)",
    "memory": "search long-term memory, past conversations and the knowledge base; propose procedures",
    "vision": "look at an image",
    "email": "read unread email, create drafts, save briefings",
    "automations": "create, inspect, update and run recurring automations: fixed times, several steps",
    "calendar": "calendar events, calendars and reminders at a day or time: list, create, update, delete, check availability",
    "executors": "hand a coding task to an external executor",
    "projects": "the user's projects: list, read and write files, phases and plans",
    "things": "real-world things the user connected (house, devices, sensors, doorbell, phone, systems): the complete list, their state and its history (consumption, room temperatures over past days), actions on them. Not the weather or forecasts of the world outside",
    "notes": "the user's notes: write down what they want to keep or remember to do, with no day or time; list them",
    "trips": "a trip already computed with the maps: put it in the calendar, send it to the user's phone (Telegram)",
    "watches": "alerts: keep an eye on something and tell the user when it appears or changes («avvisami se», «dimmi quando esce», "
               "«fammi sapere se scende sotto»); list the alerts, stop one. For a new alert choose also the group that can look the "
               "thing up now (a search, a server, the web, things)",
    "ui": "draw on the user's screen data to look at (consumption, weather, state), a short comparison or options to tap",
    TASKS_GROUP: "the assistant's own background jobs, in any conversation: how far along they are, results, add a note, stop",
}
# Due registry che per il modello sono lo stesso gruppo (il primo è la parte di sola lettura del secondo)
THINGS_GROUP = "things"
TRIPS_GROUP = "trips"
REGISTRY_GROUP = {"projects_read": "projects", "tasks_read": TASKS_GROUP, "things_read": THINGS_GROUP}


@dataclass(frozen=True)
class ToolGroup:
    name: str
    description: str
    tools: Tuple[str, ...]

    def line(self) -> str:
        shown = ", ".join(self.tools[:MAX_TOOL_NAMES_LISTED])
        more = len(self.tools) - MAX_TOOL_NAMES_LISTED
        return f"- {self.name}: {self.description} ({shown}{f', +{more} more' if more > 0 else ''})"


def group_of(registry: str, tool_name: str) -> str:
    """Il gruppo di un tool: il registry, o il server per un tool MCP (prefisso `<server>__` del nome)."""
    if registry == "mcp":
        server = tool_name.split("__", 1)[0] if "__" in tool_name else ""
        return f"{MCP_PREFIX}{server}" if server else "mcp"
    return REGISTRY_GROUP.get(registry, registry)


def _group_of_mcp_tool(tool: Dict[str, Any]) -> str:
    name = str(tool.get("name") or "")
    if "__" in name:
        return group_of("mcp", name)
    server = str(tool.get("server") or "")
    return f"{MCP_PREFIX}{server}" if server else "mcp"


def tool_to_group(manager: Any, allowed_registries: Iterable[str]) -> Dict[str, str]:
    """Nome del tool -> gruppo, per i registry consentiti."""
    mapping: Dict[str, str] = {}
    for registry, tools in manager.get_tools_by_registry(list(allowed_registries)).items():
        for tool in tools:
            name = str(tool.get("name") or "")
            if name:
                mapping[name] = _group_of_mcp_tool(tool) if registry == "mcp" else group_of(registry, name)
    return mapping


def build_groups(manager: Any, allowed_registries: Iterable[str]) -> List[ToolGroup]:
    """I gruppi del catalogo, in ordine stabile (la descrizione che li elenca al router deve restare uguale tra un turno e
    l'altro, per la cache del suo prefisso)."""
    members: Dict[str, List[str]] = {}
    for name, group in tool_to_group(manager, allowed_registries).items():
        members.setdefault(group, []).append(name)
    groups = []
    for group in sorted(members):
        names = tuple(sorted(members[group]))
        if group.startswith(MCP_PREFIX):
            description = f"tools of the MCP server '{group[len(MCP_PREFIX):]}'"
        else:
            description = REGISTRY_DESCRIPTIONS.get(group) or "tools of this registry"
        groups.append(ToolGroup(group, description, names))
    return groups


# Il catalogo dei gruppi che il router vede: i server MCP si interrogano di rado (stessa cache del riassunto delle capacità)
_catalog_cache: Dict[str, Any] = {"groups": [], "timestamp": 0.0}


def router_groups(force_refresh: bool = False) -> List[ToolGroup]:
    """I gruppi di tutte le modalità con i tool (il router sceglie prima della modalità: il loop poi li interseca con
    quelli consentiti). Lista vuota se il catalogo non si legge: il router non chiede i gruppi."""
    now = time.time()
    if not force_refresh and _catalog_cache["groups"] and now - _catalog_cache["timestamp"] < CATALOG_TTL_SECONDS:
        return _catalog_cache["groups"]
    try:
        from app.agent.mode_policy import DEFAULT_MODE_POLICIES
        from app.registry.manager import get_registry_manager

        registries = sorted({r for policy in DEFAULT_MODE_POLICIES.values() for r in policy.allowed_registries})
        groups = build_groups(get_registry_manager(), registries)
    except Exception as e:
        logger.warning(f"Gruppi di tool non letti (il router non li sceglie): {e}")
        return []
    _catalog_cache.update(groups=groups, timestamp=now)
    return groups


def same_service_group(name: str) -> bool:
    """Il gruppo è il server MCP di un servizio che è anche un connettore (Home Assistant)."""
    from app.connectors import registry

    return name.startswith(MCP_PREFIX) and any(g.name == name and any(map(registry.same_service, g.tools)) for g in router_groups())


def valid_groups(value: Any, known: Collection[str]) -> Optional[List[str]]:
    """I gruppi dichiarati dal router: i nomi che esistono, senza doppioni. None se non è una lista di stringhe o se,
    non vuota, non ne nomina nessuno valido (nessuna decisione: tutti i tool). `[]` è una scelta."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    by_lower = {k.lower(): k for k in known}
    chosen = []
    for item in value:
        name = by_lower.get(item.strip().lower())
        if name and name not in chosen:
            chosen.append(name)
    return chosen if chosen or not value else None


def _named_in(task: str, names: Iterable[str]) -> Set[str]:
    """I tool il cui nome (anche senza il prefisso del server) compare nella richiesta come identificatore intero."""
    found: Set[str] = set()
    for name in names:
        candidates = {name, name.split("__", 1)[-1]}
        if any(re.search(rf"(?<!\w){re.escape(c)}(?!\w)", task, re.IGNORECASE) for c in candidates if c):
            found.add(name)
    return found


def _shows_part_of_the_things(mapping: Dict[str, str], wanted: Collection[str]) -> bool:
    """Tra i gruppi scelti c'è il server MCP di un servizio che è anche un connettore (Home Assistant): espone solo ciò che si
    può fare senza conferma, e da solo fa rispondere «non esiste» di ciò che sta nella tabella dell'utente."""
    from app.connectors import registry

    return any(group.startswith(MCP_PREFIX) and group in wanted and registry.same_service(name) for name, group in mapping.items())


def narrowed_names(available: Sequence[Dict[str, Any]], groups: Optional[Sequence[str]], *, manager: Any,
                   allowed_registries: Iterable[str], recent_tools: Collection[str] = (), task: str = "") -> Optional[List[str]]:
    """I nomi dei tool da inviare al primo passo (nell'ordine del catalogo), o None per inviarli tutti.
    `groups`: la scelta del router (None = nessuna decisione)."""
    if groups is None or user_roles.current() is not None:  # un ruolo ha già solo i suoi, e il router non conosce i gruppi
        return None
    names = [str(t.get("name") or "") for t in available]
    try:
        mapping = tool_to_group(manager, allowed_registries)
    except Exception as e:
        logger.warning(f"Gruppi dei tool non letti ({type(e).__name__}: {e}): tutti i tool")
        return None
    wanted = set(groups)
    if _shows_part_of_the_things(mapping, wanted):
        wanted.add(THINGS_GROUP)
    if any("__trip_" in n or mapping.get(n) == TRIPS_GROUP for n in recent_tools) or any(
            "__trip_" in n and group in wanted for n, group in mapping.items()):
        wanted.add(TRIPS_GROUP)
    keep = {n for n in names if mapping.get(n) is None or mapping[n] in wanted}
    keep |= {n for n in CORE_TOOLS if n in names}
    keep |= {n for n in recent_tools if n in names}
    keep |= _named_in(task, names)
    if len(keep) >= len(names):
        return None
    return [n for n in names if n in keep]
