"""T0: la coda dei messaggi per thread (ISS-41) e lo stop su un turno finito (ISS-37).

Il grafo è sostituito da `GatedGraph`: ogni messaggio aspetta un evento che il test apre, così si decide quando un turno
finisce. Nessun modello e nessuna rete."""
import json
import sqlite3
import threading
import time
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.agent import llm_calls, mode_router, turn_checkpoints
from app.agent.nodes.retrieve_memory import recent_turns_node
from app.agent.stream_session import get_session, remove_session
from app.api import agent_runner
from app.api.main import api
from app.core.config import settings
from app.memory import thread_store
from app.security import flows


class GatedGraph:
    """Risponde "risposta a <task>"; il turno di un task con un cancello aspetta che il test lo apra."""

    def __init__(self):
        self.gates = {}
        self.entered = {}
        self.order = []
        self.states = {}
        self.answers, self.label = {}, "public"
        self._lock = threading.Lock()

    def gate(self, task):
        self.gates[task] = threading.Event()
        return self.gates[task]

    def entered_event(self, task):
        with self._lock:
            return self.entered.setdefault(task, threading.Event())

    def invoke(self, state, config=None):
        task = state["task"]
        self.order.append(task)
        self.states[task] = state
        self.entered_event(task).set()
        gate = self.gates.get(task)
        if gate is not None:
            assert gate.wait(10), f"cancello di '{task}' mai aperto"
        return {"final_response": self.answers.get(task, f"risposta a {task}"), "mode": "chat",
                "tag": {"label": self.label, "untrusted": False, "reasons": []}}


@pytest.fixture
def graph(monkeypatch):
    g = GatedGraph()
    monkeypatch.setattr(agent_runner, "get_app_graph", lambda: g)
    monkeypatch.setattr(thread_store, "generate_and_save_title", lambda *a, **k: None)
    return g


@pytest.fixture
def thread():
    tid = f"t-queue-{uuid.uuid4().hex[:10]}"
    yield tid
    # Un test che fallisce non deve lasciare coda o turni ai successivi
    agent_runner._queues.pop(tid, None)
    agent_runner._running.pop(tid, None)
    remove_session(tid)


@pytest.fixture
def client():
    return TestClient(api)


def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _idle(thread_id):
    """Il turno e la coda del thread sono finiti (il lavoratore ha chiuso)."""
    def idle():
        with agent_runner._thread_lock(thread_id):  # sotto il lock, come il passaggio tra due turni
            return thread_id not in agent_runner._running and not agent_runner._queues.get(thread_id)

    return _until(idle)


def _contents(thread_id):
    return [(m["sender"], m["content"]) for m in thread_store.get_thread_messages(thread_id)]


def _final(sess):
    return sess.final_response


# --- Ordine ---------------------------------------------------------------------------------------

def test_a_message_on_a_busy_thread_waits_and_the_history_stays_in_order(graph, thread):
    gate = graph.gate("uno")
    first = agent_runner.submit_turn("uno", thread, model="m")
    assert first.session is not None and first.queued is None
    assert graph.entered_event("uno").wait(5)

    second = agent_runner.submit_turn("due", thread, model="m")
    assert second.session is None and second.queued.position == 1 and second.queued.queue_id
    # Non è nella conversazione finché il suo turno non parte
    assert _contents(thread) == [("user", "uno")]
    queued = agent_runner.queued_turns(thread)
    assert [q["task"] for q in queued] == ["due"] and queued[0]["images"] == 0
    assert queued[0]["queue_id"] == second.queued.queue_id and queued[0]["created_at"]

    gate.set()
    sess2 = second.queued.wait_started(5)
    assert sess2 is not None and get_session(thread) is sess2
    assert _idle(thread)
    assert _contents(thread) == [("user", "uno"), ("assistant", "risposta a uno"), ("user", "due"), ("assistant", "risposta a due")]
    assert graph.order == ["uno", "due"]


