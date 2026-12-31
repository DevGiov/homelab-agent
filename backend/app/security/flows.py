"""Sensibilità dei dati: etichette, destinazioni e il controllo `can_flow`.

Design: docs/sensitivity/SENSITIVITY_DESIGN.md. In breve:

- ogni dato che entra nel contesto di un modello ha un'etichetta (`Label`) e un attributo di fiducia; insieme, e con
  i motivi, formano un `Tag`. I tag si combinano con `join`: vince l'etichetta più alta;
- ciò che una chiamata a un modello scrive (risposta, argomenti di un tool, query) ha il tag del suo prompt;
- ogni destinazione fuori dal processo ha un livello ammesso (`Destination.clearance`): `can_flow` dice se un tag
  può andarci. È codice ordinario, fuori dal modello.

Le etichette delle sorgenti e i livelli delle destinazioni stanno qui, in un posto solo. Un tool del catalogo senza
regola esplicita è trattato come un server MCP non classificato: risultati `private`, argomenti ammessi solo se
`public` (decisione 5 del design: parte dal più stretto, lo classifica chi lo aggiunge).
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import sqlite3
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger("flows")

MAX_REASONS = 12
# Ricordi di cui un tag tiene il riferimento (design 9.8); oltre, la regola dei ricordi che non escono non si applica
MAX_MEMORY_REFS = 64


class Label(IntEnum):
    PUBLIC = 0     # potrebbe stare online
    INTERNAL = 1   # mio, ma può andare a un provider che ho scelto
    PRIVATE = 2    # solo modelli locali
    SECRET = 3     # nessun modello

    @property
    def key(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, value: Any, default: Optional["Label"] = None) -> "Label":
        """Da nome ('private'), numero o Label. Un valore non riconosciuto dà `default`, o ValueError senza default."""
        if isinstance(value, Label):
            return value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3:
            return cls(value)
        if isinstance(value, str) and value.strip().upper() in cls.__members__:
            return cls[value.strip().upper()]
        if default is not None:
            return default
        raise ValueError(f"Etichetta di sensibilità non valida: {value!r} (public, internal, private, secret)")


# Etichette che l'utente può scegliere per una conversazione o per un documento: `secret` no, lo decide il codice
USER_LEVELS = ("public", "internal", "private")


@dataclass(frozen=True)
class Tag:
    """`label`, `untrusted` e `reasons` sono l'etichetta. `without_memory` e `memory` servono solo alla regola dei
    ricordi che non escono (design 9.8): l'etichetta che resterebbe senza le parti di memoria richiamata (None: la
    stessa di `label`) e i riferimenti ai testi di quelle parti (`recalled_texts`). Un tag costruito a mano, o copiato
    senza questi campi, ha la sola `label`: è il caso prudente, la regola non si applica."""
    label: Label = Label.PUBLIC
    untrusted: bool = False
    reasons: Tuple[str, ...] = ()
    without_memory: Optional[Label] = None
    memory: Tuple[str, ...] = ()

    def raised(self, label: Label, reason: str, untrusted: bool = False) -> "Tag":
        return join(self, Tag(label, untrusted, (reason,)))

    @property
    def label_without_memory(self) -> Label:
        return self.label if self.without_memory is None else self.without_memory

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"label": self.label.key, "untrusted": self.untrusted, "reasons": list(self.reasons)}
        if self.without_memory is not None:
            data["without_memory"] = self.without_memory.key
            data["memory"] = list(self.memory)
        return data

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "Tag":
        if not data:
            return PUBLIC_TAG
        if isinstance(data, Tag):
            return data
        label = Label.parse(data.get("label"), Label.PUBLIC)
        without_memory: Optional[Label] = None
        memory: Tuple[str, ...] = ()
        raw = data.get("without_memory")
        refs = data.get("memory")
        # Senza riferimenti ai testi, o con un valore non riconosciuto, la parte senza memoria vale quanto l'etichetta
        if raw is not None and isinstance(refs, (list, tuple)) and refs:
            parsed = Label.parse(raw, label)
            if parsed < label:
                without_memory, memory = parsed, tuple(str(r) for r in refs)
        return cls(label, bool(data.get("untrusted")), tuple(str(r) for r in (data.get("reasons") or ())),
                   without_memory, memory)


PUBLIC_TAG = Tag()
# Motivo del tag di un messaggio inoltrato in un canale: l'ha scritto qualcun altro (app.channels.hub)
FORWARDED_REASON = "messaggio inoltrato"


def is_forwarded(tag: Optional[Any]) -> bool:
    """Il tag (o il suo dict) viene da un messaggio inoltrato: testo di terzi, non dell'utente."""
    if not tag:
        return False
    tag = tag if isinstance(tag, Tag) else Tag.from_dict(tag)
    return f"untrusted:{FORWARDED_REASON}" in tag.reasons
# Chiamate che leggono conversazioni e memoria per mantenerla (consolidamento, entità, deduplica): private
MEMORY_MAINTENANCE_TAG = Tag(Label.PRIVATE, False, ("memoria:manutenzione",))


