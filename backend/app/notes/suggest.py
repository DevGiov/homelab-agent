"""La ricerca dei progetti tra gli appunti (docs/tasks/T7_3_CONTRACT.md, punto 3): il modello locale raggruppa gli appunti
aperti, il codice controlla che i gruppi stiano in piedi, e ne nascono proposte (app.perception.proposals).

La fa il lavoratore della percezione, anche a percezione spenta: quando gli appunti sono cambiati e da un po' non ne arrivano,
al massimo una volta all'ora, o subito se l'utente lo chiede. Se il modello non risponde non si perde niente: si riprova."""
import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel

from app.llm import roles
from app.notes import store
from app.perception import model as llm
from app.perception import store as perception_store
from app.projects import store as projects_store

logger = logging.getLogger("notes")

MIN_NOTES = 2
MAX_NOTES = 60  # i più recenti
NOTE_CHARS = 500  # di un appunto lungo basta l'inizio per capire di che parla
MAX_GROUPS = 10
# Di un progetto in corso il titolo può dire poco: qualche appunto che c'è già dentro dice di che si tratta
INSIDE_NOTES, INSIDE_CHARS = 4, 160
MAX_TITLE, MAX_GOAL, MAX_REASON = 120, 600, 300
MAX_TOKENS = 2048
QUIET = timedelta(minutes=10)  # dall'ultimo appunto nuovo
EVERY = timedelta(hours=1)
OUTAGE_RETRY = timedelta(minutes=5)

SYSTEM_PROMPT = """Sei l'assistente personale dell'utente. Ricevi i suoi appunti aperti (idee, propositi e informazioni che \
ha fatto segnare) e i progetti che ha già in corso, alcuni con degli appunti già dentro. Decidi se qualche appunto fa nascere un progetto nuovo o va aggiunto a \
un progetto che c'è. Nulla viene fatto senza la sua conferma.

Un gruppo è:
- un progetto nuovo: almeno due appunti che servono allo stesso risultato; oppure
- un'aggiunta: anche un solo appunto che parla proprio di ciò che fa un progetto in corso.

Regole:
- Conta il risultato a cui servono, non l'argomento largo: due appunti sulla stessa stanza, la stessa persona, lo stesso \
oggetto o lo stesso ambito, ma con scopi diversi, non fanno un gruppo.
- Molti appunti restano da soli, e va bene: non raccogliere gli avanzi in un gruppo.
- Un appunto sta in un gruppo solo. In un gruppo metti solo gli appunti che servono a quel risultato.
- Se un appunto serve a un progetto in corso, il gruppo è un'aggiunta a quello, non un progetto nuovo. Se è solo vicino per \
tema, non aggiungerlo.
- Nel dubbio non proporre niente: una proposta fuori posto è peggio di una mancata.

Campi di un gruppo:
- title: il nome del progetto, breve, nella lingua degli appunti.
- goal: in una o due frasi che cosa si vuole ottenere, comprensibile senza leggere gli appunti.
- notes: i codici degli appunti (N1, N2, ...).
- project: il codice del progetto in corso a cui si aggiungono (PR1, PR2, ...); vuoto per un progetto nuovo.
- reason: in una frase, perché stanno insieme.
Se non c'è niente da proporre, groups è vuoto."""


class Group(BaseModel):
    title: str = ""
    goal: str = ""
    notes: List[str]
    project: str = ""
    reason: str = ""


class Suggestion(BaseModel):
    groups: List[Group]


@dataclass(frozen=True)
class Found:
    """Un gruppo che regge. `project_slug` vuoto: un progetto nuovo."""
    title: str
    goal: str
    note_ids: Tuple[str, ...]
    project_slug: str
    project_title: str
    reason: str


class InvalidAnswer(RuntimeError):
    """Il modello ha risposto, ma non con dei gruppi validi."""


def validate(answer: Suggestion, note_refs: Mapping[str, str],
             project_refs: Mapping[str, Mapping[str, Any]]) -> List[Found]:
    """I gruppi che reggono. Un riferimento inventato si toglie, un appunto sta nel primo gruppo che regge, un progetto nuovo
    vuole due appunti e un nome, un'aggiunta un appunto."""
    kept: List[Found] = []
    taken: set = set()
    for group in answer.groups[:MAX_GROUPS]:
        ids = [note_refs[ref] for ref in dict.fromkeys(r.strip() for r in group.notes) if ref in note_refs]
        ids = [i for i in ids if i not in taken]
        project = project_refs.get(group.project.strip())
        title = " ".join(group.title.split())[:MAX_TITLE] or (project["title"] if project else "")
        if len(ids) < (1 if project else MIN_NOTES) or not title:
            continue
        taken.update(ids)
        kept.append(Found(title, group.goal.strip()[:MAX_GOAL], tuple(ids), project["slug"] if project else "",
                          project["title"] if project else "", group.reason.strip()[:MAX_REASON]))
    return kept


