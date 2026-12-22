"""Note vocali dei canali: dall'audio al testo, con un modello del provider locale (`VOICE_MODEL`).

I canali mandano OGG/Opus, che i server di trascrizione non sempre leggono (llama-server no): qui si decodifica e si
manda WAV. Una nota lunga si divide in pezzi di circa `CHUNK_SECONDS` nel punto più silenzioso, così l'audio sta nel
contesto di un modello piccolo. L'audio va solo al provider di ripiego, quello locale, e non si salva da nessuna parte."""
from __future__ import annotations

import io
import logging
from typing import List

from app.core.config import settings
from app.security.flows import Tag

logger = logging.getLogger("channels.voice")

MAX_SECONDS = 300  # la durata massima di una nota vocale
CHUNK_SECONDS = 30
SILENCE_WINDOW_SECONDS = 0.2


class VoiceError(Exception):
    """La nota vocale non si è potuta trascrivere. Il messaggio è per l'utente."""


def enabled() -> bool:
    return bool(settings.voice_model.strip())


def _decode(data: bytes):
    """I campioni mono e la frequenza. Si legge al più MAX_SECONDS: la durata dichiarata dal canale non basta."""
    import soundfile

    try:
        with soundfile.SoundFile(io.BytesIO(data)) as f:
            rate = f.samplerate
            samples = f.read(frames=MAX_SECONDS * rate + 1, dtype="float32", always_2d=True).mean(axis=1)
    except (soundfile.LibsndfileError, RuntimeError, ValueError) as e:
        logger.warning(f"Nota vocale non decodificata: {e}")
        raise VoiceError("Non riesco a leggere questo audio.") from None
    if len(samples) > MAX_SECONDS * rate:
        raise VoiceError(f"La nota vocale è troppo lunga: al massimo {MAX_SECONDS // 60} minuti.")
    if not len(samples):
        raise VoiceError("La nota vocale è vuota.")
    return samples, rate


def _split(samples, rate: int) -> List:
    """Pezzi di al più CHUNK_SECONDS, tagliati dove la seconda metà del pezzo è più silenziosa."""
    size, window = CHUNK_SECONDS * rate, max(1, int(SILENCE_WINDOW_SECONDS * rate))
    pieces, start = [], 0
    while len(samples) - start > size:
        first = start + size // 2
        candidates = range(first, start + size - window + 1, max(1, window // 2))
        quietest = min(candidates, key=lambda i: float((samples[i:i + window] ** 2).mean()))
        cut = quietest + window // 2
        pieces.append(samples[start:cut])
        start = cut
    pieces.append(samples[start:])
    return pieces


def _wav(samples, rate: int) -> bytes:
    import soundfile

    out = io.BytesIO()
    soundfile.write(out, samples, rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def _local_provider():
    """Il provider di ripiego, quello locale: l'audio non va mai al provider scelto per il turno, che può essere un cloud."""
    from app.llm.providers import fallback_provider_name, get_provider

    return get_provider(fallback_provider_name())


def transcribe(data: bytes, tag: Tag) -> str:
    """Il testo della nota vocale. VoiceError, con una frase per l'utente, se non si può."""
    from app.llm.providers import LLMUnavailableError

    samples, rate = _decode(data)
    texts = []
    try:
        provider = _local_provider()
        for piece in _split(samples, rate):
            texts.append(provider.transcribe(_wav(piece, rate), model=settings.voice_model.strip(), tag=tag,
                                             language=settings.voice_language.strip() or None))
    except LLMUnavailableError as e:
        logger.warning(f"Trascrizione non riuscita: {e}")
        raise VoiceError("Ora non riesco a trascrivere le note vocali: scrivimi, oppure riprova tra poco.") from None
    text = " ".join(t.strip() for t in texts if t.strip())
    if not text:
        raise VoiceError("Non ho sentito parole in questa nota vocale.")
    return text