def join(*tags: Optional[Tag]) -> Tag:
    """Etichetta più alta, non attendibile se lo è una parte, motivi dell'etichetta risultante (in ordine, senza doppioni).

    La parte senza memoria (`without_memory`) è la più alta tra quelle delle parti, e i riferimenti ai ricordi sono
    l'unione: così resta esatta dopo ogni unione, e un tag che non ne sa nulla conta con la sua etichetta intera.

    Accetta anche i dict di `Tag.to_dict` (stato del grafo e checkpoint sono JSON)."""
    parts = [t if isinstance(t, Tag) else Tag.from_dict(t) for t in tags if t]
    if not parts:
        return PUBLIC_TAG
    label = max(t.label for t in parts)
    reasons: List[str] = []
    for t in parts:
        # Contano i motivi di chi porta l'etichetta finale, e quelli della non attendibilità
        for r in t.reasons:
            if r not in reasons and (t.label == label or r.startswith("untrusted:")):
                reasons.append(r)
    without_memory: Optional[Label] = max(t.label_without_memory for t in parts)
    memory: List[str] = []
    for t in parts:
        memory.extend(r for r in t.memory if r not in memory)
    if without_memory >= label or not memory or len(memory) > MAX_MEMORY_REFS:
        # Nessuna parte di memoria fa la differenza, o troppe da verificare: vale l'etichetta intera
        without_memory, memory = None, []
    return Tag(label, any(t.untrusted for t in parts), tuple(reasons[:MAX_REASONS]), without_memory, tuple(memory))


def tag_of(label: Any, reason: str, untrusted: bool = False) -> Tag:
    return Tag(Label.parse(label, Label.PRIVATE), untrusted, (reason,) + ((f"untrusted:{reason}",) if untrusted else ()))


# --- Destinazioni ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Destination:
    id: str          # "provider:llamacpp", "search:web", "http:example.org", "mcp:proxmox-mcp", "sandbox:code", "executor:claude"
    kind: str        # model | search | http | mcp | sandbox | channel | executor | projects
    clearance: Label  # l'etichetta più alta che può ricevere


@dataclass(frozen=True)
class Decision:
    allowed: bool
    tag: Tag
    destination: Destination
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"allowed": self.allowed, "destination": self.destination.id, "clearance": self.destination.clearance.key,
                "label": self.tag.label.key, "reason": self.reason}


class FlowDenied(RuntimeError):
    def __init__(self, decision: Decision):
        super().__init__(decision.reason)
        self.decision = decision


def can_flow(tag: Tag, dest: Destination) -> Decision:
    """Pura e senza effetti. Un segreto non va da nessuna parte, il resto fino al livello ammesso."""
    if tag.label == Label.SECRET:
        return Decision(False, tag, dest, f"Contiene un segreto: non può andare a {dest.id}.")
    if tag.label <= dest.clearance:
        return Decision(True, tag, dest)
    why = ", ".join(r for r in tag.reasons if not r.startswith("untrusted:")) or "contenuto della conversazione"
    return Decision(False, tag, dest,
                    f"Dati {tag.label.key} ({why}) verso {dest.id}, che ammette al massimo {dest.clearance.key}.")


def provider_destination(provider_name: str) -> Destination:
    """Il livello ammesso di un provider viene da un'impostazione esplicita, non dall'indirizzo: un indirizzo di rete
    locale può essere un proxy verso un servizio cloud. È il livello effettivo calcolato dalla configurazione del
    provider (app.llm.provider_config: vale per l'indirizzo per cui è stato concesso); un provider sconosciuto vale
    `public`."""
    from app.llm.providers import provider_clearance
    return Destination(f"provider:{provider_name}", "model", provider_clearance(provider_name))


def channel_destination(channel_id: str, clearance: Label) -> Destination:
    """Un canale di messaggistica è una destinazione: ogni messaggio che gli si manda è un'uscita di dati. Il livello
    ammesso senza chiedere lo dichiara il canale nelle sue capacità (app.channels.base.Capabilities)."""
    return Destination(f"channel:{channel_id}", "channel", Label.parse(clearance))


# Il livello ammesso verso un esecutore esterno (Claude Code, agy, Grok): decisione 4 di T5_DESIGN
EXECUTOR_CLEARANCE = Label.INTERNAL


def executor_destination(cli: str) -> Destination:
    """Un esecutore esterno è una destinazione: il brief che gli si manda è un'uscita di dati (T5A_CONTRACT, punto 4). Uno
    che il runner dichiara `local` (il modello è in casa, T7_1_CONTRACT 3.2) può ricevere dati privati."""
    from app.executors import clis  # l'elenco sta nel database: import al momento dell'uso

    clearance = Label.PRIVATE if clis.is_local(cli) else EXECUTOR_CLEARANCE
    return Destination(f"executor:{cli}", "executor", clearance)


# Il livello ammesso verso la cartella dei progetti (il repository dei progetti del runner, con push): come `executor:*`
# (T4A_CONTRACT, punto 3). Leggerne i file dà dati `internal` non attendibili, perché li possono aver scritti gli agenti esterni
PROJECTS_CLEARANCE = Label.INTERNAL


def projects_destination() -> Destination:
    """Scrivere un file di un progetto, o crearne uno, è un'uscita di dati: finisce in un commit con push."""
    return Destination("projects:files", "projects", PROJECTS_CLEARANCE)


def phone_destination() -> Destination:
    """La chat di Telegram dell'utente, con il livello del canale; il più stretto se il canale non c'è."""
    from app.channels.hub import get_hub  # il hub importa questo modulo

    channel = get_hub().get("telegram")
    return channel.destination() if channel else channel_destination("telegram", Label.PUBLIC)


