"""Task in background del nostro loop (docs/tasks/T1_CONTRACT.md, "API"): elenco, dettaglio con gli eventi, stream della
sessione del task e i comandi pausa, ripresa e annullamento; le note (T2_CONTRACT.md, punto 1); il ritorno indietro
(T3_CONTRACT.md, punto 2); i task per gli esecutori esterni (T5A_CONTRACT.md, punto 5.1); la pubblicazione del ramo (T5B_CONTRACT.md, punto 2)."""
import json
import logging
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from app.agent.stream_session import SSE_HEADERS, iter_sse
from app.api.deps import stops_listening, verify_api_key
from app.executors import service
from app.executors.service import ExecutorError
from app.tasks import store
from app.tasks.manager import NOTE_MAX_LENGTH, TaskCommandError, get_manager

logger = logging.getLogger("api")

router = APIRouter(tags=["tasks"])


def _task_or_404(task_id: str) -> dict:
    task = store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return task


class ExternalTask(BaseModel):
    thread_id: Optional[str] = None
    cli: str
    repo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    request: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=service.MAX_REQUEST)]
    allow_exit: bool = False
    project: Optional[str] = None  # lo slug di un progetto (T4A_CONTRACT, punto 6); deve esistere
    base_ref: Optional[str] = None  # il ramo da cui partire (T7_1_CONTRACT, punto 3.3)
    publish: bool = False  # l'utente autorizza a pubblicare il ramo alla fine
    model: Optional[str] = None  # il modello di una CLI con il modello in casa (T7_4_CONTRACT, 4.1)
    allow_double: bool = False  # l'utente conferma un secondo lavoro sullo stesso ramo o progetto
    # Modalità della conversazione (docs/memory/CHAT_MODES_DESIGN.md), come in `ChatRequest`
    isolated: Optional[bool] = None
    clean: Optional[bool] = None


@router.post("/v1/tasks/external", status_code=201, dependencies=[Depends(verify_api_key)])
def create_external_task(body: ExternalTask):
    """Un task per un esecutore esterno: 201 con il `TaskSummary`. 409 `executors_disabled`, 422 `unknown_cli`,
    `cli_disabled`, `unknown_repo`, 502 `runner_unreachable`, 429 `daily_limit`, 409 `flow_denied` (`detail` con `label`,
    `destination` e `can_override`); 422 `unknown_project` se il progetto indicato non esiste; 409 `incognito` se la
    conversazione è in incognito; 422 `bad_base_ref`, `model_unsupported`, `bad_model`; 409 `already_working` (`detail` con
    `can_override` e `task_id`)."""
    try:
        return service.create_from_ui(body.thread_id, body.cli, body.repo, body.request, body.allow_exit, body.project,
                                      body.isolated, body.clean, body.base_ref, body.publish, body.allow_double,
                                      model=body.model)
    except ExecutorError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.get("/v1/tasks", dependencies=[Depends(verify_api_key)])
def list_tasks(status: Literal["active", "all"] = "active", thread_id: Optional[str] = None):
    """`TaskSummary` dei task, i più recenti prima. `active`: submitted, working, paused e input_required."""
    return [store.summary(t) for t in store.list_tasks(status, thread_id)]


@router.get("/v1/tasks/{task_id}", dependencies=[Depends(verify_api_key)])
def get_task(task_id: str):
    """Il `TaskSummary` con `events`, il registro del task in ordine; per la pagina del task (W17) anche `request_info`
    (con che argomenti è partito) e `result_message_id` (il messaggio con il risultato, a task finito)."""
    task = _task_or_404(task_id)
    events = store.events(task_id)
    return {**store.summary(task, events), "events": events, "request_info": store.request_info(task),
            "result_message_id": task.get("result_message_id")}


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.get("/v1/tasks/{task_id}/stream", dependencies=[Depends(verify_api_key)])
async def task_stream(task_id: str, request: Request):
    """La sessione del task che gira: `sync`, poi `step`, `content`, `reasoning`, `status`, `final` (lo stesso generatore
    del turno di chat: heartbeat `: ping`, uscita solo a stream svuotato, `[DONE]`). Un task che non gira (in coda, in
    attesa, finito) manda un solo evento `task` con il suo `TaskSummary` e chiude."""
    task = _task_or_404(task_id)
    sess = get_manager().session(task_id)
    if sess is None or not sess.is_active():
        async def once():
            yield _sse({"type": "task", "task": store.summary(task)})
            yield "data: [DONE]\n\n"
        return StreamingResponse(once(), media_type="text/event-stream", headers=SSE_HEADERS)

    return StreamingResponse(iter_sse(sess, stops_listening(request), snapshot_always=True, label=task_id),
                             media_type="text/event-stream", headers=SSE_HEADERS)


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


@router.post("/v1/tasks/{task_id}/revert", status_code=202, dependencies=[Depends(verify_api_key)])
def revert_task(task_id: str):
    """Annulla quello che il task finito ha fatto, in background: 202 con il `TaskSummary`. 409 `task_active`,
    `already_reverted`, `nothing_to_revert`."""
    return _command(task_id, "revert")


@router.post("/v1/tasks/{task_id}/publish", dependencies=[Depends(verify_api_key)])
def publish_task(task_id: str):
    """Pubblica il ramo del job di un task esterno sul remoto `origin` del repository, solo se l'utente lo chiede (T5B_CONTRACT,
    punto 2): il `TaskSummary`. 409 `not_external`, `nothing_to_publish`, `branch_deleted`, `job_running`, `no_remote`,
    `publish_rejected`, `executors_disabled`; 404 `branch_not_found`; 502 `publish_failed`, `runner_unreachable`."""
    task = _task_or_404(task_id)
    try:
        return service.publish(task)
    except ExecutorError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


class TaskNote(BaseModel):
    # Vuoto (anche solo spazi) o oltre 2000 caratteri: 422
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NOTE_MAX_LENGTH)]


@router.post("/v1/tasks/{task_id}/notes", dependencies=[Depends(verify_api_key)])
def add_task_note(task_id: str, body: TaskNote):
    """Una nota per il task attivo: il `TaskSummary`; 409 `task_finished` su un task finito."""
    _task_or_404(task_id)
    try:
        return get_manager().add_note(task_id, body.text, source="web")
    except TaskCommandError as e:
        raise HTTPException(status_code=409, detail={"code": e.code}) from e
