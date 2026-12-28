"""T1: i turni act e plan diventano task del nostro loop (docs/tasks/T1_CONTRACT.md).

Il grafo è quello vero, con i nodi che chiamerebbero un modello sostituiti: il router finto risponde la modalità scelta
dal test, i sottografi act e plan finti emettono un passo e, con un cancello, aspettano che il test lo apra. Nessuna
chiamata a un modello (`LLMProvider.chat` fallisce il test) e nessuna rete."""
import threading
import time
import uuid
from collections import defaultdict
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from test_channels import LINK_BASE, FakeChannel

from app.agent import graph as graph_module
from app.agent import llm_calls, mode_router, turn_checkpoints
from app.agent.agent_loop import run_agent_loop
from app.agent.mode_router import RouteDecision
from app.agent.nodes import respond as respond_module
from app.agent.nodes import retrieve_memory
from app.agent.nodes.delegate import FIXED_REPLY
from app.agent.step_events import emit_progress, emit_step
from app.agent.stream_session import get_session, remove_session
from app.agent.tool_schemas import ToolSelection
from app.agent.turn_resume import turn_meta
from app.api import agent_runner
from app.api.main import api
from app.channels import hub as hub_module
from app.channels.base import Capabilities, InboundMessage
from app.channels.hub import ChannelHub
from app.core.config import settings
from app.llm import providers
from app.memory import thread_store
from app.observability import store as metrics_store
from app.security import approvals
from app.security.flows import Label
from app.tasks import gate, store
from app.tasks import manager as manager_module
from app.tasks.manager import CANCELED_TEXT, RESTART_REASON, TaskManager, task_key

PRIVATE = {"label": "private", "untrusted": False, "reasons": ["test"]}
INTERNAL = {"label": "internal", "untrusted": False, "reasons": ["test"]}
CLOUD = "cloud-test"


def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class World:
    """Ciò che i nodi finti fanno e ricordano."""

    def __init__(self):
        self.routes = {}  # testo -> modalità del router
        self.efforts = {}  # testo -> sforzo che il router finto dichiara ("quick" | "long"); assente = non deciso
        self.router_calls = []
        self.gates = {}  # testo -> evento che il sottografo aspetta tra il primo e il secondo passo
        self.entered = defaultdict(threading.Event)
        # Il task è fermo al cancello, con il passo `create_event` già registrato
        self.at_gate = defaultdict(threading.Event)
        self.node_states = []  # stato ricevuto da act e plan
        self.memory_reads = []
        self.episodes = []
        self.results = {}  # testo -> stato restituito dal sottografo (al posto della risposta di base)
        self.behaviours = {}  # testo -> funzione(stato) che fa da sottografo
        self.model_calls = 0
        self.graph = None

    def gate(self, text):
        self.gates[text] = threading.Event()
        return self.gates[text]

    def subgraph(self, state):
        text = state["task"]
        self.node_states.append(dict(state))
        self.entered[text].set()
        if text in self.behaviours:
            return self.behaviours[text](state)
        emit_step("start", 1, "list_events", "list_events(day: oggi)")
        emit_step("end", 1, "list_events", "list_events(day: oggi)", ok=True)
        gate_event = self.gates.get(text)
        if gate_event is not None:
            emit_step("start", 2, "create_event", "create_event(title: cena)")
            self.at_gate[text].set()
            assert gate_event.wait(10), f"cancello di '{text}' mai aperto"
            emit_step("end", 2, "create_event", "create_event(title: cena)", ok=True)
        return self.results.get(text, {"final_response": f"fatto: {text}", "execution_trace": [{"tool_name": "list_events"}],
                                       "tag": PRIVATE})


@pytest.fixture
def world(monkeypatch):
    w = World()

    def route_turn(user_input, previous_mode=None, last_tool_used=None, conversation_context=None, force_mode=None, **kw):
        w.router_calls.append(user_input)
        return RouteDecision(mode=force_mode or w.routes.get(user_input, "chat"), web_search_needed=False,
                             effort=w.efforts.get(user_input))

    def memory(state):
        w.memory_reads.append({"key": state["thread_id"], "thread": retrieve_memory.context_thread(state),
                               "history": [m["content"] for m in retrieve_memory._history(state)]})
        return {"memory_context": ""}

    def no_model(self, *args, **kwargs):
        w.model_calls += 1
        raise AssertionError("chiamata a un modello in un test dei task")

    # Questi test provano i task, non la scelta: ogni canale delega sempre (la scelta ha i suoi test più sotto)
    for channel in ("web", "telegram", "other"):
        monkeypatch.setattr(settings, f"tasks_delegation_{channel}", "always")
    monkeypatch.setattr(mode_router, "route_turn", route_turn)
    monkeypatch.setattr(graph_module, "retrieve_memory_node", memory)
    monkeypatch.setattr(graph_module, "web_prefetch_node", lambda state: {})
    monkeypatch.setattr(graph_module, "act_graph_node", w.subgraph)
    monkeypatch.setattr(graph_module, "plan_graph_node", w.subgraph)
    monkeypatch.setattr(graph_module, "chat_graph_node", lambda state: {"final_response": f"chat: {state['task']}"})
    monkeypatch.setattr(respond_module, "remember_episode", lambda *args, **kw: w.episodes.append(args) or False)
    monkeypatch.setattr(providers.LLMProvider, "chat", no_model)
    monkeypatch.setattr(thread_store, "generate_and_save_title", lambda *a, **k: None)
    monkeypatch.setattr(gate, "INTERACTIVE_GRACE_SECONDS", 0.0)
    monkeypatch.setattr(manager_module, "_manager", TaskManager())
    w.graph = graph_module.build_graph()
    monkeypatch.setattr(agent_runner, "get_app_graph", lambda: w.graph)
    monkeypatch.setattr(agent_runner, "get_incognito_graph", lambda: w.graph)
    yield w
    for event in w.gates.values():
        event.set()
    assert _until(lambda: not manager_module.get_manager().running()), "un task è rimasto in esecuzione"


@pytest.fixture
def thread():
    tid = f"t-task-{uuid.uuid4().hex[:10]}"
    yield tid
    agent_runner._queues.pop(tid, None)
    agent_runner._running.pop(tid, None)
    remove_session(tid)


@pytest.fixture
def client():
    return TestClient(api)


def _idle(thread_id):
    def idle():
        with agent_runner._thread_lock(thread_id):
            return thread_id not in agent_runner._running and not agent_runner._queues.get(thread_id)
    return _until(idle)


