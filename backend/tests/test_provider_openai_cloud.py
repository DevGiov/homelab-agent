"""Servizi cloud generici compatibili OpenAI (OpenRouter e simili): indirizzo base, salute, capacità dichiarate dal
loro `GET /models` (immagini, finestra, tool calling). Nessuna rete: il servizio è un httpx.MockTransport."""
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.core.config import settings
from app.llm import costs, provider_config, providers
from app.llm.provider_config import Row, canonical_base_url
from app.llm.providers import CloudOpenAIProvider

KEY = "chiave-api-di-test"
SECRET = "sk-or-DISTINTIVA-41b7"
BASE = "https://openrouter.example/api/v1"

LISTING = {"data": [
    {"id": "google/gemma-4-31b-it:free", "name": "Google: Gemma 4 31B (free)", "context_length": 131072,
     "architecture": {"input_modalities": ["text", "image"]}, "supported_parameters": ["max_tokens", "tools"]},
    {"id": "~z-ai/glm-latest:free", "name": "Z.ai: GLM (free)", "context_length": 65536,
     "architecture": {"input_modalities": ["text"]}, "supported_parameters": ["max_tokens", "temperature"]},
]}


def _wipe():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        conn.execute("DELETE FROM provider_configs")
        conn.execute("DELETE FROM provider_settings")


@pytest.fixture(autouse=True)
def clean_config():
    costs.init_costs_db()
    provider_config.init_provider_db()
    _wipe()
    provider_config.load_all()
    providers._CAPABILITIES.invalidate("router", everything=True)
    yield
    _wipe()
    provider_config.load_all()
    providers._CAPABILITIES.invalidate("router", everything=True)


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    return TestClient(api, headers={"X-API-Key": KEY})


class Service:
    """Il servizio finto: registra (metodo, percorso, autorizzazione) e risponde con `handler`."""

    def __init__(self, monkeypatch, handler=None):
        self.seen = []
        self.handler = handler or (lambda request: httpx.Response(200, json=LISTING))
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))

    def _handle(self, request):
        self.seen.append((request.method, request.url.path, request.headers.get("authorization")))
        return self.handler(request)


# --- Indirizzo base --------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("https://openrouter.ai/api/v1/responses", "https://openrouter.ai/api/v1"),
    ("https://openrouter.ai/api/v1/chat/completions/", "https://openrouter.ai/api/v1"),
    ("https://api.example.com/v1/completions", "https://api.example.com/v1"),
    ("https://api.example.com/v1/models", "https://api.example.com/v1"),
    ("https://api.example.com/v1/embeddings", "https://api.example.com/v1"),
    ("https://api.example.com/v1", "https://api.example.com/v1"),
    ("https://api.example.com/v1/responses/chat/completions", "https://api.example.com/v1/responses"),  # una volta
    ("http://host:8080/v1/", "http://host:8080/v1"),
])
def test_the_base_url_drops_a_pasted_endpoint(raw, expected):
    assert canonical_base_url(raw) == expected


def test_a_pasted_endpoint_is_saved_as_the_base_and_shown_that_way(keyed):
    res = keyed.post("/v1/providers", json={"name": "router", "kind": "openai_cloud", "secrets": {"api_key": SECRET},
                                            "fields": {"base_url": f"{BASE}/responses", "models": ["m"]}})
    assert res.status_code == 201, res.text
    assert res.json()["fields"]["base_url"]["value"] == BASE
    assert providers.get_provider("router").base_url == BASE


def test_a_value_saved_before_still_reaches_the_base_and_keeps_its_key():
    """Una riga scritta prima della forma canonica (`…/v1/responses`): il provider usa la base, e correggere l'indirizzo
    nella UI non chiede di reinserire la chiave, perché è lo stesso indirizzo."""
    old = provider_config.resolve("router", Row(kind="openai_cloud", fields={"base_url": f"{BASE}/responses",
                                                                             "models": ["m"]}, secrets={"api_key": SECRET}))
    assert provider_config.build(old).base_url == BASE
    fixed = provider_config.resolve("router", Row(kind="openai_cloud", fields={"base_url": BASE, "models": ["m"]},
                                                  secrets={"api_key": SECRET}))
    assert old.address == fixed.address
    assert provider_config._stale_secrets(old, fixed, None) == []
    # Un altro server resta un altro indirizzo: lì la chiave va reinserita
    elsewhere = provider_config.resolve("router", Row(kind="openai_cloud", secrets={"api_key": SECRET},
                                                      fields={"base_url": "https://evil.example/api/v1", "models": ["m"]}))
    assert provider_config._stale_secrets(old, elsewhere, None) == ["api_key"]


