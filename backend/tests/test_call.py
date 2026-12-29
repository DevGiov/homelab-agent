"""La chiamata (`/v1/voice/call`): quando una frase finisce, cosa si legge, chi interrompe chi. Il microfono finto è un'onda
quadra: il rilevatore di prova la riconosce dal volume. Turni, trascrizione e sintesi sono sostituiti; nessuna rete."""
import asyncio
import json
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_tasks import _until, thread, world  # noqa: F401

from app.agent.nodes.retrieve_memory import retrieve_memory_node
from app.agent.stream_session import StreamSession
from app.api import agent_runner
from app.api.main import api
from app.api.routes import voice as voice_routes
from app.channels import call, call_news, hearing, turn_taking, voice
from app.channels.base import VOICE
from app.channels.speech import SpokenStream, speech_pieces
from app.channels.turn_taking import FRAME, FRAME_MS, Endpointer
from app.core.config import settings
from app.memory import thread_store
from app.registry import tasks_tool
from app.security import flows
from app.security.flows import Label
from app.tasks import store

LOUD, SILENT = 8000, 0


def pcm(level, ms):
    return np.full(FRAME * round(ms / FRAME_MS), level, dtype="<i2").tobytes()


def by_volume(frame):
    return min(1.0, abs(int(frame[0])) / LOUD)


# --- Quando una frase comincia e finisce ---------------------------------------------------------------------

def test_a_phrase_starts_after_enough_voice_and_ends_after_the_pause():
    ears = Endpointer(600, by_volume)
    assert ears.feed(pcm(SILENT, 2000)) == []
    assert [h.samples for h in ears.feed(pcm(LOUD, 1000))] == [None]
    assert ears.speaking
    assert ears.feed(pcm(SILENT, 500)) == []  # una pausa breve è ancora la stessa frase
    assert ears.feed(pcm(LOUD, 300)) == []
    [end] = ears.feed(pcm(SILENT, 700))
    assert not ears.speaking
    # c'è l'audio di prima dell'inizio, e la pausa di fine frase
    assert 1.8 + 0.5 + 0.55 <= len(end.samples) / turn_taking.RATE <= 1.8 + 0.7 + 0.65


def test_a_cough_is_not_a_phrase_and_interrupting_takes_longer():
    assert Endpointer(600, by_volume).feed(pcm(LOUD, 120) + pcm(SILENT, 800)) == []
    assert len(Endpointer(600, by_volume).feed(pcm(LOUD, 220))) == 1
    assert Endpointer(600, by_volume).feed(pcm(LOUD, 220), interrupting=True) == []
    assert len(Endpointer(600, by_volume).feed(pcm(LOUD, 260), interrupting=True)) == 1  # il poco che può restare di uno «stop»


def test_pieces_of_any_length_give_the_same_phrase():
    data = pcm(SILENT, 300) + pcm(LOUD, 600) + pcm(SILENT, 700)
    whole = Endpointer(600, by_volume).feed(data)
    ears = Endpointer(600, by_volume)
    split = [h for i in range(0, len(data), 777) for h in ears.feed(data[i:i + 777])]
    assert len(whole) == len(split) == 2
    assert np.array_equal(whole[1].samples, split[1].samples)


def test_an_endless_phrase_is_closed():
    events = Endpointer(600, by_volume).feed(pcm(LOUD, turn_taking.MAX_MS + 1000))
    assert events[1].samples is not None


def test_the_real_detector_ignores_silence_and_noise():
    noise = np.random.default_rng(0).normal(0, 600, turn_taking.RATE * 2).astype("<i2").tobytes()
    assert Endpointer(600).feed(pcm(SILENT, 1000) + noise) == []


# --- Una risposta letta mentre arriva -------------------------------------------------------------------------

def pieces_of(text, size=3):
    stream = SpokenStream()
    out = [p for i in range(0, len(text), size) for p in stream.feed(text[i:i + size])]
    return out, stream.flush()


def test_sentences_come_out_as_soon_as_they_are_complete():
    assert pieces_of("Sono le 5.30. Vuoi altro? Dimmi") == (["Sono le 5.30. ", "Vuoi altro? "], ["Dimmi"])
    assert pieces_of("1. Accendi il forno. Poi aspetta\n") == (["1. Accendi il forno. ", "Poi aspetta\n"], [])


