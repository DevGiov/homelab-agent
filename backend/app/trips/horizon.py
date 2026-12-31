"""Un viaggio di Horizon, il servizio delle mappe (docs/maps/TRIP_CARD_CONTRACT.md): si legge com'è adesso e se ne passano
solo i campi della scheda (e di ciò che la scheda manda altrove, `app.trips.share`). Il viaggio dice dove va una persona: né il contenuto né l'indirizzo, che è la sua chiave,
finiscono nei log."""
import asyncio
import json
import logging
import re
import time
from typing import Annotated, Any, Dict, List, Optional, Tuple

import httpx
from pydantic import BaseModel, Field, HttpUrl, TypeAdapter

from app.core.config import settings

logger = logging.getLogger("trips")

# Il tempo per tutta la lettura, non per ogni pacchetto: una risposta a gocce non la allunga
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 3 * 1024 * 1024
STYLE_KEPT_SECONDS = 3600.0

_TRIPS = "/api/v1/trips/"
TRIP_ID = re.compile(r"[0-9a-f]{16}")
# Il tool che dà un viaggio: il nome del server MCP non è fisso, conta ciò che segue (la stessa regola della scheda)
TRIP_TOOL = re.compile(r"__trip_(plan|update|get)$")
# (id del viaggio, server MCP che lo ha dato)
Planned = Tuple[str, str]


def trips_in(steps: Any) -> List[Planned]:
    """I viaggi calcolati, cambiati o riletti in questi passi, dal più vecchio: gli stessi che fanno nascere la scheda."""
    found: Dict[str, str] = {}
    for step in steps if isinstance(steps, list) else []:
        tool = TRIP_TOOL.search(str(step.get("tool_name") or "")) if isinstance(step, dict) else None
        if not tool:
            continue
        result = step.get("result", step.get("output"))
        trip_id = result.get("trip_id") if isinstance(result, dict) and not result.get("error") else None
        if isinstance(trip_id, str) and TRIP_ID.fullmatch(trip_id):
            found.pop(trip_id, None)
            found[trip_id] = tool.string[:tool.start()]
    return list(found.items())


def with_trip_note(text: str, trips: List[Planned]) -> str:
    """Come l'agente rilegge una risposta con un viaggio: i risultati degli strumenti restano nel loro turno, e senza l'id un
    cambio diventa un viaggio nuovo."""
    return "\n".join([text, *(f"[Viaggio di questa risposta: trip_id {trip_id}. Per cambiarlo, anche solo l'ora, usa "
                              f"{server}__trip_update con questo id: un viaggio nuovo lascerebbe il vecchio in calendario.]"
                              for trip_id, server in trips)])


class TripError(Exception):
    """Perché una cosa chiesta su un viaggio non si fa: lo stato HTTP, il codice per la scheda e la frase per chi legge."""

    status, code, message = 502, "unavailable", "Il servizio delle mappe non risponde."

    def __init__(self) -> None:
        super().__init__(self.code)


class NotConfigured(TripError):
    """`HORIZON_URL` è vuoto."""

    status, code, message = 404, "not_configured", "Il servizio delle mappe non è configurato."


class NotFound(TripError):
    """Horizon non ha quel viaggio."""

    status, code, message = 404, "not_found", "Questo viaggio non c'è più."


class Unavailable(TripError):
    """Horizon è spento o la sua risposta non vale."""


Lon = Annotated[float, Field(ge=-180, le=180)]
Lat = Annotated[float, Field(ge=-90, le=90)]
Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class TripStop(BaseModel):
    name: str
    detail: str = ""
    lon: Lon
    lat: Lat
    minutes: int = 0
    unsure: str = ""
    rest: Optional[bool] = None
    hours: Optional[str] = None
    seconds: Optional[Amount] = None
    meters: Optional[Amount] = None
    arrive: Optional[str] = None
    leave: Optional[str] = None
    line: Optional[List[Tuple[Lon, Lat]]] = None


class Trip(BaseModel):
    """Ciò che riceve la scheda: ogni altro campo di Horizon resta qui."""

    id: str
    title: str
    seconds: Amount
    stopped_seconds: Amount
    meters: Amount
    reordered: bool
    late: bool
    attribution: str
    break_notes: Optional[List[str]] = None
    mode: str
    map_style: str
    stops: List[TripStop]


