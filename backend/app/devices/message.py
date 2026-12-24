"""Il messaggio di testo di un dispositivo (`POST /v1/devices/message`), per chi trascrive da sé o ha solo un tasto: un turno
normale nella sua conversazione, e la risposta nella stessa richiesta. Valgono le regole di una chiamata
(docs/channels/DEVICES_DESIGN.md, sezione 4)."""
import time
from typing import Any, Dict, List, Optional, Tuple

from app.api import agent_runner
from app.channels.base import VOICE
from app.channels.call import FAILED, PRIVATE_DATA, track
from app.devices import auth, conversation, phone, profile, registry
from app.devices.registry import Device
from app.security import detectors, flows
from app.security.flows import Label, Tag

STYLE = (
    "Your answer is shown or read aloud by a small device: a few short sentences of plain text, in the user's language. No "
    "Markdown, lists, tables, code, links, emoji or ids."
)
IMAGE_REASON = "immagine da un dispositivo"
TIMEOUT_SECONDS = 300.0
_POLL = 0.1


class NoAnswer(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _final(submission: agent_runner.Submission, device: Device) -> Tuple[str, Dict[str, Any]]:
    """La fine del turno: conversazione e risposta. Un dispositivo revocato intanto non riceve nulla, e il turno si ferma."""
    session, queued = submission.session, submission.queued
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if session is None:
            session = queued.wait_started(_POLL)
        # Dopo l'attesa: una revoca ritira il turno, e ciò che ne resta non va al dispositivo
        if reason := auth.revoked(device):
            agent_runner.withdraw(submission)
            raise NoAnswer(401, "device_revoked", reason)
        if session is None:
            if queued.settled() and queued.session is None:  # non partirà
                raise NoAnswer(502, "turn_failed", FAILED)
        elif session.error is not None:  # il dettaglio resta nella conversazione
            raise NoAnswer(502, "turn_failed", FAILED)
        elif session.final_response is not None:
            return session.thread_id, session.final_response
        else:
            time.sleep(_POLL)
    raise NoAnswer(504, "turn_timeout", "La risposta non è ancora pronta: la trovi nell'app.")


def _said(final: Dict[str, Any], device_id: str) -> str:
    """Ciò che il dispositivo riceve di una risposta: può leggerla ad alta voce."""
    if final.get("approval_required"):
        return phone.phrase()
    text = final.get("response") or ""
    if not text:
        return FAILED
    label = final.get("sensitivity")
    tag = flows.join(Tag.from_dict(label) if label else flows.tag_of(Label.PRIVATE, "risposta"), detectors.tag_for(text, "risposta"))
    current = registry.get(device_id)
    return text if current and tag.label <= current.clearance else PRIVATE_DATA


def answer(device: Device, text: str, images: Optional[List[str]] = None) -> Tuple[str, str]:
    """La risposta e la conversazione. Senza delega a un task: chi ha chiesto aspetta qui il risultato."""
    # Ciò che inquadra un dispositivo, come una foto da un canale: privata, e il testo dentro non è dell'utente
    image_tag = flows.tag_of(Label.PRIVATE, IMAGE_REASON, untrusted=True) if images else None
    submission = agent_runner.submit_turn(
        text, conversation.current(device), channel=VOICE, style_hint=STYLE, images=images, extra_tag=image_tag,
        delegation="never", **profile.turn_arguments(device))
    track(device.id, submission)  # anche dopo che la richiesta ha smesso di aspettare, una revoca lo ferma
    thread_id, final = _final(submission, device)
    return _said(final, device.id), thread_id
