"""Le statistiche delle chiamate (metrics.db): attesa della prima parola, avvii a freddo, errori per tipo, chiamate da
sole o insieme ad altre; il database di prima e il riepilogo dell'osservabilità. Server dei provider finto
(httpx.MockTransport): nessuna rete."""
import json
import sqlite3
import threading
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.agent import llm_calls, turn_checkpoints
from app.agent.stream_session import StreamSession, current_session_var, get_session, remove_session
from app.api import agent_runner
from app.core.config import settings
from app.llm import providers
from app.llm.providers import CloudOpenAIProvider, OllamaProvider, OpenAICompatProvider, fallback_provider_name
from app.memory import chat_modes, thread_store
from app.observability import report, store
from app.observability.turns import observe_turn
from app.security.flows import PUBLIC_TAG
from app.tasks import gate

PAUSE = 0.06
PAUSE_MS = 60


@pytest.fixture(autouse=True)
def metrics_db():
    Path(settings.metrics_db_path).unlink(missing_ok=True)
    store.init_metrics_db()
    yield


def rows():
    return store.select("SELECT * FROM llm_calls ORDER BY id")


def delta(**fields):
    return {"choices": [{"delta": fields}]}


FINISH = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
TIMINGS = {"prompt_n": 10, "predicted_n": 20, "cache_n": 0, "prompt_ms": 5, "predicted_ms": 200, "predicted_per_second": 100.0}
TOOL_DELTA = delta(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "web_search", "arguments": "{}"}}])


class Body(httpx.SyncByteStream):
    """Lo stream: un numero tra i pezzi è una pausa in secondi, un'eccezione interrompe la lettura."""

    def __init__(self, steps):
        self.steps = steps

    def __iter__(self):
        for step in self.steps:
            if isinstance(step, float):
                time.sleep(step)
            elif isinstance(step, Exception):
                raise step
            elif step == "[DONE]":
                yield b"data: [DONE]\n\n"
            else:
                yield f"data: {json.dumps(step)}\n\n".encode()


def sse(*steps):
    return httpx.Response(200, stream=Body(steps))


def good():
    return sse(delta(content="bene"), FINISH, "[DONE]")


class Server:
    """llama-swap finto: elenco dei modelli, stato dei processi, caricamento e chat. `answers`: una risposta (o
    un'eccezione) per ogni richiesta di chat; l'ultima si ripete."""

    def __init__(self, monkeypatch, *answers, loaded=True, upstream=None, polls_to_load=1):
        self.answers = list(answers)
        self.loaded = loaded
        self.upstream = upstream
        self.polls_to_load = polls_to_load
        self.load_requested = False
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
        self.provider = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name())

    def _handle(self, request):
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "model-a"}]})
        if path == "/running":
            if self.load_requested:
                self.polls_to_load -= 1
                self.loaded = self.loaded or self.polls_to_load <= 0
            return httpx.Response(200, json={"running": [{"model": "model-a", "state": "ready"}] if self.loaded else []})
        if path.startswith("/upstream/"):
            if self.upstream is not None:
                return self.upstream
            self.load_requested = True
            raise httpx.ReadTimeout("sta caricando", request=request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def chat(self, **kwargs):
        kwargs.setdefault("role", "answer")
        kwargs.setdefault("messages", [{"role": "user", "content": "ciao"}])
        return self.provider.chat(kwargs.pop("messages"), tag=PUBLIC_TAG, **kwargs)


# --- Attesa della prima parola -------------------------------------------------------------------------------


@pytest.mark.parametrize("first", [delta(content="Ciao"), delta(reasoning_content="penso")], ids=["content", "reasoning"])
def test_first_word_wait_is_measured_at_the_first_piece_not_at_the_end(monkeypatch, first):
    server = Server(monkeypatch, sse(delta(role="assistant"), PAUSE, first, PAUSE, delta(content="fine"), FINISH, "[DONE]"))
    result = server.chat()
    [row] = rows()
    assert PAUSE_MS <= row["first_token_ms"] <= row["duration_ms"] - PAUSE_MS
    assert "first_word_at" not in result


def test_a_call_without_text_or_reasoning_has_no_first_word(monkeypatch):
    server = Server(monkeypatch, sse(TOOL_DELTA, FINISH, "[DONE]"), httpx.Response(500))
    server.chat(tools=[{"type": "function", "function": {"name": "web_search", "parameters": {}}}])
    server.chat()
    assert [r["first_token_ms"] for r in rows()] == [None, None]


def test_each_attempt_of_a_failed_stream_has_its_own_first_word(monkeypatch):
    failed = sse(PAUSE, delta(reasoning_content="penso"), {"error": {"message": "x", "code": 500}})
    server = Server(monkeypatch, failed, sse(delta(content="bene"), FINISH, "[DONE]"))
    server.chat()
    first, second = rows()
    assert first["first_token_ms"] >= PAUSE_MS and first["error_type"] == "stream"
    assert second["first_token_ms"] < PAUSE_MS and second["error_type"] is None


def test_ollama_streaming_records_the_first_word(monkeypatch):
    lines = [{"message": {"content": ""}}, {"message": {"content": "ciao"}}, {"done": True}]
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines)))
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    ollama = OllamaProvider("http://ollama.invalid", "m")
    result = ollama.chat([{"role": "user", "content": "x"}], tag=PUBLIC_TAG, role="answer", stream_callback=lambda e: None)
    assert rows()[0]["first_token_ms"] is not None and result["content"] == "ciao" and "first_word_at" not in result


