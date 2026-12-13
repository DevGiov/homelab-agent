"""Comandi shell di sola lettura (Safe-Read) per `exec_lxc_command` / `exec_host_command`, che girano con `bash -c`.

Controllo deterministico di sicurezza, chiuso per difetto: un comando è una lettura solo se ogni sotto-comando
(separato da `;`, `&&`, `||`, `|`) è un comando di questo modulo con argomenti che la sua lista ammette. Tutto il resto è
una modifica e si chiede conferma. Meglio una conferma in più che una scrittura approvata.

- **Sintassi della shell che il controllo non modella** (`has_shell_syntax`): ogni `$` (sostituzione di comando,
  espansione di parametri, quoting ANSI-C e di locale), backtick, `{` e `}` (brace expansion), `(` e `)` (subshell,
  definizione di funzione `ls () ( ... ); ls`, sostituzione di processo), ogni redirezione `<` / `>` (anche
  `< /dev/tcp/host/porta`, che apre una connessione), here-doc, a capo, barra finale, `&` singolo (in background). Con questa sintassi le parole
  che il comando riceve non sono quelle scritte, quindi nessuna lista vale.
- **Comandi liberi** (`FREE_READS`): nessuna opzione scrive, cancella, esegue o manda dati fuori.
- **Comandi con una lista di opzioni ammesse** (`OPTION_RULES`): ogni opzione deve essere nella lista, scritta per intero
  (un'abbreviazione GNU come `--rot` non vale), anche nella forma attaccata (`-n50`, `--lines=50`); un'opzione
  sconosciuta rende il comando una modifica. Niente caratteri jolly (`*?[`) negli argomenti: diventerebbero nomi di file
  che possono cominciare con `-`.
- **Rete**: `dig`, `host`, `nslookup`, `ping`, `traceroute`, `tracepath` solo verso un nome o un indirizzo, senza un
  server scelto (`@server`, il secondo argomento di `host` / `nslookup`), file di query, flood, intervalli o payload.
- **git** non è mai una lettura: anche `git status` / `diff` / `log` eseguono comandi della configurazione del
  repository (core.fsmonitor, diff.external, textconv, gpg.program).
"""
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, FrozenSet, List, Optional

# Sintassi che fa ricevere al comando parole diverse da quelle scritte, o che esegue altro (vedi il docstring)
_SHELL_SYNTAX = re.compile(r"[$`{}()<>\r\n]|\\$")
# Un `&` che non fa parte di `&&`: il sotto-comando prima va in background
_BACKGROUND = re.compile(r"(?<!&)&(?!&)")
_GLOB = re.compile(r"[*?\[]")
_OPTIONAL_VALUE = re.compile(r"^([+-]?\d+|all)$")


def has_shell_syntax(command: str) -> Optional[str]:
    """Il motivo per cui il comando non si può analizzare come lettura, o None."""
    if _SHELL_SYNTAX.search(command):
        return "Espansioni della shell, redirezioni, here-doc o comando su più righe"
    if _BACKGROUND.search(command):
        return "Comando in background (&)"
    return None


# Comandi che leggono soltanto, con qualunque argomento
FREE_READS = frozenset({
    "ls", "dir", "pwd", "cat", "head", "tail", "more",
    "grep", "egrep", "fgrep", "wc", "diff", "cmp",
    "df", "du", "free", "uptime", "vmstat", "iostat",
    "ps", "pstree", "pgrep",
    "uname", "id", "whoami", "w", "who", "last",
    "netstat",
    "lscpu", "lspci", "lsusb", "lsblk", "arch", "which", "whereis", "type", "stat", "pveversion", "lsmod",
})


@dataclass(frozen=True)
class Options:
    """Le opzioni ammesse di un comando. `flags`: lettere corte senza valore (raggruppabili, `-tulpn`). `short_values`:
    lettere corte con un valore (attaccato `-n50` o separato `-n 50`). `long_flags` / `long_values`: opzioni lunghe
    esatte, senza o con valore (`--lines=50` o `--lines 50`). `positionals`: quanti argomenti al massimo (None =
    quanti si vuole); `positional`: il controllo di ognuno."""
    flags: str = ""
    short_values: str = ""
    long_flags: FrozenSet[str] = field(default_factory=frozenset)
    long_values: FrozenSet[str] = field(default_factory=frozenset)
    positionals: Optional[int] = None
    positional: Optional[Callable[[str], bool]] = None
    # Opzioni con un valore facoltativo (`journalctl -n` / `--lines`): il valore è attaccato (`-n50`, `--lines=50`) o è
    # la parola dopo solo se è un numero o `all`; altrimenti l'opzione è senza valore e la parola dopo si controlla da
    # sola (`journalctl -n --vacuum-time=1s` non è una lettura)
    optional_values: str = ""
    optional_long: FrozenSet[str] = field(default_factory=frozenset)
    min_positionals: int = 0


