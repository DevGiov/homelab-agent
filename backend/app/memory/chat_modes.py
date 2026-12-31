"""Conversazioni isolate, pulite e in incognito (docs/memory/CHAT_MODES_DESIGN.md).

Isolata: niente di questa conversazione arriva alle altre. Pulita: niente delle altre arriva qui. Incognito: entrambe, e la
conversazione non si salva. Le prime due sono colonne di `thread_metadata`, l'incognito è del turno. Chi legge o scrive
qualcosa che passa da una conversazione all'altra, o deve sapere in che modalità è il turno, chiede qui.
"""
import contextvars
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set

from app.memory import thread_store
from app.registry.base import current_thread_var
from app.ui import surfaces
from app.users import roles

# Vero nei thread di un turno in incognito. Un contextvar suo: le verifiche interne tolgono la sessione dal loro thread,
# ma restano parte del turno
incognito_var: contextvars.ContextVar[bool] = contextvars.ContextVar("incognito_turn", default=False)

# Tool che leggono le altre conversazioni (una chat pulita non li ha) e tool che lasciano qualcosa alle altre (un'isolata no)
_NOT_IN_CLEAN = {"recall_memory": "legge la memoria delle altre conversazioni",
                 "search_conversations": "cerca nelle altre conversazioni"}
_NOT_IN_ISOLATED = {"propose_procedure": "salva in memoria qualcosa di questa conversazione"}
# L'esito di un lavoro esterno si scrive nella conversazione: in incognito la porterebbe su disco
_NOT_IN_INCOGNITO = {"start_external_task": "salva il lavoro e la sua risposta nella conversazione"}


@dataclass(frozen=True)
class ChatModes:
    isolated: bool = False
    clean: bool = False


INCOGNITO = ChatModes(isolated=True, clean=True)


def incognito_turn() -> bool:
    return incognito_var.get()


def conversation_of(thread_id: Optional[str]) -> Optional[str]:
    """La conversazione di una chiave di thread: per un task (`task:<id>`) quella da cui nasce."""
    from app.tasks import manager, store

    if manager.is_task_key(thread_id):
        task = store.get(thread_id[len(manager.KEY_PREFIX):])
        return task["thread_id"] if task else thread_id
    return thread_id


def current_conversation() -> Optional[str]:
    """La conversazione del tool o del turno che gira adesso."""
    from app.agent.stream_session import current_session_var  # stream_session arriva qui passando dall'audit log

    key = current_thread_var.get() or getattr(current_session_var.get(), "thread_id", None)
    return conversation_of(key)


def of_thread(thread_id: Optional[str]) -> ChatModes:
    """Le modalità salvate di una conversazione (per un task, quelle della conversazione da cui nasce)."""
    if not thread_id:
        return ChatModes()
    isolated, clean = thread_store.get_thread_modes(conversation_of(thread_id))
    return ChatModes(isolated, clean)


def current(thread_id: Optional[str] = None) -> ChatModes:
    """Le modalità di ciò che gira adesso: l'incognito del turno, poi la conversazione (`thread_id` o quella del turno)."""
    if incognito_turn():
        return INCOGNITO
    return of_thread(thread_id or current_conversation())


def of_state(state: Mapping[str, Any]) -> ChatModes:
    """Le modalità di un turno del grafo; un task ha quelle della conversazione da cui nasce (`context_thread_id`)."""
    if state.get("incognito"):
        return INCOGNITO
    return of_thread(state.get("context_thread_id") or state.get("thread_id"))


def set_modes(thread_id: str, *, isolated: Optional[bool] = None, clean: Optional[bool] = None) -> ChatModes:
    """Salva le modalità indicate (None lascia quella che c'è) e restituisce quelle della conversazione."""
    if isolated is not None or clean is not None:
        thread_store.set_thread_modes(thread_id, isolated=isolated, clean=clean)
        if isolated:  # la revisione di sé non ne tiene niente (docs/review/REVIEW_DESIGN.md, 1)
            from app.review import store as review_store
            review_store.forget(thread_id)
    return of_thread(thread_id)


def isolated_threads() -> Set[str]:
    """Le conversazioni isolate, per i lettori che ne scorrono più di una."""
    return thread_store.isolated_thread_ids()


def held_only_by(thread_id: str, sources: Iterable[str], isolated: Set[str]) -> bool:
    """Ciò che è stato detto nelle conversazioni `sources` regge solo su `thread_id`: le altre, se ci sono, sono isolate e
    non contano. "" è l'utente a mano, che conta sempre."""
    sources = set(sources)
    return thread_id in sources and sources - {thread_id} <= isolated


def visible(origin: Optional[str], thread_id: Optional[str] = None) -> bool:
    """Ciò che è nato nella conversazione `origin` si può leggere da quella di `thread_id` (o del turno in corso)."""
    here = conversation_of(thread_id) if thread_id else current_conversation()
    origin = conversation_of(origin)
    if origin == here:
        return True
    return not current(here).clean and not of_thread(origin).isolated


def refusal(tool_name: str, thread_id: Optional[str] = None) -> Optional[str]:
    """Perché il tool non si esegue in questa conversazione, o None. Vale all'esecuzione, non solo nell'elenco inviato al
    modello."""
    no_screen = surfaces.refusal(tool_name)  # non dipende dalla conversazione ma dal turno
    if no_screen:
        return no_screen
    if tool_name in _NOT_IN_INCOGNITO and incognito_turn():
        return f"Chat in incognito: questo strumento {_NOT_IN_INCOGNITO[tool_name]}, che qui non si salva."
    if tool_name not in _NOT_IN_CLEAN and tool_name not in _NOT_IN_ISOLATED:
        return None
    modes = current(conversation_of(thread_id))
    if modes.clean and tool_name in _NOT_IN_CLEAN:
        return f"Chat pulita: questo strumento {_NOT_IN_CLEAN[tool_name]}, che qui non entra. Rispondi con ciò che hai."
    if modes.isolated and tool_name in _NOT_IN_ISOLATED:
        return f"Chat isolata: questo strumento {_NOT_IN_ISOLATED[tool_name]}, che da qui non esce."
    return None


def offered_tools(tools: List[Dict[str, Any]], thread_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """I tool da mandare al modello: senza quelli che l'esecuzione rifiuterebbe, e per un ospite solo quelli del suo ruolo."""
    role = roles.current()
    offered = [t for t in tools if refusal(t["name"], thread_id) is None
               and (role is None or role.tools is None or t["name"] in role.tools)]
    if role is None or not role.fixed:
        return offered
    from app.users import grants
    return [grants.without_own(role, t) for t in offered]