@pytest.mark.parametrize("answer, read", [
    ("391. È il risultato di 17 per 23.", ["trecentonovantuno.", "È il risultato di diciassette per ventitré."]),
    ("Quanto fa? 42. Poi altro.", ["Quanto fa?", "quarantadue, Poi altro."]),
    ("1. Accendi il forno.\n2. Aspetta.", ["uno, Accendi il forno.", "due, Aspetta."]),
])
def test_a_number_that_opens_a_sentence_is_read(answer, read):
    out, rest = pieces_of(answer)
    assert " ".join(p for text in out + rest for p in speech_pieces(text, "it")) == " ".join(read)


def test_code_and_tables_stay_whole():
    code = "```py\nx = 1. \ny = 2\n```\n"
    table = "| a | b |\n|---|---|\n| 1. | 2 |\n"
    assert pieces_of(f"Ecco:\n{code}Fatto. Ciao") == (["Ecco:\n", code, "Fatto. "], ["Ciao"])
    assert pieces_of(f"{table}Fine. Ok") == ([table, "Fine. "], ["Ok"])


# --- La chiamata ---------------------------------------------------------------------------------------------

class World:
    """La trascrizione dà le parole di `words`, la sintesi scrive in `said`, un turno è una StreamSession che il test guida."""

    def __init__(self):
        self.words, self.said, self.turns, self.stopped, self.transcribed = [], [], [], [], threading.Event()
        self.speech_seconds = 0.01
        self.synthesis = threading.Event()  # la sintesi aspetta qui
        self.synthesis.set()
        self.listening = threading.Event()  # la trascrizione aspetta qui
        self.listening.set()
        self.verdicts, self.checks = {}, []  # parole sentite -> (che cosa farne, parole corrette)

    def check(self, text, situation, **options):
        self.checks.append((situation, options))
        kind, right = self.verdicts.get(text, (hearing.REQUEST, text))
        return hearing.Heard(kind=kind, text=right)

    def transcribe(self, samples, rate, tag):
        if not np.any(samples):  # il riscaldamento
            raise voice.VoiceError("niente")
        assert np.max(np.abs(samples)) <= 1 and tag.label == Label.PRIVATE
        self.transcribed.set()
        self.listening.wait(5)
        word = self.words.pop(0)
        if word is None:
            raise voice.VoiceError("Non ho sentito parole in questo audio.")
        return word

    def speak(self, text, tag):
        self.said.append((text, tag))
        self.synthesis.wait(5)
        yield b"\0\0" * int(1000 * self.speech_seconds), 1000

    def submit(self, task, thread_id, **options):
        session = StreamSession(thread_id or "nuova", task=task)
        self.turns.append((task, session, options))
        return agent_runner.Submission(session=session)

    def stop(self, thread_id):
        self.stopped.append(thread_id)
        next(s for _, s, _ in reversed(self.turns) if s.thread_id == thread_id).stop()

    def texts(self):
        return [t for t, _ in self.said]


@pytest.fixture
def phone(monkeypatch):
    # I task lasciati da altri test ripartirebbero all'avvio dell'app, e la chiamata ne direbbe l'esito
    for left in store.list_tasks("active"):
        store.set_status(left["task_id"], store.CANCELED)
    fake = World()
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(voice, "transcribe_samples", fake.transcribe)
    monkeypatch.setattr(voice, "speak", fake.speak)
    monkeypatch.setattr(hearing, "check", fake.check)
    monkeypatch.setattr(call.Call, "_warm_model", lambda *a: None)
    monkeypatch.setattr(turn_taking, "VoiceDetector", lambda: by_volume)
    monkeypatch.setattr(agent_runner, "submit_turn", fake.submit)
    monkeypatch.setattr(agent_runner, "stop_turn", fake.stop)
    monkeypatch.setattr(voice_routes, "unable", lambda *a: None)
    monkeypatch.setattr(call.mode_router, "get_dynamic_capabilities_summary", lambda: "")
    monkeypatch.setattr(call, "WAITING", ())
    monkeypatch.setattr(call, "NEWS_INTERVAL", 0.05)
    monkeypatch.setattr(call, "NEWS_PAUSE", 0.0)
    return fake


