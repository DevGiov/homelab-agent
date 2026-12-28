"""Approvazioni pendenti delle run e delle richieste nate in chat."""
import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query

from app.automations.db import approvals as approvals_db
from app.automations.db import runs as runs_db
from app.automations.models import (
    ResolveApprovalRequest,
)
from app.automations.routes.common import get_runner
from app.core.config import settings
from app.security import approvals

logger = logging.getLogger("automations.routes")

router = APIRouter(prefix="/v1/automations")


def _closed_error(approval_id: str) -> HTTPException:
    """La stessa risposta della route di chat: 404 sconosciuta, 409 già risolta, 410 scaduta."""
    detail = approvals.closed_approval(approval_id)
    return HTTPException(status_code=approvals.CLOSED_HTTP_STATUS[detail["code"]], detail=detail)


@router.get("/approvals")
async def list_approvals(run_id: Optional[str] = Query(default=None)):
    """Elenca le approvazioni in sospeso per le automazioni."""
    return approvals_db.list_pending_approvals(run_id=run_id, db_path=settings.automations_db_path)


@router.post("/runs/{run_id}/approvals/{approval_id}/resolve")
async def resolve_approval(
    run_id: str,
    approval_id: str,
    body: ResolveApprovalRequest,
    background_tasks: BackgroundTasks,
    sync: bool = Query(default=False),
):
    """Risolve un'approvazione pendente e riprende l'esecuzione della run."""
    if approvals.needs_screen(approval_id, body.action, body.resolved_by):
        raise HTTPException(status_code=403, detail=approvals.NEEDS_SCREEN)
    runner = get_runner()
    try:
        # Verifica se si tratta di una vera run di automazione o di una richiesta originata da chat/guardrails
        run_dict = runs_db.get_run(run_id, db_path=settings.automations_db_path)
        if not run_dict:
            # Una richiesta di chat o di un task: la stessa strada della chat, così il turno riprende e la risposta arriva
            from app.api.approval_resolution import resolve_request
            return await asyncio.to_thread(resolve_request, approval_id, body.action, body.resolved_by)

        if sync:
            # Uno step agentico può durare minuti: fuori dall'event loop, che deve restare libero per le altre richieste
            resumed_run = await asyncio.to_thread(runner.resume_run, run_id, approval_id, body.action, body.resolved_by)
            return {"status": resumed_run.status.value, "run": resumed_run}
        pending = approvals_db.get_automation_approval(approval_id, db_path=settings.automations_db_path)
        if not pending or pending.get("status") != "pending" or approvals.expire_if_overdue(pending):
            raise _closed_error(approval_id)
        background_tasks.add_task(runner.resume_run, run_id, approval_id, body.action, body.resolved_by)
        return {"status": "resuming", "run_id": run_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/approvals/{approval_id}")
async def delete_approval(approval_id: str):
    """Elimina definitivamente un'approvazione dal database."""
    deleted = approvals_db.delete_automation_approval(approval_id, db_path=settings.automations_db_path)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Richiesta di approvazione '{approval_id}' non trovata.")
    return {"status": "deleted", "approval_id": approval_id}


@router.post("/approvals/clear-expired")
async def clear_expired_approvals():
    """Aggiorna lo stato di tutte le approvazioni scadute a 'expired'."""
    cleared = approvals_db.clear_expired_automation_approvals(db_path=settings.automations_db_path)
    return {"cleared_count": cleared}