# --- Avvii a freddo ------------------------------------------------------------------------------------------


def test_load_wait_is_saved_only_for_the_call_that_waited(monkeypatch):
    real_sleep = time.sleep
    monkeypatch.setattr(providers.time, "sleep", lambda s: real_sleep(PAUSE))
    server = Server(monkeypatch, good(), good(), loaded=False, polls_to_load=1)
    server.chat()
    server.chat()
    first, second = rows()
    assert first["load_ms"] >= PAUSE_MS and first["duration_ms"] >= first["load_ms"]
    assert second["load_ms"] is None


@pytest.mark.parametrize("upstream", [httpx.Response(200), httpx.Response(404)], ids=["already-loaded", "cannot-load"])
def test_no_load_wait_when_the_server_does_not_load(monkeypatch, upstream):
    server = Server(monkeypatch, good(), loaded=False, upstream=upstream)
    server.chat()
    assert rows()[0]["load_ms"] is None


def test_a_load_that_ends_in_a_user_stop_still_records_the_wait(monkeypatch):
    server = Server(monkeypatch, good(), loaded=False, polls_to_load=100)
    sess = StreamSession("t-load-stop")
    token = current_session_var.set(sess)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sess.stop())
    try:
        server.chat()
    finally:
        current_session_var.reset(token)
    [row] = rows()
    assert row["load_ms"] is not None and row["error_type"] == "stopped" and row["error"] is None


# --- Errori per tipo -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer, expected", [
    (httpx.Response(500), "http_500"),
    (httpx.Response(429, json={"error": {"message": "piano"}}), "http_429"),
    (httpx.ReadTimeout("lento"), "timeout"),
    (httpx.ConnectError("giù"), "connection"),
    (sse(delta(content="a"), httpx.ReadError("caduta")), "connection"),
    (sse(delta(content="a"), httpx.ReadTimeout("fermo")), "timeout"),
    (sse(delta(content="a")), "stream"),
    (ValueError("altro"), "other"),
], ids=["500", "429", "timeout", "connect", "read-error", "stream-timeout", "cut-stream", "other"])
def test_an_error_is_saved_with_its_type(monkeypatch, answer, expected):
    server = Server(monkeypatch, answer)
    result = server.chat(stream_callback=lambda e: None)
    assert "error_type" not in result and result["error"]
    assert {r["error_type"] for r in rows()} == {expected}


