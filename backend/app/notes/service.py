"""Gli appunti (docs/tasks/T7_3_CONTRACT.md): crearli, leggerli, cambiarli, e portarli in un progetto. Le route, i tool,
`/note` dei canali e le proposte passano tutti da qui.

Un appunto tiene l'etichetta e il segno «non attendibile» di ciò da cui nasce. I dati personali o i segreti nel testo la
alzano; un segreto scritto a mano resta `private` (lo vede il modello locale), e verso un progetto lo ferma comunque il
rilevatore sul testo che esce.

Un appunto entrato in un progetto si riconosce da un commento con il suo id nel file: se un'operazione si interrompe a metà,
ripeterla non crea un secondo progetto e non aggiunge il testo due volte (`claim_slug` dice dove guardare).
"""
import logging
import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from app.executors.service import ExecutorError
from app.memory import chat_modes
from app.notes import store
from app.projects import service as projects
from app.security import flows

logger = logging.getLogger("notes")

MAX_TEXT = 2000
TOO_LONG = f"L'appunto è troppo lungo: al massimo {MAX_TEXT} caratteri."
SAVED = "Appunto salvato."
ALREADY_THERE = "C'è già un appunto uguale."
GOAL_MAX = 20000  # come l'obiettivo di un progetto creato a mano
NOTES_FILE = "notes.md"
# I file di un progetto in cui può finire un appunto: l'obiettivo sta nel README
PROJECT_FILES = ("README.md", NOTES_FILE)
_PUBLIC_FIELDS = ("id", "text", "origin", "origin_thread", "origin_name", "label", "untrusted", "status", "project_slug",
                  "created_at", "updated_at")

# Una scrittura di appunti in un progetto alla volta: due clic non ne creano due
_PROJECTS = threading.Lock()


class NoteError(ExecutorError):
    """Un rifiuto con lo status HTTP e il `code` per la UI."""


def view(note: Mapping[str, Any]) -> Dict[str, Any]:
    return {key: note[key] for key in _PUBLIC_FIELDS}


def tag(note: Mapping[str, Any]) -> flows.Tag:
    return flows.tag_of(note["label"], "appunto", note["untrusted"])


def label_of(notes: Sequence[Mapping[str, Any]]) -> flows.Tag:
    """L'etichetta più alta degli appunti, non attendibile se lo è uno."""
    return flows.join(*(tag(n) for n in notes))


def clean(text: Any) -> str:
    text = str(text or "").strip()
    if not text:
        raise NoteError(422, "invalid", "L'appunto è vuoto.")
    if len(text) > MAX_TEXT:
        raise NoteError(422, "invalid", TOO_LONG)
    return text


def text_key(text: str) -> str:
    """Due testi con la stessa chiave sono lo stesso appunto: maiuscole e spazi non contano."""
    return " ".join(text.split()).casefold()


def _text_tag(text: str, thread_id: Optional[str]) -> flows.Tag:
    """L'etichetta che il testo si porta da sé: il livello della conversazione e i rilevatori, come per un messaggio."""
    from app.api import agent_runner

    return agent_runner._input_tag(thread_id or "", text, None, None, False)


def hidden(note: Mapping[str, Any]) -> bool:
    """Nato in incognito o in una conversazione isolata: nessun'altra conversazione lo riceve."""
    return note["isolated"] or chat_modes.of_thread(note["origin_thread"]).isolated


def visible(note: Mapping[str, Any]) -> bool:
    """Se la conversazione in corso lo può leggere (app.memory.chat_modes)."""
    return not note["isolated"] and chat_modes.visible(note["origin_thread"])


def get(note_id: str) -> Dict[str, Any]:
    note = store.get(note_id)
    if note is None:
        raise NoteError(404, "note_not_found", "L'appunto non esiste.")
    return note


