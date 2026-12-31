"""Note vocali su Telegram (fase C4): scaricate, decodificate, trascritte dal provider locale e trattate come testo.
Nessuna rete: la Bot API è finta (test_telegram) e il server di trascrizione è un httpx.MockTransport."""
import io
import re

import httpx
import numpy as np
import pytest
import soundfile

from app.channels import hearing, telegram, voice
from app.core.config import settings
from app.llm import providers
from app.llm.providers import LLMUnavailableError, OpenAICompatProvider
from app.security.flows import PUBLIC_TAG, FlowDenied, Label, tag_of
from tests.test_telegram import TOKEN, message, tg  # noqa: F401  (tg è una fixture)

PRIVATE = tag_of(Label.PRIVATE, "nota vocale")


def ogg(seconds=1.0, rate=16000, samples=None):
    if samples is None:
        samples = 0.2 * np.sin(np.arange(int(seconds * rate)) * 0.05)
    out = io.BytesIO()
    soundfile.write(out, samples.astype("float32"), rate, format="OGG", subtype="OPUS")
    return out.getvalue()


class Local:
    """Il provider locale: registra ogni WAV ricevuto e risponde con i testi dati, uno per pezzo."""
    name = "llamacpp"

    def __init__(self, *texts, error=None):
        self.texts, self.error, self.calls = list(texts), error, []

    def transcribe(self, wav, *, model, tag, language=None):
        data, rate = soundfile.read(io.BytesIO(wav))
        self.calls.append({"seconds": len(data) / rate, "model": model, "tag": tag, "language": language})
        if self.error:
            raise self.error
        return self.texts.pop(0)


@pytest.fixture
def local(monkeypatch):
    provider = Local("accendi la luce")
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(settings, "voice_language", "it")
    monkeypatch.setattr(voice, "_local_provider", lambda: provider)
    return provider


@pytest.fixture
def bot(tg, monkeypatch):  # noqa: F811
    """La Bot API di test_telegram, più getFile e il download del file."""
    tg.file, tg.file_status, tg.downloads = ogg(), 200, []
    plain = tg.api.handler

    def handler(request):
        path = request.url.path
        if path.startswith("/file/"):
            tg.downloads.append(path)
            return httpx.Response(tg.file_status, content=tg.file)
        if path.endswith("/getFile"):
            plain(request)
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/file_7.oga"}})
        return plain(request)

    tg.channel._client = telegram._make_bot_client(TOKEN, httpx.MockTransport(handler))
    return tg


def note(update_id, user, duration=2, **extra):
    return message(update_id, user, voice={"file_id": "F7", "duration": duration, "mime_type": "audio/ogg"}, **extra)


# --- Dal vocale al turno ----------------------------------------------------------------------------

def test_a_voice_note_becomes_the_text_of_the_turn(bot, local):
    bot.take(note(1, bot.alice))
    assert bot.downloads == [f"/file/bot{TOKEN}/voice/file_7.oga"]
    assert bot.api.of("getFile") == [{"file_id": "F7"}]
    assert bot.api.texts() == ["🎤 accendi la luce", "Risposta del grafo"]  # prima cosa si è capito, poi la risposta
    assert "accendi la luce" in str(bot.graph.states[0])
    call = local.calls[0]
    assert (call["model"], call["language"]) == ("modello-voce", "it") and call["tag"].label == Label.PRIVATE


def test_a_note_is_corrected_with_the_conversation_of_its_chat(bot, local, monkeypatch):
    asked = []
    monkeypatch.setattr(hearing, "corrected", lambda text, thread_id: asked.append((text, thread_id)) or "accendi la lampada")
    bot.take(note(11, bot.alice))
    assert bot.api.texts()[0] == "🎤 accendi la lampada"
    [state] = bot.graph.states
    assert "accendi la lampada" in str(state) and asked == [("accendi la luce", state["thread_id"])]


def test_a_user_who_is_not_allowed_is_never_downloaded(bot, local):
    bot.take(note(2, bot.eve))
    assert bot.downloads == [] and local.calls == [] and bot.api.texts() == []


def test_a_forwarded_note_stays_untrusted_and_is_never_a_command(bot, local):
    local.texts = ["/stop"]
    bot.take(note(3, bot.alice, forward_origin={"type": "user"}))
    assert local.calls[0]["tag"].untrusted and len(bot.graph.states) == 1


def test_without_a_voice_model_the_channel_reads_only_text(bot, monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "")
    bot.take(note(4, bot.alice))
    assert bot.api.texts() == [telegram.READS] and bot.downloads == []


def test_other_media_get_the_list_of_what_is_read(bot, local):
    bot.take(message(5, bot.alice, video={"file_id": "P"}))
    assert bot.api.texts() == [telegram.READS_WITH_VOICE] and bot.graph.states == []


def test_a_note_declared_too_long_is_not_downloaded(bot, local):
    bot.take(note(6, bot.alice, duration=voice.MAX_SECONDS + 1))
    assert "troppo lungo" in bot.api.texts()[0] and bot.downloads == [] and bot.graph.states == []


@pytest.mark.parametrize("status,content", [(404, b""), (200, b"x" * 50)])
def test_a_failed_download_is_said_and_starts_no_turn(bot, local, monkeypatch, status, content):
    monkeypatch.setattr(telegram, "MAX_VOICE_BYTES", 10)
    bot.file_status, bot.file = status, content
    bot.take(note(7, bot.alice))
    assert bot.api.texts() == [telegram.VOICE_FAILED] and bot.graph.states == [] and local.calls == []