# --- Salute e prova ----------------------------------------------------------------------------------

def _router(**kw):
    return CloudOpenAIProvider(BASE, ["google/gemma-4-31b-it:free", "~z-ai/glm-latest:free"], "router",
                               api_key=SECRET, lists_models=True, **kw)


@pytest.mark.parametrize("status, healthy", [(200, True), (404, False), (401, False)])
def test_a_generic_service_is_healthy_only_if_its_listing_answers(monkeypatch, status, healthy):
    service = Service(monkeypatch, lambda request: httpx.Response(status, json=LISTING if status == 200 else {}))
    assert _router().health() is healthy
    assert service.seen == [("GET", "/api/v1/models", f"Bearer {SECRET}")]


def test_bedrock_stays_healthy_without_a_request(monkeypatch):
    service = Service(monkeypatch)
    bedrock = CloudOpenAIProvider("https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1", ["m"], "bedrock",
                                  api_key="k", capability_reader=lambda: {})
    assert bedrock.health() is True and service.seen == []


def test_a_404_on_the_test_says_the_address_is_wrong(keyed, monkeypatch):
    Service(monkeypatch, lambda request: httpx.Response(404, json={"error": {"message": "Not Found"}}))
    keyed.post("/v1/providers", json={"name": "router", "kind": "openai_cloud", "secrets": {"api_key": SECRET},
                                      "fields": {"base_url": BASE, "models": ["m"]}})
    body = keyed.post("/v1/providers/router/test").json()
    assert body["ok"] is False and "HTTP 404" in body["error"] and "indirizzo base" in body["error"]


# --- Capacità dichiarate --------------------------------------------------------------------------

def test_the_listing_decides_tools_vision_and_context(monkeypatch):
    service = Service(monkeypatch)
    router = _router()
    assert router.supports_tools("google/gemma-4-31b-it:free") is True
    assert router.supports_tools("~z-ai/glm-latest:free") is False
    assert router.accepts_images("google/gemma-4-31b-it:free") is True
    assert router.accepts_images("~z-ai/glm-latest:free") is False
    assert providers.context_window(router, "~z-ai/glm-latest:free") == 65536
    assert len(service.seen) == 1  # una sola lettura per tutto, fino alla scadenza


def test_a_model_the_listing_does_not_describe_keeps_native_tools(monkeypatch):
    Service(monkeypatch, lambda request: httpx.Response(200, json={"data": [{"id": "plain"}]}))
    assert _router().supports_tools("plain") is True


def test_a_model_without_tools_is_not_sent_tools(monkeypatch):
    """Il servizio rifiuterebbe la richiesta (OpenRouter: 404 «No endpoints found that support tool use»): non parte, e
    chi chiama ripiega sulla selezione strutturata."""
    from app.security.flows import PUBLIC_TAG
    service = Service(monkeypatch)
    result = _router().chat([{"role": "user", "content": "ciao"}], tag=PUBLIC_TAG, role="answer",
                            model="~z-ai/glm-latest:free", tools=[{"type": "function", "function": {"name": "x"}}])
    assert result.get("tools_unsupported") is True
    assert [s[1] for s in service.seen] == ["/api/v1/models"]  # nessuna chiamata al modello


def test_the_search_shows_names_vendors_and_tool_support(keyed, monkeypatch):
    service = Service(monkeypatch)
    keyed.post("/v1/providers", json={"name": "router", "kind": "openai_cloud", "secrets": {"api_key": SECRET},
                                      "fields": {"base_url": BASE, "models": ["google/gemma-4-31b-it:free"]}})
    service.seen.clear()
    body = keyed.post("/v1/providers/router/models/discover").json()
    assert body["error"] is None and service.seen == [("GET", "/api/v1/models", f"Bearer {SECRET}")]
    assert body["models"] == [
        {"id": "google/gemma-4-31b-it:free", "name": "Google: Gemma 4 31B (free)", "vendor": "google", "kind": "model",
         "scope": None, "vision": True, "tools": True, "configured": True},
        {"id": "~z-ai/glm-latest:free", "name": "Z.ai: GLM (free)", "vendor": "z-ai", "kind": "model", "scope": None,
         "vision": False, "tools": False, "configured": False},
    ]


