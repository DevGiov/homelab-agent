"""I tool dei task in background (docs/channels/VOICE_DESIGN.md, punto 4): stato, nota e stop chiesti nella conversazione.

Il grafo e i nodi finti sono quelli di test_tasks (`world`): i task girano davvero, fermi a un cancello."""
from datetime import datetime, timedelta, timezone

import pytest
from test_tasks import _finished, _messages, _turn, _until, client, thread, world  # noqa: F401

from app.agent.mode_policy import get_mode_policy
from app.agent.mode_router import RouteDecision
from app.agent.nodes.delegate import delegation_of
from app.registry.manager import ToolRegistryManager
from app.registry.tasks_tool import SECRET_TEXT, TasksReadRegistry, TasksRegistry
from app.security import auto_review, flows, policy
from app.tasks import gate, store
from app.tasks.manager import NOTE_MESSAGE

TOOLS = ["background_tasks", "background_task_note", "background_task_stop"]
DINNER = "sposta la cena"


@pytest.fixture
def dinner(world, thread):  # noqa: F811
    """Un task al lavoro, fermo al secondo passo."""
    world.routes[DINNER] = "act"
    gate_event = world.gate(DINNER)
    task_id = _turn(DINNER, thread)["task"]["task_id"]
    assert world.at_gate[DINNER].wait(5)
    return task_id, gate_event


def call(tool, args=None, thread_id="altra", security="dangerous", registries=("tasks",), tag=flows.PUBLIC_TAG):
    return ToolRegistryManager().execute_tool(tool, args or {}, list(registries), thread_id=thread_id, mode="act",
                                              security_mode=security, tag=tag)


def rows(result):
    return {r["task_id"]: r for r in result["tasks"]}


# --- A che punto è -----------------------------------------------------------------------------------------

def test_the_list_tells_how_far_a_running_task_is_from_any_conversation(dinner, thread):  # noqa: F811
    task_id, _ = dinner
    row = rows(call("background_tasks"))[task_id]
    assert row["request"] == DINNER and row["status"] == "al lavoro" and row["this_conversation"] is False
    assert row["steps_done"] == 1 and row["last_steps"] == ["list_events(day: oggi)"]
    assert row["current_step"] == "create_event(title: cena)"
    assert row["created_minutes_ago"] == 0 and row["working_for_minutes"] == 0
    assert rows(call("background_tasks", thread_id=thread))[task_id]["this_conversation"] is True


def test_a_finished_task_gives_its_result_and_leaves_the_list_after_a_day(dinner):
    task_id, gate_event = dinner
    gate_event.set()
    _finished(task_id)
    row = rows(call("background_tasks"))[task_id]
    assert row["status"] == "finito" and "current_step" not in row and "result" not in row
    detail = rows(call("background_tasks", {"task_id": task_id}))[task_id]
    assert detail["result"] == f"fatto: {DINNER}" and len(detail["steps"]) == 2
    assert detail["sensitivity"] == "private"  # l'etichetta del risultato, più alta di quella della richiesta

    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    store.update(task_id, finished_at=old)
    assert task_id not in rows(call("background_tasks"))
    assert task_id in rows(call("background_tasks", {"task_id": task_id}))


def test_no_tasks_is_said_and_an_unknown_id_is_an_error(monkeypatch):
    monkeypatch.setattr(store, "list_tasks", lambda status: [])
    answer = call("background_tasks")
    assert answer["tasks"] == [] and "Nessun lavoro" in answer["note"]
    assert "Nessun task" in call("background_tasks", {"task_id": "tsk_000000000000"})["error"]


# --- Privacy ------------------------------------------------------------------------------------------------

def test_the_result_takes_the_highest_label_of_the_tasks_it_shows(dinner):
    task_id, _ = dinner
    store.update(task_id, tag={"label": "internal", "untrusted": True, "reasons": []})
    row = call("background_tasks", {"task_id": task_id})
    tag = flows.result_tag("background_tasks", {}, row)
    assert tag.label == flows.Label.INTERNAL and tag.untrusted
    store.update(task_id, tag=None)  # senza etichetta: privato
    assert flows.result_tag("background_tasks", {}, call("background_tasks", {"task_id": task_id})).label == flows.Label.PRIVATE
    assert flows.result_tag("background_tasks", {}, {"tasks": []}).label == flows.Label.PUBLIC
    assert flows.result_tag("background_tasks", {}, None).label == flows.Label.PRIVATE
    assert not flows.verifiable_result("background_tasks", row)


