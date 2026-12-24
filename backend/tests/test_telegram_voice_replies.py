"""Risposte vocali su Telegram (fase C4): a una nota vocale la risposta, dopo il testo, arriva anche a voce.
Nessuna rete: la Bot API è finta (test_telegram) e il modello che ascolta e legge è un oggetto del test."""
import dataclasses
import io
import json
import logging
import threading

import httpx
import numpy as np
import pytest
import soundfile

from app.channels import hearing, messages, speech, telegram, voice
from app.channels import hub as hub_module
from app.core import runtime_settings
from app.core.config import settings
from app.llm.providers import LLMUnavailableError
from app.security import audit_log
from app.security.flows import Label
from tests.test_telegram import TOKEN, FakeGraph, api_error, callback, message, tg  # noqa: F401  (tg è una fixture)
from tests.test_voice import Local, bot, note  # noqa: F401  (bot è una fixture)

ANSWER = "Fatto: la luce è accesa."
LOCAL_RATE = 22050  # quella della voce locale: Opus non la accetta


def tone(frequency, rate, seconds=1.0):
    return 0.5 * np.sin(2 * np.pi * frequency * np.arange(int(seconds * rate)) / rate)


def pcm(samples):
    return (samples * 32767).astype(np.int16).tobytes()


class Speaker(Local):
    """Il provider locale che ascolta e legge: ogni pezzo letto è un secondo di un tono a 440 Hz."""

    def __init__(self):
        super().__init__(*(["accendi la luce"] * 5))
        self.read, self.failure = [], None

    def speak(self, text, *, model, tag, voice=None):
        self.read.append((text, tag))
        if self.failure:
            raise self.failure
        out = io.BytesIO()
        soundfile.write(out, tone(440, LOCAL_RATE), LOCAL_RATE, format="WAV", subtype="PCM_16")
        return out.getvalue()


@pytest.fixture
def talk(bot, monkeypatch):  # noqa: F811
    bot.voice = Speaker()
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(settings, "voice_language", "it")
    monkeypatch.setattr(voice, "_local_provider", lambda: bot.voice)
    monkeypatch.setattr(hearing, "corrected", lambda text, thread_id: text)
    bot.graph = FakeGraph(answer=ANSWER)
    return bot


def said(talk):
    return talk.api.of("sendVoice")


def sent_methods(talk):
    return [m for m, _ in talk.api.calls if m in ("sendMessage", "sendVoice")]


def exits(talk):
    rows = audit_log.get_recent(limit=50, thread_id=talk.thread())
    return [(json.loads(r["arguments_json"])["summary"], r["label"], r["flow"])
            for r in reversed(rows) if r["tool_name"] == "channel_delivery"]


# --- Quando arriva il vocale ------------------------------------------------------------------------

def test_a_voice_note_gets_the_text_first_and_then_the_voice(talk):
    talk.take(note(1, talk.alice))
    assert sent_methods(talk) == ["sendMessage", "sendMessage", "sendVoice"]  # cosa si è capito, risposta, voce
    assert talk.api.texts() == ["🎤 accendi la luce", ANSWER]
    [sent] = said(talk)
    name, content_type, audio = sent["voice"]
    assert (name, content_type) == ("risposta.ogg", "audio/ogg")
    assert audio.startswith(b"OggS") and b"OpusHead" in audio[:64]
    info = soundfile.info(io.BytesIO(audio))
    assert (info.format, info.subtype, info.samplerate, info.channels) == ("OGG", "OPUS", voice.OPUS_RATE, 1)
    assert sent["chat_id"] == str(talk.alice) and sent["duration"] == str(round(info.duration)) == "1"
    answer_id = [i for i, (m, p) in enumerate(talk.api.calls, 1) if m == "sendMessage" and p["text"] == ANSWER]
    assert json.loads(sent["reply_parameters"]) == {"message_id": answer_id[0], "allow_sending_without_reply": True}
    # La voce legge il testo consegnato, con l'etichetta della risposta, ed è una seconda uscita nell'audit
    assert [(t, tag.label) for t, tag in talk.voice.read] == [(ANSWER, Label.PUBLIC)]
    length = len(ANSWER)
    assert exits(talk) == [(f"risposta sul canale telegram ({length} caratteri)", "public", "allow"),
                           (f"risposta vocale sul canale telegram ({length} caratteri)", "public", "allow")]


