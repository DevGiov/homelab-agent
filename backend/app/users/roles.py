"""I ruoli e chi sta girando adesso (docs/users/U3_GUEST_CONTRACT.md).

`role_var` è None per l'amministratore (e per tutto ciò che non nasce da un ospite): le difese guardano solo se c'è un
ruolo. Lo imposta chi avvia il turno di un ospite; i thread che il turno apre lo copiano (`contextvars.copy_context`),
come `chat_modes.incognito_var`. Il modulo non importa niente dell'applicazione: lo leggono anche i provider e i tool."""
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing import FrozenSet, Iterator, Optional


@dataclass(frozen=True)
class Role:
    """`None` vuol dire senza limite. `tools`: i nomi esatti dei tool che il ruolo può usare."""
    id: str
    label: str
    tools: Optional[FrozenSet[str]] = None
    turns_per_day: Optional[int] = None
    turn_seconds: Optional[int] = None
    max_input_chars: Optional[int] = None
    max_answer_tokens: Optional[int] = None


ADMIN = Role("admin", "Amministratore")
# L'editor dei ruoli viene con la fase 2b: fino ad allora i valori stanno qui
GUEST = Role("guest", "Ospite", tools=frozenset({"web_search"}), turns_per_day=30, turn_seconds=120, max_input_chars=2000,
             max_answer_tokens=2048)


def role_of(value: Optional[str]) -> Role:
    """Il ruolo salvato. Uno che non si conosce vale `guest`: mai `admin` per sbaglio."""
    return ADMIN if value == ADMIN.id else GUEST


role_var: contextvars.ContextVar[Optional[Role]] = contextvars.ContextVar("turn_role", default=None)
# Il nome di chi sta girando, per la riga dell'audit
actor_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("turn_actor", default=None)


def current() -> Optional[Role]:
    return role_var.get()


@contextmanager
def run_as(role: Role, actor: str) -> Iterator[None]:
    """Il blocco, e i thread che ne copiano il contesto, girano con questo ruolo."""
    tokens = role_var.set(role), actor_var.set(actor)
    try:
        yield
    finally:
        role_var.reset(tokens[0])
        actor_var.reset(tokens[1])