class Line:
    def __init__(self, ws):
        self.ws, self.events = ws, []

    def until(self, kind, **fields):
        """Gli eventi fino al primo di questo tipo; l'audio binario si salta."""
        while True:
            message = self.ws.receive()
            if message["type"] == "websocket.close":
                raise AssertionError(f"chiusa aspettando {kind}: {self.events}")
            if message.get("text") is None:
                continue
            event = json.loads(message["text"])
            self.events.append(event)
            if event["type"] == kind and all(event.get(k) == v for k, v in fields.items()):
                return event

    def kinds(self):
        return [e["type"] for e in self.events]

    def end(self):
        self.ws.send_json({"type": "end"})
        return self.until("ended")

    def say(self, ms=600):
        self.ws.send_bytes(pcm(LOUD, ms) + pcm(SILENT, 700))


@pytest.fixture
def line(phone):
    with TestClient(api) as client, client.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start", "thread_id": "t-voce", "provider": "llamacpp", "sensitivity": "private"})
        talk = Line(ws)
        talk.until("ready")
        talk.until("state", state="listening")
        yield talk
        # Il client di prova annulla il server appena chiude: la chiamata deve essere già finita
        if "ended" not in talk.kinds():
            talk.end()


def final(session, text="", **fields):
    session.put({"type": "final", "response": {"response": text, **fields}})


def test_a_phrase_becomes_a_turn_and_the_answer_is_read_while_it_is_written(phone, line):
    phone.words = ["che ore sono"]
    line.say()
    assert line.until("heard")["text"] == "che ore sono"
    assert line.until("turn")["thread_id"] == "t-voce"
    task, session, options = phone.turns[0]
    assert (task, options["channel"], options["style_hint"], options["sensitivity"]) == ("che ore sono", VOICE, call.STYLE, "private")
    session.put({"type": "content", "delta": "Sono le cinque. Vuoi"})
    line.until("audio")
    assert phone.texts() == [call.READY, "Sono le cinque. "]
    session.put({"type": "content", "delta": " altro?"})
    final(session, "Sono le cinque. Vuoi altro?")
    line.until("state", state="listening")
    assert phone.texts()[2:] == ["Vuoi altro?"]  # il resto, e il testo finale non si ripete
    assert phone.said[1][1].label == Label.PRIVATE


def test_a_noise_over_the_voice_lets_it_go_on(phone, line):
    phone.words, phone.speech_seconds = ["racconta", None], 3
    line.say()
    line.until("turn")
    final(phone.turns[0][1], "Una storia lunga.")
    line.until("audio")
    line.say()
    line.until("hold")
    line.until("resume")
    assert "clear" not in line.kinds()[line.kinds().index("hold"):]
    assert len(phone.turns) == 1


def test_words_over_the_voice_stop_it_and_the_turn(phone, line):
    phone.words, phone.speech_seconds = ["racconta", "basta"], 3
    line.say()
    line.until("turn")
    first = phone.turns[0][1]
    first.put({"type": "content", "delta": "C'era una volta. "})
    line.until("audio")
    line.say()
    line.until("hold")
    line.until("clear")
    line.until("turn")
    assert phone.stopped == ["t-voce"]
    assert [t for t, _, _ in phone.turns] == ["racconta", "basta"]
    first.put({"type": "content", "delta": "Un re. "})
    final(phone.turns[1][1], "Va bene.")
    line.until("audio")
    assert "Un re. " not in phone.texts()


def test_an_ok_over_the_voice_does_not_stop_it(phone, line):
    phone.words, phone.speech_seconds = ["racconta", "occhei"], 3
    phone.verdicts["occhei"] = (hearing.ASIDE, "ok")
    line.say()
    line.until("turn")
    final(phone.turns[0][1], "Una storia lunga.")
    line.until("audio")
    line.say()
    line.until("hold")
    assert line.until("ignored")["text"] == "ok"
    line.until("resume")
    assert "clear" not in line.kinds()[line.kinds().index("hold"):] and len(phone.turns) == 1
    (before, options), (during, _) = phone.checks
    assert before == hearing.WAITING and options["sensitivity"] == "private"  # il livello della chiamata, prima che la conversazione lo salvi
    assert (during.doing, during.words, during.tag.label) == ("saying", "Una storia lunga.", Label.PRIVATE)


def test_stop_silences_the_voice_without_an_answer(phone, line):
    phone.words, phone.speech_seconds = ["racconta", "stop", "stop"], 3
    phone.verdicts["stop"] = (hearing.STOP, "Stop.")
    line.say()
    line.until("turn")
    phone.turns[0][1].put({"type": "content", "delta": "C'era una volta. "})
    line.until("audio")
    line.say()
    line.until("clear")
    line.until("state", state="listening")
    assert phone.stopped == ["t-voce"] and len(phone.turns) == 1
    line.say()  # a voce ferma non c'è niente da zittire: è una richiesta, per esempio di fermare un lavoro
    line.until("turn")
    assert phone.turns[1][0] == "Stop."


