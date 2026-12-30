"""Le regole in prova della modalità auto (docs/security/AUTO_MODE_DESIGN.md, 14): i casi in cui oggi l'agente chiede e
l'utente ha quasi sempre approvato.

- `same_server`: gli argomenti portano parole venute da fuori, ma tutte da un risultato dello stesso server MCP che esegue
  l'azione (il film appena trovato dalla sua ricerca). Quel server esegue già l'azione: suggerendola non ottiene niente che
  non avesse. La classe torna quella del tool e decide il revisore, che vede la richiesta dell'utente.
- `found_page`: la pagina da aprire ha esattamente l'indirizzo scritto in un risultato pubblico di ricerca dello stesso
  turno, e il turno non ha letto niente di privato: l'indirizzo non può portare fuori niente. Si apre senza revisore.
- `derived_query`: una ricerca breve le cui parole vengono anche da un risultato di prima. Solo le ricerche di `SEARCHES`,
  che vanno a un motore o a fonti fisse, e senza aprire le pagine trovate: chi ha scritto quel risultato non vede cosa si
  cerca. Resta il rischio che abbia fatto cercare qualcosa di privato, e su questo decide la verifica locale delle uscite
  (`memory_disclosure`, design 9.8), che vede insieme tutte le ricerche passate così nel turno.

Ogni regola è `off`, `shadow` (la partenza: si registra cosa avrebbe fatto, e tutto resta com'è) oppure `on`.
"""
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from app.security import flows
from app.security.flows import Label
from app.security.provenance import PREFETCH_ORIGIN, Carried, Provenance

SAME_SERVER, FOUND_PAGE, DERIVED_QUERY = "same_server", "found_page", "derived_query"
STATES = ("off", "shadow", "on")
DEFAULT_STATE = "shadow"
# L'unica classe che `same_server` può restituire al revisore: un'azione dell'infrastruttura o distruttiva resta dov'è
_SAME_SERVER_CLASS = "light_write"
_SEARCH_ORIGINS = frozenset({"web_search", PREFETCH_ORIGIN})
_PLAIN_ARGS = frozenset({"url", "timeout_seconds", "raw"})
# Le ricerche di `derived_query` e gli argomenti che possono avere oltre a `query`. Non i tool che aprono un elemento
# (`papers_get`): quale si apre può dire qualcosa a chi l'ha pubblicato
SEARCHES: Mapping[str, frozenset] = {
    "web_search": frozenset(),
    "scout__papers_search": frozenset({"limit", "sort", "date_from", "date_to", "sources", "categories"}),
    "scout__shop_search": frozenset({"limit", "sort", "market", "price_min", "price_max", "sources"}),
}
# Una ricerca è fatta di poche parole: un testo più lungo potrebbe portare un brano, o un discorso per chi verifica
MAX_QUERY_CHARS, MAX_QUERY_WORDS, MAX_WORD_CHARS = 90, 12, 30
# Quante ne passano in un turno senza chiedere
MAX_DERIVED_PER_TURN = 6
_QUERY = re.compile(r"[\w\s.,'’&+/%€$#°()?\"-]+")  # niente `:` e `=` (operatori, assegnazioni), `@`, parentesi di codice
_NOT_WORDS = re.compile(r"//|www\.|(?:^|\s)[/#]|\w\.\w+/")
_HIDDEN = frozenset({"Cc", "Cf", "Co", "Cn", "Cs", "Zl", "Zp"})
_OPTION = re.compile(r"[\w.-]{1,20}")


@dataclass(frozen=True)
class TrialRule:
    id: str
    label: str
    description: str


RULES: Tuple[TrialRule, ...] = (
    TrialRule(SAME_SERVER, "Parole trovate dallo stesso servizio",
              "Un'azione leggera che usa solo parole appena lette dallo stesso servizio, come scaricare il film che ha "
              "trovato: la valuta il revisore invece di chiedere sempre a te."),
    TrialRule(FOUND_PAGE, "Pagine trovate da una ricerca",
              "Aprire una pagina il cui indirizzo è in un risultato pubblico di questo turno, se il turno non ha letto "
              "niente di privato: non serve una conferma."),
    TrialRule(DERIVED_QUERY, "Ricerche nate da un'altra ricerca",
              "Una ricerca breve con parole appena trovate: parte da sola se il modello locale verifica che non dice "
              "niente di privato. Legge solo titoli ed estratti, senza aprire le pagine."),
)
RULE_IDS = tuple(r.id for r in RULES)


