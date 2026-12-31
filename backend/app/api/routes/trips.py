"""Il viaggio della scheda nella chat (docs/maps/TRIP_CARD_CONTRACT.md): si legge da Horizon, e da lì va in calendario o sul
telefono. L'id apre il viaggio a chi lo conosce: sta nel corpo della richiesta, perché gli indirizzi finiscono nei log (di
questo servizio e di ogni proxy che ha davanti). Dietro `verify_api_key`: solo l'amministratore."""
import asyncio
from contextlib import contextmanager
from typing import Iterator, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import verify_api_key
from app.trips import horizon, share

router = APIRouter(prefix="/v1/trips", tags=["trips"], dependencies=[Depends(verify_api_key)])


class Which(BaseModel):
    # `$` di Pydantic non accetta un a capo in fondo
    trip_id: str = Field(pattern=r"^[0-9a-f]{16}$")


class InCalendar(BaseModel):
    status: Literal["created", "updated"]
    uid: str


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except horizon.TripError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from None


@router.post("/read", response_model=horizon.Trip, response_model_exclude_none=True)
async def read(which: Which) -> horizon.Trip:
    """404 `not_configured` o `not_found`, 502 `unavailable` (come le altre due)."""
    with _refusals():
        return await horizon.read_trip(which.trip_id)


@router.post("/calendar", response_model=InCalendar)
async def to_calendar(which: Which) -> dict:
    """L'evento del viaggio, creato o aggiornato. 409 `no_departure`, 502 `calendar_failed`."""
    with _refusals():
        trip = await horizon.read_trip(which.trip_id, with_map=False)
        return await asyncio.to_thread(share.to_calendar, trip)


@router.post("/phone", status_code=204)
async def to_phone(which: Which) -> None:
    """Premere il pulsante è la conferma per questo messaggio. 409 `not_connected`, `no_chat` o `not_allowed`, 502 `not_sent`."""
    with _refusals():
        trip = await horizon.read_trip(which.trip_id, with_map=False)
        await asyncio.to_thread(share.to_phone, trip)
