"""La sezione `auto_mode` delle impostazioni e il catalogo delle classi di azione della modalità auto (W15,
docs/security/AUTO_MODE_DESIGN.md 12.2 e 12.5).

Ogni richiesta di approvazione appartiene a una classe (`app.security.auto_review.classify`). Il valore di una classe
dice che cosa può fare il revisore:

- `auto`: approvare, rifiutare o chiedere all'utente;
- `ask`: solo rifiutare o chiedere (non approva mai).

Una classe `locked` vale sempre `ask`: la UI non la può portare ad `auto` (422) e il codice la tratta come `ask` anche
se un valore salvato dicesse altro. Una classe sconosciuta vale `ask`.

`phase`: `shadow` (il revisore decide e la decisione si registra, ma chiede sempre l'utente) oppure `on` (la decisione
vale). Parte da `shadow`.

Questo modulo dichiara e legge; le modifiche passano solo dalle API dell'utente (app.core.runtime_settings).
"""
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

from app.core import runtime_settings as rs
from app.security import auto_trials

logger = logging.getLogger("auto_review")

SECTION_ID = "auto_mode"
PHASES = ("shadow", "on")
VALUES = ("auto", "ask")
MAX_RULES_CHARS = 4000


@dataclass(frozen=True)
class ActionClass:
    id: str
    label: str
    description: str
    default: str  # auto | ask
    locked: bool = False


# Tabella di partenza (12.2). L'ordine è quello mostrato nella UI
CLASSES = (
    ActionClass("web_read", "Lettura web",
                "http_get o inspect_image verso un host che non è nella lista degli host ammessi.", "auto"),
    ActionClass("data_exit", "Uscita di dati",
                "Una ricerca, un indirizzo o un messaggio che porterebbe dati sopra il livello ammesso dalla "
                "destinazione, dopo la verifica dei ricordi (W12).", "auto"),
    ActionClass("data_exit_detected", "Uscita di dati personali",
                "Come l'uscita di dati, ma i rilevatori trovano negli argomenti un dato personale (IBAN, credenziali, "
                "codice fiscale, carta, telefono, email, nomi di persone), o ciò che esce non sta negli argomenti (un viaggio "
                "mandato sul telefono).", "ask", locked=True),
    ActionClass("shell_read", "Comandi di sola lettura",
                "Comandi shell che leggono soltanto (ls, df, journalctl, systemctl status...).", "auto"),
    ActionClass("light_write", "Modifiche leggere",
                "Modifiche reversibili o locali chieste dall'utente: eventi del calendario, file e fasi dei progetti, "
                "codice nella sandbox, richieste di download, sessioni delle app, il bot di gioco. "
                "Approvabili solo se la richiesta dell'utente chiedeva quel tipo di azione.", "auto"),
    ActionClass("thing_action", "Cose della casa e dei servizi",
                "Un'azione su una cosa a cui hai dato il livello «Con conferma» (prese, sirena, climatizzatori...). "
                "Approvabile solo se la richiesta dell'utente la chiedeva. Le cose protette non passano mai dal revisore.",
                "auto"),
    ActionClass("infra_light", "Infrastruttura non distruttiva",
                "Avviare un container, fare uno snapshot, avviare un'automazione, creare un calendario, importare un "
                "feed. Approvabili solo se la richiesta dell'utente chiedeva quel tipo di azione.", "auto"),
    ActionClass("infra_change", "Modifiche all'infrastruttura",
                "Disco, risorse, indirizzi IP, record DNS, proxy, nuovi container da template.", "ask"),
    ActionClass("shell_write", "Comandi che modificano",
                "Comandi shell che modificano qualcosa dentro un container.", "ask"),
    ActionClass("destructive", "Operazioni distruttive",
                "Fermare, cancellare, tornare a uno snapshot, rilasciare; cancellare eventi o calendari; annullare o "
                "smettere di seguire download.", "ask", locked=True),
    ActionClass("host", "Host Proxmox",
                "Comandi sull'host che modificano, run_host_agy, run_agy_bootstrap, create_service, codice eseguito "
                "fuori dalla sandbox.", "ask", locked=True),
    ActionClass("external_agent", "Agente esterno",
                "start_external_task: affida un lavoro a un agente di programmazione, con il tuo abbonamento o il modello di casa.", "ask",
                locked=True),
    ActionClass("automation_change", "Creare o modificare automazioni",
                "Creare un'automazione (anche da un modello) o modificarne una: può impostare la modalità di sicurezza, "
                "i tool ammessi e quando parte, per tutte le sue esecuzioni future.", "ask", locked=True),
    ActionClass("untrusted_args", "Testo da contenuto esterno",
                "Una modifica (o un'uscita di dati) i cui argomenti portano testo letto da contenuto non attendibile "
                "(pagine web, email, risultati di altri) che non hai scritto tu.", "ask", locked=True),
    ActionClass("unknown", "Non classificata",
                "Un'azione che nessuna classe descrive (per esempio un tool nuovo di un server MCP): vale la regola "
                "più stretta.", "ask", locked=True),
)