SEARCH_DESTINATION = Destination("search:web", "search", Label.PUBLIC)
SANDBOX_DESTINATION = Destination("sandbox:code", "sandbox", Label.PRIVATE)  # microVM Firecracker: rete da verificare


# --- Regole dei tool -------------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolFlow:
    """Come un tool tratta i dati: etichetta dei risultati, se sono non attendibili, dove vanno gli argomenti.

    `exit`: None se gli argomenti restano nel processo (memoria, database locali), altrimenti il tipo di destinazione;
    "url" la ricava dall'host dell'argomento `url`/`image_path_or_url`/`feed_url`, "executor" dall'argomento `cli`,
    "projects" è sempre la cartella dei progetti, "phone" la chat di Telegram dell'utente, "watched" lo strumento che un avviso
    richiamerà. `sends`: ciò che esce lo mette il
    server e non sta negli argomenti; la sua etichetta si unisce a quella della chiamata."""
    result: Label
    untrusted: bool = False
    exit: Optional[str] = None
    note: str = ""
    sends: Optional[Tag] = None


_TOOL_FLOWS: Dict[str, ToolFlow] = {
    # Rete
    "web_search": ToolFlow(Label.PUBLIC, True, "search"),
    "http_get": ToolFlow(Label.PUBLIC, True, "url"),
    "inspect_image": ToolFlow(Label.PUBLIC, True, "url", "un'immagine locale non esce: solo un URL è un'uscita"),
    "calendar_import_feed": ToolFlow(Label.PRIVATE, True, "url"),
    # Memoria e conoscenza
    "recall_memory": ToolFlow(Label.PRIVATE),
    "search_conversations": ToolFlow(Label.PRIVATE),
    "propose_procedure": ToolFlow(Label.INTERNAL),
    # Appunti: l'etichetta vera è quella degli appunti letti
    "note_add": ToolFlow(Label.PUBLIC),
    "note_list": ToolFlow(Label.PRIVATE),
    "knowledge_search": ToolFlow(Label.INTERNAL, note="l'etichetta vera è quella dei documenti trovati"),
    # Posta e calendario: privati; ciò che arriva da altri non è attendibile
    "email_fetch_unread": ToolFlow(Label.PRIVATE, True),
    "email_read": ToolFlow(Label.PRIVATE, True),
    "email_create_draft": ToolFlow(Label.PRIVATE),
    "save_briefing_artifact": ToolFlow(Label.PUBLIC),
    "calendar_list_calendars": ToolFlow(Label.PRIVATE),
    "calendar_list_events": ToolFlow(Label.PRIVATE, True),
    "calendar_get_event": ToolFlow(Label.PRIVATE, True),
    "calendar_check_availability": ToolFlow(Label.PRIVATE),
    "calendar_create_event": ToolFlow(Label.PRIVATE),
    "calendar_update_event": ToolFlow(Label.PRIVATE),
    "calendar_delete_event": ToolFlow(Label.PRIVATE),
    "calendar_restore_event": ToolFlow(Label.PRIVATE, note="interno: solo il ritorno indietro dei task"),
    "calendar_list_labels": ToolFlow(Label.PRIVATE),
    "calendar_create_label": ToolFlow(Label.PRIVATE),
    "calendar_update_label": ToolFlow(Label.PRIVATE),
    "calendar_delete_label": ToolFlow(Label.PRIVATE),
    "calendar_label_events": ToolFlow(Label.PRIVATE),
    "calendar_restore_label": ToolFlow(Label.PRIVATE, note="interno: solo il ritorno indietro dei task"),
    "calendar_create_calendar": ToolFlow(Label.PRIVATE),
    "calendar_update_calendar": ToolFlow(Label.PRIVATE),
    "calendar_delete_calendar": ToolFlow(Label.PRIVATE),
    # I viaggi: gli argomenti sono l'id. Nel risultato non ci sono i nomi dei luoghi, che scrivono altri
    "trip_to_calendar": ToolFlow(Label.PRIVATE),
    "trip_to_phone": ToolFlow(Label.PUBLIC, exit="phone", sends=tag_of(Label.PRIVATE, "viaggio")),
    # Gli avvisi: gli argomenti vanno, ora e a ogni controllo, dove va lo strumento controllato
    "watch_create": ToolFlow(Label.PRIVATE, exit="watched", note="l'etichetta vera è nel risultato"),
    "watch_list": ToolFlow(Label.PRIVATE, note="come sopra"),
    "watch_stop": ToolFlow(Label.PRIVATE, note="come sopra"),
    "watch_delete": ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro"),
    "watch_resume": ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro"),
    # Automazioni e artefatti: stato del sistema
    "list_automation_templates": ToolFlow(Label.PUBLIC),
    "list_automations": ToolFlow(Label.INTERNAL),
    "get_automation_details": ToolFlow(Label.INTERNAL),
    "create_automation_from_template": ToolFlow(Label.INTERNAL),
    "create_custom_automation": ToolFlow(Label.INTERNAL),
    "update_automation": ToolFlow(Label.INTERNAL),
    "trigger_automation_run": ToolFlow(Label.INTERNAL),
    "save_artifact": ToolFlow(Label.PUBLIC),
    # Il blocco resta nella risposta, con l'etichetta del turno
    "show_ui": ToolFlow(Label.PUBLIC),
    # Codice: gira nella sandbox; il risultato dipende solo dal codice, che ha già l'etichetta della chiamata
    "python_interpreter": ToolFlow(Label.PUBLIC, exit="sandbox"),
    # Esecutori esterni: il brief esce verso la CLI scelta; il ritorno indietro (elimina il ramo) resta in casa
    "start_external_task": ToolFlow(Label.INTERNAL, exit="executor"),
    "external_delete_branch": ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro dei task"),
    # Progetti: scrivere nella cartella è un'uscita; i file letti li possono aver scritti gli agenti esterni
    "project_create": ToolFlow(Label.INTERNAL, exit="projects"),
    "project_write_file": ToolFlow(Label.INTERNAL, exit="projects"),
    "project_list": ToolFlow(Label.INTERNAL, untrusted=True),
    "project_read": ToolFlow(Label.INTERNAL, untrusted=True),
    "project_set_phase": ToolFlow(Label.PUBLIC),
    # Il piano resta nel database: nessuna uscita (l'uscita dei lavori esterni la conferma l'approvazione del piano)
    "project_set_plan": ToolFlow(Label.PUBLIC),
    "project_restore_plan": ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro"),
    "project_restore_file": ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro"),
    # I task in background: ogni riga porta l'etichetta del suo task, anche di un'altra conversazione
    "background_tasks": ToolFlow(Label.PRIVATE, note="l'etichetta vera è quella dei task restituiti"),
    "background_task_note": ToolFlow(Label.PRIVATE, note="come sopra"),
    "background_task_stop": ToolFlow(Label.PRIVATE, note="come sopra"),
    # Le cose dei connettori: nomi e stati li scrive il servizio. Gli argomenti restano in casa: un id della tabella,
    # un'azione dell'elenco, un numero o una scelta
    "things_list": ToolFlow(Label.PRIVATE, untrusted=True, note="l'etichetta vera è nel risultato"),
    "things_read": ToolFlow(Label.PRIVATE, untrusted=True, note="come sopra"),
    "things_act": ToolFlow(Label.PRIVATE, untrusted=True, note="come sopra"),
}

