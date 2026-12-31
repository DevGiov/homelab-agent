"""Un Ollama che non risponde si dice `error`, come gli altri provider: non è una risposta vuota del modello. Nessuna
rete: httpx.MockTransport."""
import json

import httpx
import pytest
from perception_fakes import T0, drain, obs, rows, setup, teardown

from app.llm import llm_errors, providers, roles
from app.perception import pipeline, store
from app.perception.contract import Observation
from app.security.flows import PUBLIC_TAG, Label


@pytest.fixture
def server(monkeypatch):
    """Ollama risponde con `handler`; restituisce le chiamate registrate nelle metriche."""
    real_client = httpx.Client
    state = {"handler": None, "recorded": []}
    transport = httpx.MockTransport(lambda request: state["handler"](request))
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    monkeypatch.setattr(providers, "record_llm_call", lambda **call: state["recorded"].append(call))
    return state


def down(request):
    raise httpx.ConnectError("Connection refused", request=request)


def slow(request):
    raise httpx.ReadTimeout("troppo", request=request)


def broken(request):
    raise httpx.RemoteProtocolError("chiuso", request=request)


def refusing(request):
    return httpx.Response(500, json={"error": "frase zafferano"})


def garbled(request):
    return httpx.Response(200, text="non è JSON")


def chat(stream):
    provider = providers.OllamaProvider("http://ollama.invalid", "m", name="ollama-err")
    return provider.chat([{"role": "user", "content": "x"}], tag=PUBLIC_TAG, role=roles.ANSWER,
                         stream_callback=(lambda event: None) if stream else None)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("handler, reason, kind, error_type", [
    (down, "connessione fallita", llm_errors.OVERLOADED, llm_errors.TYPE_CONNECTION),
    (slow, "timeout", llm_errors.OVERLOADED, llm_errors.TYPE_TIMEOUT),
    (broken, "chiuso", None, llm_errors.TYPE_CONNECTION),
    (refusing, "HTTP 500", llm_errors.OVERLOADED, "http_500"),
    (garbled, None, None, llm_errors.TYPE_OTHER),
])
def test_a_failed_call_says_so(server, handler, reason, kind, error_type, stream):
    server["handler"] = handler
    result = chat(stream)
    assert result["error"] == (reason or result["error"]) and result["error"] and result["content"] == ""
    assert result["error_kind"] == kind and server["recorded"][-1]["error_type"] == error_type


def lines(*items):
    return lambda request: httpx.Response(200, text="\n".join(json.dumps(x) for x in items))


def test_an_error_in_the_middle_of_a_stream_is_not_an_answer(server):
    server["handler"] = lines({"message": {"content": "Ecco"}}, {"error": "frase zafferano"})
    result = chat(True)
    assert result["error_kind"] == llm_errors.SERVER_ERROR and "zafferano" not in result["error"]
    assert (result["content"], result["partial_content"]) == ("", "Ecco")
    assert server["recorded"][-1]["error_type"] == llm_errors.TYPE_STREAM


def test_perception_keeps_what_it_heard_until_ollama_answers(server, monkeypatch):
    """Ollama spento non è una risposta non valida: il filtro lo segna come chiamata fallita e l'episodio resta, senza
    contare i tentativi."""
    setup(monkeypatch)
    try:
        monkeypatch.setattr(providers, "record_llm_call", lambda **call: None)
        ollama = providers.OllamaProvider("http://localhost:11434", "m", name="ollama-casa")
        ollama.clearance = Label.PRIVATE
        providers.register_provider(ollama)
        providers.set_provider_settings("fake-cloud", "ollama-casa")
        server["handler"] = down
        pipeline.ingest([Observation(**obs("a"))])
        drain(T0)
        assert store.last_error()["error"] == "LLMCallFailed"
        pipeline.episodes.close_all("test")
        for minute in (10, 16, 22, 28, 34):
            drain(T0.replace(minute=minute))
        assert [(e["state"], e["attempts"]) for e in rows("SELECT * FROM episodes")] == [("closed", 0)]
        assert store.last_error() == {**store.last_error(), "stage": "extract", "error": "LLMCallFailed"}
    finally:
        providers.forget_provider("ollama-casa")
        teardown()