def test_a_broken_off_phrase_waits_for_the_rest(phone, line):
    phone.words = ["scusa intendevo", "la cucina"]
    phone.verdicts["scusa intendevo"] = (hearing.UNFINISHED, "Scusa, intendevo")
    line.say()
    line.until("state", state="thinking")
    line.until("state", state="listening")
    assert phone.turns == []
    line.say()
    assert line.until("heard")["text"] == "Scusa, intendevo la cucina"
    line.until("turn")
    assert len(phone.turns) == 1


def test_a_broken_off_phrase_without_the_rest_is_answered(phone, line, monkeypatch):
    monkeypatch.setattr(call, "UNFINISHED_SECONDS", 0.2)
    phone.words = ["vorrei sapere se"]
    phone.verdicts["vorrei sapere se"] = (hearing.UNFINISHED, "Vorrei sapere se")
    line.say()
    assert line.until("turn")
    assert phone.turns[0][0] == "Vorrei sapere se"  # le parole corrette, non quelle sentite


def test_a_broken_off_noise_does_not_cost_the_answer(phone, line, monkeypatch):
    monkeypatch.setattr(call, "UNFINISHED_SECONDS", 0.2)
    phone.words, phone.speech_seconds = ["racconta", "e come"], 3
    phone.verdicts["e come"] = (hearing.UNFINISHED, "e come")
    line.say()
    line.until("turn")
    phone.turns[0][1].put({"type": "content", "delta": "C'era una volta. "})
    line.until("audio")
    line.say()
    line.until("hold")
    assert line.until("ignored")["text"] == "e come"
    line.until("resume")
    assert phone.stopped == [] and len(phone.turns) == 1


def test_the_start_warms_the_model_with_the_level_of_the_call(monkeypatch):
    seen = []
    monkeypatch.setattr(hearing, "warm", lambda *args: seen.append(args))
    monkeypatch.setattr(call.warmup, "warm_call", lambda model, style, tag, effort: seen.append((model, tag.label, effort)))

    async def warm():
        options = call.CallOptions(thread_id="t-mai-vista", provider="llamacpp", model="m", sensitivity="private", reasoning_effort="low")
        call.Call(None, options)._warm_model("t-mai-vista")

    asyncio.run(warm())
    assert seen == [("t-mai-vista", "llamacpp", "m", "private"), ("m", Label.PRIVATE, "low")]
    assert thread_store.get_thread_sensitivity("t-mai-vista") is None  # non è ancora una conversazione


def test_a_correction_shows_what_was_heard(phone, line):
    phone.words = ["parlami di qn4", "che ore sono"]
    phone.verdicts.update({"parlami di qn4": (hearing.REQUEST, "Parlami di Qwen4."), "che ore sono": (hearing.REQUEST, "Che ore sono?")})
    line.say()
    assert line.until("heard") == {"type": "heard", "text": "Parlami di Qwen4.", "original": "parlami di qn4"}
    line.until("turn")
    line.say()
    assert line.until("heard") == {"type": "heard", "text": "Che ore sono?"}  # solo la punteggiatura
    line.until("turn")


def test_the_voice_waits_for_a_user_who_is_talking(phone, line):
    phone.words, phone.speech_seconds = ["racconta", None, "basta"], 3
    line.say()
    line.until("turn")
    phone.synthesis.clear()
    phone.turns[0][1].put({"type": "content", "delta": "C'era una volta. "})
    _until(lambda: phone.texts()[-1] == "C'era una volta. ")
    line.ws.send_bytes(pcm(LOUD, 600))  # riprende a parlare mentre la prima frase si sintetizza
    line.until("state", state="hearing")
    phone.synthesis.set()
    line.until("audio")
    assert "hold" in line.kinds()[line.kinds().index("turn"):]
    line.ws.send_bytes(pcm(SILENT, 700))
    line.until("resume")
    line.say()  # adesso l'ha sentita
    line.until("heard", text="basta")
    assert phone.checks[-1][0].doing == "saying"


