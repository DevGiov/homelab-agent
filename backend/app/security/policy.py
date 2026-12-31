"""Policy di sicurezza dei tool: classificazione del rischio, analisi dei comandi shell e decisione.

`enforce_guardrails` decide, prima di ogni esecuzione, se un tool è bloccato, eseguibile o da approvare
secondo la modalità di sicurezza; le richieste di approvazione sono gestite da `approvals`.
"""

import logging
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

from app.connectors import guard as things_guard
from app.mcp.hub import get_mcp_hub
from app.mcp.store import tool_setting
from app.memory import chat_modes
from app.security import permissions, shell_reads
from app.security.approvals import ALWAYS_ASK, approval_response, create_approval_request
from app.security.auto_review import BUILTIN_NAMESPACES, NOT_REVIEWED, SHELL_TOOLS
from app.security.provenance import Carried, Provenance, carried_text

logger = logging.getLogger("guardrails")

# --- Pattern di Comandi Shell Vietati & ad Alto Rischio ---

CRITICAL_BLOCKED_PATTERNS = [
    # Rm ricorsivo su root o cartelle di sistema critiche
    (r"\brm\b(?=.*(?:\s|^)(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b)(?=.*(?:\s|^)(?:/+\*?|~|/(?:etc|var|usr|boot|root|bin|sbin)(?:[\s/*]|$|\S*))(?:\s|$))", "Wipe ricorsivo su cartelle critiche di sistema"),
    # Formattazione e cancellazione filesystem
    (r"\bmkfs(\.\w+)?\b", "Formattazione filesystem"),
    (r"\bwipefs\b", "Cancellazione firme filesystem"),
    # Scrittura grezza su dispositivi a blocchi
    (r"\bdd\s+.*\bof=/dev/(?:sd[a-z]|nvme\d|vd[a-z]|mapper|loop)", "Scrittura grezza (dd) su disco fisico o partizione"),
    (r">\s*/dev/(?:sd[a-z]|nvme\d|vd[a-z]|mapper)", "Redirezione distruttiva verso disco a blocchi"),
    # Fork bomb e DoS di processi
    (r":\(\)\s*\{.*\};\s*:", "Bash fork bomb"),
    (r"perl\s+-e\s+['\"].*fork.*['\"]", "Perl fork bomb"),
    (r"python[23]?\s+-c\s+['\"].*os\.fork.*['\"]", "Python fork bomb"),
    # Manomissione diretta credenziali/shadow
    (r">\s*/etc/(?:passwd|shadow|sudoers|gshadow)", "Sovrascrittura diretta credenziali o file sudoers"),
    # Neutralizzazione firewall / sicurezza host
    (r"\biptables\s+-F\b", "Flush totale regole firewall iptables"),
    (r"\bnft\s+flush\s+ruleset\b", "Flush totale regole nftables"),
    (r"\bufw\s+disable\b", "Disattivazione firewall UFW"),
    # Esecuzione remota diretta con pipe a shell
    (r"\b(?:curl|wget|fetch)\b[^\n|;&]+?\|\s*(?:ba|z)?sh\b", "Download ed esecuzione arbitraria remota pipe to shell"),
    # Comandi offuscati base64 pipe a shell
    (r"\bbase64\s+-(?:d|-decode)\b[^\n|;&]+?\|\s*(?:ba|z)?sh\b", "Esecuzione offuscata base64 pipe to shell"),
]

SUSPICIOUS_HIGH_RISK_PATTERNS = [
    (r"\brm\b(?=.*(?:\s|^)(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b)", "Cancellazione ricorsiva di file o directory"),
    (r"\b(shutdown|reboot|poweroff|halt|init\s+[06])\b", "Spegnimento o riavvio del sistema"),
    (r"\bsystemctl\s+(?:stop|restart|reload|disable|mask)\b", "Interruzione o modifica servizio di sistema"),
    (r"\bapt(?:-get)?\s+(?:remove|purge|autoremove)\b", "Rimozione o disinstallazione pacchetti software"),
    (r"\bpct\s+(?:destroy|stop)\b", "Arresto o distruzione container Proxmox"),
    (r"\bqm\s+(?:destroy|stop)\b", "Arresto o distruzione macchina virtuale Proxmox"),
    (r"\bip\s+link\s+set\b.*down", "Disattivazione interfaccia di rete"),
    (r"\bchmod\s+-R?\s*(?:777|000)\b", "Modifica ricorsiva estrema permessi"),
    (r"\bchown\s+-R\b", "Modifica ricorsiva proprietario file"),
    (r"\bpkill\s+-9\b|\bkillall\s+-9\b", "Terminazione forzata di massa processi"),
]

