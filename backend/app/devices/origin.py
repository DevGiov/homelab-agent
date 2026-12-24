"""Da quale dispositivo viene la richiesta che si sta eseguendo. Una voce non è un'identità: chi è nella stanza può averla
detta, quindi chi conferma lo legge e il revisore della modalità auto non decide al posto suo."""
import contextvars
from typing import Any, Mapping, Optional

# Nome e stanza (`app.devices.profile.turn_arguments`), impostati da chi esegue il turno, il suo task o una ripresa
device_var: contextvars.ContextVar[Optional[Mapping[str, Any]]] = contextvars.ContextVar("asking_device", default=None)


def asked_by() -> Optional[str]:
    """La frase per la scheda di conferma, o None se la richiesta non viene da un dispositivo."""
    device = device_var.get()
    if not device:
        return None
    room = f" ({device['room']})" if device.get("room") else ""
    return f"La chiede il dispositivo «{device.get('name', '')}»{room}: può averla detta chiunque sia lì."