def test_the_label_of_the_answer_goes_with_the_voice(talk):
    talk.graph = FakeGraph(answer=ANSWER, label="internal")
    talk.take(note(1, talk.alice))
    assert [tag.label for _, tag in talk.voice.read] == [Label.INTERNAL] and len(said(talk)) == 1
    assert exits(talk)[-1][1:] == ("internal", "allow")


def test_a_written_message_gets_only_text(talk):
    talk.take(message(1, talk.alice, "accendi la luce"))
    assert talk.api.texts() == [ANSWER] and said(talk) == [] and talk.voice.read == []


def test_a_withheld_answer_is_never_spoken_not_even_after_the_reveal(talk):
    talk.graph = FakeGraph(answer=ANSWER, label="private")
    talk.take(note(1, talk.alice))
    assert talk.api.texts()[-1] == "La risposta contiene dati privati."
    talk.take(callback(2, talk.alice, talk.reveal_token()))
    assert talk.api.texts()[-1] == ANSWER
    assert said(talk) == [] and talk.voice.read == []


def test_a_denied_answer_is_not_spoken(talk):
    talk.graph = FakeGraph(answer=ANSWER, label="secret")
    talk.take(note(1, talk.alice))
    assert "segreto" in talk.api.texts()[-1] and said(talk) == [] and talk.voice.read == []


def test_an_answer_the_local_model_clears_is_spoken(talk, monkeypatch):
    talk.graph = FakeGraph(answer=ANSWER, label="private")
    monkeypatch.setattr(talk.hub, "_not_disclosed", lambda *a: True)
    talk.take(note(1, talk.alice))
    assert talk.api.texts()[-1] == ANSWER and len(said(talk)) == 1
    assert exits(talk)[-1][1:] == ("private", "memory_not_disclosed")


@pytest.mark.parametrize("answer", ["", "   ", "🙂"])
def test_an_answer_with_nothing_to_read_is_not_spoken(talk, answer):
    talk.graph = FakeGraph(answer=answer)
    talk.take(note(1, talk.alice))
    assert said(talk) == [] and talk.voice.read == []


def test_an_approval_request_is_not_spoken(talk):
    talk.graph = FakeGraph(answer=ANSWER, extra={"approval_required": True, "request_id": "richiesta-x"})
    talk.take(note(1, talk.alice))
    assert len(talk.api.texts()) == 2 and said(talk) == [] and talk.voice.read == []


def test_a_long_answer_stays_text_only(talk):
    limit = voice.MAX_REPLY_CHARS
    talk.graph = FakeGraph(answer="a" * limit + ".")  # un carattere oltre
    talk.take(note(1, talk.alice))
    assert said(talk) == [] and talk.voice.read == []
    talk.graph = FakeGraph(answer="a" * (limit - 1) + ".")
    talk.take(note(2, talk.alice))
    assert len(said(talk)) == 1


def test_the_length_is_the_one_of_what_is_read(talk):
    answer = "Ecco il codice.\n```\n" + "x = 1\n" * 400 + "```"
    assert len(answer) > voice.MAX_REPLY_CHARS > len(speech.spoken_text(answer))
    talk.graph = FakeGraph(answer=answer)
    talk.take(note(1, talk.alice))
    assert len(said(talk)) == 1
    assert " ".join(t for t, _ in talk.voice.read) == "Ecco il codice. Il codice è nella chat."


def test_an_answer_delivered_only_in_part_is_not_spoken(talk):
    talk.graph = FakeGraph(answer="Ecco il codice.\n```\n" + "x = 1\n" * 6000 + "```")
    talk.take(note(1, talk.alice))
    assert talk.api.texts()[-1] == "La risposta continua nell'app." and said(talk) == [] and talk.voice.read == []


