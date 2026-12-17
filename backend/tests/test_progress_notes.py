"""ISS-64 (W18): il testo che il modello scrive insieme alle chiamate ai tool resta come nota di avanzamento del passo:
evento `progress`, `note` sulla traccia e sugli eventi `step`, una riga nel prompt solo nel turno diretto."""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.agent import agent_prompts
from app.agent.agent_loop import run_agent_loop
from app.agent.llm_calls import stream_queue
from app.agent.step_events import NOTE_MAX, progress_note
from app.agent.stream_session import StreamSession, current_session_var
from app.security import flows

TOOLS = [{"name": name, "description": f"{name} descrizione",
          "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}}}
         for name in ("list_containers", "get_container_status")]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    mgr.execute_tool.return_value = {"containers": [101]}
    mgr.execute_tools_parallel.return_value = [{"containers": [101]}, {"status": "running"}]
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


@pytest.fixture
def session():
    sess = StreamSession("t-progress")
    stored = []
    sess.on_step = stored.append
    stream_token = stream_queue.set(sess)
    session_token = current_session_var.set(sess)
    yield sess, stored
    stream_queue.reset(stream_token)
    current_session_var.reset(session_token)


def call(call_id, name, **arguments):
    return {"id": call_id, "name": name, "arguments": json.dumps(arguments)}


def model(*steps):
    return MagicMock(side_effect=[{"content": "", "reasoning_content": "", **step} for step in steps])


def loop(native, mode="act", **kwargs):
    # Risposta e scelta dei tool allo stesso livello: la risposta del passo è quella finale (test_turn_reasoning.py)
    kwargs.setdefault("meta", {"reasoning": {"choice": "off"}})
    return run_agent_loop("elenca i container", mode, call_llm_fn=MagicMock(), call_llm_structured_fn=MagicMock(),
                          call_llm_native_fn=native, **kwargs)


def drain(sub):
    events = []
    while not sub.empty():
        events.append(sub.get_nowait())
    return events


def test_the_text_before_the_calls_is_a_progress_note_and_still_leaves_the_answer(manager, session):
    sess, stored = session
    sub, _ = sess.attach(always=True)
    native = model({"content": "  Guardo i\ncontainer.  ", "tool_calls": [call("a", "list_containers"), call("b", "get_container_status")]},
                   {"content": "C'è il 101."})

    res = loop(native)

    events = drain(sub)
    types = [e["type"] for e in events if e["type"] in ("content_reset", "progress")]
    assert types == ["content_reset", "progress"]
    progress = next(e for e in events if e["type"] == "progress")
    assert progress == {"type": "progress", "text": "Guardo i container.", "index": 1}
    assert res["final_response"] == "C'è il 101."
    # Su ogni passo della traccia scritto da quella chiamata, non sulla risposta
    assert len(res["execution_trace"]) == 2 and all(t["note"] == "Guardo i container." for t in res["execution_trace"])
    # La sessione la mette sugli eventi `step` del passo (chi li registra, come un task, la riceve) e sulla sua traccia
    assert stored and all(e["note"] == "Guardo i container." for e in stored)
    assert [t["note"] for t in sess.execution_trace] == ["Guardo i container."] * len(sess.execution_trace)
    assert sess.get_snapshot()["progress_note"] == "Guardo i container."


def test_each_step_keeps_its_own_note(manager, session):
    sess, stored = session
    manager.execute_tool.side_effect = [{"a": 1}, {"b": 2}]
    native = model({"content": "Prima l'elenco.", "tool_calls": [call("a", "list_containers")]},
                   {"content": "Poi lo stato.", "tool_calls": [call("b", "get_container_status", vmid=101)]},
                   {"content": "Fatto."})

    res = loop(native)

    assert [(t["step_id"], t["note"]) for t in res["execution_trace"]] == [(1, "Prima l'elenco."), (2, "Poi lo stato.")]
    ends = [(e["index"], e["note"]) for e in stored if e["phase"] == "end"]
    assert ends == [(1, "Prima l'elenco."), (2, "Poi lo stato.")]


@pytest.mark.parametrize("content", ["", "   \n "])
def test_without_text_there_is_no_note(manager, session, content):
    sess, stored = session
    sub, _ = sess.attach(always=True)
    native = model({"content": content, "tool_calls": [call("a", "list_containers")]}, {"content": "ok"})

    res = loop(native)

    assert not [e for e in drain(sub) if e["type"] in ("progress", "content_reset")]
    assert all("note" not in t for t in res["execution_trace"])
    assert all("note" not in e for e in stored)
    assert sess.progress_note is None and all("note" not in t for t in sess.execution_trace)


def test_a_note_is_capped(manager, session):
    sess, _ = session
    native = model({"content": "parola " * 200, "tool_calls": [call("a", "list_containers")]}, {"content": "ok"})

    res = loop(native)

    note = res["execution_trace"][0]["note"]
    assert len(note) == NOTE_MAX and note.endswith("…")


def test_the_note_follows_the_secret_check_of_the_step_summaries():
    assert progress_note("Leggo la chiave", flows.PUBLIC_TAG) == "Leggo la chiave"
    # Un segreto non esce nemmeno verso la Web UI: niente nota, come il riassunto di un passo si riduce al tool
    assert progress_note("Uso il token ghp_" + "a" * 36 + " per entrare", flows.PUBLIC_TAG) is None
    assert progress_note("Controllo", flows.tag_of("secret", "memoria")) is None
    # Un segreto oltre il taglio non passa nemmeno accorciato
    assert progress_note("parola " * 60 + "ghp_" + "a" * 36, None) is None
    assert progress_note("Controllo", None) == "Controllo"
    # I dati privati stanno nella Web UI, come la risposta
    assert progress_note("Controllo il calendario", flows.tag_of("private", "memoria")) == "Controllo il calendario"
    assert progress_note("<think>penso</think>", None) is None


def test_the_prompt_asks_for_a_note_only_in_a_direct_act_turn(manager, session):
    def system_prompt(native):
        return native.call_args.args[1]

    direct = model({"content": "ok"})
    loop(direct)
    assert "BEFORE TOOLS" in system_prompt(direct)

    inside_a_task = model({"content": "ok"})
    loop(inside_a_task, meta={"task_id": "tsk_1"})
    assert "BEFORE TOOLS" not in system_prompt(inside_a_task)

    ask = model({"content": "ok"})
    loop(ask, mode="ask")
    assert "BEFORE TOOLS" not in system_prompt(ask)

    # Il resto del prompt è lo stesso: la regola è solo in più, in fondo
    assert agent_prompts.native_system_prompt("act", progress_notes=True).startswith(agent_prompts.native_system_prompt("act"))
    assert len(agent_prompts.PROGRESS_NOTE_RULE) < 200


def test_a_note_written_inside_a_task_is_kept_the_same_way(manager, session):
    sess, stored = session
    native = model({"content": "Elenco i container.", "tool_calls": [call("a", "list_containers")]}, {"content": "ok"})

    res = loop(native, meta={"task_id": "tsk_1", "reasoning": {"choice": "off"}})

    assert res["execution_trace"][0]["note"] == "Elenco i container."
    assert [e["note"] for e in stored if e["phase"] == "end"] == ["Elenco i container."]


def test_a_step_waiting_for_an_approval_carries_its_note(manager, session):
    manager.execute_tool.return_value = {"approval_required": True, "message": "Confermi?", "request_id": None}
    native = model({"content": "Fermo il container.", "tool_calls": [call("a", "get_container_status", vmid=101)]})

    res = loop(native)

    assert res["approval_required"] is True
    assert [t["note"] for t in res["execution_trace"] if t.get("approval_required")] == ["Fermo il container."]
