"""La voce della Web UI: l'audio registrato o allegato diventa testo, e una risposta si ascolta (app.channels.voice).

L'audio non si salva e va solo al provider locale. La lettura arriva in streaming come PCM a 16 bit mono: il primo pezzo
parte appena è pronto, e chiudere la connessione ferma la sintesi."""
import itertools
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import verify_api_key
from app.channels import voice
from app.security.flows import FlowDenied, Label, tag_of

router = APIRouter(tags=["voice"], dependencies=[Depends(verify_api_key)])

MAX_AUDIO_BYTES = 30 * 1024 * 1024  # cinque minuti di WAV mono a 48 kHz
MAX_TEXT_CHARS = 100_000


class SpeechRequest(BaseModel):
    text: str = Field(max_length=MAX_TEXT_CHARS)
    # L'etichetta del messaggio: un livello che il provider locale non può ricevere non si legge
    sensitivity: Optional[str] = None


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _failed(e: Exception) -> HTTPException:
    if isinstance(e, voice.VoiceUnavailable):
        return _error(502, "voice_unavailable", str(e))
    if isinstance(e, FlowDenied):
        return _error(403, "flow_denied", str(e))
    return _error(422, "voice_unreadable", str(e))


def _require_listening() -> None:
    if not voice.can_listen():
        raise _error(409, "voice_disabled", "Nessun modello per ascoltare: sceglilo nelle impostazioni, in «Voce e modelli».")


def _require_speech() -> None:
    if not voice.can_speak():
        raise _error(409, "voice_disabled", "Nessuna voce per leggere: sceglila nelle impostazioni, in «Voce e modelli».")


@router.get("/v1/voice")
def voice_status():
    return {"listen": voice.can_listen(), "speak": voice.can_speak(), "max_seconds": voice.MAX_SECONDS}


@router.post("/v1/voice/warm", status_code=202, dependencies=[Depends(_require_listening)])
def warm_voice(background: BackgroundTasks):
    """Carica il modello della voce mentre l'utente sta ancora parlando: a freddo servono una decina di secondi."""
    background.add_task(voice.warm)
    return {"status": "loading"}


@router.post("/v1/voice/transcribe", dependencies=[Depends(_require_listening)])
def transcribe_audio(file: UploadFile = File(...)):
    data = file.file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise _error(413, "audio_too_large", f"L'audio è troppo lungo: al massimo {voice.MAX_SECONDS // 60} minuti.")
    try:
        return {"text": voice.transcribe(data, tag_of(Label.PRIVATE, "audio della Web UI"))}
    except (voice.VoiceError, FlowDenied) as e:
        raise _failed(e) from None


@router.post("/v1/voice/speak", dependencies=[Depends(_require_speech)])
def speak_text(req: SpeechRequest):
    label = max(Label.PRIVATE, Label.parse(req.sensitivity, Label.PRIVATE))
    pieces = voice.speak(req.text, tag_of(label, "risposta letta ad alta voce"))
    try:
        # Il primo pezzo prima della risposta: un errore qui ha ancora il suo stato HTTP
        first, rate = next(pieces)
    except (voice.VoiceError, FlowDenied) as e:
        raise _failed(e) from None
    chunks = itertools.chain([first], (pcm for pcm, _ in pieces))
    return StreamingResponse(chunks, media_type="audio/pcm", headers={"X-Sample-Rate": str(rate), "Cache-Control": "no-store"})