def _turn(text, thread_id, **kwargs):
    """Un turno in streaming (Web UI): la risposta finale, dopo che il turno ha chiuso."""
    sess = agent_runner.submit_turn(text, thread_id, model="m", **kwargs).session
    assert sess is not None and _idle(thread_id)
    return sess.final_response


def _status(task_id, status, timeout=5.0):
    assert _until(lambda: store.get(task_id)["status"] == status, timeout), \
        f"task {task_id}: {store.get(task_id)['status']} invece di {status}"
    return store.get(task_id)


def _finished(task_id, status=store.COMPLETED):
    task = _status(task_id, status)
    assert _until(lambda: task_id not in manager_module.get_manager().running())
    return task


def _messages(thread_id):
    return thread_store.get_thread_messages(thread_id)


# --- Quando nasce un task ----------------------------------------------------------------------------

def test_an_act_turn_creates_a_task_and_ends_with_the_fixed_reply_without_calling_the_model(world, thread):
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")

    final = _turn("sposta la cena", thread)

    assert final["response"] == FIXED_REPLY and final["mode"] == "task"
    task_id = final["task"]["task_id"]
    assert final["task"] == {"task_id": task_id, "status": "submitted", "request": "sposta la cena"}
    assert task_id.startswith("tsk_") and len(task_id) == 16
    # La risposta fissa non porta i dati della conversazione: un canale la consegna senza conferma
    assert final["sensitivity"]["label"] == "public"
    # La conversazione è libera mentre il task lavora
    assert world.entered["sposta la cena"].wait(5)
    assert not agent_runner.thread_has_active_turn(thread)
    stored = _messages(thread)
    assert [(m["sender"], m["content"]) for m in stored] == [("user", "sposta la cena"), ("assistant", FIXED_REPLY)]
    assert stored[1]["task"]["task_id"] == task_id and stored[1]["task_id"] is None and stored[1]["mode"] == "task"
    # Dopo il router, nel turno che delega, nessun nodo: la memoria letta è solo quella del task, il router una volta
    assert [r["key"] for r in world.memory_reads] == [task_key(task_id)]
    assert world.router_calls == ["sposta la cena"]
    assert world.model_calls == 0
    assert [s["thread_id"] for s in world.node_states] == [task_key(task_id)]

    gate_event.set()
    task = _finished(task_id)
    result = _messages(thread)[-1]
    assert result["content"] == "fatto: sposta la cena" and result["task_id"] == task_id and result["task"] is None
    assert result["sensitivity"]["label"] == "private" and result["metrics"] is not None
    assert task["result_message_id"] == result["id"] and task["tag"]["label"] == "private"
    # L'episodio è del task, salvato (dopo la risposta) nella conversazione di partenza; il turno che delega non ne salva
    assert _until(lambda: world.episodes)
    assert [e[3] for e in world.episodes] == [thread]


def test_a_plan_turn_becomes_a_task_too(world, thread):
    world.routes["prepara la migrazione"] = "plan"
    final = _turn("prepara la migrazione", thread)
    assert final["mode"] == "task"
    task = _finished(final["task"]["task_id"])
    assert task["mode"] == "plan" and world.node_states[0]["force_mode"] == "plan"


@pytest.mark.parametrize("case", ["sync", "chat_mode", "disabled", "incognito", "shown_plan"])
def test_the_turns_that_stay_inline(world, thread, monkeypatch, case):
    world.routes["accendi il 101"] = "chat" if case == "chat_mode" else "act"
    kwargs = {}
    if case == "disabled":
        monkeypatch.setattr(settings, "tasks_delegation_web", "never")
    if case == "incognito":
        kwargs["incognito"] = True
    if case == "shown_plan":
        # Il thread ha un piano strutturato mostrato prima: "esegui" con `execute` è la conferma dell'utente
        _turn("ciao", thread)
        plan = {"steps": [{"id": 1, "tool": "start_container"}]}
        world.graph.update_state({"configurable": {"thread_id": thread}}, {"plan_structure": plan}, as_node="respond")
        # L'ultima risposta della conversazione è il piano (intake_node lo tiene solo in questo caso)
        thread_store.save_assistant_message(thread, {"response": "Ecco il piano", "mode": "plan", "plan_structure": plan})
        kwargs["execute"] = True
    if case == "sync":
        final = agent_runner.run_agent_flow("accendi il 101", thread, model="m").model_dump()
    else:
        final = _turn("accendi il 101", thread, **kwargs)

    assert final["task"] is None and final["mode"] != "task"
    assert store.list_tasks("all", thread) == []
    if case != "chat_mode":
        assert final["response"] == "fatto: accendi il 101"
        assert world.node_states[-1]["thread_id"] == thread


def test_execute_without_a_shown_plan_still_delegates(world, thread):
    """La Web UI manda `execute` acceso di base: senza un piano da eseguire il turno act diventa un task."""
    world.routes["accendi il 101"] = "act"
    final = _turn("accendi il 101", thread, execute=True)
    assert final["mode"] == "task"
    _finished(final["task"]["task_id"])


@pytest.mark.parametrize("channel, setting, effort, delegated", [
    (None, "auto", "quick", False), (None, "auto", "long", True), (None, "auto", None, False),
    ("telegram", "auto", "quick", False), ("telegram", "auto", "long", True), ("telegram", "auto", None, True),
    ("voice", "auto", None, True), (None, "always", "quick", True), (None, "never", "long", False),
    ("telegram", "never", None, False)])
def test_the_delegation_setting_and_the_router_effort_decide_in_the_graph(world, thread, monkeypatch, channel, setting,
                                                                          effort, delegated):
    for name in ("web", "telegram", "other"):
        monkeypatch.setattr(settings, f"tasks_delegation_{name}", setting)
    world.routes["controlla il calendario"] = "act"
    if effort:
        world.efforts["controlla il calendario"] = effort
    kwargs = {"channel": channel, "channel_chat": "42"} if channel else {}
    final = _turn("controlla il calendario", thread, **kwargs)

    assert (final["task"] is not None) is delegated
    assert (final["mode"] == "task") is delegated
    if delegated:
        _finished(final["task"]["task_id"])
    else:
        assert final["response"] == "fatto: controlla il calendario" and store.list_tasks("all", thread) == []


def test_a_plan_turn_delegates_in_auto_even_when_quick(world, thread, monkeypatch):
    monkeypatch.setattr(settings, "tasks_delegation_web", "auto")
    world.routes["prepara la migrazione"] = "plan"
    world.efforts["prepara la migrazione"] = "quick"
    final = _turn("prepara la migrazione", thread)
    assert final["mode"] == "task"
    _finished(final["task"]["task_id"])


@pytest.mark.parametrize("override, default, delegated", [("always", "never", True), ("never", "always", False),
                                                          ("auto", "always", False), (None, "always", True),
                                                          (None, "never", False)])
