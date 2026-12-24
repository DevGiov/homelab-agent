"""ISS-34: chi si aggancia a un turno che esegue un piano riceve il piano e lo stato dei passi."""
from unittest.mock import patch

from app.agent.execution_log import _PlanRun
from app.agent.stream_session import StreamSession, current_session_var
from app.security.flows import PUBLIC_TAG

PLAN = {"steps": [
    {"id": 1, "tool": "proxmox-mcp__allocate_ip", "args": {"vmid": 200, "hostname": "x"}, "description": "Riserva un IP",
     "output_var": "ip"},
    {"id": 2, "tool": "proxmox-mcp__create_lxc_from_template", "args": {"template_vmid": 100, "name": "x"},
     "description": "Crea il container", "depends_on": 1},
    {"id": 3, "tool": "proxmox-mcp__add_pihole_dns_record", "args": {"domain": "x.lab", "target_ip": "{{ip}}"},
     "description": "Aggiunge il DNS", "depends_on": 2},
]}
RESULTS = {"proxmox-mcp__allocate_ip": {"ip": "10.0.0.7"}, "proxmox-mcp__create_lxc_from_template": {"vmid": 251}}


def _statuses(snapshot):
    return [node["status"] for node in snapshot["plan_structure"]["nodes"]]


def _run(sess, execute, call=None):
    """Esegue `call` (un piano) con la sessione del turno e il registry sostituito."""
    token = current_session_var.set(sess)
    try:
        with patch("app.agent.execution_log.get_registry_manager") as get_manager, \
                patch("app.agent.execution_log.generate_rollback_plan_with_llm", return_value=None):
            get_manager.return_value.execute_tool.side_effect = execute
            return call() if call else _PlanRun(PLAN, "t", sess.thread_id, "dangerous", None, tag=PUBLIC_TAG).advance()
    finally:
        current_session_var.reset(token)


def test_the_snapshot_carries_the_plan_and_the_state_of_its_steps_as_they_progress():
    sess = StreamSession("t-sync-plan")
    seen = []

    def execute(tool, args, allowed, **kw):
        seen.append(sess.get_snapshot())
        return RESULTS.get(tool, {"status": "ok"})

    out = _run(sess, execute)

    # La risposta finale, che si salva, mostra ancora i passi (e il piano com'era, per i turni dopo)
    assert _statuses(out) == ["success", "success", "success"] and out["plan_structure"]["steps"] == PLAN["steps"]
    assert "nodes" not in PLAN
    assert seen[0]["plan_steps"] == ["Riserva un IP", "Crea il container", "Aggiunge il DNS"]
    assert seen[0]["plan_structure"]["nodes"][1] == {
        "id": "2", "tool_name": "proxmox-mcp__create_lxc_from_template", "description": "Crea il container",
        "depends_on": ["1"], "status": "pending"}
    assert [_statuses(s) for s in seen] == [["running", "pending", "pending"], ["success", "running", "pending"],
                                            ["success", "success", "running"]]
    assert _statuses(sess.get_snapshot()) == ["success", "success", "success"]


def test_a_client_already_attached_receives_every_change_of_the_plan():
    sess = StreamSession("t-sync-plan-events")
    inbox = sess.subscribe()

    _run(sess, lambda tool, args, allowed, **kw: RESULTS.get(tool, {"status": "ok"}))

    events = []
    while not inbox.empty():
        events.append(inbox.get())
    plans = [_statuses(e) for e in events if e["type"] == "plan"]
    # Finito un passo lo stato dice `success` anche prima che parta il successivo (una pausa sta in mezzo)
    assert ["success", "pending", "pending"] in plans and ["success", "success", "pending"] in plans
    assert plans[-1] == ["success", "success", "success"]


def test_a_failed_step_and_the_rollback_show_in_the_plan():
    sess = StreamSession("t-sync-plan-rollback")
    seen = []

    def execute(tool, args, allowed, **kw):
        if tool == "proxmox-mcp__add_pihole_dns_record":
            return {"error": "timeout"}
        if kw.get("compensation"):
            seen.append(_statuses(sess.get_snapshot()))
            return {"status": "ok"}
        return RESULTS[tool]

    _run(sess, execute)

    assert seen == [["success", "success", "failed"], ["success", "rolled_back", "failed"]]
    assert _statuses(sess.get_snapshot()) == ["rolled_back", "rolled_back", "failed"]


def test_a_plan_resumed_after_an_approval_shows_where_it_is():
    """La ripresa ha una sessione nuova: il piano e i passi già fatti ci devono essere dall'inizio."""
    saved = {}

    def first(tool, args, allowed, **kw):
        if tool == "proxmox-mcp__create_lxc_from_template":
            return {"approval_required": True, "request_id": "apr_sync", "message": "Confermi?"}
        return RESULTS[tool]

    with patch("app.agent.execution_log.turn_checkpoints.save", side_effect=lambda rid, kind, state: saved.update(state=state)):
        _run(StreamSession("t-sync-plan-resume"), first)

    resumed = StreamSession("t-sync-plan-resume")
    seen = []

    def second(tool, args, allowed, **kw):
        seen.append(_statuses(resumed.get_snapshot()))
        return RESULTS.get(tool, {"status": "ok"})

    with patch("app.agent.execution_log.approvals.approved_request_for", return_value=None):
        _run(resumed, second, lambda: _PlanRun.restore(saved["state"]).resume("apr_sync", True))

    assert seen == [["success", "running", "pending"], ["success", "success", "running"]]
    assert resumed.get_snapshot()["plan_steps"][0] == "Riserva un IP"
