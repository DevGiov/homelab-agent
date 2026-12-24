"""La percezione (docs/perception/PERCEPTION_DESIGN.md): osservazioni in ingresso, proposte da decidere, fonti e stato.

`POST /v1/observations` è l'unica route che un dispositivo potrà chiamare: la sua autenticazione è `observation_sender`,
a parte. Tutte le altre sono dell'utente, dietro `verify_api_key`."""
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import api_key_header, valid_api_key, verify_api_key
from app.core.runtime_settings import SettingsError
from app.perception import config, pipeline, proposals, sources
from app.perception.contract import MAX_ID, ObservationBatch

router = APIRouter(tags=["perception"], dependencies=[Depends(verify_api_key)])
observations_router = APIRouter(tags=["perception"])


def observation_sender(x_api_key: Optional[str] = Security(api_key_header)) -> None:
    """Chi può mandare osservazioni: oggi la chiave dell'API. Le chiavi dei dispositivi si accetteranno qui
    (app.devices.auth.device_from_key)."""
    if not valid_api_key(x_api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@observations_router.post("/v1/observations", status_code=202, dependencies=[Depends(observation_sender)])
def post_observations(batch: ObservationBatch) -> Dict[str, int]:
    """Fino a 100 osservazioni; un id già ricevuto non conta due volte. A percezione spenta: 409."""
    try:
        return pipeline.ingest(batch.observations)
    except pipeline.Disabled:
        raise _error(409, "perception_disabled", "La percezione è spenta.") from None


class ProposalEdits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=120)
    details: Optional[str] = Field(default=None, max_length=600)
    date: Optional[str] = Field(default=None, max_length=32)


def _call(fn, *args):
    try:
        return fn(*args)
    except proposals.ProposalError as e:
        raise _error(e.status, e.code, e.message) from e


@router.get("/v1/proposals")
def get_proposals(status: Optional[Literal["pending", "accepted", "dismissed"]] = None,
                  limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)) -> Dict[str, Any]:
    """Dalla più recente; senza `status`, tutte."""
    items, total = proposals.list_proposals(status, limit, offset)
    return {"proposals": items, "total": total}


@router.post("/v1/proposals/{proposal_id}/accept")
def accept_proposal(proposal_id: str, edits: Optional[ProposalEdits] = None) -> Dict[str, Any]:
    """Fa l'azione (con i campi corretti, se ce ne sono). Già accettata: `already` vero, e non si rifà nulla."""
    proposal, already = _call(proposals.accept, proposal_id, edits.model_dump(exclude_none=True) if edits else {})
    return {"proposal": proposal, "already": already}


@router.post("/v1/proposals/{proposal_id}/dismiss")
def dismiss_proposal(proposal_id: str) -> Dict[str, Any]:
    return {"proposal": _call(proposals.dismiss, proposal_id)}


class ThresholdInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    min: Optional[float] = None
    max: Optional[float] = None
    change: Optional[float] = Field(default=None, gt=0)


class SourceChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Optional[Literal["on_request", "scheduled", "continuous"]] = None
    enabled: Optional[bool] = None
    quiet_hours: Optional[str] = Field(default=None, max_length=11)
    scheduled_hours: Optional[str] = Field(default=None, max_length=11)
    thresholds: Optional[Dict[str, ThresholdInput]] = Field(default=None, max_length=20)


@router.get("/v1/perception/sources")
def get_sources() -> Dict[str, Any]:
    return {"sources": sources.list_sources()}


@router.patch("/v1/perception/sources/{source_id}")
def patch_source(source_id: str, changes: SourceChanges) -> Dict[str, Any]:
    """Cambia solo i campi dati; `thresholds` sostituisce tutte le soglie."""
    values = changes.model_dump(exclude_none=True)
    try:
        for key in ("quiet_hours", "scheduled_hours"):
            if key in values:
                values[key] = config.quiet_hours(values[key], key)
    except SettingsError as e:
        raise _error(e.status, e.code, e.message) from e
    source = sources.update(source_id, values) if len(source_id) <= MAX_ID else None
    if source is None:
        raise _error(404, "not_found", "La fonte non esiste.")
    return source


@router.get("/v1/perception/status")
def get_status() -> Dict[str, Any]:
    """Impostazioni, conteggi per passo (totali e di oggi), ciò che aspetta, l'ultimo errore (senza testo)."""
    return pipeline.status()
