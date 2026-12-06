"""T1, punto 5: gli eventi `step` dell'agent loop e del piano, e la sessione che ne tiene tool attivo e traccia (ISS-34)."""
from unittest.mock import MagicMock, patch

import pytest

from app.agent.agent_loop import run_agent_loop
from app.agent.execution_log import execute_plan
from app.agent.step_events import SUMMARY_MAX, step_summary
from app.agent.stream_session import StreamSession, current_session_var
from app.agent.tool_schemas import ToolSelection
from app.security import flows

TOOLS = [{"name": n, "description": "", "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}}}
         for n in ("list_containers", "stop_container")]


@pytest.fixture
def session():
    """La sessione corrente del test, con i passi registrati; tolta alla fine (il contesto resta al thread dei test)."""
    sess = StreamSession("t-steps")
    events = []
    sess.on_step = events.append
    token = current_session_var.set(sess)
    yield sess, events
    current_session_var.reset(token)


def test_the_agent_loop_emits_start_and_end_of_each_step(session):
    sess, events = session
    registry = MagicMock()
    registry.get_tools_for_mode.return_value = TOOLS
    registry.execute_tool.side_effect = [[{"vmid": 101}], {"error": "non trovato"}]
    select = MagicMock(side_effect=[ToolSelection(tool_needed=True, tool_name="list_containers", arguments={}),
                                    ToolSelection(tool_needed=True, tool_name="stop_container", arguments={"vmid": 7}),
                                    ToolSelection(tool_needed=False)])
    with patch("app.agent.agent_loop.get_registry_manager", return_value=registry):
        run_agent_loop("ferma il 7", "act", call_llm_fn=MagicMock(return_value={"content": "Il 7 non esiste, il 101 sì."}),
                       call_llm_structured_fn=select, thread_id="t-steps")
    assert [(e["phase"], e["index"], e["tool"], e["ok"]) for e in events] == [
        ("start", 1, "list_containers", None), ("end", 1, "list_containers", True),
        ("start", 2, "stop_container", None), ("end", 2, "stop_container", False)]
    assert events[2]["summary"] == 'stop_container("vmid": 7)'
    assert sess.active_tool is None
    assert [(t["step_id"], t["tool_name"], t["ok"]) for t in sess.execution_trace] == [(1, "list_containers", True),
                                                                                       (2, "stop_container", False)]
    assert sess.get_snapshot()["execution_trace"] == sess.execution_trace


def test_the_plan_emits_its_steps_with_the_description(session):
    sess, events = session
    registry = MagicMock()
    registry.execute_tool.side_effect = [{"ip": "10.0.0.5"}, {"error": "quota"}]
    plan = {"steps": [{"id": 1, "description": "Alloca un indirizzo", "tool": "allocate_ip", "args": {}},
                      {"id": 2, "description": "Crea il servizio", "tool": "create_service", "args": {}}]}
    with patch("app.agent.execution_log.get_registry_manager", return_value=registry), \
            patch("app.agent.execution_log.execute_rollback_for_step", return_value=True), \
            patch("app.agent.execution_log.get_tool_catalog", return_value=[]):
        execute_plan(plan, task="nuovo servizio", thread_id="t-steps", security_mode="normal", model=None)
    assert [(e["phase"], e["index"], e["summary"], e["ok"]) for e in events] == [
        ("start", 1, "Alloca un indirizzo", None), ("end", 1, "Alloca un indirizzo", True),
        ("start", 2, "Crea il servizio", None), ("end", 2, "Crea il servizio", False)]


def test_a_step_waiting_for_an_approval_stays_open(session):
    sess, events = session
    sess.put({"type": "step", "phase": "start", "index": 1, "tool": "stop_container", "summary": "stop", "ok": None})
    assert sess.active_tool == "stop_container" and sess.get_snapshot()["tool_used"] == "stop_container"
    assert sess.execution_trace is None and len(events) == 1


def test_the_summary_is_short_and_never_carries_a_secret():
    long = step_summary("web_search", {"query": "x" * 400})
    assert len(long) == SUMMARY_MAX and long.endswith("…")
    secret = step_summary("http_get", {"headers": {"Authorization": "Bearer ghp_" + "a" * 36}})
    assert secret == "http_get"
    # Il livello della Web UI ammette i dati privati: un riassunto scritto da loro resta
    assert step_summary("calendar_list", {"day": "oggi"}, tag=flows.tag_of("private", "memoria")) == 'calendar_list("day": "oggi")'
    assert step_summary("list_containers", {}) == "list_containers"
