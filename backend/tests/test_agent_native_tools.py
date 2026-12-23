"""Il passo dell'agent loop con il tool calling nativo: una sola chiamata in streaming che sceglie i tool o scrive la
risposta, i risultati come messaggi `tool`, le chiamate parallele, il ripiego sulla selezione strutturata, la
pseudo-chiamata nel testo, la sospensione con un'approvazione e la ripresa dai messaggi nativi del checkpoint."""
import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.agent import turn_checkpoints
from app.agent.agent_loop import EMPTY_ANSWER, AgentLoop, run_agent_loop
from app.agent.llm_calls import agent_loop_llm_fns, stream_queue
from app.agent.stream_session import StreamSession, current_session_var
from app.agent.tool_schemas import ToolSelection
from app.evals.suites import memory_sandbox
from app.llm import providers
from app.llm.providers import OpenAICompatProvider, fallback_provider_name
from app.security import approvals

TOOLS = [{"name": name, "description": f"{name} descrizione",
          "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}}}
         for name in ("list_containers", "get_container_status", "stop_container", "web_search")]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


@pytest.fixture
def session():
    sess = StreamSession("t-native")
    stream_token = stream_queue.set(sess)
    session_token = current_session_var.set(sess)
    yield sess
    stream_queue.reset(stream_token)
    current_session_var.reset(session_token)


@pytest.fixture
def sandbox():
    with memory_sandbox():
        yield


@pytest.fixture(autouse=True)
def forget_rejections():
    providers._TOOLS_REJECTED.clear()
    yield
    providers._TOOLS_REJECTED.clear()


def call(call_id, name, **arguments):
    return {"id": call_id, "name": name, "arguments": json.dumps(arguments)}


def model(*steps):
    """Il modello finto del passo nativo: a ogni chiamata il passo successivo (testo, ragionamento, tool_calls)."""
    return MagicMock(side_effect=[{"content": "", "reasoning_content": "", **step} for step in steps])


# Ragionamento spento: risposta e scelta dei tool allo stesso livello, nessuna risposta richiesta una seconda volta
# (quella regola ha i suoi test in test_turn_reasoning.py)
SAME_LEVEL = {"reasoning": {"choice": "off"}}


def loop(task="elenca i container", mode="act", native=None, select=None, llm=None, **kwargs):
    kwargs.setdefault("meta", SAME_LEVEL)
    return run_agent_loop(task, mode, call_llm_fn=llm or MagicMock(return_value={"content": "sintesi"}),
                          call_llm_structured_fn=select or MagicMock(), call_llm_native_fn=native, **kwargs)


def drain(sub):
    events = []
    while not sub.empty():
        events.append(sub.get_nowait())
    return events


# --- una sola chiamata -----------------------------------------------------------------------------------

def test_text_without_a_tool_is_the_answer_of_a_single_call(manager):
    native, select, llm = model({"content": "Ecco la risposta.", "reasoning_content": "penso"}), MagicMock(), MagicMock()

    res = loop(native=native, select=select, llm=llm)

    assert res["final_response"] == "Ecco la risposta."
    assert native.call_count == 1
    select.assert_not_called()  # niente selezione strutturata
    llm.assert_not_called()  # niente seconda chiamata per la risposta
    manager.execute_tool.assert_not_called()
    assert "penso" in res["reasoning_content"]
    args, kwargs = native.call_args
    assert kwargs["role"] == "answer" and kwargs["reasoning_phase"] == "Analisi e Selezione Tool" and kwargs["history"] == []


def test_the_catalog_goes_as_openai_functions_with_view_and_execute_badges(manager):
    native = model({"content": "ok"})

    loop(native=native)

    _, system_prompt, tools = native.call_args.args
    assert [t["function"]["name"] for t in tools] == [t["name"] for t in TOOLS]
    by_name = {t["function"]["name"]: t for t in tools}
    assert by_name["list_containers"]["type"] == "function"
    assert by_name["list_containers"]["function"]["description"].startswith("[VIEW] list_containers descrizione")
    assert by_name["stop_container"]["function"]["description"].startswith("[EXECUTE]")
    assert by_name["stop_container"]["function"]["parameters"]["properties"]["vmid"] == {"type": "integer"}
    # Il catalogo non sta nel testo del prompt: arriva solo nel campo `tools`
    assert "list_containers" not in system_prompt and "tool_needed" not in system_prompt


def test_a_tool_call_runs_and_its_result_comes_back_as_a_tool_message(manager):
    manager.execute_tool.return_value = {"containers": [101]}
    native = model({"reasoning_content": "devo elencare", "tool_calls": [call("c1", "list_containers")]},
                   {"content": "C'è il container 101."})
    llm = MagicMock()

    res = loop(native=native, llm=llm, interleaved=True)

    assert res["final_response"] == "C'è il container 101."
    llm.assert_not_called()
    assert manager.execute_tool.call_args.args[:2] == ("list_containers", {})
    assert native.call_args_list[1].kwargs["reasoning_phase"] == "Step 2: Analisi e Selezione Tool"
    assistant, tool = native.call_args_list[1].kwargs["history"]
    assert assistant == {"role": "assistant", "content": "", "reasoning_content": "devo elencare", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "list_containers", "arguments": "{}"}}]}
    assert tool["role"] == "tool" and tool["tool_call_id"] == "c1" and '{"containers": [101]}' in tool["content"]
    assert [t["tool_name"] for t in res["execution_trace"]] == ["list_containers"]


