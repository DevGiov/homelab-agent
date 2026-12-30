"""Accesso: creazione del primo utente, login, sessioni e chiavi con nome (docs/users/USERS_DESIGN.md, 3), e gli ospiti
gestiti dall'amministratore (U3_GUEST_CONTRACT, 5)."""
from typing import Annotated, Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.api.deps import any_caller, signed_in, verify_api_key
from app.devices.registry import clean_text
from app.security import audit_log
from app.users import auth, passwords, roles, store, throttle
from app.users.auth import Caller


class Discreet(APIRoute):
    """Un errore di validazione non ripete ciò che è stato scritto: potrebbe essere una password."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def discreet(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError as e:
                raise RequestValidationError([{k: v for k, v in error.items() if k != "input"} for error in e.errors()]) from None

        return discreet


router = APIRouter(prefix="/v1/auth", tags=["auth"], route_class=Discreet)

WRONG = "Nome o password sbagliati."


def _error(status: int, code: str, message: str, headers: Optional[Dict[str, str]] = None) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message}, headers=headers)


def _not_blank(value: str) -> str:
    cleaned = clean_text(value)
    if not cleaned:
        raise ValueError("serve un nome")
    return cleaned


Name = Annotated[str, Field(max_length=60), AfterValidator(_not_blank)]
NewPassword = Annotated[str, Field(min_length=passwords.MIN_CHARS, max_length=passwords.MAX_CHARS, repr=False)]
AnyPassword = Annotated[str, Field(max_length=passwords.MAX_CHARS, repr=False)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Setup(_Body):
    name: Name
    password: NewPassword


class Login(_Body):
    name: Annotated[str, Field(max_length=60)]
    password: AnyPassword


class PasswordChange(_Body):
    current: AnyPassword
    new: NewPassword
    revoke_keys: bool = False


class KeyRequest(_Body):
    name: Name


# Il punto iniziale è dei giocatori Minecraft da Bedrock
GameName = Annotated[str, Field(pattern=r"^\.?[A-Za-z0-9_]{1,32}$")]


class GuestRequest(_Body):
    name: Name
    password: NewPassword
    # Da dire sempre: un accesso senza scadenza non deve nascere per dimenticanza
    expires_in_days: Optional[Annotated[int, Field(ge=1, le=90)]]
    role: Annotated[str, Field(max_length=40)] = roles.GUEST.id
    game_name: Optional[GameName] = None


class GameNameChange(_Body):
    game_name: Optional[GameName]


class RoleChange(_Body):
    role: Annotated[str, Field(max_length=40)]


class GuestPassword(_Body):
    password: NewPassword


def own_session(caller: Caller) -> Caller:
    if caller.session_id is None:
        raise _error(403, "browser_only", "Si fa solo dalla pagina web, dopo il login.")
    return caller


def in_browser(caller: Caller = Depends(verify_api_key)) -> Caller:
    """Password, sessioni e chiavi (e gli ospiti) li cambia solo l'amministratore entrato con la password: una chiave
    rubata a uno script non può crearne altre né chiudere fuori il proprietario."""
    return own_session(signed_in(caller))


def _https(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip() == "https"


def _enter(request: Request, response: Response, user: store.User) -> Dict[str, Any]:
    client = clean_text(request.headers.get("user-agent", ""))[:200]
    cookies = [(auth.COOKIE, store.open_session(user.id, client), store.SESSION_MAX)]
    if roles.role_of(user.role) is roles.ADMIN:  # quello di un ospite toglierebbe all'amministratore la sua protezione
        cookies.append((auth.KNOWN_COOKIE, store.remember_browser(user.id), store.KNOWN_MAX))
    for name, value, lasts in cookies:
        response.set_cookie(name, value, max_age=int(lasts.total_seconds()), httponly=True, samesite="strict",
                            secure=_https(request), path="/v1")
    return {"user": {"id": user.id, "name": user.name}}


def _leave(response: Response) -> None:
    response.delete_cookie(auth.COOKIE, path="/v1", httponly=True, samesite="strict")


def _log(event: str, **details: Any) -> None:
    audit_log.log_tool_call(event, details, registry="auth")


@router.get("/open", status_code=204)
def still_open() -> None:
    """204 finché non esiste un utente, poi 401: il proxy del frontend decide così se servire `/config.json`."""
    if store.active():
        raise _error(401, "login_required", auth.MISSING)


@router.get("/me")
def me(caller: Caller = Depends(any_caller)) -> Dict[str, Any]:
    user = caller.user
    # La conversazione di un ospite nasce dall'id della sua sessione: non serve che lo conosca
    return {"login": user is not None, "session_id": caller.session_id if caller.role is roles.ADMIN else None,
            "user": {"id": user.id, "name": user.name} if user else None, "role": caller.role.id if user else None}


def _refuse_foreign(request: Request) -> None:
    # Il cookie `Strict` non basta: qui si entra, e un altro sito potrebbe far entrare con un account suo
    if not auth.own_page(request):
        raise _error(403, "foreign_origin", auth.FOREIGN)


@router.post("/setup", status_code=201, dependencies=[Depends(verify_api_key), Depends(_refuse_foreign)])
def setup(body: Setup, request: Request, response: Response) -> Dict[str, Any]:
    """Il primo utente, che è l'amministratore. Da qui in poi si entra solo con un accesso."""
    try:
        user = store.create_first(body.name, body.password)
    except store.Exists:
        raise _error(409, "exists", "Un accesso c'è già: entra con quello.") from None
    _log("login_setup", name=user.name)
    return _enter(request, response, user)