def test_the_setting_is_read_when_the_answer_is_sent(talk):
    gate = threading.Event()
    talk.graph = FakeGraph(answer=ANSWER, gate=gate)
    worker = talk.channel._take(note(1, talk.alice))
    assert talk.graph.entered.wait(5)
    try:
        runtime_settings.update("channels", {"telegram": {"fields": {"voice_replies": False}}})
        gate.set()
        worker.join(10)
        assert talk.api.texts()[-1] == ANSWER and said(talk) == [] and talk.voice.read == []
    finally:
        runtime_settings.reset("channels")
    talk.take(note(2, talk.alice))  # il predefinito è acceso
    assert len(said(talk)) == 1


def test_without_a_voice_that_reads_there_is_only_text(talk, monkeypatch):
    monkeypatch.setattr(voice, "can_speak", lambda: False)
    talk.take(note(1, talk.alice))
    assert talk.api.texts()[-1] == ANSWER and said(talk) == [] and talk.voice.read == []


def test_a_channel_without_the_voice_capability_does_not_speak(talk):
    talk.channel._caps = dataclasses.replace(talk.channel.capabilities, voice=False)
    talk.take(note(1, talk.alice))
    assert talk.api.texts()[-1] == ANSWER and said(talk) == [] and talk.voice.read == []


def test_a_voice_note_that_waits_in_the_queue_is_still_answered_aloud(talk):
    gate = threading.Event()
    talk.graph = FakeGraph(answer=ANSWER, gate=gate)
    first = talk.channel._take(message(1, talk.alice, "lungo"))
    assert talk.graph.entered.wait(5)
    queued = talk.channel._take(note(2, talk.alice))
    assert talk.api.wait_for(lambda: any("In coda" in t for t in talk.api.texts()))
    gate.set()
    first.join(10)
    queued.join(10)
    assert not queued.is_alive() and len(said(talk)) == 1
    assert talk.api.texts().count(ANSWER) == 2


def test_replying_to_the_voice_of_a_task_is_a_note_for_it(talk, monkeypatch):
    task = {"task_id": "task-voce", "status": "working", "executor": None, "request": "x"}
    monkeypatch.setattr(hub_module.task_store, "get", lambda task_id: task if task_id == "task-voce" else None)
    talk.graph = FakeGraph(answer=ANSWER, extra={"delegated_task": {k: task[k] for k in ("task_id", "status", "request")}})
    talk.take(note(1, talk.alice))
    voice_id = next(i for i, (m, _) in enumerate(talk.api.calls, 1) if m == "sendVoice")
    assert messages.task_for("telegram", str(talk.alice), str(voice_id)) == "task-voce"


# --- Quando il vocale non riesce ----------------------------------------------------------------------

def assert_only_text(talk, caplog):
    assert talk.api.texts() == ["🎤 accendi la luce", ANSWER]  # nessun avviso in più
    warnings = [r.getMessage() for r in caplog.records if "Risposta a voce" in r.getMessage()]
    assert len(warnings) == 1 and ANSWER not in caplog.text and TOKEN not in caplog.text


def test_a_failed_synthesis_changes_nothing(talk, caplog):
    talk.voice.failure = LLMUnavailableError("sintesi vocale: HTTP 500")
    talk.take(note(1, talk.alice))
    assert said(talk) == [] and exits(talk)[1:] == []
    assert_only_text(talk, caplog)


def test_a_failed_encoding_changes_nothing(talk, monkeypatch, caplog):
    def broken(pieces):
        raise soundfile.LibsndfileError(1)

    monkeypatch.setattr(voice, "ogg", broken)
    talk.take(note(1, talk.alice))
    assert said(talk) == []
    assert_only_text(talk, caplog)


