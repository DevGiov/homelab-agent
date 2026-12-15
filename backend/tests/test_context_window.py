"""La finestra di contesto di un modello (W23): letta dalla lista dei modelli del server con la cache delle capacità,
dalla tabella delle famiglie note per i provider cloud, sconosciuta altrimenti. Nessuna rete: il server è un
httpx.MockTransport."""
import httpx
import pytest

from app.llm import providers
from app.llm.providers import CloudOpenAIProvider, OpenAICompatProvider

QWEN = "Qwen4-35B-A3B-GSQ-IQ3_XXS"

LISTING = {"data": [
    {"id": QWEN, "context_length": 57344, "capabilities": {"vision": True}},
    {"id": "Other-Window", "context_window": 32768},
    {"id": "Server-Meta", "meta": {"n_ctx": 16384}},
    {"id": "Both", "context_length": 8192, "context_window": 4096, "meta": {"n_ctx": 2048}},
    {"id": "Window-And-Meta", "context_window": 4096, "meta": {"n_ctx": 2048}},
    {"id": "Bad-Values", "context_length": "57344", "context_window": True, "meta": {"n_ctx": 0}},
    {"id": "No-Window"},
]}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Server:
    def __init__(self, monkeypatch, listing=None, fail=False):
        self.requests, self.listing, self.fail = [], LISTING if listing is None else listing, fail
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))

    def _handle(self, request):
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("down", request=request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=self.listing)
        return httpx.Response(200, json={"running": []})


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    clock.now = 1000.0
    monkeypatch.setattr(providers, "_CAPABILITIES", providers._Capabilities(clock))
    return clock


def llama(name="llamacpp-ctx"):
    return OpenAICompatProvider("http://llm.invalid/v1", QWEN, name=name)


# --- Lettura di una voce -------------------------------------------------------------------------------

@pytest.mark.parametrize("entry,expected", [
    ({"context_length": 57344}, 57344),
    ({"context_window": 32768}, 32768),
    ({"meta": {"n_ctx": 16384}}, 16384),
    ({"context_length": 8192, "context_window": 4096, "meta": {"n_ctx": 2048}}, 8192),  # l'ordine: length, window, n_ctx
    ({"context_window": 4096, "meta": {"n_ctx": 2048}}, 4096),
    ({"context_length": 0, "context_window": 4096}, 4096),  # uno zero non è una finestra: si passa al campo dopo
    ({"context_length": 4096.0}, 4096),
    ({"context_length": 4096.5}, None),
    ({"context_length": "4096"}, None),
    ({"context_length": True}, None),
    ({"meta": "boh"}, None),
    ({}, None),
])
def test_what_a_listing_entry_declares(entry, expected):
    assert providers.declared_context_window(entry) == expected


def test_listing_windows_keeps_only_the_models_that_declare_one():
    assert providers.listing_windows(LISTING["data"]) == {
        QWEN: 57344, "Other-Window": 32768, "Server-Meta": 16384, "Both": 8192, "Window-And-Meta": 4096}


# --- Il server decide, con la cache delle capacità ------------------------------------------------------