CLASS_BY_ID: Dict[str, ActionClass] = {c.id: c for c in CLASSES}
LOCKED = frozenset(c.id for c in CLASSES if c.locked)
DEFAULT_CLASSES: Dict[str, str] = {c.id: c.default for c in CLASSES}

DEFAULT_PHASE = "shadow"
DEFAULT_MAX_AUTO_PER_TURN = 10
DEFAULT_MAX_AUTO_PER_RUN = 20
DEFAULT_DENIALS_BEFORE_ASKING = 3
DEFAULT_TIMEOUT_S = 30


def catalog() -> List[Dict[str, Any]]:
    """Le classi per la UI: id, etichetta e descrizione in italiano, bloccata, valore di partenza."""
    return [{"id": c.id, "label": c.label, "description": c.description, "locked": c.locked, "default": c.default}
            for c in CLASSES]


# --- Validatori dei valori della UI -----------------------------------------------------------------

def _phase(value: Any) -> str:
    if value not in PHASES:
        raise rs.invalid("'phase' vuole 'shadow' oppure 'on'.")
    return value


def _classes(value: Any) -> Dict[str, str]:
    """La tabella completa: le classi non indicate tengono il valore di partenza. Una classe bloccata non diventa
    `auto`."""
    if not isinstance(value, dict):
        raise rs.invalid("'classes' vuole un oggetto classe -> 'auto' | 'ask'.")
    table = dict(DEFAULT_CLASSES)
    for key, v in value.items():
        if key not in CLASS_BY_ID:
            raise rs.invalid(f"Classe sconosciuta in 'classes': '{key}'.")
        if v not in VALUES:
            raise rs.invalid(f"La classe '{key}' vuole 'auto' oppure 'ask'.")
        if key in LOCKED and v == "auto":
            raise rs.invalid(f"La classe '{key}' è bloccata: il revisore non la può approvare da solo.")
        table[key] = v
    return table


def _trials(value: Any) -> Dict[str, str]:
    """Lo stato di ogni regola in prova (`auto_trials`); quelle non indicate tengono la partenza."""
    if not isinstance(value, dict):
        raise rs.invalid("'trials' vuole un oggetto regola -> 'off' | 'shadow' | 'on'.")
    for key, v in value.items():
        if key not in auto_trials.RULE_IDS:
            raise rs.invalid(f"Regola sconosciuta in 'trials': '{key}'.")
        if v not in auto_trials.STATES:
            raise rs.invalid(f"La regola '{key}' vuole 'off', 'shadow' oppure 'on'.")
    return {**dict.fromkeys(auto_trials.RULE_IDS, auto_trials.DEFAULT_STATE), **value}


def _rules(value: Any) -> str:
    if not isinstance(value, str):
        raise rs.invalid("'rules' vuole un testo.")
    if len(value) > MAX_RULES_CHARS:
        raise rs.invalid(f"'rules' ammette al massimo {MAX_RULES_CHARS} caratteri.")
    return value.strip()