def test_an_unexpected_error_does_not_leave_the_hub(talk, monkeypatch, caplog):
    def broken(pieces):
        raise ValueError(ANSWER)

    monkeypatch.setattr(voice, "ogg", broken)
    talk.hub.handle_inbound(dataclasses.replace(
        telegram.InboundMessage("telegram", str(talk.alice), str(talk.alice), "ciao"), spoken=True))
    assert talk.api.texts() == [ANSWER] and ANSWER not in caplog.text
    assert "non gestito" not in caplog.text


def test_a_refused_voice_is_logged_without_the_token(talk, caplog):
    talk.api.failures["sendVoice"] = [api_error(400, f"Bad Request: VOICE_MESSAGES_FORBIDDEN bot{TOKEN}")]
    talk.take(note(1, talk.alice))
    assert len(said(talk)) == 1
    assert_only_text(talk, caplog)
    assert TOKEN not in talk.channel.last_error and "VOICE_MESSAGES_FORBIDDEN" in caplog.text


def test_a_network_error_while_sending_the_voice_hides_the_token(talk, caplog):
    def down():
        raise httpx.ConnectError(f"https://api.telegram.org/bot{TOKEN}/sendVoice non risponde")

    caplog.set_level(logging.DEBUG)
    talk.api.failures["sendVoice"] = [down]
    talk.take(note(1, talk.alice))
    assert_only_text(talk, caplog)
    assert TOKEN not in talk.channel.last_error


def test_a_429_is_retried_once_with_the_same_voice(talk):
    waits = []
    talk.channel._sleep = waits.append
    talk.api.failures["sendVoice"] = [api_error(429, "Too Many Requests", retry_after=3)]
    talk.take(note(1, talk.alice))
    first, second = said(talk)
    assert waits == [3.0] and first == second and first["voice"][2].startswith(b"OggS")


# --- L'audio ------------------------------------------------------------------------------------------

def decoded(data):
    samples, rate = soundfile.read(io.BytesIO(data))
    assert rate == voice.OPUS_RATE
    return samples


def test_the_resampling_keeps_the_sound():
    # Scartare o ripetere campioni darebbe un errore grande: il ricampionamento è quello dello spettro
    resampled = voice._resample(tone(3000, LOCAL_RATE), LOCAL_RATE, voice.OPUS_RATE)
    assert len(resampled) == voice.OPUS_RATE
    assert np.abs(resampled - tone(3000, voice.OPUS_RATE)).max() < 1e-6
    # Scendendo, ciò che a 24 kHz non sta si toglie invece di tornare indietro come un altro suono
    assert np.abs(voice._resample(tone(15000, 48000), 48000, voice.OPUS_RATE)).max() < 1e-6


def test_the_pieces_are_joined_at_the_right_speed():
    audio, seconds = voice.ogg([(pcm(tone(440, LOCAL_RATE, 1.5)), LOCAL_RATE), (pcm(tone(880, 24000, 1.5)), 24000)])
    samples = decoded(audio)
    assert seconds == 3 and abs(len(samples) - 3 * voice.OPUS_RATE) < voice.OPUS_RATE // 10
    for start, frequency in ((0, 440), (int(1.5 * voice.OPUS_RATE), 880)):
        part = samples[start:start + voice.OPUS_RATE]
        assert np.argmax(np.abs(np.fft.rfft(part))) == pytest.approx(frequency, abs=2)


def test_a_long_voice_is_written_a_second_at_a_time(monkeypatch):
    sizes, write = [], soundfile.SoundFile.write
    monkeypatch.setattr(soundfile.SoundFile, "write", lambda self, data: sizes.append(len(data)) or write(self, data))
    piece = (pcm(tone(440, LOCAL_RATE, 65)), LOCAL_RATE)
    audio, seconds = voice.ogg([piece, piece])
    assert seconds == 130 and max(sizes) <= voice.OPUS_RATE and sum(sizes) == 130 * voice.OPUS_RATE
    assert soundfile.info(io.BytesIO(audio)).duration == pytest.approx(130, abs=0.1)


def test_a_very_short_voice_still_has_a_duration():
    assert voice.ogg([(pcm(tone(440, LOCAL_RATE, 0.1)), LOCAL_RATE)])[1] == 1
