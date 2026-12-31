"""Il viaggio della scheda nella chat (docs/maps/TRIP_CARD_CONTRACT.md): si chiede a Horizon, e qui si legge soltanto.
Dietro `verify_api_key`."""
from fastapi import APIRouter, Depends, HTTPException, Path

from app.api.deps import verify_api_key
from app.trips import horizon

router = APIRouter(tags=["trips"], dependencies=[Depends(verify_api_key)])


def _refusal(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@router.get("/v1/trips/{trip_id}", response_model=horizon.Trip, response_model_exclude_none=True)
async def get_trip(trip_id: str = Path(pattern=r"^[0-9a-f]{16}$")) -> horizon.Trip:
    """404 `not_configured` o `not_found`, 502 `unavailable`."""
    try:
        return await horizon.read_trip(trip_id)
    except horizon.NotConfigured:
        raise _refusal(404, "not_configured", "Il servizio delle mappe non è configurato.") from None
    except horizon.NotFound:
        raise _refusal(404, "not_found", "Questo viaggio non c'è più.") from None
    except horizon.Unavailable:
        raise _refusal(502, "unavailable", "Il servizio delle mappe non risponde.") from None