def test_an_answer_not_heard_yet_is_still_being_prepared(phone, line):
    phone.words, phone.speech_seconds = ["parlami della luna", "e anche di marte"], 3
    line.say()
    line.until("turn")
    phone.synthesis.clear()
    phone.turns[0][1].put({"type": "content", "delta": "La Luna è un satellite. "})
    _until(lambda: phone.texts()[-1] == "La Luna è un satellite. ")
    line.ws.send_bytes(pcm(LOUD, 600))
    line.until("state", state="hearing")
    phone.synthesis.set()
    line.until("audio")
    line.ws.send_bytes(pcm(SILENT, 700))
    line.until("heard", text="e anche di marte")
    assert phone.checks[-1][0] == hearing.Situation("preparing the answer to", "parlami della luna")


def test_nothing_is_synthesised_while_the_user_talks(phone, line):
    phone.words = ["racconta", None]
    line.say()
    line.until("turn")
    line.ws.send_bytes(pcm(LOUD, 600))
    line.until("state", state="hearing")
    phone.turns[0][1].put({"type": "content", "delta": "C'era una volta. "})
    time.sleep(0.3)
    assert phone.texts() == [call.READY]
    line.ws.send_bytes(pcm(SILENT, 700))
    line.until("audio")
    assert phone.texts()[-1] == "C'era una volta. "


def test_two_noises_in_a_row_do_not_shorten_the_voice(phone, line):
    phone.words, phone.speech_seconds = ["racconta", None, None], 1.2
    line.say()
    line.until("turn")
    phone.turns[0][1].put({"type": "content", "delta": "C'era una volta. "})
    line.until("audio")
    phone.transcribed.clear()
    phone.listening.clear()
    line.say()
    line.until("hold")
    assert phone.transcribed.wait(5)
    time.sleep(1.4)  # più di quanto dura la voce
    line.say()
    line.until("state", state="hearing")
    line.until("state", state="thinking")
    phone.listening.set()
    line.until("resume")
    assert line.until("state")["state"] == "speaking"
    assert line.kinds().count("hold") == 1


def test_voice_that_arrives_while_it_is_held_counts_from_there(phone):
    class Socket:
        async def send_text(self, text): ...
        async def send_bytes(self, data): ...

    async def left_after_the_pause():
        talk = call.Call(Socket(), call.CallOptions())
        talk._held_at = time.monotonic() - 30
        talk._sound_ends = talk._held_at + 1
        await talk._play([(b"\0\0" * 2000, 1000)], 0)
        await talk._resume()
        return talk._sound_ends - time.monotonic()

    assert asyncio.run(left_after_the_pause()) == pytest.approx(3, abs=0.5)  # il secondo che mancava, più i due appena arrivati


def test_a_microphone_that_goes_silent_closes_the_phrase(phone, line, monkeypatch):
    monkeypatch.setattr(call, "MIC_GAP_SECONDS", 0.2)
    phone.words = ["che ore"]
    line.ws.send_bytes(pcm(LOUD, 600))
    assert line.until("heard")["text"] == "che ore"


def test_a_transcription_that_hangs_does_not_block_the_call(phone, line, monkeypatch):
    monkeypatch.setattr(call, "TRANSCRIBE_SECONDS", 0.1)
    phone.words = ["persa", "eccomi"]
    phone.listening.clear()
    line.say()
    assert line.until("notice")["message"] == call.NOT_HEARD
    phone.listening.set()
    _until(lambda: phone.words == ["eccomi"])
    line.say()
    assert line.until("heard")["text"] == "eccomi"


def test_a_new_conversation_stays_one_when_its_first_phrase_is_interrupted(phone, monkeypatch):
    born, asked = threading.Event(), []

    def slow(task, thread_id, **options):
        asked.append(thread_id)
        if len(asked) == 1:
            born.wait(5)
        return phone.submit(task, thread_id, **options)

    monkeypatch.setattr(agent_runner, "submit_turn", slow)
    phone.words = ["parlami di", "anzi del mare"]
    with TestClient(api) as client, client.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start"})
        talk = Line(ws)
        talk.until("state", state="listening")
        talk.say()
        _until(lambda: asked == [None])
        talk.say()
        talk.until("heard", text="anzi del mare")
        born.set()
        talk.until("turn")
        assert asked == [None, "nuova"]
        talk.end()


def test_the_turn_gets_the_corrected_words(phone, line):
    phone.words = ["parlami di QN4"]
    phone.verdicts["parlami di QN4"] = (hearing.REQUEST, "Parlami di Qwen4.")
    line.say()
    assert line.until("heard")["text"] == "Parlami di Qwen4."
    line.until("turn")
    assert phone.turns[0][0] == "Parlami di Qwen4."
    phone.words = ["aspetta"]
    line.say()
    line.until("clear")
    assert phone.checks[-1][0] == hearing.Situation("preparing the answer to", "Parlami di Qwen4.")


