"""Il corpo di un errore del server può ripetere la richiesta: per le parole ascoltate e i lavori di fondo nei log, nel
motivo e nelle metriche vanno solo stato e tipo. Nessuna rete: httpx.MockTransport."""
import json
import logging

import httpx
import pytest

from app.llm import providers, roles
from app.llm.reasoning import resolve
from app.security import flows
from app.security.flows import Label
from app.tasks import gate

SAID = "frase zafferano"
BODY = {"error": {"type": "server_error", "code": 500, "message": f"cannot parse: {SAID}"}}
TAG = flows.tag_of(Label.PRIVATE, "prova")


@pytest.fixture
def server(monkeypatch):
    """Il server risponde con `handler`; restituisce le chiamate registrate nelle metriche."""
    real_client = httpx.Client
    state = {"handler": lambda request: httpx.Response(500, json=BODY), "errors": []}
    transport = httpx.MockTransport(lambda request: state["handler"](request))
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    monkeypatch.setattr(providers, "record_llm_call", lambda **call: state["errors"].append(call["error"]))
    return state


def local(llama_cpp=False):
    provider = providers.OpenAICompatProvider("http://localhost:1/v1", "m", name="prova", llama_cpp=llama_cpp)
    provider.clearance = Label.PRIVATE
    return provider


def ollama():
    provider = providers.OllamaProvider("http://localhost:1", "m", name="prova-ollama")
    provider.clearance = Label.PRIVATE
    return provider


def cloud():
    provider = providers.CloudOpenAIProvider("https://api.example.com/v1", ["m"], "prova-cloud", api_key="k")
    provider.clearance = Label.PRIVATE
    return provider


def chat(provider, role, caplog, background=False):
    token = gate.background_var.set(lambda: False) if background else None
    try:
        with caplog.at_level(logging.DEBUG, logger="providers"):
            return provider.chat([{"role": "user", "content": SAID}], tag=TAG, role=role,
                                 reasoning=resolve("m", "off"))
    finally:
        if token:
            gate.background_var.reset(token)


def raising(request):
    raise ValueError(f"risposta illeggibile: {SAID}")


def forbidden(request):
    return httpx.Response(403, json={"message": f"denied for {SAID}"})


QUIET = [(roles.GATE, False), (roles.EXTRACT, False), (roles.HEARING, False), (roles.ANSWER, True)]


@pytest.mark.parametrize("role, background", QUIET)
@pytest.mark.parametrize("make", [local, cloud])
def test_only_status_and_type_of_an_error_body(server, caplog, make, role, background):
    result = chat(make(), role, caplog, background)
    assert result["error"] == "HTTP 500 (server_error 500)"
    assert SAID not in caplog.text and SAID not in str(server["errors"])


def test_ollama_logs_no_body_either(server, caplog):
    chat(ollama(), roles.HEARING, caplog)
    assert "status 500" in caplog.text and SAID not in caplog.text


@pytest.mark.parametrize("make", [local, ollama])
def test_an_exception_says_only_its_type(server, caplog, make):
    server["handler"] = raising
    result = chat(make(), roles.HEARING, caplog)
    assert "ValueError" in caplog.text and SAID not in caplog.text
    assert SAID not in str(result) and SAID not in str(server["errors"])


def test_a_cloud_refusal_keeps_no_text_in_the_catalogue(server, caplog):
    server["handler"] = forbidden
    provider = cloud()
    result = chat(provider, roles.HEARING, caplog)
    assert SAID not in json.dumps([result, provider.list_models_with_details(), server["errors"]]) + caplog.text


def test_any_other_call_still_logs_what_the_server_said(server, caplog):
    chat(local(), roles.ANSWER, caplog)
    assert SAID in caplog.text
