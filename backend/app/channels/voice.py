"""La voce: dall'audio al testo e dal testo all'audio, con i modelli scelti in app.channels.voice_config.

I canali mandano OGG/Opus, che i server di trascrizione non sempre leggono (llama-server no): qui si decodifica e si
manda WAV. Una nota lunga si divide in pezzi di circa `CHUNK_SECONDS` nel punto più silenzioso, così l'audio sta nel
contesto di un modello piccolo. La Web UI manda WAV e passa dalla stessa strada. L'audio va solo al provider di ripiego,
quello locale, o al server di trascrizione dell'installazione, e non si salva da nessuna parte. Nell'altro verso, `speak`
legge un testo e `ogg` ne fa il messaggio vocale di un canale."""
from __future__ import annotations

import io
import logging
from typing import Iterable, Iterator, List, Tuple

from app.channels import voice_config
from app.security.flows import Label, Tag

logger = logging.getLogger("channels.voice")

MAX_SECONDS = 300  # la durata massima di un audio da trascrivere
CHUNK_SECONDS = 30
SILENCE_WINDOW_SECONDS = 0.2
MAX_REPLY_CHARS = 1000  # da leggere in un messaggio vocale: oltre, la risposta di un canale resta solo testo
OPUS_RATE = 24000  # Opus accetta solo 8, 12, 16, 24 e 48 kHz, e la voce locale ne ha 22,05


class VoiceError(Exception):
    """La nota vocale non si è potuta trascrivere. Il messaggio è per l'utente."""


class VoiceUnavailable(VoiceError):
    """Il modello della voce non risponde: riprovare ha senso, cambiare audio no."""


def can_listen() -> bool:
    return voice_config.current().can_listen


def can_speak() -> bool:
    return voice_config.current().can_speak


def _decode(data: bytes):
    """I campioni mono e la frequenza. Si legge al più MAX_SECONDS: la durata dichiarata dal canale non basta."""
    import soundfile

    try:
        with soundfile.SoundFile(io.BytesIO(data)) as f:
            rate = f.samplerate
            samples = f.read(frames=MAX_SECONDS * rate + 1, dtype="float32", always_2d=True).mean(axis=1)
    except (soundfile.LibsndfileError, RuntimeError, ValueError) as e:
        logger.warning(f"Audio non decodificato: {e}")
        raise VoiceError("Non riesco a leggere questo audio.") from None
    if len(samples) > MAX_SECONDS * rate:
        raise VoiceError(f"L'audio è troppo lungo: al massimo {MAX_SECONDS // 60} minuti.")
    if not len(samples):
        raise VoiceError("L'audio è vuoto.")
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


def _own_server(url: str, name: str):
    """Un server vocale dell'installazione (`LISTEN_URL`, `SPEECH_URL`): riceve ciò che riceve il provider locale, tutto tranne i segreti."""
    from app.llm.providers import OpenAICompatProvider

    server = OpenAICompatProvider(url, "", name=name, llama_cpp=False)
    server.clearance = Label.PRIVATE
    return server


def transcribe(data: bytes, tag: Tag) -> str:
    """Il testo della nota vocale. VoiceError, con una frase per l'utente, se non si può."""
    return transcribe_samples(*_decode(data), tag)


def transcribe_samples(samples, rate: int, tag: Tag) -> str:
    """Come `transcribe`, da campioni già decodificati (il microfono di una chiamata)."""
    from app.llm.providers import LLMUnavailableError

    config = voice_config.current()
    texts = []
    try:
        if config.listen_engine == voice_config.SERVER:
            provider, model = _own_server(voice_config.listen_url(), "listen"), ""
        else:
            provider, model = _local_provider(), config.listen_model
        for piece in _split(samples, rate):
            texts.append(provider.transcribe(_wav(piece, rate), model=model, tag=tag,
                                             language=config.language or None))
    except LLMUnavailableError as e:
        logger.warning(f"Trascrizione non riuscita: {e}")
        raise VoiceUnavailable("Ora non riesco a trascrivere l'audio: scrivimi, oppure riprova tra poco.") from None
    text = " ".join(t.strip() for t in texts if t.strip())
    if not text:
        raise VoiceError("Non ho sentito parole in questo audio.")
    return text


def warm() -> None:
    """Carica il modello che ascolta se il server li tiene in memoria uno alla volta. Non aspetta e non fallisce."""
    from app.llm.providers import OpenAICompatProvider

    config, provider = voice_config.current(), _local_provider()
    if config.listen_engine == voice_config.MODEL and isinstance(provider, OpenAICompatProvider):
        provider.load_model(config.listen_model)


def speak(text: str, tag: Tag) -> Iterator[Tuple[bytes, int]]:
    """La lettura del testo, un pezzo alla volta: PCM a 16 bit mono e la sua frequenza. VoiceError, con una frase per
    l'utente, se non c'è niente da leggere o la sintesi non riesce."""
    import soundfile

    from app.channels.speech import speech_pieces
    from app.llm.providers import LLMUnavailableError

    config = voice_config.current()
    pieces = speech_pieces(text, config.language)
    if not pieces:
        raise VoiceError("Qui non c'è testo da leggere.")
    if config.speech_engine == voice_config.SERVER:
        provider, model, name = _own_server(voice_config.speech_url(), "speech"), "", config.server_voice
    else:
        provider, model, name = _local_provider(), config.speech_model, config.voice_name
    for piece in pieces:
        try:
            wav = provider.speak(piece, model=model, voice=name or None, tag=tag)
            samples, rate = soundfile.read(io.BytesIO(wav), dtype="int16", always_2d=True)
        except (LLMUnavailableError, soundfile.LibsndfileError) as e:
            logger.warning(f"Lettura non riuscita: {e}")
            raise VoiceUnavailable("Ora non riesco a leggere ad alta voce: riprova tra poco.") from None
        yield samples[:, 0].tobytes(), rate


def _resample(samples, rate: int, target: int):
    """Via FFT: lo spettro si tronca o si allunga con zeri, quindi senza aliasing e senza scartare campioni."""
    import numpy

    if rate == target:
        return samples
    size = round(len(samples) * target / rate)
    return numpy.fft.irfft(numpy.fft.rfft(samples), size) * (size / len(samples))


def ogg(pieces: Iterable[Tuple[bytes, int]]) -> Tuple[bytes, int]:
    """I pezzi di `speak` in un solo OGG/Opus, il formato di un messaggio vocale, e la sua durata in secondi."""
    import numpy
    import soundfile

    audio = [_resample(numpy.frombuffer(pcm, dtype=numpy.int16) / 32768, rate, OPUS_RATE) for pcm, rate in pieces]
    samples = numpy.clip(numpy.concatenate(audio), -1.0, 1.0).astype(numpy.float32)
    out = io.BytesIO()
    with soundfile.SoundFile(out, "w", samplerate=OPUS_RATE, channels=1, format="OGG", subtype="OPUS") as f:
        # Un array lungo scritto in un colpo può far cadere il processo dentro libsndfile (OGG): al più un secondo per volta
        for start in range(0, len(samples), OPUS_RATE):
            f.write(samples[start:start + OPUS_RATE])
    return out.getvalue(), max(1, round(len(samples) / OPUS_RATE))
