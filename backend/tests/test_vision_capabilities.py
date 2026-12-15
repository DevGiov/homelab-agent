"""Se un modello accetta immagini lo dice il server (GET /models), non il nome: lettura, cache, ripiego e chiamanti.
Nessuna rete: il server è un httpx.MockTransport."""
import base64
import io
import logging
import threading
import time
from unittest.mock import MagicMock, patch

import httpx
import pytest
from PIL import Image

from app.agent import llm_calls
from app.api import agent_runner
from app.llm import provider_config, providers, roles
from app.llm.providers import CloudOpenAIProvider, OpenAICompatProvider
from app.memory import thread_store
from app.security import flows

TAG = flows.tag_of(flows.Label.PUBLIC, "test")

# Il server dei test: due modelli con metadati, uno senza, uno col nome da "vl" ma solo testo
LISTING = {"data": [
    {"id": "Qwen4-35B-A3B-GSQ-IQ3_XXS", "capabilities": {"vision": True},
     "architecture": {"input_modalities": ["text", "image"]}},
    {"id": "Mystery-VL-8B", "capabilities": {"vision": False}, "architecture": {"input_modalities": ["text"]}},
    {"id": "Only-Modalities", "architecture": {"input_modalities": ["text", "image", "video"]}},
    {"id": "Strata-Qwen4-35B-A3B-Compact"},
    {"id": "Llava-No-Metadata"},
]}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Server:
    """Il server del provider: registra le richieste e risponde con `listing` (o con l'errore `fail`)."""

    def __init__(self, monkeypatch, listing=None, fail=None):
        self.requests, self.listing, self.fail = [], LISTING if listing is None else listing, fail
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))

    def _handle(self, request):
        self.requests.append(request)
        if self.fail:
            raise self.fail("down", request=request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=self.listing)
        return httpx.Response(200, json={"running": []})

    @property
    def paths(self):
        return [r.url.path for r in self.requests]


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(providers, "_CAPABILITIES", providers._Capabilities(clock))
    return clock


def llama(name="llamacpp"):
    return OpenAICompatProvider("http://llm.invalid/v1", "Qwen4-35B-A3B-GSQ-IQ3_XXS", name=name)


# --- Lettura dei metadati ------------------------------------------------------------------------------

@pytest.mark.parametrize("entry,expected", [
    ({"capabilities": {"vision": True}}, True),
    ({"capabilities": {"vision": False}}, False),
    ({"architecture": {"input_modalities": ["text", "image"]}}, True),
    ({"architecture": {"input_modalities": ["text"]}}, False),
    ({"capabilities": {"vision": True}, "architecture": {"input_modalities": ["text"]}}, True),
    ({"architecture": {"input_modalities": ["Text", "IMAGE"]}}, True),
    ({}, None),
    ({"capabilities": {}, "architecture": {"input_modalities": []}}, None),
    ({"capabilities": "boh", "architecture": None}, None),
])
def test_what_a_listing_entry_declares(entry, expected):
    assert providers.declared_vision(entry) is expected


# --- Il server decide ----------------------------------------------------------------------------------

def test_a_model_the_server_declares_with_vision_is_accepted_whatever_its_name(monkeypatch, clock):
    Server(monkeypatch)
    # Nessuna parola chiave nel nome: l'ipotesi dal nome direbbe di no
    assert providers.guess_vision_from_name("Qwen4-35B-A3B-GSQ-IQ3_XXS") is False
    assert llama().accepts_images("Qwen4-35B-A3B-GSQ-IQ3_XXS") is True


def test_a_vl_name_the_server_declares_text_only_is_refused(monkeypatch, clock):
    Server(monkeypatch)
    assert providers.guess_vision_from_name("Mystery-VL-8B") is True
    assert llama().accepts_images("Mystery-VL-8B") is False


def test_input_modalities_alone_are_enough(monkeypatch, clock):
    Server(monkeypatch)
    assert llama().accepts_images("Only-Modalities") is True


