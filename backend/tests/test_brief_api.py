"""`POST /v1/brief`: riscrive il testo del campo senza salvare nulla. Il modello è sostituito; nessuna rete."""
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent.brief import Brief
from app.api.main import api
from app.llm.providers import LLMUnavailableError
from app.memory import thread_store
from app.security.flows import Label


@pytest.fixture
def client():
    thread_store.init_db()
    return TestClient(api)


@pytest.fixture
def thread():
    thread_id = f"brief-api-{time.time_ns()}"
    thread_store.save_user_message(thread_id, "crea prova.home.lab", user_msg_id="u0")
    thread_store.save_assistant_message(thread_id, {"response": "Creato prova.home.lab", "mode": "act"}, ast_msg_id="a0")
    yield thread_id
    thread_store.delete_thread_messages(thread_id)


@pytest.fixture
def improve():
    with patch("app.agent.brief.improve", return_value=Brief(prompt="Elimina il record prova.home.lab.")) as fn:
        yield fn


def test_the_rewrite_sees_the_conversation_and_saves_nothing(client, thread, improve):
    res = client.post("/v1/brief", json={"text": "eliminalo", "thread_id": thread, "sensitivity": "private"})
    assert res.json() == {"prompt": "Elimina il record prova.home.lab.", "question": None}
    sent = improve.call_args.kwargs
    assert "Creato prova.home.lab" in sent["conversation"]
    assert sent["tag"].label == Label.PRIVATE  # il livello scelto vale già per questa chiamata...
    assert thread_store.get_thread_sensitivity(thread) in (None, "public")  # ...ma non diventa della conversazione
    assert len(thread_store.get_history(thread)) == 2


def test_incognito_and_a_new_chat_have_no_conversation(client, thread, improve):
    for body in ({"thread_id": thread, "incognito": True}, {}):
        assert client.post("/v1/brief", json={"text": "eliminalo", **body}).status_code == 200
        assert improve.call_args.kwargs["conversation"] is None


def test_a_missing_fact_comes_back_as_a_question(client, improve):
    improve.return_value = Brief(prompt="Elimina", question="Che cosa?")
    assert client.post("/v1/brief", json={"text": "eliminalo"}).json()["question"] == "Che cosa?"


def test_errors_are_explained(client, improve):
    def code(**body):
        res = client.post("/v1/brief", json={"text": "x", **body})
        return res.status_code, res.json()["detail"]["code"]

    assert code(text="  ") == (422, "empty_text")
    assert code(provider="fantasma") == (409, "provider_disabled")
    improve.side_effect = LLMUnavailableError("timeout")
    assert code() == (502, "model_unavailable")
    improve.side_effect, improve.return_value = None, None
    assert code() == (502, "no_rewrite")