@dataclass(frozen=True)
class Trial:
    """Una regola che vale per questa richiesta e la classe che la richiesta avrebbe con lei."""
    rule: str
    class_id: str


def catalog() -> list:
    return [{"id": r.id, "label": r.label, "description": r.description} for r in RULES]


def same_server(tool_name: str, tool_class: str, carried: Optional[Carried]) -> Optional[Trial]:
    server, _, tool = (tool_name or "").partition("__")
    if carried is None or not tool or "__" in tool or tool_class != _SAME_SERVER_CLASS:
        return None
    if not carried.origins or not all(o.startswith(f"{server}__") for o in carried.origins):
        return None
    return Trial(SAME_SERVER, tool_class)


def found_page(tool_name: str, args: Mapping[str, Any], provenance: Optional[Provenance],
               call_tag: Optional[Any]) -> Optional[Trial]:
    url = args.get("url")
    # Solo `http_get` di questo codice, senza altro che l'indirizzo: un'intestazione potrebbe portare qualcosa
    if tool_name != "http_get" or not isinstance(url, str) or not url or set(args) - _PLAIN_ARGS:
        return None
    if provenance is None or call_tag is None or flows.join(call_tag).label >= Label.PRIVATE:
        return None
    exact = re.compile(r"(?<![^\s\"'<(\[])" + re.escape(url) + r"(?![^\s\"'>)\],\\])")
    if any(_public_search(origin) and exact.search(text) for origin, text in provenance.untrusted):
        return Trial(FOUND_PAGE, "web_read")
    return None


def derived_query(tool_name: str, args: Mapping[str, Any], call_tag: Optional[Any]) -> Optional[Trial]:
    """La forma di una ricerca per cui vale la regola; se rivela qualcosa di privato lo dice poi la verifica
    (`auto_review`). Pura: non chiama nessun modello."""
    options = SEARCHES.get(tool_name)
    if options is None or call_tag is None or not _plain_query(args.get("query")):
        return None
    if tool_name != "web_search" and flows.result_tag(tool_name).label != Label.PUBLIC:
        return None  # il server non è classificato pubblico
    if any(key != "query" and (key not in options or not _plain_option(value)) for key, value in args.items()):
        return None
    return Trial(DERIVED_QUERY, "data_exit")


def _plain_query(query: Any) -> bool:
    """Poche parole e basta. I caratteri si guardano nella forma normale: quelli larghi, invisibili o di controllo
    nasconderebbero un indirizzo o un testo più lungo."""
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
        return False
    if unicodedata.normalize("NFKC", query) != query or any(unicodedata.category(c) in _HIDDEN for c in query):
        return False
    words = query.split()
    return (len(words) <= MAX_QUERY_WORDS and max(map(len, words)) <= MAX_WORD_CHARS
            and _QUERY.fullmatch(query) is not None and _NOT_WORDS.search(query) is None)


def _plain_option(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return len(value) <= 6 and all(isinstance(v, str) and _OPTION.fullmatch(v) for v in value)
    return value is None or isinstance(value, (int, float)) or (isinstance(value, str) and _OPTION.fullmatch(value) is not None)


def _public_search(origin: str) -> bool:
    """Il testo viene da una ricerca pubblica: quella web o un server MCP classificato pubblico. Non una pagina aperta: i
    suoi collegamenti li sceglie chi l'ha scritta, e una catena di indirizzi può dire qualcosa."""
    return origin in _SEARCH_ORIGINS or ("__" in origin and flows.result_tag(origin).label == Label.PUBLIC)


def summary(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, int]]:
    """Per regola: quante volte valeva, quante avrebbe approvato, e quante di queste l'utente aveva rifiutato.
    `rows`: {rule, would, user}."""
    out = {rule: {"seen": 0, "would_approve": 0, "user_denied": 0} for rule in RULE_IDS}
    for row in rows:
        counts = out.get(row.get("rule") or "")
        if counts is None:
            continue
        counts["seen"] += 1
        if row.get("would") == "approve":
            counts["would_approve"] += 1
            counts["user_denied"] += row.get("user") == "denied"
    return out
