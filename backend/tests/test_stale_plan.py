"""Un piano strutturato vale solo nel turno subito dopo averlo mostrato: prima un turno act con `execute` (il default
della Web UI) rieseguiva il piano vecchio rimasto nello stato salvato della conversazione."""
import uuid

from app.agent.nodes.intake import intake_node
from app.memory import thread_store

PLAN = {"steps": [{"id": 1, "tool": "proxmox-mcp__stop_container", "args": {"vmid": 1}}]}


def _thread(*assistant_messages):
    tid = f"t-stale-plan-{uuid.uuid4().hex[:8]}"
    thread_store.init_db()
    for msg in assistant_messages:
        thread_store.save_user_message(tid, "richiesta")
        thread_store.save_assistant_message(tid, msg)
    return tid


def _intake(tid):
    return intake_node({"task": "spegni le luci", "thread_id": tid, "execute": True, "plan_structure": PLAN,
                        "plan": {"plan_structure": PLAN, "mode": "plan"}})


def test_plan_just_shown_is_kept_for_the_next_turn():
    tid = _thread({"response": "Ecco il piano", "mode": "plan", "plan_structure": PLAN})
    state = _intake(tid)
    assert state["plan_structure"] == PLAN


def test_old_plan_is_dropped_after_another_answer():
    tid = _thread({"response": "Ecco il piano", "mode": "plan", "plan_structure": PLAN},
                  {"response": "Ciao", "mode": "chat"})
    state = _intake(tid)
    assert state["plan_structure"] is None and "plan_structure" not in state["plan"]


def test_executed_plan_is_not_run_again():
    tid = _thread({"response": "Fatto", "mode": "act", "plan_structure": PLAN,
                   "execution_trace": [{"step_id": 1, "tool_name": "proxmox-mcp__stop_container"}]})
    assert _intake(tid)["plan_structure"] is None