def test_a_failed_transcription_is_said_and_starts_no_turn(bot, local):
    local.error = LLMUnavailableError("HTTP 500")
    bot.take(note(8, bot.alice))
    assert len(bot.api.texts()) == 1 and "trascrivere" in bot.api.texts()[0] and bot.graph.states == []


def test_the_echo_of_a_long_note_is_cut_but_the_turn_gets_it_all(bot, local):
    local.texts = ["parola " * 700 + "fine"]
    bot.take(note(9, bot.alice))
    assert len(bot.api.texts()[0]) < 1100 and bot.api.texts()[0].endswith("…")
    assert "fine" in str(bot.graph.states[0])


def test_the_transcript_never_reaches_the_logs(bot, local, caplog):
    caplog.set_level("DEBUG", logger="channels")
    bot.take(note(10, bot.alice))
    assert "accendi la luce" not in "".join(r.getMessage() for r in caplog.records if r.name.startswith("channels"))
    assert TOKEN not in caplog.text


# --- Audio ------------------------------------------------------------------------------------------

def test_a_long_note_is_cut_in_the_silences(local):
    rate = 16000
    samples = 0.3 * np.sin(np.arange(70 * rate) * 0.05)
    for second in (22, 47):
        samples[second * rate:(second + 1) * rate] = 0
    local.texts = ["uno", "due", "tre"]
    assert voice.transcribe(ogg(samples=samples), PRIVATE) == "uno due tre"
    ends = np.cumsum([c["seconds"] for c in local.calls])
    assert 22 <= ends[0] <= 23 and 47 <= ends[1] <= 48 and abs(ends[2] - 70) < 0.1  # niente audio perso


def test_audio_longer_than_declared_is_refused(local, monkeypatch):
    monkeypatch.setattr(voice, "MAX_SECONDS", 2)
    with pytest.raises(voice.VoiceError, match="troppo lungo"):
        voice.transcribe(ogg(4), PRIVATE)
    assert local.calls == []


def test_unreadable_audio_and_no_words(local):
    with pytest.raises(voice.VoiceError, match="leggere"):
        voice.transcribe(b"non e' audio", PRIVATE)
    local.texts = ["  "]
    with pytest.raises(voice.VoiceError, match="parole"):
        voice.transcribe(ogg(), PRIVATE)


# --- Provider ---------------------------------------------------------------------------------------

def _provider(monkeypatch, handler, clearance=Label.PRIVATE):
    requests, real = [], httpx.Client

    def handle(request):
        requests.append(request)
        return handler(request)

    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    p = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name="local-test")
    p.clearance = clearance
    return p, requests


def test_the_request_is_the_openai_one(monkeypatch):
    p, requests = _provider(monkeypatch, lambda r: httpx.Response(200, json={"text": " ciao "}))
    assert p.transcribe(b"RIFF", model="m", tag=PRIVATE, language="it") == " ciao "
    body = requests[0].content.decode()
    assert str(requests[0].url) == "http://llm.invalid/v1/audio/transcriptions"
    assert re.search(r'name="model"\s+m\s', body) and re.search(r'name="language"\s+it\s', body) and "RIFF" in body


@pytest.mark.parametrize("response", [httpx.Response(500, text="boom"), httpx.Response(200, text="no"),
                                      httpx.Response(200, json={"testo": "x"})])
def test_a_bad_answer_is_unavailable(monkeypatch, response):
    p, _ = _provider(monkeypatch, lambda r: response)
    with pytest.raises(LLMUnavailableError):
        p.transcribe(b"RIFF", model="m", tag=PUBLIC_TAG)


@pytest.mark.parametrize("call, sentence", [
    (lambda: voice.transcribe(ogg(), PRIVATE), "Ora non riesco a trascrivere l'audio: scrivimi, oppure riprova tra poco."),
    (lambda: list(voice.speak("frase zafferano", PRIVATE)), "Ora non riesco a leggere ad alta voce: riprova tra poco."),
])
def test_what_the_speech_server_answers_stays_out_of_the_message_and_of_the_log(monkeypatch, caplog, call, sentence):
    """Il corpo di un errore può ripetere le parole: all'utente una frase, nel log stato e tipo."""
    body = {"error": {"type": "server_error", "code": 500, "message": "cannot read: frase zafferano"}}
    p, _ = _provider(monkeypatch, lambda r: httpx.Response(500, json=body))
    monkeypatch.setattr(voice, "_local_provider", lambda: p)
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    with caplog.at_level("DEBUG"), pytest.raises(voice.VoiceUnavailable) as failed:
        call()
    assert str(failed.value) == sentence
    assert "HTTP 500 (server_error 500)" in caplog.text and "zafferano" not in caplog.text


def test_audio_never_goes_to_a_provider_that_cannot_receive_it(monkeypatch):
    p, requests = _provider(monkeypatch, lambda r: httpx.Response(200, json={"text": "x"}), clearance=Label.PUBLIC)
    with pytest.raises(FlowDenied):
        p.transcribe(b"RIFF", model="m", tag=PRIVATE)
    assert requests == []


def test_the_audio_goes_to_the_local_provider_even_with_a_cloud_turn(monkeypatch):
    asked = []
    monkeypatch.setattr(providers, "get_provider", lambda name=None: asked.append(name) or Local("x"))
    voice._local_provider()
    assert asked == [providers.fallback_provider_name()]