def test_the_queue_keeps_the_options_the_message_was_sent_with(graph, thread):
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("due", thread, force_mode="act", model="m2", web_search=False,
                                      images=["data:image/png;base64,AA"], security_mode="dangerous").queued
    assert agent_runner.queued_turns(thread)[0]["images"] == 1
    gate.set()
    assert queued.wait_started(5) is not None and _idle(thread)
    state = graph.states["due"]
    assert state["force_mode"] == "act" and state["model"] == "m2" and state["web_search"] is False
    assert state["images"] == ["data:image/png;base64,AA"] and state["security_mode"] == "dangerous"
    assert thread_store.get_thread_messages(thread)[2]["images"] == ["data:image/png;base64,AA"]


def test_queued_messages_run_in_arrival_order_and_each_final_says_whether_another_follows(graph, thread):
    gate = graph.gate("uno")
    gate_last = graph.gate("tre")
    first = agent_runner.submit_turn("uno", thread, model="m").session
    inbox_first = first.subscribe()
    assert graph.entered_event("uno").wait(5)
    queued = [agent_runner.submit_turn(t, thread, model="m").queued for t in ("due", "tre")]
    assert [q.position for q in queued] == [1, 2]
    gate.set()
    sess2 = queued[0].wait_started(5)
    sess3 = queued[1].wait_started(5)
    inbox_last = sess3.subscribe()
    gate_last.set()
    assert _idle(thread)
    assert graph.order == ["uno", "due", "tre"]
    assert [m[0] for m in _contents(thread)] == ["user", "assistant"] * 3
    assert [c for s, c in _contents(thread) if s == "user"] == ["uno", "due", "tre"]
    assert sess2.final_response["response"] == "risposta a due"

    def finals(inbox):
        events = []
        while not inbox.empty():
            events.append(inbox.get_nowait())
        return [e for e in events if isinstance(e, dict) and e["type"] == "final"]

    assert [e["queued_next"] for e in finals(inbox_first)] == [True]
    assert [e["queued_next"] for e in finals(inbox_last)] == [False]


def test_the_next_turn_is_registered_as_soon_as_the_handoff_happens(graph, thread):
    gate = graph.gate("uno")
    graph.gate("due")  # il secondo resta in corso
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("due", thread, model="m").queued
    gate.set()
    sess2 = queued.wait_started(5)
    # Nessuna finestra in cui il thread risulti libero tra il primo turno e il secondo
    assert get_session(thread) is sess2 and sess2.is_active()
    assert agent_runner.thread_has_active_turn(thread)
    graph.gates["due"].set()
    assert _idle(thread)


def test_nobody_overtakes_the_queue_during_the_handoff(graph, thread):
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    second = agent_runner.submit_turn("due", thread, model="m").queued

    # Il passaggio dal primo turno al secondo si ferma dentro il lock del thread, dopo aver tolto "due" dalla coda
    handoff_reached, release_handoff = threading.Event(), threading.Event()
    real_start_turn = agent_runner.start_turn

    def slow_handoff(task, thread_id, *args, **kwargs):
        if task == "due":
            handoff_reached.set()
            assert release_handoff.wait(10)
        return real_start_turn(task, thread_id, *args, **kwargs)

    results = {}

    def late_submit():
        results["tre"] = agent_runner.submit_turn("tre", thread, model="m")

    with patch.object(agent_runner, "start_turn", slow_handoff):
        gate.set()
        assert handoff_reached.wait(5)
        late = threading.Thread(target=late_submit)
        late.start()
        time.sleep(0.1)
        assert "tre" not in results  # aspetta il lock: il thread non è "libero" per nessuno
        release_handoff.set()
        late.join(5)
        assert second.wait_started(5) is not None

    # Il messaggio arrivato nel passaggio non è partito prima di "due": si è messo in coda dietro
    assert results["tre"].session is None and results["tre"].queued is not None
    assert results["tre"].queued.wait_started(5) is not None and _idle(thread)
    assert graph.order == ["uno", "due", "tre"]
    assert [m[0] for m in _contents(thread)] == ["user", "assistant"] * 3