def _count_of(name: str, user: Optional[store.User], own: str) -> str:
    """Il conto su cui cade un errore. Chi sbaglia apposta sul nome del proprietario non deve chiudere fuori lui: un browser
    da cui è già entrato, e una sessione aperta, hanno un conto loro. Una password nuova (anche da `python -m app.users
    reset`) riparte da zero."""
    return "\n".join((name.casefold(), user.password_changed_at if user else "", own))


def _check_password(name: str, password: str, *, browser: str = "", session: str = "") -> store.User:
    """L'utente, o 401 senza dire se è il nome o la password. Oltre i tentativi liberi, o con troppi login insieme: 429."""
    try:
        with passwords.place():
            user = store.by_name(name)
            own = session or (browser if user and browser and store.knows_browser(user.id, browser) else "")
            count = _count_of(name, user, own)
            if wait := throttle.attempt(count):
                raise _error(429, "wait", f"Troppi tentativi: riprova tra {wait} secondi.", {"Retry-After": str(wait)})
            right = passwords.matches(password, user.password_hash if user else passwords.nobody())
    except passwords.Busy:
        raise _error(429, "busy", "Troppi accessi insieme: riprova tra qualche secondo.", {"Retry-After": "3"}) from None
    if not right or user is None:
        _log("login_failed", known=user is not None)
        raise _error(401, "wrong_credentials", WRONG)
    throttle.succeeded(count)
    return user


@router.post("/login", dependencies=[Depends(_refuse_foreign)])
def login(body: Login, request: Request, response: Response) -> Dict[str, Any]:
    if store.empty():
        raise _error(409, "no_user", "Non c'è nessun utente. Creane uno da dentro il contenitore: python -m app.users create <nome>")
    user = _check_password(clean_text(body.name), body.password, browser=request.cookies.get(auth.KNOWN_COOKIE, ""))
    if user.expired():
        _log("login_failed", known=True)
        raise _error(401, "wrong_credentials", WRONG)
    _log("login", name=user.name)
    return _enter(request, response, user)


@router.post("/logout", status_code=204)
def logout(response: Response, caller: Caller = Depends(signed_in)) -> None:
    store.close_session(caller.user.id, own_session(caller).session_id)
    _leave(response)


@router.post("/password", status_code=204)
def change_password(body: PasswordChange, request: Request, response: Response, caller: Caller = Depends(in_browser)) -> None:
    """Chiude tutte le sessioni e ne apre una nuova per questo browser: una copia del cookie di prima non vale più."""
    _check_password(caller.user.name, body.current, session=caller.session_id)
    store.set_password(caller.user.id, body.new, revoke_keys=body.revoke_keys)
    _enter(request, response, caller.user)
    _log("password_change", name=caller.user.name)


@router.get("/sessions")
def sessions(caller: Caller = Depends(in_browser)) -> Dict[str, Any]:
    return {"sessions": [{**s, "current": s["id"] == caller.session_id} for s in store.list_sessions(caller.user.id)]}


@router.delete("/sessions", status_code=204)
def close_others(caller: Caller = Depends(in_browser)) -> None:
    """Tutte tranne questa."""
    store.close_other_sessions(caller.user.id, caller.session_id)


@router.delete("/sessions/{session_id}", status_code=204)
def close_session(session_id: str, caller: Caller = Depends(in_browser)) -> None:
    if not store.close_session(caller.user.id, session_id):
        raise _error(404, "not_found", "Sessione già chiusa.")


@router.get("/keys")
def keys(caller: Caller = Depends(in_browser)) -> Dict[str, Any]:
    return {"keys": store.list_keys(caller.user.id)}


@router.post("/keys", status_code=201)
def create_key(body: KeyRequest, caller: Caller = Depends(in_browser)) -> Dict[str, Any]:
    try:
        key, value = store.create_key(caller.user.id, body.name)
    except store.Exists:
        raise _error(409, "exists", "C'è già una chiave con questo nome.") from None
    _log("access_key_create", name=body.name)
    return {"key": key, "value": value}