def test_a_502_with_an_image_is_a_502(monkeypatch):
    server = Server(monkeypatch, httpx.Response(502))
    image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    server.chat(messages=[{"role": "user", "content": image}])
    assert rows()[0]["error"] == providers.GPU_MEMORY_REASON and rows()[0]["error_type"] == "http_502"


def test_a_cloud_403_is_a_403(monkeypatch):
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda r: httpx.Response(403, json={"message": "no"}))
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    cloud = CloudOpenAIProvider("http://cloud.invalid/v1", ["big"], "cloud", api_key="chiave-inventata")
    cloud.chat([{"role": "user", "content": "x"}], tag=PUBLIC_TAG, role="answer")
    [row] = rows()
    assert row["error_type"] == "http_403" and row["concurrent"] is None  # non è il modello locale


def test_the_type_survives_the_incognito_redaction(monkeypatch):
    server = Server(monkeypatch, httpx.Response(500))
    token = chat_modes.incognito_var.set(True)
    try:
        server.chat()
    finally:
        chat_modes.incognito_var.reset(token)
    assert rows()[0]["error"] == "Errore in un turno in incognito" and rows()[0]["error_type"] == "http_500"


def test_a_user_stop_is_not_an_error(monkeypatch):
    sess = StreamSession("t-stop")
    server = Server(monkeypatch, sse(delta(content="a"), delta(content="b"), FINISH, "[DONE]"))
    token = current_session_var.set(sess)
    try:
        server.chat(stream_callback=lambda e: sess.stop() if e["type"] == "content" else None)
    finally:
        current_session_var.reset(token)
    [row] = rows()
    assert row["error"] is None and row["error_type"] == "stopped"


def test_a_task_stopped_before_the_call_counts_as_stopped(monkeypatch):
    server = Server(monkeypatch, good())
    monkeypatch.setattr(gate, "provider_call", lambda local, slots=None, model=None: (_ for _ in ()).throw(gate.GateAborted()))
    server.chat()
    [row] = rows()
    assert row["error_type"] == "stopped" and row["concurrent"] is None


# --- Da sola o insieme ad altre ------------------------------------------------------------------------------


def test_concurrent_counts_the_other_local_calls_in_progress():
    provider = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name())
    inside, release = threading.Event(), threading.Event()

    def slow(messages, **kwargs):
        if messages[0]["content"] == "lenta":
            inside.set()
            assert release.wait(5)
        return {"content": "ok", "metrics": {}}

    def chat(text):
        provider.chat([{"role": "user", "content": text}], tag=PUBLIC_TAG, role="answer")

    provider._chat = slow
    first = threading.Thread(target=chat, args=("lenta",))
    first.start()
    assert inside.wait(5)
    chat("veloce")
    release.set()
    first.join(5)
    chat("dopo")
    # In ordine di fine: la veloce (con un'altra in corso), la lenta (partita da sola), quella dopo
    assert [r["concurrent"] for r in rows()] == [1, 0, 0]


def test_a_call_that_raises_leaves_no_one_in_progress():
    provider = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name())
    provider._chat = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        provider.chat([{"role": "user", "content": "x"}], tag=PUBLIC_TAG, role="answer")
    provider._chat = lambda *a, **k: {"content": "ok", "metrics": {}}
    provider.chat([{"role": "user", "content": "x"}], tag=PUBLIC_TAG, role="answer")
    assert rows()[-1]["concurrent"] == 0


def test_the_second_attempt_counts_again_who_is_in_progress(monkeypatch):
    server = Server(monkeypatch, sse({"error": {"message": "x", "code": 500}}), good())
    extra = providers._LOCAL_CALLS.running(True)
    original = server.provider._chat
    started = []

    def chat(*args, **kwargs):
        if not started:  # durante il primo tentativo parte un'altra chiamata, ancora in corso al secondo
            extra.__enter__()
        started.append(True)
        return original(*args, **kwargs)

    server.provider._chat = chat
    try:
        server.chat()
    finally:
        extra.__exit__(None, None, None)
    assert [r["concurrent"] for r in rows()] == [0, 1]


# --- Attesa della risposta nel turno -------------------------------------------------------------------------


