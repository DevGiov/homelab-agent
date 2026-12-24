"""I dispositivi (docs/channels/DEVICES_DESIGN.md, sezione 3): il registro, per la Web UI con la chiave dell'API."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.deps import verify_api_key
from app.devices import registry

router = APIRouter(tags=["devices"], dependencies=[Depends(verify_api_key)])

Kind = Literal["speaker", "wearable", "glasses", "phone", "other"]
Input = Literal["audio", "text", "image"]
Output = Literal["audio", "text", "screen"]
Clearance = Literal["public", "internal", "private"]


class _DeviceFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", check_fields=False)
    @classmethod
    def _named(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not registry.clean_text(value):
            raise ValueError("il nome è vuoto")
        return value


class NewDevice(_DeviceFields):
    name: str = Field(max_length=60)
    kind: Kind
    room: str = Field("", max_length=60)
    # Non dati: i valori iniziali del tipo
    inputs: Optional[List[Input]] = None
    outputs: Optional[List[Output]] = None
    clearance: Optional[Clearance] = None
    enabled: bool = True


class DeviceChanges(_DeviceFields):
    """Solo i campi mandati cambiano."""
    name: Optional[str] = Field(None, max_length=60)
    kind: Optional[Kind] = None
    room: Optional[str] = Field(None, max_length=60)
    inputs: Optional[List[Input]] = None
    outputs: Optional[List[Output]] = None
    clearance: Optional[Clearance] = None
    enabled: Optional[bool] = None


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "device_not_found", "message": "Dispositivo non trovato."})


@router.get("/v1/devices")
def list_devices():
    return [device.public() for device in registry.list_devices()]


@router.post("/v1/devices", status_code=201)
def create_device(req: NewDevice):
    fields = req.model_dump()
    device, key = registry.create(fields.pop("name"), fields.pop("kind"), **fields)
    return {"device": device.public(), "key": key}


@router.patch("/v1/devices/{device_id}")
def change_device(device_id: str, req: DeviceChanges):
    device = registry.update(device_id, **req.model_dump(exclude_none=True))
    if device is None:
        raise _missing()
    return device.public()


@router.delete("/v1/devices/{device_id}", status_code=204)
def delete_device(device_id: str):
    if not registry.delete(device_id):
        raise _missing()
    return Response(status_code=204)


@router.post("/v1/devices/{device_id}/key")
def new_device_key(device_id: str):
    key = registry.new_key(device_id)
    if key is None:
        raise _missing()
    return {"device": registry.get(device_id).public(), "key": key}
