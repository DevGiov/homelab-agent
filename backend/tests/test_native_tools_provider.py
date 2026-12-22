"""Tool calling nativo nel provider: `tools` nella richiesta, le chiamate di tool a pezzi nello stream, il rifiuto
strutturato di `tools` e `tool_choice` (400 con `param`) ricordato per modello. Nessuna rete: httpx.MockTransport."""
import json

import httpx
import pytest

from app.llm import providers
from app.llm.providers import CloudOpenAIProvider, OpenAICompatProvider
from app.security.flows import PUBLIC_TAG

MESSAGES = [{"role": "user", "content": "ciao"}]
TOOLS = [{"type": "function", "function": {"name": "web_search", "description": "cerca",
                                           "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}]


@pytest.fixture(autouse=True)
def forget_rejections():
    providers._TOOLS_REJECTED.clear()
    yield
    providers._TOOLS_REJECTED.clear()


def sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def chunk(**delta):
    return {"choices": [{"delta": delta}]}


def call_delta(index, call_id=None, name=None, arguments=None):
    function = {k: v for k, v in (("name", name), ("arguments", arguments)) if v is not None}
    item = {"index": index, "function": function}
    if call_id:
        item["id"] = call_id
        item["type"] = "function"
    return {"tool_calls": [item]}


class Endpoint:
    def __init__(self, monkeypatch, handler):
        self.requests = []
        self.handler = handler
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))

    def _handle(self, request):
        self.requests.append(request)
        return self.handler(request)

    @property
    def body(self):
        return json.loads(self.requests[-1].content)


def provider(**kw):
    return OpenAICompatProvider("http://llm.invalid/v1", "model-a", name="local-test", **kw)


def chat(p, **kw):
    return p.chat(MESSAGES, tag=PUBLIC_TAG, role="answer", **kw)


def test_the_request_carries_tools_and_auto_choice_without_a_response_format(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    chat(provider(), tools=TOOLS)
    assert endpoint.body["tools"] == TOOLS
    assert endpoint.body["tool_choice"] == "auto"
    assert "response_format" not in endpoint.body


def test_a_request_without_tools_has_no_tool_fields(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    chat(provider())
    assert "tools" not in endpoint.body and "tool_choice" not in endpoint.body


def test_text_without_a_tool_call_streams_the_deltas_and_has_no_tool_calls(monkeypatch):
    Endpoint(monkeypatch, lambda r: sse(chunk(reasoning_content="penso"), chunk(content="Ciao"), chunk(content=" mondo")))
    events = []
    res = chat(provider(), tools=TOOLS, stream_callback=events.append)
    assert [e["delta"] for e in events if e["type"] == "content"] == ["Ciao", " mondo"]
    assert [e["delta"] for e in events if e["type"] == "reasoning"] == ["penso"]
    assert res["content"] == "Ciao mondo" and res["reasoning_content"] == "penso"
    assert "tool_calls" not in res


def test_a_tool_call_arrives_in_pieces_and_is_assembled(monkeypatch):
    Endpoint(monkeypatch, lambda r: sse(
        chunk(reasoning_content="cerco"),
        chunk(**call_delta(0, "call_1", "web_search", "")),
        chunk(**call_delta(0, arguments='{"que')),
        chunk(**call_delta(0, arguments='ry": "meteo"}')),
    ))
    res = chat(provider(), tools=TOOLS)
    assert res["tool_calls"] == [{"id": "call_1", "name": "web_search", "arguments": '{"query": "meteo"}'}]
    assert res["content"] == "" and res["reasoning_content"] == "cerco"


def test_parallel_tool_calls_are_kept_apart_by_index_in_order(monkeypatch):
    Endpoint(monkeypatch, lambda r: sse(
        chunk(**call_delta(0, "a", "list_containers", "{")),
        chunk(**call_delta(1, "b", "get_container_status", '{"vmid": 1')),
        chunk(**call_delta(0, arguments="}")),
        chunk(**call_delta(1, arguments="01}")),
    ))
    res = chat(provider(), tools=TOOLS)
    assert [(c["id"], c["name"], c["arguments"]) for c in res["tool_calls"]] == [
        ("a", "list_containers", "{}"), ("b", "get_container_status", '{"vmid": 101}')]


def test_a_server_without_index_starts_a_call_at_each_id_and_invents_a_missing_id(monkeypatch):
    first = {"tool_calls": [{"id": "x1", "function": {"name": "list_containers", "arguments": "{}"}}]}
    second = {"tool_calls": [{"id": "x2", "function": {"name": "web_search", "arguments": "{"}}]}
    rest = {"tool_calls": [{"function": {"arguments": "}"}}]}
    Endpoint(monkeypatch, lambda r: sse(chunk(**first), chunk(**second), chunk(**rest)))
    res = chat(provider(), tools=TOOLS)
    assert [(c["id"], c["name"], c["arguments"]) for c in res["tool_calls"]] == [
        ("x1", "list_containers", "{}"), ("x2", "web_search", "{}")]


def test_a_call_without_an_id_gets_one_and_a_call_without_a_name_is_dropped(monkeypatch):
    anonymous = {"tool_calls": [{"function": {"name": "web_search", "arguments": "{}"}}]}
    nameless = {"tool_calls": [{"id": "z", "function": {"arguments": "{}"}}]}
    Endpoint(monkeypatch, lambda r: sse(chunk(**anonymous), chunk(**nameless)))
    res = chat(provider(), tools=TOOLS)
    assert [c["name"] for c in res["tool_calls"]] == ["web_search"] and res["tool_calls"][0]["id"].startswith("call_")
    Endpoint(monkeypatch, lambda r: sse(chunk(**nameless)))
    assert "tool_calls" not in chat(provider(), tools=TOOLS)


def test_content_before_a_tool_call_is_kept_next_to_it(monkeypatch):
    Endpoint(monkeypatch, lambda r: sse(chunk(content="Cerco subito."), chunk(**call_delta(0, "c", "web_search", "{}"))))
    res = chat(provider(), tools=TOOLS)
    assert res["content"] == "Cerco subito." and res["tool_calls"][0]["name"] == "web_search"


@pytest.mark.parametrize("param", ["tools", "tool_choice"])
def test_a_400_naming_tools_is_remembered_and_the_model_is_not_asked_again(monkeypatch, param):
    body = {"error": {"message": "x", "type": "invalid_request_error", "param": param, "code": "unsupported_parameter"}}
    endpoint = Endpoint(monkeypatch, lambda r: httpx.Response(400, json=body))
    p = provider()

    first = chat(p, tools=TOOLS)
    assert first["tools_unsupported"] is True and first["error_kind"] == "parameter_rejected"
    assert not p.supports_tools("model-a") and p.supports_tools("model-b")

    second = chat(p, tools=TOOLS)
    assert second["tools_unsupported"] is True
    assert [r.method for r in endpoint.requests].count("POST") == 1  # il secondo rifiuto non è arrivato al server


def test_the_memory_of_a_rejection_survives_a_rebuilt_provider(monkeypatch):
    Endpoint(monkeypatch, lambda r: httpx.Response(400, json={"error": {"param": "tools", "message": "no"}}))
    chat(provider(), tools=TOOLS)
    assert not provider().supports_tools("model-a")


def test_a_400_without_the_tools_param_is_a_plain_error_and_the_model_stays_enabled(monkeypatch):
    Endpoint(monkeypatch, lambda r: httpx.Response(400, json={"error": {"message": "tools are mentioned here", "param": "temperature"}}))
    p = provider()
    res = chat(p, tools=TOOLS)
    assert "tools_unsupported" not in res and res["error"]
    assert p.supports_tools("model-a")


def test_mark_tools_unsupported_is_the_explicit_per_model_flag(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    providers.mark_tools_unsupported("local-test", "model-a")
    res = chat(provider(), tools=TOOLS)
    assert res["tools_unsupported"] is True and not [r for r in endpoint.requests if r.method == "POST"]
    # la richiesta senza tools non è toccata
    assert chat(provider())["content"] == "ok"


def test_the_ollama_adapter_does_not_claim_native_tools():
    from app.llm.providers import OllamaProvider
    assert OllamaProvider("http://ollama.invalid", "m").supports_tools("m") is False


def test_a_cloud_endpoint_gets_tools_and_never_the_llama_cpp_reasoning_field(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    messages = [{"role": "user", "content": "ciao"},
                {"role": "assistant", "content": "", "reasoning_content": "penso", "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c", "content": "r"}]
    CloudOpenAIProvider("https://cloud.invalid/v1", ["model-a"], "cloud-test", api_key="k").chat(
        messages, tag=PUBLIC_TAG, role="answer", tools=TOOLS)
    sent = endpoint.body["messages"]
    assert endpoint.body["tools"] == TOOLS and "reasoning_content" not in sent[1]
    assert sent[1]["tool_calls"][0]["id"] == "c" and sent[2]["tool_call_id"] == "c"


def test_a_local_server_gets_the_reasoning_of_the_previous_steps(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    messages = [{"role": "user", "content": "ciao"}, {"role": "assistant", "content": "", "reasoning_content": "penso"}]
    p = provider()
    p.chat(messages, tag=PUBLIC_TAG, role="answer", tools=TOOLS)
    assert endpoint.body["messages"][1]["reasoning_content"] == "penso"


def test_a_model_already_marked_is_not_even_called_by_the_agent_helper(monkeypatch):
    from unittest.mock import patch

    from app.agent import llm_calls
    from app.llm.providers import fallback_provider_name

    endpoint = Endpoint(monkeypatch, lambda r: sse(chunk(content="ok")))
    p = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name(), llama_cpp=False)
    providers.mark_tools_unsupported(p.name, "model-a")
    with patch("app.agent.llm_calls.get_provider", return_value=p), patch.object(providers, "record_llm_call") as metrics:
        res = llm_calls.call_llm("ciao", tools=TOOLS, tag=PUBLIC_TAG, role="answer")
        plain = llm_calls.call_llm("ciao", tag=PUBLIC_TAG, role="answer")

    assert res["tools_unsupported"] is True and not res.get("error")
    assert metrics.call_count == 1  # solo la chiamata senza tools: l'altra non è una chiamata al modello
    assert plain["content"] == "ok" and len([r for r in endpoint.requests if r.method == "POST"]) == 1


def test_the_reasoning_estimate_does_not_count_the_tool_call_arguments(monkeypatch):
    # Il server dà i token generati ma non quanti sono di ragionamento: 20 caratteri di ragionamento, 50 di chiamata
    Endpoint(monkeypatch, lambda r: sse(
        chunk(reasoning_content="cerco" * 4),
        chunk(**call_delta(0, "call_1", "web_search", '{"query": "meteo a Torino oggi"}')),
        {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}},
    ))
    res = chat(provider(), tools=TOOLS)
    assert res["metrics"]["reasoning_tokens"] == 6


# --- response_format rifiutato --------------------------------------------------------------------

def _posts(endpoint):
    return sum(r.method == "POST" for r in endpoint.requests)


def test_a_server_without_structured_output_is_asked_again_without_response_format(monkeypatch):
    def handler(request):
        if request.method == "POST" and "response_format" in json.loads(request.content):
            return httpx.Response(400, json={"error": {"code": "response_format_not_supported", "param": "response_format"}})
        return sse(chunk(content='{"mode": "act"}'))

    endpoint = Endpoint(monkeypatch, handler)
    result = chat(provider(), json_mode=True)
    assert result["content"] == '{"mode": "act"}' and _posts(endpoint) == 2


def test_another_400_is_not_retried(monkeypatch):
    endpoint = Endpoint(monkeypatch, lambda r: httpx.Response(400, json={"error": {"message": "contesto pieno"}}))
    assert chat(provider(), json_mode=True).get("error") and _posts(endpoint) == 1
