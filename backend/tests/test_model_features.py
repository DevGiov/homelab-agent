import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.agent.stream_session import StreamSession
from app.core.config import settings
from app.llm.providers import OllamaProvider, OpenAICompatProvider, model_status_changes
from app.llm.reasoning import EFFORT_CAPS, resolve
from app.memory import thread_store
from app.security.flows import PUBLIC_TAG


def test_stream_session_metrics_preserves_tok_per_s():
    sess = StreamSession("thread_test")
    sess.record_metrics({
        "prompt_tokens": 15,
        "completion_tokens": 50,
        "total_tokens": 65,
        "duration_s": 2.5,
        "tok_per_s": 65.4,
    })
    metrics = sess.get_metrics()
    assert metrics["tok_per_s"] == 65.4
    assert metrics["completion_tokens"] == 50
    assert metrics["prompt_tokens"] == 15


def test_thread_store_message_model(tmp_path):
    # In-memory or temp sqlite test
    with patch.object(settings, "data_dir", str(tmp_path)):
        thread_store.init_db()
        t_id = "thread_model_test"
        thread_store.save_user_message(t_id, "ciao")
        thread_store.save_assistant_message(t_id, {
            "response": "Ciao!",
            "mode": "chat",
            "model": "Gemma-4-26B-Q3",
            "metrics": {"tok_per_s": 62.5, "completion_tokens": 10}
        })
        msgs = thread_store.get_thread_messages(t_id)
        assert len(msgs) == 2
        ast_msg = msgs[1]
        assert ast_msg["sender"] == "assistant"
        assert ast_msg["model"] == "Gemma-4-26B-Q3"
        assert ast_msg["metrics"]["tok_per_s"] == 62.5


def test_openai_compat_list_models_with_details():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="Gemma-4-26B-Q3")
    models = MagicMock(status_code=200)
    models.json.return_value = {
        "data": [
            # /models di llama-swap dice `loaded` anche per un modello che si sta ancora caricando
            {"id": "Gemma-4-26B-Q3", "status": {"value": "loaded"}, "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "Andy-4", "status": {"value": "loaded"}},
            {"id": "Qwen3.8-27B", "status": {"value": "unloaded"}, "architecture": {"input_modalities": ["text"]}},
        ]
    }
    running = MagicMock(status_code=200)
    running.json.return_value = {"running": [{"model": "Gemma-4-26B-Q3", "state": "ready"}, {"model": "Andy-4", "state": "starting"}]}

    with patch("httpx.Client.get", side_effect=lambda url: running if url.endswith("/running") else models) as get:
        details = provider.list_models_with_details()
    assert get.call_args_list[1].args == ("http://localhost:8080/running",)
    assert [(d["id"], d["status"], d["is_loaded"], d["is_loading"]) for d in details] == [
        ("Gemma-4-26B-Q3", "loaded", True, False),
        ("Andy-4", "loading", False, True),
        ("Qwen3.8-27B", "unloaded", False, False),
    ]
    assert details[0]["is_vision"] is True
    assert details[2]["is_vision"] is False


def _server(models: dict[str, str | None], persistent: tuple[str, ...] = ()):
    """Server con questi modelli e stati di llama-swap (None = non in esecuzione)."""
    listed = MagicMock(status_code=200)
    listed.json.return_value = {"data": [
        {"id": m, "meta": {"llamaswap": {"watchdog": {"persistent": True}}}} if m in persistent else {"id": m}
        for m in models]}
    running = MagicMock(status_code=200)
    running.json.return_value = {"running": [{"model": m, "state": s} for m, s in models.items() if s]}
    return patch("httpx.Client.get", side_effect=lambda url: running if url.endswith("/running") else listed)


def test_without_a_default_model_the_provider_uses_what_the_server_has():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="")
    with _server({"a": None, "b": "starting", "c": "ready"}):
        assert provider.effective_model() == "c"            # quello caricato
        assert provider.effective_model("scelto") == "scelto"
    with _server({"a": None, "b": "starting"}):
        assert provider.effective_model() == "b"            # quello che si sta caricando
    with _server({"a": None, "b": None}):
        assert provider.effective_model() == "a"            # il primo della lista
    with _server({"a": None, "b": None}), patch("app.llm.providers.availability_fields",
                                               side_effect=lambda m: {"available": m != "a"}):
        assert provider.effective_model() == "b"            # non uno bloccato dal watchdog
    with patch("httpx.Client.get", side_effect=httpx.ConnectError("down")):
        assert provider.effective_model() == ""             # server spento: nessun nome inventato


