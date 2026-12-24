"""Il controllo di ciò che il riconoscitore ha scritto (app.channels.hearing): che cosa vede il modello, e che senza di lui il testo
resta com'era. Il modello è finto: come decide davvero si misura dal vivo (docs/channels/VOICE_DESIGN.md, sezione 5)."""
import threading
import time

import pytest

from app.agent import llm_calls
from app.channels import hearing
from app.channels.hearing import Heard
from app.core import runtime_settings as rs
from app.llm import roles
from app.llm.providers import LLMUnavailableError
from app.memory import thread_store
from app.security import flows
from app.security.flows import Label


@pytest.fixture
def saved():
    rs.init_db()
    yield lambda **fields: rs.update("voice", {"fields": fields})
    rs.reset("voice")


@pytest.fixture
def model(monkeypatch):
    """Ciò che riceve la chiamata al modello; `answer` è ciò che risponde (un'eccezione si solleva)."""
    class Model:
        answer = Heard(kind="request", text="Parlami di Qwen4.")
        calls = []

        def __call__(self, prompt, system_prompt, schema, **kwargs):
            self.calls.append({"prompt": prompt, "system": system_prompt, **kwargs})
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer() if callable(self.answer) else self.answer

    fake = Model()
    fake.calls = []
    monkeypatch.setattr(llm_calls, "call_llm_structured", fake)
    return fake


def test_the_model_sees_the_conversation_the_situation_and_the_vocabulary(model, saved):
    saved(vocabulary="Qwen4, NInfer\nIQ2, Qwen4")
    thread_store.save_user_message("t-ascolto", "Quale modello usi?")
    thread_store.save_assistant_message("t-ascolto", {"response": "Il modello di Alibaba.", "sensitivity": flows.tag_of(Label.PRIVATE, "memoria").to_dict()})
    assert hearing.check("Parlami di QN4.", "saying: «Il modello»", thread_id="t-ascolto") == Heard(kind="request", text="Parlami di Qwen4.")
    [call] = model.calls
    assert "Il modello di Alibaba." in call["prompt"] and "«Parlami di QN4.»" in call["prompt"] and "saying: «Il modello»" in call["prompt"]
    assert "vocabulary: Qwen4, NInfer, IQ2." in call["system"]
    assert call["role"] == roles.HEARING and call["tag"].label == Label.PRIVATE


@pytest.mark.parametrize("answer", [LLMUnavailableError("spento"), None, Heard(kind="aside", text="  ")])
def test_without_an_answer_the_words_stay_a_request(model, answer):
    model.answer = answer
    assert hearing.check("spegni la luce", hearing.WAITING) == Heard(kind="request", text="spegni la luce")


def test_a_slow_model_is_not_waited_for(model):
    done = threading.Event()
    model.answer = lambda: done.wait(5) and None
    began = time.monotonic()
    assert hearing.check("spegni la luce", hearing.WAITING, timeout=0.05).text == "spegni la luce"
    assert time.monotonic() - began < 2
    done.set()


def test_switched_off_or_with_a_long_text_the_model_is_not_asked(model, saved):
    assert hearing.check("parola " * 400, hearing.DICTATING).kind == "request"
    saved(check_heard="off")
    assert hearing.check("QN4", hearing.WAITING).text == "QN4"
    hearing.warm(None, None, None)
    assert model.calls == []


@pytest.mark.parametrize("answer", ['{"kind": "request", "text": "la lampada rossa"}', '{"kind": "la lampada rossa"}', "la lampada rossa"])
def test_the_words_never_reach_the_logs(monkeypatch, caplog, answer):
    monkeypatch.setattr(llm_calls, "call_llm", lambda *a, **k: {"content": answer})
    caplog.set_level("DEBUG")
    assert "lampada rossa" in hearing.check("accendi la lampada rossa", hearing.WAITING).text
    assert "lampada" not in caplog.text


def test_a_dictation_keeps_its_words_whatever_they_ask(model):
    model.answer = Heard(kind="aside", text="Ok, grazie.")
    assert hearing.corrected("Occhei, grazie.") == "Ok, grazie."