def test_the_reasoning_of_a_step_is_resent_only_for_models_that_keep_it(manager):
    manager.execute_tool.return_value = {"ok": True}
    native = model({"reasoning_content": "ragiono", "tool_calls": [call("c1", "list_containers")]}, {"content": "fatto"})

    loop(native=native, interleaved=False)

    assert "reasoning_content" not in native.call_args_list[1].kwargs["history"][0]


def test_two_parallel_tool_calls_run_together_and_each_has_its_tool_message(manager):
    manager.execute_tools_parallel.return_value = [{"containers": [101]}, {"status": "running"}]
    native = model({"tool_calls": [call("a", "list_containers"), call("b", "get_container_status", vmid=101)]},
                   {"content": "Il 101 è acceso."})

    res = loop(native=native)

    manager.execute_tool.assert_not_called()
    sent = manager.execute_tools_parallel.call_args.args[0]
    assert [(c["tool_name"], c["arguments"]) for c in sent] == [("list_containers", {}), ("get_container_status", {"vmid": 101})]
    history = native.call_args_list[1].kwargs["history"]
    assert [m["role"] for m in history] == ["assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in history[1:]] == ["a", "b"]
    assert "running" in history[2]["content"]
    assert [t["parallel_index"] for t in res["execution_trace"]] == [0, 1]
    assert res["final_response"] == "Il 101 è acceso."


def test_calls_that_cannot_run_together_run_one_at_a_time_and_the_rest_is_deferred(manager):
    manager.execute_tool.return_value = {"stopped": True}
    native = model({"tool_calls": [call("a", "stop_container", vmid=101), call("b", "list_containers")]}, {"content": "fatto"})

    loop(native=native)

    manager.execute_tools_parallel.assert_not_called()
    assert manager.execute_tool.call_count == 1 and manager.execute_tool.call_args.args[0] == "stop_container"
    history = native.call_args_list[1].kwargs["history"]
    results = {m["tool_call_id"]: m["content"] for m in history if m["role"] == "tool"}
    assert set(results) == {"a", "b"}  # ogni chiamata ha la sua risposta
    assert "stopped" in results["a"] and "was not executed" in results["b"]


def test_the_independent_calls_run_together_and_a_call_that_cannot_is_deferred(manager):
    manager.execute_tools_parallel.return_value = [{"containers": [101]}, {"status": "running"}]
    native = model({"tool_calls": [call("a", "list_containers"), call("b", "get_container_status", vmid=101),
                                   call("c", "stop_container", vmid=101)]}, {"content": "ok"})

    loop(native=native)

    assert [c["tool_name"] for c in manager.execute_tools_parallel.call_args.args[0]] == ["list_containers", "get_container_status"]
    manager.execute_tool.assert_not_called()
    results = {m["tool_call_id"]: m["content"] for m in native.call_args_list[1].kwargs["history"] if m["role"] == "tool"}
    assert set(results) == {"a", "b", "c"} and "was not executed" in results["c"]


def test_a_note_from_the_user_during_the_task_enters_the_native_history_as_a_user_message(manager):
    manager.execute_tool.return_value = {"ok": True}
    native = model({"tool_calls": [call("a", "list_containers")]}, {"content": "fatto"})
    notes = iter([[], [{"text": "usa solo il CT 101"}]])

    with patch("app.tasks.store.take_notes", side_effect=lambda task_id: next(notes)):
        loop(native=native, meta={"task_id": "task-1"})

    last = native.call_args_list[1].kwargs["history"][-1]
    assert last["role"] == "user" and "usa solo il CT 101" in last["content"]


def test_arguments_that_are_not_json_are_reported_as_the_result_of_that_call(manager):
    native = model({"tool_calls": [{"id": "x", "name": "get_container_status", "arguments": '{"vmid": '}]}, {"content": "ok"})

    res = loop(native=native)

    manager.execute_tool.assert_not_called()
    history = native.call_args_list[1].kwargs["history"]
    assert history[0]["tool_calls"][0]["function"]["arguments"] == "{}"  # la cronologia resta valida
    assert history[1]["tool_call_id"] == "x" and "not valid JSON" in history[1]["content"]
    assert res["execution_trace"][0]["error"].startswith("Argomenti non validi")


def test_the_guardrails_still_apply_to_a_native_call(manager):
    """Un tool fuori dall'allowlist del passo e argomenti che non rispettano lo schema non arrivano al registry."""
    native = model({"tool_calls": [call("a", "stop_container", vmid=1)]},
                   {"tool_calls": [call("b", "get_container_status", vmid="abc")]}, {"content": "niente da fare"})

    res = loop(native=native, allowed_tools=["get_container_status"])

    manager.execute_tool.assert_not_called()
    history = native.call_args_list[2].kwargs["history"]
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ["a", "b"]
    assert [t["error"] for t in res["execution_trace"]] == ["Tool non consentito", res["execution_trace"][1]["error"]]
    assert res["execution_trace"][1]["error"].startswith("Validazione fallita")


def test_a_repeated_call_ends_the_loop_with_the_final_synthesis(manager):
    manager.execute_tool.return_value = {"containers": [101]}
    native = model({"tool_calls": [call("a", "list_containers")]}, {"tool_calls": [call("b", "list_containers")]})
    llm = MagicMock(return_value={"content": "Sintesi.", "reasoning_content": ""})

    res = loop(native=native, llm=llm)

    assert manager.execute_tool.call_count == 1
    assert res["final_response"] == "Sintesi."
    assert llm.call_args.kwargs["reasoning_phase"] == "Sintesi Risultati Finali"
    assert res["execution_trace"][-1]["duplicate_blocked"] is True


def test_max_tool_calls_still_bounds_the_steps_then_synthesizes(manager):
    manager.execute_tool.side_effect = lambda name, args, *a, **kw: {"vmid": args["vmid"]}
    # ask consente 5 chiamate: una diversa per passo, mai una risposta
    native = model(*[{"tool_calls": [call(f"c{i}", "get_container_status", vmid=i)]} for i in range(1, 8)])
    llm = MagicMock(return_value={"content": "Tutti attivi.", "reasoning_content": ""})

    res = loop(mode="ask", native=native, llm=llm)

    assert native.call_count == 5 and manager.execute_tool.call_count == 5
    assert res["final_response"] == "Tutti attivi."
    assert llm.call_args.kwargs["reasoning_phase"] == "Sintesi Risultati Finali"


def test_a_model_failure_in_the_native_step_ends_the_turn_with_the_error(manager):
    native = MagicMock(return_value={"content": "", "reasoning_content": "", "error": "timeout", "error_kind": "overloaded"})

    res = loop(native=native)

    assert res["llm_unavailable"] is True and res["error"] == "timeout"
    assert native.call_count == 1


def test_a_large_result_is_kept_for_the_answer_up_to_the_synthesis_limit(manager):
    manager.execute_tool.return_value = {"text": "x" * 20000}
    native = model({"tool_calls": [call("a", "web_search")]}, {"content": "ok"})

    res = loop(native=native)

    content = native.call_args_list[1].kwargs["history"][1]["content"]
    assert len(content) > 20000  # più dell'AGENT_OBSERVATION_LIMIT: lo legge chi scrive la risposta
    assert res["final_response"] == "ok"


# --- eventi -------------------------------------------------------------------------------------------------

def test_text_said_before_a_tool_call_is_reset_and_the_answer_streams_after(manager, session):
    manager.execute_tool.return_value = {"containers": []}
    steps = [{"content": "Controllo subito.", "tool_calls": [call("a", "list_containers")]}, {"content": "Nessun container."}]
    script = iter(steps)

    def streaming_native(*args, **kwargs):
        step = {"content": "", "reasoning_content": "", **next(script)}
        session.put({"type": "reasoning", "delta": "penso "})
        if step["content"]:
            session.put({"type": "content", "delta": step["content"]})
        return step

    sub, _ = session.attach(always=True)
    res = loop(native=streaming_native)

    events = [e["type"] for e in drain(sub) if e["type"] in ("content", "content_reset", "step")]
    assert events == ["content", "content_reset", "step", "step", "content"]
    assert res["final_response"] == "Nessun container."
    assert session.partial_content == "Nessun container."


def test_a_pseudo_tool_call_in_the_text_resets_the_content_and_retries_once(manager, session):
    manager.execute_tool.return_value = [{"vmid": 101}]
    script = iter([{"content": '{"tool": "list_containers", "arguments": {}}'}, {"content": "Il container è il 101."}])

    def streaming_native(*args, **kwargs):
        step = {"content": "", "reasoning_content": "", **next(script)}
        session.put({"type": "content", "delta": step["content"]})
        return step

    native = MagicMock(side_effect=streaming_native)
    sub, _ = session.attach(always=True)
    res = loop(native=native)

    assert [e["type"] for e in drain(sub) if e["type"] in ("content", "content_reset")] == ["content", "content_reset", "content"]
    assert res["final_response"] == "Il container è il 101."
    history = native.call_args_list[1].kwargs["history"]
    assert history[0]["role"] == "assistant" and history[1]["role"] == "user"
    assert "function calling mechanism" in history[1]["content"]


def test_a_second_pseudo_call_is_not_retried(manager, session):
    native = model({"content": "```docker_ps```"}, {"content": "```docker_ps```"})

    res = loop(native=native)

    assert native.call_count == 2
    assert res["final_response"].startswith("The model processed the information") or res["final_response"].startswith("Il modello")


# --- ripiego sulla selezione strutturata -----------------------------------------------------------------

def test_a_provider_that_rejects_tools_makes_the_turn_use_the_structured_selection(manager):
    manager.execute_tool.return_value = {"containers": [101]}
    native = MagicMock(return_value={"content": "", "reasoning_content": "", "tools_unsupported": True})
    select = MagicMock(side_effect=[ToolSelection(tool_needed=True, tool_name="list_containers"), ToolSelection(tool_needed=False)])
    llm = MagicMock(return_value={"content": "C'è il 101.", "reasoning_content": ""})

    res = loop(native=native, select=select, llm=llm)

    assert native.call_count == 1  # il resto del turno non ritenta
    assert select.call_count == 2
    assert llm.call_args.kwargs["reasoning_phase"] == "Sintesi Risultati Tool"
    assert res["final_response"] == "C'è il 101."


# --- sospensione e ripresa ---------------------------------------------------------------------------------

def _pending():
    req = approvals.create_approval_request("stop_container", {"vmid": 101}, thread_id="t-1", mode="act", risk_reason="mutazione")
    return approvals.approval_response(req, "Confermi?")


def _suspended(manager):
    pending = _pending()
    manager.execute_tool.side_effect = [[{"vmid": 101}], pending]
    native = model({"reasoning_content": "guardo", "tool_calls": [call("c1", "list_containers")]},
                   {"reasoning_content": "fermo", "tool_calls": [call("c2", "stop_container", vmid=101), call("c3", "web_search", query="x")]})
    res = run_agent_loop("ferma il 101", "act", call_llm_fn=MagicMock(), call_llm_structured_fn=MagicMock(),
                         call_llm_native_fn=native, interleaved=True, thread_id="t-1", meta={"model": "m", **SAME_LEVEL})
    assert res["approval_required"] and res["request_id"] == pending["request_id"]
    manager.execute_tool.side_effect = None
    return res["request_id"], turn_checkpoints.load(res["request_id"])


def _restore(checkpoint, native, select=None):
    state = json.loads(json.dumps(checkpoint["state"]))  # passa da JSON come dal database
    return AgentLoop.restore(state, MagicMock(return_value={"content": "sintesi"}), select or MagicMock(), native)


def test_the_checkpoint_holds_the_native_messages_up_to_the_pending_call(sandbox, manager):
    _, checkpoint = _suspended(manager)

    messages = checkpoint["state"]["progress"]["turn_messages"]
    assert checkpoint["state"]["progress"]["native"] is True
    assert [(m["role"], m.get("tool_call_id")) for m in messages] == [
        ("assistant", None), ("tool", "c1"), ("assistant", None), ("tool", "c3")]  # c3 rimandata, c2 aspetta l'utente
    assert [c["id"] for c in messages[2]["tool_calls"]] == ["c2", "c3"] and messages[2]["reasoning_content"] == "fermo"
    assert checkpoint["state"]["pending"]["call_id"] == "c2"


def test_an_approved_call_answers_the_pending_tool_call_and_the_model_continues(sandbox, manager):
    request_id, checkpoint = _suspended(manager)
    manager.execute_tool.reset_mock()
    manager.execute_tool.return_value = {"status": "stopped"}
    native = model({"content": "Fermato il 101."})

    res = _restore(checkpoint, native).resume(request_id, approved=True)

    first = manager.execute_tool.call_args_list[0]
    assert first.args[0] == "stop_container" and first.kwargs["approved_request"].request_id == request_id
    history = native.call_args.kwargs["history"]
    assert [(m["role"], m.get("tool_call_id")) for m in history] == [
        ("assistant", None), ("tool", "c1"), ("assistant", None), ("tool", "c3"), ("tool", "c2")]
    assert "stopped" in history[-1]["content"]
    assert res["final_response"] == "Fermato il 101."
    assert [t["tool_name"] for t in res["execution_trace"]] == ["list_containers", "stop_container"]


def test_a_denial_answers_the_pending_tool_call_with_the_refusal(sandbox, manager):
    request_id, checkpoint = _suspended(manager)
    manager.execute_tool.reset_mock()
    native = model({"content": "Il 101 resta acceso."})

    res = _restore(checkpoint, native).resume(request_id, approved=False)

    manager.execute_tool.assert_not_called()
    last = native.call_args.kwargs["history"][-1]
    assert last["role"] == "tool" and last["tool_call_id"] == "c2" and "DENIED" in last["content"]
    assert res["final_response"] == "Il 101 resta acceso."


def test_a_checkpoint_resumed_without_the_native_call_continues_with_the_text_history(sandbox, manager):
    request_id, checkpoint = _suspended(manager)
    manager.execute_tool.return_value = {"status": "stopped"}
    select = MagicMock(return_value=ToolSelection(tool_needed=False))
    restored = _restore(checkpoint, None, select)

    assert restored.native is False and restored.turn_messages == []
    res = restored.resume(request_id, approved=True)

    assert select.call_count == 1 and "stopped" in select.call_args.kwargs["prompt"]
    assert res["final_response"] == "sintesi"


# --- dal provider alla risposta -----------------------------------------------------------------------------

def _fake_local(handler, monkeypatch):
    """Un server OpenAI-compatible finto dietro un provider vero (il nome è quello del provider di ripiego: nessun
    dirottamento per etichetta o tetto)."""
    requests = []
    real_client = httpx.Client

    def handle(request):
        requests.append(json.loads(request.content))
        return handler(requests[-1])

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    return requests, OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name(), llama_cpp=False)