def test_a_persistent_model_is_not_the_loaded_one():
    """Un modello di servizio su una seconda GPU, primo nella lista e caricato, non prende il posto di quello principale."""
    from app.llm import providers

    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="")
    with patch("app.llm.providers.get_provider", return_value=provider):
        with _server({"aux": "ready", "big": "ready"}, persistent=("aux",)):
            assert [d["is_persistent"] for d in provider.list_models_with_details()] == [True, False]
            assert providers.loaded_model() == "big"
            assert provider.effective_model() == "big"
        with _server({"aux": "ready", "big": None}, persistent=("aux",)):
            assert providers.loaded_model() is None         # vale il predefinito del provider
            assert provider.effective_model() == "big"
        with _server({"aux": None}, persistent=("aux",)):
            assert provider.effective_model() == "aux"      # il server non ha altro


@pytest.mark.parametrize("entry", [
    {}, {"meta": None}, {"meta": {"llamaswap": []}}, {"meta": {"llamaswap": {"watchdog": {"persistent": "true"}}}},
])
def test_a_model_without_a_clear_persistent_mark_is_a_normal_one(entry):
    from app.llm.providers import declared_persistent

    assert declared_persistent(entry) is False


def test_a_configured_default_model_wins_without_asking_the_server():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="configurato")
    with patch("httpx.Client.get") as get:
        assert provider.effective_model() == "configurato"
    get.assert_not_called()


def test_chat_without_a_model_sends_the_one_found_on_the_server():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="")
    with _server({"a": None, "c": "ready"}), patch.object(provider, "_chat", return_value={"content": "ok"}) as chat:
        provider.chat([{"role": "user", "content": "ciao"}], tag=PUBLIC_TAG, role="answer")
    assert chat.call_args.kwargs["model"] == "c"


def test_load_model_starts_the_load_through_upstream():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")

    # Il modello è già pronto: /upstream risponde subito
    with patch("httpx.Client.get", return_value=MagicMock(status_code=200)) as get:
        assert provider.load_model("Qwen3.8 27B") == {"status": "ok", "detail": "already_loaded"}
    assert get.call_args.args == ("http://localhost:8080/upstream/Qwen3.8%2027B/health",)

    # Il caricamento è in corso: la richiesta resta aperta e prosegue anche dopo la disconnessione
    with patch("httpx.Client.get", side_effect=httpx.ReadTimeout("wait")):
        assert provider.load_model("m") == {"status": "ok", "detail": "loading"}

    with patch("httpx.Client.get", return_value=MagicMock(status_code=404, text="no router")):
        assert provider.load_model("nessuno") == {"status": "error", "code": 404, "detail": "no router"}

    with patch("httpx.Client.get", side_effect=httpx.ConnectError("refused")):
        assert provider.load_model("m")["status"] == "error"


def _model_status_event(**states):
    data = json.dumps([{"id": model, "state": state} for model, state in states.items()])
    return "data: " + json.dumps({"type": "modelStatus", "data": data})


def test_model_status_changes_reports_only_differences():
    known = {}
    # L'istantanea iniziale non segnala i modelli fermi
    assert model_status_changes(_model_status_event(a="stopped", b="stopped"), known) == []
    assert model_status_changes(_model_status_event(a="starting", b="stopped"), known) == [{"model": "a", "status": "loading"}]
    assert model_status_changes(_model_status_event(a="starting", b="stopped"), known) == []
    assert model_status_changes(_model_status_event(a="ready", b="stopped"), known) == [{"model": "a", "status": "loaded"}]
    assert model_status_changes(_model_status_event(a="stopping", b="stopped"), known) == [{"model": "a", "status": "unloaded"}]
    assert model_status_changes(_model_status_event(a="stopped", b="stopped"), known) == []


def test_model_status_changes_ignores_other_lines():
    known = {}
    for line in ["", ": ping", "event: message", "data: non json", 'data: {"type":"logData","data":"x"}', 'data: {"type":"modelStatus"}']:
        assert model_status_changes(line, known) == []
    assert known == {}


def _sse(lines, status_code=200):
    """Contesto di `httpx.Client.stream` che restituisce le righe SSE date."""
    response = MagicMock(status_code=status_code, text="")
    response.iter_lines.return_value = lines
    ctx = MagicMock()
    ctx.__enter__.return_value = response
    return ctx


def test_openai_compat_chat_without_callback_still_streams():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="Gemma-4-26B-Q3")
    lines = [
        'data: {"choices":[],"prompt_progress":{"total":10,"cache":0,"processed":10,"time_ms":5}}',
        'data: {"choices":[{"delta":{"content":"Hello world"}}]}',
        'data: {"choices":[],"timings":{"predicted_per_second":58.7,"predicted_n":20,"prompt_n":10}}',
        'data: [DONE]',
    ]
    with patch.object(provider, "ensure_model_loaded", return_value=True), \
         patch("httpx.Client.stream", return_value=_sse(lines)) as stream:
        res = provider.chat([{"role": "user", "content": "hi"}], stream_callback=None, tag=PUBLIC_TAG, role="answer")
    assert res["content"] == "Hello world"
    assert res["metrics"]["tok_per_s"] == 58.7
    assert res["metrics"]["prompt_tokens"] == 10
    payload = stream.call_args.kwargs["json"]
    assert payload["stream"] is True and payload["return_progress"] is True


