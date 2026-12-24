"""I dispositivi (docs/channels/DEVICES_DESIGN.md, sezione 3): il registro, per la Web UI con la chiave dell'API; la
chiamata e il messaggio di testo, con la chiave del dispositivo. Un dispositivo disattivato, eliminato o con una chiave nuova
smette subito."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security, WebSocket
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.agent_runner import turn_selection
from app.api.deps import rate_limited, verify_api_key
from app.api.routes.voice import Prepared, take_call, unable
from app.channels import call
from app.channels.call import CallOptions
from app.devices import auth, conversation, message, profile, registry
from app.devices.registry import Device
from app.llm.providers import ProviderUnavailableError, require_provider

router = APIRouter(tags=["devices"], dependencies=[Depends(verify_api_key)])
# Ciò che chiama un dispositivo: la chiave è la sua, e quella dell'API qui non vale
device_router = APIRouter(tags=["devices"])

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
    if not device.enabled:
        call.revoke(device_id, "Dispositivo disattivato.")
    return device.public()


@router.delete("/v1/devices/{device_id}", status_code=204)
def delete_device(device_id: str):
    if not registry.delete(device_id):
        raise _missing()
    call.revoke(device_id, "Dispositivo eliminato.")
    return Response(status_code=204)


@router.post("/v1/devices/{device_id}/key")
def new_device_key(device_id: str):
    key = registry.new_key(device_id)
    if key is None:
        raise _missing()
    call.revoke(device_id, "La chiave del dispositivo è cambiata.")
    return {"device": registry.get(device_id).public(), "key": key}


class DeviceStart(BaseModel):
    """Il primo messaggio: nient'altro. Conversazione, modello e sicurezza non li sceglie il dispositivo."""
    model_config = ConfigDict(extra="forbid")
    type: Literal["start"]
    device_key: str = ""
    protocol: Literal[1]


def _prepare(start: DeviceStart) -> Prepared:
    device = auth.device_from_key(start.device_key)
    if device is None:
        return auth.UNKNOWN_KEY
    thread_id = conversation.current(device)
    return unable(thread_id) or (device.id, CallOptions(thread_id=thread_id), profile.call_profile(device))


@device_router.websocket("/v1/devices/call")
async def device_call(ws: WebSocket):
    """Come `/v1/voice/call`, con la chiave del dispositivo e senza controllo dell'origine: non è una pagina."""
    await take_call(ws, DeviceStart, _prepare)


_bearer = HTTPBearer(auto_error=False)
MAX_MESSAGE_CHARS = 20_000
MAX_IMAGES = 4
MAX_IMAGE_CHARS = 15_000_000  # circa 11 MB di immagine in base64


class DeviceMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field("", max_length=MAX_MESSAGE_CHARS)
    images: Optional[List[str]] = Field(None, max_length=MAX_IMAGES)

    @field_validator("images")
    @classmethod
    def _inline(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        # Solo immagini nel messaggio: un indirizzo lo andrebbe a leggere il server dei modelli
        for image in value or []:
            head = image.partition(",")[0]
            if not (head.startswith("data:image/") and head.endswith(";base64")) or len(image) > MAX_IMAGE_CHARS:
                raise ValueError("ogni immagine è un data URL in base64, non troppo grande")
        return value

    @model_validator(mode="after")
    def _something(self) -> "DeviceMessage":
        if not self.text.strip() and not self.images:
            raise ValueError("serve un testo o un'immagine")
        return self


def _calling_device(credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer)) -> Device:
    device = auth.device_from_key(credentials.credentials if credentials else "")
    if device is None:
        raise HTTPException(status_code=401, detail={"code": "unknown_device_key", "message": auth.UNKNOWN_KEY},
                            headers={"WWW-Authenticate": "Bearer"})
    return device


@device_router.post("/v1/devices/message")
@rate_limited
def device_message(req: DeviceMessage, request: Request, device: Device = Depends(_calling_device)):
    try:
        require_provider(turn_selection(conversation.current(device), None, None)[0])
        text, thread_id = message.answer(device, req.text, req.images)
    except ProviderUnavailableError as e:
        raise HTTPException(status_code=409, detail={"code": "provider_disabled", "message": str(e)}) from e
    except message.NoAnswer as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from e
    return {"text": text, "thread_id": thread_id}
