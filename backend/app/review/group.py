"""Il secondo passo della revisione: dai problemi alle proposte. Il codice conta gli errori degli strumenti e controlla che
ogni proposta abbia abbastanza prove; il modello mette insieme ciò che ha la stessa causa e scrive la correzione."""
from dataclasses import dataclass
from typing import Any, Callable, List, Literal, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel

from app.llm import roles
from app.perception import model as llm

MAX_PROBLEMS, MAX_PROPOSALS = 60, 5
MIN_CONVERSATIONS = 2
MAX_TITLE, MAX_DETAILS, ERROR_CHARS = 120, 600, 220
MAX_TOKENS = 2048

SYSTEM_PROMPT = """Ricevi i problemi trovati rileggendo le conversazioni tra un utente e il suo assistente personale, e gli strumenti che \
falliscono spesso. Metti insieme quelli con la stessa causa probabile e scrivi che cosa cambiare. Decide l'utente.

Regole:
- Le prove di un gruppo vengono da almeno due conversazioni diverse (C1, C2, ...).
- Nel titolo e nei dettagli non mettere nomi di persone, indirizzi, numeri o altri dati dell'utente: descrivi il caso in generale.
- Un gruppo raccoglie problemi che una sola correzione risolverebbe. Lo stesso tipo di problema non basta: due risposte sbagliate su cose \
diverse non fanno un gruppo.
- Due problemi in cui l'assistente sbaglia nello stesso modo, in due occasioni diverse, sono un gruppo, anche se non sai perché succede.
- Molti problemi restano da soli, e va bene: non raccogliere gli avanzi in un gruppo.
- Non ripetere ciò che è già stato proposto.

Campi di un gruppo:
- kind: «rule» se basta un'istruzione all'assistente su come usare uno strumento preciso; «fix» se va cambiato il programma, o se non \
riguarda un solo strumento.
- tool: per «rule», il nome esatto dello strumento, copiato dai dati; altrimenti vuoto.
- title: in italiano, breve, che cosa si corregge.
- details: in italiano. Per «rule» l'istruzione stessa, in una o due frasi, come se la dicessi all'assistente. Per «fix» che cosa succede \
adesso e come dovrebbe comportarsi, senza inventare come è fatto il programma.
- evidence: i codici dei problemi (P1, P2, ...) e degli strumenti (T1, T2, ...) che lo provano.
Se non c'è niente da proporre, groups è vuoto."""


class Group(BaseModel):
    kind: Literal["rule", "fix"]
    tool: str = ""
    title: str
    details: str
    evidence: List[str]


class Proposals(BaseModel):
    groups: List[Group]


@dataclass(frozen=True)
class Proposed:
    kind: str
    tool: str
    title: str
    details: str
    problem_ids: Tuple[int, ...]
    failing: Tuple[Mapping[str, Any], ...]

    @property
    def counted_threads(self) -> List[str]:
        return [t for f in self.failing for t in f.get("threads", [])]

    @property
    def reason(self) -> str:
        """Le prove contate: quelle delle conversazioni si mostrano con le loro frasi."""
        return "; ".join(f"{t['tool']}: {t['errors']} errori su {t['calls']} chiamate" for t in self.failing)


def validate(answer: Proposals, problems: Mapping[str, Mapping[str, Any]], failing: Mapping[str, Mapping[str, Any]],
             before: Sequence[Mapping[str, Any]]) -> List[Proposed]:
    """Le proposte che reggono: riferimenti veri, ognuno in una sola, problemi di almeno due conversazioni (uno strumento che
    fallisce spesso basta da solo: sono già più errori in più conversazioni). Una regola nomina uno strumento che si vede nelle sue prove, altrimenti è una correzione."""
    kept: List[Proposed] = []
    taken: set = set()
    counted_before = {b["tool"] for b in before if b["counted"]}
    titles = {" ".join(b["title"].casefold().split()) for b in before}
    for group in answer.groups:
        refs = [r for r in dict.fromkeys(e.strip().upper() for e in group.evidence) if r not in taken]
        said, tools = [r for r in refs if r in problems], [r for r in refs if r in failing]
        title, details = " ".join(group.title.split())[:MAX_TITLE], group.details.strip()[:MAX_DETAILS]
        enough = len({problems[r]["thread_id"] for r in said}) >= MIN_CONVERSATIONS
        if not (enough or tools) or not title or not details or title.casefold() in titles:
            continue
        if not enough and all(failing[t]["tool"] in counted_before for t in tools):
            continue  # gli stessi errori contati, già proposti una volta
        seen = {name for r in said for name in problems[r]["tools"]} | {failing[t]["tool"] for t in tools}
        rule = group.kind == "rule" and group.tool.strip() in seen
        taken.update(said, tools)
        titles.add(title.casefold())
        kept.append(Proposed("rule" if rule else "fix", group.tool.strip() if rule else "", title, details,
                             tuple(problems[r]["id"] for r in said), tuple(failing[t] for t in tools)))
    return kept[:MAX_PROPOSALS]


def group(problems: Sequence[Mapping[str, Any]], failing: Sequence[Mapping[str, Any]], before: Sequence[Mapping[str, Any]], *,
          model: Optional[str] = None, role: str = roles.SUGGEST, aborted: Callable[[], bool] = lambda: False) -> Optional[List[Proposed]]:
    """None se il modello non ha dato una risposta valida. Solleva se la chiamata non riesce."""
    problem_refs = {f"P{i}": p for i, p in enumerate(problems, start=1)}
    tool_refs = {f"T{i}": t for i, t in enumerate(failing, start=1)}
    talks = {t: f"C{i}" for i, t in enumerate(dict.fromkeys(p["thread_id"] for p in problems), start=1)}
    if len(talks) < MIN_CONVERSATIONS and not tool_refs:
        return []
    said = "\n".join(f"{ref} ({talks[p['thread_id']]}, {p['kind']}{', strumenti: ' + ', '.join(p['tools']) if p['tools'] else ''}): {p['summary']} «{p['quote'][:200]}»"
                     for ref, p in problem_refs.items())
    broken = "\n".join(f"{ref}: {t['tool']}, {t['errors']} errori su {t['calls']} chiamate; l'ultimo: {' '.join(t['error'].split())[:ERROR_CHARS]}"
                       for ref, t in tool_refs.items())
    old = "\n".join(f"- {b['title']}" for b in before)
    prompt = (f"Problemi:\n{llm.guarded(said) if said else 'nessuno'}\n\nStrumenti che falliscono spesso:\n"
              f"{llm.guarded(broken) if broken else 'nessuno'}\n\nGià proposto:\n{llm.guarded(old) if old else 'niente'}\n\nScrivi i gruppi.")
    answer = llm.ask(prompt, SYSTEM_PROMPT, Proposals, role=role, model=model, max_tokens=MAX_TOKENS, max_retries=2, aborted=aborted)
    return None if answer is None else validate(answer, problem_refs, tool_refs, before)
