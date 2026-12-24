"""Chi è il dispositivo che chiama. La sua chiave vale solo per gli endpoint dei dispositivi: non è quella dell'API
(`app.api.deps.valid_api_key` non la riconosce), e quella dell'API qui non vale."""
import secrets
from typing import Optional

from app.devices import registry
from app.devices.registry import Device

UNKNOWN_KEY = "Chiave del dispositivo mancante o non valida."


def device_from_key(key: str) -> Optional[Device]:
    """Il dispositivo acceso con questa chiave, o None. Ne aggiorna `last_seen`."""
    if not key:
        return None
    digest, found = registry.hash_key(key), None
    # Tutte le righe, senza fermarsi alla prima: il tempo non dice quanto ci si è andati vicini
    for device in registry.list_devices():
        if secrets.compare_digest(device.key_hash, digest):
            found = device
    if found is None or not found.enabled:
        return None
    registry.seen(found.id)
    return found


def revoked(device: Device) -> Optional[str]:
    """Perché il dispositivo entrato con `device` non può più continuare, o None. Si legge il registro di adesso."""
    current = registry.get(device.id)
    if current is None:
        return "Dispositivo eliminato."
    if not current.enabled:
        return "Dispositivo disattivato."
    return "La chiave del dispositivo è cambiata." if current.key_hash != device.key_hash else None
