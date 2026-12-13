"""Policy di sicurezza dei tool: classificazione del rischio, analisi dei comandi shell e decisione.

`enforce_guardrails` decide, prima di ogni esecuzione, se un tool è bloccato, eseguibile o da approvare
secondo la modalità di sicurezza; le richieste di approvazione sono gestite da `approvals`.
"""

import logging
import re
import shlex
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.mcp.hub import get_mcp_hub
from app.mcp.store import tool_setting
from app.security import permissions
from app.security.approvals import approval_response, create_approval_request
from app.security.auto_review import NOT_REVIEWED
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
    # Proxmox / Container inspection
    "list_containers", "get_container_status", "get_storage_status",
    "list_templates", "list_lxc_snapshots", "get_lxc_service_logs",
    "get_task_status", "get_task_log", "wait_for_container",
    "generate_agy_prompt_tool", "generate_host_agy_prompt", "create_service_dry_run",

    # Rete & DNS / Proxy inspection
    "list_ip_reservations", "list_pihole_dns_records", "list_npm_proxy_hosts",

    # Conoscenza, Memoria & Web
    "web_search", "http_get", "recall_memory", "search_conversations", "propose_procedure", "knowledge_search", "inspect_image",

    # Email & Briefing (Milestone M2 & M4)
    "email_fetch_unread", "email_create_draft", "save_briefing_artifact", "save_artifact", "save_report",

    # Automations & Loops (Inspection / Read-only)
    "list_automation_templates", "list_automations", "get_automation_details",

    # Calendario ed Eventi
    "calendar_list_calendars", "calendar_list_events", "calendar_get_event",
    "calendar_create_event", "calendar_update_event", "calendar_check_availability",

    # Progetti (T4A_CONTRACT, punto 5)
    "project_list", "project_read",
}

# --- Comandi shell di sola lettura (Safe-Read) ---------------------------------------------------------
# I comandi di `exec_lxc_command` / `exec_host_command` girano con `bash -c`. Un comando è di sola lettura solo se ogni
# sotto-comando (separato da ; & |) è un comando di questa lista con argomenti che non scrivono, non cancellano e non
# eseguono altro. Controllo deterministico (sicurezza): nel dubbio il comando è una modifica e si chiede.

# Sintassi con cui un comando ne esegue un altro dentro gli argomenti o su più righe: sostituzione di comando $( ) e
# `...`, sostituzione di processo <( ) >( ), here-doc / here-string, a capo, barra finale (continuazione di riga)
_SHELL_EXECUTION_SYNTAX = re.compile(r"\$\(|`|<\(|>\(|<<|[\r\n]|\\$")

# Comandi che leggono soltanto, con qualunque argomento
SAFE_READ_COMMAND_ROOTS = {
    "ls", "dir", "pwd", "cat", "head", "tail", "more",
    "grep", "egrep", "fgrep", "wc", "diff", "cmp",
    "df", "du", "free", "uptime", "vmstat", "iostat",
    "ps", "pstree", "pgrep",
    "uname", "id", "whoami", "w", "who", "last",
    "netstat", "ping", "traceroute", "tracepath", "dig", "nslookup", "host",
    "lscpu", "lspci", "lsusb", "lsblk", "arch", "which", "whereis", "type", "stat", "pveversion", "lsmod",
}

# Comandi di sola lettura salvo alcune opzioni: (opzioni lunghe vietate, come prefissi; lettere vietate nelle opzioni
# corte, anche raggruppate come `-Tc`)
SAFE_READ_UNLESS = {
    "journalctl": (("--vacuum", "--rotate", "--flush", "--sync", "--relinquish-var", "--smart-relinquish-var",
                    "--setup-keys", "--update-catalog"), ""),
    "dmesg": (("--clear", "--read-clear", "--console-off", "--console-on", "--console-level"), "cCDEn"),
    "ss": (("--kill",), "K"),
    "sensors": (("--set",), "s"),
    "file": (("--compile",), "C"),
    "lshw": (("-dump",), ""),
    "dmidecode": (("--dump-bin",), ""),
}

