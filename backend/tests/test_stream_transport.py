"""Trasporto SSE del turno: eventi `mode` e `content_reset`, il `final` che non si perde (ISS-49b), il battito e gli
header (ISS-48), la risoluzione che non ferma il server (ISS-49c), l'anteprima dell'elenco (ISS-52), la memoria dopo il
`final` (ISS-47) e l'errore del modello nel `final`."""
import asyncio
import json
import queue
import threading
import time
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent import stream_session as stream_module
from app.agent.llm_calls import stream_queue
from app.agent.nodes import routing
from app.agent.nodes.respond import respond_node
from app.agent.stream_session import StreamSession, current_session_var, iter_sse
from app.api import agent_runner
from app.api.main import api
from app.api.routes import threads as threads_routes
from app.memory import thread_store

TOOLS = [{"name": "list_containers", "description": "", "parameters": {"type": "object", "properties": {}}}]


@pytest.fixture
def session():
    sess = StreamSession("t-w1")
    stream_token = stream_queue.set(sess)
    session_token = current_session_var.set(sess)
    yield sess
    stream_queue.reset(stream_token)
    current_session_var.reset(session_token)


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def _drain(sub: queue.Queue) -> list:
    events = []
    while not sub.empty():
        events.append(sub.get_nowait())
    return events


def test_content_reset_empties_the_snapshot_but_keeps_the_reasoning():
    sess = StreamSession("t-reset")
    sess.put({"type": "reasoning", "delta": "penso"})
    sess.put({"type": "content", "delta": "testo da scartare"})
    sess.put({"type": "content_reset"})

    snapshot = sess.get_snapshot()
    assert snapshot["content"] == "" and snapshot["reasoning_content"] == "penso"


# --- ISS-53: modalità ----------------------------------------------------------------------------------------------


def test_the_session_mode_is_none_until_the_router_decides():
    sess = StreamSession("t-mode")
    assert sess.mode is None and sess.get_snapshot()["mode"] is None

    sub, snapshot = sess.attach(always=False)
    assert snapshot is None  # nulla di prodotto: niente snapshot
    sess.set_mode("ask")

    assert _drain(sub) == [{"type": "mode", "mode": "ask"}]
    assert sess.get_snapshot()["mode"] == "ask"
    assert sess.attach(always=False)[1]["mode"] == "ask"  # chi si aggancia dopo la trova nello snapshot


def test_the_router_node_announces_the_mode(session):
    decision = MagicMock(mode="act", web_search_needed=False, web_search_query=None)
    decision.to_dict.return_value = {"mode": "act"}
    sub, _ = session.attach(always=True)
    with patch.object(routing.router, "route_turn", return_value=decision):
        routing.mode_router_node({"task": "ferma il 101"})
    assert _drain(sub) == [{"type": "mode", "mode": "act"}] and session.mode == "act"

    routing.mode_router_node({"task": "x", "preset_route": {"mode": "plan"}})  # il task riusa la decisione
    assert session.mode == "plan"


def test_the_live_message_does_not_invent_a_mode():
    from app.agent.stream_session import create_session, remove_session

    thread = f"t-live-{time.time_ns()}"
    create_session(thread, task="ciao")
    try:
        body = TestClient(api).get(f"/v1/threads/{thread}").json()
    finally:
        remove_session(thread)
    assert body["messages"][-1]["mode"] is None and body["active_snapshot"]["mode"] is None


# --- ISS-49b: il final non si perde ---------------------------------------------------------------------------------


class _SlowBroadcast(StreamSession):
    """Il broadcast del `final` arriva in ritardo: prima lo stato è già `completed`."""

    def broadcast(self, event):
        if isinstance(event, dict) and event.get("type") in ("final", "error"):
            time.sleep(0.4)
        super().broadcast(event)