def add(text: Any, *, origin: str, tag: flows.Tag, thread_id: Optional[str] = None, name: Optional[str] = None,
        isolated: bool = False, proposal_id: Optional[str] = None) -> Tuple[Dict[str, Any], bool]:
    """(appunto, se è nuovo). Lo stesso testo tra gli aperti non si doppia: torna quello che c'è, con l'etichetta più alta
    delle due. `tag`: di ciò da cui nasce; `isolated`: in incognito; `proposal_id`: la proposta accettata, che rifatta
    ritrova il suo appunto."""
    text = clean(text)
    tag = flows.join(tag, _text_tag(text, thread_id))
    with store.LOCK:
        if proposal_id and (made := store.by_proposal(proposal_id)):
            return made, False
        existing = store.find_open(text_key(text))
        if existing is None:
            note = store.insert(text=text, text_key=text_key(text), origin=origin, origin_thread=thread_id, origin_name=name,
                                label=tag.label.key, untrusted=tag.untrusted, isolated=isolated, proposal_id=proposal_id)
            logger.info(f"Appunto {note['id']} salvato ({origin})")
            return note, True
        changes: Dict[str, Any] = {"label": max(flows.Label.parse(existing["label"]), tag.label).key}
        # Lo stesso testo ora arriva da una fonte che le conversazioni possono leggere: non è più solo di quella isolata
        if hidden(existing) and not (isolated or chat_modes.of_thread(thread_id).isolated):
            changes.update(origin=origin, origin_thread=thread_id, origin_name=name, isolated=0,
                           untrusted=int(tag.untrusted))
        return store.update(existing["id"], **changes), False


def add_typed(text: Any, *, origin: str = "web", thread_id: Optional[str] = None) -> Tuple[Dict[str, Any], bool]:
    """Un appunto scritto a mano dall'utente (la pagina, `/note`): `internal`, se il testo non chiede di più."""
    return add(text, origin=origin, thread_id=thread_id, tag=flows.tag_of(flows.Label.INTERNAL, "appunto"))


def edit(note_id: str, text: Optional[str] = None, status: Optional[str] = None) -> Dict[str, Any]:
    """Il testo, o `open`/`archived`. L'etichetta può solo salire; il segno «non attendibile» resta."""
    if status is not None and status not in ("open", "archived"):
        raise NoteError(422, "invalid", "Lo stato può essere 'open' o 'archived'.")
    with store.LOCK:
        note = get(note_id)
        if note["status"] == "used":
            raise NoteError(409, "note_used", "L'appunto è già in un progetto.")
        changes: Dict[str, Any] = {}
        if text is not None:
            new = clean(text)
            changes.update(text=new, text_key=text_key(new),
                           label=flows.join(tag(note), _text_tag(new, note["origin_thread"])).label.key)
        if status is not None:
            changes["status"] = status
        if changes.get("status", note["status"]) == "open":
            twin = store.find_open(changes.get("text_key", note["text_key"]))
            if twin is not None and twin["id"] != note_id:
                raise NoteError(422, "invalid", "C'è già un appunto aperto con questo testo.")
        note = store.update(note_id, **changes) if changes else note
    if status == "archived":
        _prune()
    return note


def delete(note_id: str) -> None:
    if not store.delete(note_id):
        raise NoteError(404, "note_not_found", "L'appunto non esiste.")
    _prune()


def _prune() -> None:
    """Le proposte di progetto rimaste senza appunti aperti non hanno più niente da proporre."""
    from app.perception import proposals

    proposals.prune_project_proposals()


# --- Nei progetti ------------------------------------------------------------------------------------

def _marker(note_id: str) -> str:
    return f"<!-- {note_id} -->"


def _lines(notes: Sequence[Mapping[str, Any]]) -> str:
    """Uno per riga, con l'id in un commento (non si vede nel Markdown): dice che l'appunto è già nel file."""
    return "\n".join(f"- {' '.join(n['text'].split())} {_marker(n['id'])}" for n in notes)


def _reconcile(notes: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Set[str]]:
    """Finisce le scritture rimaste a metà: un appunto che risulta aperto ma sta già nel progetto che lo aspettava diventa
    `used`. Restituisce gli appunti aggiornati e quelli sistemati adesso."""
    adopted: Set[str] = set()
    for slug in dict.fromkeys(n["claim_slug"] for n in notes if n["status"] != "used" and n["claim_slug"]):
        written = "".join(projects.file_content(slug, path) or "" for path in PROJECT_FILES)
        there = [n["id"] for n in notes
                 if n["status"] != "used" and n["id"] not in adopted and _marker(n["id"]) in written]
        if there:
            projects.get_summary(slug)  # se il database non lo conosce ancora, si importa
            store.mark_used(there, slug)
            adopted.update(there)
    return store.get_many([n["id"] for n in notes]), adopted


