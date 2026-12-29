"""Le route di un ospite (U3_GUEST_CONTRACT, 3): le sole, con `me` e `logout`, che accettano la sua sessione."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent import identity
from app.agent.stream_session import SSE_HEADERS
from app.api import guest_runner
from app.api.deps import rate_limited, signed_in
from app.api.routes.auth import Discreet
from app.users import roles, store
from app.users.auth import Caller

router = APIRouter(prefix="/v1/guest", tags=["guest"], route_class=Discreet)


def guest_caller(caller: Caller = Depends(signed_in)) -> Caller:
    """Solo un ospite entrato dal browser: l'amministratore usa le sue route, e la conversazione nasce dalla sessione."""
    if caller.role.id != roles.GUEST.id or not caller.session_id:
        raise HTTPException(status_code=403, detail={"code": "not_a_guest", "message": "Questa pagina è degli ospiti."})
    return caller


class GuestMessage(BaseModel):
    """Testo e quanti messaggi tenere, nient'altro: thread, modello, immagini e modalità non si scelgono."""
    model_config = ConfigDict(extra="forbid")
    text: str
    keep: Optional[int] = Field(default=None, ge=0)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        if len(value) > roles.GUEST.max_input_chars:
            raise ValueError(f"al più {roles.GUEST.max_input_chars} caratteri")
        if not value.strip():
            raise ValueError("manca il testo")
        return value.strip()


@router.get("")
def status(caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    limit = roles.GUEST.turns_per_day
    return {"name": caller.user.name, "assistant_name": identity.current().name,
            "turns_left": max(0, limit - store.turns_used(caller.user.id)), "turns_per_day": limit,
            "expires_at": caller.user.expires_at, "busy": guest_runner.busy()}


@router.post("/message")
@rate_limited
def message(body: GuestMessage, request: Request, caller: Caller = Depends(guest_caller)):
    sess = guest_runner.start(caller, body.text, body.keep)
    return StreamingResponse(guest_runner.stream(sess, request.is_disconnected), media_type="text/event-stream",
                             headers=SSE_HEADERS)


@router.post("/stop", status_code=204)
def stop(caller: Caller = Depends(guest_caller)) -> None:
    guest_runner.stop(caller.session_id)


@router.delete("/chat", status_code=204)
def forget(caller: Caller = Depends(guest_caller)) -> None:
    guest_runner.forget(caller.session_id)