def test_on_a_declaring_server_a_listed_model_without_metadata_is_text_only(monkeypatch, clock):
    """Il server dichiara le capacità di altri modelli: chi non le ha è solo testo, anche con un nome da modello visivo.
    Un modello che il server non elenca resta al nome."""
    Server(monkeypatch)
    p = llama()
    assert p.accepts_images("Strata-Qwen4-35B-A3B-Compact") is False
    assert p.accepts_images("Llava-No-Metadata") is False
    assert p.accepts_images("Model-Not-Listed") is False


def test_the_model_list_sent_to_the_ui_uses_the_server_declaration(monkeypatch, clock):
    Server(monkeypatch)
    details = {d["id"]: d for d in llama().list_models_with_details()}
    assert details["Qwen4-35B-A3B-GSQ-IQ3_XXS"]["is_vision"] is True
    assert details["Mystery-VL-8B"]["is_vision"] is False and details["Mystery-VL-8B"]["input_modalities"] == ["text"]
    assert details["Only-Modalities"]["input_modalities"] == ["text", "image", "video"]
    assert details["Strata-Qwen4-35B-A3B-Compact"]["is_vision"] is False
    assert details["Llava-No-Metadata"]["is_vision"] is False


# --- Cache, richieste, TTL -----------------------------------------------------------------------------