def test_a_saved_endpoint_is_shown_as_the_base():
    old = provider_config.resolve("router", Row(kind="openai_cloud", fields={"base_url": f"{BASE}/responses",
                                                                             "models": ["m"]}))
    assert old.fields["base_url"] == (BASE, "ui")


def test_an_upstream_reason_replaces_the_generic_message_of_an_intermediary():
    from app.llm import llm_errors
    body = ('{"error": {"message": "Provider returned error", "code": 429, "metadata": '
            '{"raw": "z-ai/glm-5.3:free is temporarily rate-limited upstream.", "provider_name": "X"}}}')
    assert llm_errors.parse_http_error(429, body).message == "z-ai/glm-5.3:free is temporarily rate-limited upstream."
    reason = providers.cloud_http_error_reason(429, body, CloudOpenAIProvider._HTTP_HINTS)
    assert reason == "HTTP 429: limite di richieste o quota raggiunto (z-ai/glm-5.3:free is temporarily rate-limited upstream.)"
    plain = '{"error": {"message": "chiave non valida", "code": 401}}'
    assert llm_errors.parse_http_error(401, plain).message == "chiave non valida"


# --- Sforzo di ragionamento --------------------------------------------------------------------------

REASONING_LISTING = {"data": [
    {"id": "muse", "reasoning": {"mandatory": True, "supported_efforts": ["max", "high", "low", "minimal"],
                                 "default_effort": "max"}},
    {"id": "glm", "reasoning": {"mandatory": True, "supported_efforts": ["max", "high", "low"]}},
    {"id": "flint", "reasoning": {"mandatory": True}},
    {"id": "optional-on", "reasoning": {"mandatory": False, "default_enabled": True}},
    {"id": "gemma", "reasoning": {"mandatory": False, "default_enabled": False}},
    {"id": "plain"},
]}


@pytest.mark.parametrize("entry, floor", list(zip(
    REASONING_LISTING["data"], ["minimal", "low", None, "none", None, None], strict=True)))
def test_the_effort_floor_comes_from_the_listing(entry, floor):
    assert providers.declared_effort_floor(entry) == floor


def test_a_call_without_reasoning_asks_the_lowest_effort_the_model_accepts(monkeypatch):
    import json as _json

    from app.llm.reasoning import resolve
    from app.security.flows import PUBLIC_TAG

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=REASONING_LISTING)
        body = "data: " + _json.dumps({"choices": [{"delta": {"content": "ok"}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    sent = []
    Service(monkeypatch, handler)
    real_build = CloudOpenAIProvider._build_payload

    def spy(self, *a, **kw):
        payload = real_build(self, *a, **kw)
        sent.append(payload.get("reasoning"))
        return payload

    monkeypatch.setattr(CloudOpenAIProvider, "_build_payload", spy)
    recorded = []
    monkeypatch.setattr(providers, "record_llm_call", lambda **kw: recorded.append(kw.get("effort_sent")))
    router = CloudOpenAIProvider(BASE, ["muse", "glm", "flint", "optional-on", "gemma", "plain"], "router",
                                 api_key=SECRET, lists_models=True)
    for model in ("muse", "glm", "flint", "optional-on", "gemma", "plain"):
        router.chat([{"role": "user", "content": "ciao"}], tag=PUBLIC_TAG, role="answer", model=model,
                    reasoning=resolve(model, "off"))
    assert sent == [{"effort": "minimal"}, {"effort": "low"}, None, {"effort": "none"}, None, None]
    # Le metriche registrano quello che è partito davvero, non il profilo locale
    assert recorded == ["minimal", "low", None, "none", None, None]


def test_bedrock_never_gets_the_reasoning_field(monkeypatch):
    from app.llm.reasoning import resolve
    bedrock = CloudOpenAIProvider("https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1", ["m"], "bedrock",
                                  api_key="k", capability_reader=lambda: {})
    payload = bedrock._build_payload([{"role": "user", "content": "x"}], "m", 100, resolve("m", "off"))
    assert "reasoning" not in payload