@pytest.mark.parametrize("terminal", [{"type": "final", "response": {"response": "ok"}}, {"type": "error", "error": "boom"}])
def test_the_terminal_event_is_delivered_even_with_a_delayed_broadcast(terminal):
    sess = _SlowBroadcast("t-late")

    async def run():
        chunks = []
        stream = iter_sse(sess, _never, snapshot_always=True, label="t-late")
        threading.Timer(0.3, sess.put, args=(terminal,)).start()
        async for chunk in stream:
            chunks.append(chunk)
        return chunks

    chunks = asyncio.run(run())
    payloads = [json.loads(c[len("data: "):]) for c in chunks if c.startswith("data: {")]
    assert terminal["type"] in [p["type"] for p in payloads]
    assert chunks[-1] == "data: [DONE]\n\n"


async def _never() -> bool:
    return False


def test_a_stopped_turn_still_closes_the_stream():
    sess = StreamSession("t-stop")

    async def run():
        threading.Timer(0.3, sess.stop).start()
        return [c async for c in iter_sse(sess, _never, snapshot_always=False, label="t-stop")]

    chunks = asyncio.run(run())
    assert any('"status": "stopped"' in c for c in chunks) and chunks[-1] == "data: [DONE]\n\n"


# --- ISS-48: battito e header ----------------------------------------------------------------------------------------


def test_a_ping_comment_follows_a_silence(monkeypatch):
    monkeypatch.setattr(stream_module, "HEARTBEAT_SECONDS", 0.2)
    sess = StreamSession("t-ping")

    async def run():
        threading.Timer(1.5, sess.put, args=({"type": "final", "response": {}},)).start()
        return [c async for c in iter_sse(sess, _never, snapshot_always=False, label="t-ping")]

    chunks = asyncio.run(run())
    assert chunks.count(": ping\n\n") >= 2
    assert chunks[-2].startswith("data: {") and chunks[-1] == "data: [DONE]\n\n"
    assert chunks.index(": ping\n\n") < len(chunks) - 2  # i ping vengono prima del final


def test_an_active_stream_is_not_silent_when_events_flow(monkeypatch):
    monkeypatch.setattr(stream_module, "HEARTBEAT_SECONDS", 0.5)
    sess = StreamSession("t-noping")

    async def run():
        def feed():
            for i in range(4):
                time.sleep(0.2)
                sess.put({"type": "content", "delta": str(i)})
            sess.put({"type": "final", "response": {}})
        threading.Thread(target=feed).start()
        return [c async for c in iter_sse(sess, _never, snapshot_always=False, label="t-noping")]

    assert ": ping\n\n" not in asyncio.run(run())


def test_the_thread_stream_has_the_streaming_headers():
    from app.agent.stream_session import create_session, remove_session

    thread = f"t-hdr-{time.time_ns()}"
    sess = create_session(thread, task="ciao")

    async def fetch():
        transport = httpx.ASGITransport(app=api)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            threading.Timer(0.3, lambda: (sess.set_mode("ask"), sess.put({"type": "final", "response": {"response": "x"}}))).start()
            return await client.get(f"/v1/threads/{thread}/stream")

    try:
        response = asyncio.run(fetch())
    finally:
        remove_session(thread)
    assert response.headers["cache-control"] == "no-cache" and response.headers["x-accel-buffering"] == "no"
    lines = [json.loads(line[len("data: "):]) for line in response.text.splitlines() if line.startswith("data: {")]
    assert [e["type"] for e in lines] == ["sync", "mode", "final"] and lines[0]["mode"] is None


def test_the_empty_stream_and_the_queued_stream_have_the_headers():
    client = TestClient(api)
    empty = client.get("/v1/threads/nessuno/stream")
    assert empty.headers["cache-control"] == "no-cache" and empty.headers["x-accel-buffering"] == "no"

    # Il messaggio a turno in corso: lo stream con il solo evento `queued`
    from app.agent.stream_session import create_session, remove_session

    thread = f"t-queued-{time.time_ns()}"
    busy = create_session(thread, task="in corso")
    agent_runner._begin_turn(thread, busy)
    try:
        queued = agent_runner.run_agent_flow_stream("secondo", thread)
    finally:
        agent_runner._running.pop(thread, None)
        agent_runner._queues.pop(thread, None)
        remove_session(thread)
    assert queued.headers["cache-control"] == "no-cache" and queued.headers["x-accel-buffering"] == "no"


