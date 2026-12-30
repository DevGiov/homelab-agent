"""I ruoli creati dalla Web UI e le richieste degli utenti (U4_ROLES_CONTRACT, 4): solo l'amministratore entrato dal browser, come
password e utenti. Una chiave rubata a uno script non può allargare un ruolo né approvare per lui."""
from typing import Annotated, Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool

from app.api.routes.auth import Discreet, _not_blank, in_browser
from app.security import audit_log
from app.users import grants, requests, roles, store

router = APIRouter(prefix="/v1", tags=["roles"], route_class=Discreet, dependencies=[Depends(in_browser)])


class RoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, Field(max_length=40), AfterValidator(_not_blank)]
    tools: Annotated[Dict[Annotated[str, Field(max_length=200)], Literal["free", "ask"]], Field(max_length=300)]
    turns_per_day: Annotated[int, Field(ge=1, le=500)]
    turn_seconds: Annotated[int, Field(ge=30, le=600)]
    max_input_chars: Annotated[int, Field(ge=200, le=8000)]
    max_answer_tokens: Annotated[int, Field(ge=256, le=8192)]
    keep_days: Annotated[int, Field(ge=0, le=365)]
    telegram: StrictBool = False
    alongside: StrictBool = False
    fixed: Annotated[Dict[Annotated[str, Field(max_length=200)], Annotated[str, Field(max_length=100)]], Field(max_length=300)] = {}


def _error(status: int, code: str, message: str, **more: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **more})


def _log(event: str, **details: Any) -> None:
    audit_log.log_tool_call(event, details, registry="auth")


def _shown(role: roles.Role, users: int) -> Dict[str, Any]:
    return {"id": role.id, "label": role.label, "tools": dict(role.tools or {}), "turns_per_day": role.turns_per_day,
            "turn_seconds": role.turn_seconds, "max_input_chars": role.max_input_chars, "max_answer_tokens": role.max_answer_tokens,
            "keep_days": role.keep_days, "telegram": role.telegram, "alongside": role.alongside, "fixed": dict(role.fixed),
            "builtin": role.id in roles.BUILTIN, "users": users}


def _users_with() -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for user in store.list_users():
        role_id = roles.role_of(user.role).id
        counts[role_id] = counts.get(role_id, 0) + 1
    return counts


@router.get("/roles")
def list_roles() -> Dict[str, Any]:
    counts = _users_with()
    return {"roles": [_shown(role, counts.get(role.id, 0)) for role in (roles.ADMIN, roles.GUEST, *store.saved_roles())],
            "tools": grants.catalog()}


def _saved(role_id: str) -> roles.Role:
    if role_id in roles.BUILTIN:
        raise _error(403, "builtin", "Questo ruolo non si modifica: copialo.")
    role = store.saved_role(role_id)
    if role is None:
        raise _error(404, "not_found", "Questo ruolo non c'è più.")
    return role


def _save(role_id: Any, body: RoleBody, before: Optional[roles.Role] = None) -> Dict[str, Any]:
    bad = grants.refused(body.tools, before.tools or {} if before else {})
    if bad:
        raise _error(422, "bad_tool", f"«{grants.title(bad)}» non si può dare così a un ruolo.", tool=bad)
    bad = grants.bad_fixed(body.fixed, body.tools, before.fixed if before else {})
    if bad:
        raise _error(422, "bad_fixed", f"«{grants.title(bad)}» non si può legare così a chi lo chiede.", tool=bad)
    try:
        role = store.save_role(role_id, body.label, body.model_dump())
    except store.Exists:
        raise _error(409, "exists", "C'è già un ruolo con questo nome.") from None
    if role is None:
        raise _error(404, "not_found", "Questo ruolo non c'è più.")
    store.sweep_chats()  # un ruolo che conserva meno vale anche per ciò che c'è già
    _log("role_save", id=role.id, label=role.label, tools=dict(role.tools or {}), fixed=dict(role.fixed))
    return {"role": _shown(role, _users_with().get(role.id, 0))}


@router.post("/roles", status_code=201)
def create_role(body: RoleBody) -> Dict[str, Any]:
    return _save(None, body)


@router.put("/roles/{role_id}")
def change_role(role_id: str, body: RoleBody) -> Dict[str, Any]:
    return _save(role_id, body, _saved(role_id))


@router.delete("/roles/{role_id}", status_code=204)
def delete_role(role_id: str) -> None:
    role = _saved(role_id)
    if not store.delete_role(role_id):
        raise _error(409, "in_use", "Qualcuno ha ancora questo ruolo: prima cambiaglielo.")
    _log("role_delete", id=role_id, label=role.label)


# --- Richieste degli utenti ---

@router.get("/user-requests")
def list_requests(all: bool = False) -> Dict[str, Any]:
    return {"requests": requests.for_admin(all)}


def _decide(request_id: str, approve: bool) -> Dict[str, Any]:
    found = requests.get(request_id)
    if found is None:
        raise _error(404, "not_found", "Questa richiesta non c'è più.")
    if not requests.decide(request_id, approve, "web"):
        raise _error(409, "closed", "Questa richiesta è già stata decisa, o è scaduta.")
    return {"request": requests.get(request_id)}


@router.post("/user-requests/{request_id}/approve")
def approve(request_id: str) -> Dict[str, Any]:
    """Route `def`: lo strumento parte qui, in un thread."""
    return _decide(request_id, True)


@router.post("/user-requests/{request_id}/deny")
def deny(request_id: str) -> Dict[str, Any]:
    return _decide(request_id, False)