# Tool considerati read-only / VIEW (nessuna conferma richiesta in modalità Normal)
VIEW_TOOLS = {
    # Disegna nella conversazione ciò che il modello ha già scritto (app.ui)
    "show_ui",
    # Proxmox / Container inspection
    "list_containers", "get_container_status", "get_storage_status",
    "list_templates", "list_lxc_snapshots", "get_lxc_service_logs",
    "get_task_status", "get_task_log", "wait_for_container",
    "generate_agy_prompt_tool", "generate_host_agy_prompt", "create_service_dry_run",

    # Rete & DNS / Proxy inspection
    "list_ip_reservations", "list_pihole_dns_records", "list_npm_proxy_hosts",

    # Conoscenza, Memoria & Web
    "web_search", "http_get", "recall_memory", "search_conversations", "propose_procedure", "knowledge_search", "inspect_image",
    "note_add", "note_list",

    # Email & Briefing (Milestone M2 & M4)
    "email_fetch_unread", "email_read", "email_create_draft", "save_briefing_artifact", "save_artifact", "save_report",

    # Automations & Loops (Inspection / Read-only)
    "list_automation_templates", "list_automations", "get_automation_details",

    # Calendario ed Eventi
    "calendar_list_calendars", "calendar_list_events", "calendar_get_event",
    "calendar_create_event", "calendar_update_event", "calendar_check_availability",
    # Etichette (W20): come create/update dell'evento (si annullano), tranne l'eliminazione, che chiede conferma
    "calendar_list_labels", "calendar_create_label", "calendar_update_label", "calendar_label_events",
    # Un viaggio in calendario: come create/update dell'evento
    "trip_to_calendar",

    # Gli avvisi: leggerli, e fermarne uno (si riprende con un tocco). Crearne uno chiede conferma
    "watch_list", "watch_stop",

    # Progetti (T4A_CONTRACT, punto 5)
    "project_list", "project_read",

    # I task in background dell'agente
    "background_tasks",

    # Le cose dei connettori: elenco e stato
    "things_list", "things_read",
}

# --- Comandi shell di sola lettura (Safe-Read): le regole sono in app.security.shell_reads ---------------------------


TOOL_CATEGORIES = {
    "list_containers": "proxmox.read", "get_container_status": "proxmox.read",
    "list_templates": "proxmox.read", "list_lxc_snapshots": "proxmox.read",
    "create_lxc_from_template": "proxmox.write", "start_container": "proxmox.write",
    "stop_container": "proxmox.destructive", "rollback_lxc_snapshot": "proxmox.destructive",
    "resize_lxc_disk": "proxmox.write", "update_lxc_resources": "proxmox.write",
    "allocate_ip": "ipam.write", "release_ip": "ipam.destructive",
    "add_pihole_dns_record": "dns.write", "delete_pihole_dns_record": "dns.destructive",
    "create_npm_proxy_host": "proxy.write", "delete_npm_proxy_host": "proxy.destructive",
    "exec_lxc_command": "host.exec", "exec_host_command": "host.exec.dangerous",
    "run_agy_bootstrap": "provisioning", "create_service": "provisioning",
    "python_interpreter": "code.sandboxed", "web_search": "web.read", "show_ui": "ui.read",
    "recall_memory": "memory.read", "search_conversations": "memory.read", "propose_procedure": "memory.propose", "knowledge_search": "kb.read", "inspect_image": "vision.read",
    "note_add": "notes.write", "note_list": "notes.read",
    "list_automation_templates": "automations.read", "list_automations": "automations.read",
    "get_automation_details": "automations.read", "create_automation_from_template": "automations.write",
    "create_custom_automation": "automations.write", "trigger_automation_run": "automations.exec",
    "calendar_list_calendars": "calendar.read", "calendar_list_events": "calendar.read",
    "calendar_get_event": "calendar.read", "calendar_check_availability": "calendar.read",
    "calendar_create_event": "calendar.write", "calendar_update_event": "calendar.write",
    "calendar_delete_event": "calendar.destructive",
    "calendar_list_labels": "calendar.read", "calendar_create_label": "calendar.write",
    "calendar_update_label": "calendar.write", "calendar_label_events": "calendar.write",
    "calendar_delete_label": "calendar.destructive",
    "calendar_create_calendar": "calendar.write", "calendar_update_calendar": "calendar.write",
    "calendar_delete_calendar": "calendar.destructive", "calendar_import_feed": "calendar.write",
    "trip_to_calendar": "calendar.write", "trip_to_phone": "channels.send",
    "watch_create": "automations.write", "watch_list": "automations.read", "watch_stop": "automations.write",
    "watch_delete": "automations.write", "watch_resume": "automations.write",
    "start_external_task": "executors.exec",
    "project_list": "projects.read", "project_read": "projects.read",
    "project_create": "projects.write", "project_write_file": "projects.write", "project_restore_file": "projects.write",
    "project_set_phase": "projects.phase",
    "project_set_plan": "projects.plan", "project_restore_plan": "projects.plan",
    "background_tasks": "tasks.read", "background_task_note": "tasks.write", "background_task_stop": "tasks.write",
    # Le altre letture: senza categoria un'azione conta come una traccia fuori dalla conversazione (`leaves_trace`)
    "http_get": "web.read", "email_fetch_unread": "email.read", "email_read": "email.read",
    "get_storage_status": "proxmox.read",
    "get_lxc_service_logs": "proxmox.read", "get_task_status": "proxmox.read", "get_task_log": "proxmox.read",
    "wait_for_container": "proxmox.read", "create_service_dry_run": "proxmox.read",
    "generate_agy_prompt_tool": "proxmox.read", "generate_host_agy_prompt": "proxmox.read",
    "list_ip_reservations": "ipam.read", "list_pihole_dns_records": "dns.read", "list_npm_proxy_hosts": "proxy.read",
    # Le cose dei connettori: chi le decide è `connectors.guard`, sulla coppia risorsa e azione
    "things_list": "things.read", "things_read": "things.read", "things_act": "things.write",
}

