"""La risposta senza tool arriva da una chiamata in streaming, non dalla selezione (ISS-47, ISS-59) e un errore del
modello arriva come errore nel risultato del loop (punto 8)."""
from unittest.mock import MagicMock, patch

import pytest

from app.agent.agent_loop import run_agent_loop
from app.agent.llm_calls import agent_loop_llm_fns, stream_queue
from app.agent.nodes import ask as ask_node
from app.agent.nodes.respond import respond_node
from app.agent.stream_session import StreamSession, current_session_var
from app.agent.tool_schemas import ToolSelection
from app.api import agent_runner

TOOLS = [{"name": "list_containers", "description": "", "parameters": {"type": "object", "properties": {}}}]


@pytest.fixture
def session():
    sess = StreamSession("t-w1")
    stream_token = stream_queue.set(sess)
    session_token = current_session_var.set(sess)
    yield sess
    stream_queue.reset(stream_token)
    current_session_var.reset(session_token)


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def _drain(sub) -> list:
    events = []
    while not sub.empty():
        events.append(sub.get_nowait())
    return events



def _streaming_provider(session, seen_while_generating, *, native: bool):
    provider = MagicMock()
    provider.effective_model.return_value = "Test-Model"
    provider.reasoning_controls = False

    def chat(messages, **kwargs):
        callback = kwargs["stream_callback"]
        if kwargs.get("tools") and not native:
            # Un provider che rifiuta `tools`: il loop ripiega sulla selezione strutturata
            return {"content": "", "reasoning_content": "", "error": "x", "tools_unsupported": True}
        if kwargs.get("json_schema"):
            # Come Strata con uno schema JSON: niente pezzi, solo il risultato a fine chiamata
            return {"content": '{"tool_needed": false}', "reasoning_content": ""}
        callback({"type": "reasoning", "delta": "Penso alla risposta. "})
        callback({"type": "content", "delta": "Ecco "})
        seen_while_generating.append(session.partial_content)
        callback({"type": "content", "delta": "la risposta."})
        return {"content": "Ecco la risposta.", "reasoning_content": "Penso alla risposta. "}

    provider.chat.side_effect = chat
    return provider


def test_ask_answers_with_one_streamed_call_whose_pieces_arrive_while_it_runs(session, manager):
    """Con il tool calling nativo la risposta senza tool è l'unica chiamata del turno: i pezzi arrivano mentre il modello
    scrive (al secondo, il primo è già nella sessione), senza selezione strutturata e senza seconda chiamata."""
    seen_while_generating = []
    provider = _streaming_provider(session, seen_while_generating, native=True)
    sub, _ = session.attach(always=True)
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        res = run_agent_loop("spiegami il DNS", "ask", **agent_loop_llm_fns(None, None, None))

    assert seen_while_generating == ["Ecco "]
    assert res["final_response"] == "Ecco la risposta."
    events = _drain(sub)
    assert [e["delta"] for e in events if e["type"] == "content"] == ["Ecco ", "la risposta."]  # i pezzi del modello
    assert provider.chat.call_count == 1
    call = provider.chat.call_args
    assert [t["function"]["name"] for t in call.kwargs["tools"]] == ["list_containers"]
    assert "json_schema" not in call.kwargs or not call.kwargs["json_schema"]


def test_ask_streams_content_before_the_answer_call_ends_with_the_structured_fallback(session, manager):
    """Il ripiego (il provider rifiuta `tools`): il modello finto della selezione risponde col JSON (senza trasmettere);
    quello della risposta trasmette due pezzi. Niente replay a parole alla fine."""
    seen_while_generating = []
    provider = _streaming_provider(session, seen_while_generating, native=False)
    sub, _ = session.attach(always=True)
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        res = run_agent_loop("spiegami il DNS", "ask", **agent_loop_llm_fns(None, None, None))

    assert seen_while_generating == ["Ecco "]
    assert res["final_response"] == "Ecco la risposta."
    deltas = [e["delta"] for e in _drain(sub) if e["type"] == "content"]
    assert deltas == ["Ecco ", "la risposta."]  # i pezzi del modello, non una riproduzione parola per parola
    # La selezione non scrive la risposta: il suo schema non ha il campo
    selection_call = next(c for c in provider.chat.call_args_list if c.kwargs.get("json_schema"))
    assert "final_answer" not in selection_call.kwargs["json_schema"]["properties"]