def _sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _delta(**fields):
    return {"choices": [{"delta": fields}]}


def test_a_turn_through_the_provider_is_one_streamed_call_that_executes_the_tool(manager, session, monkeypatch):
    manager.execute_tool.return_value = {"containers": [101]}
    answers = iter([
        _sse(_delta(reasoning_content="cerco"), _delta(tool_calls=[{"index": 0, "id": "t1", "function": {"name": "list_containers", "arguments": ""}}]),
             _delta(tool_calls=[{"index": 0, "function": {"arguments": "{}"}}])),
        _sse(_delta(content="Il container "), _delta(content="101.")),
    ])
    requests, provider = _fake_local(lambda body: next(answers), monkeypatch)
    sub, _ = session.attach(always=True)

    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        res = run_agent_loop("elenca", "ask", **agent_loop_llm_fns("model-a", None))

    assert len(requests) == 2 and all("response_format" not in r and r["tool_choice"] == "auto" for r in requests)
    assert [m["role"] for m in requests[1]["messages"]] == ["system", "user", "assistant", "tool"]
    assert requests[1]["messages"][3]["tool_call_id"] == "t1"
    assert res["final_response"] == "Il container 101."
    events = drain(sub)
    assert [e["delta"] for e in events if e["type"] == "content"] == ["Il container ", "101."]