def test_concurrent_submissions_start_one_turn_and_queue_the_others_in_order(graph, thread):
    gates = [graph.gate(f"m{i}") for i in range(4)]
    barrier = threading.Barrier(4)
    results = {}

    def send(i):
        barrier.wait()
        results[f"m{i}"] = agent_runner.submit_turn(f"m{i}", thread, model="m")

    senders = [threading.Thread(target=send, args=(i,)) for i in range(4)]
    for t in senders:
        t.start()
    for t in senders:
        t.join(5)
    started = [task for task, r in results.items() if r.session is not None]
    assert len(started) == 1
    assert sorted(r.queued.position for r in results.values() if r.queued) == [1, 2, 3]
    for gate in gates:
        gate.set()
    assert _idle(thread)
    # Il turno partito per primo, poi la coda nell'ordine delle posizioni
    expected = started + [t for t, r in sorted(results.items(), key=lambda kv: kv[1].queued.position if kv[1].queued else 0) if r.queued]
    assert graph.order == expected
    assert [m[0] for m in _contents(thread)] == ["user", "assistant"] * 4
    assert [c for s, c in _contents(thread) if s == "user"] == expected


# --- Limite e rimozione ---------------------------------------------------------------------------

def test_the_queue_holds_five_messages_per_thread(graph, thread):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    for i in range(agent_runner.MAX_QUEUED_PER_THREAD):
        assert agent_runner.submit_turn(f"q{i}", thread, model="m").queued.position == i + 1
    with pytest.raises(HTTPException) as err:
        agent_runner.submit_turn("troppi", thread, model="m")
    assert err.value.status_code == 429 and err.value.detail == {"code": "queue_full"}
    assert agent_runner.queued_count(thread) == 5
    graph.gates["uno"].set()
    assert _idle(thread)
    assert graph.order == ["uno", "q0", "q1", "q2", "q3", "q4"]


def test_the_stream_route_answers_429_when_the_queue_is_full(graph, thread, client):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    for i in range(5):
        client.post("/v1/invoke_stream", json={"input": f"q{i}", "thread_id": thread})
    res = client.post("/v1/invoke_stream", json={"input": "troppi", "thread_id": thread})
    assert res.status_code == 429 and res.json()["detail"] == {"code": "queue_full"}
    graph.gates["uno"].set()
    assert _idle(thread)


def test_the_stream_route_on_a_busy_thread_sends_a_single_queued_event(graph, thread, client):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    res = client.post("/v1/invoke_stream", json={"input": "due", "thread_id": thread})
    assert res.status_code == 200
    lines = [line[len("data: "):] for line in res.text.splitlines() if line.startswith("data: ")]
    events = [json.loads(x) for x in lines if x != "[DONE]"]
    assert len(events) == 1 and events[0]["type"] == "queued" and events[0]["thread_id"] == thread
    assert events[0]["position"] == 1 and events[0]["queue_id"] == agent_runner.queued_turns(thread)[0]["queue_id"]
    graph.gates["uno"].set()
    assert _idle(thread)


def test_deleting_a_queued_message_removes_it_for_good(graph, thread, client):
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    removed = agent_runner.submit_turn("togliere", thread, model="m").queued
    kept = agent_runner.submit_turn("tenere", thread, model="m").queued

    body = client.get(f"/v1/threads/{thread}").json()
    assert [q["task"] for q in body["queued"]] == ["togliere", "tenere"]
    assert set(body["queued"][0]) == {"queue_id", "task", "created_at", "images"}
    listed = next(t for t in client.get("/v1/threads").json() if t["thread_id"] == thread)
    assert listed["queued"] == 2 and listed["is_active"] is True

    res = client.delete(f"/v1/threads/{thread}/queue/{removed.queue_id}")
    assert res.status_code == 204 and res.content == b""
    again = client.delete(f"/v1/threads/{thread}/queue/{removed.queue_id}")
    assert again.status_code == 404 and again.json()["detail"] == {"code": "not_queued"}
    assert removed.wait_started(0.5) is None and removed.removed

    gate.set()
    assert kept.wait_started(5) is not None and _idle(thread)
    assert graph.order == ["uno", "tenere"]
    assert [c for s, c in _contents(thread) if s == "user"] == ["uno", "tenere"]
    assert client.get(f"/v1/threads/{thread}").json()["queued"] == []


def test_deleting_a_message_that_already_started_is_not_queued(graph, thread, client):
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("due", thread, model="m").queued
    gate.set()
    assert queued.wait_started(5) is not None and _idle(thread)
    assert client.delete(f"/v1/threads/{thread}/queue/{queued.queue_id}").status_code == 404