def test_read_timeout_is_not_retried():
    # Il server sta ancora elaborando: un retry si accoderebbe dietro la richiesta abbandonata
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")
    with patch.object(provider, "ensure_model_loaded", return_value=True), \
         patch("httpx.Client.stream", side_effect=httpx.ReadTimeout("read timed out")) as stream:
        res = provider.chat([{"role": "user", "content": "hi"}], tag=PUBLIC_TAG, role="answer")
    assert stream.call_count == 1
    assert res["content"] == "" and res["error"] == "timeout"


def test_connect_error_is_retried():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")
    lines = ['data: {"choices":[{"delta":{"content":"ok"}}]}', 'data: [DONE]']
    with patch.object(provider, "ensure_model_loaded", return_value=True), \
         patch("httpx.Client.stream", side_effect=[httpx.ConnectError("refused"), _sse(lines)]) as stream:
        res = provider.chat([{"role": "user", "content": "hi"}], tag=PUBLIC_TAG, role="answer")
    assert stream.call_count == 2
    assert res["content"] == "ok" and "error" not in res


def test_http_error_is_reported():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")
    with patch.object(provider, "ensure_model_loaded", return_value=True), \
         patch("httpx.Client.stream", return_value=_sse([], status_code=503)):
        res = provider.chat([{"role": "user", "content": "hi"}], tag=PUBLIC_TAG, role="answer")
    assert res["error"] == "HTTP 503"


_IMAGE_MESSAGE = {"role": "user", "content": [{"type": "text", "text": "descrivi"},
                                              {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}


def _chat_failing_with(status_code, messages):
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")
    with patch.object(provider, "ensure_model_loaded", return_value=True), \
         patch("httpx.Client.stream", return_value=_sse([], status_code=status_code)):
        return provider.chat(messages, tag=PUBLIC_TAG, role="answer")


def test_a_502_on_a_request_with_an_image_is_a_gpu_memory_failure():
    # Il corpo dell'errore di llama-swap non dice «memoria»: conta che il processo sia morto su una richiesta con immagine
    assert _chat_failing_with(502, [_IMAGE_MESSAGE])["error"] == "gpu-memory"


def test_a_502_without_an_image_stays_a_generic_http_error():
    assert _chat_failing_with(502, [{"role": "user", "content": "hi"}])["error"] == "HTTP 502"


def test_other_statuses_with_an_image_stay_generic():
    assert _chat_failing_with(503, [_IMAGE_MESSAGE])["error"] == "HTTP 503"


def test_openai_compat_chat_timings_stream():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="Gemma-4-26B-Q3")

    # Simulate SSE chunks
    lines = [
        'data: {"choices":[{"delta":{"content":"Hi"}}]}',
        'data: {"choices":[{"delta":{"content":" there"}}]}',
        'data: {"choices":[],"timings":{"predicted_per_second":64.2,"predicted_n":5,"prompt_n":8,"cache_n":2}}',
        'data: [DONE]'
    ]
    fake_stream_context = MagicMock()
    fake_stream_response = MagicMock()
    fake_stream_response.status_code = 200
    fake_stream_response.iter_lines.return_value = lines
    fake_stream_context.__enter__.return_value = fake_stream_response

    events = []
    def _cb(ev):
        events.append(ev)

    with patch.object(provider, "ensure_model_loaded", return_value=True):
        with patch("httpx.Client.stream", return_value=fake_stream_context):
            res = provider.chat([{"role": "user", "content": "hi"}], stream_callback=_cb, tag=PUBLIC_TAG, role="answer")
            assert res["content"] == "Hi there"
            assert res["metrics"]["tok_per_s"] == 64.2
            assert res["metrics"]["completion_tokens"] == 5
            assert res["metrics"]["prompt_tokens"] == 10  # 8 + 2
            assert any(e.get("type") == "metrics" and e["metrics"]["tok_per_s"] == 64.2 for e in events)


def test_openai_compat_ensure_model_loaded():
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="Gemma-4-26B-Q3")

    # If already loaded: returns True immediately without calling load_model
    with patch.object(provider, "list_models_with_details", return_value=[{"id": "Gemma-4-26B-Q3", "is_loaded": True}]):
        with patch.object(provider, "load_model") as mock_load:
            assert provider.ensure_model_loaded("Gemma-4-26B-Q3") is True
            mock_load.assert_not_called()

    # If unloaded: calls load_model and waits until loaded
    call_counts = {"count": 0}
    def mock_list():
        call_counts["count"] += 1
        is_now_loaded = call_counts["count"] >= 2
        return [{"id": "Qwen3.8-27B", "is_loaded": is_now_loaded}]

    with patch.object(provider, "list_models_with_details", side_effect=mock_list):
        with patch.object(provider, "load_model", return_value={"status": "ok"}) as mock_load:
            with patch("time.sleep", return_value=None):
                assert provider.ensure_model_loaded("Qwen3.8-27B", timeout=5.0) is True
                mock_load.assert_called_once_with("Qwen3.8-27B")


