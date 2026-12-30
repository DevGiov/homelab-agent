"""I ruoli e chi sta girando adesso (docs/users/U3_GUEST_CONTRACT.md, U4_ROLES_CONTRACT.md).

`role_var` è None per l'amministratore (e per tutto ciò che non nasce da un ospite): le difese guardano solo se c'è un
ruolo. Lo imposta chi avvia il turno di un ospite; i thread che il turno apre lo copiano (`contextvars.copy_context`),
come `chat_modes.incognito_var`. Il modulo non importa niente dell'applicazione: lo leggono anche i provider e i tool. I
ruoli creati dalla Web UI stanno in `users.db`: come leggerli lo dice `app.users.store` (`read_with`)."""
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Callable, Iterator, Mapping, Optional

FREE, ASK = "free", "ask"


@dataclass(frozen=True)
class Role:
    """`None` vuol dire senza limite. `tools`: il nome esatto di ogni strumento che il ruolo può usare, e se parte da solo
    (`free`) o diventa una richiesta all'amministratore (`ask`). `keep_days`: per quanto si tengono le conversazioni; 0, mai."""
    id: str
    label: str
    tools: Optional[Mapping[str, str]] = None
    turns_per_day: Optional[int] = None
    turn_seconds: Optional[int] = None
    max_input_chars: Optional[int] = None
    max_answer_tokens: Optional[int] = None
    keep_days: int = 0
    # Può collegare il suo Telegram; può lavorare mentre lavora l'amministratore, se il modello ha due posti (U5_TELEGRAM_CONTRACT)
    telegram: bool = False
    alongside: bool = False
    # Strumento -> l'argomento che vale sempre `own_name`, il nome di gioco di chi sta usando il ruolo (U6_FIXED_ARGS_CONTRACT)
    fixed: Mapping[str, str] = MappingProxyType({})
    own_name: Optional[str] = None

    def of(self, own_name: Optional[str]) -> "Role":
        """Il ruolo di una persona: senza un nome di gioco non ha gli strumenti che lo vogliono."""
        if not self.fixed:
            return self
        tools = self.tools if own_name else {k: v for k, v in (self.tools or {}).items() if k not in self.fixed}
        return replace(self, tools=MappingProxyType(dict(tools or {})), own_name=own_name)


ADMIN = Role("admin", "Amministratore")
GUEST = Role("guest", "Ospite", tools=MappingProxyType({"web_search": FREE}), turns_per_day=30, turn_seconds=120,
             max_input_chars=2000, max_answer_tokens=2048)
BUILTIN = (ADMIN.id, GUEST.id)
# Senza `users.db` ci sono solo i ruoli del codice
_saved: Callable[[str], Optional[Role]] = {}.get
_of_user: Callable[[str], Optional[Role]] = {}.get


def read_with(saved: Callable[[str], Optional[Role]], of_user: Callable[[str], Optional[Role]]) -> None:
    global _saved, _of_user
    _saved, _of_user = saved, of_user


def role_of(value: Optional[str]) -> Role:
    """Il ruolo con questo id. Uno che non si conosce vale `guest`: mai `admin` per sbaglio."""
    if value == ADMIN.id:
        return ADMIN
    return GUEST if value == GUEST.id or not value else _saved(value) or GUEST


role_var: contextvars.ContextVar[Optional[Role]] = contextvars.ContextVar("turn_role", default=None)
# Il nome di chi sta girando, per la riga dell'audit
actor_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("turn_actor", default=None)


# Di chi è il turno e in quale sua conversazione salvata: servono a una richiesta all'amministratore
user_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("turn_user", default=None)
chat_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("turn_chat", default=None)

_NOBODY = Role("nobody", "Nessuno", tools=MappingProxyType({}))


def current() -> Optional[Role]:
    return role_var.get()


def current_now() -> Optional[Role]:
    """Il ruolo com'è adesso: tolto uno strumento, cambiato ruolo o eliminato l'utente, vale anche a turno partito."""
    started, user_id = role_var.get(), user_var.get()
    if started is None or user_id is None:
        return started
    now = _of_user(user_id)
    return _NOBODY if now is None or now is ADMIN else now


@contextmanager
def run_as(role: Role, actor: str, user_id: Optional[str] = None, chat_id: Optional[str] = None) -> Iterator[None]:
    """Il blocco, e i thread che ne copiano il contesto, girano con questo ruolo."""
    values = ((role_var, role), (actor_var, actor), (user_var, user_id), (chat_var, chat_id))
    tokens = [(var, var.set(value)) for var, value in values]
    try:
        yield
    finally:
        for var, token in tokens:
            var.reset(token)
