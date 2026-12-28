"""Il ragionamento salvato con il messaggio dell'agente (`metrics["reasoning"]`) e quello di `inspect_image`: le chiamate
passano dal vero `LLMProvider.chat`, il modello è finto (solo `_chat`)."""
import io
import json
import time
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.agent import graph as graph_module
from app.agent import turn_checkpoints
from app.agent.agent_loop import run_agent_loop
from app.agent.nodes import respond as respond_module
from app.agent.nodes.routing import mode_router_node
from app.agent.reasoning_record import ReasoningRecord, outcome
from app.agent.stream_session import create_session, current_session_var, remove_session
from app.api import agent_runner
from app.api.approval_resolution import resolve_request
from app.core.config import settings
from app.llm import providers
from app.llm.providers import CloudOpenAIProvider, OpenAICompatProvider
from app.memory import thread_store
from app.registry.vision import VisionRegistry
from app.security import approvals, flows
from app.security.flows import PUBLIC_TAG, Label
from app.tasks import gate
from app.tasks import manager as manager_module
from app.tasks.manager import TaskManager

MODEL = "Qwen4-35B"
TOOLS = [{"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}
         for name in ("list_containers", "stop_container")]


def answer(text="ok", thought=100, **extra):
    return {"content": text, "reasoning_content": "", "metrics": {"reasoning_tokens": thought}, **extra}


def tool(name, call_id="c1", thought=10):
    return answer("", thought, tool_calls=[{"id": call_id, "name": name, "arguments": json.dumps({})}])


class Script:
    """Risposte per ruolo, nell'ordine; ricorda il livello chiesto a ogni chiamata."""

    def __init__(self, **by_role):
        self.by_role = {role: list(items) for role, items in by_role.items()}
        self.levels = []

    def __call__(self, messages, *, reasoning, **kwargs):
        from app.agent.stream_session import current_llm_role_var
        role = current_llm_role_var.get()
        self.levels.append((role, reasoning.level))
        if role == "route":
            return answer(self.by_role.get("route", ['{"mode": "act"}'])[0], 0)
        return self.by_role[role].pop(0)


def _install(monkeypatch, provider, script):
    monkeypatch.setattr(provider, "_chat", script)
    providers._ensure_loaded()
    monkeypatch.setitem(providers._PROVIDERS, provider.name, provider)
    monkeypatch.setitem(providers._CLEARANCES, provider.name, provider.clearance)
    return script


def local(monkeypatch, **by_role):
    provider = OpenAICompatProvider("http://localhost:1", MODEL, name="llamacpp")
    provider.clearance = Label.PRIVATE
    return _install(monkeypatch, provider, Script(**by_role))


def cloud(monkeypatch, clearance=Label.PRIVATE, floor=None, **by_role):
    provider = CloudOpenAIProvider("http://localhost:2", [MODEL], "cloud-test", api_key="k", lists_models=bool(floor))
    provider.clearance = clearance
    monkeypatch.setattr(provider, "_effort_floor", lambda model, reasoning: floor)
    return _install(monkeypatch, provider, Script(**by_role))


@pytest.fixture
def manager(monkeypatch):
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    mgr.execute_tool.return_value = {"ok": True}
    monkeypatch.setattr("app.agent.agent_loop.get_registry_manager", lambda: mgr)
    return mgr


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(graph_module, "retrieve_memory_node", lambda state: {"memory_context": ""})
    monkeypatch.setattr(respond_module, "remember_episode", lambda *a, **k: False)
    monkeypatch.setattr(thread_store, "generate_and_save_title", lambda *a, **k: None)
    monkeypatch.setattr(gate, "INTERACTIVE_GRACE_SECONDS", 0.0)
    monkeypatch.setattr(settings, "tasks_delegation_web", "never")
    graph = graph_module.build_graph()
    monkeypatch.setattr(agent_runner, "get_app_graph", lambda: graph)


@pytest.fixture
def thread():
    tid = f"t-reason-{uuid.uuid4().hex[:10]}"
    yield tid
    agent_runner._queues.pop(tid, None)
    agent_runner._running.pop(tid, None)
    remove_session(tid)


@pytest.fixture
def session():
    sess = create_session(f"t-reason-{uuid.uuid4().hex[:10]}")
    token = current_session_var.set(sess)
    yield sess
    current_session_var.reset(token)
    remove_session(sess.thread_id)


def _until(predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _saved(thread_id, count=1):
    """Il ragionamento dell'ultima risposta salvata, dopo che ce ne sono almeno `count`."""
    def replies():
        return [m for m in thread_store.get_thread_messages(thread_id) if m["sender"] == "assistant"]

    assert _until(lambda: len(replies()) >= count), replies()
    return replies()[-1]["metrics"]["reasoning"]


def _turn(text, thread_id, **kwargs):
    agent_runner.start_turn(text, thread_id, force_mode="act", web_search=False, **kwargs)
    assert _until(lambda: thread_id not in agent_runner._running)


def levels(reasoning):
    return {p["phase"]: p["level"] for p in reasoning["phases"]}


def phase(reasoning, name):
    return next(p for p in reasoning["phases"] if p["phase"] == name)


def _loop(mode="act", **meta):
    from app.agent import llm_calls
    return run_agent_loop("elenca i container", mode, meta=meta, **llm_calls.agent_loop_llm_fns(None, None))


# --- cosa dice una chiamata ---------------------------------------------------------------------------

@pytest.mark.parametrize("level, sent, tokens, expected", [
    ("medium", "high", 50, "medium"), ("low", "budget:8192", None, "low"), ("medium", "on", None, "medium"),
    ("off", "off", 0, "off"), ("off", "none", 0, "off"),
    ("off", "budget:256", 3, "min"), ("off", "minimal", None, "min"),
    ("off", None, 40, "default"), ("off", None, 0, None), ("medium", None, None, None),
])
def test_the_outcome_of_a_call(level, sent, tokens, expected):
    assert outcome(level, sent, tokens) == expected


def test_only_the_three_phases_are_recorded():
    record = ReasoningRecord()
    for role in ("route", "title", "summarize", "vision", "rewrite_exit"):
        record.note(role, "low", "low", 5)
    assert record.snapshot() is None
    record.set_inputs("hard", "nope")
    assert record.snapshot() == {"choice": "auto", "difficulty": "hard", "phases": []}


# --- il turno intero ----------------------------------------------------------------------------------

def test_a_direct_answer_is_saved_with_its_level_difficulty_and_choice(monkeypatch, quiet, manager, thread):
    local(monkeypatch, route=['{"mode": "act", "difficulty": "hard"}'], answer=[answer(thought=70)])
    _turn("ciao", thread, reasoning_effort="low")
    assert _saved(thread) == {"choice": "low", "difficulty": "hard",
                              "phases": [{"phase": "answer", "level": "low", "sent": "low", "tokens": 70}]}


def test_a_turn_with_tools_shows_the_answer_asked_again_above_the_selection(monkeypatch, quiet, manager, thread):
    local(monkeypatch, answer=[tool("list_containers"), answer("bozza", 20), answer("Sintesi.", 30)])
    _turn("elenca", thread)
    reasoning = _saved(thread)
    assert levels(reasoning) == {"select": "low", "answer": "medium"}
    assert phase(reasoning, "select")["tokens"] == 10 and phase(reasoning, "answer")["tokens"] == 50
    assert phase(reasoning, "answer")["sent"] == "high"  # `medium` sul template di Qwen4
    assert phase(reasoning, "answer")["first"] == "low"  # la bozza buttata, al livello della selezione


def test_a_level_raised_after_a_failed_step_shows_where_it_started(monkeypatch, manager, session):
    manager.execute_tool.side_effect = [{"error": "non c'è"}, {"ok": True}]
    local(monkeypatch, answer=[tool("stop_container"), tool("list_containers", "c2"), answer("fatto")])
    _loop(mode="plan")  # plan: selezione e risposta `medium`, dopo il passo fallito la selezione sale a `high`
    select = phase(session.get_metrics()["reasoning"], "select")
    assert (select["first"], select["level"], select["sent"], select["tokens"]) == ("medium", "high", "xhigh", 20)


def test_a_new_answer_that_fails_leaves_the_level_of_the_draft(monkeypatch, manager, session):
    local(monkeypatch, answer=[tool("list_containers"), answer("La bozza."),
                               {"content": "", "metrics": {}, "error": "server occupato"}])
    assert _loop()["final_response"] == "La bozza."
    assert levels(session.get_metrics()["reasoning"])["answer"] == "low"


def test_a_turn_resumed_after_an_approval_keeps_the_phases_done_before(monkeypatch, quiet, manager, thread):
    request = approvals.create_approval_request("stop_container", {}, thread_id=thread, mode="act", risk_reason="mutazione")
    manager.execute_tool.side_effect = [approvals.approval_response(request, "Confermi?"), {"ok": True}]
    local(monkeypatch, route=['{"mode": "act", "difficulty": "hard"}'],
          answer=[tool("stop_container"), answer("bozza"), answer("Fermato.")])

    _turn("ferma il 101", thread, reasoning_effort="low")
    assert levels(_saved(thread)) == {"select": "low"}

    agent_runner.start_turn_resume(turn_checkpoints.load(request.request_id), request.request_id, True)
    # La risposta prende il posto della richiesta: resta un messaggio solo
    assert _until(lambda: thread_store.get_thread_messages(thread)[-1]["content"] == "Fermato.")
    reasoning = _saved(thread)
    assert levels(reasoning) == {"select": "low", "answer": "medium"}
    assert (reasoning["difficulty"], reasoning["choice"]) == ("hard", "low")
    assert phase(reasoning, "select")["tokens"] == 10


def test_a_task_resumed_after_an_approval_keeps_the_phases_done_before(monkeypatch, quiet, manager, thread):
    monkeypatch.setattr(settings, "tasks_delegation_web", "always")
    monkeypatch.setattr(manager_module, "_manager", TaskManager())
    request = approvals.create_approval_request("stop_container", {}, thread_id=thread, mode="act", risk_reason="mutazione")
    manager.execute_tool.side_effect = [approvals.approval_response(request, "Confermi?"), {"ok": True}]
    local(monkeypatch, route=['{"mode": "act", "difficulty": "hard"}'],
          answer=[tool("stop_container"), answer("bozza"), answer("Fermato.")])

    _turn("ferma il 101", thread)
    assert levels(_saved(thread, count=2)) == {"select": "medium"}
    assert _until(lambda: not manager_module.get_manager().running())

    resolve_request(request.request_id, "approve")
    reasoning = _saved(thread, count=3)
    assert _until(lambda: not manager_module.get_manager().running())
    assert levels(reasoning) == {"select": "medium", "answer": "high"} and reasoning["difficulty"] == "hard"


def test_the_result_of_a_background_task_has_its_own_phases(monkeypatch, quiet, manager, thread):
    monkeypatch.setattr(settings, "tasks_delegation_web", "always")
    monkeypatch.setattr(manager_module, "_manager", TaskManager())
    local(monkeypatch, route=['{"mode": "act", "difficulty": "easy"}'], answer=[answer("fatto", 5)])

    _turn("sposta la cena", thread, reasoning_effort="high")

    reasoning = _saved(thread, count=2)
    assert _until(lambda: not manager_module.get_manager().running())
    assert (reasoning["difficulty"], reasoning["choice"]) == ("easy", "high")
    assert levels(reasoning) == {"answer": "low"}  # act direct answer: `low`, difficoltà −1, scelta +1


@pytest.mark.parametrize("floor, thought, expected", [("minimal", 0, "min"), (None, 40, "default"), (None, 0, None),
                                                      ("none", 0, "off")])
def test_a_cloud_shows_what_it_was_sent_not_what_the_table_says(monkeypatch, manager, session, floor, thought, expected):
    cloud(monkeypatch, floor=floor, answer=[answer(thought=thought)])
    token = providers.turn_provider_var.set("cloud-test")
    try:
        _loop()
    finally:
        providers.turn_provider_var.reset(token)
    reasoning = session.get_metrics().get("reasoning")
    assert (levels(reasoning)["answer"] if reasoning else None) == expected
    if expected:
        assert phase(reasoning, "answer")["sent"] == floor


def test_a_turn_that_falls_back_to_the_local_model_shows_the_local_levels(monkeypatch, manager, session):
    local(monkeypatch, answer=[answer()])
    cloud(monkeypatch, clearance=Label.PUBLIC)
    token = providers.turn_provider_var.set("cloud-test")
    try:
        from app.agent import llm_calls
        run_agent_loop("x", "act", tag=flows.tag_of("private", "test"), **llm_calls.agent_loop_llm_fns(None, None))
    finally:
        providers.turn_provider_var.reset(token)
    assert session.fallbacks and levels(session.get_metrics()["reasoning"]) == {"answer": "low"}


def test_off_on_a_model_that_always_reasons_is_saved_as_its_minimum(monkeypatch, quiet, manager, thread):
    provider = OpenAICompatProvider("http://localhost:1", "LFM2.5-1.2B", name="llamacpp")
    provider.clearance = Label.PRIVATE
    _install(monkeypatch, provider, Script(answer=[answer(thought=12)]))
    _turn("ciao", thread, reasoning_effort="off")
    reasoning = _saved(thread)
    assert reasoning["choice"] == "off"
    assert reasoning["phases"] == [{"phase": "answer", "level": "min", "sent": "budget:256", "tokens": 12}]


def test_the_json_copy_of_a_plan_is_not_the_plan_phase(monkeypatch, session):
    from app.agent.nodes.plan import draft_plan, generate_plan_structure
    local(monkeypatch, plan=[answer("1. passo", 80), answer('{"steps": []}', 0)])
    draft_plan("u", "s", tag=PUBLIC_TAG)
    generate_plan_structure("compito", "u", plan_text="1. passo", tag=PUBLIC_TAG)
    assert session.get_metrics()["reasoning"]["phases"] == [{"phase": "plan", "level": "high", "sent": "xhigh", "tokens": 80}]


def test_the_preset_route_of_a_task_gives_the_session_its_inputs(session):
    mode_router_node({"preset_route": {"mode": "act", "difficulty": "hard"}, "reasoning_effort": "max"})
    assert (session.reasoning_used.difficulty, session.reasoning_used.choice) == ("hard", "max")


# --- inspect_image ------------------------------------------------------------------------------------

def _inspect(monkeypatch):
    """Il livello chiesto da `inspect_image` al modello."""
    script = local(monkeypatch, vision=[answer("un quadrato rosso")])
    Path(settings.uploads_dir).mkdir(parents=True, exist_ok=True)
    image = Path(settings.uploads_dir) / "test-reasoning-vision.png"
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    image.write_bytes(buf.getvalue())
    try:
        res = flows.run_with_call_tag(PUBLIC_TAG, VisionRegistry().execute_tool, "inspect_image",
                                      {"image_path_or_url": image.name})
    finally:
        image.unlink(missing_ok=True)
    assert res.get("success"), res
    return script.levels[-1][1]


def test_outside_a_turn_the_image_is_described_at_medium(monkeypatch):
    token = current_session_var.set(None)  # `start_turn` lascia la sua sessione nel contesto del test
    try:
        assert _inspect(monkeypatch) == "medium"
    finally:
        current_session_var.reset(token)


@pytest.mark.parametrize("difficulty, choice, expected", [
    (None, "auto", "medium"), ("easy", "auto", "low"), ("hard", "auto", "high"), ("normal", "max", "max"),
    ("hard", "off", "off"),
])
def test_the_image_follows_the_level_of_the_turn(monkeypatch, session, difficulty, choice, expected):
    session.reasoning_used.set_inputs(difficulty, choice)
    assert _inspect(monkeypatch) == expected
    # Il tool non è una fase mostrata
    assert session.get_metrics()["reasoning"]["phases"] == []
