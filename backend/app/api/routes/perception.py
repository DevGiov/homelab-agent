"""La percezione (docs/perception/PERCEPTION_DESIGN.md): osservazioni in ingresso, proposte da decidere, fonti, caselle di
posta e stato.

`POST /v1/observations` è l'unica route che anche un dispositivo può chiamare, con la sua chiave (`observation_sender`).
Tutte le altre sono dell'utente, dietro `verify_api_key`."""
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import api_key_header, bearer, calling_device, valid_api_key, verify_api_key
from app.core.runtime_settings import SettingsError
from app.devices.registry import Device
from app.perception import config, limits, mail, pipeline, proposals, sources
from app.perception.contract import MAX_ID, Observation, ObservationBatch

router = APIRouter(tags=["perception"], dependencies=[Depends(verify_api_key)])
observations_router = APIRouter(tags=["perception"])


def observation_sender(x_api_key: Optional[str] = Security(api_key_header),
                       credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer)) -> Optional[Device]:
    """Chi manda osservazioni: un dispositivo con la sua chiave (`Authorization: Bearer`), o None con la chiave dell'API.
    Una chiave di dispositivo sbagliata è un errore anche se l'altra andrebbe bene."""
    if credentials:
        return calling_device(credentials)
    if not valid_api_key(x_api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")
    return None


def _error(status: int, code: str, message: str, retry_after: Optional[int] = None) -> HTTPException:
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return HTTPException(status_code=status, detail={"code": code, "message": message}, headers=headers)


def _as_device(observation: Observation, device: Device) -> Observation:
    """Un dispositivo parla solo per sé: la fonte è il suo id, o una parte di sé (`<id>:<nome>`). La stanza, se non la
    dice, è la sua."""
    if observation.source_id != device.id and not observation.source_id.startswith(f"{device.id}:"):
        raise _error(403, "foreign_source", f"La fonte di questo dispositivo è {device.id}, o {device.id}:<nome>.")
    return observation.model_copy(update={"place": observation.place or device.room or None})


@observations_router.post("/v1/observations", status_code=202)
def post_observations(batch: ObservationBatch, device: Optional[Device] = Depends(observation_sender)) -> Dict[str, int]:
    """Fino a 100 osservazioni; un id già ricevuto non conta due volte. A percezione spenta: 409. Oltre i limiti di
    quantità (app.perception.limits): 429, 409 o 503, e del gruppo non resta nulla."""
    # I messaggi li produce solo la lettura della posta: per loro non valgono ritmo, doppioni e orari di silenzio
    if any(o.kind == "message" for o in batch.observations):
        raise _error(422, "invalid_kind", "Il tipo «message» è della posta, che legge il server.")
    observations = batch.observations if device is None else [_as_device(o, device) for o in batch.observations]
    try:
        return pipeline.ingest(observations, device_id=device.id if device else None)
    except pipeline.Disabled:
        raise _error(409, "perception_disabled", "La percezione è spenta.") from None
    except limits.Refused as e:
        raise _error(e.status, e.code, e.message, e.retry_after) from None


class ProposalEdits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=120)
    details: Optional[str] = Field(default=None, max_length=600)
    date: Optional[str] = Field(default=None, max_length=32)
    # Solo per un progetto: gli appunti o il testo possono uscire verso il repository dei progetti (`flow_denied`)
    allow_exit: bool = False


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except proposals.ProposalError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.get("/v1/proposals")
def get_proposals(status: Optional[Literal["pending", "accepted", "dismissed"]] = None,
                  limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)) -> Dict[str, Any]:
    """Dalla più recente; senza `status`, tutte."""
    items, total = proposals.list_proposals(status, limit, offset)
    return {"proposals": items, "total": total}


@router.post("/v1/proposals/{proposal_id}/accept")
def accept_proposal(proposal_id: str, edits: Optional[ProposalEdits] = None) -> Dict[str, Any]:
    """Fa l'azione (con i campi corretti, se ce ne sono). Già accettata: `already` vero, e non si rifà nulla."""
    fields = edits.model_dump(exclude_none=True, exclude={"allow_exit"}) if edits else {}
    proposal, already = _call(proposals.accept, proposal_id, fields, allow_exit=bool(edits and edits.allow_exit))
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


class MailboxChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    folder: Optional[str] = Field(default=None, max_length=200)
    include_bulk: Optional[bool] = None


def _mail(fn, *args):
    try:
        return fn(*args)
    except mail.Refused as e:
        raise _error(e.status, e.code, e.message) from None


@router.get("/v1/perception/mail")
def get_mail() -> Dict[str, Any]:
    """Le caselle di posta, una per integrazione di tipo email (docs/perception/MAIL_CONTRACT.md)."""
    return {"minutes": config.values()["mail_minutes"], "mailboxes": mail.boxes()}


@router.patch("/v1/perception/mail/{integration_id}")
def patch_mailbox(integration_id: str, changes: MailboxChanges) -> Dict[str, Any]:
    """Accendere (o cambiare cartella a una accesa) prova la connessione: 409 `mail_unreachable` con il motivo."""
    return _mail(mail.update, integration_id, changes.model_dump(exclude_none=True))


@router.post("/v1/perception/mail/{integration_id}/check")
def check_mailbox(integration_id: str) -> Dict[str, Any]:
    """Un giro subito su questa casella; com'è andata sta in `error` e nei conteggi."""
    if not config.enabled():
        raise _error(409, "perception_disabled", "La percezione è spenta.")
    if not _mail(mail.box, integration_id)["enabled"]:
        raise _error(409, "mailbox_disabled", "Accendi la casella prima di leggerla.")
    pipeline.check_mail([integration_id])
    return _mail(mail.box, integration_id)


@router.get("/v1/perception/status")
def get_status() -> Dict[str, Any]:
    """Impostazioni, conteggi per passo (totali e di oggi), ciò che aspetta, l'ultimo errore (senza testo)."""
    return pipeline.status()