def test_the_message_choice_beats_the_channel_default(world, thread, monkeypatch, override, default, delegated):
    monkeypatch.setattr(settings, "tasks_delegation_web", default)
    world.routes["controlla il calendario"] = "act"  # `auto` senza risposta del modello: la Web UI resta nel turno
    final = _turn("controlla il calendario", thread, delegation=override)
    assert (final["task"] is not None) is delegated
    if delegated:
        _finished(final["task"]["task_id"])


def test_the_decision_is_in_the_route_decision_and_in_the_log(world, thread, monkeypatch, caplog):
    monkeypatch.setattr(settings, "tasks_delegation_web", "auto")
    world.routes["controlla il calendario"] = "act"
    world.efforts["controlla il calendario"] = "quick"
    with caplog.at_level("INFO", logger="graph"):
        _turn("controlla il calendario", thread)
    state = world.graph.get_state({"configurable": {"thread_id": thread}}).values
    assert state["route_decision"]["delegation"] == {"setting": "auto", "effort": "quick", "delegated": False}
    assert "Delegation: channel=web, setting=auto, effort=quick, delegated=False" in caplog.text


def test_the_invoke_stream_endpoint_passes_the_delegation_choice(client, monkeypatch):
    seen = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("ok")

    monkeypatch.setattr("app.api.routes.chat.run_agent_flow_stream", fake)
    for body, expected in (({"input": "x"}, None), ({"input": "x", "delegation": "never"}, "never")):
        assert client.post("/v1/invoke_stream", json=body).status_code == 200
        assert seen["delegation"] == expected


def test_a_sync_turn_on_a_thread_that_delegated_before_does_not_inherit_the_permission(world, thread):
    """Il permesso di delegare sta nel config del turno, non nello stato che il checkpointer conserva."""
    world.routes["accendi il 101"] = "act"
    first = _turn("accendi il 101", thread)
    _finished(first["task"]["task_id"])
    final = agent_runner.run_agent_flow("accendi il 101", thread, model="m")
    assert final.mode != "task" and final.task is None and len(store.list_tasks("all", thread)) == 1


def test_resuming_a_conversation_turn_after_an_approval_does_not_create_a_task(world, thread, client, monkeypatch):
    req = approvals.create_approval_request("stop_container", {}, thread_id=thread, mode="act", risk_reason="mutazione")
    turn_checkpoints.save(req.request_id, "loop", {"constructor": {"meta": {"thread_id": thread, "task": "ferma", "mode": "act"}}})
    monkeypatch.setattr(agent_runner, "resume_checkpoint", lambda *a: {"final_response": "Turno finito.", "execution_trace": []})
    res = client.post(f"/v1/approvals/{req.request_id}/resolve", json={"action": "approve"})
    assert res.status_code == 200 and "task_id" not in res.json()
    assert _until(lambda: any(m["content"] == "Turno finito." for m in _messages(thread)))
    assert store.list_tasks("all", thread) == []


# --- Dove gira -----------------------------------------------------------------------------------------

def test_the_task_runs_on_its_own_key_with_the_history_of_the_conversation(world, thread):
    _turn("ciao", thread)
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    key = task_key(task_id)
    assert world.entered["sposta la cena"].wait(5)

    state = world.node_states[0]
    assert state["thread_id"] == key and state["context_thread_id"] == thread and state["task_id"] == task_id
    assert state["force_mode"] == "act" and state["mode"] == "act"
    # Cronologia della conversazione di partenza, senza il messaggio che il task esegue
    read = world.memory_reads[-1]
    assert read["thread"] == thread and read["history"] == ["ciao", "chat: ciao"]
    # La sessione del task ha la sua chiave; quella della conversazione è libera e un messaggio parte subito
    assert get_session(key) is manager_module.get_manager().session(task_id) and get_session(key).is_active()
    assert agent_runner.submit_turn("ciao di nuovo", thread, model="m").session is not None
    assert _idle(thread)

    gate_event.set()
    _finished(task_id)
    # Il checkpointer tiene due stati separati: il task non ha scritto in quello della conversazione
    assert world.graph.get_state({"configurable": {"thread_id": key}}).values["final_response"] == "fatto: sposta la cena"
    assert world.graph.get_state({"configurable": {"thread_id": thread}}).values["final_response"] == "chat: ciao di nuovo"
    assert get_session(key) is None


def test_each_run_of_a_task_is_a_turn_with_source_task(world, thread):
    world.routes["sposta la cena"] = "act"
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    _finished(task_id)
    rows = metrics_store.select("SELECT source, mode, status FROM turns WHERE turn_key = ?", (task_key(task_id),))
    assert rows == [{"source": "task", "mode": "act", "status": "ok"}]


# --- Quanti alla volta -----------------------------------------------------------------------------------

def test_one_local_task_at_a_time_and_the_others_start_in_order(world, thread):
    texts = ["uno", "due", "tre"]
    for text in texts:
        world.routes[text] = "act"
        world.gate(text)
    ids = [_turn(text, thread)["task"]["task_id"] for text in texts]
    assert world.entered["uno"].wait(5)
    time.sleep(0.1)
    assert [store.get(i)["status"] for i in ids] == ["working", "submitted", "submitted"]

    world.gates["uno"].set()
    assert world.entered["due"].wait(5)
    assert [store.get(i)["status"] for i in ids][1:] == ["working", "submitted"]
    world.gates["due"].set()
    world.gates["tre"].set()
    for task_id in ids:
        _finished(task_id)
    assert [s["task"] for s in world.node_states] == texts


def test_cloud_tasks_run_up_to_the_parallel_limit(world, thread, monkeypatch):
    monkeypatch.setattr(settings, "tasks_cloud_parallel", 2)
    texts = ["uno", "due", "tre"]
    for text in texts:
        world.routes[text] = "act"
        world.gate(text)
    ids = [_turn(text, thread, provider=CLOUD)["task"]["task_id"] for text in texts]
    assert world.entered["uno"].wait(5) and world.entered["due"].wait(5)
    time.sleep(0.1)
    assert [store.get(i)["status"] for i in ids] == ["working", "working", "submitted"]
    assert store.get(ids[0])["provider"] == CLOUD
    # Un task locale non aspetta i cloud: il suo posto è libero
    world.routes["locale"] = "act"
    local_id = _turn("locale", thread)["task"]["task_id"]
    _finished(local_id)
    world.gates["uno"].set()
    assert world.entered["tre"].wait(5)
    world.gates["due"].set()
    world.gates["tre"].set()
    for task_id in ids:
        _finished(task_id)