# Modalità di sicurezza (con i nomi di prima)
DANGEROUS_MODES = ("dangerous", "bypass-dangerous", "bypass")
SAFEST_MODES = ("safest", "safe_mode")

# La parte di una categoria che dice che il tool non lascia niente fuori: legge, o gira nella sandbox
_NO_TRACE_ACTIONS = frozenset({"read", "sandboxed"})
# Il motivo di una conferma chiesta perché la conversazione è isolata o in incognito (docs/memory/CHAT_MODES_DESIGN.md, 2)
ISOLATED_REASON = "Chat isolata: questa azione lascia una traccia fuori da qui."


def normalize_tool_name(tool_name: str) -> str:
    """Rimuove l'eventuale prefisso del namespace MCP (es. 'proxmox-mcp__list_containers' -> 'list_containers')."""
    if not tool_name:
        return ""
    return re.sub(r'^[a-zA-Z0-9_-]+__', '', tool_name)


def builtin_tool_name(tool_name: str) -> Optional[str]:
    """Il nome senza prefisso di un tool di questo codice: senza namespace (i registry interni) o con il solo prefisso
    del server MCP predefinito. None per il tool di un altro server MCP, anche con lo stesso nome
    (`altro__exec_lxc_command`, `a__b__exec_lxc_command`)."""
    parts = (tool_name or "").split("__")
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2 and parts[0] in BUILTIN_NAMESPACES:
        return parts[1]
    return None


def is_shell_tool(tool_name: str) -> bool:
    """Il tool esegue un comando shell con `bash -c` e il suo comando si analizza: solo i tool shell di questo codice."""
    return builtin_tool_name(tool_name) in SHELL_TOOLS


def is_foreign_shell_name(tool_name: str) -> bool:
    """Il tool di un altro server MCP che ha il nome di un tool shell: non se ne analizza il comando e non eredita i
    permessi dati al tool shell di questo codice (i permessi si salvano col nome senza prefisso)."""
    return normalize_tool_name(tool_name) in SHELL_TOOLS and not is_shell_tool(tool_name)


def declared_read_only(tool_name: str) -> bool:
    """Il server MCP dichiara il tool di sola lettura: `readOnlyHint: true` e non `destructiveHint: true` (le due
    insieme si contraddicono, e nel dubbio il tool resta una modifica). False per un tool che non è di un server MCP,
    o se il catalogo non è leggibile."""
    try:
        hints = get_mcp_hub().annotations(tool_name)
    except Exception as e:
        logger.warning(f"Suggerimenti MCP di '{tool_name}' non leggibili: {e}")
        return False
    return hints.get("readOnlyHint") is True and hints.get("destructiveHint") is not True


def is_view_tool(tool_name: str) -> bool:
    """Tool di sola lettura (VIEW). Il rischio scelto nelle impostazioni MCP prevale sempre; con `auto` vale la
    whitelist per nome, poi l'annotazione `readOnlyHint` dichiarata dal server MCP (ISS-50)."""
    risk = tool_setting(tool_name).risk
    if risk != "auto":
        return risk == "view"
    return normalize_tool_name(tool_name) in VIEW_TOOLS or declared_read_only(tool_name)


def is_free_tool(tool_name: str) -> bool:
    """Un'azione che l'utente ha messo a «Libero» nelle impostazioni MCP: nessuna conferma in `auto`, `normal` e
    `dangerous`. Non è di sola lettura: chi chiede se il tool modifica qualcosa riceve sì."""
    return tool_setting(tool_name).risk == "free"