_IP_OPTIONS = {"-br", "-brief", "-4", "-6", "-s", "-stats", "-statistics", "-d", "-details", "-c", "-color", "-j",
               "-json", "-p", "-pretty", "-o", "-oneline", "-h", "-human"}
_IP_OBJECTS = {"addr", "a", "address", "link", "l", "route", "r", "ro", "neigh", "n", "neighbor", "neighbour", "rule",
               "ru"}
_IP_READ_VERBS = {"show", "list", "ls", "lst", "get"}
_IP_WRITE_VERBS = {"add", "del", "delete", "flush", "set", "change", "replace", "append", "prepend", "save", "restore",
                   "up", "down"}


def _ip_reads(args: List[str]) -> bool:
    """`ip [opzioni] <oggetto> [show|list|get ...]`: le opzioni note (niente `-batch`, `-force`, `-netns`), un oggetto
    da leggere e, se c'è, un verbo di lettura; nessun verbo che modifica in tutto il comando."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] not in _IP_OPTIONS:
            return False
        i += 1
    if i >= len(args) or args[i] not in _IP_OBJECTS:
        return False
    rest = args[i + 1:]
    if rest and rest[0] not in _IP_READ_VERBS:
        return False
    return not any(t.lower() in _IP_WRITE_VERBS for t in rest)


def _route_reads(args: List[str]) -> bool:
    """`route` che stampa la tabella: solo opzioni (`-n`, `-e`...), nessun `add` / `del`."""
    return all(t.startswith("-") for t in args)


def _ifconfig_reads(args: List[str]) -> bool:
    """`ifconfig`, `ifconfig -a`, `ifconfig eth0`: al più un'interfaccia, nessun indirizzo né `up` / `down`."""
    positional = [t for t in args if not t.startswith("-")]
    return all(t in ("-a", "-s", "-v") for t in args if t.startswith("-")) and len(positional) <= 1


def _hostname_reads(args: List[str]) -> bool:
    """`hostname` e le sue opzioni di lettura; un argomento lo cambierebbe, `-F` / `-b` lo impostano."""
    return all(t.startswith("-") and t not in ("-F", "--file", "-b", "--boot") for t in args)


def _date_reads(args: List[str]) -> bool:
    """`date`, `date +%F`, `date -u -I`: nessun `-s` / `--set`, nessun argomento che non sia un formato `+...`."""
    allowed = ("-u", "--utc", "--universal", "-R", "--rfc-email", "-I", "--iso-8601")
    return all(t.startswith("+") or t in allowed or t.startswith(("--iso-8601=", "--rfc-3339=")) for t in args)


def _timedatectl_reads(args: List[str]) -> bool:
    verbs = [t for t in args if not t.startswith("-")]
    return not verbs or verbs[0] in ("status", "show", "list-timezones", "timesync-status", "show-timesync")


_GIT_READ = {"status", "log", "diff", "show", "rev-parse"}
_GIT_BRANCH_LIST = {"-a", "-r", "-v", "-vv", "--list", "--all", "--remotes", "--show-current", "--verbose"}