def test_wait_started_gives_up_at_the_timeout_and_the_message_stays_queued(graph, thread):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("due", thread, model="m").queued
    assert queued.wait_started(0.05) is None and not queued.removed
    assert agent_runner.queued_count(thread) == 1
    graph.gates["uno"].set()
    assert queued.wait_started(5) is not None and _idle(thread)


# --- Stop (ISS-37) --------------------------------------------------------------------------------

def test_stop_ends_the_running_turn_and_the_queue_still_runs(graph, thread, client):
    gate = graph.gate("uno")
    first = agent_runner.submit_turn("uno", thread, model="m").session
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("due", thread, model="m").queued

    assert client.post("/v1/chat/stop", json={"thread_id": thread}).json() == {"stopped": True}
    assert first.is_stopped()
    assert agent_runner.queued_count(thread) == 1  # lo stop non svuota la coda
    gate.set()
    assert queued.wait_started(5) is not None and _idle(thread)
    assert _contents(thread) == [("user", "uno"), ("assistant", "risposta a uno\n\n[Esecuzione interrotta dall'utente]"),
                                 ("user", "due"), ("assistant", "risposta a due")]


def test_a_stopped_turn_still_occupies_the_thread_until_it_closes(graph, thread):
    gate = graph.gate("uno")
    first = agent_runner.submit_turn("uno", thread, model="m").session
    assert graph.entered_event("uno").wait(5)
    assert agent_runner.stop_turn(thread) is True and not first.is_active()
    # Il lavoratore sta ancora chiudendo: un messaggio nuovo non parte in parallelo, aspetta in coda
    assert agent_runner.thread_has_active_turn(thread)
    queued = agent_runner.submit_turn("due", thread, model="m").queued
    assert queued is not None and graph.order == ["uno"]
    gate.set()
    assert queued.wait_started(5) is not None and _idle(thread)
    assert graph.order == ["uno", "due"]


def _stopped(graph, thread, answer):
    graph.answers["uno"] = answer
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5) and agent_runner.stop_turn(thread)
    return gate


@pytest.mark.parametrize("label", ["public", "private"])
def test_a_stopped_answer_keeps_what_was_already_written(graph, thread, label):
    graph.label = label
    gate = _stopped(graph, thread, "Il primo è Marte, il secondo ")
    following = agent_runner.submit_turn("qual era il secondo?", thread, model="m").queued
    gate.set()
    assert following.wait_started(5) and _idle(thread)
    assert _contents(thread) == [("user", "uno"), ("assistant", f"Il primo è Marte, il secondo\n\n{agent_runner.INTERRUPTED_NOTE}"),
                                 ("user", "qual era il secondo?"), ("assistant", "risposta a qual era il secondo?")]
    assert thread_store.get_thread_messages(thread)[1]["sensitivity"]["label"] == label  # del testo, non della nota


def _on_disk(thread):
    """Quante righe parlano di questa conversazione, per tabella."""
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        return {table: n for table in ("thread_messages", "thread_metadata", "checkpoints", "writes")
                if (n := conn.execute(f"SELECT COUNT(*) FROM {table} WHERE thread_id = ?", (thread,)).fetchone()[0])}


@pytest.mark.parametrize("route", ["one", "all"])
@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("failing", [False, True])
def test_a_conversation_deleted_while_its_turn_works_stays_deleted(graph, thread, client, monkeypatch, route, stopped, failing):
    invoke = graph.invoke

    def late(state, config=None):
        out = invoke(state, config)
        with sqlite3.connect(settings.checkpoint_db_path) as conn:  # come il grafo vero: scrive il suo stato alla fine
            conn.execute("INSERT INTO checkpoints (thread_id, checkpoint_id) VALUES (?, 'c1')", (thread,))
        if failing:
            raise RuntimeError("modello spento")
        return out

    monkeypatch.setattr(graph, "invoke", late)
    gate = graph.gate("uno")
    sess = agent_runner.submit_turn("uno", thread, model="m").session
    queued = agent_runner.submit_turn("due", thread, model="m").queued
    assert graph.entered_event("uno").wait(5)
    if stopped:
        agent_runner.stop_turn(thread)
    assert client.delete(f"/v1/threads/{thread}" if route == "one" else "/v1/threads").status_code == 200
    assert sess.is_stopped() and queued.removed  # nessuno aspetta più la risposta
    gate.set()
    assert _idle(thread) and _on_disk(thread) == {}


