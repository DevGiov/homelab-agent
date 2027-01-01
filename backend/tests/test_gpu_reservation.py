"""La GPU occupata da un gioco: il turno dell'utente passa al cloud se può, il resto aspetta o resta fermo."""
import threading
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent import background_gate, llm_calls
from app.agent.stream_session import StreamSession, current_session_var
from app.llm import costs, gpu_reservation, model_availability, providers
from app.llm.llm_errors import user_message
from app.llm.providers import CloudOpenAIProvider, LLMUnavailableError, OpenAICompatProvider
from app.security.flows import PUBLIC_TAG, Label, Tag
from app.tasks import gate

PRIVATE_TAG = Tag(Label.PRIVATE, False, ("memoria",))
MESSAGE = "GPU occupata da una sessione di gioco"


def _availability(active=True, blocked=("grande",)):
    return {"reservation": {"active": active, "message": MESSAGE, "app": "Gioco", "since": 100.0},
            "models": {m: {"available": False, "reason": MESSAGE} for m in blocked}}


@pytest.fixture
def world(monkeypatch):
    """Un provider locale predefinito, un cloud `internal`, un turno dell'utente in corso e un watchdog finto."""
    local = OpenAICompatProvider("http://llama.invalid/v1", "grande", providers.fallback_provider_name(), llama_cpp=True)
    cloud = CloudOpenAIProvider("https://cloud.example/v1", ["nuvola-1"], "nuvola", api_key="finta", region="")
    cloud.clearance = Label.INTERNAL
    monkeypatch.setattr(providers, "_PROVIDERS", {local.name: local, "nuvola": cloud})
    monkeypatch.setattr(providers, "_LOADED", True)
    state = {"body": _availability()}

    def fetch():
        model_availability._reservation = state["body"]["reservation"]
        return state["body"]["models"]

    monkeypatch.setattr(model_availability, "_fetch", fetch)
    monkeypatch.setattr(model_availability, "CACHE_TTL_S", 0.0)
    monkeypatch.setattr(costs, "ceiling_reached", lambda name: state.get("over", False))
    model_availability.clear_cache()
    session = StreamSession("conversazione")
    token = current_session_var.set(session)
    yield state, local, cloud
    current_session_var.reset(token)
    model_availability.clear_cache()


def test_the_users_turn_goes_to_the_cloud_and_says_so(world):
    _, local, cloud = world
    choice = llm_calls.choose_provider("grande", PUBLIC_TAG)
    assert (choice.provider, choice.model, choice.fallback, choice.origin) == (cloud, None, "gpu", local.name)


def test_nothing_changes_without_a_game_or_for_a_model_of_another_gpu(world):
    state, local, _ = world
    assert llm_calls.choose_provider("piccolo", PUBLIC_TAG).provider is local
    # Lo stesso modello bloccato per la memoria, senza un gioco: resta il rifiuto di sempre, nessuna spesa
    state["body"] = _availability(active=False)
    choice = llm_calls.choose_provider("grande", PUBLIC_TAG)
    assert choice.provider is local and choice.fallback is None


def test_private_data_never_goes_to_the_cloud(world):
    with pytest.raises(LLMUnavailableError, match="non può ricevere") as error:
        llm_calls.choose_provider("grande", PRIVATE_TAG)
    assert MESSAGE in str(error.value)
    # In chat arriva così com'è: «riprova tra poco» direbbe una cosa falsa
    assert user_message(error.value.kind, str(error.value)) == str(error.value)


def test_the_spending_ceiling_holds(world):
    world[0]["over"] = True
    with pytest.raises(LLMUnavailableError, match="tetto di spesa"):
        llm_calls.choose_provider("grande", PUBLIC_TAG)


def test_without_a_cloud_the_turn_says_why(world, monkeypatch):
    monkeypatch.setattr(providers, "_PROVIDERS", {world[1].name: world[1]})
    with pytest.raises(LLMUnavailableError, match="non c'è un modello cloud"):
        llm_calls.choose_provider("grande", PUBLIC_TAG)
    assert gpu_reservation.view()["cloud"] is None


def test_only_a_turn_the_user_waits_for_can_spend(world):
    _, local, _ = world
    token = gate.task_id_var.set("t-1")
    try:
        assert llm_calls.choose_provider("grande", PUBLIC_TAG).provider is local
    finally:
        gate.task_id_var.reset(token)
    with patch.object(llm_calls.user_roles, "current", return_value=object()):
        assert llm_calls.choose_provider("grande", PUBLIC_TAG).provider is local
    assert llm_calls.choose_provider("grande", PUBLIC_TAG, allow_fallback=False).provider is local
    current_session_var.set(None)
    assert llm_calls.choose_provider("grande", PUBLIC_TAG).provider is local


def test_the_recalled_memory_is_what_the_cloud_can_receive(world):
    state, _, cloud = world
    assert llm_calls.recall_destination().id == cloud.destination().id
    state["body"] = _availability(active=False, blocked=())
    assert llm_calls.recall_destination() is None


def test_the_chosen_cloud_is_used(world, monkeypatch):
    other = CloudOpenAIProvider("https://altro.example/v1", ["altro-1"], "altra", api_key="finta", region="")
    monkeypatch.setitem(providers._PROVIDERS, "altra", other)
    assert gpu_reservation.cloud().name == "nuvola"
    monkeypatch.setitem(providers._SETTINGS, "busy_provider", "altra")
    assert gpu_reservation.cloud() is other


def test_background_work_waits_for_the_end_of_the_game(world, monkeypatch):
    state, _, _ = world
    monkeypatch.setattr(gpu_reservation, "POLL_S", 0.01)
    done = threading.Event()
    background_gate.run_when_idle(done.set, name="prova", max_wait=0.0)
    assert not done.wait(0.2)
    state["body"] = _availability(active=False, blocked=())
    assert done.wait(2)


def test_the_page_can_ask_who_has_the_gpu(world):
    from app.api.main import api
    from app.core.config import settings
    client = TestClient(api, headers={"X-API-Key": settings.api_secret_key or ""})
    body = client.get("/v1/models/gpu").json()
    assert body == {"busy": True, "message": MESSAGE, "app": "Gioco", "since": 100.0, "cloud": {"provider": "nuvola", "model": "nuvola-1"}}
    world[0]["body"] = _availability(active=False, blocked=())
    assert client.get("/v1/models/gpu").json() == {"busy": False}


def test_the_real_answer_of_the_watchdog_is_read(monkeypatch):
    import httpx
    real = httpx.Client
    monkeypatch.setattr(model_availability.limits_config, "watchdog_url", lambda: "http://watchdog.invalid")
    monkeypatch.setattr(model_availability.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_availability())), **kw))
    model_availability.clear_cache()
    try:
        assert gpu_reservation.current()["app"] == "Gioco"
    finally:
        model_availability.clear_cache()