def _git_reads(args: List[str]) -> bool:
    """`git [-C dir] [--no-pager] status|log|diff|show|rev-parse` senza `--output` / `--ext-diff`, o `git branch` che
    elenca. Niente `-c chiave=valore`: può impostare un pager o un comando da eseguire."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            i += 2
        elif args[i] == "--no-pager":
            i += 1
        else:
            return False
    if i >= len(args):
        return False
    sub, rest = args[i], args[i + 1:]
    if sub == "branch":
        return all(t in _GIT_BRANCH_LIST for t in rest)
    if sub not in _GIT_READ:
        return False
    return not any(t.startswith(("--output", "--ext-diff")) for t in rest)


_NVIDIA_READ = re.compile(r"^(-q|--query|-x|--xml-format|-L|--list-gpus|-i|--id=[\w:.-]+|-d|--display=[\w,]+|"
                          r"--query-[\w-]+=[\w.,]+|--format=[\w,-]+|[A-Z_,]+|\d+)$")


def _nvidia_reads(args: List[str]) -> bool:
    """`nvidia-smi` che legge (`-q`, `-L`, `--query-gpu=...`): niente reset, limiti di potenza, modalità."""
    return all(_NVIDIA_READ.match(t) for t in args)


SAFE_READ_CHECKS: Dict[str, Callable[[List[str]], bool]] = {
    "ip": _ip_reads, "route": _route_reads, "ifconfig": _ifconfig_reads, "hostname": _hostname_reads,
    "date": _date_reads, "timedatectl": _timedatectl_reads, "git": _git_reads, "nvidia-smi": _nvidia_reads,
    "zpool": lambda a: bool(a) and a[0] in ("status", "list", "iostat"),
    "zfs": lambda a: bool(a) and a[0] in ("list", "get"),
}

SAFE_SUBCOMMAND_PREFIXES = [
    (r"^systemctl\s+(status|is-active|is-enabled|is-failed|cat)\b", "systemctl status"),
    (r"^service\s+\S+\s+status\b", "service status"),
    (r"^pct\s+(list|status|config)\b", "pct status"),
    (r"^qm\s+(list|status|config)\b", "qm status"),
    (r"^docker\s+(ps|logs|inspect|version|info)\b", "docker inspect/logs"),
]


def _forbidden_option(args: List[str], long_prefixes: Tuple[str, ...], short_letters: str) -> bool:
    for t in args:
        if long_prefixes and t.startswith(long_prefixes):
            return True
        if short_letters and t.startswith("-") and not t.startswith("--") and set(t[1:]) & set(short_letters):
            return True
    return False


def _reads_only(tokens: List[str]) -> bool:
    """Un sotto-comando già diviso in parole (senza `sudo` / `nohup` davanti) che legge soltanto."""
    first, args = tokens[0].lower(), tokens[1:]
    if first in SAFE_READ_COMMAND_ROOTS:
        return True
    if first in SAFE_READ_UNLESS:
        return not _forbidden_option(args, *SAFE_READ_UNLESS[first])
    check = SAFE_READ_CHECKS.get(first)
    return bool(check and check(args))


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
    "python_interpreter": "code.sandboxed", "web_search": "web.read",
    "recall_memory": "memory.read", "search_conversations": "memory.read", "propose_procedure": "memory.propose", "knowledge_search": "kb.read", "inspect_image": "vision.read",
    "list_automation_templates": "automations.read", "list_automations": "automations.read",
    "get_automation_details": "automations.read", "create_automation_from_template": "automations.write",
    "create_custom_automation": "automations.write", "trigger_automation_run": "automations.exec",
    "calendar_list_calendars": "calendar.read", "calendar_list_events": "calendar.read",
    "calendar_get_event": "calendar.read", "calendar_check_availability": "calendar.read",
    "calendar_create_event": "calendar.write", "calendar_update_event": "calendar.write",
    "calendar_delete_event": "calendar.destructive",
    "calendar_create_calendar": "calendar.write", "calendar_update_calendar": "calendar.write",
    "calendar_delete_calendar": "calendar.destructive", "calendar_import_feed": "calendar.write",
    "start_external_task": "executors.exec",
    "project_list": "projects.read", "project_read": "projects.read",
    "project_create": "projects.write", "project_write_file": "projects.write", "project_restore_file": "projects.write",
    "project_set_phase": "projects.phase",
    "project_set_plan": "projects.plan", "project_restore_plan": "projects.plan",
}


def normalize_tool_name(tool_name: str) -> str:
    """Rimuove l'eventuale prefisso del namespace MCP (es. 'proxmox-mcp__list_containers' -> 'list_containers')."""
    if not tool_name:
        return ""
    return re.sub(r'^[a-zA-Z0-9_-]+__', '', tool_name)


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

    # 2. Sintassi che esegue altri comandi dentro gli argomenti o su più righe: sempre una modifica
    if _SHELL_EXECUTION_SYNTAX.search(cmd_str):
        return "mutating_write", prefix, "Sostituzione di comando, here-doc o comando su più righe"

    # 3. Rileva redirezioni a file (output write): >, >>, | tee
    if re.search(r"(?:>{1,2}\s*\S+|\|\s*tee\b)", cmd_str):
        return "mutating_write", prefix, "Redirezione di output o scrittura diretta su file"

    # 4. Suddivisione in sub-comandi (chained pipe, &&, ||, ;): ognuno deve leggere soltanto
    for sub in re.split(r"[;&|]+", cmd_str):
        sub = sub.strip()
        if not sub:
            continue
        if any(re.search(pat, sub, re.IGNORECASE) for pat, _ in SAFE_SUBCOMMAND_PREFIXES):
            continue
        try:
            sub_tokens = shlex.split(sub)
        except Exception:
            sub_tokens = sub.split()
        s_idx = 0
        while s_idx < len(sub_tokens) and sub_tokens[s_idx].lower() in ("sudo", "nohup"):
            s_idx += 1
        if s_idx >= len(sub_tokens):
            continue
        if _reads_only(sub_tokens[s_idx:]):
            continue
        return "mutating_write", prefix, f"Comando di scrittura/modifica: {sub_tokens[s_idx].lower()}"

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
        "requires_approval": not is_view,
        "reversible": get_rollback_info(tool_name).get("reversible", False),
    }