# --- Eventi, fine, errori --------------------------------------------------------------------------------

def test_the_steps_are_saved_and_the_summary_follows_them(world, thread, client):
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert _until(lambda: client.get(f"/v1/tasks/{task_id}").json()["current_step"] == "create_event(title: cena)")
    detail = client.get(f"/v1/tasks/{task_id}").json()
    assert detail["status"] == "working" and detail["steps_done"] == 1
    # La sessione del task sa il tool in corso e i passi fatti (ISS-34)
    sess = manager_module.get_manager().session(task_id)
    assert sess.active_tool == "create_event" and sess.execution_trace[0]["tool_name"] == "list_events"

    gate_event.set()
    _finished(task_id)
    detail = client.get(f"/v1/tasks/{task_id}").json()
    assert detail["steps_done"] == 2 and detail["current_step"] is None
    steps = [(e["data"]["phase"], e["data"]["index"], e["data"]["ok"]) for e in detail["events"] if e["type"] == "step"]
    assert steps == [("start", 1, None), ("end", 1, True), ("start", 2, None), ("end", 2, True)]
    statuses = [e["data"]["status"] for e in detail["events"] if e["type"] == "status"]
    assert statuses == ["submitted", "working", "completed"]


def test_a_progress_note_is_saved_on_the_step_events_of_the_task(world, thread, client):
    def behaviour(state):
        emit_progress("Guardo il calendario di oggi.", 1)
        emit_step("start", 1, "list_events", "list_events(day: oggi)")
        emit_step("end", 1, "list_events", "list_events(day: oggi)", ok=True)
        emit_step("start", 2, "create_event", "create_event(title: cena)")
        emit_step("end", 2, "create_event", "create_event(title: cena)", ok=True)
        return {"final_response": "fatto", "execution_trace": [{"tool_name": "list_events"}], "tag": PRIVATE}

    world.routes["metti la cena"] = "act"
    world.behaviours["metti la cena"] = behaviour
    task_id = _turn("metti la cena", thread)["task"]["task_id"]
    _finished(task_id)

    steps = [e["data"] for e in client.get(f"/v1/tasks/{task_id}").json()["events"] if e["type"] == "step"]
    # Il passo senza nota non porta il campo; quello con la nota la porta su inizio e fine
    assert [(s["phase"], s["index"], s.get("note")) for s in steps] == [
        ("start", 1, "Guardo il calendario di oggi."), ("end", 1, "Guardo il calendario di oggi."),
        ("start", 2, None), ("end", 2, None)]
    assert "note" not in steps[2]


def test_previews_and_duration_are_saved_on_the_step_events_of_the_task(world, thread, client):
    """W17: argomenti e risultato accorciati, la durata; mai l'argomento o il risultato interi; un segreto non si salva."""
    token = "ghp_" + "a" * 36

    def behaviour(state):
        emit_step("start", 1, "web_search", "web_search", arguments={"query": "q" * 400})
        time.sleep(0.02)
        emit_step("end", 1, "web_search", "web_search", ok=True, arguments={"query": "q" * 400},
                  result={"hits": ["r" * 500]})
        emit_step("start", 2, "http_get", "http_get", arguments={"headers": {"Authorization": f"Bearer {token}"}})
        emit_step("end", 2, "http_get", "http_get", ok=True, arguments={"headers": {"Authorization": f"Bearer {token}"}},
                  result={"body": f"token {token}"})
        emit_step("start", 3, "list_events", "list_events")
        emit_step("end", 3, "list_events", "list_events", ok=True, arguments={}, result=[])
        return {"final_response": "fatto", "execution_trace": [{"tool_name": "web_search"}], "tag": PRIVATE}

    world.routes["cerca"] = "act"
    world.behaviours["cerca"] = behaviour
    task_id = _turn("cerca", thread)["task"]["task_id"]
    _finished(task_id)

    steps = [e["data"] for e in client.get(f"/v1/tasks/{task_id}").json()["events"] if e["type"] == "step"]
    start1, end1, start2, end2, start3, end3 = steps
    assert start1["args_preview"].startswith('{"query": "qqq') and len(start1["args_preview"]) == 200
    assert end1["args_preview"] == start1["args_preview"]
    assert end1["result_preview"].startswith('{"hits": ["rrr') and len(end1["result_preview"]) == 300
    assert "r" * 400 not in str(steps)
    # Il passo ha una durata, l'inizio no
    assert end1["duration_ms"] >= 20 and "duration_ms" not in start1
    # Un testo con un segreto non si salva (il passo resta, senza anteprima), da nessuna parte
    for event in (start2, end2):
        assert "args_preview" not in event and "result_preview" not in event
    assert token not in str(steps)
    # Senza argomenti non c'è l'anteprima; un risultato vuoto si vede com'è
    assert "args_preview" not in start3 and end3["result_preview"] == "[]" and "duration_ms" in end3


def test_the_detail_tells_how_the_task_started(world, thread, client):
    """W17: modello, sicurezza, delegazione e decisione del router, non le altre opzioni; il messaggio del risultato."""
    world.routes["fai un riepilogo"] = "act"
    task_id = _turn("fai un riepilogo", thread)["task"]["task_id"]
    task = _finished(task_id)
    store.update(task_id, options={"model": "qwen-x", "security_mode": "auto", "delegation": "always", "web_search": "auto",
                                   "images": ["data:image/png;base64,AAAA"], "style_hint": "breve",
                                   "route_decision": {"mode": "act", "web_search_needed": False, "effort": "long",
                                                      "reasoning": "testo del router", "web_search_query": "q"}})
    detail = client.get(f"/v1/tasks/{task_id}").json()
    assert detail["request_info"] == {"model": "qwen-x", "security_mode": "auto", "delegation": "always", "web_search": "auto",
                                      "route_decision": {"mode": "act", "web_search_needed": False, "effort": "long"}}
    assert detail["result_message_id"] == task["result_message_id"] and detail["result_message_id"]
    # Il riepilogo dell'elenco non lo porta
    assert "request_info" not in client.get("/v1/tasks?status=all").json()[0]


def test_a_finished_task_has_no_current_step(world, thread, client):
    """Un fallimento lascia l'evento di inizio senza fine: il task finito non ha un passo in corso."""
    def boom(state):
        emit_step("start", 1, "exec_lxc_command", "exec_lxc_command(command: df -h)")
        raise RuntimeError("server MCP irraggiungibile")

    world.routes["spazio disco"] = "act"
    world.behaviours["spazio disco"] = boom
    task_id = _turn("spazio disco", thread)["task"]["task_id"]
    _finished(task_id, store.FAILED)
    detail = client.get(f"/v1/tasks/{task_id}").json()
    assert any(e["type"] == "step" and e["data"]["phase"] == "start" for e in detail["events"])
    assert detail["current_step"] is None and detail["steps_done"] == 0
    assert [t["current_step"] for t in client.get("/v1/tasks?status=all").json() if t["task_id"] == task_id] == [None]


