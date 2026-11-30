"""Test del motore di rollback transazionale (Saga/WAL) dei piani multi-step."""
import time
from unittest.mock import patch

from app.agent.execution_log import ExecutionLog, execute_rollback_for_step, generate_rollback_plan_with_llm
from app.agent.graph import build_graph
from app.agent.tool_catalog import get_tool_catalog
from app.security.flows import PUBLIC_TAG
from app.security.policy import enforce_guardrails

PLAN_WITH_FAILING_LAST_STEP = {
    "steps": [
        {
            "id": 1,
            "tool": "proxmox-mcp__allocate_ip",
            "args": {"vmid": 200, "hostname": "test-rollback"},
            "output_var": "allocated_ip",
            "description": "Allocazione IP statico",
        },
        {
            "id": 2,
            "tool": "proxmox-mcp__create_lxc_from_template",
            "args": {"template_vmid": 100, "name": "test-rollback"},
            "output_var": "vmid",
            "depends_on": 1,
            "description": "Creazione container LXC",
        },
        {
            "id": 3,
            "tool": "proxmox-mcp__add_pihole_dns_record",
            "args": {"domain": "test-rollback.lab", "target_ip": "{{allocated_ip}}"},
            "depends_on": 2,
            "description": "Configurazione DNS Pi-hole",
        },
    ]
}


def _plan_state(thread_id: str, security_mode: str) -> dict:
    # Il piano si esegue solo subito dopo essere stato mostrato nella conversazione (intake_node)
    from app.memory import thread_store
    thread_store.init_db()
    thread_store.save_assistant_message(thread_id, {"response": "Ecco il piano", "mode": "plan",
                                                    "plan_structure": PLAN_WITH_FAILING_LAST_STEP})
    return {
        "task": "Test Rollback Execution",
        "thread_id": thread_id,
        "force_mode": "act",
        "execute": True,
        "security_mode": security_mode,
        "plan_structure": PLAN_WITH_FAILING_LAST_STEP,
        "memory_context": None,
        "mode": "",
        "plan": {},
        "tool_result": None,
        "final_response": "",
    }


def _run_plan(security_mode: str):
    """Esegue il piano con MetaMCP mockato; ritorna (tool forward chiamati, tool di rollback chiamati)."""
    forward_calls, rollback_calls = [], []

    def mock_call_tool(tool_name, arguments):
        if tool_name == "proxmox-mcp__allocate_ip":
            forward_calls.append(tool_name)
            return {"ip": "192.168.1.250", "status": "allocated"}
        if tool_name == "proxmox-mcp__create_lxc_from_template":
            forward_calls.append(tool_name)
            return {"vmid": 250, "status": "created"}
        if tool_name == "proxmox-mcp__add_pihole_dns_record":
            forward_calls.append(tool_name)
            return {"error": "Simulated Pi-hole API Timeout"}
        rollback_calls.append((tool_name, arguments))
        return {"status": "success"}

    def manager_execute(tool_name, arguments, allowed_registries, **kw):
        """I passi del piano passano dal ToolRegistryManager: guardrail veri, poi il server finto."""
        guard = enforce_guardrails(tool_name, arguments, thread_id=kw.get("thread_id"), mode=kw.get("mode"),
                                   security_mode=kw.get("security_mode", "normal"), task=kw.get("task"))
        if guard is not None:
            return guard if guard.get("approval_required") else {"error": guard["reason"], "blocked_by_guardrail": True}
        return mock_call_tool(tool_name, arguments)

    thread_id = f"test_rollback_{security_mode}_{time.time_ns()}"
    with patch("app.agent.execution_log.get_registry_manager") as get_manager:
        # Passi e compensazioni passano entrambi dal ToolRegistryManager (ISS-43)
        get_manager.return_value.execute_tool.side_effect = manager_execute
        build_graph().invoke(_plan_state(thread_id, security_mode), config={"configurable": {"thread_id": thread_id}})
    return forward_calls, rollback_calls


def test_failed_plan_rolls_back_completed_steps_in_reverse_order():
    forward_calls, rollback_calls = _run_plan(security_mode="dangerous")

    assert len(forward_calls) == 3
    assert [name for name, _ in rollback_calls] == ["proxmox-mcp__stop_container", "proxmox-mcp__release_ip"]
    assert str(rollback_calls[0][1].get("vmid")) == "250"
    assert rollback_calls[1][1].get("ip") == "192.168.1.250"


def test_plan_respects_security_mode_approval_gate():
    # In modalità normal allocate_ip richiede approvazione: il piano si ferma prima di eseguire tool
    forward_calls, rollback_calls = _run_plan(security_mode="normal")

    assert forward_calls == []
    assert rollback_calls == []


def test_non_reversible_tool_is_skipped():
    log = ExecutionLog({"id": 1}, "proxmox-mcp__exec_lxc_command", {"vmid": 100, "command": "rm -rf /tmp/test"})
    log.result = {"output": "ok"}

    assert execute_rollback_for_step(log, get_tool_catalog(), lambda tool, args: {"status": "success"}) is False
    assert log.rollback_error == "Tool non reversibile"


