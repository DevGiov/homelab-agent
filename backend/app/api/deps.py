"""Dipendenze condivise dai router: chi chiama (app.users.auth) e rate limiting."""
from typing import Optional

from fastapi import Depends, HTTPException, Security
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
        return user_auth.identify(conn, x_api_key)
    except user_auth.Refused as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from None


def verify_api_key(caller: Caller = Depends(current_caller)) -> Caller:
    """La dipendenza dei router: senza un accesso valido non si passa."""
    return caller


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
