"""Dipendenze condivise dai router: autenticazione via API key e rate limiting."""
import secrets
from typing import Optional

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings
from app.memory import incognito_store

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
limiter = Limiter(key_func=get_remote_address)

# Limite per le route che eseguono l'agente (l'endpoint deve ricevere `request: Request`)
rate_limited = limiter.limit(settings.rate_limit)


def valid_api_key(key: Optional[str]) -> bool:
    expected_key = settings.api_secret_key.strip()
    # compare_digest: il tempo di confronto non rivela quanti caratteri della chiave sono corretti
    return not expected_key or bool(key and secrets.compare_digest(key.encode(), expected_key.encode()))


def verify_api_key(x_api_key: Optional[str] = Security(api_key_header)):
    if not valid_api_key(x_api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")
    return x_api_key


def refuse_incognito(thread_id: Optional[str]) -> None:
    """409 `incognito` per chi sta per salvare qualcosa sotto l'id di una conversazione in incognito: la porterebbe su
    disco. Vale anche come dipendenza delle route con `{thread_id}`."""
    if incognito_store.has(thread_id):
        raise HTTPException(status_code=409, detail={"code": "incognito",
                                                     "message": "La conversazione è in incognito: non si salva."})