# Tool del progetto ProxmoxMcp (nomi senza il prefisso del server): stato dell'infrastruttura `internal`, output di
# comandi e log `private` (decisione 2). Gli argomenti vanno al server MCP: il livello ammesso lo decide la
# classificazione del server.
_PRIVATE_OUTPUT_TOOLS = {"exec_lxc_command", "exec_host_command", "get_lxc_service_logs", "get_task_log",
                         "run_agy_bootstrap", "run_host_agy"}


def sent_tag(tool_name: str) -> Optional[Tag]:
    """L'etichetta di ciò che il server manda fuori al posto degli argomenti; None per gli altri tool."""
    flow = _TOOL_FLOWS.get(tool_name)
    return flow.sends if flow else None


def _clean(tool_name: str) -> Tuple[str, Optional[str]]:
    """(nome senza prefisso, prefisso del server) da `server__tool`."""
    if "__" in tool_name:
        ns, _, clean = tool_name.partition("__")
        return clean, ns
    return tool_name, None


# --- Classificazione dei server MCP ----------------------------------------------------------------

@dataclass(frozen=True)
class McpFlowSetting:
    result: Label = Label.PRIVATE
    untrusted: bool = False
    clearance: Label = Label.PUBLIC
    classified: bool = False


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.mcp_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_flows_db() -> None:
    with _connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS mcp_flow_settings ("
            " scope TEXT PRIMARY KEY,"        # nome del server MCP (prefisso dei tool) o nome completo di un tool
            " result_label TEXT NOT NULL, result_untrusted INTEGER NOT NULL DEFAULT 0, clearance TEXT NOT NULL,"
            " updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )


def mcp_flow_settings() -> Dict[str, McpFlowSetting]:
    try:
        with _connect() as conn:
            rows = conn.execute("SELECT * FROM mcp_flow_settings").fetchall()
    except sqlite3.Error as e:
        logger.warning(f"Classificazione dei server MCP non leggibile: {e}")
        return {}
    return {r["scope"]: McpFlowSetting(Label.parse(r["result_label"], Label.PRIVATE), bool(r["result_untrusted"]),
                                       Label.parse(r["clearance"], Label.PUBLIC), True) for r in rows}


def save_mcp_flow_setting(scope: str, result: Any, clearance: Any, untrusted: bool = False) -> McpFlowSetting:
    scope = str(scope or "").strip()
    if not scope:
        raise ValueError("Server o tool mancante.")
    res, clr = Label.parse(result), Label.parse(clearance)
    if clr == Label.SECRET:
        raise ValueError("Nessuna destinazione può ricevere segreti.")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO mcp_flow_settings (scope, result_label, result_untrusted, clearance) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(scope) DO UPDATE SET result_label = excluded.result_label, "
            "result_untrusted = excluded.result_untrusted, clearance = excluded.clearance, updated_at = CURRENT_TIMESTAMP",
            (scope, res.key, int(bool(untrusted)), clr.key),
        )
    logger.info(f"Classificazione MCP '{scope}': risultati {res.key}, argomenti fino a {clr.key}")
    return McpFlowSetting(res, bool(untrusted), clr, True)