def test_a_pause_in_the_middle_of_a_phrase_makes_one_turn(phone, line):
    phone.words = ["accendi la luce", "della cucina"]
    phone.listening.clear()
    line.say()
    assert phone.transcribed.wait(5)
    line.ws.send_bytes(pcm(LOUD, 600))  # riprende a parlare mentre si trascrive
    line.until("state", state="hearing")
    line.until("state", state="hearing")
    phone.listening.set()
    line.ws.send_bytes(pcm(SILENT, 700))
    assert line.until("heard")["text"] == "accendi la luce della cucina"
    line.until("turn")
    assert len(phone.turns) == 1


def test_a_delegated_turn_an_approval_and_an_error_are_said_in_words(phone, line):
    phone.words = ["a", "b", "c"]
    for ending, expected in ((dict(text=call.FIXED_REPLY, task={"task_id": "tsk_x"}), call.DELEGATED),
                             (dict(approval_required=True), call.APPROVAL)):
        line.say()
        line.until("turn")
        final(phone.turns[-1][1], **ending)
        line.until("audio")
        assert phone.texts()[-1] == expected
        line.until("state", state="listening")
    line.say()
    line.until("turn")
    phone.turns[-1][1].put({"type": "error", "error": "modello spento"})
    line.until("audio")
    assert phone.texts()[-1] == call.FAILED


def test_a_long_silence_before_the_answer_is_filled(phone, line, monkeypatch):
    monkeypatch.setattr(call, "WAITING", ((0.05, ("Vediamo.",)),))
    phone.words = ["cerca"]
    line.say()
    line.until("turn")
    line.until("audio")
    assert phone.texts()[-1] == "Vediamo."


def test_the_fillers_are_ready_before_the_first_phrase(phone, monkeypatch):
    monkeypatch.setattr(call, "WAITING", ((0.05, ("Vediamo.",)),))
    phone.words = ["cerca"]
    with TestClient(api) as client, client.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start"})
        talk = Line(ws)
        talk.until("state", state="listening")
        assert phone.texts() == [call.READY, "Vediamo."]
        talk.say()
        talk.until("turn")
        talk.until("audio")
        assert phone.texts() == [call.READY, "Vediamo."]  # quello già pronto
        talk.end()


def test_a_secret_is_not_read_aloud(phone, line, monkeypatch):
    monkeypatch.setattr(voice, "speak", lambda text, tag: phone.speak(text, tag) if tag.label < Label.SECRET else _denied(tag))
    phone.words = ["la chiave"]
    line.say()
    line.until("turn")
    final(phone.turns[0][1], "La chiave è password: Xk29fjQ8vLs01")
    line.until("audio")
    assert phone.texts()[-1] == call.NOT_ALOUD


def _denied(tag):
    raise flows.FlowDenied(flows.can_flow(tag, flows.provider_destination("llamacpp")))
    yield


def test_hanging_up_leaves_the_turn_running(phone, line):
    phone.words = ["una cosa lunga"]
    line.say()
    line.until("turn")
    assert line.end()["reason"] == ""
    assert phone.stopped == [] and phone.turns[0][1].is_active()


def test_a_second_call_takes_over(phone, line):
    with TestClient(api).websocket_connect("/v1/voice/call") as other:
        other.send_json({"type": "start"})
        assert line.until("ended")["reason"] == "La chiamata continua su un altro dispositivo."
        second = Line(other)
        second.until("ready")
        second.end()


# --- Chi può chiamare ----------------------------------------------------------------------------------------

def _refused(headers=None, start=None):
    with TestClient(api).websocket_connect("/v1/voice/call", headers=headers or {}) as ws:
        ws.send_json(start or {"type": "start"})
        return ws.receive_json()