def test_an_error_fails_the_task_with_the_message(world, thread):
    world.routes["rompi tutto"] = "act"

    def boom(state):
        raise RuntimeError("server MCP irraggiungibile")

    world.behaviours["rompi tutto"] = boom
    task_id = _turn("rompi tutto", thread)["task"]["task_id"]
    task = _finished(task_id, store.FAILED)
    assert "server MCP irraggiungibile" in task["status_reason"]
    message = _messages(thread)[-1]
    assert message["content"].startswith("Il task non è andato a buon fine: ") and message["task_id"] == task_id
    assert message["isError"] is True


# --- Approvazioni dentro un task --------------------------------------------------------------------------

def _approval_loop(monkeypatch, world, text):
    """Il sottografo act è l'agent loop vero: `stop_container` chiede conferma; il registry è finto."""
    registry = MagicMock()
    registry.get_tools_for_mode.return_value = [{"name": "stop_container", "description": "",
                                                 "parameters": {"type": "object", "properties": {}}}]
    asked = {}

    def execute_tool(tool, args, *a, **kw):
        if "approved_request" not in kw:
            req = approvals.create_approval_request(tool, args, thread_id=kw["thread_id"], mode="act", risk_reason="mutazione")
            asked["request"] = req
            return approvals.approval_response(req, "Confermi lo stop del 101?")
        return {"status": "stopped"}

    registry.execute_tool.side_effect = execute_tool
    select = MagicMock(side_effect=[ToolSelection(tool_needed=True, tool_name="stop_container", arguments={}, reasoning="serve"),
                                    ToolSelection(tool_needed=False)])
    fns = {"call_llm_fn": MagicMock(return_value={"content": "Fatto: il 101 è fermo come chiesto."}),
           "call_llm_structured_fn": select, "interleaved": False}
    monkeypatch.setattr("app.agent.agent_loop.get_registry_manager", lambda: registry)
    monkeypatch.setattr(llm_calls, "agent_loop_llm_fns", lambda *a: fns)
    world.routes[text] = "act"
    world.behaviours[text] = lambda state: run_agent_loop(text, "act", thread_id=state["thread_id"], meta=turn_meta(state),
                                                          **fns)
    return registry, asked


@pytest.mark.parametrize("action", ["approve", "deny"])
def test_an_approval_inside_a_task_waits_in_the_conversation_and_resolving_resumes_the_task(world, thread, client,
                                                                                             monkeypatch, action):
    registry, asked = _approval_loop(monkeypatch, world, "ferma il 101")
    task_id = _turn("ferma il 101", thread)["task"]["task_id"]
    task = _finished(task_id, store.INPUT_REQUIRED)
    request_id = asked["request"].request_id

    card = _messages(thread)[-1]
    assert card["task_id"] == task_id and card["content"].startswith("Confermi lo stop del 101?")
    # La scheda di approvazione con gli stessi campi di un turno (nella traccia salvata, come oggi)
    assert card["execution_trace"][-1]["approval_required"] is True and card["execution_trace"][-1]["request_id"] == request_id
    assert turn_checkpoints.load(request_id)["state"]["constructor"]["meta"]["task_id"] == task_id
    assert task["started_at"] and task["finished_at"] is None
    # Il task in attesa non occupa il posto del provider locale
    world.routes["altro"] = "act"
    _finished(_turn("altro", thread)["task"]["task_id"])

    res = client.post(f"/v1/approvals/{request_id}/resolve", json={"action": action})
    assert res.status_code == 200
    body = res.json()
    assert body["resumed"] is True and body["task_id"] == task_id and body["thread_id"] == thread
    # Nessun turno della conversazione è ripreso: lavora il task, con la sua sessione
    assert not agent_runner.thread_has_active_turn(thread)
    task = _finished(task_id)
    result = _messages(thread)[-1]
    assert result["task_id"] == task_id and result["content"] == "Fatto: il 101 è fermo come chiesto."
    approved_calls = [c for c in registry.execute_tool.call_args_list if "approved_request" in c.kwargs]
    assert len(approved_calls) == (1 if action == "approve" else 0)
    events = store.events(task_id)
    assert [e["data"].get("decision") for e in events if e["type"] == "approval"] == [None, "approved" if action == "approve" else "denied"]
    assert store.summary(task)["steps_done"] == (1 if action == "approve" else 0)
    # La conversazione raggruppa i messaggi del task: la richiesta, il suo messaggio e l'esito (W18)
    assert store.summary(task)["approvals"] == [{"request_id": request_id, "message_id": card["id"],
                                                 "decision": "approved" if action == "approve" else "denied"}]
    assert turn_checkpoints.load(request_id) is None
    # Risolvere di nuovo: la richiesta è chiusa
    assert client.post(f"/v1/approvals/{request_id}/resolve", json={"action": "approve"}).status_code == 409


# --- Scadenza e riavvio (ISS-51) -----------------------------------------------------------------------------

def _waiting_task(world, thread, monkeypatch, text="ferma il 101"):
    """Un task fermo su un'approvazione: (id del task, id della richiesta, registry finto)."""
    registry, asked = _approval_loop(monkeypatch, world, text)
    task_id = _turn(text, thread)["task"]["task_id"]
    _finished(task_id, store.INPUT_REQUIRED)
    return task_id, asked["request"].request_id, registry


def _overdue(request_id):
    approvals.get_approval_request(request_id).created_at -= approvals.APPROVAL_TTL_SECONDS + 5


def test_the_approval_of_a_task_lasts_one_hour(world, thread, monkeypatch):
    task_id, request_id, _ = _waiting_task(world, thread, monkeypatch)
    assert approvals.APPROVAL_TTL_SECONDS == 3600 and approvals.get_approval_request(request_id).ttl_seconds == 3600
    approval = [e for e in store.events(task_id) if e["type"] == "approval"][0]
    assert approval["data"]["expires_at"] and manager_module.get_manager().expire_waiting() == []
    assert store.get(task_id)["status"] == "input_required"


