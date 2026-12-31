"""I tool MCP raggiungibili e, per ogni tool, come si torna indietro (T3_CONTRACT, punto 1).

**Dichiarazioni.** `REVERSALS` è l'unico posto che dice come annullare una chiamata: `reversible` più
`inverse(args, result, before) -> [{"tool", "args"}]`, le chiamate che la annullano (vuota: la chiamata non ha cambiato
nulla; `ValueError` se non si possono calcolare), e per i tool che cambiano o cancellano `snapshot(args)`, lo stato di
prima che il registry legge prima di eseguire. Una chiamata inversa può portare `part`, gli argomenti della parte di
chiamata che annulla (un evento di un lotto): l'effetto la mostra al posto degli argomenti interi. Le usano il rollback
dei piani (`execution_log`) e il ritorno indietro dei task (`app.tasks.revert`).

**Effetti.** `effects_for` trasforma una chiamata riuscita a un tool che modifica qualcosa negli effetti da registrare:
`{"tool", "args", "summary", "inverse": {"tool", "args"} | None, "reversible", "note"}`, uno per chiamata inversa. Un
tool che modifica senza dichiarazione dà un effetto `reversible: false`, "da annullare a mano". `collect_effects`
raccoglie gli effetti che il registry calcola nel contesto di chi chiama (il piano, per il suo rollback).
"""
import contextvars
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional

from app.calendar import db as calendar_db
from app.calendar import labels as calendar_labels
from app.mcp.hub import get_mcp_hub

logger = logging.getLogger("tool_catalog")

Call = Dict[str, Any]
MANUAL_NOTE = "da annullare a mano"
# Tool interni, non esposti al modello: li usa solo chi annulla (rollback dei piani, ritorno indietro dei task)
CALENDAR_RESTORE = "calendar_restore_event"
CALENDAR_RESTORE_LABEL = "calendar_restore_label"
PROJECT_RESTORE = "project_restore_file"
PROJECT_RESTORE_PLAN = "project_restore_plan"


@dataclass(frozen=True)
class Reversal:
    reversible: bool
    inverse: Optional[Callable[[Dict[str, Any], Any, Any], List[Call]]] = None
    snapshot: Optional[Callable[[Dict[str, Any]], Any]] = None


def extract_output_var(result: Any, output_var: str, step_id: Any) -> Any:
    """Estrae una variabile da un result di tool MetaMCP con fallback a euristiche annidate."""
    if not output_var:
        return None

    def find_key_in_nested(obj: Any, key: str, max_depth: int = 5) -> Any:
        if max_depth <= 0:
            return None
        if isinstance(obj, dict):
            if key in obj and obj[key] is not None:
                return obj[key]
            for v in obj.values():
                found = find_key_in_nested(v, key, max_depth - 1)
                if found is not None:
                    return found
        elif isinstance(obj, list):
            for item in obj:
                found = find_key_in_nested(item, key, max_depth - 1)
                if found is not None:
                    return found
        elif isinstance(obj, str):
            try:
                parsed = json.loads(obj)
                return find_key_in_nested(parsed, key, max_depth - 1)
            except Exception:
                pass
        return None

    # 1. Cerca output_var esplicito
    val = find_key_in_nested(result, output_var)
    if val is not None:
        logger.info(f"Step {step_id}: estratta variabile '{output_var}'={val}")
        return val

    # 2. Fallback a euristiche generiche
    for heuristic_key in ["ip", "vmid", "id", "value", "result"]:
        val = find_key_in_nested(result, heuristic_key)
        if val is not None:
            logger.info(f"Step {step_id}: estratta variabile '{output_var}'={val} (fallback su '{heuristic_key}')")
            return val

    # 3. Non trovato
    logger.warning(f"Step {step_id}: variabile '{output_var}' non trovata nel result, uso None")
    return None


def _fill_template(template: Dict[str, Any], args: Any, result: Any) -> Dict[str, Any]:
    """`{{nome}}` dagli argomenti e dal risultato della chiamata, poi cercato dentro il risultato."""
    value_map: Dict[str, Any] = {}
    if isinstance(args, dict):
        value_map.update(args)
    if isinstance(result, dict):
        value_map.update(result)
    filled: Dict[str, Any] = {}
    for arg_key, template_val in template.items():
        if not isinstance(template_val, str):
            filled[arg_key] = template_val
            continue
        val_str = template_val
        for res_key, res_val in value_map.items():
            placeholder = f"{{{{{res_key}}}}}"
            if placeholder in val_str:
                val_str = val_str.replace(placeholder, str(res_val))
        if "{{" in val_str and "}}" in val_str:
            raw_var = val_str.replace("{", "").replace("}", "").strip()
            extracted = extract_output_var(result, raw_var, None)
            if extracted is not None:
                val_str = str(extracted)
        filled[arg_key] = val_str
    return filled


