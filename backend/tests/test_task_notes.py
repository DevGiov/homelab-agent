"""T2, punto 1: le note per un task (docs/tasks/T2_CONTRACT.md).

Il grafo e i nodi finti sono quelli di test_tasks (`world`); dove serve vedere cosa riceve il modello, il sottografo act
è l'agent loop vero con la scelta dei tool finta (`ToolSelection` da un MagicMock) e un registry finto."""
import threading
from unittest.mock import MagicMock

import pytest
from test_tasks import _finished, _messages, _status, _turn, _until, client, thread, world  # noqa: F401

from app.agent import llm_calls
from app.agent.agent_loop import NOTE_FOR_LOOP, run_agent_loop
from app.agent.execution_log import UNAPPLIED_NOTES, execute_plan
from app.agent.tool_schemas import ToolSelection
from app.agent.turn_resume import turn_meta
from app.security import approvals
from app.tasks import manager as manager_module
from app.tasks import store
from app.tasks.manager import NOTE_IN_REQUEST, NOTE_MESSAGE, NOTES_UNREAD

IBAN = "IBAN GB82 WEST 1234 5698 7654 32"  # i rilevatori lo vedono: la nota è `private`
TOOL = "save_briefing_artifact"  # risultato `public` (flows._TOOL_FLOWS): il tag del turno sale solo per la nota


def _note(client, task_id, text):  # noqa: F811
    return client.post(f"/v1/tasks/{task_id}/notes", json={"text": text})


class Loop:
    """L'agent loop vero come sottografo act: il primo passo chiama `TOOL` (che aspetta `gate`), il secondo
    risponde. `select` ricorda gli argomenti di ogni scelta del passo."""

    def __init__(self, monkeypatch, world, text, interleaved=False, approval=False):  # noqa: F811
        self.gate = threading.Event()
        self.in_step = threading.Event()
        self.registry = MagicMock()
        self.registry.get_tools_for_mode.return_value = [{"name": TOOL, "description": "",
                                                          "parameters": {"type": "object", "properties": {}}}]
        self.asked = {}

        def execute_tool(tool, args, *a, **kw):
            if approval and "approved_request" not in kw:
                req = approvals.create_approval_request(tool, args, thread_id=kw["thread_id"], mode="act",
                                                        risk_reason="mutazione")
                self.asked["request"] = req
                return approvals.approval_response(req, "Confermi?")
            self.in_step.set()
            assert self.gate.wait(10), "passo mai sbloccato"
            return {"saved": True}

        self.registry.execute_tool.side_effect = execute_tool
        self.select = MagicMock(side_effect=[
            ToolSelection(tool_needed=True, tool_name=TOOL, arguments={}, reasoning="serve"),
            ToolSelection(tool_needed=False, final_answer="Fatto.")])
        fns = {"call_llm_fn": MagicMock(return_value={"content": "Fatto."}), "call_llm_structured_fn": self.select,
               "interleaved": interleaved}
        monkeypatch.setattr("app.agent.agent_loop.get_registry_manager", lambda: self.registry)
        monkeypatch.setattr(llm_calls, "agent_loop_llm_fns", lambda *a: fns)
        world.routes[text] = "act"
        world.behaviours[text] = lambda state: run_agent_loop(text, "act", thread_id=state["thread_id"],
                                                              meta=turn_meta(state), tag=state.get("tag"), **fns)
        world.gates[text] = self.gate  # la chiusura del fixture lo apre

    def seen(self, call_index):
        """Il testo che la scelta del passo `call_index` ha mandato al modello (prompt e cronologia)."""
        kwargs = self.select.call_args_list[call_index].kwargs
        return kwargs["prompt"] + " ".join(m["content"] for m in kwargs.get("history") or [])


# --- API ---------------------------------------------------------------------------------------------

def test_the_notes_api_validates_the_text_and_refuses_a_finished_task(world, thread, client):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    gate = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.entered["sposta la cena"].wait(5)

    assert _note(client, "tsk_000000000000", "x").status_code == 404
    for bad in ("", "   ", "x" * 2001):
        assert _note(client, task_id, bad).status_code == 422
    res = _note(client, task_id, "  anche il dolce  ")
    assert res.status_code == 200 and res.json()["task_id"] == task_id and res.json()["status"] == "working"
    note = [e for e in store.events(task_id) if e["type"] == "note"]
    assert [(n["data"]["text"], n["data"]["source"], n["data"]["label"]) for n in note] == [("anche il dolce", "web", "public")]
    # Nella conversazione: un messaggio dell'utente per il task
    message = _messages(thread)[-1]
    assert message["sender"] == "user" and message["content"] == NOTE_MESSAGE.format(text="anche il dolce")
    assert message["task_id"] == task_id and NOTE_MESSAGE == "Nota per il task: {text}"

    gate.set()
    _finished(task_id)
    res = _note(client, task_id, "troppo tardi")
    assert res.status_code == 409 and res.json() == {"detail": {"code": "task_finished"}}


def test_a_note_raises_the_tag_of_the_task_like_a_message(world, thread, client):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.entered["sposta la cena"].wait(5)
    assert store.get(task_id)["tag"]["label"] == "public"
    _note(client, task_id, f"paga con {IBAN}")
    assert store.get(task_id)["tag"]["label"] == "private"
    assert _messages(thread)[-1]["sensitivity"]["label"] == "private"


# --- Quando l'esecutore la legge ----------------------------------------------------------------------