def test_an_expired_approval_fails_the_waiting_task_with_the_reason_and_the_notice(world, thread, monkeypatch, channel_env):
    hub, channel = channel_env
    chat = f"chat-{uuid.uuid4().hex[:8]}"
    task_id, request_id, registry = _waiting_task(world, thread, monkeypatch)
    store.update(task_id, origin_channel="fake", origin_chat=chat)
    _overdue(request_id)

    assert manager_module.get_manager().expire_waiting() == [task_id]

    task = store.get(task_id)
    assert task["status"] == "failed" and task["status_reason"] == "approvazione scaduta" and task["finished_at"]
    message = _messages(thread)[-1]
    assert message["content"] == "Il task non è andato a buon fine: approvazione scaduta"
    assert message["task_id"] == task_id and message["isError"] is True and task["result_message_id"] == message["id"]
    assert [e["data"].get("decision") for e in store.events(task_id) if e["type"] == "approval"] == [None, "expired"]
    assert [(a["request_id"], a["decision"]) for a in store.summary(task)["approvals"]] == [(request_id, "expired")]
    assert turn_checkpoints.load(request_id) is None
    assert approvals.get_approval_request(request_id).status == "expired"
    assert channel.texts(chat) == ["Il task non è andato a buon fine: approvazione scaduta"]
    # Non si chiude due volte, e il tool non è mai partito
    assert manager_module.get_manager().expire_waiting() == []
    assert not [c for c in registry.execute_tool.call_args_list if "approved_request" in c.kwargs]


def test_clicking_an_expired_approval_of_a_task_fails_the_task_too(world, thread, client, monkeypatch):
    task_id, request_id, _ = _waiting_task(world, thread, monkeypatch)
    _overdue(request_id)

    res = client.post(f"/v1/approvals/{request_id}/resolve", json={"action": "approve"})

    assert res.status_code == 410
    task = store.get(task_id)
    assert task["status"] == "failed" and task["status_reason"] == "approvazione scaduta"
    assert [m["content"] for m in _messages(thread)].count("Il task non è andato a buon fine: approvazione scaduta") == 1


def test_canceling_a_waiting_task_closes_its_approval_as_canceled(world, thread, monkeypatch):
    task_id, request_id, _ = _waiting_task(world, thread, monkeypatch)

    manager_module.get_manager().cancel(task_id)

    summary = store.summary(store.get(task_id))
    assert summary["status"] == "canceled"
    assert [(a["request_id"], a["decision"]) for a in summary["approvals"]] == [(request_id, "canceled")]


def test_the_expiry_watcher_closes_the_task_by_itself(world, thread, monkeypatch):
    task_id, request_id, _ = _waiting_task(world, thread, monkeypatch)
    manager = manager_module.get_manager()
    manager.watch_expiry(interval=0.05)
    try:
        time.sleep(0.2)
        assert store.get(task_id)["status"] == "input_required"
        _overdue(request_id)
        assert _status(task_id, store.FAILED)["status_reason"] == "approvazione scaduta"
    finally:
        manager.stop_watching()


def test_restart_with_an_expired_approval_fails_the_task_with_the_expiry_reason(world, thread, monkeypatch):
    task_id, request_id, _ = _waiting_task(world, thread, monkeypatch)
    _overdue(request_id)
    manager_module.get_manager().recover()
    task = store.get(task_id)
    assert task["status"] == "failed" and task["status_reason"] == "approvazione scaduta"


def test_a_waiting_task_survives_a_restart_and_resumes_from_its_checkpoint_when_approved(world, thread, client, monkeypatch):
    task_id, request_id, registry = _waiting_task(world, thread, monkeypatch)
    # Il processo riparte: restano solo i database (richieste in memoria e lavoratori perduti)
    approvals._APPROVALS.clear()
    monkeypatch.setattr(manager_module, "_manager", TaskManager())

    manager_module.get_manager().recover()

    assert store.get(task_id)["status"] == "input_required"
    assert turn_checkpoints.load(request_id) is not None
    res = client.post(f"/v1/approvals/{request_id}/resolve", json={"action": "approve"})
    assert res.status_code == 200 and res.json()["resumed"] is True and res.json()["task_id"] == task_id
    _finished(task_id)
    assert _messages(thread)[-1]["content"] == "Fatto: il 101 è fermo come chiesto."
    assert len([c for c in registry.execute_tool.call_args_list if "approved_request" in c.kwargs]) == 1
    assert turn_checkpoints.load(request_id) is None


# --- Comandi -----------------------------------------------------------------------------------------------

def test_cancel_a_queued_task_removes_it_from_the_queue(world, thread, client):
    world.routes["uno"] = world.routes["due"] = "act"
    gate_event = world.gate("uno")
    first = _turn("uno", thread)["task"]["task_id"]
    second = _turn("due", thread)["task"]["task_id"]
    assert world.entered["uno"].wait(5)

    res = client.post(f"/v1/tasks/{second}/cancel")
    assert res.status_code == 200 and res.json()["status"] == "canceled" and res.json()["cancel_requested"] is True
    assert _messages(thread)[-1]["content"] == CANCELED_TEXT.format(steps="nessun passo eseguito.")
    gate_event.set()
    _finished(first)
    time.sleep(0.1)
    assert [s["task"] for s in world.node_states] == ["uno"]
    assert client.post(f"/v1/tasks/{second}/cancel").json() == {"detail": {"code": "task_finished"}}


def test_cancel_a_working_task_lists_the_steps_already_done(world, thread, client):
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.entered["sposta la cena"].wait(5)

    res = client.post(f"/v1/tasks/{task_id}/cancel")
    # Cooperativo: lo stato finale lo scrive il lavoratore quando si ferma
    assert res.status_code == 200 and res.json()["cancel_requested"] is True and res.json()["status"] == "working"
    assert manager_module.get_manager().session(task_id).is_stopped()
    gate_event.set()
    task = _finished(task_id, store.CANCELED)
    message = _messages(thread)[-1]
    assert message["content"] == "Task annullato. Ciò che aveva già fatto resta: \n- list_events(day: oggi)\n- create_event(title: cena)"
    assert message["task_id"] == task_id and task["result_message_id"] == message["id"]


def test_pause_and_resume_use_the_session_of_the_task(world, thread, client):
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.entered["sposta la cena"].wait(5)
    sess = manager_module.get_manager().session(task_id)

    assert client.post(f"/v1/tasks/{task_id}/resume").json() == {"detail": {"code": "not_paused"}}
    res = client.post(f"/v1/tasks/{task_id}/pause")
    assert res.status_code == 200 and res.json()["status"] == "paused" and sess.is_paused()
    # La pausa di un task non finisce da sola dopo qualche minuto
    assert sess.pause_waits_forever
    res = client.post(f"/v1/tasks/{task_id}/resume")
    assert res.status_code == 200 and res.json()["status"] == "working" and not sess.is_paused()

    gate_event.set()
    _finished(task_id)
    for command in ("pause", "resume", "cancel"):
        res = client.post(f"/v1/tasks/{task_id}/{command}")
        assert res.status_code == 409 and res.json() == {"detail": {"code": "task_finished"}}
    assert client.post("/v1/tasks/tsk_000000000000/pause").status_code == 404