def test_ensure_model_loaded_fails_fast_when_load_request_fails():
    provider = OpenAICompatProvider(base_url="http://llm.invalid/v1", default_model="m1")
    with patch.object(provider, "list_models_with_details", return_value=[]) as list_mock, \
         patch.object(provider, "load_model", return_value={"status": "error", "detail": "connection refused"}), \
         patch("app.llm.providers.time.sleep") as sleep_mock:
        assert provider.ensure_model_loaded("m1", timeout=180.0) is False
    sleep_mock.assert_not_called()
    assert list_mock.call_count == 1


def test_ensure_model_loaded_waits_until_model_is_loaded():
    provider = OpenAICompatProvider(base_url="http://llm.invalid/v1", default_model="m1")
    states = [[], [{"id": "m1", "is_loaded": False}], [{"id": "m1", "is_loaded": True}]]
    with patch.object(provider, "list_models_with_details", side_effect=states), \
         patch.object(provider, "load_model", return_value={"status": "ok", "detail": {}}), \
         patch("app.llm.providers.time.sleep"):
        assert provider.ensure_model_loaded("m1", timeout=180.0) is True


def test_json_mode_requests_json_output_from_each_provider():
    openai = OpenAICompatProvider("http://localhost:8080/v1", default_model="m")
    off = resolve("m", "off", temperature=0.0)
    assert openai._build_payload([], None, 10, off, json_mode=True)["response_format"] == {"type": "json_object"}
    assert "response_format" not in openai._build_payload([], None, 10, off)
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    constrained = openai._build_payload([], None, 10, off, json_schema=schema)["response_format"]
    assert constrained == {"type": "json_schema", "json_schema": {"name": "response", "schema": schema}}

    reply = MagicMock(status_code=200)
    reply.json.return_value = {"message": {"content": "{}"}}
    ollama = OllamaProvider("http://localhost:11434", default_model="m")
    with patch("httpx.Client.post", return_value=reply) as post:
        ollama.chat([{"role": "user", "content": "hi"}], json_mode=True, tag=PUBLIC_TAG, role="answer")
    assert post.call_args.kwargs["json"]["format"] == "json"


def test_reasoning_payload_follows_the_model_profile():
    msgs = [{"role": "user", "content": "hi"}]
    build = OpenAICompatProvider("http://localhost:8080/v1", default_model="x")._build_payload

    off = build(msgs, "Qwen3.6-35B", 120, resolve("Qwen3.6-35B", "off", temperature=0.1))
    assert off["chat_template_kwargs"] == {"enable_thinking": False} and off["reasoning_budget_tokens"] == 0
    assert off["temperature"] == 0.1 and "presence_penalty" not in off  # output strutturato: solo la temperatura

    plan = build(msgs, "Qwen3.8-27B-Fast", 120, resolve("Qwen3.8-27B-Fast", "high"))
    assert plan["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "xhigh"}
    assert plan["reasoning_budget_tokens"] == EFFORT_CAPS["high"] and plan["reasoning_budget_message"]
    assert plan["temperature"] == 1.0  # mai greedy in modalità ragionamento

    # Sempre ragionante: "off" non porta il budget a 0
    lfm = build(msgs, "LFM2.5-24B-A2B-HugeCtx", 120, resolve("LFM2.5-24B-A2B-HugeCtx", "off", temperature=0.0))
    assert lfm["chat_template_kwargs"]["enable_thinking"] is True and lfm["reasoning_budget_tokens"] == 256
    assert lfm["temperature"] == 0.1

    # Gemma 4 ora ragiona quando la fase lo chiede (prima il nome non era riconosciuto)
    gemma = build(msgs, "Gemma-4-26B-Q4", 120, resolve("Gemma-4-26B-Q4", "low"))
    assert gemma["chat_template_kwargs"] == {"enable_thinking": True} and gemma["top_k"] == 64

    # Senza ragionamento: nessun parametro di ragionamento
    phi = build(msgs, "Phi-4-15B-Q4", 120, resolve("Phi-4-15B-Q4", "high", temperature=0.3))
    assert "chat_template_kwargs" not in phi and "reasoning_budget_tokens" not in phi and phi["temperature"] == 0.3