def test_a_pseudo_tool_call_in_the_streamed_text_resets_the_content(session, manager):
    manager.execute_tool.return_value = [{"vmid": 101}]
    select = MagicMock(side_effect=[ToolSelection(tool_needed=False), ToolSelection(tool_needed=True, tool_name="list_containers"),
                                    ToolSelection(tool_needed=False)])
    llm = MagicMock(side_effect=[{"content": "```docker_ps ```", "reasoning_content": ""},
                                 {"content": "C'è il container 101.", "reasoning_content": ""}])
    # Il modello finto trasmette il testo prima di restituirlo, come un provider vero
    def streaming_llm(prompt, **kwargs):
        res = llm(prompt, **kwargs)
        session.put({"type": "content", "delta": res["content"]})
        return res

    sub, _ = session.attach(always=True)
    res = run_agent_loop("quali container ci sono?", "ask", call_llm_fn=streaming_llm, call_llm_structured_fn=select)

    types = [e["type"] for e in _drain(sub) if e["type"] in ("content", "content_reset")]
    assert types == ["content", "content_reset", "content"]
    assert res["final_response"] == "C'è il container 101."
    assert session.partial_content == "C'è il container 101."  # il testo scartato non resta nello snapshot


def test_the_catalog_question_is_left_to_the_model(manager):
    """ISS-59: una richiesta con «tool» ed «elenco» non riceve più il catalogo preconfezionato."""
    task = ("Fai esattamente due chiamate di tool separate: list_containers e list_containers. "
            "Poi rispondi con un elenco.")
    with patch.object(ask_node, "run_agent_loop", return_value={"final_response": "ok", "execution_trace": []}) as loop:
        res = ask_node.ask_graph_node({"task": task, "mode": "ask"})
    loop.assert_called_once()
    assert loop.call_args.kwargs["task"] == task and res["final_response"] == "ok"
    assert not hasattr(__import__("app.agent.agent_loop", fromlist=["x"]), "is_tools_discovery_query")


def test_the_nodes_carry_the_model_error_to_the_state():
    from app.agent.nodes import act as act_node

    failed = {"final_response": "frase", "execution_trace": [], "error": "timeout", "llm_unavailable": True}
    with patch.object(ask_node, "run_agent_loop", return_value=failed):
        assert ask_node.ask_graph_node({"task": "x", "mode": "ask"})["error"] == "timeout"
    with patch.object(act_node, "run_agent_loop", return_value=failed):
        assert act_node.act_graph_node({"task": "x", "mode": "act"})["error"] == "timeout"
    with patch.object(ask_node, "run_agent_loop", return_value={"final_response": "ok", "execution_trace": []}):
        assert ask_node.ask_graph_node({"task": "x", "mode": "ask"})["error"] is None


def test_a_model_failure_reaches_the_final_response_as_an_error(manager):
    failed = {"content": "", "reasoning_content": "", "error": "timeout"}
    res = run_agent_loop("ciao", "ask", call_llm_fn=MagicMock(return_value=failed),
                         call_llm_structured_fn=MagicMock(return_value=ToolSelection(tool_needed=False)))
    state = {"mode": "ask", "final_response": res["final_response"], "error": res["error"], "thread_id": "t", "tag": None}
    sess = StreamSession("t")

    response = agent_runner._chat_response(respond_node({**state, "task": "ciao"}) | {"mode": "ask"}, "t", "ask", "p", "m",
                                           "normal", sess)

    assert response.isError is True and response.error == "timeout"
    assert response.response.startswith("Il modello non ha completato la richiesta (timeout)")
    dumped = response.model_dump()
    assert dumped["isError"] is True and dumped["error"] == "timeout"