def _reversible_log() -> ExecutionLog:
    log = ExecutionLog({"id": 1}, "proxmox-mcp__allocate_ip", {"vmid": 200, "hostname": "x"})
    log.result = {"ip": "10.0.0.9", "status": "allocated"}
    return log


def test_rollback_goes_through_the_given_executor():
    calls = []
    log = _reversible_log()

    assert execute_rollback_for_step(log, get_tool_catalog(), lambda tool, args: calls.append((tool, args)) or {"ok": True})
    assert calls == [("proxmox-mcp__release_ip", {"ip": "10.0.0.9"})]
    assert log.rollback_executed is True


def test_rollback_that_needs_approval_is_not_run_and_its_request_is_closed():
    log = _reversible_log()
    with patch("app.agent.execution_log.approvals.resolve_approval") as resolve:
        ok = execute_rollback_for_step(log, get_tool_catalog(),
                                       lambda tool, args: {"approval_required": True, "request_id": "apr_x"})

    assert ok is False
    assert log.rollback_executed is False
    assert "a mano" in log.rollback_error
    resolve.assert_called_once_with("apr_x", action="deny", resolved_by="system:rollback")


def test_rollback_blocked_by_guardrail_is_reported():
    log = _reversible_log()
    ok = execute_rollback_for_step(log, get_tool_catalog(),
                                   lambda tool, args: {"error": "bloccato", "blocked_by_guardrail": True})

    assert ok is False
    assert log.rollback_error == "bloccato"


def test_plan_compensations_are_audited_through_the_registry():
    """Il rollback del piano usa execute_tool con il task marcato come rollback, non il server MCP diretto."""
    seen = []

    def manager_execute(tool_name, arguments, allowed_registries, **kw):
        seen.append((tool_name, kw.get("task", "")))
        if tool_name == "proxmox-mcp__add_pihole_dns_record":
            return {"error": "Simulated failure"}
        if tool_name == "proxmox-mcp__allocate_ip":
            return {"ip": "10.0.0.7"}
        if tool_name == "proxmox-mcp__create_lxc_from_template":
            return {"vmid": 251}
        return {"status": "success"}

    thread_id = f"test_rollback_registry_{time.time_ns()}"
    with patch("app.agent.execution_log.get_registry_manager") as get_manager, \
            patch("app.agent.execution_log.generate_rollback_plan_with_llm", return_value=None):
        get_manager.return_value.execute_tool.side_effect = manager_execute
        build_graph().invoke(_plan_state(thread_id, "dangerous"), config={"configurable": {"thread_id": thread_id}})

    rollback = [(t, task) for t, task in seen if task.startswith("Rollback:")]
    assert [t for t, _ in rollback] == ["proxmox-mcp__stop_container", "proxmox-mcp__release_ip"]


def test_stopped_plan_runs_no_more_steps_and_keeps_what_was_done():
    from app.agent.execution_log import _PlanRun
    from app.agent.stream_session import StreamSession, current_session_var

    sess = StreamSession("t_stop_plan")
    executed = []

    def manager_execute(tool_name, arguments, allowed_registries, **kw):
        executed.append(tool_name)
        sess.stop()  # l'utente ferma il turno durante il primo passo
        return {"ip": "10.0.0.8"}

    token = current_session_var.set(sess)
    try:
        with patch("app.agent.execution_log.get_registry_manager") as get_manager:
            get_manager.return_value.execute_tool.side_effect = manager_execute
            out = _PlanRun(PLAN_WITH_FAILING_LAST_STEP, "t", "t_stop_plan", "dangerous", None, tag=PUBLIC_TAG).advance()
    finally:
        current_session_var.reset(token)

    assert executed == ["proxmox-mcp__allocate_ip"]
    assert "interrotto dall'utente" in out["final_response"]
    assert "Rollback" not in out["final_response"]


def test_llm_rollback_plan_uses_model_output():
    log = ExecutionLog({"id": 1}, "proxmox-mcp__exec_lxc_command", {"vmid": 100, "command": "rm -rf /tmp/test"})
    with patch("app.agent.llm_calls.call_llm", return_value={"content": "  1. Ripristina i file da backup  "}) as mock_llm:
        plan = generate_rollback_plan_with_llm([log], "Pulizia file temporanei", "Comando fallito a metà", tag=PUBLIC_TAG)

    mock_llm.assert_called_once()
    assert plan == "1. Ripristina i file da backup"


def test_execution_log_wal_structure():
    log = ExecutionLog({"id": 1}, "proxmox-mcp__exec_lxc_command", {"vmid": 100})
    data = log.to_dict()

    assert data["timestamp_start"] is not None
    assert data["tool_name"] == "proxmox-mcp__exec_lxc_command"
