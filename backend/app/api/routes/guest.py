"""Le route di chi non è l'amministratore (U3_GUEST_CONTRACT, 3; U4_ROLES_CONTRACT, 4): le sole, con `me` e `logout`, che
accettano la sua sessione. L'utente viene dalla sessione: di una conversazione o richiesta di un altro si legge 404."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent import identity
from app.agent.stream_session import SSE_HEADERS
from app.api import guest_runner
from app.api.deps import rate_limited, signed_in
from app.api.routes.auth import Discreet
from app.channels import user_chat
from app.users import chats, grants, requests, roles, store
from app.users.auth import Caller

router = APIRouter(prefix="/v1/guest", tags=["guest"], route_class=Discreet)


def guest_caller(caller: Caller = Depends(signed_in)) -> Caller:
    """Solo chi è entrato dal browser e non è l'amministratore, che usa le sue route: la conversazione nasce dalla sessione."""
    if caller.role is roles.ADMIN or not caller.session_id:
        raise HTTPException(status_code=403, detail={"code": "not_a_guest", "message": "Questa pagina è degli ospiti."})
    return caller


MAX_INPUT_CHARS = 8000  # il più alto che un ruolo può avere


class GuestMessage(BaseModel):
    """Testo, quanti messaggi tenere e quale delle proprie conversazioni salvate, nient'altro: thread, modello, immagini e
    modalità non si scelgono. Il limite di lunghezza è del ruolo (`guest_runner.start`)."""
    model_config = ConfigDict(extra="forbid")
    text: str
    keep: Optional[int] = Field(default=None, ge=0)
    chat: Optional[str] = Field(default=None, max_length=64)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        if len(value) > MAX_INPUT_CHARS:
            raise ValueError(f"al più {MAX_INPUT_CHARS} caratteri")
        if not value.strip():
            raise ValueError("manca il testo")
        return value.strip()


def _telegram(caller: Caller) -> Dict[str, bool]:
    return {"allowed": caller.role.telegram, "linked": store.telegram_of(caller.user.id) is not None,
            "available": user_chat.available()}


@router.post("/telegram", status_code=201)
def telegram_code(caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    """Un codice per collegare il proprio Telegram: si vede solo in questa risposta."""
    if not caller.role.telegram:
        raise HTTPException(status_code=403, detail={"code": "not_allowed", "message": "Con questo accesso Telegram non si usa."})
    if not user_chat.available():
        raise HTTPException(status_code=409, detail={"code": "no_telegram", "message": "Telegram ora non è disponibile."})
    code, until = store.new_link_code(caller.user.id)
    return {"code": code, "link": user_chat.link(code), "expires_at": until}


@router.delete("/telegram", status_code=204)
def leave_telegram(caller: Caller = Depends(guest_caller)) -> None:
    store.unlink_telegram(caller.user.id)


@router.get("")
def status(caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    role = caller.role
    limit = role.turns_per_day
    return {"role_label": role.label, "max_input_chars": role.max_input_chars, "keep_days": role.keep_days,
            "tools": [{"title": grants.title(name), "access": access} for name in role.tools if (access := grants.access(role, name))],
            "name": caller.user.name, "assistant_name": identity.current().name,
            "turns_left": max(0, limit - store.turns_used(caller.user.id)), "turns_per_day": limit,
            "expires_at": caller.user.expires_at, "busy": guest_runner.busy(), "telegram": _telegram(caller)}


@router.post("/message")
@rate_limited
def message(body: GuestMessage, request: Request, caller: Caller = Depends(guest_caller)):
    sess = guest_runner.start(caller, body.text, body.keep, body.chat)
    return StreamingResponse(guest_runner.stream(sess, request.is_disconnected), media_type="text/event-stream",
                             headers=SSE_HEADERS)


@router.post("/stop", status_code=204)
def stop(caller: Caller = Depends(guest_caller)) -> None:
    guest_runner.stop(caller.session_id)


@router.delete("/chat", status_code=204)
def forget(caller: Caller = Depends(guest_caller)) -> None:
    guest_runner.forget(caller.session_id)


# --- Conversazioni salvate e richieste ---

def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "Questa conversazione non c'è più."})


@router.get("/chats")
def saved_chats(caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    chats.purge(caller.user.id, caller.role.keep_days)
    return {"chats": chats.list_chats(caller.user.id)}


@router.get("/chats/{chat_id}")
def saved_chat(chat_id: str, caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    chats.purge(caller.user.id, caller.role.keep_days)
    chat = chats.read(caller.user.id, chat_id)
    if chat is None:
        raise _not_found()
    return {"id": chat["id"], "title": chat["title"],
            "messages": [{"from": m["sender"], "text": m["text"], "at": m["at"]} for m in chat["messages"]]}


@router.delete("/chats/{chat_id}", status_code=204)
def delete_chat(chat_id: str, caller: Caller = Depends(guest_caller)) -> None:
    if not chats.delete(caller.user.id, chat_id):
        raise _not_found()


@router.get("/requests")
def own_requests(caller: Caller = Depends(guest_caller)) -> Dict[str, Any]:
    return {"requests": requests.of_user(caller.user.id)}