# --- ISS-49c: la risoluzione lenta non ferma il server ---------------------------------------------------------------


def test_health_answers_while_an_approval_resolves_slowly():
    started = threading.Event()
    begin = []

    def slow_resolve(request_id, action, resolved_by="user"):
        begin.append(time.monotonic())
        started.set()
        time.sleep(1.0)  # il tool e la sintesi del modello, nel percorso senza checkpoint
        return {"request_id": request_id, "status": "approved"}

    async def run():
        transport = httpx.ASGITransport(app=api)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            slow = asyncio.create_task(client.post("/v1/approvals/apr_x/resolve", json={"action": "approve"}))
            while not started.is_set():
                await asyncio.sleep(0.01)
            health = await client.get("/v1/health")
            # Dal momento in cui la risoluzione ha iniziato: con una route `async` l'event loop resta fermo per tutto il secondo
            took = time.monotonic() - begin[0]
            return health.status_code, took, (await slow).status_code

    with patch("app.api.routes.approvals.resolve_request", slow_resolve):
        status, took, slow_status = asyncio.run(run())
    assert status == 200 and took < 0.5 and slow_status == 200


# --- ISS-52: anteprima dell'elenco ---------------------------------------------------------------------------------


def test_the_thread_list_has_a_short_preview(tmp_path, monkeypatch):
    from app import startup
    from app.agent.graph import get_checkpointer
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    get_checkpointer.cache_clear()
    startup.init_storage()
    try:
        long_text = ("riga uno\n\n   con   spazi " + "parola " * 100).strip()
        thread_store.save_user_message("t_long", "domanda")
        thread_store.save_assistant_message("t_long", {"response": long_text, "mode": "chat"})
        thread_store.save_user_message("t_short", "ciao")
        thread_store.save_assistant_message("t_short", {"response": "a  b\nc", "mode": "chat"})

        listed = {t["thread_id"]: t for t in TestClient(api).get("/v1/threads").json()}
    finally:
        get_checkpointer.cache_clear()
    assert len(listed["t_long"]["last_message"]) == 200 and "\n" not in listed["t_long"]["last_message"]
    assert listed["t_long"]["last_message"].startswith("riga uno con spazi parola parola")
    assert listed["t_short"]["last_message"] == "a b c"
    assert threads_routes.last_message_preview(None) is None


# --- ISS-47: la memoria del turno dopo il final -----------------------------------------------------------------------


def test_the_episode_is_saved_after_the_answer_is_delivered(session):
    from app.agent.nodes import respond

    saved = threading.Event()
    calls = []

    def remember(task, mode, trace, thread_id, sensitivity=None):
        calls.append(task)
        saved.set()
        return None

    state = {"thread_id": "t1", "task": "Riavvia Immich", "mode": "act", "final_response": "Fatto",
             "execution_trace": [{"tool_name": "exec_lxc_command", "args": {}, "result": {}}]}
    with patch.object(respond, "remember_episode", remember):
        respond_node(state)
        assert not saved.wait(0.3), "l'episodio non deve partire prima della consegna del final"
        session.put({"type": "final", "response": {"response": "Fatto"}})
        assert saved.wait(5) and calls == ["Riavvia Immich"]


def test_an_incognito_turn_saves_nothing(session):
    from app.agent.nodes import respond

    with patch.object(respond, "remember_episode") as remember:
        respond_node({"thread_id": "t1", "task": "x", "mode": "act", "final_response": "ok", "incognito": True,
                      "execution_trace": [{"tool_name": "a"}]})
        session.put(None)
        time.sleep(0.2)
    remember.assert_not_called()


# --- Punto 8: l'errore del modello arriva nel final come errore --------------------------------------------------------


def test_a_normal_response_is_not_an_error():
    response = agent_runner._chat_response({"mode": "chat", "final_response": "ciao", "tag": None}, "t", "chat", "p", "m",
                                           "normal", StreamSession("t"))
    assert response.isError is False and response.error is None


def test_the_error_flag_does_not_leak_into_the_next_turn():
    from app.agent.nodes.intake import intake_node

    assert intake_node({"task": "x", "error": "vecchio"})["error"] is None
