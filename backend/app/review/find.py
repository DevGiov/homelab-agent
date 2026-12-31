"""Il primo passo della revisione: in una conversazione, i punti in cui l'assistente ha servito male l'utente.

Il modello indica il messaggio e copia una frase; il codice tiene solo i problemi la cui frase sta davvero lì. Una prova
inventata vale quanto nessuna prova."""
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel

from app.llm import roles
from app.perception import model as llm

USER_CHARS, ANSWER_CHARS, ARGS_CHARS, RESULT_CHARS = 900, 1100, 160, 260
MAX_CHARS = 48_000  # di una conversazione lunga si leggono le ultime battute
MAX_PROBLEMS, MAX_SUMMARY = 6, 300
MIN_QUOTE = 8  # una parola sola si trova ovunque
MAX_TOKENS = 2048

Kind = Literal["correction", "wrong", "missing", "tool", "friction", "style"]

SYSTEM_PROMPT = """Rileggi una conversazione passata tra l'utente e il suo assistente personale e cerchi i punti in cui l'assistente ha \
servito male l'utente, per correggerlo. Non parli con l'utente e non rispondi alle sue richieste.

Un problema conta solo se si vede nella conversazione:
- correction: l'utente corregge, ripete o riformula la richiesta perché la risposta non andava;
- wrong: l'assistente afferma qualcosa che i risultati degli strumenti, o l'utente, smentiscono;
- missing: dice di non poter fare, o di non trovare, una cosa che poi risulta possibile;
- tool: uno strumento fallisce o viene usato male, e la richiesta ne soffre;
- friction: troppe domande, conferme o attese per una cosa semplice;
- style: lingua, forma o lunghezza sbagliata, frasi fuori posto.

Regole:
- Per ogni problema copia in quote una frase esatta che lo mostra, e scrivi in ref il codice del messaggio da cui viene (U1, A1, ...).
- Una domanda di seguito, un ringraziamento, un dettaglio in più o un cambio di argomento non sono problemi.
- Uno strumento che fallisce e viene riprovato con successo, senza effetti per l'utente, non è un problema.
- L'assistente che chiede conferma una volta prima di un'azione che cambia qualcosa fa bene. Fa bene anche se dice che non sa, o \
che un dato manca, quando è vero.
- Un problema solo per ogni difetto, anche se si vede in più messaggi.
- Meglio nessun problema che uno dubbio. Se la conversazione è andata bene, problems è vuoto.
- summary: una frase in italiano, che cosa è andato male e con che effetto per l'utente. Senza ipotesi sulle cause."""


class Problem(BaseModel):
    kind: Kind
    ref: str
    quote: str
    summary: str


class Review(BaseModel):
    problems: List[Problem]


@dataclass(frozen=True)
class Found:
    kind: str
    message_id: str
    quote: str
    summary: str


def _short(text: Any, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else f"{text[:limit * 2 // 3]} […] {text[-limit // 3:]}"


def _tool_line(step: Mapping[str, Any]) -> str:
    error = step.get("error")
    result = error or json.dumps(step.get("result"), ensure_ascii=False, default=str)
    args = json.dumps(step.get("args") or {}, ensure_ascii=False, default=str)
    return f"  [strumento {step['tool_name']} {_short(args, ARGS_CHARS)} -> {'ERRORE ' if error else ''}{_short(result, RESULT_CHARS)}]"


def shown_text(message: Mapping[str, Any]) -> str:
    """Un messaggio come lo legge il modello, con i suoi strumenti: una frase citata deve stare qui."""
    tools = [_tool_line(s) for s in message.get("steps") or [] if s.get("tool_name")]
    return "\n".join([_short(message["content"], USER_CHARS if message["sender"] == "user" else ANSWER_CHARS), *tools])


def transcript(messages: Sequence[Mapping[str, Any]]) -> Tuple[str, Dict[str, Tuple[str, str]]]:
    """La conversazione da leggere e, per ogni codice, (id del messaggio, testo mostrato). `messages`: `id`, `sender`,
    `content` e, per l'assistente, `steps` (i passi con gli strumenti) e `is_error`."""
    blocks: List[str] = []
    shown: Dict[str, Tuple[str, str]] = {}
    count = {"U": 0, "A": 0}
    for message in messages:
        user = message["sender"] == "user"
        letter = "U" if user else "A"
        count[letter] += 1
        ref = f"{letter}{count[letter]}"
        text = shown_text(message)
        body, *tools = text.split("\n")
        shown[ref] = (message["id"], text)
        who = "utente" if user else "assistente (errore)" if message.get("is_error") else "assistente"
        blocks.append("\n".join([*tools, f"{ref} {who}: {body}"]))
    size, first = 0, len(blocks)
    while first and size + len(blocks[first - 1]) <= MAX_CHARS:
        first -= 1
        size += len(blocks[first]) + 1
    return "\n".join(blocks[first:]), dict(list(shown.items())[first:])


def _plain(text: str) -> str:
    return " ".join(text.split()).strip(" \"'«»“”").casefold()


def quoted(quote: str, text: str) -> bool:
    return len(_plain(quote)) >= MIN_QUOTE and _plain(quote) in _plain(text)


def validate(answer: Review, shown: Mapping[str, Tuple[str, str]]) -> List[Found]:
    """I problemi con la prova: il messaggio esiste e contiene la frase citata."""
    kept: List[Found] = []
    seen = set()
    for problem in answer.problems:
        message_id, text = shown.get(problem.ref.strip().upper(), ("", ""))
        summary = " ".join(problem.summary.split())[:MAX_SUMMARY]
        if not quoted(problem.quote, text) or not summary or message_id in seen:
            continue
        seen.add(message_id)
        kept.append(Found(problem.kind, message_id, " ".join(problem.quote.split()), summary))
    return kept[:MAX_PROBLEMS]


def find(messages: Sequence[Mapping[str, Any]], *, model: Optional[str] = None, role: str = roles.SUGGEST,
         aborted: Callable[[], bool] = lambda: False) -> Optional[List[Found]]:
    """I problemi di una conversazione; None se il modello non ha dato una risposta valida. Solleva se la chiamata non riesce."""
    text, shown = transcript(messages)
    if not any(ref.startswith("A") for ref in shown):
        return []
    answer = llm.ask(f"La conversazione:\n{llm.guarded(text)}\n\nScrivi i problemi.", SYSTEM_PROMPT, Review, role=role,
                     model=model, max_tokens=MAX_TOKENS, max_retries=2, aborted=aborted)
    return None if answer is None else validate(answer, shown)