def test_pause_only_applies_to_a_working_task(world, thread, client):
    world.routes["uno"] = world.routes["due"] = "act"
    gate_event = world.gate("uno")
    first = _turn("uno", thread)["task"]["task_id"]
    queued = _turn("due", thread)["task"]["task_id"]
    assert world.entered["uno"].wait(5)
    waiting = store.create(thread, "in attesa", "act", {}, None, PRIVATE)["task_id"]
    store.set_status(waiting, "input_required")

    for task_id, status in ((queued, "submitted"), (waiting, "input_required")):
        res = client.post(f"/v1/tasks/{task_id}/pause")
        assert res.status_code == 409 and res.json() == {"detail": {"code": "not_working"}}
        assert store.get(task_id)["status"] == status
    assert client.post(f"/v1/tasks/{first}/pause").status_code == 200
    # Già in pausa: non sta lavorando
    res = client.post(f"/v1/tasks/{first}/pause")
    assert res.status_code == 409 and res.json() == {"detail": {"code": "not_working"}}
    client.post(f"/v1/tasks/{first}/resume")
    # In annullamento: nemmeno
    assert client.post(f"/v1/tasks/{first}/cancel").status_code == 200
    assert client.post(f"/v1/tasks/{first}/pause").json() == {"detail": {"code": "not_working"}}
    gate_event.set()
    _finished(first, store.CANCELED)
    store.set_status(waiting, "failed")
    _finished(queued)


# --- Riavvio ---------------------------------------------------------------------------------------------

def test_restart_recovery(world, thread):
    def row(status, request="sposta la cena"):
        task = store.create(thread, request, "act", {"provider": None}, None, PRIVATE)
        return store.set_status(task["task_id"], status)["task_id"]

    working, paused, waiting_lost = row("working"), row("paused"), row("input_required")
    waiting = row("input_required")
    req = approvals.create_approval_request("stop_container", {}, thread_id=task_key(waiting), mode="act", risk_reason="x")
    turn_checkpoints.save(req.request_id, "loop", {"constructor": {"meta": {"task_id": waiting}}})
    store.add_event(waiting, "approval", {"request_id": req.request_id})
    store.add_event(waiting_lost, "approval", {"request_id": "req-perso"})
    world.routes["in coda"] = "act"
    queued = row("submitted", "in coda")

    manager_module.get_manager().recover()

    for task_id in (working, paused, waiting_lost):
        task = store.get(task_id)
        assert task["status"] == "failed" and task["status_reason"] == RESTART_REASON
    assert store.get(waiting)["status"] == "input_required"
    _finished(queued)
    assert any(m["content"] == f"Il task non è andato a buon fine: {RESTART_REASON}" for m in _messages(thread))


# --- Canali ----------------------------------------------------------------------------------------------

@pytest.fixture
def channel_env(monkeypatch):
    monkeypatch.setattr(settings, "web_ui_url", LINK_BASE)
    monkeypatch.setattr(settings, "channel_reply_timeout_seconds", 10)
    hub = ChannelHub()
    channel = FakeChannel(capabilities=Capabilities(max_message_length=200, text_format="markdown", buttons=True,
                                                    clearance=Label.INTERNAL))
    hub.register(channel)
    monkeypatch.setattr(hub_module, "_hub", hub)
    return hub, channel


@pytest.mark.parametrize("label, delivered", [("internal", True), ("private", False)])
def test_a_task_from_a_channel_notifies_the_chat_with_the_flow_check(world, channel_env, label, delivered):
    hub, channel = channel_env
    chat = f"chat-{uuid.uuid4().hex[:8]}"
    world.routes["sposta la cena"] = "act"
    world.results["sposta la cena"] = {"final_response": "Cena spostata a venerdì.", "tag": INTERNAL if label == "internal" else PRIVATE}

    hub.handle_inbound(InboundMessage("fake", chat, "u1", "sposta la cena"))

    assert channel.texts(chat)[0] == FIXED_REPLY
    task = store.list_tasks("all")[0]
    assert task["origin_channel"] == "fake" and task["origin_chat"] == chat and task["request"] == "sposta la cena"
    _finished(task["task_id"])
    assert _until(lambda: len(channel.sent) == 2)
    if delivered:
        assert channel.texts(chat)[1] == "Cena spostata a venerdì."
    else:
        assert "Il task è finito: il risultato è nell'app." in channel.texts(chat)[1]
        assert channel.sent[1][1].link == f"{LINK_BASE}/c/{task['thread_id']}"
    # Lo stile del canale arriva anche al task
    assert world.node_states[0]["channel"] == "fake"
    remove_session(task["thread_id"])


def test_the_rich_blocks_rule_reaches_the_answers_of_a_web_task_and_not_those_of_a_channel_task(world, thread, channel_env):
    """Il lavoratore del task imposta la regola sui blocchi `chart` e `mermaid` come quello del turno: solo senza canale."""
    from app.agent.llm_calls import rich_answer_var

    seen = {}

    def behaviour(state):
        seen[state["task"]] = rich_answer_var.get()
        return {"final_response": "ok", "tag": PRIVATE}

    world.routes["dal web"] = world.routes["da telegram"] = "act"
    world.behaviours["dal web"] = world.behaviours["da telegram"] = behaviour
    _finished(_turn("dal web", thread)["task"]["task_id"])

    hub, _channel = channel_env
    hub.handle_inbound(InboundMessage("fake", f"chat-{uuid.uuid4().hex[:8]}", "u1", "da telegram"))
    task = [t for t in store.list_tasks("all") if t["request"] == "da telegram"][0]
    _finished(task["task_id"])

    assert seen == {"dal web": True, "da telegram": False}
    remove_session(task["thread_id"])


# --- API -------------------------------------------------------------------------------------------------