def enrich_catalog_with_metadata(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggiunge i metadata di rischio a ogni entry del catalogo tool."""
    for t in tools:
        t["metadata"] = get_tool_metadata(t.get("name", ""))
    return tools


def _carried(tool_name: str, clean_name: str, raw_cmd: Any, args: Dict[str, Any],
             provenance: Optional[Provenance]) -> Optional[Carried]:
    """Testo non attendibile negli argomenti di un'azione che modifica qualcosa; None per le letture (un tool di sola
    lettura, un comando shell di sola lettura): ciò che una lettura può far uscire lo decide il controllo dei flussi."""
    if is_view_tool(tool_name):
        return None
    prefix = ""
    if clean_name in ("exec_lxc_command", "exec_host_command"):
        nature, extracted, _ = analyze_shell_command_nature(str(raw_cmd))
        if nature == "safe_read":
            return None
        prefix = extracted or permissions.extract_command_prefix(args) or ""
    return carried_text(args, provenance, prefix)


def carried_for(tool_name: str, args: Dict[str, Any], provenance: Optional[Provenance]) -> Optional[Carried]:
    """Testo non attendibile negli argomenti di un'azione che modifica qualcosa (decisione 6), come lo vedono i
    guardrail; None per le letture. Lo usa la classificazione della modalità auto (app.security.auto_review)."""
    return _carried(tool_name, normalize_tool_name(tool_name), args.get("command") or args.get("cmd") or "", args,
                    provenance)


def _carried_note(carried: Optional[Carried], permitted: bool) -> str:
    """Cosa aggiungere al motivo di una richiesta di conferma quando gli argomenti portano testo venuto da fuori."""
    if carried is None:
        return ""
    note = (f". ATTENZIONE: contiene testo che viene da contenuto esterno letto in questo turno e che non hai scritto tu: "
            f"{carried.describe()}")
    if permitted:
        note += ". Il permesso già dato non vale per questa chiamata: serve una conferma esplicita"
    return note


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
       - Tool VIEW (sola lettura): esecuzione immediata automatica.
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

    # 2a. Chiamata già approvata dall'utente: nessun'altra conferma (Tier 1 e blocchi già verificati)
    if approved_request_id:
        logger.info(f"Guardrail: tool '{tool_name}' eseguito con l'approvazione {approved_request_id}")
        return None

    # 2. MODALITÀ DANGEROUS: Bypass approvazioni per tutti i tool (Tier 1 già verificato)
    if sec_mode in ("dangerous", "bypass-dangerous", "bypass"):
        logger.info(f"Guardrail [DANGEROUS]: tool '{tool_name}' eseguito in modalità autonoma")
        return None

    # 3. MODALITÀ SAFEST: Ogni tool esterno richiede conferma (eccetto web_search e memoria)
    if sec_mode in ("safest", "safe_mode"):
        if clean_name in ("web_search", "recall_memory", "search_conversations", "propose_procedure", "knowledge_search", "inspect_image"):
            return None

        # Se già esplicitamente pre-approvato
        permitted = permissions.is_tool_preapproved(tool_name, args, thread_id=thread_id)
        carried = _carried(tool_name, clean_name, raw_cmd, args, provenance)
        if permitted and carried is None:
            logger.info(f"Guardrail [SAFEST]: tool '{tool_name}' pre-approvato via Permission Engine")
            return None

        reason = f"Modalità Massima Sicurezza (Safest): conferma esplicita richiesta per '{tool_name}'"
        reason += _carried_note(carried, permitted)
        req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     reviewing=reviewing)
        return approval_response(req, f"Modalità Safest attiva: il tool '{tool_name}' richiede la tua autorizzazione esplicita.",
                                 security_mode="safest")

    # 4. MODALITÀ NORMAL (Bilanciata / Predefinita)
    # A. Tool di sola lettura (VIEW) -> Esecuzione trasparente senza interruzione
    if is_view_tool(tool_name):
        return None

    # B. Comandi Shell (exec_lxc_command, exec_host_command) -> Ispezione granulare del contenuto
    if clean_name in ("exec_lxc_command", "exec_host_command"):
        nature, extracted_prefix, cmd_reason = analyze_shell_command_nature(str(raw_cmd))
        effective_prefix = extracted_prefix or permissions.extract_command_prefix(args) or "sh"

        # B.1: Comando Safe-Read (ls, pwd, cat, df, uptime, ps, journalctl, git status, ecc.)
        if nature == "safe_read":
            # Se il tool generale è autorizzato in questo thread, o se il comando è già nella allow-list
            if permissions.is_tool_level_approved(clean_name, thread_id=thread_id) or permissions.is_command_preapproved(clean_name, effective_prefix, thread_id=thread_id):
                logger.info(f"Guardrail [NORMAL]: comando safe-read '{raw_cmd}' (prefisso='{effective_prefix}') auto-eseguito")
                return None

            reason = f"Esecuzione comando di sola lettura/diagnostica ({effective_prefix}): {str(raw_cmd)[:120]}"
            req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     reviewing=reviewing)
            return approval_response(req, f"Il comando di lettura '{effective_prefix}' richiede conferma.",
                                     security_mode="normal", command_prefix=effective_prefix)

        # B.2: Comando Mutating-Write (rm, mkdir, touch, mv, chmod, systemctl restart, apt, ecc.)
        else:
            # Per comandi di modifica, serve un'autorizzazione specifica per quel comando/prefisso; non vale se il
            # comando porta testo letto da contenuto non attendibile
            permitted = permissions.is_command_preapproved(clean_name, effective_prefix, thread_id=thread_id)
            carried = carried_text(args, provenance, effective_prefix)
            if permitted and carried is None:
                logger.info(f"Guardrail [NORMAL]: comando modificante '{raw_cmd}' (prefisso='{effective_prefix}') consentito da allow-list")
                return None

            reason = f"Esecuzione comando shell modificante ({effective_prefix}): {str(raw_cmd)[:120]}"
            reason += _carried_note(carried, permitted)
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

    if any(kw in clean_name for kw in ("delete", "rollback", "destroy", "stop")):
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
    elif clean_name == "start_external_task":
        reason = (f"Affida un lavoro a un agente esterno ({args.get('cli')} su {args.get('repo')}): "
                  "lavora su un ramo suo e usa il tuo abbonamento")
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
    reason += _carried_note(carried, permitted)

    req = create_approval_request(tool_name, args, thread_id=thread_id, mode=mode, risk_reason=reason, task=task,
                                     reviewing=reviewing)
    return approval_response(req, f"Il tool '{tool_name}' richiede conferma esplicita per ragioni di sicurezza ({reason}).",
                             security_mode="normal")