def _integer(key: str, low: int, high: int):
    def validate(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise rs.invalid(f"'{key}' vuole un numero intero tra {low} e {high}.")
        return value
    return validate


def _status(r: rs.Resolved) -> Dict[str, Any]:
    return {"catalog": catalog(), "trials": auto_trials.catalog()}


AUTO_MODE = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("phase", _phase, default=DEFAULT_PHASE),
            rs.Field("classes", _classes, default=dict(DEFAULT_CLASSES)),
            rs.Field("rules", _rules, default=""),
            rs.Field("trials", _trials, default=dict.fromkeys(auto_trials.RULE_IDS, auto_trials.DEFAULT_STATE)),
            rs.Field("max_auto_per_turn", _integer("max_auto_per_turn", 0, 100), default=DEFAULT_MAX_AUTO_PER_TURN),
            rs.Field("max_auto_per_run", _integer("max_auto_per_run", 0, 500), default=DEFAULT_MAX_AUTO_PER_RUN),
            rs.Field("denials_before_asking", _integer("denials_before_asking", 1, 20),
                     default=DEFAULT_DENIALS_BEFORE_ASKING),
            rs.Field("timeout_s", _integer("timeout_s", 5, 300), default=DEFAULT_TIMEOUT_S)),
    status=_status,
)

SECTIONS = (AUTO_MODE,)


# --- Lettura -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AutoModeConfig:
    phase: str = DEFAULT_PHASE
    classes: Mapping[str, str] = None  # type: ignore[assignment]
    rules: str = ""
    max_auto_per_turn: int = DEFAULT_MAX_AUTO_PER_TURN
    max_auto_per_run: int = DEFAULT_MAX_AUTO_PER_RUN
    denials_before_asking: int = DEFAULT_DENIALS_BEFORE_ASKING
    timeout_s: int = DEFAULT_TIMEOUT_S
    trials: Mapping[str, str] = None  # type: ignore[assignment]

    def trial_state(self, rule: str) -> str:
        """`on` solo se il valore salvato lo dice; senza un valore, o con uno sconosciuto, la regola è in prova."""
        state = (self.trials or {}).get(rule, auto_trials.DEFAULT_STATE)
        return state if state in auto_trials.STATES else auto_trials.DEFAULT_STATE

    def value_of(self, class_id: str) -> str:
        """`auto` solo per una classe conosciuta, non bloccata, che la tabella porta ad `auto`; altrimenti `ask`."""
        if class_id not in CLASS_BY_ID or class_id in LOCKED:
            return "ask"
        table = self.classes or DEFAULT_CLASSES
        return "auto" if table.get(class_id, DEFAULT_CLASSES[class_id]) == "auto" else "ask"


# Se le impostazioni non si leggono: fase shadow (chiede sempre l'utente), tabella di partenza
SAFE_CONFIG = AutoModeConfig(classes=dict(DEFAULT_CLASSES))


def config() -> AutoModeConfig:
    """I valori effettivi, letti adesso. Un errore di lettura dà `SAFE_CONFIG` (fase shadow: decide l'utente)."""
    try:
        r = rs.snapshot(SECTION_ID)
        return AutoModeConfig(phase=r.value("phase"), classes=dict(r.value("classes") or DEFAULT_CLASSES),
                              rules=r.value("rules") or "", max_auto_per_turn=int(r.value("max_auto_per_turn")),
                              max_auto_per_run=int(r.value("max_auto_per_run")),
                              denials_before_asking=int(r.value("denials_before_asking")),
                              timeout_s=int(r.value("timeout_s")), trials=dict(r.value("trials") or {}))
    except Exception as e:
        logger.warning(f"Impostazioni della modalità auto non lette, uso la fase shadow: {e}")
        return SAFE_CONFIG


def strictest(class_ids: List[str], cfg: Optional[AutoModeConfig] = None) -> str:
    """La classe più stretta tra quelle di una richiesta con più motivi (scheda unica): bloccata, poi `ask`, poi
    `auto`. A parità vale la prima."""
    cfg = cfg or SAFE_CONFIG

    def rank(class_id: str) -> int:
        if class_id not in CLASS_BY_ID or class_id in LOCKED:
            return 2
        return 1 if cfg.value_of(class_id) == "ask" else 0

    best = class_ids[0]
    for class_id in class_ids[1:]:
        if rank(class_id) > rank(best):
            best = class_id
    return best