def test_the_key_is_in_the_first_message(monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(settings, "api_secret_key", "chiave")
    for start in ({"type": "start"}, {"type": "start", "api_key": "sbagliata"}):
        assert _refused(start=start) == {"type": "error", "message": "Chiave API mancante o non valida."}


def test_another_site_cannot_call(monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "")
    with pytest.raises(WebSocketDisconnect):
        _refused({"origin": "https://altrove.example"})
    assert _refused({"origin": "http://testserver"}, {"type": "start"})["type"] == "error"  # nessuna voce configurata


def test_a_call_that_does_not_start_is_closed(monkeypatch):
    with pytest.raises(WebSocketDisconnect):
        _refused(start={"type": "ciao"})


# --- I lavori in background -----------------------------------------------------------------------------------

def _task(status, thread_id="t-lavoro", request="aggiorna il server", tag=None, result=None):
    task = store.create(thread_id, request, "act", {}, "llamacpp", tag=(tag or flows.PUBLIC_TAG).to_dict())
    message_id = thread_store.save_assistant_message(thread_id, {"response": result, "error": False}) if result else None
    return store.set_status(task["task_id"], status, **({"result_message_id": message_id} if message_id else {}))


def test_news_are_what_changed_since_the_last_look(world):  # noqa: F811
    old = _task(store.WORKING, request="già in corso")
    news = call_news.TaskNews()
    assert news.check() == []
    store.set_status(old["task_id"], store.INPUT_REQUIRED)
    assert [t["task_id"] for t in news.check()] == [old["task_id"]]
    assert news.check() == []
    store.set_status(old["task_id"], store.COMPLETED)
    quick, stopped = _task(store.COMPLETED), _task(store.CANCELED)
    news.follow(quick["task_id"])
    news.follow(stopped["task_id"])
    assert {t["task_id"] for t in news.check()} == {old["task_id"], quick["task_id"]}


def test_the_outcome_is_summarised_and_without_a_model_it_is_cut(monkeypatch):
    task = _task(store.COMPLETED, result="**Fatto.** " + "Ho aggiornato i pacchetti. " * 30, thread_id="t-esito")
    seen = {}
    monkeypatch.setattr(call_news.llm_calls, "call_llm", lambda prompt, **k: seen.update(k, prompt=prompt) or {"content": " Il server è aggiornato. "})
    assert call_news.spoken(task)[0] == "Il server è aggiornato."
    assert "aggiorna il server" in seen["prompt"] and seen["role"] == "summarize" and seen["tag"].label >= Label.PUBLIC
    monkeypatch.setattr(call_news.llm_calls, "call_llm", lambda *a, **k: {"error": "spento"})
    text = call_news.spoken(task)[0]
    assert text.startswith("Ho finito «aggiorna il server». Fatto.") and text.endswith("Il resto è nella chat.") and "*" not in text


def test_a_task_with_secrets_is_only_mentioned(monkeypatch):
    monkeypatch.setattr(call_news.llm_calls, "call_llm", lambda *a, **k: pytest.fail("il segreto non va a un modello"))
    task = _task(store.COMPLETED, request="cambia la password", tag=flows.tag_of(Label.SECRET, "segreto"), result="nuova: abc")
    text, tag = call_news.spoken(task)
    assert "password" not in text and "abc" not in text and tag.label == Label.PUBLIC


def test_a_finished_task_is_announced_during_the_call(phone, line, monkeypatch):
    monkeypatch.setattr(call_news, "spoken", lambda task: (f"Finito {task['request']}.", flows.PUBLIC_TAG))
    task = _task(store.WORKING, request="il backup")
    time.sleep(0.2)
    store.set_status(task["task_id"], store.COMPLETED)
    assert line.until("news")["task_id"] == task["task_id"]
    line.until("audio")
    assert phone.texts()[-1] == "Finito il backup."


def test_a_job_finished_before_the_next_look_is_announced(phone, line, monkeypatch):
    monkeypatch.setattr(call_news, "spoken", lambda task: (f"Finito {task['request']}.", flows.PUBLIC_TAG))
    phone.words = ["spegni la luce"]
    line.say()
    line.until("turn")
    task = _task(store.COMPLETED, request="la luce")
    final(phone.turns[0][1], call.FIXED_REPLY, task={"task_id": task["task_id"]})
    assert line.until("news")["task_id"] == task["task_id"]
    line.until("audio")
    assert phone.texts()[-2:] == [call.DELEGATED, "Finito la luce."]


def test_words_said_while_the_news_are_prepared_drop_them(phone, line, monkeypatch):
    ready, asked = threading.Event(), threading.Event()

    def slow(text, tag):
        if text.startswith("Finito"):
            asked.set()
            ready.wait(5)
        return phone.speak(text, tag)

    monkeypatch.setattr(voice, "speak", slow)
    monkeypatch.setattr(call_news, "spoken", lambda task: ("Finito il backup.", flows.PUBLIC_TAG))
    task = _task(store.WORKING, request="il backup")
    time.sleep(0.2)
    store.set_status(task["task_id"], store.COMPLETED)
    assert asked.wait(5)
    phone.words = ["aspetta"]
    line.say()
    line.until("turn")
    said = len(line.events)
    ready.set()
    time.sleep(0.2)
    final(phone.turns[0][1], "Dimmi.")
    line.until("state", state="listening")
    assert line.kinds()[said:].count("audio") == 1  # solo la risposta


def test_the_state_of_the_tasks_is_in_the_context_of_a_call_only(world, thread, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tasks_tool, "MAX_TASKS", 50)
    _task(store.WORKING, request="riordina le foto", tag=flows.tag_of(Label.PRIVATE, "memoria"))
    text, tag = tasks_tool.state_for_prompt()
    assert "«riordina le foto»" in text and "al lavoro" in text and tag.label == Label.PRIVATE
    cloud = flows.Destination("provider:cloud", "model", Label.PUBLIC)
    text, tag = tasks_tool.state_for_prompt(cloud)
    assert "riordina le foto" not in text and tag.label == Label.PUBLIC


@pytest.mark.parametrize("channel, groups, there", [
    (VOICE, ["tasks"], True), (VOICE, None, True), (VOICE, [], False), (VOICE, ["web"], False), (None, ["tasks"], False)])
def test_only_a_question_about_the_jobs_carries_their_state(world, thread, monkeypatch, channel, groups, there):  # noqa: F811
    monkeypatch.setattr(tasks_tool, "MAX_TASKS", 50)
    _task(store.WORKING, request="ordina le fatture", tag=flows.tag_of(Label.PRIVATE, "memoria"))
    out = retrieve_memory_node({"task": "a che punto sei?", "mode": "ask", "thread_id": thread, "channel": channel,
                                "route_decision": {"tool_groups": groups}, "tag": flows.PUBLIC_TAG.to_dict()})
    assert ("ordina le fatture" in str(out)) is there
    assert (flows.Tag.from_dict(out["tag"]).label == Label.PRIVATE) is there


def test_a_job_asked_in_a_call_writes_its_result_for_the_chat(world, thread):  # noqa: F811
    world.routes["sistema le cartelle"] = "act"
    session = agent_runner.start_turn("sistema le cartelle", thread, channel=VOICE, style_hint=call.STYLE)
    assert _until(lambda: session.is_finished())
    task_id = session.final_response["task"]["task_id"]
    task = store.get(task_id)
    assert task["options"]["style_hint"] is None and task["origin_channel"] == VOICE
    assert _until(lambda: store.get(task_id)["status"] == store.COMPLETED)


# --- Troppo audio ----------------------------------------------------------------------------------------------

def test_a_message_with_more_than_two_seconds_of_audio_closes_the_call(phone, line):
    line.ws.send_bytes(pcm(SILENT, 2064))
    assert line.until("ended")["reason"] == call.TOO_LONG


def test_audio_faster_than_the_clock_closes_the_call_after_the_tolerance(phone, line):
    phone.words = ["che ore sono"]
    for _ in range(3):
        line.ws.send_bytes(pcm(SILENT, 2000))
    line.ws.send_bytes(pcm(LOUD, 600) + pcm(SILENT, 700))  # con i 6 s di prima, ancora nei 10
    line.until("turn")
    for _ in range(4):
        line.ws.send_bytes(pcm(SILENT, 2000))  # 15 s in un attimo, anche su una macchina lenta più dell'orologio
    assert line.until("ended")["reason"] == call.TOO_FAST


def test_the_tolerance_grows_with_the_time_of_the_call(phone, line, monkeypatch):
    monkeypatch.setattr(call, "MAX_AHEAD_SECONDS", 1.0)
    time.sleep(1.2)
    for _ in range(2):
        line.ws.send_bytes(pcm(SILENT, 1000))  # 2 s di audio dopo più di un secondo di chiamata
    phone.words = ["che ore sono"]
    time.sleep(1.5)
    line.say()
    line.until("turn")


def test_too_many_phrases_waiting_close_the_call(phone, monkeypatch):
    monkeypatch.setattr(call, "MAX_PHRASES", 2)
    phone.listening.clear()  # la trascrizione non finisce
    phone.words = ["una", "due", "tre", "quattro"]
    with TestClient(api) as client, client.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start"})
        talk = Line(ws)
        talk.until("ready")
        for _ in range(4):
            talk.say()
        assert talk.until("ended")["reason"] == call.TOO_MANY
        phone.listening.set()