def test_the_turn_saves_when_the_first_piece_of_the_answer_left():
    sess = StreamSession("t-first-answer")
    with observe_turn("t-first-answer", "chat", answered_at=lambda: sess.first_answer_at):
        sess.put({"type": "reasoning", "delta": "penso"})
        sess.put({"type": "content", "delta": "una bozza"})
        sess.put({"type": "content_reset"})  # non era la risposta
        time.sleep(PAUSE)
        sess.put({"type": "content", "delta": ""})
        sess.put({"type": "content", "delta": "la risposta"})
        time.sleep(PAUSE)
        sess.put({"type": "content", "delta": " continua"})
    with observe_turn("t-no-stream", "chat", answered_at=lambda: None):
        pass
    with observe_turn("t-automation", "automation"):
        pass
    first, second, third = store.select("SELECT * FROM turns ORDER BY id")
    assert PAUSE_MS <= first["first_answer_ms"] <= first["duration_ms"] - PAUSE_MS
    assert second["first_answer_ms"] is None and third["first_answer_ms"] is None


class _Graph:
    def invoke(self, state, config=None):
        current_session_var.get().put({"type": "content", "delta": "ciao"})
        return {"final_response": "ciao", "mode": "chat", "tag": PUBLIC_TAG.to_dict()}