def test_the_lists_the_stream_of_a_task_that_is_not_running_and_the_thread_detail(world, thread, client):
    world.routes["uno"] = world.routes["due"] = "act"
    gate_event = world.gate("uno")
    first = _turn("uno", thread)["task"]["task_id"]
    second = _turn("due", thread)["task"]["task_id"]
    other = f"{thread}-altro"
    world.routes["tre"] = "act"
    third = _turn("tre", other)["task"]["task_id"]
    assert world.entered["uno"].wait(5)

    active = client.get("/v1/tasks", params={"status": "active", "thread_id": thread}).json()
    assert [t["task_id"] for t in active] == [second, first]
    assert set(active[0]) == {"task_id", "thread_id", "request", "mode", "status", "status_reason", "cancel_requested",
                              "provider", "created_at", "started_at", "finished_at", "steps_done", "current_step",
                              "reverted_at", "revert_done", "effects", "approvals", "executor", "repo", "project", "project_item",
                              "external", "base_ref", "publish", "model"}
    assert active[0]["reverted_at"] is None and active[0]["effects"] == {"total": 0, "reversible": 0}
    assert active[0]["executor"] is None and active[0]["repo"] is None and active[0]["external"] is None
    assert active[0]["project"] is None
    # Un task in coda non gira: lo stream manda il suo TaskSummary e chiude
    with client.stream("GET", f"/v1/tasks/{second}/stream") as res:
        lines = [line for line in res.iter_lines() if line.startswith("data: ")]
    assert lines[0].startswith('data: {"type": "task"') and second in lines[0] and lines[-1] == "data: [DONE]"

    detail = client.get(f"/v1/threads/{thread}").json()
    assert {t["task_id"] for t in detail["tasks"]} == {first, second}
    assert detail["messages"][1]["task"]["task_id"] == first

    gate_event.set()
    for task_id in (first, second, third):
        _finished(task_id)
    assert client.get("/v1/tasks", params={"thread_id": thread}).json() == []
    assert {t["task_id"] for t in client.get("/v1/tasks", params={"status": "all", "thread_id": thread}).json()} == {first, second}
    # I task finiti nell'ultima ora restano nel dettaglio della conversazione
    assert {t["task_id"] for t in client.get(f"/v1/threads/{thread}").json()["tasks"]} == {first, second}
    assert client.get("/v1/tasks/tsk_000000000000").status_code == 404
    # La sessione di un task non compare tra le conversazioni
    assert not any(t["thread_id"].startswith("task:") for t in client.get("/v1/threads").json())
    remove_session(other)


def test_the_thread_detail_keeps_the_summary_of_an_old_task_whose_messages_are_in_the_history(world, thread, client):
    """La chat raggruppa i messaggi di un task in un blocco e ne scrive la riga di sintesi: il riepilogo c'è anche se il
    task è finito da più di un'ora (W18)."""
    world.routes["sposta la cena"] = "act"
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    _finished(task_id)
    with store._connect() as conn:
        conn.execute("UPDATE tasks SET finished_at = '2020-01-01T00:00:00+00:00' WHERE task_id = ?", (task_id,))
    assert store.thread_tasks(thread) == []

    detail = client.get(f"/v1/threads/{thread}").json()

    assert [t["task_id"] for t in detail["tasks"]] == [task_id]
    assert detail["tasks"][0]["steps_done"] == 1 and detail["tasks"][0]["approvals"] == []


def test_the_stream_of_a_running_task_starts_with_a_sync(world, thread, client):
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.at_gate["sposta la cena"].wait(5)  # il sync deve già contenere il passo in corso
    threading.Timer(0.3, gate_event.set).start()
    with client.stream("GET", f"/v1/tasks/{task_id}/stream") as res:
        lines = [line for line in res.iter_lines() if line.startswith("data: ")]
    assert '"type": "sync"' in lines[0] and '"tool_used": "create_event"' in lines[0]
    assert any('"type": "step"' in line for line in lines)
    assert any('"type": "final"' in line and "fatto: sposta la cena" in line for line in lines)
    _finished(task_id)


def test_the_task_stream_has_the_sse_headers_and_the_heartbeat_and_ends_with_the_final(world, thread, client, monkeypatch):
    from app.agent import stream_session as stream_module

    monkeypatch.setattr(stream_module, "HEARTBEAT_SECONDS", 0.2)
    world.routes["sposta la cena"] = "act"
    gate_event = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.at_gate["sposta la cena"].wait(5)
    threading.Timer(0.8, gate_event.set).start()

    with client.stream("GET", f"/v1/tasks/{task_id}/stream") as res:
        assert res.headers["cache-control"] == "no-cache" and res.headers["x-accel-buffering"] == "no"
        lines = [line for line in res.iter_lines() if line]

    assert ": ping" in lines
    # Lo stream non chiude prima del `final`: la sentinella arriva dopo di lui
    assert lines[-1] == "data: [DONE]" and '"type": "final"' in lines[-2]
    _finished(task_id)
    with client.stream("GET", f"/v1/tasks/{task_id}/stream") as res:
        assert res.headers["x-accel-buffering"] == "no"
        assert [line for line in res.iter_lines() if line][-1] == "data: [DONE]"


def test_the_delegation_and_the_parallel_limit_are_runtime_settings(world, thread, client):
    data = client.get("/v1/settings/tasks").json()
    assert "enabled" not in data
    # La fixture `world` mette i tre default del canale a `always` come se venissero dal .env
    assert [data[k] for k in ("delegation_web", "delegation_telegram", "delegation_other")] == [
        {"value": "always", "source": "env"}] * 3
    assert client.patch("/v1/settings/tasks", json={"fields": {"cloud_parallel": 0}}).status_code == 422
    assert client.patch("/v1/settings/tasks", json={"fields": {"enabled": False}}).status_code == 422
    assert client.patch("/v1/settings/tasks", json={"fields": {"delegation_web": "sempre"}}).status_code == 422
    try:
        assert client.patch("/v1/settings/tasks", json={"fields": {"delegation_web": "never"}}).status_code == 200
        assert client.get("/v1/settings/tasks").json()["delegation_web"] == {"value": "never", "source": "ui"}
        world.routes["accendi il 101"] = "act"
        # Vale dal turno dopo, senza riavvio
        assert _turn("accendi il 101", thread)["mode"] != "task" and store.list_tasks("all", thread) == []
        # Gli altri canali non cambiano
        assert client.get("/v1/settings/tasks").json()["delegation_telegram"]["value"] == "always"
    finally:
        client.post("/v1/settings/tasks/reset")


def test_deleting_the_conversation_cancels_its_active_tasks(world, thread, client):
    world.routes["uno"] = world.routes["due"] = "act"
    gate_event = world.gate("uno")
    first = _turn("uno", thread)["task"]["task_id"]
    second = _turn("due", thread)["task"]["task_id"]
    assert world.entered["uno"].wait(5)

    assert client.delete(f"/v1/threads/{thread}").status_code == 200
    assert store.get(second)["status"] == store.CANCELED  # in coda: annullato subito
    assert manager_module.get_manager().session(first).is_stopped()  # in corso: fermato
    gate_event.set()
    _finished(first, store.CANCELED)
    assert [s["task"] for s in world.node_states] == ["uno"]
