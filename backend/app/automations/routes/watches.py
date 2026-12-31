"""Gli avvisi (docs/automations/WATCHES_DESIGN.md): la pagina li mostra, li mette in pausa, ne cambia il ritmo, li elimina. Si
creano solo in chat, dove la chiamata si prova e si conferma."""
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from app.automations.watches import quiet, service, store

router = APIRouter(prefix="/v1/automations/watches")


class WatchChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Optional[Literal["active", "paused"]] = None
    every_minutes: Optional[int] = None
    renew: Optional[Literal[True]] = None


def _call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except service.WatchError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from None


@router.get("")
def get_watches() -> Dict[str, Any]:
    """`running` False: lo scheduler delle automazioni è spento, e nessun avviso controlla. `quiet_hours`: `HH:MM-HH:MM` in cui
    non scrivono, o vuoto."""
    return {"watches": [service.view(w) for w in store.all_watches()], "running": service.running(), "quiet_hours": quiet.hours()}


@router.get("/unread")
def get_unread() -> Dict[str, int]:
    """Quanti messaggi degli avvisi non si sono ancora visti nell'app."""
    return {"unread": store.unread()}


@router.post("/seen", status_code=204)
def post_seen() -> None:
    store.mark_read()


@router.post("/{watch_id}/check")
def post_check(watch_id: str) -> Dict[str, Any]:
    """«Controlla adesso»."""
    return service.view(_call(service.check_now, watch_id))


@router.patch("/{watch_id}")
def patch_watch(watch_id: str, changes: WatchChanges) -> Dict[str, Any]:
    if changes.every_minutes is not None:
        _call(service.change_every, watch_id, changes.every_minutes)
    if changes.renew:
        _call(service.renew, watch_id)
    if changes.status:
        _call(service.resume if changes.status == "active" else service.pause, watch_id)
    return service.view(_call(service.existing, watch_id))


@router.delete("/{watch_id}", status_code=204)
def delete_watch(watch_id: str) -> None:
    _call(service.delete, watch_id)