def _turn_row(thread_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        found = store.select("SELECT * FROM turns WHERE turn_key = ?", (thread_id,))
        if found and get_session(thread_id) is None or found and not get_session(thread_id).is_active():
            return found[-1]
        time.sleep(0.02)
    raise AssertionError("turno non registrato")


def test_a_web_turn_records_the_wait_for_the_answer():
    thread = f"t-stats-{time.time_ns()}"
    with patch.object(agent_runner, "get_app_graph", return_value=_Graph()), \
            patch.object(thread_store, "generate_and_save_title"):
        agent_runner.start_turn("ciao", thread, model="m")
        assert _turn_row(thread)["first_answer_ms"] is not None
    remove_session(thread)


def test_a_resumed_turn_records_the_wait_for_the_answer(monkeypatch):
    thread = f"t-stats-resume-{time.time_ns()}"

    def resumed(checkpoint, request_id, approved):
        current_session_var.get().put({"type": "content", "delta": "fatto"})
        return {"final_response": "fatto", "tag": PUBLIC_TAG.to_dict()}

    monkeypatch.setattr(agent_runner, "resume_checkpoint", resumed)
    monkeypatch.setattr(agent_runner, "respond_node", lambda state: {})
    turn_checkpoints.save("apr_x", "plan", {"meta": {"thread_id": thread, "mode": "act"}})
    agent_runner.start_turn_resume(turn_checkpoints.load("apr_x"), "apr_x", True)
    assert _turn_row(thread)["first_answer_ms"] is not None
    remove_session(thread)


def test_an_answer_streamed_by_a_model_call_is_timed_end_to_end(monkeypatch):
    """Il testo passa da `call_llm` alla sessione: è lì che il turno legge il primo pezzo."""
    server = Server(monkeypatch, sse(PAUSE, delta(content="ciao"), PAUSE, FINISH, "[DONE]"))
    sess = StreamSession("t-e2e")
    session_token, queue_token = current_session_var.set(sess), llm_calls.stream_queue.set(sess)
    try:
        with patch.object(llm_calls, "get_provider", return_value=server.provider), \
                observe_turn("t-e2e", "chat", answered_at=lambda: sess.first_answer_at):
            llm_calls.call_llm("ciao", tag=PUBLIC_TAG, role="answer")
    finally:
        llm_calls.stream_queue.reset(queue_token)
        current_session_var.reset(session_token)
    [turn] = store.select("SELECT * FROM turns")
    assert PAUSE_MS <= turn["first_answer_ms"] <= turn["duration_ms"] - PAUSE_MS


# --- Database di prima e riepilogo ---------------------------------------------------------------------------


def _llm_row(**overrides):
    row = {"ts": store.now_iso(), "turn_key": "t", "provider": "llamacpp", "model": "m", "prompt_tokens": 100,
           "cached_tokens": 0, "completion_tokens": 40, "prompt_ms": 50, "completion_ms": 400, "duration_ms": 500,
           "error": None}
    row.update(overrides)
    store._insert("llm_calls", row)


def test_an_older_database_gains_the_columns_and_its_rows_do_not_distort():
    Path(settings.metrics_db_path).unlink()
    conn = sqlite3.connect(settings.metrics_db_path)
    conn.executescript(store.SCHEMA)  # le tabelle senza nessuna colonna aggiunta dopo
    conn.close()
    _llm_row(error="HTTP 500")  # prima del tipo di errore
    _llm_row()
    store.insert_turn({"ts": store.now_iso(), "turn_key": "t", "source": "chat", "status": "ok", "duration_ms": 900})

    store.init_metrics_db()
    store.init_metrics_db()  # una seconda volta non cambia nulla

    data = report.summary(24)
    nothing = {"count": 0, "p50_ms": None, "p95_ms": None}
    assert data["llm"]["first_token"] == nothing and data["llm"]["cold_starts"] == nothing
    assert data["turns"]["first_answer"] == nothing
    assert data["server_errors"] == []
    assert data["llm"]["errors"] == 1 and data["models"][0]["gen_tok_s"] == 100.0
    assert data["models"][0]["alone"] == {"calls": 0, "gen_tok_s": None}
    assert data["models"][0]["together"] == {"calls": 0, "gen_tok_s": None}


def test_summary_reports_waits_speeds_by_role_concurrency_and_errors():
    _llm_row(role="answer", first_token_ms=100, concurrent=0)
    _llm_row(role="answer", first_token_ms=300, load_ms=4000, concurrent=1, completion_ms=800)
    _llm_row(role="route", first_token_ms=900, concurrent=2, completion_ms=800, prompt_ms=100)
    _llm_row(role="route", concurrent=0, error="HTTP 500", error_type="http_500", prompt_ms=None, completion_ms=None)
    _llm_row(role="route", error="HTTP 500", error_type="http_500", prompt_ms=None)
    _llm_row(role="route", error="timeout", error_type="timeout", prompt_ms=None)
    _llm_row(role="route", error_type="stopped", prompt_ms=None)
    _llm_row(role="route", error="vecchio", prompt_ms=None)  # di prima del tipo
    _llm_row(provider="cloud", model="big", prompt_ms=None, error_type="stopped")
    for wait in (1000, 3000, None):
        store.insert_turn({"ts": store.now_iso(), "turn_key": "t", "source": "chat", "status": "ok",
                           "duration_ms": 5000, "first_answer_ms": wait})

    data = report.summary(24)
    assert data["llm"]["first_token"] == {"count": 3, "p50_ms": 300, "p95_ms": 900}
    assert data["llm"]["cold_starts"] == {"count": 1, "p50_ms": 4000, "p95_ms": 4000}
    assert data["turns"]["first_answer"] == {"count": 2, "p50_ms": 1000, "p95_ms": 3000}
    by_role = {r["role"]: r for r in data["roles"]}
    # answer: 80 token in 1200 ms, 200 token di prompt in 100 ms
    assert (by_role["answer"]["gen_tok_s"], by_role["answer"]["prompt_tok_s"]) == (66.7, 2000.0)
    assert (by_role["route"]["gen_tok_s"], by_role["route"]["prompt_tok_s"]) == (50.0, 1000.0)
    local = next(m for m in data["models"] if m["provider"] == "llamacpp")
    assert local["alone"] == {"calls": 1, "gen_tok_s": 100.0}  # quella fallita senza tempi non conta
    assert local["together"] == {"calls": 2, "gen_tok_s": 50.0}
    assert data["server_errors"] == [
        {"provider": "cloud", "errors": 0, "kinds": {}, "stopped": 1},
        {"provider": "llamacpp", "errors": 3, "kinds": {"http_500": 2, "timeout": 1}, "stopped": 1},
    ]
