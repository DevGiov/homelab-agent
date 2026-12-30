"""Chi sta chiamando l'API. Finché non esiste un utente vale `API_SECRET_KEY`, come sempre; dal primo utente in poi valgono
solo una sessione (cookie) o una chiave con nome, e `API_SECRET_KEY` resta la chiave con cui si cifrano le credenziali."""
import secrets
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

from app.core.config import settings
from app.users import roles, store
from app.users.store import User

COOKIE = "agent_session"
KNOWN_COOKIE = "agent_browser"  # non fa entrare: vedi store.remember_browser
MISSING = "Serve un accesso: entra dalla pagina di login."
FOREIGN = "Richiesta da un'altra pagina rifiutata."
NOT_ALLOWED = "Questa parte è riservata all'amministratore."
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


@dataclass(frozen=True)
class Caller:
    """`user` è None finché nessuno ha creato un accesso. `session_id` c'è solo per chi entra dal browser, `key_id` per chi
    usa una chiave con nome, `telegram_id` per un utente che scrive dal suo Telegram."""
    user: Optional[User] = None
    session_id: Optional[str] = None
    key_id: Optional[str] = None
    telegram_id: Optional[str] = None

    @property
    def seat(self) -> Optional[str]:
        """Da dove parla: la conversazione in memoria di un utente nasce da qui, mai da ciò che manda."""
        return store.telegram_seat(self.telegram_id) if self.telegram_id else self.session_id

    @property
    def role(self) -> roles.Role:
        """Senza utente chiama chi ha la chiave dell'installazione: l'amministratore."""
        return roles.ADMIN if self.user is None else roles.role_of(self.user.role)

    def revoked(self) -> Optional[str]:
        """Perché chi è entrato così non può più continuare, o None. Per ciò che dura, come una chiamata."""
        if self.session_id:
            return None if store.session_open(self.session_id) else "La sessione è finita: entra di nuovo."
        if self.telegram_id:
            user = store.telegram_user(self.telegram_id)
            return None if user is not None and self.user is not None and user.id == self.user.id else "Telegram non è più collegato."
        if self.key_id:
            return None if store.key_exists(self.key_id) else "La chiave è stata revocata."
        return "Ora serve un accesso: ricarica la pagina." if self.user is None and store.active() else None


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def own_page(conn: HTTPConnection, *, required: bool = False) -> bool:
    """La richiesta viene da una pagina di questa installazione. Un client che non è un browser non manda `Origin`: con
    `required` non basta."""
    origin = conn.headers.get("origin")
    if not origin:
        return not required
    return origin in settings.cors_origins or (
        urlsplit(origin).hostname is not None
        and urlsplit(origin).hostname == urlsplit(f"//{conn.headers.get('host', '')}").hostname)


def valid_installation_key(key: Optional[str]) -> bool:
    expected = settings.api_secret_key.strip()
    # compare_digest: il tempo di confronto non rivela quanti caratteri della chiave sono corretti
    return not expected or bool(key and secrets.compare_digest(key.encode(), expected.encode()))


def identify(conn: HTTPConnection, key: Optional[str], *, guests: bool = False) -> Caller:
    """Chi chiama, o `Refused`. Senza `guests` passa solo l'amministratore: chi accetta un ospite lo dice."""
    if not store.active():
        if valid_installation_key(key):
            return Caller()
        raise Refused(401, "unauthorized", "Invalid or missing X-API-Key header")
    if key and (found := store.key_user(key)):
        return Caller(found[0], key_id=found[1])
    token = conn.cookies.get(COOKIE)
    found = store.session_user(token) if token else None
    if found is None:
        raise Refused(401, "login_required", MISSING)
    # Il cookie lo manda il browser da solo, anche per la pagina di un altro servizio sullo stesso dominio
    if conn.scope.get("method", "") not in _SAFE_METHODS and not own_page(conn, required=True):
        raise Refused(403, "foreign_origin", FOREIGN)
    caller = Caller(*found)
    if not guests and caller.role is not roles.ADMIN:
        raise Refused(403, "not_allowed", NOT_ALLOWED)
    return caller
