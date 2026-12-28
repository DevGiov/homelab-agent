"""Dipendenze condivise dai router: chi chiama (app.users.auth) e rate limiting."""
import asyncio
import time
from typing import Awaitable, Callable, Optional

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import HTTPConnection

from app.core.config import settings
from app.devices import auth
from app.devices.registry import Device
from app.memory import incognito_store
from app.users import auth as user_auth
from app.users import store as users_store
from app.users.auth import Caller

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
bearer = HTTPBearer(auto_error=False)
limiter = Limiter(key_func=get_remote_address)

# Limite per le route che eseguono l'agente (l'endpoint deve ricevere `request: Request`)
rate_limited = limiter.limit(settings.rate_limit)


def calling_device(credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer)) -> Device:
    """Il dispositivo che chiama, dalla sua chiave (`Authorization: Bearer`): quella dell'API qui non vale."""
    device = auth.device_from_key(credentials.credentials if credentials else "")
    if device is None:
        raise HTTPException(status_code=401, detail={"code": "unknown_device_key", "message": auth.UNKNOWN_KEY},
                            headers={"WWW-Authenticate": "Bearer"})
    return device


def current_caller(conn: HTTPConnection, x_api_key: Optional[str] = Security(api_key_header)) -> Caller:
    """Chi chiama: una sessione, una chiave con nome o, finché non esiste un utente, la chiave dell'installazione."""
    try:
        conn.state.caller = user_auth.identify(conn, x_api_key)
        return conn.state.caller
    except user_auth.Refused as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from None


def verify_api_key(caller: Caller = Depends(current_caller)) -> Caller:
    """La dipendenza dei router: senza un accesso valido non si passa."""
    return caller


REVOKED_EVERY_S = 5.0


def stops_listening(request: Request) -> Callable[[], Awaitable[bool]]:
    """Per uno stream: il client se n'è andato, o la sua sessione (o chiave) è stata chiusa mentre ascoltava."""
    caller: Optional[Caller] = getattr(request.state, "caller", None)
    checked = time.monotonic()

    async def stops() -> bool:
        nonlocal checked
        if await request.is_disconnected():
            return True
        if caller is None or time.monotonic() - checked < REVOKED_EVERY_S:
            return False
        checked = time.monotonic()
        return await asyncio.to_thread(caller.revoked) is not None

    return stops


def login_if_any(conn: HTTPConnection) -> None:
    """Per ciò che il browser apre senza intestazioni (un `EventSource`, un'immagine): aperto finché non esiste un utente, poi vuole il cookie."""
    if users_store.active():
        current_caller(conn, None)


def refuse_incognito(thread_id: Optional[str]) -> None:
    """409 `incognito` per chi sta per salvare qualcosa sotto l'id di una conversazione in incognito: la porterebbe su
    disco. Vale anche come dipendenza delle route con `{thread_id}`."""
    if incognito_store.has(thread_id):
        raise HTTPException(status_code=409, detail={"code": "incognito",
                                                     "message": "La conversazione è in incognito: non si salva."})