def _parse(args: List[str], spec: Options) -> Optional[List[str]]:
    """Gli argomenti posizionali se ogni opzione è ammessa, altrimenti None."""
    positionals: List[str] = []
    i = 0

    def optional_value_next() -> bool:
        return i < len(args) and bool(_OPTIONAL_VALUE.match(args[i]))

    while i < len(args):
        token = args[i]
        i += 1
        if _GLOB.search(token):
            return None
        if token == "--":
            positionals.extend(args[i:])
            break
        if token.startswith("--"):
            name, eq, _ = token.partition("=")
            if name in spec.long_flags and not eq:
                continue
            if name in spec.optional_long:
                if not eq and optional_value_next():
                    i += 1
                continue
            if name in spec.long_values:
                if not eq:
                    if i >= len(args):
                        return None
                    i += 1
                continue
            return None
        if token.startswith("-") and len(token) > 1:
            letters = token[1:]
            for pos, letter in enumerate(letters):
                if letter in spec.flags:
                    continue
                if letter in spec.optional_values:
                    if pos == len(letters) - 1 and optional_value_next():
                        i += 1
                    break  # il resto della parola, se c'è, è il valore
                if letter in spec.short_values:
                    if pos == len(letters) - 1:  # valore separato
                        if i >= len(args):
                            return None
                        i += 1
                    break  # il resto della parola è il valore
                return None
            continue
        positionals.append(token)
    if spec.positionals is not None and len(positionals) > spec.positionals:
        return None
    if len(positionals) < spec.min_positionals:
        return None
    if spec.positional and not all(spec.positional(p) for p in positionals):
        return None
    return positionals


def _f(*names: str) -> FrozenSet[str]:
    return frozenset(names)


_NAME = re.compile(r"^[A-Za-z0-9_.:-]+$")  # un nome host, un indirizzo, un'interfaccia, un tipo di record


def _target(value: str) -> bool:
    """Un nome o un indirizzo: niente `@server`, niente opzioni travestite."""
    return bool(_NAME.match(value)) and not value.startswith("-")


OPTION_RULES: Dict[str, Options] = {
    "journalctl": Options(
        flags="aefkqrxmb", short_values="uopSUtg", optional_values="n",
        long_flags=_f("--no-pager", "--all", "--follow", "--reverse", "--quiet", "--utc", "--merge", "--dmesg",
                      "--pager-end", "--catalog", "--full", "--no-full", "--list-boots", "--disk-usage",
                      "--no-hostname", "--system", "--user", "--boot"),
        long_values=_f("--unit", "--user-unit", "--output", "--priority", "--since", "--until",
                       "--identifier", "--grep", "--field", "--output-fields"),
        optional_long=_f("--lines"),
        positional=lambda p: "=" in p and not p.startswith("-")),
    "dmesg": Options(flags="TxkuwHLPde", short_values="lf",
                     long_flags=_f("--ctime", "--human", "--kernel", "--userspace", "--decode", "--follow", "--nopager",
                                   "--reltime", "--notime", "--color", "--show-delta", "--raw"),
                     long_values=_f("--level", "--facility", "--time-format"), positionals=0),
    "ss": Options(flags="tulpnaexomiHs46r",
                  long_flags=_f("--tcp", "--udp", "--listening", "--processes", "--numeric", "--all", "--extended",
                                "--unix", "--options", "--memory", "--info", "--no-header", "--summary", "--ipv4",
                                "--ipv6", "--resolve"),
                  positional=lambda p: bool(re.match(r"^[A-Za-z0-9_.:=!-]+$", p))),
    "sensors": Options(flags="uAjf", long_flags=_f("--no-adapter", "--fahrenheit"), positional=_target),
    "file": Options(flags="bLhizkNrs", long_flags=_f("--brief", "--dereference", "--no-dereference", "--mime", "--mime-type", "--mime-encoding",
                                                     "--uncompress", "--keep-going", "--special-files")),
    "dmidecode": Options(flags="qu", short_values="tsH", long_flags=_f("--quiet"),
                         long_values=_f("--type", "--string", "--handle"), positionals=0),
    "route": Options(flags="neFCv", long_flags=_f("--numeric", "--extend", "--verbose"), positionals=0),
    "ifconfig": Options(flags="asv", positionals=1, positional=_target),
    "hostname": Options(flags="fisdAIav", long_flags=_f("--fqdn", "--long", "--ip-address", "--all-ip-addresses",
                                                        "--short", "--domain", "--all-fqdns", "--alias"),
                        positionals=0),
    "date": Options(flags="uRI", short_values="d",
                    long_flags=_f("--utc", "--universal", "--rfc-email", "--iso-8601"),
                    long_values=_f("--date", "--rfc-3339"), positional=lambda p: p.startswith("+")),
    "timedatectl": Options(flags="a", short_values="p", long_flags=_f("--no-pager", "--all", "--value"),
                           long_values=_f("--property"), positionals=1,
                           positional=lambda p: p in ("status", "show", "list-timezones", "timesync-status",
                                                      "show-timesync")),
    "dig": Options(flags="46", short_values="tx", positionals=3,
                   positional=lambda p: p in ("+short", "+noall", "+answer", "+stats", "+nostats", "+multiline",
                                              "+comments", "+nocomments") or _target(p)),
    "host": Options(flags="a46v", short_values="t", positionals=1, positional=_target),
    "nslookup": Options(positionals=1, min_positionals=1, positional=_target),  # senza nome legge comandi da stdin
    "ping": Options(flags="46nq", short_values="cWw", positionals=1, positional=_target),
    "traceroute": Options(flags="n46", short_values="mqw", positionals=1, positional=_target),
    "tracepath": Options(flags="n46", short_values="m", positionals=1, positional=_target),
}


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
    return not any(t.lower() in _IP_WRITE_VERBS or _GLOB.search(t) for t in rest)