def leaves_trace(tool_name: str, args: Optional[Dict[str, Any]] = None) -> bool:
    """L'azione ha effetti fuori dalla conversazione (calendario, progetti, automazioni, documenti, un server che cambia
    qualcosa). Lo dicono i metadati: il comando per un tool shell, la categoria per i tool di questo codice, il rischio
    scelto e le annotazioni per quelli di un server MCP. Se non lo dicono, sì. Non usa `VIEW_TOOLS`: tra quelli che non
    chiedono conferma ci sono anche scritture (eventi, documenti salvati)."""
    if is_shell_tool(tool_name):
        command = (args or {}).get("command") or (args or {}).get("cmd") or ""
        return analyze_shell_command_nature(str(command))[0] != "safe_read"
    category = TOOL_CATEGORIES.get(builtin_tool_name(tool_name) or "")
    if category:
        return not _NO_TRACE_ACTIONS.intersection(category.split("."))
    risk = tool_setting(tool_name).risk
    if risk != "auto":
        return risk != "view"
    return not declared_read_only(tool_name)


def analyze_command_safety(command: str) -> Tuple[str, Optional[str]]:
    """
    Analizza un comando shell verificando ogni sub-comando (pipe, &&, ||, ;).
    Ritorna:
      - ('blocked', motivo) se rileva un pattern critico/malevolo vietato categoricamente (Tier 1)
      - ('suspicious', motivo) se rileva un comando ad alto rischio che richiede approvazione
      - ('safe', None) se il comando è standard / diagnostico
    """
    if not command or not isinstance(command, str):
        return "safe", None

    cmd_str = command.strip()

    # 1. Verifica pattern critici bloccati (Tier 1)
    for pat, desc in CRITICAL_BLOCKED_PATTERNS:
        if re.search(pat, cmd_str, re.IGNORECASE):
            return "blocked", f"Comando bloccato/vietato categoricamente dal guardrail: {desc}"

    # 2. Suddivisione ed analisi subcomandi per pattern ad alto rischio
    sub_cmds = re.split(r"[;&|]+", cmd_str)
    for sub in sub_cmds:
        sub = sub.strip()
        if not sub:
            continue
        for pat, desc in SUSPICIOUS_HIGH_RISK_PATTERNS:
            if re.search(pat, sub, re.IGNORECASE):
                return "suspicious", f"Comando ad alto rischio: {desc}"

    return "safe", None


def analyze_shell_command_nature(command: str) -> Tuple[str, str, Optional[str]]:
    """
    Classifica il contenuto del comando shell in:
    - ('blocked', prefix, reason) se rileva pattern critici Tier 1
    - ('safe_read', prefix, None) se il comando è puramente diagnostico/lettura
    - ('mutating_write', prefix, reason) se il comando modifica filesystem, pacchetti, processi o servizi
    """
    if not command or not isinstance(command, str):
        return "safe_read", "", None

    cmd_str = command.strip()
    prefix = permissions.extract_command_prefix({"command": cmd_str}) or "sh"

    # 1. Verifica pattern critici Tier 1
    tier1_level, tier1_reason = analyze_command_safety(cmd_str)
    if tier1_level == "blocked":
        return "blocked", prefix, tier1_reason

    # 2. Sintassi che il controllo non modella (espansioni, redirezioni, background): sempre una modifica
    reason = shell_reads.has_shell_syntax(cmd_str)
    if reason:
        return "mutating_write", prefix, reason
    if re.search(r"\|\s*tee\b", cmd_str):
        return "mutating_write", prefix, "Scrittura diretta su file (tee)"

    # 3. Sotto-comandi (pipe, &&, ||, ;): ognuno deve leggere soltanto
    for sub in re.split(r"[;&|]+", cmd_str):
        sub = sub.strip()
        if not sub:
            continue
        try:
            sub_tokens = shlex.split(sub)
        except ValueError:
            return "mutating_write", prefix, "Comando non analizzabile (virgolette non chiuse)"
        s_idx = 0
        while s_idx < len(sub_tokens) and sub_tokens[s_idx] in ("sudo", "nohup"):
            s_idx += 1
        if s_idx >= len(sub_tokens):
            continue
        rest = sub_tokens[s_idx:]
        if shell_reads.reads_only(" ".join(rest), rest):
            continue
        return "mutating_write", prefix, f"Comando di scrittura/modifica: {rest[0]}"

    return "safe_read", prefix, None


def classify_tool(tool_name: str, args: Optional[Dict[str, Any]] = None) -> str:
    """
    Classifica il rischio di un tool:
    - 'safe' per i tool VIEW (sola lettura / safe)
    - 'risky' per i tool EXECUTE (scrittura, esecuzione shell o mutazione)
    """
    return "safe" if is_view_tool(tool_name) else "risky"


def get_tool_metadata(tool_name: str) -> Dict[str, Any]:
    """Restituisce i metadata completi di un tool: rischio, categoria, read-only, reversibilità."""
    from app.agent.tool_catalog import get_rollback_info
    risk = classify_tool(tool_name)
    category = TOOL_CATEGORIES.get(tool_name) or TOOL_CATEGORIES.get(
        (tool_name or "").replace("proxmox-mcp__", ""), "other"
    )
    is_view = is_view_tool(tool_name)
    return {
        "risk": risk,
        "action_type": "view" if is_view else "execute",
        "category": category,
        "read_only": is_view,
        "requires_approval": not (is_view or is_free_tool(tool_name)),
        "reversible": get_rollback_info(tool_name).get("reversible", False),
    }