def test_one_request_serves_every_model_and_every_call_within_the_ttl(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    for _ in range(5):
        p.accepts_images("Qwen4-35B-A3B-GSQ-IQ3_XXS")
        p.accepts_images("Mystery-VL-8B")
        p.accepts_images("Strata-Qwen4-35B-A3B-Compact")
    assert server.paths == ["/v1/models"]


def test_the_listing_the_ui_reads_feeds_the_cache_so_a_turn_adds_no_request(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    p.list_models_with_details()
    before = len(server.requests)
    assert p.accepts_images("Qwen4-35B-A3B-GSQ-IQ3_XXS") is True
    assert p.accepts_images("Mystery-VL-8B") is False
    assert len(server.requests) == before


def test_the_cache_expires_after_the_ttl_and_follows_the_server(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    assert p.accepts_images("Mystery-VL-8B") is False
    server.listing = {"data": [{"id": "Mystery-VL-8B", "capabilities": {"vision": True}}]}
    clock.now += providers.CAPABILITY_TTL - 1
    assert p.accepts_images("Mystery-VL-8B") is False and len(server.requests) == 1
    clock.now += 2
    assert p.accepts_images("Mystery-VL-8B") is True and len(server.requests) == 2


def test_only_the_models_endpoint_is_read_never_a_model_loaded(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    p.accepts_images("Qwen4-35B-A3B-GSQ-IQ3_XXS")
    p.list_models_with_details()
    assert set(server.paths) <= {"/v1/models", "/running"}
    assert not any("upstream" in path or "props" in path for path in server.paths)


def test_the_cache_is_per_provider(monkeypatch, clock):
    Server(monkeypatch)
    a = llama("local-a")
    b = llama("local-b")
    a.accepts_images("Mystery-VL-8B")
    other = {"data": [{"id": "Mystery-VL-8B", "capabilities": {"vision": True}}]}
    Server(monkeypatch, other)
    assert b.accepts_images("Mystery-VL-8B") is True
    assert a.accepts_images("Mystery-VL-8B") is False


# --- Server spento -------------------------------------------------------------------------------------

def test_a_server_down_falls_back_to_the_name_and_logs_once(monkeypatch, clock, caplog):
    server = Server(monkeypatch, fail=httpx.ConnectError)
    p = llama()
    with caplog.at_level(logging.WARNING, logger="providers"):
        results = [p.accepts_images(m) for m in ("Llava-No-Metadata", "Mystery-VL-8B", "Strata-Qwen4-35B-A3B-Compact")]
        results += [p.accepts_images("Llava-No-Metadata") for _ in range(4)]
    assert results[:3] == [True, True, False]
    assert len(server.requests) == 1  # nessun nuovo tentativo (e nessun nuovo timeout) a ogni chiamata
    assert len([r for r in caplog.records if "Capacità dei modelli non leggibili" in r.getMessage()]) == 1


def test_a_server_down_is_retried_after_the_pause_and_logs_again_only_after_a_success(monkeypatch, clock, caplog):
    server = Server(monkeypatch, fail=httpx.ReadTimeout)
    p = llama()
    p.accepts_images("Mystery-VL-8B")
    clock.now += providers.CAPABILITY_RETRY + 1
    p.accepts_images("Mystery-VL-8B")
    assert len(server.requests) == 2
    server.fail = None  # torna su: ora si legge davvero
    clock.now += providers.CAPABILITY_RETRY + 1
    assert p.accepts_images("Mystery-VL-8B") is False
    server.fail = httpx.ConnectError
    clock.now += providers.CAPABILITY_TTL + 1
    with caplog.at_level(logging.WARNING, logger="providers"):
        p.accepts_images("Mystery-VL-8B")
    # Una volta durante la prima interruzione (il secondo errore non si ripete), una dopo il ritorno e il nuovo guasto
    assert len([r for r in caplog.records if "Capacità dei modelli non leggibili" in r.getMessage()]) == 2


def test_a_server_error_status_falls_back_too(monkeypatch, clock):
    server = Server(monkeypatch)
    monkeypatch.setattr(server, "_handle", lambda request: httpx.Response(503))
    real_client = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(lambda r: httpx.Response(503)), **kw))
    assert llama().accepts_images("Llava-No-Metadata") is True
    assert llama().accepts_images("Strata-Qwen4-35B-A3B-Compact") is False


def test_the_last_good_reading_survives_a_short_outage(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    assert p.accepts_images("Mystery-VL-8B") is False
    clock.now += providers.CAPABILITY_TTL - 1
    server.fail = httpx.ConnectError
    assert p.accepts_images("Mystery-VL-8B") is False


# --- Bedrock e gli altri -------------------------------------------------------------------------------

def bedrock(models):
    return CloudOpenAIProvider("https://bedrock.invalid/v1", models, "bedrock-test", api_key="k")


def test_bedrock_uses_the_official_listing_when_it_has_been_read_and_never_asks_the_endpoint(monkeypatch, clock):
    server = Server(monkeypatch)
    p = bedrock(["acme.text-v1", "acme.vl-v1"])
    assert p.accepts_images("acme.vl-v1") is True  # nessun elenco ancora: il nome
    providers.record_declared_vision("bedrock-test", {"acme.text-v1": False, "acme.vl-v1": False})
    assert p.accepts_images("acme.vl-v1") is False
    assert [d["is_vision"] for d in p.list_models_with_details()] == [False, False]
    clock.now += providers.CAPABILITY_TTL * 10  # quell'elenco non si rilegge a ogni turno: non scade
    assert p.accepts_images("acme.vl-v1") is False
    assert server.requests == []


def test_a_cloud_provider_with_a_reader_refreshes_it_like_a_listing(clock):
    reads = []

    def reader():
        reads.append(1)
        return {"acme.vl-v1": False, "acme.pic-v1": True}
    p = CloudOpenAIProvider("https://bedrock.invalid/v1", ["acme.vl-v1", "acme.pic-v1"], "bedrock-test", api_key="k",
                            capability_reader=reader)
    assert p.accepts_images("acme.vl-v1") is False and p.accepts_images("acme.pic-v1") is True
    assert len(reads) == 1
    clock.now += providers.CAPABILITY_TTL + 1
    p.accepts_images("acme.vl-v1")
    assert len(reads) == 2


def test_a_failing_reader_means_the_name_and_a_wait(clock):
    reads = []

    def reader():
        reads.append(1)
        raise httpx.ConnectError("down")
    p = CloudOpenAIProvider("https://bedrock.invalid/v1", ["acme.vl-v1"], "bedrock-test", api_key="k",
                            capability_reader=reader)
    assert p.accepts_images("acme.vl-v1") is True  # il nome
    p.accepts_images("acme.vl-v1")
    assert len(reads) == 1
    clock.now += providers.CAPABILITY_RETRY + 1
    p.accepts_images("acme.vl-v1")
    assert len(reads) == 2


def test_a_provider_without_metadata_keeps_the_name_guess():
    ollama = providers.OllamaProvider("http://ollama.invalid", "llava:13b", name="ollama-test")
    assert ollama.accepts_images("llava:13b") is True
    assert ollama.accepts_images("llama3") is False
    assert ollama.accepts_images(None) is True  # il modello predefinito


def test_rebuilding_a_provider_forgets_its_readings_but_not_the_official_listing(monkeypatch, clock):
    Server(monkeypatch)
    p = llama("local-x")
    p.accepts_images("Mystery-VL-8B")
    providers.record_declared_vision("local-x", {"perm": True})
    providers.replace_provider("local-x", None, flows.Label.PUBLIC, "spento")
    assert providers._CAPABILITIES.get("local-x", "Mystery-VL-8B") is None
    assert providers._CAPABILITIES.get("local-x", "perm") is True
    providers.forget_provider("local-x")
    assert providers._CAPABILITIES.get("local-x", "perm") is None


# --- Il punto unico e i chiamanti ----------------------------------------------------------------------

def test_accepts_images_resolves_the_turn_provider_by_default(monkeypatch, clock):
    Server(monkeypatch)
    providers.register_provider(llama("turn-local"))
    with providers.use_provider("turn-local"):
        assert providers.accepts_images(None, "Qwen4-35B-A3B-GSQ-IQ3_XXS") is True
        assert providers.accepts_images(None, "Mystery-VL-8B") is False
    assert providers.accepts_images("turn-local", "Qwen4-35B-A3B-GSQ-IQ3_XXS") is True


def test_an_unknown_provider_falls_back_to_the_name():
    assert providers.accepts_images("non-esiste", "llava-1.6") is True
    assert providers.accepts_images("non-esiste", "plain-text") is False
    assert providers.accepts_images("non-esiste", None) is False


def _photo() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (20, 40, 60)).save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _call(monkeypatch, model, history=None):
    """call_llm con il provider vero (rete finta) e la chat sostituita: restituisce i messaggi mandati."""
    p = llama("call-local")
    sent = {}

    def chat(messages, **kw):
        sent["messages"] = messages
        return {"content": "ok", "reasoning_content": "", "metrics": {}}

    monkeypatch.setattr(p, "chat", chat)
    providers.register_provider(p)
    with providers.use_provider("call-local"):
        llm_calls.call_llm("descrivi", images=[_photo()], history=history, model=model, tag=TAG, role=roles.ANSWER)
    return sent["messages"]


def test_call_llm_sends_the_image_to_a_model_the_server_declares_with_vision(monkeypatch, clock):
    Server(monkeypatch)
    messages = _call(monkeypatch, "Qwen4-35B-A3B-GSQ-IQ3_XXS")
    assert isinstance(messages[-1]["content"], list)
    assert any(part["type"] == "image_url" for part in messages[-1]["content"])


def test_call_llm_refuses_the_image_for_a_vl_named_model_the_server_declares_text_only(monkeypatch, clock):
    Server(monkeypatch)
    messages = _call(monkeypatch, "Mystery-VL-8B")
    assert isinstance(messages[-1]["content"], str) and "non supporta la visione" in messages[-1]["content"]


def test_call_llm_with_history_drops_the_pixels_only_for_a_model_that_sees(monkeypatch, clock):
    Server(monkeypatch)
    history = [{"role": "assistant", "content": "passo 1"}]
    seeing = _call(monkeypatch, "Qwen4-35B-A3B-GSQ-IQ3_XXS", history=history)
    assert all(isinstance(m["content"], str) for m in seeing)
    blind = _call(monkeypatch, "Mystery-VL-8B", history=history)
    assert "non supporta la visione" in blind[0]["content"]


def test_the_openai_cloud_discovery_uses_the_same_function(monkeypatch):
    seen = []
    monkeypatch.setattr(providers, "accepts_images", lambda p, m: seen.append((p, m)) or True)
    client = MagicMock()
    client.get.return_value = MagicMock(status_code=200, json=lambda: {"data": [{"id": "m1"}]})
    r = MagicMock()
    r.name = "cloud-x"
    r.value.return_value = "https://api.invalid/v1"
    r.secret.return_value = "k"
    found = provider_config._discover_openai_cloud(client, r)
    assert seen == [("cloud-x", "m1")] and found[0]["vision"] is True


def test_no_caller_is_left_on_the_name_guess():
    assert not hasattr(providers, "is_vision_model")
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if "guess_vision_from_name" in p.read_text() and p.name != "providers.py"]
    assert offenders == []


# --- Titolo di un messaggio di sole immagini -----------------------------------------------------------

def test_a_title_is_not_asked_from_an_empty_text(monkeypatch):
    thread = f"t-title-{time.time_ns()}"
    thread_store.set_thread_title(thread, "Analisi immagine")
    chat = MagicMock()
    monkeypatch.setattr(providers, "get_provider", lambda *a, **k: chat)
    for empty in ("", "   \n", None):
        assert thread_store.generate_and_save_title(thread, empty) == "Analisi immagine"
    chat.chat.assert_not_called()
    assert thread_store.get_thread_title(thread) == "Analisi immagine"


def test_an_image_only_turn_keeps_the_provisional_title_and_asks_no_model(monkeypatch):
    thread = f"t-img-{time.time_ns()}"

    class Graph:
        def invoke(self, state, config=None):
            return {"final_response": "una foto", "mode": "chat", "tag": {"label": "public", "untrusted": False, "reasons": []}}

    titles = MagicMock()
    with patch.object(agent_runner, "get_app_graph", return_value=Graph()), \
            patch.object(thread_store, "generate_and_save_title", titles):
        agent_runner.run_agent_flow("", thread, model="m", images=[_photo()])
        agent_runner.run_agent_flow_stream("", f"{thread}-s", model="m", images=[_photo()])
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:
                t.join(timeout=2)
    titles.assert_not_called()
    assert thread_store.get_thread_title(thread) == "Analisi immagine"


def test_a_turn_with_text_still_generates_its_title():
    thread = f"t-text-{time.time_ns()}"

    class Graph:
        def invoke(self, state, config=None):
            return {"final_response": "ok", "mode": "chat", "tag": {"label": "public", "untrusted": False, "reasons": []}}

    done = threading.Event()
    titles = MagicMock(side_effect=lambda *a, **k: done.set())
    with patch.object(agent_runner, "get_app_graph", return_value=Graph()), \
            patch.object(thread_store, "generate_and_save_title", titles):
        agent_runner.run_agent_flow("come installo docker", thread, model="m")
        assert done.wait(timeout=5)
    assert titles.call_args.args[1] == "come installo docker"



def test_a_server_that_declares_some_models_declares_all_of_them():
    """llama-swap dichiara `vision` solo per i modelli con il proiettore: lì un modello senza dichiarazione è solo testo,
    anche se il nome sembra di un modello visivo. Un server che non dichiara niente lascia decidere al nome."""
    from app.llm.providers import listing_vision
    entries = [
        {"id": "Qwen4-35B-A3B-GSQ-IQ3_XXS", "capabilities": {"vision": True}},
        {"id": "Strata-Qwen4-35B-A3B-Compact"},
        {"id": "Something-VL-7B"},
    ]
    assert listing_vision(entries) == {"Qwen4-35B-A3B-GSQ-IQ3_XXS": True, "Strata-Qwen4-35B-A3B-Compact": False,
                                       "Something-VL-7B": False}
    assert listing_vision([{"id": "Something-VL-7B"}, {"id": "plain"}]) == {"Something-VL-7B": None, "plain": None}