def _start(note_ids: Sequence[str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """(appunti, il progetto in cui una scrittura interrotta li aveva già messi tutti). 404 `note_not_found`, 409
    `note_used`."""
    ids = list(dict.fromkeys(note_ids))
    if not ids:
        raise NoteError(422, "invalid", "Scegli almeno un appunto.")
    notes = store.get_many(ids)
    if len(notes) != len(ids):
        raise NoteError(404, "note_not_found", "Un appunto non esiste.")
    notes, adopted = _reconcile(notes)
    used = [n for n in notes if n["status"] == "used"]
    if not used:
        return notes, None
    slugs = {n["project_slug"] for n in used}
    if len(adopted) == len(notes) and len(slugs) == 1:
        return notes, slugs.pop()
    raise NoteError(409, "note_used", "Un appunto è già in un progetto.")


def _new_project(note_ids: Sequence[str], title: str, goal: str, allow_exit: bool,
                 floor: flows.Tag) -> Dict[str, Any]:
    title = title.strip()
    if not 1 <= len(title) <= 200:
        raise NoteError(422, "invalid", "Il titolo vuole da 1 a 200 caratteri.")
    notes, done = _start(note_ids)
    if done:
        return projects.get_summary(done)
    slug = projects.slug_for(title)
    text = "\n\n".join(part for part in (goal.strip(), _lines(notes)) if part)
    if len(text) > GOAL_MAX:
        raise NoteError(422, "invalid", "Troppi appunti per l'obiettivo di un progetto: scegline meno.")
    ids = [n["id"] for n in notes]
    store.claim(ids, slug)
    summary = projects.create(title, text, slug, allow_exit=allow_exit, floor=flows.join(floor, label_of(notes)))
    store.mark_used(ids, slug)
    return summary


def _append(slug: str, note_ids: Sequence[str], allow_exit: bool) -> str:
    notes, done = _start(note_ids)
    if done:
        return done
    before = projects.file_before(slug, NOTES_FILE)
    content = before["content"] if before["exists"] else "# Appunti\n"
    missing = [n for n in notes if _marker(n["id"]) not in content]
    ids = [n["id"] for n in notes]
    store.claim(ids, slug)
    if missing:
        projects.write_file(slug, NOTES_FILE, f"{content.rstrip()}\n\n{_lines(missing)}\n", etag=before.get("etag"),
                            message="appunti", allow_exit=allow_exit, floor=label_of(missing))
    else:
        projects.get_summary(slug)
    store.mark_used(ids, slug)
    return slug


def project_from_notes(note_ids: Sequence[str], title: str, goal: str = "", allow_exit: bool = False) -> Dict[str, Any]:
    """Un progetto dagli appunti scelti a mano, con gli appunti in fondo all'obiettivo: il `ProjectSummary`. Il controllo
    delle uscite vale sull'etichetta più alta degli appunti e del testo (`flow_denied`, `allow_exit`)."""
    with _PROJECTS:
        summary = _new_project(note_ids, title, goal, allow_exit, flows.PUBLIC_TAG)
    _prune()
    return summary


def accept_project(note_ids: Sequence[str], *, slug: Optional[str], title: str, goal: str, allow_exit: bool,
                   floor: flows.Tag) -> str:
    """Una proposta di progetto accettata: lo slug del progetto nuovo, o di quello (`slug`) a cui si aggiungono gli
    appunti. `floor`: l'etichetta della proposta, il cui testo viene dagli appunti. Rifatta dopo un'interruzione restituisce
    il progetto di prima, senza crearne un altro."""
    with _PROJECTS:
        notes, adopted = _reconcile(store.get_many(note_ids))
        if adopted:
            done = next(n["project_slug"] for n in notes if n["id"] in adopted)
        else:
            open_ids = [n["id"] for n in notes if n["status"] == "open"]
            if not open_ids:
                slugs = {n["project_slug"] for n in notes if n["status"] == "used"}
                if len(slugs) != 1:
                    raise NoteError(409, "note_used", "Gli appunti di questa proposta non sono più aperti.")
                done = slugs.pop()
            elif slug:
                done = _append(slug, open_ids, allow_exit)
            else:
                done = _new_project(open_ids, title, goal, allow_exit, floor)["slug"]
    _prune()
    return done