def delete_mcp_flow_setting(scope: str) -> bool:
    with _connect() as conn:
        return bool(conn.execute("DELETE FROM mcp_flow_settings WHERE scope = ?", (scope,)).rowcount)


def forget_mcp_flow_settings(keep_server_ids: List[str]) -> int:
    """Toglie la classificazione di tutto ciò che non è di uno dei server dati (`<id>` o `<id>__tool`): quella scelta per
    il server predefinito e per i suoi tool, che torna la più stretta. Restituisce quante ne ha tolte."""
    ids = set(keep_server_ids)
    with _connect() as conn:
        scopes = [r["scope"] for r in conn.execute("SELECT scope FROM mcp_flow_settings")
                  if r["scope"].partition("__")[0] not in ids]
        conn.executemany("DELETE FROM mcp_flow_settings WHERE scope = ?", [(s,) for s in scopes])
    return len(scopes)


def internal_tools() -> frozenset:
    """I tool di questo codice (non di un server MCP)."""
    return frozenset(_TOOL_FLOWS)


def mcp_setting_for(tool_name: str, table: Optional[Dict[str, McpFlowSetting]] = None) -> McpFlowSetting:
    """La regola del tool, poi quella del suo server, poi il default più stretto."""
    table = mcp_flow_settings() if table is None else table
    _, ns = _clean(tool_name)
    return table.get(tool_name) or (table.get(ns) if ns else None) or McpFlowSetting()


# --- Tag dei risultati e destinazione degli argomenti ----------------------------------------------

def _url_arg(args: Mapping[str, Any]) -> Optional[str]:
    for key in ("url", "image_path_or_url", "feed_url"):
        value = args.get(key)
        if isinstance(value, str) and value.strip().lower().startswith("webcal://"):
            return "https://" + value.strip()[len("webcal://"):]
        if isinstance(value, str) and value.strip().lower().startswith(("http://", "https://")):
            return value.strip()
    return None


def _url_destination(url: str) -> Destination:
    """Un host della rete locale (in lista, altrimenti il controllo di rete lo blocca prima) resta in casa."""
    from urllib.parse import urlparse

    from app.registry.search_security import internal_host_reason

    host = (urlparse(url).hostname or "").lower()
    local = bool(host) and internal_host_reason(host) not in (None, "nome non risolvibile")
    return Destination(f"http:{host or '?'}", "http", Label.PRIVATE if local else Label.PUBLIC)