@pytest.mark.parametrize("interleaved", [False, True])
def test_a_note_reaches_the_running_loop_before_the_next_step(world, thread, client, monkeypatch, interleaved):  # noqa: F811
    loop = Loop(monkeypatch, world, "sposta la cena", interleaved=interleaved)
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert loop.in_step.wait(5)

    _note(client, task_id, f"anche il dolce, paga con {IBAN}")
    loop.gate.set()
    _finished(task_id)

    expected = NOTE_FOR_LOOP.format(text=f"anche il dolce, paga con {IBAN}")
    assert expected.startswith("Nota dell'utente arrivata durante il lavoro: ")
    assert expected not in loop.seen(0) and expected in loop.seen(1)
    if interleaved:
        assert {"role": "user", "content": expected} in loop.select.call_args_list[1].kwargs["history"]
    # La nota alza il tag del turno, dalla chiamata dopo
    assert loop.select.call_args_list[0].kwargs["tag"].label.key == "public"
    assert loop.select.call_args_list[1].kwargs["tag"].label.key == "private"
    note = next(e for e in store.events(task_id) if e["type"] == "note")
    assert note["data"]["read_at"] and note["data"]["applied"] is True
    # Letta dal loop: non torna in fondo al risultato
    assert NOTES_UNREAD not in _messages(thread)[-1]["content"]


def test_a_note_for_a_submitted_task_is_added_to_the_request(world, thread, client):  # noqa: F811
    world.routes["uno"] = world.routes["due"] = "act"
    gate = world.gate("uno")
    first = _turn("uno", thread)["task"]["task_id"]
    second = _turn("due", thread)["task"]["task_id"]
    assert world.entered["uno"].wait(5) and store.get(second)["status"] == "submitted"

    _note(client, second, "solo il martedì")
    gate.set()
    _finished(first)
    _finished(second)
    state = next(s for s in world.node_states if s["task_id"] == second)
    assert state["task"] == "due\n\n" + NOTE_IN_REQUEST.format(text="solo il martedì")
    assert NOTE_IN_REQUEST == "Nota dell'utente: {text}"


def test_a_note_for_a_paused_task_is_read_after_the_resume(world, thread, client, monkeypatch):  # noqa: F811
    loop = Loop(monkeypatch, world, "sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert loop.in_step.wait(5)
    assert client.post(f"/v1/tasks/{task_id}/pause").json()["status"] == "paused"
    _note(client, task_id, "anche il dolce")
    loop.gate.set()
    # In pausa il loop aspetta prima del passo successivo: la nota resta da leggere
    assert not _until(lambda: loop.select.call_count > 1, timeout=0.3)
    assert "read_at" not in next(e for e in store.events(task_id) if e["type"] == "note")["data"]

    client.post(f"/v1/tasks/{task_id}/resume")
    _finished(task_id)
    assert NOTE_FOR_LOOP.format(text="anche il dolce") in loop.seen(1)


def test_a_note_for_a_task_waiting_on_an_approval_is_read_after_the_resume(world, thread, client, monkeypatch):  # noqa: F811
    loop = Loop(monkeypatch, world, "sposta la cena", approval=True)
    loop.gate.set()
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    _status(task_id, store.INPUT_REQUIRED)
    assert _until(lambda: task_id not in manager_module.get_manager().running())

    assert _note(client, task_id, "anche il dolce").status_code == 200
    request_id = loop.asked["request"].request_id
    assert client.post(f"/v1/approvals/{request_id}/resolve", json={"action": "approve"}).status_code == 200
    _finished(task_id)
    assert NOTE_FOR_LOOP.format(text="anche il dolce") in loop.seen(1)


def test_a_note_that_arrives_after_the_last_step_ends_up_in_the_result(world, thread, client):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    gate = world.gate("sposta la cena")
    task_id = _turn("sposta la cena", thread)["task"]["task_id"]
    assert world.entered["sposta la cena"].wait(5)
    _note(client, task_id, f"paga con {IBAN}")
    gate.set()
    task = _finished(task_id)

    result = _messages(thread)[-1]
    assert result["content"] == f"fatto: sposta la cena\n\n{NOTES_UNREAD}\n- paga con {IBAN}"
    assert result["sensitivity"]["label"] == "private" and task["tag"]["label"] == "private"
    note = next(e for e in store.events(task_id) if e["type"] == "note")
    assert note["data"]["applied"] is False


# --- In un piano --------------------------------------------------------------------------------------

def test_a_plan_records_the_notes_as_not_applied(world, thread, client, monkeypatch):  # noqa: F811
    task = store.create(thread, "migra", "plan", {}, None, None)
    store.set_status(task["task_id"], store.WORKING)
    registry = MagicMock()
    calls = []

    def execute_tool(tool, args, *a, **kw):
        calls.append((tool, args))
        if len(calls) == 1:
            manager_module.get_manager().add_note(task["task_id"], f"usa il disco nuovo, {IBAN}")
        return {"ok": True}

    registry.execute_tool.side_effect = execute_tool
    monkeypatch.setattr("app.agent.execution_log.get_registry_manager", lambda: registry)
    plan = {"steps": [{"id": 1, "tool": "start_container", "args": {"vmid": 101}},
                      {"id": 2, "tool": "start_container", "args": {"vmid": 102}}]}
    result = execute_plan(plan, task="migra", thread_id="task:x", security_mode="normal", model=None,
                          meta={"task_id": task["task_id"]})

    # I passi restano quelli decisi; la nota è nel riepilogo, con la sua etichetta nel turno
    assert calls == [("start_container", {"vmid": 101}), ("start_container", {"vmid": 102})]
    assert result["final_response"].endswith(f"**{UNAPPLIED_NOTES}**\n- usa il disco nuovo, {IBAN}")
    assert UNAPPLIED_NOTES == "Note non applicate al piano:"
    assert result["tag"]["label"] == "private"
    note = next(e for e in store.events(task["task_id"]) if e["type"] == "note")
    assert note["data"]["applied"] is False