@router.delete("/keys/{key_id}", status_code=204)
def delete_key(key_id: str, caller: Caller = Depends(in_browser)) -> None:
    if not store.delete_key(caller.user.id, key_id):
        raise _error(404, "not_found", "Chiave già revocata.")
    _log("access_key_delete", id=key_id)


# --- Ospiti (solo l'amministratore, dal browser) ---

NAME_TAKEN = "Questo nome di gioco è già di un altro utente."


def _guest(user_id: str) -> store.User:
    """L'ospite con questo id. Un amministratore non si cambia e non si elimina da qui."""
    user = store.by_id(user_id)
    if user is None:
        raise _error(404, "not_found", "Questo utente non c'è più.")
    if roles.role_of(user.role) is roles.ADMIN:
        raise _error(403, "not_a_guest", "Da qui si cambiano solo gli ospiti.")
    return user


def _listed(user: store.User, linked: bool = False) -> Dict[str, Any]:
    return {"id": user.id, "name": user.name, "role": roles.role_of(user.role).id, "role_label": roles.role_of(user.role).label, "expires_at": user.expires_at,
            "expired": user.expired(), "last_access_at": user.last_access_at, "turns_today": store.turns_used(user.id),
            "telegram": linked, "game_name": user.game_name}


@router.get("/users", dependencies=[Depends(in_browser)])
def users() -> Dict[str, Any]:
    linked = store.telegram_linked()
    return {"users": [_listed(user, user.id in linked) for user in store.list_users()]}


@router.delete("/users/{user_id}/telegram", status_code=204, dependencies=[Depends(in_browser)])
def unlink_telegram(user_id: str) -> None:
    user = _guest(user_id)
    store.unlink_telegram(user.id)
    _log("user_telegram_unlink", name=user.name)


def _assignable(role_id: str) -> str:
    """Un ruolo che esiste e non è quello dell'amministratore: da qui non ne nasce un secondo."""
    if role_id == roles.ADMIN.id or roles.role_of(role_id).id != role_id:
        raise _error(422, "bad_role", "Questo ruolo non c'è, o non si può assegnare.")
    return role_id


@router.put("/users/{user_id}/role", dependencies=[Depends(in_browser)])
def change_role(user_id: str, body: RoleChange) -> Dict[str, Any]:
    """Vale subito, anche per un turno in corso (`roles.current_now`)."""
    user, role_id = _guest(user_id), _assignable(body.role)
    store.set_role(user.id, role_id)
    store.sweep_chats()  # un ruolo che conserva meno vale anche per ciò che c'è già
    _log("user_role", name=user.name, role=roles.role_of(role_id).label)
    return {"user": _listed(_guest(user_id), user_id in store.telegram_linked())}


@router.put("/users/{user_id}/game-name", dependencies=[Depends(in_browser)])
def change_game_name(user_id: str, body: GameNameChange) -> Dict[str, Any]:
    user = _guest(user_id)
    try:
        store.set_game_name(user.id, body.game_name)
    except store.NameTaken:
        raise _error(409, "name_taken", NAME_TAKEN) from None
    _log("user_game_name", name=user.name, game_name=body.game_name)
    return {"user": _listed(_guest(user_id), user_id in store.telegram_linked())}


@router.post("/users", status_code=201, dependencies=[Depends(in_browser)])
def create_guest(body: GuestRequest) -> Dict[str, Any]:
    """Un utente con un ruolo: un secondo amministratore non si crea da qui."""
    try:
        user = store.create_guest(body.name, body.password, body.expires_in_days, _assignable(body.role), body.game_name)
    except store.NameTaken:
        raise _error(409, "name_taken", NAME_TAKEN) from None
    except store.Exists:
        raise _error(409, "exists", "C'è già un utente con questo nome.") from None
    _log("guest_create", name=user.name, expires_in_days=body.expires_in_days, role=roles.role_of(user.role).label)
    return {"user": _listed(user)}


@router.post("/users/{user_id}/password", status_code=204, dependencies=[Depends(in_browser)])
def guest_password(user_id: str, body: GuestPassword) -> None:
    """Chiude le sessioni dell'ospite, e con loro la sua conversazione."""
    user = _guest(user_id)
    store.set_password(user.id, body.password, revoke_keys=True)
    _log("guest_password", name=user.name)


@router.delete("/users/{user_id}", status_code=204, dependencies=[Depends(in_browser)])
def delete_guest(user_id: str) -> None:
    user = _guest(user_id)
    store.delete_guest(user.id)
    _log("guest_delete", name=user.name)