def test_a_tools_rejection_falls_back_to_the_structured_selection_and_is_remembered(manager, session, monkeypatch):
    rejection = {"error": {"message": "x", "type": "invalid_request_error", "param": "tools", "code": "unsupported_parameter"}}

    def handler(body):
        if "tools" in body:
            return httpx.Response(400, json=rejection)
        if "response_format" in body:
            return _sse(_delta(content='{"tool_needed": false}'))
        return _sse(_delta(content="Risposta."))

    requests, provider = _fake_local(handler, monkeypatch)
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        first = run_agent_loop("spiegami", "ask", **agent_loop_llm_fns("model-a", None))
        second = run_agent_loop("spiegami ancora", "ask", **agent_loop_llm_fns("model-a", None))

    kinds = ["tools" if "tools" in r else "schema" if "response_format" in r else "answer" for r in requests]
    assert kinds == ["tools", "schema", "answer", "schema", "answer"]  # alla seconda volta nessun tentativo con `tools`
    assert first["final_response"] == second["final_response"] == "Risposta."


# --- una risposta vuota --------------------------------------------------------------------------------------

def test_a_step_that_writes_nothing_is_asked_again_once_with_the_same_context(manager):
    manager.execute_tool.return_value = [{"vmid": 101}]
    native = model({"tool_calls": [call("c1", "list_containers")]}, {}, {"content": "C'è il 101."})

    res = loop(native=native)

    assert res["final_response"] == "C'è il 101."
    assert native.call_count == 3 and native.call_args_list[1].kwargs["history"] == native.call_args_list[2].kwargs["history"]
    manager.execute_tool.assert_called_once()


def test_a_second_empty_answer_is_said_in_words(manager):
    native = model({}, {"content": "  "})
    assert loop(native=native)["final_response"] == EMPTY_ANSWER
    assert native.call_count == 2


def test_an_empty_answer_after_a_stop_is_not_asked_again(manager, session):
    def stopped_while_writing(*args, **kwargs):
        session.stop()
        return {"content": "", "reasoning_content": ""}
    native = MagicMock(side_effect=stopped_while_writing)
    loop(native=native)
    assert native.call_count == 1


def test_the_synthesis_call_is_asked_again_once_too(manager):
    llm = MagicMock(side_effect=[{"content": "", "reasoning_content": ""}, {"content": "Eccola."}])
    res = loop(select=MagicMock(return_value=ToolSelection(tool_needed=False)), llm=llm)
    assert res["final_response"] == "Eccola." and llm.call_count == 2
