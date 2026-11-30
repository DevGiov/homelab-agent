"""Task in background del nostro loop (docs/tasks/T1_CONTRACT.md, "API"): elenco, dettaglio con gli eventi, stream della
sessione del task e i comandi pausa, ripresa e annullamento."""
import asyncio
import json
import logging
import queue
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.deps import verify_api_key
from app.tasks import store
from app.tasks.manager import TaskCommandError, get_manager

logger = logging.getLogger("api")

router = APIRouter(tags=["tasks"])


def _task_or_404(task_id: str) -> dict:
    task = store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return task


@router.get("/v1/tasks", dependencies=[Depends(verify_api_key)])
def list_tasks(status: Literal["active", "all"] = "active", thread_id: Optional[str] = None):
    """`TaskSummary` dei task, i più recenti prima. `active`: submitted, working, paused e input_required."""
    return [store.summary(t) for t in store.list_tasks(status, thread_id)]


@router.get("/v1/tasks/{task_id}", dependencies=[Depends(verify_api_key)])
def get_task(task_id: str):
    """Il `TaskSummary` con `events`, il registro del task in ordine."""
    task = _task_or_404(task_id)
    events = store.events(task_id)
    return {**store.summary(task, events), "events": events}


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.get("/v1/tasks/{task_id}/stream", dependencies=[Depends(verify_api_key)])
async def task_stream(task_id: str, request: Request):
    """La sessione del task che gira: `sync`, poi `step`, `content`, `reasoning`, `status`, `final`. Un task che non
    gira (in coda, in attesa, finito) manda un solo evento `task` con il suo `TaskSummary` e chiude."""
    task = _task_or_404(task_id)
    sess = get_manager().session(task_id)
    if sess is None or not sess.is_active():
        async def once():
            yield _sse({"type": "task", "task": store.summary(task)})
            yield "data: [DONE]\n\n"
        return StreamingResponse(once(), media_type="text/event-stream")

    async def events():
        inbox = sess.subscribe()
        try:
            yield _sse({**sess.get_snapshot(), "task": get_manager().summary(task_id)})
            while True:
                if await request.is_disconnected():
                    break
                if not sess.is_active() and inbox.empty():
                    break
                try:
                    item = await asyncio.to_thread(inbox.get, timeout=0.25)
                except queue.Empty:
                    continue
                if item is None:
                    break
                yield _sse(item)
        finally:
            sess.unsubscribe(inbox)
            yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


def _command(task_id: str, action: str) -> dict:
    _task_or_404(task_id)
    try:
        return getattr(get_manager(), action)(task_id)
    except TaskCommandError as e:
        raise HTTPException(status_code=409, detail={"code": e.code}) from e


@router.post("/v1/tasks/{task_id}/pause", dependencies=[Depends(verify_api_key)])
def pause_task(task_id: str):
    return _command(task_id, "pause")


@router.post("/v1/tasks/{task_id}/resume", dependencies=[Depends(verify_api_key)])
def resume_task(task_id: str):
    """409 `not_paused` su un task che non è in pausa."""
    return _command(task_id, "resume")


@router.post("/v1/tasks/{task_id}/cancel", dependencies=[Depends(verify_api_key)])
def cancel_task(task_id: str):
    """Annullamento cooperativo: `cancel_requested` subito, `canceled` quando il task si ferma davvero."""
    return _command(task_id, "cancel")