@pytest.mark.parametrize("path", ["stream", "sync"])
@pytest.mark.parametrize("incognito", [False, True])
def test_an_incognito_turn_writes_nothing_on_disk(thread, monkeypatch, path, incognito):
    """Con il grafo vero: è lui che scrive lo stato del turno."""
    monkeypatch.setattr(thread_store, "generate_and_save_title", lambda *a, **k: None)
    monkeypatch.setattr(mode_router, "_ask_router_model", lambda *a, **k: {"mode": "chat", "web_search_needed": False})
    during = []
    monkeypatch.setattr(llm_calls, "call_llm", lambda *a, **k: during.append(_on_disk(thread)) or {"content": "Ciao.", "reasoning_content": ""})
    if path == "sync":
        assert agent_runner.run_agent_flow("ciao", thread, incognito=incognito).response == "Ciao."
    else:
        sess = agent_runner.submit_turn("ciao", thread, incognito=incognito).session
        assert _idle(thread) and _final(sess)["response"] == "Ciao."
    assert during and (during[-1] == {}) is incognito
    assert sorted(_on_disk(thread)) == ([] if incognito else ["checkpoints", "thread_messages", "thread_metadata", "writes"])


def test_the_stop_of_an_incognito_turn_leaves_no_note(monkeypatch, graph, thread):
    monkeypatch.setattr(agent_runner, "get_incognito_graph", lambda: graph)
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m", incognito=True)
    assert graph.entered_event("uno").wait(5) and agent_runner.stop_turn(thread)
    gate.set()
    assert _idle(thread) and _on_disk(thread) == {}


def test_the_note_of_a_stop_does_not_make_the_conversation_private(graph, thread):
    graph.answers["uno"] = agent_runner.INTERRUPTED_NOTE  # niente di scritto
    graph.label = "private"
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5) and agent_runner.stop_turn(thread)
    gate.set()
    assert _idle(thread) and _contents(thread)[-1] == ("assistant", "[Esecuzione interrotta dall'utente]")
    # Ciò che il router del turno dopo può mandare sul web
    state = recent_turns_node({"thread_id": thread, "tag": flows.PUBLIC_TAG.to_dict()})
    assert state["routing_tag"]["label"] == "public"


def test_a_message_behind_a_non_empty_queue_never_starts_on_its_own(graph, thread):
    # Thread senza turno in corso ma con la coda piena (il passaggio tra due turni): si mette in fondo
    waiting = agent_runner.QueuedTurn("q_x", thread, "in attesa", None, "2026-11-30T00:00:00+00:00", 1)
    agent_runner._queues[thread] = [waiting]
    late = agent_runner.submit_turn("dopo", thread, model="m")
    assert late.session is None and late.queued.position == 2
    assert graph.order == []


def test_stop_on_a_finished_turn_writes_nothing(graph, thread, client):
    agent_runner.submit_turn("uno", thread, model="m")
    assert _idle(thread)
    before = _contents(thread)
    assert get_session(thread) is not None  # la sessione finita è ancora nel registro
    assert client.post("/v1/chat/stop", json={"thread_id": thread}).json() == {"stopped": False}
    assert agent_runner.stop_turn(thread) is False
    assert _contents(thread) == before
    assert not get_session(thread).is_stopped()
    assert client.post("/v1/chat/stop", json={"thread_id": "t-mai-esistito"}).json() == {"stopped": False}


# --- Percorsi sincroni e ripresa -------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/v1/invoke", "/v1/act", "/v1/plan"])
def test_sync_routes_answer_409_on_a_busy_thread(graph, thread, client, path):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    res = client.post(path, json={"input": "due", "thread_id": thread})
    assert res.status_code == 409 and res.json()["detail"] == {"code": "thread_busy"}
    assert graph.order == ["uno"]
    assert _contents(thread) == [("user", "uno")]  # il messaggio rifiutato non è salvato
    graph.gates["uno"].set()
    assert _idle(thread)