_IP_OPTIONS = {"-br", "-brief", "-4", "-6", "-s", "-stats", "-statistics", "-d", "-details", "-c", "-color", "-j",
               "-json", "-p", "-pretty", "-o", "-oneline", "-h", "-human"}
_IP_OBJECTS = {"addr", "a", "address", "link", "l", "route", "r", "ro", "neigh", "n", "neighbor", "neighbour", "rule",
               "ru"}
_IP_READ_VERBS = {"show", "list", "ls", "lst", "get"}
_IP_WRITE_VERBS = {"add", "del", "delete", "flush", "set", "change", "replace", "append", "prepend", "save", "restore",
                   "up", "down"}

_NVIDIA_READ = re.compile(r"^(-q|--query|-x|--xml-format|-L|--list-gpus|-i|--id=[\w:.-]+|-d|--display=[\w,]+|"
                          r"--query-[\w-]+=[\w.,]+|--format=[\w,-]+|[A-Z_,]+|\d+)$")

_LSHW_FLAGS = {"-short", "-businfo", "-json", "-xml", "-html", "-sanitize", "-numeric", "-quiet", "-notime"}


def _lshw_reads(args: List[str]) -> bool:
    """`lshw` con le sue opzioni a un trattino: le uscite di sola lettura e `-class X`; niente `-dump` / `--dump`."""
    i = 0
    while i < len(args):
        if args[i] in _LSHW_FLAGS:
            i += 1
        elif args[i] in ("-class", "-C", "-c") and i + 1 < len(args) and _target(args[i + 1]):
            i += 2
        else:
            return False
    return True


_ZFS_OPTIONS = Options(flags="Hrp", short_values="otdsS",
                       positional=lambda p: bool(re.match(r"^[A-Za-z0-9_.:/@%,-]+$", p)))


def _zfs_reads(args: List[str]) -> bool:
    """`zfs list|get` con le opzioni di elenco: niente `set`, `destroy`, `snapshot`..."""
    return bool(args) and args[0] in ("list", "get") and _parse(args[1:], _ZFS_OPTIONS) is not None


def _zpool_reads(args: List[str]) -> bool:
    """`zpool status|list|iostat` senza `-c` (esegue gli script di zpool.d)."""
    if not args or args[0] not in ("status", "list", "iostat"):
        return False
    return not any(t.startswith("-") and "c" in t.lstrip("-") or _GLOB.search(t) for t in args[1:])


CHECKS: Dict[str, Callable[[List[str]], bool]] = {
    "ip": _ip_reads,
    "nvidia-smi": lambda a: all(_NVIDIA_READ.match(t) for t in a),
    "lshw": _lshw_reads,
    "zpool": _zpool_reads,
    "zfs": _zfs_reads,
}

# Comandi di servizio con un sotto-comando di lettura. Niente `-H` / `--host` / `-M` / `--machine` (un altro host), anche
# raggruppati (`-lH`) o abbreviati (`--ho`): ogni gruppo corto con H o M e ogni opzione lunga che comincia con h o m
SUBCOMMAND_READS = [
    re.compile(r"^systemctl\s+(status|is-active|is-enabled|is-failed|cat)\b"),
    re.compile(r"^service\s+[\w@.-]+\s+status$"),
    re.compile(r"^pct\s+(list|status|config)\b"),
    re.compile(r"^qm\s+(list|status|config)\b"),
    re.compile(r"^docker\s+(ps|logs|inspect|version|info)\b"),
]
_REMOTE = re.compile(r"(^|\s)(-[A-Za-z]*[HM]|--[hm])")


def reads_only(sub: str, tokens: List[str]) -> bool:
    """Un sotto-comando (il testo e le sue parole, senza `sudo` / `nohup` davanti) che legge soltanto."""
    if any(p.match(sub) for p in SUBCOMMAND_READS):
        return not _REMOTE.search(sub)
    first, args = tokens[0], tokens[1:]
    if first in FREE_READS:
        return True
    if first in OPTION_RULES:
        return _parse(args, OPTION_RULES[first]) is not None
    check = CHECKS.get(first)
    return bool(check and check(args))
