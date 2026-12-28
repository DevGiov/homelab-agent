"""ISS-35: un'approvazione chiesta durante il turno arriva anche a chi si aggancia dopo l'evento."""
from unittest.mock import MagicMock, patch

from app.agent.agent_loop import AgentLoop
from app.agent.execution_log import _PlanRun
from app.agent.llm_calls import stream_queue
from app.agent.stream_session import StreamSession, current_session_var
from app.security.flows import PUBLIC_TAG

GUARD = {"approval_required": True, "request_id": "apr_sync", "message": "Confermi?", "command_preview": "pct stop 1",
         "command_prefix": "pct stop", "risk_reason": "mutazione", "expires_at": "2030-01-01T00:00:00+00:00"}
PENDING = {"tool_name": "stop_container", "arguments": {"vmid": 1}, "message": "Confermi?", "request_id": "apr_sync",
           "question": "Fermo il container 1?",
           "command_preview": "pct stop 1", "command_prefix": "pct stop", "risk_reason": "mutazione",
           "expires_at": "2030-01-01T00:00:00+00:00", "auto_review": None}


def _in_turn(sess, fn):
    queue_token, session_token = stream_queue.set(sess), current_session_var.set(sess)
    try:
        return fn()
    finally:
        stream_queue.reset(queue_token)
        current_session_var.reset(session_token)


def _events(inbox):
    out = []
    while not inbox.empty():
        out.append(inbox.get())
    return out


def _check(sess, inbox):
    asked = [e for e in _events(inbox) if e["type"] == "approval_required"]
    assert asked == [{"type": "approval_required", **PENDING}]
    # Chi si aggancia adesso, prima del `final`, lo trova nello `sync`
    assert sess.get_snapshot()["approval"] == PENDING


def test_an_approval_of_the_agent_loop_is_in_the_snapshot():
    sess = StreamSession("t-sync-approval")
    inbox = sess.subscribe()
    assert sess.get_snapshot()["approval"] is None
    with patch("app.agent.agent_loop.turn_checkpoints.save"):
        loop = AgentLoop("ferma il container 1", "act", None, None, None, sess.thread_id, None, None, "auto")
        _in_turn(sess, lambda: loop._approval_result(1, "stop_container", {"vmid": 1}, GUARD, None))
    _check(sess, inbox)


def test_an_approval_of_a_plan_step_is_in_the_snapshot():
    sess = StreamSession("t-sync-approval-plan")
    inbox = sess.subscribe()
    plan = {"steps": [{"id": 1, "tool": "stop_container", "args": {"vmid": 1}, "description": "Ferma"}]}
    manager = MagicMock()
    manager.execute_tool.return_value = GUARD
    with patch("app.agent.execution_log.turn_checkpoints.save"), \
            patch("app.agent.execution_log.get_registry_manager", return_value=manager):
        _in_turn(sess, lambda: _PlanRun(plan, "t", sess.thread_id, "normal", None, tag=PUBLIC_TAG).advance())
    _check(sess, inbox)
