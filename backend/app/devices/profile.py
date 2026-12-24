"""Ciò che distingue la chiamata di un dispositivo da quella della Web UI (docs/channels/DEVICES_DESIGN.md, sezione 4)."""
from typing import Any, Dict, Optional, Tuple

from app.channels import call_news
from app.channels.base import VOICE
from app.channels.call import CallProfile
from app.devices import auth, conversation, phone, registry
from app.devices.registry import Device
from app.security import flows
from app.security.flows import Label, Tag
from app.tasks import store


def turn_arguments(device: Device) -> Dict[str, Any]:
    """Gli argomenti di un turno chiesto da un dispositivo (`agent_runner.start_turn`, con `channel=VOICE`): `channel_chat`
    dice quale, `device` porta al modello nome e stanza. La modalità di sicurezza resta quella dei canali, `auto`."""
    return {"channel_chat": device.id, "device": {"name": device.name, "room": device.room}}


def call_profile(device: Device) -> CallProfile:
    """`device`: com'era quando è entrato. Nome, stanza e limite si rileggono: un cambio vale dalla frase dopo."""
    def now() -> Optional[Device]:
        return registry.get(device.id)

    def clearance() -> Label:
        current = now()
        return current.clearance if current else Label.PUBLIC

    def turn(_: Optional[str]) -> Tuple[str, Dict[str, Any]]:
        current = now() or device
        return conversation.current(current), turn_arguments(current)

    def news(task: Dict[str, Any]) -> Tuple[str, Tag]:
        if task["status"] == store.INPUT_REQUIRED:  # al telefono l'ha mandata il task (app.tasks.manager)
            return phone.phrase(), flows.PUBLIC_TAG
        return call_news.spoken(task)

    def announces(task: Dict[str, Any]) -> bool:
        # Solo i lavori chiesti a questo dispositivo: quelli delle altre conversazioni non si dicono in una stanza
        return task["origin_channel"] == VOICE and task["origin_chat"] == device.id

    return CallProfile(clearance=clearance, turn=turn, approval=phone.phrase, announces=announces, news=news,
                       revoked=lambda: auth.revoked(device))