def _template(tool: str, template: Dict[str, Any]) -> Callable[[Dict[str, Any], Any, Any], List[Call]]:
    """L'inversa di un tool MCP: un solo tool, con gli argomenti presi dal modello."""
    return lambda args, result, before: [{"tool": tool, "args": _fill_template(template, args, result)}]


# --- Calendario --------------------------------------------------------------------------------------

def _event_id(args: Dict[str, Any]) -> Optional[str]:
    return (args or {}).get("event_id") or (args or {}).get("uid")


def _event_before(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    uid = _event_id(args)
    return calendar_db.get_event(uid) if uid else None


def _created_events(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """Un `calendar_delete_event` per ogni evento creato; i duplicati esistevano già e restano."""
    if not isinstance(result, dict):
        raise ValueError("risultato senza gli eventi creati")
    if isinstance(result.get("results"), list):
        items = (args or {}).get("events") or []
        calls = []
        for i, item_result in enumerate(result["results"]):
            if isinstance(item_result, dict) and not item_result.get("duplicate") and item_result.get("uid"):
                part = items[i] if i < len(items) and isinstance(items[i], dict) else {}
                calls.append({"tool": "calendar_delete_event", "args": {"event_id": item_result["uid"]}, "part": part})
        return calls
    if result.get("duplicate"):
        return []
    if not result.get("uid"):
        raise ValueError("risultato senza l'uid dell'evento creato")
    return [{"tool": "calendar_delete_event", "args": {"event_id": result["uid"]}}]


# Argomento di calendar_update_event -> campo dell'evento
_UPDATE_FIELDS = (("summary", "summary"), ("start_time", "dtstart"), ("end_time", "dtend"), ("location", "location"),
                  ("description", "description"), ("category", "category"), ("status", "status"))


def _updated_event(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`calendar_update_event` con i campi di prima."""
    if not isinstance(before, dict) or not before.get("uid"):
        raise ValueError("stato di prima dell'evento non disponibile")
    fields = {arg: before[name] for arg, name in _UPDATE_FIELDS if before.get(name) is not None}
    if "label" in args:
        # L'etichetta di prima per nome; "" la toglie (W19)
        fields["label"] = (before.get("label") or {}).get("name") or ""
    return [{"tool": "calendar_update_event", "args": {"event_id": before["uid"], **fields}}]


def _deleted_event(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """L'evento di prima ricreato con lo stesso uid (`calendar_restore_event`, tool interno)."""
    if not isinstance(before, dict) or not before.get("uid"):
        raise ValueError("stato di prima dell'evento non disponibile")
    return [{"tool": CALENDAR_RESTORE, "args": {"event": before}}]


def _trip_event_before(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from app.registry import trips_tool  # il registry importa questo modulo
    from app.trips import share

    trip_id = trips_tool.trip_of(args or {})
    return calendar_db.get_event(share.event_uid(trip_id)) if trip_id else None


def _trip_event(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`trip_to_calendar`: l'evento creato si elimina, quello aggiornato torna com'era."""
    if not isinstance(result, dict) or not result.get("uid"):
        raise ValueError("risultato senza l'uid dell'evento")
    if result.get("status") == "created":
        return [{"tool": "calendar_delete_event", "args": {"event_id": result["uid"]}}]
    return _updated_event({}, result, before)


# Etichette (W20). Il nome di prima di un'etichetta si legge prima di eseguire; un'etichetta si trova per nome

def _label_named(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return calendar_labels.find_label_by_name(str((args or {}).get("label") or ""))


def _label_before(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """L'etichetta di prima (nome, colore) e gli uid dei suoi eventi."""
    label = _label_named(args)
    if not label:
        return None
    return {"name": label["name"], "color": label["color"], "event_ids": calendar_labels.event_ids_of_label(label["id"])}


def _created_label(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`calendar_delete_label` dell'etichetta creata (appena creata non ha eventi, il nome basta)."""
    label = (result or {}).get("label") if isinstance(result, dict) else None
    if not isinstance(label, dict) or not label.get("name"):
        raise ValueError("risultato senza il nome dell'etichetta creata")
    return [{"tool": "calendar_delete_label", "args": {"label": label["name"]}}]


def _updated_label(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`calendar_update_label` col nome e il colore di prima, sull'etichetta come si chiama adesso."""
    label = (result or {}).get("label") if isinstance(result, dict) else None
    if not isinstance(before, dict) or not before.get("name") or not isinstance(label, dict) or not label.get("name"):
        raise ValueError("stato di prima dell'etichetta non disponibile")
    return [{"tool": "calendar_update_label", "args": {
        "label": label["name"], "name": before["name"], "color": calendar_labels.color_key(before["color"]) or before["color"]}}]


def _deleted_label(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """L'etichetta ricreata con nome e colore di prima e rimessa ai suoi eventi (`calendar_restore_label`, interno)."""
    if not isinstance(before, dict) or not before.get("name"):
        raise ValueError("stato di prima dell'etichetta non disponibile")
    return [{"tool": CALENDAR_RESTORE_LABEL, "args": {"name": before["name"], "color": before["color"],
                                                      "event_ids": before.get("event_ids") or []}}]


def _labels_before(args: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """L'etichetta di prima di ogni evento dato (nome, o None se non ne aveva); gli uid che non esistono mancano."""
    raw = (args or {}).get("event_ids")
    if isinstance(raw, str):
        raw = [p for p in raw.replace(",", " ").replace(";", " ").split() if p]
    uids = list(dict.fromkeys(str(u).strip() for u in raw if str(u).strip())) if isinstance(raw, list) else []
    found = calendar_labels.labels_of_events(uids)
    return {uid: found[uid] for uid in uids if uid in found}  # nell'ordine dato


def _labelled_events(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """Un `calendar_label_events` per ogni etichetta di prima (o per "nessuna"), solo per gli eventi cambiati: ognuno
    torna com'era. Gli eventi che l'avevano già non si toccano."""
    if not isinstance(before, dict):
        raise ValueError("etichette di prima degli eventi non disponibili")
    if isinstance(result, dict) and not result.get("changed"):
        return []
    target = str((result or {}).get("label") or "").casefold() if isinstance(result, dict) else ""
    groups: Dict[str, List[str]] = {}
    for uid, name in before.items():
        if (name or "").casefold() != target:
            groups.setdefault(name or "", []).append(uid)
    return [{"tool": "calendar_label_events", "args": {"label": name, "event_ids": uids}} for name, uids in groups.items()]


# --- Progetti ----------------------------------------------------------------------------------------

def _project_file_before(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Il file di prima, letto dal runner: `{"exists", "content"}`. Un errore del runner lascia lo stato non letto."""
    from app.projects import service as projects_service
    return projects_service.file_before(str((args or {}).get("slug") or ""), str((args or {}).get("path") or ""))


def _written_file(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`project_restore_file` con il contenuto di prima. Un file identico non ha cambiato nulla; un file nuovo non ha
    inversa (non si cancellano file da qui): si annulla a mano."""
    if isinstance(result, dict) and not result.get("commit") and not result.get("created"):
        return []
    if not isinstance(before, dict):
        raise ValueError("stato di prima del file non disponibile")
    if not before.get("exists"):
        raise ValueError("file nuovo: da annullare a mano")
    return [{"tool": PROJECT_RESTORE, "args": {"slug": args.get("slug"), "path": args.get("path"),
                                               "content": before.get("content") or ""}}]


def _plan_before(args: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """Il piano di prima, letto dal database: le voci come argomenti di `project_restore_plan` (anche vuoto)."""
    from app.projects import plan as project_plan
    return project_plan.plan_of(str((args or {}).get("slug") or ""))


def _set_plan(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`project_restore_plan` con il piano di prima."""
    if not isinstance(before, list):
        raise ValueError("stato di prima del piano non disponibile")
    return [{"tool": PROJECT_RESTORE_PLAN, "args": {"slug": args.get("slug"), "items": before}}]


def _created_watch(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    """`watch_create`: l'avviso nuovo si elimina; uno che c'era già non è un effetto."""
    if not isinstance(result, dict) or not result.get("watch_id"):
        raise ValueError("risultato senza l'id dell'avviso")
    return [{"tool": "watch_delete", "args": {"watch_id": result["watch_id"]}}] if result.get("status") == "created" else []


def _stopped_watch(args: Dict[str, Any], result: Any, before: Any) -> List[Call]:
    if not isinstance(result, dict) or not result.get("watch_id"):
        raise ValueError("risultato senza l'id dell'avviso")
    return [{"tool": "watch_resume", "args": {"watch_id": result["watch_id"]}}]


REVERSALS: Dict[str, Reversal] = {
    # Proxmox (MetaMCP): il nome senza il prefisso del server vale anche con il prefisso
    "allocate_ip": Reversal(True, _template("proxmox-mcp__release_ip", {"ip": "{{ip}}"})),
    "create_lxc_from_template": Reversal(True, _template("proxmox-mcp__stop_container", {"vmid": "{{vmid}}"})),
    "add_pihole_dns_record": Reversal(True, _template("proxmox-mcp__delete_pihole_dns_record",
                                                      {"domain": "{{domain}}", "target_ip": "{{target_ip}}"})),
    "create_npm_proxy_host": Reversal(True, _template("proxmox-mcp__delete_npm_proxy_host", {"domain": "{{domain}}"})),
    "exec_lxc_command": Reversal(False),
    # Calendario
    "calendar_create_event": Reversal(True, _created_events),
    "calendar_update_event": Reversal(True, _updated_event, _event_before),
    "calendar_delete_event": Reversal(True, _deleted_event, _event_before),
    "trip_to_calendar": Reversal(True, _trip_event, _trip_event_before),
    "trip_to_phone": Reversal(False),
    # Avvisi
    "watch_create": Reversal(True, _created_watch),
    "watch_stop": Reversal(True, _stopped_watch),
    "calendar_create_label": Reversal(True, _created_label),
    "calendar_update_label": Reversal(True, _updated_label, _label_before),
    "calendar_delete_label": Reversal(True, _deleted_label, _label_before),
    "calendar_label_events": Reversal(True, _labelled_events, _labels_before),
    # Esecutori esterni: la chiamata affida il lavoro e non modifica nulla da sola. L'effetto (il ramo del job) lo
    # registra il lavoratore del task esterno quando il job finisce, con `external_delete_branch` come inversa
    "start_external_task": Reversal(True, lambda args, result, before: []),
    # Progetti: un file scritto torna com'era (il contenuto di prima, riscritto con un altro commit)
    "project_write_file": Reversal(True, _written_file, _project_file_before),
    # Il piano di un progetto torna com'era (anche vuoto)
    "project_set_plan": Reversal(True, _set_plan, _plan_before),
}


def get_reversal(tool_name: str) -> Optional[Reversal]:
    """La dichiarazione del tool, o None se non ce n'è."""
    if not tool_name:
        return None
    return REVERSALS.get(tool_name) or REVERSALS.get(tool_name.replace("proxmox-mcp__", ""))


def get_rollback_info(tool_name: str) -> dict:
    """Se il tool si può annullare (i metadata del catalogo)."""
    reversal = get_reversal(tool_name)
    return {"reversible": bool(reversal and reversal.reversible and reversal.inverse)}


def inverse_calls(tool_name: str, args: Dict[str, Any], result: Any, before: Any) -> Optional[List[Call]]:
    """Le chiamate che annullano la chiamata, dalle dichiarazioni; None se il tool non è reversibile. `ValueError` se
    l'inversa non si può calcolare."""
    reversal = get_reversal(tool_name)
    if reversal is None or not reversal.reversible or reversal.inverse is None:
        return None
    return reversal.inverse(args or {}, result, before)


def is_modifying(tool_name: str, args: Optional[Dict[str, Any]] = None) -> bool:
    """La chiamata modifica qualcosa: dichiarata reversibile, oppure un tool che non è di sola lettura (un comando shell
    di sola lettura non modifica)."""
    from app.security.policy import analyze_shell_command_nature, is_shell_tool, is_view_tool

    reversal = get_reversal(tool_name)
    if reversal is not None and reversal.reversible:
        return True
    if is_view_tool(tool_name):
        return False
    if is_shell_tool(tool_name):
        command = (args or {}).get("command") or (args or {}).get("cmd") or ""
        return analyze_shell_command_nature(str(command))[0] != "safe_read"
    return True


def snapshot(tool_name: str, args: Dict[str, Any]) -> Any:
    """Lo stato di prima, per i tool che lo dichiarano; None se non serve o non si legge."""
    reversal = get_reversal(tool_name)
    if reversal is None or reversal.snapshot is None:
        return None
    try:
        return reversal.snapshot(args or {})
    except Exception as e:
        logger.warning(f"Stato di prima per '{tool_name}' non letto: {e}")
        return None


def effects_for(tool_name: str, args: Dict[str, Any], result: Any, before: Any, tag: Any = None) -> List[Dict[str, Any]]:
    """Gli effetti di una chiamata riuscita a un tool che modifica: uno per chiamata inversa (nessuno se non ha cambiato
    nulla), oppure uno solo, da annullare a mano. `tag`: con che dati sono stati scritti gli argomenti (il `summary`)."""
    from app.agent.step_events import step_summary

    try:
        calls = inverse_calls(tool_name, args, result, before)
    except Exception as e:
        logger.warning(f"Inversa di '{tool_name}' non calcolata: {e}")
        calls = None
    if calls is None:
        return [{"tool": tool_name, "args": args, "summary": step_summary(tool_name, args, tag=tag), "inverse": None,
                 "reversible": False, "note": MANUAL_NOTE}]
    effects = []
    for call in calls:
        shown = call.get("part") or args
        effects.append({"tool": tool_name, "args": shown, "summary": step_summary(tool_name, shown, tag=tag),
                        "inverse": {"tool": call["tool"], "args": call["args"]}, "reversible": True, "note": None})
    return effects


@dataclass
class EffectCollector:
    """Gli effetti che il registry ha calcolato in questo contesto. `recorded`: il registry ha visto una chiamata che
    modifica (anche se non ha cambiato nulla). Ogni voce è `{"effect", "event_id"}` (`event_id`: l'evento del task)."""
    recorded: bool = False
    items: List[Dict[str, Any]] = field(default_factory=list)


_collector_var: contextvars.ContextVar[Optional[EffectCollector]] = contextvars.ContextVar("effect_collector", default=None)


@contextmanager
def collect_effects() -> Iterator[EffectCollector]:
    collector = EffectCollector()
    token = _collector_var.set(collector)
    try:
        yield collector
    finally:
        _collector_var.reset(token)


def current_collector() -> Optional[EffectCollector]:
    return _collector_var.get()


def get_tool_catalog(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """Tool MCP attivi di tutti i server, con info di rollback e metadata di rischio.

    Ogni entry: {"name", "description", "parameters", "server", "enabled", "risk", "rollback_info", "metadata"}.
    """
    from app.security.policy import enrich_catalog_with_metadata

    tools = get_mcp_hub().tools(force=force_refresh)
    for t in tools:
        t["rollback_info"] = get_rollback_info(t["name"])
    return enrich_catalog_with_metadata(tools)


def format_catalog_for_prompt(tools: List[Dict[str, Any]]) -> str:
    """Formatta il catalogo dinamico in modo compatto per il prompt LLM con tag [VIEW] ed [EXECUTE] e, sotto ogni
    tool, le note d'uso approvate dall'utente (memoria procedurale)."""
    from app.memory.procedures import approved_tool_notes
    from app.security.policy import is_view_tool
    try:
        notes = approved_tool_notes()
    except Exception as e:
        logger.warning(f"Note sui tool non disponibili (non bloccante): {e}")
        notes = {}
    lines = []
    for t in tools:
        name = t.get("name", "")
        params_dict = t.get("parameters", {})
        props = params_dict.get("properties", {}) if isinstance(params_dict, dict) else {}
        params_summary = ", ".join(props.keys()) if isinstance(props, dict) else ""
        badge = "[VIEW]" if is_view_tool(name) else "[EXECUTE]"
        lines.append(f"- `{name}` {badge}: {t.get('description', '')} (args: {params_summary or 'nessuno'})")
        lines.extend(f"  NOTA APPROVATA: {note}" for note in notes.get(name, []))
    return "\n".join(lines)


def native_tool_definitions(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Il catalogo come funzioni OpenAI (`tools` della richiesta con il tool calling nativo). Stesse informazioni del
    catalogo nel prompt: il tag [VIEW]/[EXECUTE] e le note d'uso approvate dall'utente stanno nella descrizione."""
    from app.memory.procedures import approved_tool_notes
    from app.security.policy import is_view_tool
    try:
        notes = approved_tool_notes()
    except Exception as e:
        logger.warning(f"Note sui tool non disponibili (non bloccante): {e}")
        notes = {}
    definitions = []
    for t in tools:
        name = t.get("name", "")
        parameters = t.get("parameters")
        if not isinstance(parameters, dict) or not parameters:
            parameters = {"type": "object", "properties": {}}
        description = f"{'[VIEW]' if is_view_tool(name) else '[EXECUTE]'} {t.get('description', '')}".strip()
        description += "".join(f"\nNOTA APPROVATA: {note}" for note in notes.get(name, []))
        definitions.append({"type": "function", "function": {"name": name, "description": description, "parameters": parameters}})
    return definitions