def test_a_task_with_secrets_shows_only_its_state(dinner):
    task_id, _ = dinner
    store.update(task_id, tag={"label": "secret", "untrusted": False, "reasons": []})
    for args in ({}, {"task_id": task_id}):
        row = rows(call("background_tasks", args))[task_id]
        assert row["request"] == SECRET_TEXT and row["status"] == "al lavoro" and row["sensitivity"] == "private"
        assert not {"steps", "last_steps", "current_step", "result", "reason"} & set(row)


def test_the_approval_names_the_task_unless_it_is_private(dinner):
    task_id, _ = dinner
    store.update(task_id, tag={"label": "public", "untrusted": False, "reasons": []})
    stop = policy.enforce_guardrails("background_task_stop", {"task_id": task_id}, security_mode="normal")
    assert stop["approval_required"] and f"«{DINNER}»" in stop["message"] and "non riparte" in stop["message"]
    store.update(task_id, tag={"label": "private", "untrusted": False, "reasons": []})
    note = policy.enforce_guardrails("background_task_note", {"task_id": task_id, "text": "x"}, security_mode="normal")
    assert task_id in note["message"] and DINNER not in note["message"]


# --- Nota e stop --------------------------------------------------------------------------------------------

def test_a_note_reaches_the_task_with_the_label_of_the_turn_that_wrote_it(dinner, thread):  # noqa: F811
    task_id, _ = dinner
    store.update(task_id, tag=None)
    tag = flows.tag_of(flows.Label.PRIVATE, "tool:calendar_get_event", untrusted=True)
    answer = call("background_task_note", {"task_id": task_id, "text": " alle nove "}, tag=tag)
    assert task_id in rows(answer)
    data = [e["data"] for e in store.events(task_id) if e["type"] == "note"][0]
    assert (data["text"], data["source"], data["label"]) == ("alle nove", "agent", "private")
    assert store.get(task_id)["tag"]["label"] == "private" and store.get(task_id)["tag"]["untrusted"]
    assert _messages(thread)[-1]["content"] == NOTE_MESSAGE.format(text="alle nove")
    assert "error" in call("background_task_note", {"task_id": task_id, "text": "  "})


def test_stop_cancels_the_task_and_a_finished_one_says_so(dinner):
    task_id, gate_event = dinner
    assert rows(call("background_task_stop", {"task_id": task_id}))[task_id]["status"] == "si sta fermando"
    gate_event.set()
    assert _until(lambda: store.get(task_id)["status"] == "canceled")
    assert call("background_task_stop", {"task_id": task_id}) == {"error": "Il task è già finito."}


def test_a_task_does_not_see_itself_and_cannot_change_another(dinner):
    task_id, _ = dinner
    token = gate.task_id_var.set(task_id)
    try:
        assert task_id not in rows(call("background_tasks"))
        for tool in TOOLS[1:]:
            assert "error" in call(tool, {"task_id": task_id, "text": "x"})
    finally:
        gate.task_id_var.reset(token)
    assert not store.get(task_id)["cancel_requested"]


# --- Dove sono i tool, e chi li può usare --------------------------------------------------------------------

def test_reading_is_in_ask_and_changing_only_in_act_and_plan():
    manager = ToolRegistryManager()
    for mode, expected in (("chat", []), ("ask", TOOLS[:1]), ("act", TOOLS), ("plan", TOOLS)):
        names = [t["name"] for t in manager.get_tools_for_mode(get_mode_policy(mode).allowed_registries)]
        assert [n for n in names if n.startswith("background_task")] == expected, mode
    assert "error" in TasksReadRegistry().execute_tool("background_task_stop", {"task_id": "tsk_1"})
    assert [t["name"] for t in TasksRegistry().get_tools()] == TOOLS


def test_only_the_read_tool_needs_no_approval():
    assert policy.is_view_tool("background_tasks") and policy.classify_tool("background_tasks") == "safe"
    for tool in TOOLS[1:]:
        assert not policy.is_view_tool(tool) and policy.classify_tool(tool) == "risky"
    assert auto_review.tool_class("background_task_stop") == "destructive"
    assert auto_review.tool_class("background_task_note") == "light_write"


@pytest.mark.parametrize("groups, delegated", [(["tasks"], False), (["tasks", "mcp:x"], True), ([], True), (None, True)])
def test_a_request_about_the_tasks_stays_in_the_turn(groups, delegated):
    state = {"thread_id": "t", "mode": "act", "task": "ferma quel lavoro",
             "route_decision": RouteDecision(mode="act", tool_groups=groups).to_dict()}
    config = {"configurable": {"delegate": {"delegation": "always", "channel": "telegram"}}}
    assert delegation_of(state, config)["delegated"] is delegated