def _described(project: Mapping[str, Any]) -> str:
    title = " ".join(project["title"].split())
    inside = [" ".join(text.split())[:INSIDE_CHARS] for text in list(project.get("inside") or [])[:INSIDE_NOTES]]
    return f"{title} (già dentro: {'; '.join(inside)})" if inside else title


def group(notes: Sequence[Mapping[str, Any]], projects: Sequence[Mapping[str, Any]], *, model: Optional[str] = None,
          role: str = roles.SUGGEST, aborted: Callable[[], bool] = lambda: False) -> List[Found]:
    """I gruppi tra `notes` (`id`, `text`), anche come aggiunte a `projects` (`slug`, `title` e, se ci sono, i testi già
    dentro: `inside`). Solleva InvalidAnswer se la risposta non è valida, e le eccezioni della chiamata se non riesce."""
    note_refs = {f"N{i}": n for i, n in enumerate(notes, start=1)}
    project_refs = {f"PR{i}": p for i, p in enumerate(projects, start=1)}
    said = "\n".join(f"{ref}: {' '.join(n['text'].split())[:NOTE_CHARS]}" for ref, n in note_refs.items())
    going = "\n".join(f"{ref}: {_described(p)}" for ref, p in project_refs.items())
    prompt = (f"Appunti aperti:\n{llm.guarded(said)}\n\n"
              f"Progetti in corso:\n{llm.guarded(going) if going else 'nessuno'}\n\n"
              "Scrivi i gruppi.")
    answer = llm.ask(prompt, SYSTEM_PROMPT, Suggestion, role=role, model=model, max_tokens=MAX_TOKENS, max_retries=2,
                     aborted=aborted)
    if answer is None:
        raise InvalidAnswer("nessun gruppo valido")
    return validate(answer, {ref: n["id"] for ref, n in note_refs.items()}, project_refs)


# --- Quando ------------------------------------------------------------------------------------------

_lock = threading.Lock()
_requested = False
_running = False


def eligible() -> List[Dict[str, Any]]:
    """Gli appunti aperti che si possono raggruppare, i più recenti, in ordine di arrivo. Quelli di una conversazione
    isolata o in incognito non si mescolano agli altri."""
    from app.notes import service
    from app.perception import proposals

    busy = set(proposals.accepting_note_ids())
    found = [n for n in store.search("open")[0] if n["id"] not in busy and not service.hidden(n)]
    return found[:MAX_NOTES][::-1]


def _fingerprint(notes: Sequence[Mapping[str, Any]]) -> str:
    content = json.dumps(sorted((n["id"], n["text"]) for n in notes), ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


def _time(key: str) -> Optional[datetime]:
    value = store.state(key)
    return datetime.fromisoformat(value) if value else None


def request() -> Optional[str]:
    """L'utente vuole cercare adesso: None se si farà, altrimenti `running` o `too_few`."""
    global _requested
    with _lock:
        if _running or _requested:
            return "running"
        if len(eligible()) < MIN_NOTES:
            return "too_few"
        _requested = True
    return None


def due(now: datetime) -> bool:
    if _requested:
        return True
    retry, last = _time("retry_at"), _time("last_run")
    if (retry and now < retry) or (last and now - last < EVERY):
        return False
    notes = eligible()
    if len(notes) < MIN_NOTES or _fingerprint(notes) == store.state("seen"):
        return False
    return now - max(datetime.fromisoformat(n["created_at"]) for n in notes) >= QUIET


def run(now: datetime, aborted: Callable[[], bool] = lambda: False) -> None:
    """Una ricerca. Non solleva: un errore del modello lascia tutto com'è, e si riprova."""
    global _requested, _running
    from app.notes import service
    from app.perception import proposals

    with _lock:
        _requested, _running = False, True
    try:
        notes = eligible()
        if len(notes) < MIN_NOTES:
            return
        inside: Dict[str, List[str]] = {}
        for note in store.search("used")[0]:
            if not service.hidden(note):
                inside.setdefault(note["project_slug"], []).append(note["text"])
        going = [{**p, "inside": inside.get(p["slug"])} for p in projects_store.list_all() if p["phase"] != "done"]
        found = group(notes, going, aborted=aborted)
        dismissed = store.dismissed_sets()
        proposals.record_projects([f for f in found if not any(set(f.note_ids) <= d for d in dismissed)], now)
        store.set_state("seen", _fingerprint(notes))
        store.set_state("last_run", now.isoformat())
        store.set_state("retry_at", "")
    except Exception as e:
        if aborted():
            return
        wait = EVERY if isinstance(e, InvalidAnswer) else OUTAGE_RETRY
        logger.warning(f"Ricerca dei progetti negli appunti non riuscita ({type(e).__name__}): si riprova")
        store.set_state("retry_at", (now + wait).isoformat())
        perception_store.set_error("suggest", type(e).__name__)
    finally:
        _running = False


def reset() -> None:
    """Niente di richiesto né in corso (lo stato del processo)."""
    global _requested, _running
    _requested = _running = False
