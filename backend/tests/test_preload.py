"""Il modello caricato quando l'utente comincia a scrivere (app.llm.preload). Valori inventati."""
import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.llm import preload, providers


class Server:
    local_gpu = True

    def __init__(self, *loaded, **fields):
        self.asked = []
        self.entries = [{"id": m, "is_loaded": m in loaded, "is_persistent": m == "piccolo", **fields} for m in ("grande", "altro", "piccolo")]

    def effective_model(self, model=None):
        return model or "grande"

    def list_models_with_details(self):
        return self.entries

    def load_model(self, model):
        self.asked.append(model)
        return {"status": "ok", "detail": "loading"}


@pytest.fixture
def use(monkeypatch):
    def _use(server):
        monkeypatch.setattr(providers, "require_provider", lambda name: name or "locale")
        monkeypatch.setattr(providers, "get_provider", lambda name=None: server)
        return server
    return _use


@pytest.mark.parametrize("model,loaded", [(None, []), ("altro", []), ("loaded", []), (None, ["piccolo"])])
def test_a_free_gpu_loads_the_model_of_the_turn(use, model, loaded):
    server = use(Server(*loaded))
    assert preload.preload(None, model) == "loading"
    assert server.asked == ["altro" if model == "altro" else "grande"]


@pytest.mark.parametrize("server,model,expected", [
    (Server("grande"), None, "ready"), (Server("altro"), "loaded", "ready"),
    (Server("altro"), None, "busy"),                          # il modello di qualcun altro non si toglie
    (Server(available=False), None, "unavailable"), (Server(would_block=True), None, "unavailable"),
    (Server(), "sconosciuto", "unavailable"),
])
def test_nothing_is_loaded_when_the_gpu_is_taken_or_the_model_cannot_run(use, server, model, expected):
    use(server)
    assert preload.preload(None, model) == expected and server.asked == []


def test_a_model_that_is_loading_counts_as_present(use):
    server = use(Server())
    server.entries[1]["is_loading"] = True
    assert preload.preload(None, None) == "busy" and server.asked == []


def test_a_cloud_provider_and_an_error_do_nothing(use, monkeypatch):
    server = use(Server())
    server.local_gpu = False
    assert preload.preload("cloud", None) == "not_local" and server.asked == []
    monkeypatch.setattr(providers, "require_provider", lambda name: (_ for _ in ()).throw(RuntimeError("giù")))
    assert preload.preload(None, None) == "unavailable"


def test_the_route_uses_the_model_of_the_conversation(use, monkeypatch):
    server = use(Server())
    monkeypatch.setattr("app.api.agent_runner.turn_selection", lambda thread, provider, model: ("locale", "altro" if thread == "t1" else model))
    client = TestClient(api)
    assert client.post("/v1/models/warm", json={"thread_id": "t1"}).json() == {"status": "loading"}
    assert client.post("/v1/models/warm", json={}).json() == {"status": "loading"} and server.asked == ["altro", "grande"]