class _Place(BaseModel):
    name: str
    detail: str = ""
    lon: Lon
    lat: Lat


class _Stop(BaseModel):
    place: _Place
    minutes: int = 0
    unsure: str = ""
    rest: Optional[bool] = None
    hours: Optional[str] = None
    seconds: Optional[Amount] = None
    meters: Optional[Amount] = None
    arrive: Optional[str] = None
    leave: Optional[str] = None
    line: Optional[List[Tuple[Lon, Lat]]] = None


class _Options(BaseModel):
    mode: str


class _Asked(BaseModel):
    options: _Options


class _Answer(BaseModel):
    title: str
    asked: _Asked
    seconds: Amount
    stopped_seconds: Amount
    meters: Amount
    reordered: bool
    late: bool
    attribution: str
    break_notes: Optional[List[str]] = None
    stops: List[_Stop] = Field(min_length=1)


class _Settings(BaseModel):
    map_style: str


class _NoTripRequests(logging.Filter):
    """httpx scrive ogni richiesta con il suo indirizzo, e quello di un viaggio basta ad aprirlo."""

    def filter(self, record: logging.LogRecord) -> bool:
        return _TRIPS not in record.getMessage()


logging.getLogger("httpx").addFilter(_NoTripRequests())

# (indirizzo di Horizon, stile della mappa, fino a quando vale)
_style: Optional[Tuple[str, str, float]] = None
_now = time.monotonic


def forget_style() -> None:
    global _style
    _style = None


async def _get(client: httpx.AsyncClient, url: str) -> Any:
    """Il JSON di `url`: solo un 200, senza seguire rinvii, e non oltre `MAX_BYTES`."""
    async with client.stream("GET", url, headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as res:
        if res.status_code == 404:
            raise NotFound
        if res.status_code != 200:
            raise Unavailable
        body = bytearray()
        async for chunk in res.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise Unavailable
    return json.loads(bytes(body))


async def _map_style(client: httpx.AsyncClient, base: str) -> str:
    """Lo stile della mappa di sfondo, tenuto in memoria un'ora. Un errore non si tiene."""
    global _style
    if _style and _style[0] == base and _now() < _style[2]:
        return _style[1]
    try:
        answer = _Settings.model_validate(await _get(client, f"{base}/api/v1/settings"))
    except NotFound:
        # Manca la pagina delle impostazioni, non il viaggio
        raise Unavailable from None
    TypeAdapter(HttpUrl).validate_python(answer.map_style)
    _style = (base, answer.map_style, _now() + STYLE_KEPT_SECONDS)
    return answer.map_style


def configured() -> bool:
    return bool(settings.horizon_url.strip())


def page(trip_id: str) -> str:
    """La pagina del viaggio in Horizon, per chi la apre dal calendario o dal telefono; vuota se l'indirizzo non è di una pagina."""
    base = (settings.horizon_public_url.strip() or settings.horizon_url.strip()).rstrip("/")
    try:
        TypeAdapter(HttpUrl).validate_python(base)
    except ValueError:
        return ""
    return f"{base}/t/{trip_id}"


async def read_trip(trip_id: str, with_map: bool = True) -> Trip:
    """Il viaggio com'è adesso. `trip_id` è già controllato da chi chiama. `with_map`: anche lo stile della mappa, che serve
    solo alla scheda."""
    base = settings.horizon_url.strip().rstrip("/")
    if not base:
        raise NotConfigured
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=TIMEOUT_SECONDS) as client:
                answer = _Answer.model_validate(await _get(client, f"{base}{_TRIPS}{trip_id}"))
                style = await _map_style(client, base) if with_map else ""
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError, Unavailable) as e:
        # Solo il genere di errore: il messaggio di una risposta non valida ne ripete il contenuto
        logger.warning(f"Horizon non ha risposto come atteso ({type(e).__name__}).")
        raise Unavailable from None
    stops = [TripStop(**stop.model_dump(exclude={"place"}), **stop.place.model_dump()) for stop in answer.stops]
    return Trip(id=trip_id, mode=answer.asked.options.mode, map_style=style, stops=stops,
                **answer.model_dump(exclude={"asked", "stops"}))
