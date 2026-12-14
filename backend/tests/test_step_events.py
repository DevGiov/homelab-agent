"""T1, punto 5: gli eventi `step` dell'agent loop e del piano, e la sessione che ne tiene tool attivo e traccia (ISS-34)."""
from unittest.mock import MagicMock, patch

import pytest

from app.agent.agent_loop import run_agent_loop
from app.agent.execution_log import execute_plan
from app.agent.step_events import (
    ARGS_PREVIEW_MAX,
    RESULT_PREVIEW_MAX,
    SUMMARY_MAX,
    args_preview,
    emit_step,
    result_preview,
    step_summary,
)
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


def test_previews_are_capped_normalized_and_dropped_when_they_cannot_reach_the_web_ui():
    long_args = args_preview({"query": "x" * 400})
    assert len(long_args) == ARGS_PREVIEW_MAX and long_args.endswith("…")
    assert args_preview({"day": "oggi"}) == '{"day": "oggi"}'
    assert args_preview({}) is None and args_preview(None) is None
    long_result = result_preview({"out": "y" * 900})
    assert len(long_result) == RESULT_PREVIEW_MAX and long_result.endswith("…")
    assert result_preview("riga uno\n\n   riga   due") == "riga uno riga due"
    assert result_preview(None) is None and result_preview("  ") is None
    secret = "ghp_" + "a" * 36
    assert args_preview({"headers": {"Authorization": f"Bearer {secret}"}}) is None
    # Il segreto a cavallo del taglio non esce a metà
    assert result_preview("z" * (RESULT_PREVIEW_MAX - 10) + f" {secret}") is None
    # Il livello della Web UI ammette i dati privati: l'anteprima scritta da loro resta; un tag segreto no
    assert result_preview({"ok": 1}, flows.tag_of("private", "memoria")) == '{"ok": 1}'
    assert result_preview({"ok": 1}, flows.tag_of("secret", "memoria")) is None
    assert args_preview({"a": 1}, flows.tag_of("secret", "memoria")) is None


def test_the_session_puts_the_duration_on_the_end_of_a_step_it_saw_start(session):
    sess, events = session
    emit_step("start", 1, "list_containers", "list_containers", arguments={"vmid": 7})
    emit_step("end", 1, "list_containers", "list_containers", ok=True, arguments={"vmid": 7}, result=[{"vmid": 7}],
              tag=flows.PUBLIC_TAG, result_tag=flows.tag_of("private", "tool:list_containers"))
    start, end = events
    assert start["args_preview"] == '{"vmid": 7}' and "duration_ms" not in start and "result_preview" not in start
    assert end["args_preview"] == '{"vmid": 7}' and end["result_preview"] == '[{"vmid": 7}]'
    assert isinstance(end["duration_ms"], int) and end["duration_ms"] >= 0
    # Un passo ripreso dopo un'approvazione ha una sessione nuova: la fine senza inizio non ha durata
    emit_step("end", 2, "stop_container", "stop_container", ok=True)
    assert "duration_ms" not in events[-1]
    # I campi nuovi non entrano nella traccia che va alla chat
    assert set(sess.execution_trace[0]) == {"step_id", "tool_name", "summary", "ok"}
