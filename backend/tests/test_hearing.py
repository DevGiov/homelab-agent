"""Il controllo di ciò che il riconoscitore ha scritto (app.channels.hearing): che cosa vede il modello, e che senza di lui il testo
resta com'era. Il modello è finto: come decide davvero si misura dal vivo (docs/channels/VOICE_DESIGN.md, sezione 5)."""
import threading
import time

import pytest

from app.agent import llm_calls
from app.channels import hearing
from app.channels.hearing import DICTATING, WAITING, Heard, Situation
from app.core import runtime_settings as rs
from app.llm import providers, roles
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
    monkeypatch.setattr(hearing, "_loaded", lambda provider, model: True)
    return fake


@pytest.fixture
def cloud(monkeypatch):
    """Una conversazione su un provider che riceve solo dati pubblici."""
    provider = providers.OpenAICompatProvider("https://nuvola.example/v1", "", name="nuvola", llama_cpp=False)
    provider.clearance = Label.PUBLIC
    providers.registered_provider_names()  # il registro si riempie al primo uso
    monkeypatch.setitem(providers._PROVIDERS, "nuvola", provider)
    monkeypatch.setattr(llm_calls.costs, "ceiling_reached", lambda name: False)
    return provider


def test_the_model_sees_the_conversation_the_situation_and_the_vocabulary(model, saved):
    saved(vocabulary="Qwen4, NInfer\nIQ2, Qwen4")
    thread_store.save_user_message("t-ascolto", "Quale modello usi?")
    thread_store.save_assistant_message("t-ascolto", {"response": "Il modello di Alibaba.", "sensitivity": flows.tag_of(Label.PRIVATE, "memoria").to_dict()})
    saying = Situation("saying", "Il modello", flows.tag_of(Label.PRIVATE, "risposta"))
    assert hearing.check("Parlami di QN4.", saying, thread_id="t-ascolto") == Heard(kind="request", text="Parlami di Qwen4.")
    [call] = model.calls
    assert "Il modello di Alibaba." in call["prompt"] and "«Parlami di QN4.»" in call["prompt"] and "saying: «Il modello»" in call["prompt"]
    assert "vocabulary: Qwen4, NInfer, IQ2." in call["system"]
    assert call["role"] == roles.HEARING and call["tag"].label == Label.PRIVATE


@pytest.mark.parametrize("answer", [LLMUnavailableError("spento"), None, Heard(kind="aside", text="  ")])
def test_without_an_answer_the_words_stay_a_request(model, answer):
    model.answer = answer
    assert hearing.check("spegni la luce", WAITING) == Heard(kind="request", text="spegni la luce")


def test_a_slow_model_is_not_waited_for(model):
    done = threading.Event()
    model.answer = lambda: done.wait(5) and None
    began = time.monotonic()
    assert hearing.check("spegni la luce", WAITING, timeout=0.05).text == "spegni la luce"
    assert time.monotonic() - began < 2
    done.set()


def test_switched_off_or_with_a_long_text_the_model_is_not_asked(model, saved):
    assert hearing.check("parola " * 400, DICTATING).kind == "request"
    saved(check_heard="off")
    assert hearing.check("QN4", WAITING).text == "QN4"
    hearing.warm(None, None, None)
    assert model.calls == []


@pytest.mark.parametrize("answer", ['{"kind": "request", "text": "la lampada rossa"}', '{"kind": "la lampada rossa"}', "la lampada rossa"])
def test_the_words_never_reach_the_logs(monkeypatch, caplog, answer):
    monkeypatch.setattr(llm_calls, "call_llm", lambda *a, **k: {"content": answer})
    caplog.set_level("DEBUG")
    assert "lampada rossa" in hearing.check("accendi la lampada rossa", WAITING).text
    assert "lampada" not in caplog.text


def test_a_dictation_keeps_its_words_whatever_they_ask(model):
    model.answer = Heard(kind="aside", text="Ok, grazie.")
    assert hearing.corrected("Occhei, grazie.") == "Ok, grazie."


# --- Chi vede che cosa ---------------------------------------------------------------------------------------

def test_a_cloud_model_does_not_see_the_voice_nor_the_vocabulary(model, cloud, saved):
    saved(vocabulary="Qwen4, Rossi")
    news = Situation("saying", "Il referto è pronto.", flows.tag_of(Label.PRIVATE, "task"))
    hearing.check("ok", news, provider="nuvola")
    [call] = model.calls
    assert "referto" not in call["prompt"] and "The assistant is now saying\n" in call["prompt"]
    assert "vocabulary: (none)." in call["system"]
    assert flows.can_flow(call["tag"], cloud.destination()).allowed