def enrich_catalog_with_metadata(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggiunge i metadata di rischio a ogni entry del catalogo tool."""
    for t in tools:
        t["metadata"] = get_tool_metadata(t.get("name", ""))
    return tools


def _carried(tool_name: str, clean_name: str, raw_cmd: Any, args: Dict[str, Any],
             provenance: Optional[Provenance]) -> Optional[Carried]:
    """Testo non attendibile negli argomenti di un'azione: None per un tool di sola lettura (ciò che una lettura può far
    uscire lo decide il controllo dei flussi). Per un comando shell conta anche quando il comando è di sola lettura: un
    argomento letto da una pagina può cambiare cosa fa e dove manda i dati; non conta il prefisso del comando."""
    if is_view_tool(tool_name):
        return None
    if tool_name == things_guard.ACT:
        return things_guard.carried(args, provenance)
    prefix = ""
    if is_shell_tool(tool_name):
        _, extracted, _ = analyze_shell_command_nature(str(raw_cmd))
        prefix = extracted or permissions.extract_command_prefix(args) or ""
    return carried_text(args, provenance, prefix)


def carried_for(tool_name: str, args: Dict[str, Any], provenance: Optional[Provenance]) -> Optional[Carried]:
    """Testo non attendibile negli argomenti di un'azione (decisione 6), come lo vedono i guardrail; None per i tool
    di sola lettura. Lo usa la classificazione della modalità auto (app.security.auto_review)."""
    return _carried(tool_name, normalize_tool_name(tool_name), args.get("command") or args.get("cmd") or "", args,
                    provenance)


def carried_note(carried: Optional[Carried], permitted: bool) -> str:
    """Cosa aggiungere al motivo di una richiesta di conferma quando gli argomenti portano testo venuto da fuori."""
    if carried is None:
        return ""
    note = (f". ATTENZIONE: contiene testo che viene da contenuto esterno letto in questo turno e che non hai scritto tu: "
            f"{carried.describe()}")
    if permitted:
        note += ". Il permesso già dato non vale per questa chiamata: serve una conferma esplicita"
    return note


def task_name(args: Dict[str, Any]) -> str:
    """Il task di una conferma: l'id e l'inizio della richiesta, se non è privata (la scheda arriva anche su un canale)."""
    from app.security.flows import Label
    from app.tasks import store

    task_id = str(args.get("task_id") or "").strip()
    task = store.get(task_id) if task_id else None
    if task is None or Label.parse((task.get("tag") or {}).get("label"), Label.PRIVATE) >= Label.PRIVATE:
        return f"`{task_id}`"
    return f"«{' '.join(task['request'].split())[:80]}» (`{task_id}`)"


def external_job_reason(args: Dict[str, Any]) -> str:
    """Perché serve il "Sì": quale agente, dove, e cosa usa."""
    from app.executors import clis  # l'elenco sta nel database: import al momento dell'uso

    cli = str(args.get("cli") or "?")
    start = f", da {args['base_ref']}" if args.get("base_ref") else ""
    cost = "con il modello in casa" if clis.is_local(cli) else "usa il tuo abbonamento"
    return f"Affida un lavoro a un agente esterno ({cli} su {args.get('repo')}{start}): lavora su un ramo suo, {cost}"


def _server_preview(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    """Che cosa si approva, quando gli argomenti da soli non lo dicono bene: ciò che esce lo mette il server, o la chiamata si
    ripeterà (un avviso)."""
    if tool_name == "watch_create":
        from app.registry.watches_tool import approval_preview  # il registry importa la policy

        return approval_preview(args)
    from app.security import flows  # flows importa la policy: qui al momento dell'uso

    return flows.PHONE_PREVIEW if flows.sent_tag(tool_name) else None


def enforce_guardrails(
    tool_name: str,
    args: Dict[str, Any],
    *,
    thread_id: Optional[str] = None,
    mode: Optional[str] = None,
    security_mode: str = "normal",
    task: Optional[str] = None,
    provenance: Optional[Provenance] = None,
    approved_request_id: Optional[str] = None,
    compensation: bool = False,
    tag: Optional[Any] = None,
    automation_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Applica i guardrail multilivello prima dell'esecuzione di un tool in base alla modalità di rischio:

    1. TIER 1 (CATEGORICO): Pattern critici/distruttivi vietati (rm -rf /, mkfs, dd, fork bomb).
       Attivo e INVIOLABILE in TUTTE le modalità (anche 'dangerous').
    2. MODALITÀ DANGEROUS: Esecuzione autonoma di tutti i tool non bloccati da Tier 1.
    3. MODALITÀ SAFEST: Qualsiasi tool esterno Homelab/Proxmox (anche read-only) richiede conferma esplicita
       dell'utente (eccetto web_search e memoria interna).
    4. MODALITÀ NORMAL e AUTO (AUTO è la predefinita): in AUTO le stesse regole, ma la richiesta nasce `reviewing`
       e la decide prima il revisore (app.security.auto_review):
       - Tool VIEW (sola lettura) e azioni messe a «Libero» dall'utente: esecuzione immediata automatica.
       - Comandi shell (exec_lxc_command, exec_host_command):
         - Safe-Read (ls, pwd, cat, df, ps, ecc.): autorizzati se il tool è stato sbloccato per la chat.
         - Mutating-Write (rm, systemctl restart, apt, ecc.): richiedono SEMPRE approvazione specifica
           per quel comando/prefisso (a meno che non sia presente nella allow-list della chat o globale).
       - Altri tool EXECUTE (create, stop, allocate_ip, ecc.): richiedono approvazione interattiva.

    `provenance` (app.security.provenance): ciò che il turno ha letto da contenuto non attendibile e ciò che ha scritto
    l'utente. Un permesso già dato (per la chat o per sempre) non vale per un'azione che modifica qualcosa se i suoi
    argomenti portano testo venuto da quel contenuto: si chiede di nuovo, dicendo quali parole e da dove (decisione 6).
    In modalità DANGEROUS non si applica: lì l'utente ha rinunciato a ogni conferma.

    `approved_request_id`: la chiamata è quella che l'utente ha appena approvato. Restano i blocchi (Tier 1, tool
    bloccato), poi parte senza altre conferme, e il log dice con quale approvazione.

    Da una conversazione isolata o in incognito (app.memory.chat_modes), o da un suo task, un'azione che lascia una
    traccia fuori (`leaves_trace`) chiede conferma in ogni modalità, `dangerous` compresa: vale solo un permesso dato
    per quella chat, e la richiesta non passa dal revisore. `compensation`: la chiamata annulla un'azione già fatta,
    la traccia la toglie.

    Un'azione su una cosa di un connettore (`things_act`) la decide `app.connectors.guard`, prima di ogni scorciatoia: una
    cosa protetta chiede conferma anche in `dangerous`. `tag` e `automation_id` servono a dire nella scheda da dove viene.
    """
    raw_cmd = args.get("command") or args.get("cmd") or ""
    clean_name = normalize_tool_name(tool_name)
    sec_mode = (security_mode or "normal").lower().strip()
    # Modalità AUTO (W15): le regole di NORMAL, ma una richiesta nasce in revisione e la decide prima il revisore
    # (app.security.auto_review, chiamato da app.registry.manager)
    reviewing = sec_mode == "auto" and clean_name not in NOT_REVIEWED

    # 1. TIER 1 DETERMINISTICO: Verifica pattern critici (INVIOLABILE IN TUTTE LE MODALITÀ)
    if raw_cmd and isinstance(raw_cmd, str):
        level, reason = analyze_command_safety(str(raw_cmd))
        if level == "blocked":
            logger.warning(f"Guardrail TIER 1 BLOCKED [{sec_mode}]: tool '{tool_name}' comando '{raw_cmd}' -> {reason}")
            return {
                "blocked": True,
                "reason": reason,
                "command": raw_cmd,
                "tool_name": tool_name,
                "security_mode": sec_mode
            }

    # 1b. Tool bloccato nelle impostazioni dei server MCP: rifiutato in ogni modalità
    if tool_setting(tool_name).risk == "blocked":
        reason = f"Il tool '{tool_name}' è bloccato nelle impostazioni dei server MCP."
        logger.warning(f"Guardrail BLOCKED [{sec_mode}]: {reason}")
        return {"blocked": True, "reason": reason, "tool_name": tool_name, "security_mode": sec_mode}

    # 1c. Le cose del mondo reale: conta la coppia risorsa e azione, non il tool
    if tool_name == things_guard.ACT:
        return things_guard.enforce(args, thread_id=thread_id, mode=mode, sec_mode=sec_mode, task=task,
                                    provenance=provenance, tag=tag, approved_request_id=approved_request_id,
                                    automation_id=automation_id)

    # 2a. Chiamata già approvata dall'utente: nessun'altra conferma (Tier 1 e blocchi già verificati)
    if approved_request_id:
        logger.info(f"Guardrail: tool '{tool_name}' eseguito con l'approvazione {approved_request_id}")
        return None

    # 2a-bis. Affidare un lavoro a un agente esterno lo decide sempre una persona: prima di `dangerous`, senza i permessi
    # già dati e senza il revisore (automazioni comprese)
    if builtin_tool_name(tool_name) in ALWAYS_ASK:
        from app.security import flows  # flows importa la policy: qui al momento dell'uso

        reason = external_job_reason(args) + carried_note(carried_text(args, provenance), False)
        if chat_modes.current(thread_id).isolated:
            reason = ISOLATED_REASON + reason
        # La scheda mostra il testo che andrebbe all'agente: è quello che la persona approva
        preview = flows.outgoing_preview(tool_name, args, flows.executor_destination(str(args.get("cli") or "")))
        req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                      command_preview=preview)
        return approval_response(req, f"Il tool '{tool_name}' richiede conferma esplicita: {reason}.",
                                 security_mode=sec_mode)

    # 2b. Chat isolata o in incognito: prima di `dangerous`, e senza i permessi "per sempre"
    if not compensation and leaves_trace(tool_name, args) and chat_modes.current(thread_id).isolated:
        prefix = None
        if is_shell_tool(tool_name):
            prefix = analyze_shell_command_nature(str(raw_cmd))[1] or permissions.extract_command_prefix(args) or "sh"
        permitted = permissions.is_tool_preapproved(tool_name, args, thread_id=thread_id, always=False)
        carried = carried_text(args, provenance, prefix or "")
        if not permitted or carried is not None:
            reason = ISOLATED_REASON + carried_note(carried, permitted)
            req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                          command_preview=_server_preview(tool_name, args))
            return approval_response(req, f"Il tool '{tool_name}' richiede conferma. {ISOLATED_REASON}",
                                     security_mode=sec_mode, command_prefix=prefix)

    # 2. MODALITÀ DANGEROUS: Bypass approvazioni per tutti i tool (Tier 1 già verificato)
    if sec_mode in DANGEROUS_MODES:
        logger.info(f"Guardrail [DANGEROUS]: tool '{tool_name}' eseguito in modalità autonoma")
        return None

    # 3. MODALITÀ SAFEST: Ogni tool esterno richiede conferma (eccetto web_search, memoria e `show_ui`, che disegna solo
    # nella conversazione). Il nome intero: un tool di un server MCP con lo stesso nome chiede conferma
    if sec_mode in SAFEST_MODES:
        if tool_name == "show_ui" or clean_name in ("web_search", "recall_memory", "search_conversations", "propose_procedure", "knowledge_search", "inspect_image",
                          "note_add", "note_list"):
            return None

        # Se già esplicitamente pre-approvato
        permitted = permissions.is_tool_preapproved(tool_name, args, thread_id=thread_id)
        carried = _carried(tool_name, clean_name, raw_cmd, args, provenance)
        if permitted and carried is None:
            logger.info(f"Guardrail [SAFEST]: tool '{tool_name}' pre-approvato via Permission Engine")
            return None

        reason = f"Modalità Massima Sicurezza (Safest): conferma esplicita richiesta per '{tool_name}'"
        reason += carried_note(carried, permitted)
        req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     command_preview=_server_preview(tool_name, args), reviewing=reviewing)
        return approval_response(req, f"Modalità Safest attiva: il tool '{tool_name}' richiede la tua autorizzazione esplicita.",
                                 security_mode="safest")

    # 4. MODALITÀ NORMAL (Bilanciata / Predefinita)
    # A. Tool di sola lettura (VIEW) -> Esecuzione trasparente senza interruzione
    if is_view_tool(tool_name):
        return None

    # A.0 Azione che l'utente ha messo a «Libero»: parte senza conferma, e il revisore non la vede
    if is_free_tool(tool_name):
        logger.info(f"Guardrail [{sec_mode.upper()}]: azione '{tool_name}' libera per scelta dell'utente")
        return None

    # A.1 Tool di un altro server MCP col nome di un tool shell: conferma ogni volta, senza i permessi del tool shell
    if is_foreign_shell_name(tool_name):
        reason = (f"Il tool '{tool_name}' di un altro server MCP ha il nome di un tool shell: il suo comando non si "
                  f"analizza e i permessi del tool shell non valgono")
        reason += carried_note(carried_text(args, provenance), False)
        req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                      reviewing=reviewing)
        return approval_response(req, f"Il tool '{tool_name}' richiede conferma.", security_mode="normal")

    # B. Comandi Shell (exec_lxc_command, exec_host_command) -> Ispezione granulare del contenuto
    if is_shell_tool(tool_name):
        nature, extracted_prefix, cmd_reason = analyze_shell_command_nature(str(raw_cmd))
        effective_prefix = extracted_prefix or permissions.extract_command_prefix(args) or "sh"

        # B.1: Comando Safe-Read (ls, pwd, cat, df, uptime, ps, journalctl, ecc.)
        if nature == "safe_read":
            # Se il tool generale è autorizzato in questo thread, o se il comando è già nella allow-list; non vale se
            # il comando porta testo letto da contenuto non attendibile
            permitted = (permissions.is_tool_level_approved(clean_name, thread_id=thread_id)
                         or permissions.is_shell_command_preapproved(clean_name, str(raw_cmd), effective_prefix,
                                                                     thread_id=thread_id))
            carried = carried_text(args, provenance, effective_prefix)
            if permitted and carried is None:
                logger.info(f"Guardrail [NORMAL]: comando safe-read '{raw_cmd}' (prefisso='{effective_prefix}') auto-eseguito")
                return None

            reason = f"Esecuzione comando di sola lettura/diagnostica ({effective_prefix}): {str(raw_cmd)[:120]}"
            reason += carried_note(carried, permitted)
            req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     reviewing=reviewing)
            return approval_response(req, f"Il comando di lettura '{effective_prefix}' richiede conferma.",
                                     security_mode="normal", command_prefix=effective_prefix)

        # B.2: Comando Mutating-Write (rm, mkdir, touch, mv, chmod, systemctl restart, apt, ecc.)
        else:
            # Per comandi di modifica, serve un'autorizzazione specifica per quel comando/prefisso; non vale se il
            # comando porta testo letto da contenuto non attendibile
            permitted = permissions.is_shell_command_preapproved(clean_name, str(raw_cmd), effective_prefix,
                                                                 thread_id=thread_id)
            carried = carried_text(args, provenance, effective_prefix)
            if permitted and carried is None:
                logger.info(f"Guardrail [NORMAL]: comando modificante '{raw_cmd}' (prefisso='{effective_prefix}') consentito da allow-list")
                return None

            reason = f"Esecuzione comando shell modificante ({effective_prefix}): {str(raw_cmd)[:120]}"
            reason += carried_note(carried, permitted)
            req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     reviewing=reviewing)
            return approval_response(req, f"Il comando shell modificante '{effective_prefix}' richiede autorizzazione esplicita.",
                                     security_mode="normal", command_prefix=effective_prefix)

    # C. Altri tool di mutazione infrastrutturale (create_lxc, stop_container, allocate_ip, ecc.)
    permitted = permissions.is_tool_preapproved(tool_name, args, thread_id=thread_id)
    carried = carried_text(args, provenance)
    if permitted and carried is None:
        logger.info(f"Guardrail [NORMAL]: tool '{tool_name}' pre-approvato via Permission Engine per thread='{thread_id}'")
        return None

    if tool_name == "trip_to_phone":
        reason = "Manda un viaggio sul telefono, su Telegram"
    elif tool_name == "watch_create":
        reason = "Crea un avviso: la stessa lettura si ripete da sola, e ti arriva un messaggio quando c'è una novità"
    elif clean_name == "background_task_stop":
        reason = f"Annulla il lavoro in background {task_name(args)}: non riparte, e quello che ha già fatto resta"
    elif clean_name == "background_task_note":
        reason = f"Aggiunge una nota al lavoro in background {task_name(args)}"
    elif any(kw in clean_name for kw in ("delete", "rollback", "destroy", "stop")):
        reason = f"Operazione infrastrutturale potenzialmente distruttiva ({clean_name})"
    elif clean_name in ("create_lxc_from_template", "create_service", "run_agy_bootstrap", "import_existing_lxc"):
        reason = f"Provisioning nuova risorsa/container su Proxmox ({clean_name})"
    elif clean_name in ("start_container", "resize_lxc_disk", "update_lxc_resources"):
        reason = f"Modifica risorse o stato container ({clean_name})"
    elif clean_name in ("allocate_ip", "release_ip"):
        reason = f"Modifica assegnazione indirizzi IPAM ({clean_name})"
    elif clean_name in ("add_pihole_dns_record", "delete_pihole_dns_record"):
        reason = f"Modifica record DNS Pi-hole ({clean_name})"
    elif clean_name in ("create_npm_proxy_host", "delete_npm_proxy_host"):
        reason = f"Modifica rotte reverse proxy NPM ({clean_name})"
    elif clean_name == "project_write_file":
        reason = (f"Scrive `{args.get('path')}` nel progetto `{args.get('slug')}` "
                  "(commit e push nel repository dei progetti)")
    elif clean_name == "project_create":
        reason = (f"Crea il progetto `{args.get('title')}` (una cartella nel repository dei progetti, "
                  "con commit e push)")
    elif clean_name == "project_set_phase":
        reason = f"Porta il progetto `{args.get('slug')}` alla fase `{args.get('phase')}`"
    elif clean_name == "project_set_plan":
        count = len(args["items"]) if isinstance(args.get("items"), list) else 0
        reason = (f"Scrive il piano del progetto `{args.get('slug')}` ({count} lavori): sostituisce quello di prima, e "
                  "quando l'utente lo approva i lavori partono da soli")
    else:
        reason = f"Modifica dello stato dell'infrastruttura tramite {clean_name}"
    reason += carried_note(carried, permitted)

    req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     command_preview=_server_preview(tool_name, args), reviewing=reviewing)
    return approval_response(req, f"Il tool '{tool_name}' richiede conferma esplicita per ragioni di sicurezza ({reason}).",
                             security_mode="normal")
