"""Connettori e tabella delle cose che l'assistente può usare (docs/home/HOME_DESIGN.md, 5). Gli errori hanno la forma
`{"detail": {"code", "message", ...}}`."""
import time
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import verify_api_key
from app.connectors import table
from app.connectors.base import ConnectorError
from app.connectors.table import Change, TableError

router = APIRouter(prefix="/v1/connectors", tags=["connectors"], dependencies=[Depends(verify_api_key)])


class ThingChange(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    # null: la cosa esce dalla tabella. Obbligatorio, così un campo dimenticato non la toglie
    level: Optional[str]
    actions: Optional[List[str]] = None


class ThingChanges(BaseModel):
    changes: List[ThingChange] = Field(min_length=1, max_length=2000)
    confirm: bool = False


def _raise(e: TableError):
    raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.get("")
def list_connectors():
    return table.list_connectors()


@router.post("/{connector_id}/test")
def test_connector(connector_id: str):
    """La prova usa la stessa strada dei tool: stati, aree e identità, non solo l'indirizzo."""
    start = time.monotonic()
    try:
        resources = table.connector(connector_id).resources()
    except TableError as e:
        _raise(e)
    except ConnectorError as e:
        return {"ok": False, "error": str(e), "resources": 0, "areas": 0, "latency_ms": int((time.monotonic() - start) * 1000)}
    return {"ok": True, "error": None, "resources": len(resources), "areas": len({r.area for r in resources if r.area}),
            "latency_ms": int((time.monotonic() - start) * 1000)}


@router.get("/{connector_id}/things")
def list_things(connector_id: str):
    try:
        return table.view(connector_id)
    except TableError as e:
        _raise(e)


@router.put("/{connector_id}/things")
def update_things(connector_id: str, body: ThingChanges):
    """Più cose insieme, tutte o nessuna."""
    try:
        return table.update(connector_id, [Change(c.id, c.level, c.actions) for c in body.changes], body.confirm)
    except TableError as e:
        _raise(e)