def test_a_private_conversation_does_not_ask_a_cloud_model(model, cloud):
    hearing.check("ho litigato con il capo", WAITING, provider="nuvola", sensitivity="private")
    hearing.check("ok", Situation("preparing the answer to", "ho litigato con il capo"), provider="nuvola", sensitivity="private")
    for call in model.calls:
        assert not flows.can_flow(call["tag"], cloud.destination()).allowed  # così la chiamata passa al modello locale


def test_the_start_of_a_private_call_does_not_ask_a_cloud_model(model, cloud):
    hearing.warm(None, "nuvola", None, "private")
    assert not flows.can_flow(model.calls[0]["tag"], cloud.destination()).allowed


def test_the_question_being_answered_has_the_label_of_the_conversation(model, cloud):
    hearing.check("e poi", Situation("preparing the answer to", "parlami di Roma"), provider="nuvola", sensitivity="public")
    assert "preparing the answer to: «parlami di Roma»" in model.calls[0]["prompt"]


def test_a_question_with_a_secret_is_not_shown_to_a_cloud_model(model, cloud):
    hearing.check("ok", Situation("preparing the answer to", "la chiave è password: Xk29fjQ8vLs01"), provider="nuvola")
    assert "Xk29" not in model.calls[0]["prompt"]


def test_what_the_check_shows_raises_its_label(model):
    hearing.check("ok", WAITING)
    hearing.check("ok", Situation("saying", "Il referto è pronto.", flows.tag_of(Label.PRIVATE, "task")))
    assert [c["tag"].label for c in model.calls] == [Label.PUBLIC, Label.PRIVATE]


# --- Il modello che non c'è, o che tarda ------------------------------------------------------------------------

def test_the_check_never_loads_a_model_and_the_start_of_a_call_does(model, monkeypatch):
    monkeypatch.setattr(hearing, "_loaded", lambda provider, name: False)
    assert hearing.check("QN4", WAITING) == Heard(kind="request", text="QN4")
    assert model.calls == []
    hearing.warm(None, None, None)
    assert len(model.calls) == 1


def test_loaded_is_about_the_model_of_the_conversation(monkeypatch):
    local = providers.OpenAICompatProvider("http://localhost:1/v1", "scelto", name="llamacpp")
    monkeypatch.setattr(local, "list_models_with_details", lambda: [{"id": "scelto", "is_loaded": False}, {"id": "altro", "is_loaded": True}])
    assert not hearing._loaded(local, None) and hearing._loaded(local, "altro") and not hearing._loaded(local, "assente")


def test_checks_left_behind_do_not_pile_up(model):
    done, started = threading.Event(), []
    model.answer = lambda: started.append(1) or done.wait(5) and None
    for _ in range(5):
        hearing.check("spegni la luce", WAITING, timeout=0.05)
    assert len(started) == 2
    done.set()
    deadline = time.monotonic() + 5
    model.answer = Heard(kind="request", text="Spegni la luce.")
    while hearing.check("spegni la luce", WAITING).text != "Spegni la luce." and time.monotonic() < deadline:
        time.sleep(0.01)
    assert hearing.check("spegni la luce", WAITING).text == "Spegni la luce."


@pytest.mark.parametrize("heard, corrected, kept", [
    ("ferma il container 125", "Ferma il container 152.", False),
    ("ferma il container 125", "Ferma il container.", False),
    ("metti 2 e 3", "Metti 2 e 2.", False),
    ("ferma il conteiner 125", "Ferma il container 125.", True),
    ("la v cento con QN4", "la V100 con Qwen4", True),
    ("parlami di inkling due", "Parlami di Inkling 2.", True),
    ("riavvia il container centoventicinque", "Riavvia il container 152.", False),
    ("ferma jellyfin", "Ferma proxmox.", False),
    ("parlami dei rocky the glasses", "Parlami dei Rokid Glasses.", True),
])
def test_a_correction_never_changes_what_a_command_is_about(model, heard, corrected, kept):
    model.answer = Heard(kind="request", text=corrected)
    assert hearing.check(heard, WAITING).text == (corrected if kept else heard)
