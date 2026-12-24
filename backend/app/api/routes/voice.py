"""La voce della Web UI: l'audio registrato o allegato diventa testo, una risposta si ascolta (app.channels.voice), e in una
chiamata si parla a turni (app.channels.call).

L'audio va solo al provider locale e non si salva, con un'eccezione scelta dall'utente: le frasi delle chiamate, per un giorno
(app.channels.call_audio). Di quelle da qui si sa quante sono e si cancellano: nessuna route restituisce audio o parole. La lettura arriva in streaming come PCM a 16 bit mono: il primo pezzo
parte appena è pronto, e chiudere la connessione ferma la sintesi."""
import asyncio
import itertools
from typing import Callable, Literal, Optional, Tuple, Type, Union
from urllib.parse import urlsplit

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.agent_runner import turn_selection
from app.api.deps import valid_api_key, verify_api_key
from app.channels import call_audio, hearing, voice
from app.channels.call import WEB, Call, CallOptions, CallProfile, serve
from app.core.config import settings
from app.llm.providers import ProviderUnavailableError, require_provider
from app.memory import incognito_store
from app.security.flows import FlowDenied, Label, tag_of

# La chiamata ha un router suo: un WebSocket del browser non può mandare intestazioni, e la chiave sta nel primo messaggio
call_router = APIRouter(tags=["voice"])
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
        raise _error(409, "voice_disabled", "Nessuno che ascolti: scegli un modello o il server di trascrizione nelle impostazioni, in «Voce e modelli».")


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
def transcribe_audio(file: UploadFile = File(...), thread_id: Optional[str] = Form(None), provider: Optional[str] = Form(None),
                     model: Optional[str] = Form(None)):
    """`thread_id`, `provider` e `model`: la conversazione in cui il testo finirà e il modello scelto, per correggere le parole
    sentite male da ciò di cui si parla. L'utente non l'ha ancora inviato: fin lì il testo è privato, qualunque sia il modello."""
    data = file.file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise _error(413, "audio_too_large", f"L'audio è troppo lungo: al massimo {voice.MAX_SECONDS // 60} minuti.")
    try:
        text = voice.transcribe(data, tag_of(Label.PRIVATE, "audio della Web UI"))
    except (voice.VoiceError, FlowDenied) as e:
        raise _failed(e) from None
    return {"text": hearing.corrected(text, thread_id=thread_id, provider=provider, model=model, sensitivity=Label.PRIVATE.key)}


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


@router.get("/v1/voice/recordings")
def call_recordings():
    """Quante frasi delle chiamate sono conservate, quanto durano e quando scade la prima."""
    return call_audio.summary()


@router.delete("/v1/voice/recordings")
def delete_call_recordings():
    return {"deleted": call_audio.wipe()}


CALL_START_SECONDS = 10


class CallStart(BaseModel):
    """Il primo messaggio di una chiamata: la chiave, e la conversazione con le sue scelte come per un messaggio scritto."""
    type: Literal["start"]
    api_key: str = ""
    thread_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    sensitivity: Optional[Literal["public", "internal", "private"]] = None
    reasoning_effort: Optional[str] = None


def _own_page(ws: WebSocket) -> bool:
    """Il CORS non vale per i WebSocket: senza questo controllo una pagina qualunque aperta nel browser potrebbe chiamare, se
    l'installazione non ha una chiave. Un client che non è un browser non manda `Origin`."""
    origin = ws.headers.get("origin")
    return not origin or origin in settings.cors_origins or urlsplit(origin).hostname == urlsplit(f"//{ws.headers.get('host', '')}").hostname


def unable(thread_id: Optional[str], provider: Optional[str] = None, model: Optional[str] = None) -> Optional[str]:
    """Perché adesso non si può parlare in questa conversazione, o None."""
    if not voice.can_listen() or not voice.can_speak():
        return "Per una chiamata servono chi ascolta e una voce: sceglili nelle impostazioni, in «Voce e modelli»."
    if incognito_store.has(start.thread_id):
        return "Questa conversazione è in incognito e una chiamata la salverebbe: aprine un'altra."
    try:
        require_provider(turn_selection(thread_id, provider, model)[0])
    except ProviderUnavailableError as e:
        return str(e)
    return None


def _refusal(start: CallStart) -> Optional[str]:
    if not valid_api_key(start.api_key):
        return "Chiave API mancante o non valida."
    return unable(start.thread_id, start.provider, start.model)


# Il motivo del rifiuto, oppure ingresso, opzioni e profilo della chiamata
Prepared = Union[str, Tuple[str, CallOptions, CallProfile]]


async def take_call(ws: WebSocket, schema: Type[BaseModel], prepare: Callable[[BaseModel], Prepared]) -> None:
    """Il primo messaggio di una chiamata, il rifiuto o la chiamata (`app.channels.call`). `prepare` gira in un thread."""
    await ws.accept()
    try:
        try:
            start = schema.model_validate_json(await asyncio.wait_for(ws.receive_text(), CALL_START_SECONDS))
        except (asyncio.TimeoutError, ValidationError, KeyError):
            await ws.close(1008)
            return
        prepared = await asyncio.to_thread(prepare, start)
        if isinstance(prepared, str):
            await ws.send_json({"type": "error", "message": prepared})
            await ws.close(1008)
            return
        entry, options, profile = prepared
        await serve(Call(ws, options, profile), entry)
    except (WebSocketDisconnect, RuntimeError):
        pass  # chi chiamava ha già chiuso


def _prepare(start: CallStart) -> Prepared:
    return _refusal(start) or (WEB, CallOptions(**start.model_dump(exclude={"type", "api_key"})), CallProfile())


@call_router.websocket("/v1/voice/call")
async def voice_call(ws: WebSocket):
    """La chiamata della Web UI: una alla volta, oltre a quelle dei dispositivi."""
    if not _own_page(ws):
        await ws.close(1008)
        return
    await take_call(ws, CallStart, _prepare)