def test_the_window_comes_from_the_model_list_and_costs_one_request(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    assert providers.context_window(p, QWEN) == 57344
    assert providers.context_window(p, "Other-Window") == 32768
    assert providers.context_window(p, "Server-Meta") == 16384
    assert providers.context_window(p, "No-Window") is None
    assert providers.context_window(p, "Not-Listed") is None
    # Una sola lettura per tutti: stessa cache delle capacità, nessun modello caricato
    assert [r.url.path for r in server.requests] == ["/v1/models"]


def test_the_model_list_the_ui_reads_fills_the_window_cache_so_a_turn_adds_no_request(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    details = {d["id"]: d for d in p.list_models_with_details()}
    assert details[QWEN]["context_window"] == 57344 and details["No-Window"]["context_window"] is None
    n = len(server.requests)
    assert providers.context_window(p, QWEN) == 57344
    assert len(server.requests) == n


def test_the_window_cache_expires_with_the_capabilities_and_follows_the_server(monkeypatch, clock):
    server = Server(monkeypatch)
    p = llama()
    assert providers.context_window(p, QWEN) == 57344
    server.listing = {"data": [{"id": QWEN, "context_length": 131072}]}
    clock.now += providers.CAPABILITY_TTL - 1
    assert providers.context_window(p, QWEN) == 57344
    clock.now += 2
    assert providers.context_window(p, QWEN) == 131072


def test_a_server_that_does_not_answer_gives_an_unknown_window_and_is_not_asked_again_for_a_while(monkeypatch, clock):
    server = Server(monkeypatch, fail=True)
    p = llama()
    assert providers.context_window(p, QWEN) is None
    assert providers.context_window(p, QWEN) is None
    assert len(server.requests) == 1
    server.fail = False
    clock.now += providers.CAPABILITY_RETRY + 1
    assert providers.context_window(p, QWEN) == 57344


def test_the_window_is_per_provider(monkeypatch, clock):
    Server(monkeypatch)
    a, b = llama("local-a"), llama("local-b")
    assert providers.context_window(a, QWEN) == 57344
    providers._CAPABILITIES.invalidate("local-a")
    assert providers._CAPABILITIES.window("local-a", QWEN) is None
    assert providers._CAPABILITIES.window("local-b", QWEN) is None  # mai letto
    assert providers.context_window(b, QWEN) == 57344


def test_a_local_model_the_server_does_not_describe_is_not_guessed_from_its_name(monkeypatch, clock):
    Server(monkeypatch, listing={"data": [{"id": "claude-like-local"}]})
    assert providers.context_window(llama(), "claude-like-local") is None


def test_no_model_means_the_providers_default(monkeypatch, clock):
    Server(monkeypatch)
    assert providers.context_window(llama(), None) == 57344


def test_a_provider_given_by_name_resolves_through_the_registry(monkeypatch, clock):
    Server(monkeypatch)
    providers.register_provider(llama("ctx-by-name"))
    assert providers.context_window("ctx-by-name", QWEN) == 57344
    providers.forget_provider("ctx-by-name")
    assert providers.context_window("ctx-by-name", QWEN) is None  # provider sparito: nulla in cache, nessuna tabella


# --- Bedrock e i provider cloud --------------------------------------------------------------------------

def bedrock(models):
    return CloudOpenAIProvider("https://bedrock.invalid/v1", models, "bedrock-ctx", api_key="k")


@pytest.mark.parametrize("model,expected", [
    ("anthropic.claude-sonnet-4-5-20250929-v1:0", 200_000),
    ("eu.anthropic.claude-3-5-haiku-20241022-v1:0", 200_000),
    ("amazon.nova-pro-v1:0", 300_000),
    ("eu.amazon.nova-micro-v1:0", 128_000),
    ("meta.llama3-1-70b-instruct-v1:0", 128_000),
    ("us.meta.llama3-3-70b-instruct-v1:0", 128_000),
    ("meta.llama3-70b-instruct-v1:0", None),  # il Llama 3 di base ha 8k: non è nella tabella
    ("mistral.mistral-large-2407-v1:0", 128_000),
    ("openai.gpt-oss-120b-1:0", 128_000),
    ("acme.unknown-model-v1", None),
])
def test_bedrock_uses_the_table_of_known_families(monkeypatch, clock, model, expected):
    server = Server(monkeypatch)
    assert providers.context_window(bedrock([model]), model) == expected
    assert server.requests == []  # Bedrock non ha GET /models: nessuna richiesta


def test_a_window_the_official_listing_gives_wins_over_the_table(monkeypatch, clock):
    p = bedrock(["anthropic.claude-sonnet-4-5-20250929-v1:0"])
    providers.record_declared_context_windows("bedrock-ctx", {"anthropic.claude-sonnet-4-5-20250929-v1:0": 1_000_000})
    assert providers.context_window(p, "anthropic.claude-sonnet-4-5-20250929-v1:0") == 1_000_000
    clock.now += providers.CAPABILITY_TTL * 10  # un elenco che non si rilegge a ogni turno non scade
    assert providers.context_window(p, "anthropic.claude-sonnet-4-5-20250929-v1:0") == 1_000_000
    assert [d["context_window"] for d in p.list_models_with_details()] == [1_000_000]


def test_the_openai_cloud_discovery_remembers_declared_windows(monkeypatch, clock):
    from app.llm import provider_config
    entries = [{"id": "acme-big", "context_length": 262144}, {"id": "acme-small"}]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": entries}))
    resolved = type("R", (), {"name": "cloud-ctx", "secret": lambda self, name: "k",
                              "value": lambda self, name: "https://api.invalid/v1"})()
    with httpx.Client(transport=transport) as client:
        found = provider_config._discover_openai_cloud(client, resolved)
    assert [m["id"] for m in found] == ["acme-big", "acme-small"]
    cloud = CloudOpenAIProvider("https://api.invalid/v1", ["acme-big", "acme-small"], "cloud-ctx", api_key="k")
    assert providers.context_window(cloud, "acme-big") == 262144
    assert providers.context_window(cloud, "acme-small") is None


def test_ollama_has_no_window():
    ollama = providers.OllamaProvider("http://ollama.invalid", "llama3", name="ollama-ctx")
    assert providers.context_window(ollama, "llama3") is None
