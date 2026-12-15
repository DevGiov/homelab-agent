"""Immagini esterne nelle risposte (W25). Il browser non carica da solo un'immagine di un altro host (ISS-74): la chiede
qui. Il backend la scarica solo da un host ammesso (Impostazioni > Sicurezza), anche dopo ogni redirect, e solo se è
davvero un'immagine di dimensione ragionevole. Così il sito non vede l'indirizzo dell'utente e un'immagine scritta dal
modello non può portare dati verso un host qualsiasi.

Resta che l'indirizzo, query compresa, arriva all'host ammesso: la lista dice dove si può andare, non che cosa si può
mandare (come per `http_get`)."""
import logging
import urllib.error
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.api.deps import verify_api_key
from app.security import network

logger = logging.getLogger("api.media")

router = APIRouter(tags=["media"], dependencies=[Depends(verify_api_key)])

MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_TIMEOUT = 10.0
# Aperta da sola (un link), la risposta non esegue nulla: nessuno script, nessuna risorsa, documento in sandbox
_RESPONSE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, max-age=3600",
}


def _refuse(http_status: int, code: str, message: str, **extra: Any) -> HTTPException:
    detail: Dict[str, Any] = {"code": code, "message": message, **extra}
    return HTTPException(status_code=http_status, detail=detail)


@router.get("/v1/media/image")
def proxied_image(url: str = Query(..., min_length=1, max_length=2048)) -> Response:
    """L'immagine all'indirizzo `url`, scaricata dal backend. 403 se l'host non è ammesso o è interno, 415 se non è
    un'immagine, 413 se supera 5 MB, 502 se il sito non risponde."""
    try:
        verdict = network.check_url(url)
    except network.NetworkBlocked as e:
        raise _refuse(403, "blocked", str(e)) from e
    if not verdict.allowed:
        raise _refuse(403, "host_not_allowed", f"L'host '{verdict.host}' non è tra quelli ammessi: l'immagine non si carica.",
                      host=verdict.host)
    try:
        res = network.fetch(url, timeout=IMAGE_TIMEOUT, max_bytes=MAX_IMAGE_BYTES + 1, listed_hops_only=True)
    except network.NetworkBlocked as e:
        raise _refuse(403, "blocked", str(e)) from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        logger.info(f"Immagine {verdict.host} non scaricata: {e}")
        raise _refuse(502, "unreachable", f"Il sito {verdict.host} non ha risposto.") from e
    if res.status >= 400:
        raise _refuse(502, "upstream_error", f"Il sito {verdict.host} ha risposto {res.status}.", status=res.status)
    content_type = next((v for k, v in res.headers.items() if k.lower() == "content-type"), "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type.startswith("image/"):
        raise _refuse(415, "not_an_image", "L'indirizzo non è un'immagine.", content_type=media_type or None)
    if len(res.body) > MAX_IMAGE_BYTES:
        raise _refuse(413, "too_large", "L'immagine supera 5 MB.")
    return Response(content=res.body, media_type=media_type, headers=_RESPONSE_HEADERS)
