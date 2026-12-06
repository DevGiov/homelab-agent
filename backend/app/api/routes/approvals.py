"""Workflow di approvazione dei tool e permessi concessi. La risoluzione sta in `app.api.approval_resolution`, che
usano anche i canali."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.api.approval_resolution import resolve_request
from app.api.deps import verify_api_key
from app.api.schemas import ResolveApprovalRequest

router = APIRouter(tags=["approvals"])


@router.get("/v1/approvals", dependencies=[Depends(verify_api_key)])
async def list_approvals(thread_id: Optional[str] = None):
    """Elenca le richieste di approvazione tool pendenti."""
    from app.security import approvals
    return {"pending": approvals.get_pending_approvals(thread_id=thread_id)}

@router.post("/v1/approvals/{request_id}/resolve", dependencies=[Depends(verify_api_key)])
def resolve_approval_endpoint(request_id: str, req_body: ResolveApprovalRequest):
    """
    Route `def`, non `async`: senza checkpoint la risoluzione esegue il tool e una sintesi del modello (a lungo), e
    FastAPI la esegue in un thread invece che nell'event loop, dove ferma ogni richiesta e ogni stream (ISS-49c).

    Risolve una richiesta di approvazione tool con scope:
    - 'deny': rifiuta l'azione
    - 'approve': autorizza l'azione una tantum
    - 'approve_thread': autorizza per l'intera sessione/chat
    - 'approve_always': autorizza in modo permanente (tabella tool_permissions)
    """
    return resolve_request(request_id, req_body.action, req_body.resolved_by)


@router.post("/v1/approvals/{request_id}/approve", dependencies=[Depends(verify_api_key)])
def approve_request(request_id: str):
    """Retrocompatibilità: approva singola esecuzione."""
    return resolve_approval_endpoint(request_id, ResolveApprovalRequest(action="approve"))

@router.post("/v1/approvals/{request_id}/deny", dependencies=[Depends(verify_api_key)])
def deny_request(request_id: str):
    """Retrocompatibilità: nega esecuzione."""
    return resolve_approval_endpoint(request_id, ResolveApprovalRequest(action="deny"))

@router.get("/v1/permissions", dependencies=[Depends(verify_api_key)])
async def get_permissions(thread_id: Optional[str] = None):
    """Elenca i permessi persistenti (ALWAYS) e quelli attivi per la sessione (THREAD)."""
    from app.security import permissions
    return permissions.list_granted_permissions(thread_id=thread_id)

@router.delete("/v1/permissions/{permission_id}", dependencies=[Depends(verify_api_key)])
async def delete_permission(permission_id: int):
    """Revoca un permesso persistente per ID."""
    from app.security import permissions
    success = permissions.revoke_permission(permission_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Permesso ID {permission_id} non trovato")
    return {"status": "ok", "revoked_id": permission_id}

@router.delete("/v1/threads/{thread_id}/permissions", dependencies=[Depends(verify_api_key)])
async def delete_thread_permissions(thread_id: str):
    """Revoca tutti i permessi temporanei di sessione per il thread specificato."""
    from app.security import permissions
    permissions.revoke_thread_permissions(thread_id)
    return {"status": "ok", "thread_id": thread_id, "message": "Permessi di sessione revocati"}
