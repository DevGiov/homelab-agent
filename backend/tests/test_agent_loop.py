"""Percorsi dell'agent loop con registry e LLM finti: approvazione, chiamate parallele, validazione, sintesi."""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.agent.agent_loop import EMPTY_ANSWER, run_agent_loop
from app.agent.llm_calls import call_llm_structured
from app.agent.tool_schemas import ToolSelection
from app.core.config import settings
from app.llm.providers import LLMUnavailableError
from app.security.flows import PUBLIC_TAG

TOOLS = [
    {"name": "list_containers", "description": "", "parameters": {"type": "object", "properties": {}}},
    {"name": "get_container_status", "description": "",
     "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}, "required": ["vmid"]}},
    {"name": "stop_container", "description": "",
     "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}, "required": ["vmid"]}},
]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def _llm(content="sintesi finale"):
    return MagicMock(return_value={"content": content, "reasoning_content": ""})


def _selections(*items):
    return MagicMock(side_effect=list(items))


def _done():
    """La selezione che non chiede altri tool: la risposta la scrive la chiamata in streaming (`call_llm_fn`)."""
    return ToolSelection(tool_needed=False)


def test_approval_required_stops_the_turn(manager):
    manager.execute_tool.return_value = {
        "approval_required": True, "request_id": "req_1", "message": "Confermi lo stop?",
        "command_preview": "stop 101", "command_prefix": None, "risk_reason": "mutazione",
    }
    select = _selections(ToolSelection(tool_needed=True, tool_name="stop_container", arguments={"vmid": 101}, reasoning="fermo il CT"))

    res = run_agent_loop("ferma il CT 101", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    assert res["approval_required"] and res["request_id"] == "req_1"
    assert res["final_response"] == "Confermi lo stop?"
    assert res["execution_trace"][-1]["approval_required"] is True
    assert select.call_count == 1


def test_parallel_read_only_calls_then_synthesis(manager):
    manager.execute_tools_parallel.return_value = [{"containers": [101]}, {"status": "running"}]
    parallel = [{"tool_name": "list_containers", "arguments": {}},
                {"tool_name": "get_container_status", "arguments": {"vmid": 101}}]
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers", parallel_calls=parallel),
                         ToolSelection(tool_needed=False))
    llm = _llm("Il CT 101 è in esecuzione.")

    res = run_agent_loop("stato dei container", "act", call_llm_fn=llm, call_llm_structured_fn=select)

    assert [t["parallel_index"] for t in res["execution_trace"]] == [0, 1]
    manager.execute_tool.assert_not_called()
    assert res["final_response"] == "Il CT 101 è in esecuzione."
    assert "Sintesi Risultati Tool" == llm.call_args.kwargs["reasoning_phase"]


def test_invalid_arguments_are_reported_to_the_model(manager):
    select = _selections(ToolSelection(tool_needed=True, tool_name="get_container_status", arguments={"vmid": "abc"}), _done())

    res = run_agent_loop("stato del CT", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    manager.execute_tool.assert_not_called()
    assert res["execution_trace"][0]["error"].startswith("Validazione fallita")
    assert "fallita la validazione" in select.call_args.kwargs["prompt"]
    assert res["final_response"] == "sintesi finale"


def test_read_only_results_are_cached_within_the_turn(manager):
    manager.execute_tool.return_value = {"containers": [101]}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"), _done())

    res = run_agent_loop("elenca i container", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    assert manager.execute_tool.call_count == 1
    assert res["execution_trace"][0]["cached"] is False


def test_the_log_says_which_tool_and_how_much_not_what_it_answered(manager, caplog):
    manager.execute_tool.return_value = {"evento": "visita dal dottor Finto"}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"), _done())
    with caplog.at_level("DEBUG"):
        run_agent_loop("che impegni ho", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)
    assert "Risultato tool 'list_containers'" in caplog.text and "dottor Finto" not in caplog.text


def test_step_limit_ends_with_final_synthesis(manager):
    manager.execute_tool.side_effect = lambda name, args, *a, **kw: {"vmid": args["vmid"], "status": "running"}
    # ask consente 5 chiamate: una diversa per passo, mai una risposta finale
    select = MagicMock(side_effect=[ToolSelection(tool_needed=True, tool_name="get_container_status", arguments={"vmid": i})
                                    for i in range(1, 6)])
    llm = _llm("Tutti i container sono attivi.")

    res = run_agent_loop("controlla i container", "ask", call_llm_fn=llm, call_llm_structured_fn=select)

    assert manager.execute_tool.call_count == 5
    assert res["final_response"] == "Tutti i container sono attivi."
    assert llm.call_args.kwargs["reasoning_phase"] == "Sintesi Risultati Finali"


def test_without_structured_llm_answers_directly(manager):
    llm = _llm("risposta diretta")

    res = run_agent_loop("riassumi", "act", call_llm_fn=llm, call_llm_structured_fn=None)

    assert res["final_response"] == "risposta diretta"
    assert llm.call_args.kwargs["reasoning_phase"] == "Elaborazione Risposta Finale"
    manager.execute_tool.assert_not_called()


def test_chat_mode_never_selects_tools(manager):
    select = MagicMock()

    res = run_agent_loop("ciao", "chat", call_llm_fn=_llm("Ciao!"), call_llm_structured_fn=select)

    assert res["final_response"] == "Ciao!"
    select.assert_not_called()


_GPU_SENTENCE = "L'immagine non è entrata nella memoria della GPU e il modello è stato chiuso."


@pytest.mark.parametrize("mode, structured", [("chat", MagicMock()), ("act", None)])
def test_a_gpu_memory_failure_on_a_direct_answer_says_so(manager, mode, structured):
    # chat non ha tool; act senza LLM strutturato risponde in una sola chiamata
    llm = MagicMock(return_value={"content": "", "reasoning_content": "", "error": "gpu-memory"})

    res = run_agent_loop("descrivi la foto", mode, call_llm_fn=llm, call_llm_structured_fn=structured)

    assert res["final_response"] == _GPU_SENTENCE


def test_another_failure_on_a_direct_answer_keeps_the_generic_sentence(manager):
    llm = MagicMock(return_value={"content": "", "reasoning_content": "", "error": "HTTP 503"})

    res = run_agent_loop("ciao", "chat", call_llm_fn=llm, call_llm_structured_fn=None)

    assert res["final_response"].startswith("Il modello non ha completato la richiesta (HTTP 503)")


def test_null_arguments_mean_no_arguments():
    # LFM2.5 scrive `"arguments": null` per i tool senza parametri: prima la selezione veniva scartata
    selection = ToolSelection.model_validate({"tool_needed": True, "tool_name": "list_containers", "arguments": None, "reasoning": None})
    assert selection.arguments == {} and selection.reasoning == ""


def test_selection_system_prompt_is_stable_and_history_comes_last(manager):
    # Prefisso identico tra i passi: llama.cpp riusa la parte già elaborata
    manager.execute_tool.return_value = {"containers": [101]}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"), _done())

    run_agent_loop("elenca i container", "act", memory_context="ricordo X", call_llm_fn=_llm(), call_llm_structured_fn=select)

    first, second = (c.kwargs for c in select.call_args_list)
    assert first["system_prompt"] == second["system_prompt"]
    assert "ricordo X" not in first["system_prompt"] and "Date and Time" not in first["system_prompt"]
    assert second["prompt"].startswith(first["prompt"].rsplit("\n", 1)[0])
    assert second["prompt"].rstrip().endswith('{"containers": [101]}')


def test_long_results_are_shortened_for_selection_but_complete_for_synthesis(manager, monkeypatch):
    monkeypatch.setattr(settings, "agent_observation_limit", 500)
    manager.execute_tool.return_value = {"containers": list(range(500))}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"), _done())
    llm = _llm("Sintesi sui dati completi.")

    res = run_agent_loop("elenca i container", "act", call_llm_fn=llm, call_llm_structured_fn=select)

    assert "result truncated to 500" in select.call_args.kwargs["prompt"]
    assert "499" not in select.call_args.kwargs["prompt"]
    # La selezione vede dati troncati e non scrive la risposta: la sintesi parte dai risultati interi
    assert res["final_response"] == "Sintesi sui dati completi."
    assert "499" in llm.call_args.args[0]
    # Niente catalogo né specifica automazioni nella sintesi: LFM2.5 rispondeva con una tool call
    synthesis_system = llm.call_args.kwargs["system_prompt"]
    assert "no tools are available" in synthesis_system and "Catalog" not in synthesis_system


def test_unavailable_model_ends_the_turn_without_more_requests(manager):
    select = MagicMock(side_effect=LLMUnavailableError("timeout"))
    llm = _llm()

    res = run_agent_loop("elenca i container", "act", call_llm_fn=llm, call_llm_structured_fn=select)

    assert res["final_response"] == "Il modello non ha completato la richiesta (timeout). Riprova tra poco."
    assert res["error"] == "timeout"
    assert select.call_count == 1
    llm.assert_not_called()


def test_gpu_memory_failure_says_the_image_closed_the_model(manager):
    select = MagicMock(side_effect=LLMUnavailableError("gpu-memory"))

    res = run_agent_loop("descrivi la foto", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    assert res["final_response"] == "L'immagine non è entrata nella memoria della GPU e il modello è stato chiuso."
    assert "più leggero" not in res["final_response"]
    assert res["llm_unavailable"] is True


def _vision_loop(monkeypatch, image, native_supported):
    seen = []

    def fake_call_llm(prompt, system_prompt=None, **kwargs):
        seen.append((kwargs.get("role"), kwargs.get("images")))
        if kwargs.get("tools"):
            if not native_supported:
                return {"content": "", "reasoning_content": "", "tools_unsupported": True}
            return {"content": "un quadrato rosso", "reasoning_content": ""}
        if kwargs.get("role") == "select_tool":
            return {"content": '{"tool_needed": false}', "reasoning_content": ""}
        return {"content": "un quadrato rosso", "reasoning_content": ""}

    provider = MagicMock()
    provider.effective_model.return_value = "Vision-Test"
    monkeypatch.setattr("app.agent.llm_calls.call_llm", fake_call_llm)
    monkeypatch.setattr("app.agent.llm_calls.get_provider", lambda: provider)
    from app.agent.llm_calls import agent_loop_llm_fns

    res = run_agent_loop("descrivi", "act", images=[image], **agent_loop_llm_fns("Vision-Test", [image]))
    return seen, res


def test_the_native_call_that_chooses_and_answers_carries_the_image(manager, monkeypatch):
    image = "data:image/png;base64,iVBORw0KGgo="

    seen, res = _vision_loop(monkeypatch, image, native_supported=True)

    assert seen == [("answer", [image])]  # una chiamata sola, e vede l'immagine
    assert res["final_response"] == "un quadrato rosso"


def test_tool_selection_omits_the_image_and_the_answer_keeps_it(manager, monkeypatch):
    """Nel ripiego strutturato la selezione sa solo che c'è un allegato; i pixel restano sulla risposta."""
    image = "data:image/png;base64,iVBORw0KGgo="

    seen, res = _vision_loop(monkeypatch, image, native_supported=False)

    assert seen == [("answer", [image]), ("select_tool", []), ("answer", [image])]  # il primo è il tentativo nativo
    assert res["final_response"] == "un quadrato rosso"


def test_structured_call_does_not_retry_a_failed_request():
    provider = MagicMock()
    provider.chat.return_value = {"content": "", "reasoning_content": "", "metrics": {}, "error": "timeout"}
    with patch("app.agent.llm_calls.get_provider", return_value=provider), pytest.raises(LLMUnavailableError):
        call_llm_structured("prompt", "sys", ToolSelection, max_retries=3, tag=PUBLIC_TAG, role="answer")
    assert provider.chat.call_count == 1


def test_structured_call_constrains_output_to_the_full_schema():
    provider = MagicMock()
    provider.chat.return_value = {"content": '{"tool_needed": false}', "reasoning_content": ""}
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        call_llm_structured("prompt", "sys", ToolSelection, tag=PUBLIC_TAG, role="answer")
    schema = provider.chat.call_args.kwargs["json_schema"]
    assert "raw_thinking" not in schema["properties"]
    assert {"type": "null"} in schema["properties"]["arguments"]["anyOf"]
    assert schema["required"] == list(schema["properties"])


def test_structured_call_reads_only_the_first_json_object():
    # LFM2.5 senza grammatica chiudeva il JSON e continuava a scrivere fino a max_tokens
    provider = MagicMock()
    provider.chat.return_value = {"content": '{"tool_needed": true, "tool_name": "list_containers"}\n{"tool_needed": false}', "reasoning_content": ""}
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        selection = call_llm_structured("prompt", "sys", ToolSelection, max_retries=1, tag=PUBLIC_TAG, role="answer")
    assert selection.tool_name == "list_containers"


def test_mcp_json_text_is_compacted_for_the_prompt(manager):
    containers = json.dumps([{"vmid": 101, "status": "stopped"}], indent=2)
    manager.execute_tool.return_value = {"content": containers}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"), _done())

    res = run_agent_loop("elenca i container", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    assert select.call_args.kwargs["prompt"].rstrip().endswith('[{"vmid": 101, "status": "stopped"}]')
    assert res["execution_trace"][0]["result"] == {"content": containers}


@pytest.mark.parametrize("text, pseudo", [
    ("```docker_ps ```", True),
    ('```json [ { "tool": "zfs_list_snapshots", "arguments": { "dataset": "gitea" } } ]```', True),
    ('{"tool_name": "list_containers", "arguments": {}}', True),
    ('```json [ { "tool": "zfs_list', True),  # troncato dal limite di token
    ("```list_containers()```", True),
    ("Ci sono due container attivi: 100 e 101.", False),
    ("Usa questo comando:\n```bash\napt update\n```", False),
    ("```bash\napt update && apt full-upgrade\n```", False),
    ('{"status": "ok"}', False),
    ("", False),
])
def test_pseudo_tool_calls_are_told_apart_from_answers(text, pseudo):
    from app.agent.agent_loop import is_pseudo_tool_call

    assert is_pseudo_tool_call(text) is pseudo


def test_tool_calls_written_as_the_answer_are_reset_and_get_one_more_step(manager):
    manager.execute_tool.return_value = [{"vmid": 101}]
    select = _selections(_done(), ToolSelection(tool_needed=True, tool_name="list_containers", arguments={}), _done())
    llm = MagicMock(side_effect=[{"content": "```docker_ps ```", "reasoning_content": ""},
                                 {"content": "C'è un solo container, il 101.", "reasoning_content": ""}])
    events = []
    with patch("app.agent.step_events.current_session_var") as var:
        var.get.return_value.put = events.append
        res = run_agent_loop("quali container ci sono?", "act", call_llm_fn=llm, call_llm_structured_fn=select)

    assert res["final_response"] == "C'è un solo container, il 101."
    assert {"type": "content_reset"} in events
    assert "the answer was rejected" in select.call_args_list[1].kwargs["prompt"]
    manager.execute_tool.assert_called_once()


def test_repeated_pseudo_tool_calls_are_never_shown_to_the_user(manager):
    select = _selections(_done(), _done())
    llm = MagicMock(side_effect=[{"content": "```docker_ps ```", "reasoning_content": ""},
                                 {"content": '{"tool": "docker_ps", "arguments": {}}', "reasoning_content": ""}])

    res = run_agent_loop("quali container ci sono?", "act", call_llm_fn=llm, call_llm_structured_fn=select)

    assert "docker_ps" not in res["final_response"]
    assert res["final_response"] == EMPTY_ANSWER
    assert select.call_count == 2


def test_selection_schema_has_no_final_answer():
    # La risposta non è un campo della selezione: con uno schema JSON il motore locale non trasmette nulla
    assert "final_answer" not in ToolSelection.model_json_schema()["properties"]


def test_answer_without_tool_streams_from_a_separate_call_with_the_catalog(manager):
    select = _selections(_done())
    llm = _llm("Hai tre tool: list_containers, get_container_status e stop_container.")

    res = run_agent_loop("quali tool hai?", "ask", call_llm_fn=llm, call_llm_structured_fn=select)

    assert res["final_response"].startswith("Hai tre tool")
    assert llm.call_count == 1 and select.call_count == 1
    # Una domanda sul catalogo la risolve il modello: il catalogo è nel prompt della risposta, nessuna scorciatoia
    assert "list_containers" in llm.call_args.kwargs["system_prompt"]
    assert llm.call_args.kwargs["role"] == "answer"


def test_a_two_tool_request_with_a_list_in_the_text_goes_through_the_loop(manager):
    # ISS-59: "tool" + "elenco" non devono più rispondere col catalogo
    manager.execute_tool.return_value = {"events": []}
    select = _selections(ToolSelection(tool_needed=True, tool_name="list_containers"),
                         ToolSelection(tool_needed=True, tool_name="get_container_status", arguments={"vmid": 101}), _done())

    res = run_agent_loop("Fai esattamente due chiamate di tool separate: list_containers e get_container_status. "
                         "Poi rispondi con un elenco.", "ask", call_llm_fn=_llm("Fatto, due chiamate."), call_llm_structured_fn=select)

    assert manager.execute_tool.call_count == 2
    assert res["final_response"] == "Fatto, due chiamate."
    assert "Ho accesso a" not in res["final_response"]


@pytest.mark.parametrize("kind, expected, forbidden", [
    ("model_unavailable", "non è abilitato sull'account", "più leggero"),
    ("parameter_rejected", "ha rifiutato un parametro", "più leggero"),
    ("overloaded", "Riprova tra poco", "più leggero"),
    (None, "Riprova tra poco", "più leggero"),
])
def test_llm_failure_message_depends_on_the_error_kind(manager, kind, expected, forbidden):
    failed = {"content": "", "reasoning_content": "", "metrics": {}, "error": "HTTP 403", "error_kind": kind}
    select = _selections(_done())

    res = run_agent_loop("ciao", "ask", call_llm_fn=MagicMock(return_value=failed), call_llm_structured_fn=select)

    assert expected in res["final_response"] and forbidden not in res["final_response"]
    assert res["error"] == "HTTP 403" and res["llm_unavailable"] is True


def test_selection_failure_keeps_the_error_kind(manager):
    provider = MagicMock()
    provider.effective_model.return_value = "Test-Model"
    provider.reasoning_controls = False
    provider.chat.return_value = {"content": "", "reasoning_content": "", "metrics": {}, "error": "HTTP 403",
                                  "error_kind": "model_unavailable"}
    with patch("app.agent.llm_calls.get_provider", return_value=provider):
        from app.agent.llm_calls import agent_loop_llm_fns
        fns = agent_loop_llm_fns(None, None)
        res = run_agent_loop("ciao", "ask", **fns)

    assert "non è abilitato sull'account" in res["final_response"]


HTTP_GET = {"name": "http_get", "description": "",
            "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}


def test_network_tools_never_run_in_parallel(manager):
    """http_get può chiedere un'approvazione durante l'esecuzione: in parallelo il turno non si sospenderebbe."""
    manager.get_tools_for_mode.return_value = TOOLS + [HTTP_GET]
    manager.execute_tool.return_value = {"status": 200, "content": "ok"}
    parallel = [{"tool_name": "http_get", "arguments": {"url": "https://a.example.org/"}},
                {"tool_name": "http_get", "arguments": {"url": "https://b.example.org/"}}]
    select = _selections(
        ToolSelection(tool_needed=True, tool_name="http_get", arguments={"url": "https://a.example.org/"}, parallel_calls=parallel),
        _done())

    run_agent_loop("scarica due pagine", "act", call_llm_fn=_llm(), call_llm_structured_fn=select)

    manager.execute_tools_parallel.assert_not_called()
    assert manager.execute_tool.call_count == 1


@pytest.mark.parametrize("outcome", [
    {"approval_required": True, "request_id": "req_net"},
    {"error": "bloccato dal guardrail", "blocked_by_guardrail": True},
    {"error": "host interno", "blocked": True},
])
def test_pending_or_blocked_results_are_not_cached(manager, outcome):
    from app.agent.agent_loop import AgentLoop

    manager.get_tools_for_mode.return_value = TOOLS + [HTTP_GET]
    manager.execute_tool.return_value = outcome
    loop = AgentLoop("scarica", "act", None, _llm(), _selections(), None, None, None, "normal")

    res, cached = loop._execute(1, "http_get", {"url": "https://a.example.org/"}, loop.tag)

    assert res == outcome and cached is False
    assert loop.call_cache == {}


def test_a_refused_argument_is_told_to_the_model_not_to_the_log(caplog):
    from app.agent.tool_schemas import validate_tool_args

    with caplog.at_level("DEBUG"):
        told = validate_tool_args("get_container_status", {"vmid": "via dei Finti 3"}, TOOLS)
    assert "via dei Finti 3" in told and "via dei Finti" not in caplog.text and "get_container_status" in caplog.text