def test_sync_route_answers_409_while_messages_wait_in_the_queue(graph, thread, client):
    # Il passaggio tra due turni: il thread non ha un turno in corso ma la coda non è vuota
    agent_runner._queues[thread] = [agent_runner.QueuedTurn("q_x", thread, "in attesa", None, "2026-11-30T00:00:00+00:00", 1)]
    res = client.post("/v1/invoke", json={"input": "tre", "thread_id": thread})
    assert res.status_code == 409 and res.json()["detail"] == {"code": "thread_busy"}
    assert graph.order == []


def test_a_sync_turn_hands_over_to_the_queue_when_it_ends(graph, thread):
    gate = graph.gate("sync")
    result = {}
    runner = threading.Thread(target=lambda: result.update(resp=agent_runner.run_agent_flow("sync", thread, model="m")))
    runner.start()
    assert graph.entered_event("sync").wait(5)
    queued = agent_runner.submit_turn("dopo", thread, model="m").queued
    assert queued is not None
    gate.set()
    runner.join(5)
    assert result["resp"].response == "risposta a sync"
    assert queued.wait_started(5) is not None and _idle(thread)
    assert graph.order == ["sync", "dopo"]
    assert [m[0] for m in _contents(thread)] == ["user", "assistant"] * 2


def test_a_resumed_turn_hands_over_to_the_queue_when_it_ends(graph, thread):
    release = threading.Event()
    checkpoint = {"kind": "loop", "state": {"constructor": {"meta": {"thread_id": thread, "task": "ferma", "mode": "act"}}}}
    entered = threading.Event()

    def blocking_resume(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return {"final_response": "Turno ripreso.", "execution_trace": []}

    with patch.object(agent_runner, "resume_checkpoint", blocking_resume):
        request_id = f"apr_{uuid.uuid4().hex[:8]}"
        turn_checkpoints.save(request_id, "loop", checkpoint["state"])
        agent_runner.start_turn_resume(checkpoint, request_id, True)
        assert entered.wait(5)
        assert agent_runner.thread_has_active_turn(thread)
        inbox = get_session(thread).subscribe()
        queued = agent_runner.submit_turn("dopo", thread, model="m").queued
        assert queued is not None
        release.set()
        sess = queued.wait_started(5)
    assert sess is not None and _idle(thread)
    events = []
    while not inbox.empty():
        events.append(inbox.get_nowait())
    assert [e["queued_next"] for e in events if isinstance(e, dict) and e["type"] == "final"] == [True]
    assert graph.order == ["dopo"]
    assert _contents(thread)[-2:] == [("user", "dopo"), ("assistant", "risposta a dopo")]


def test_start_turn_refuses_a_busy_thread_without_saving_anything(graph, thread):
    graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    with pytest.raises(agent_runner.ThreadBusyError):
        agent_runner.start_turn("due", thread, model="m")
    assert _contents(thread) == [("user", "uno")]
    graph.gates["uno"].set()
    assert _idle(thread)


def test_check_and_creation_of_the_session_are_atomic(graph, thread, monkeypatch):
    graph.gate("a")
    graph.gate("b")
    real_tag = agent_runner._input_tag

    def slow_tag(*args, **kwargs):
        time.sleep(0.2)  # il primo resta a lungo tra il controllo e la creazione della sessione
        return real_tag(*args, **kwargs)

    monkeypatch.setattr(agent_runner, "_input_tag", slow_tag)
    outcomes = []

    def start(task):
        try:
            agent_runner.start_turn(task, thread, model="m")
            outcomes.append("started")
        except agent_runner.ThreadBusyError:
            outcomes.append("busy")

    workers = [threading.Thread(target=start, args=(t,)) for t in ("a", "b")]
    for w in workers:
        w.start()
    for w in workers:
        w.join(5)
    assert sorted(outcomes) == ["busy", "started"]
    for gate in graph.gates.values():
        gate.set()
    assert _idle(thread)


def test_deleting_the_thread_drops_its_queue(graph, thread, client):
    gate = graph.gate("uno")
    agent_runner.submit_turn("uno", thread, model="m")
    assert graph.entered_event("uno").wait(5)
    queued = agent_runner.submit_turn("dopo", thread, model="m").queued

    assert client.delete(f"/v1/threads/{thread}").status_code == 200
    assert queued.wait_started(0.5) is None and queued.removed
    gate.set()
    assert _idle(thread)
    assert graph.order == ["uno"]  # il messaggio in coda non parte su una conversazione eliminata