def watched_call(args: Mapping[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """(strumento, argomenti) che un avviso richiamerà, dagli argomenti di `watch_create`. Un modello piccolo li scrive a
    volte come testo JSON. None se non sono un oggetto."""
    inner = args.get("arguments")
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except ValueError:
            return str(args.get("tool") or "").strip(), None
    return str(args.get("tool") or "").strip(), dict(inner) if isinstance(inner, Mapping) else None


def destination_for_tool(tool_name: str, args: Mapping[str, Any],
                         mcp_table: Optional[Dict[str, McpFlowSetting]] = None) -> Optional[Destination]:
    """Dove vanno gli argomenti di una chiamata; None se restano nel processo."""
    clean, ns = _clean(tool_name)
    flow = _TOOL_FLOWS.get(tool_name) or (_TOOL_FLOWS.get(clean) if ns is None else None)
    if flow is not None:
        if flow.exit == "search":
            return SEARCH_DESTINATION
        if flow.exit == "sandbox":
            return SANDBOX_DESTINATION
        if flow.exit == "executor":
            return executor_destination(str(args.get("cli") or "?"))
        if flow.exit == "projects":
            return projects_destination()
        if flow.exit == "phone":
            return phone_destination()
        if flow.exit == "watched":
            tool, watched = watched_call(args)
            return destination_for_tool(tool, watched or {}, mcp_table) if tool and tool != tool_name else None
        if flow.exit == "url":
            url = _url_arg(args)
            return _url_destination(url) if url else None
        return None
    setting = mcp_setting_for(tool_name, mcp_table)
    return Destination(f"mcp:{ns or tool_name}", "mcp", setting.clearance)


def result_tag(tool_name: str, args: Optional[Mapping[str, Any]] = None, result: Any = None,
               mcp_table: Optional[Dict[str, McpFlowSetting]] = None) -> Tag:
    """Tag intrinseco del risultato di un tool. Chi lo riceve lo unisce al tag del turno (gli argomenti ne fanno parte)."""
    args = args or {}
    clean, ns = _clean(tool_name)
    flow = _TOOL_FLOWS.get(tool_name) or (_TOOL_FLOWS.get(clean) if ns is None else None)
    reason = f"tool:{tool_name}"
    if flow is not None:
        label = flow.result
        if clean == "knowledge_search":
            label = _kb_result_label(result, default=flow.result)
        elif clean == "recall_memory" and isinstance(result, dict) and isinstance(result.get("results"), list):
            label = _facts_result_label(result["results"])
        elif clean == "note_list" and isinstance(result, dict) and isinstance(result.get("notes"), list):
            rows = result["notes"]
            return tag_of(_facts_result_label(rows), reason, any(not isinstance(r, dict) or r.get("untrusted") for r in rows))
        elif clean.startswith("things_") and isinstance(result, dict):
            label = Label.parse(result.get("data_label"), flow.result)
        elif clean.startswith("background_task") and isinstance(result, dict) and (isinstance(result.get("tasks"), list)
                                                                                   or result.get("error")):
            rows = result.get("tasks") or []
            return tag_of(_facts_result_label(rows), reason, any(not isinstance(r, dict) or r.get("untrusted") for r in rows))
        elif clean.startswith("watch_") and isinstance(result, dict):
            rows = result["watches"] if isinstance(result.get("watches"), list) else [result]
            return tag_of(_facts_result_label(rows), reason, any(not isinstance(r, dict) or r.get("untrusted") for r in rows))
        if flow.exit == "url":
            url = _url_arg(args)
            if url and _url_destination(url).clearance == Label.PRIVATE:
                label = max(label, Label.INTERNAL)  # un servizio della rete locale
            if clean == "inspect_image" and not url:
                return Tag(Label.PUBLIC, True, (f"untrusted:{reason}",))  # immagine caricata: ha l'etichetta del messaggio
        return tag_of(label, reason, flow.untrusted)
    table = mcp_flow_settings() if mcp_table is None else mcp_table
    tool_row, server_row = table.get(tool_name), table.get(ns) if ns else None
    if tool_row:
        return tag_of(tool_row.result, reason, tool_row.untrusted)
    untrusted = bool(server_row and server_row.untrusted)
    if clean in _PRIVATE_OUTPUT_TOOLS:
        # Output di comandi e log: privati anche se il server è classificato più in basso (decisione 2)
        return tag_of(Label.PRIVATE, reason, untrusted)
    return tag_of(server_row.result if server_row else Label.PRIVATE, reason, untrusted)


def _facts_result_label(hits: List[Any]) -> Label:
    """`recall_memory`: la più alta tra le etichette dei fatti restituiti (un fatto senza etichetta vale `private`, come
    nel richiamo del turno); nessun fatto, nessun dato."""
    labels = [Label.parse(h.get("sensitivity"), Label.PRIVATE) if isinstance(h, dict) else Label.PRIVATE for h in hits]
    return max(labels, default=Label.PUBLIC)


def _kb_result_label(result: Any, default: Label) -> Label:
    """La più alta tra le etichette dei documenti restituiti; un documento senza etichetta vale `default`."""
    hits: Iterable[Any] = []
    if isinstance(result, dict):
        hits = result.get("results") or result.get("hits") or []
    elif isinstance(result, list):
        hits = result
    labels = [default]
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        raw = hit.get("sensitivity") or (hit.get("metadata") or {}).get("sensitivity")
        if raw:
            labels.append(Label.parse(raw, default))
    return max(labels)


# --- Sorgenti della memoria ------------------------------------------------------------------------

def message_tag(sensitivity: Optional[str], role: str, saved: Optional[Mapping[str, Any]] = None,
                text: Optional[str] = None, person_names: Optional[Iterable[str]] = ()) -> Tag:
    """Messaggio salvato: la sua etichetta. Senza etichetta, un messaggio dell'utente vale `public` come uno nuovo;
    una risposta dell'assistente vale `private`, perché non si sa cosa aveva letto il turno che l'ha scritta
    (risposte precedenti alle etichette, o salvate da un percorso che non le calcola).

    `saved`: il tag intero salvato con il messaggio (`Tag.to_dict` del turno che l'ha scritto). `text`: il testo del
    messaggio come entra nel contesto; `person_names`: le persone della memoria per i rilevatori (None: non lette).

    Una risposta dell'assistente che `verifiable_answer` ammette diventa una parte verificabile con il suo testo
    (design 9.9), ma solo fino al **pavimento del turno che l'ha scritta**: la parte senza memoria del tag salvato,
    cioè l'etichetta di tutto ciò che quel turno aveva letto e che non era verificabile (richiesta, livello della
    conversazione, fatti etichettati dall'utente o nati da contenuto esterno, log, documenti, ...). La risposta
    abbassa solo ciò che era già verificabile nel turno che l'ha scritta: un'uscita fermata da lei si verifica con il
    modello locale, che vede il testo che il turno ha in contesto. Senza pavimento sotto l'etichetta (tag salvato
    senza parte senza memoria), vale l'etichetta intera. Altrimenti, se il tag salvato porta i riferimenti ai ricordi
    richiamati (design 9.8, C-3), il tag del messaggio li riprende. Un messaggio dell'utente vale sempre per intero.
    Il segno "non attendibile" non passa ai messaggi (decisione 10)."""
    label = Label.parse(sensitivity, Label.PRIVATE if role == "assistant" else Label.PUBLIC)
    reasons = (f"messaggio:{role}",) if label > Label.PUBLIC else ()
    if role == "assistant" and text is not None and verifiable_answer(label, saved, text, person_names):
        floor = Tag.from_dict(saved).label_without_memory  # type: ignore[arg-type]
        if floor < label:
            part = recalled_memory(Tag(label, False, reasons), "messaggio", text)
            if part.memory:
                return Tag(label, False, reasons, floor, part.memory)
    if isinstance(saved, Mapping) and Label.PUBLIC < label < Label.SECRET:
        stored = Tag.from_dict(saved)
        # from_dict tiene la parte senza memoria solo se è più bassa dell'etichetta e ci sono i riferimenti ai testi
        if stored.label == label and stored.without_memory is not None:
            return Tag(label, False, reasons, stored.without_memory, stored.memory)
    return Tag(label, False, reasons)


def verifiable_answer(label: Label, saved: Optional[Mapping[str, Any]], text: str,
                      person_names: Optional[Iterable[str]] = ()) -> bool:
    """Una risposta dell'assistente può contare con il suo testo nella verifica delle uscite (design 9.9) solo se:
    è `internal` o `private`; ha il tag intero salvato, della stessa etichetta (sappiamo cosa aveva letto il turno e
    qual è il suo pavimento, vedi `message_tag`); quel turno non aveva letto contenuto non attendibile (il testo
    andrebbe al modello della verifica, e un'istruzione piantata lì potrebbe convincerlo); i rilevatori, tutti, non
    trovano nel testo dati personali (con le persone della memoria: se non si leggono, no); il testo sta nei limiti."""
    if not (Label.PUBLIC < label < Label.SECRET) or not isinstance(saved, Mapping) or person_names is None:
        return False
    if Label.parse(saved.get("label"), Label.SECRET) != label or saved.get("untrusted"):
        return False
    if not (text or "").strip() or len(text) > MAX_VERIFIABLE_CHARS:
        return False
    from app.security import detectors
    return not detectors.scan(text, person_names)


def memory_item_tag(kind: str, item: Optional[Mapping[str, Any]], default: Label = Label.PRIVATE) -> Tag:
    """Fatto, episodio o procedura richiamati: l'etichetta del record (campo `sensitivity`, o nei suoi `metadata`) o
    il default della sorgente."""
    item = item or {}
    raw = item.get("sensitivity") or (item.get("metadata") or {}).get("sensitivity")
    return tag_of(Label.parse(raw, default), f"memoria:{kind}")


# --- Parti verificabili del turno (design 9.8, 9.9) ------------------------------------------------

# Le parti del contesto di cui la verifica delle uscite conosce il testo (decisione 12 del 6/12/2026, estesa il
# 7/12/2026 con W12): profilo dell'utente, fatti, episodi, riassunto della conversazione, risposte dell'assistente
# rilette dalla conversazione, risultati dei tool. Le procedure, i messaggi dell'utente, la richiesta e il contenuto non
# attendibile no: contano sempre con la loro etichetta intera
RECALLED_KINDS = ("profilo", "fatto", "episodio", "riassunto", "messaggio", "risultato")
# Oltre questa lunghezza un testo non diventa verificabile: la verifica non lo vedrebbe intero (e la cache resta piccola)
MAX_VERIFIABLE_CHARS = 16000
# Testi delle parti per riferimento, solo in memoria e solo in questo processo: li legge la verifica locale
# (app.security.memory_disclosure). Un riferimento perso (riavvio, testo uscito dalla cache) fa chiedere conferma
RECALLED_CACHE_SIZE = 4096
_recalled: "OrderedDict[str, Tuple[str, str]]" = OrderedDict()
_recalled_lock = threading.Lock()


def recalled_memory(tag: Tag, kind: str, text: str) -> Tag:
    """Il tag di una parte verificabile entrata nel contesto del turno, con il riferimento al suo testo: la parte senza
    memoria è `public`, così un'uscita fermata solo da parti come questa può essere verificata (design 9.8, 9.9). Un
    segreto, un tag non attendibile, un tipo fuori da RECALLED_KINDS, un testo vuoto o troppo lungo restano come sono."""
    if (kind not in RECALLED_KINDS or not (text or "").strip() or len(text) > MAX_VERIFIABLE_CHARS
            or tag.untrusted or tag.label in (Label.PUBLIC, Label.SECRET)):
        return tag
    ref = "m:" + hashlib.sha256(f"{kind}\0{text}".encode("utf-8")).hexdigest()[:24]
    with _recalled_lock:
        _recalled[ref] = (kind, text)
        _recalled.move_to_end(ref)
        while len(_recalled) > RECALLED_CACHE_SIZE:
            _recalled.popitem(last=False)
    return Tag(tag.label, tag.untrusted, tag.reasons, Label.PUBLIC, (ref,))


# Risultati dei tool che non diventano verificabili (design 9.9): l'output dei comandi e i log possono contenere testo
# scritto da altri (una riga di log con lo User-Agent di chi ha fatto la richiesta) anche se il server non è
# classificato non attendibile; i documenti della knowledge base hanno un'etichetta scelta dall'utente; gli estratti di
# `search_conversations` vengono da un indice che non conserva né l'etichetta né il segno dei messaggi; i task portano testo
# di altre conversazioni
_UNVERIFIABLE_RESULTS = _PRIVATE_OUTPUT_TOOLS | {"knowledge_search", "search_conversations", "background_tasks",
                                                 "background_task_note", "background_task_stop", "trip_to_calendar",
                                                 "watch_create", "watch_list", "watch_stop"}
# Il calendario mescola calendari e feed di terzi (nomi, descrizioni): nessun suo risultato si verifica
_UNVERIFIABLE_PREFIXES = ("calendar_",)


def verifiable_result(tool_name: str, result: Any, mcp_table: Optional[Dict[str, McpFlowSetting]] = None) -> bool:
    """Se il risultato di un tool può contare con il suo testo nella verifica delle uscite (design 9.9). Il chiamante
    controlla anche che sia attendibile e che i rilevatori non ci trovino dati personali. Un tool di un server MCP solo
    se il server (o il tool) ha una classificazione esplicita e non è non attendibile: un server non classificato non
    dice chi scrive i suoi risultati. `recall_memory`: solo se nessun fatto restituito viene da contenuto non
    attendibile o ha un'etichetta scelta dall'utente sopra `public` (l'etichetta data a mano vince sempre)."""
    clean, ns = _clean(tool_name)
    if clean in _UNVERIFIABLE_RESULTS or clean.startswith(_UNVERIFIABLE_PREFIXES):
        return False
    if (_TOOL_FLOWS.get(tool_name) or (_TOOL_FLOWS.get(clean) if ns is None else None)) is None:
        setting = mcp_setting_for(tool_name, mcp_table)
        if not setting.classified or setting.untrusted:
            return False
    if clean == "recall_memory":
        hits = result.get("results") if isinstance(result, dict) else None
        if not isinstance(hits, list):
            return False
        for hit in hits:
            if not isinstance(hit, dict) or hit.get("untrusted"):
                return False
            if hit.get("sensitivity_by") == USER_LABEL and Label.parse(hit.get("sensitivity"), Label.PRIVATE) > Label.PUBLIC:
                return False
    return True


# Chi ha deciso l'etichetta di un fatto (metadato `sensitivity_by`): l'utente dalla vista Memoria, o il modello locale
# dal contenuto al consolidamento (design 9.9). Senza: etichetta di prima di W12, per provenienza
USER_LABEL = "user"
CONTENT_LABEL = "content"


def user_labelled(item: Optional[Mapping[str, Any]]) -> bool:
    """Un fatto con un'etichetta scelta dall'utente sopra `public`: conta sempre con quell'etichetta, non si verifica.
    Un'etichetta senza `sensitivity_by` (messa prima di W12: a mano, o per provenienza dal consolidamento) vale come
    scelta dall'utente: non si sa chi l'ha messa, e questo è il caso prudente. Un fatto senza etichetta no."""
    item = item or {}
    meta = item.get("metadata") or {}
    raw = item.get("sensitivity") or meta.get("sensitivity")
    if not raw:
        return False
    by = item.get("sensitivity_by") or meta.get("sensitivity_by")
    return by != CONTENT_LABEL and Label.parse(raw, Label.PRIVATE) > Label.PUBLIC


def recalled_texts(tag: Tag) -> Optional[List[Tuple[str, str]]]:
    """(tipo, testo) dei ricordi del tag; None se il tag non ne ha o se anche uno solo non è più disponibile."""
    if tag.without_memory is None or not tag.memory:
        return None
    with _recalled_lock:
        found = [_recalled.get(ref) for ref in tag.memory]
    if any(item is None for item in found):
        return None
    return [item for item in found if item is not None]


def without_memory_tag(tag: Tag) -> Tag:
    """Il tag che avrebbero i dati senza le parti di memoria richiamata (solo l'etichetta conta per `can_flow`)."""
    return Tag(tag.label_without_memory, tag.untrusted, tuple(r for r in tag.reasons if not r.startswith("memoria:")))


# --- Approvazioni e chiamate annidate --------------------------------------------------------------

FLOW_CAPABILITY_PREFIX = "flow:"


def flow_capability(dest: Destination, tag: Tag) -> str:
    """Capability di un'approvazione "uscita di dati": per destinazione ed etichetta. Un permesso per inviare dati
    `internal` alla ricerca non vale per dati `private`."""
    return f"{FLOW_CAPABILITY_PREFIX}{dest.id}:{tag.label.key}"


def is_flow_capability(capability: Optional[str]) -> bool:
    return bool(capability) and str(capability).startswith(FLOW_CAPABILITY_PREFIX)


PHONE_PREVIEW = "Il viaggio, nella chat di Telegram: titolo, tappe con orari e coordinate, link per aprirlo"


def outgoing_preview(tool_name: str, args: Mapping[str, Any], dest: Destination) -> str:
    """Il testo che uscirebbe, come lo vede l'utente nella richiesta di approvazione."""
    if tool_name == "watch_create":
        from app.registry.watches_tool import approval_preview
        return approval_preview(args)
    if dest.kind == "search":
        return f"Ricerca: {args.get('query', '')}"
    if dest.kind == "http":
        from app.security.network import request_preview
        return request_preview(_url_arg(args) or "", args.get("headers") if isinstance(args.get("headers"), dict) else None)
    if dest.kind == "channel":
        # Non il testo: la richiesta arriva anche su quel canale e al revisore, che non leggono ciò che viene da fuori
        return PHONE_PREVIEW
    text = json.dumps(dict(args), ensure_ascii=False, default=str, indent=1)
    return text if len(text) <= 1500 else text[:1500] + "\n…"


_call_tag: contextvars.ContextVar[Tag] = contextvars.ContextVar("flow_call_tag", default=PUBLIC_TAG)


def run_with_call_tag(tag: Tag, fn, *args, **kwargs):
    """Il tag di chi chiama un tool, visibile al tool (current_call_tag) per le chiamate a un modello che fa lui."""
    token = _call_tag.set(join(tag))
    try:
        return fn(*args, **kwargs)
    finally:
        _call_tag.reset(token)


def current_call_tag() -> Tag:
    return _call_tag.get()
