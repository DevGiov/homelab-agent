"""Le conferme chieste per un dispositivo. La voce non è un'identità: non si danno a voce né dal dispositivo. La richiesta
resta nella Web UI e arriva, con i pulsanti, al telefono (il canale Telegram)."""
import logging
from typing import Any, Optional

from app.channels import telegram
from app.channels.hub import get_hub

logger = logging.getLogger("devices")

SENT = "Ti ho mandato la richiesta sul telefono."
IN_APP = "Per questo serve la tua conferma: la trovi nell'app."


def phrase() -> str:
    """Cosa dice il dispositivo: che è sul telefono solo se c'è un telefono a cui mandarla."""
    channel = get_hub().get(telegram.CHANNEL_ID)
    return SENT if channel is not None and channel.owner_chat() else IN_APP


def ask(request_id: Optional[str], tag: Any, thread_id: str, *, task_id: Optional[str] = None, request: Optional[str] = None) -> None:
    """Manda la richiesta al telefono. Non fallisce: la richiesta è comunque nella Web UI."""
    if not request_id:
        return
    try:
        get_hub().ask_approval(telegram.CHANNEL_ID, None, request_id, tag, thread_id=thread_id, task_id=task_id, request=request)
    except Exception as e:
        logger.error(f"Approvazione '{request_id}' non mandata al telefono: {type(e).__name__}")
