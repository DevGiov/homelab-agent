"""Il livello di ragionamento di ogni fase (docs/reasoning/REASONING_EFFORT_DESIGN.md): modalità, difficoltà del router,
scelta dell'utente, correzioni del turno, risposta richiesta al livello giusto dopo i tool, chiamate di servizio."""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.agent import llm_calls
from app.agent.agent_loop import run_agent_loop
from app.agent.mode_router import ROUTER_MAX_TOKENS, ROUTER_MAX_TOKENS_WITH_REASONING, route_turn
from app.agent.turn_reasoning import TurnReasoning, large_results, service_level
from app.agent.turn_resume import turn_meta
from app.core.config import settings
from app.llm.providers import LLMUnavailableError
from app.security.flows import PUBLIC_TAG

TOOLS = [{"name": name, "description": f"{name} descrizione",
          "parameters": {"type": "object", "properties": {"vmid": {"type": "integer"}}}}
         for name in ("list_containers", "stop_container")]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def call(call_id, name, **arguments):
    return {"id": call_id, "name": name, "arguments": json.dumps(arguments)}


def model(*steps):
    return MagicMock(side_effect=[{"content": "", "reasoning_content": "", **step} for step in steps])


def run(native, mode="act", llm=None, **reasoning):
    llm = llm or MagicMock(return_value={"content": "Sintesi ragionata."})
    res = run_agent_loop("elenca i container", mode, call_llm_fn=llm, call_llm_structured_fn=MagicMock(),
                         call_llm_native_fn=native, meta={"reasoning": reasoning})
    return res, llm


# --- la tabella ---------------------------------------------------------------------------------------

# La sintesi in act parte da `medium`: la scelta dell'utente si somma alla difficoltà, entro `low` e `max` (3.4)
@pytest.mark.parametrize("choice, difficulty, expected", [
    ("low", "easy", "low"), ("low", "normal", "low"), ("low", "hard", "medium"),
    ("auto", "easy", "low"), ("auto", "normal", "medium"), ("auto", "hard", "high"),
    ("high", "easy", "medium"), ("high", "normal", "high"), ("high", "hard", "max"),
    ("max", "easy", "high"), ("max", "normal", "max"), ("max", "hard", "max"),
])
def test_the_user_choice_adds_to_the_difficulty_within_floor_and_ceiling(choice, difficulty, expected):
    assert TurnReasoning("act", difficulty, choice).answer() == expected


def test_bases_per_mode_with_an_undecided_difficulty():
    assert [TurnReasoning(m).answer() for m in ("chat", "ask", "act", "plan")] == ["low", "low", "medium", "medium"]
    assert [TurnReasoning(m).select() for m in ("ask", "act", "plan")] == ["low", "low", "medium"]
    assert TurnReasoning("plan").plan() == "high" and TurnReasoning("plan", "hard").plan() == "max"
    assert TurnReasoning("chat").select() == "off"  # in chat non c'è selezione
    assert TurnReasoning("act", "easy").vision() == "low"


def test_off_turns_every_phase_off():
    off = TurnReasoning("plan", "hard", "off")
    assert (off.answer(large=True), off.select(raised=True), off.plan(), off.vision()) == ("off",) * 4


def test_corrections_raise_by_one_level():
    turn = TurnReasoning("act")
    assert (turn.select(), turn.select(raised=True)) == ("low", "medium")
    assert (turn.answer(), turn.answer(large=True)) == ("medium", "high")
    assert large_results(4, 10) and large_results(1, 6000 * 4) and not large_results(3, 1000)


def test_invalid_inputs_mean_auto_and_no_decision():
    turn = TurnReasoning.from_dict({"mode": "ask", "difficulty": "difficile", "choice": 7})
    assert (turn.difficulty, turn.choice) == (None, "auto")
    state = {"mode": "act", "difficulty": "hard", "reasoning_effort": "low", "task": "x"}
    assert TurnReasoning.from_state(state).to_dict() == {"mode": "act", "difficulty": "hard", "choice": "low"}
    # Il turno porta gli ingressi nei metadati: la ripresa dopo un'approvazione ragiona allo stesso modo
    assert turn_meta(state)["reasoning"] == {"mode": "act", "difficulty": "hard", "choice": "low"}


# --- il loop ------------------------------------------------------------------------------------------

def test_after_tools_the_answer_is_asked_again_at_its_level_without_streaming_the_draft(manager):
    manager.execute_tool.return_value = {"containers": [101]}
    native = model({"tool_calls": [call("c1", "list_containers")]}, {"content": "bozza al livello della selezione"})

    res, llm = run(native)

    assert res["final_response"] == "Sintesi ragionata."
    first, second = (c.kwargs for c in native.call_args_list)
    assert (first["thinking"], first["stream_mode"]) == ("low", "all")  # nessun risultato ancora: si trasmette
    assert (second["thinking"], second["stream_mode"]) == ("low", "reasoning_only")
    assert first["draft_limit"] is None and second["draft_limit"]  # solo la bozza da buttare si interrompe
    assert llm.call_args.kwargs["thinking"] == "medium" and llm.call_args.kwargs["role"] == "answer"


def test_without_tools_or_with_equal_levels_the_step_answer_is_final(manager):
    native = model({"content": "Risposta diretta."})
    res, llm = run(native)  # act senza tool: nessun risultato da sintetizzare
    assert res["final_response"] == "Risposta diretta." and not llm.called

    manager.execute_tool.return_value = {"ok": True}
    native = model({"tool_calls": [call("c1", "list_containers")]}, {"content": "Risposta del passo."})
    res, llm = run(native, mode="ask")  # ask: risposta e selezione entrambe `low`
    assert res["final_response"] == "Risposta del passo." and not llm.called
    assert native.call_args.kwargs["stream_mode"] == "all"


def test_if_the_new_answer_fails_the_draft_stays(manager):
    manager.execute_tool.return_value = {"ok": True}
    native = model({"tool_calls": [call("c1", "list_containers")]}, {"content": "La bozza."})
    res, _ = run(native, llm=MagicMock(side_effect=LLMUnavailableError("server occupato")))
    assert res["final_response"] == "La bozza."


def test_an_interrupted_draft_is_never_shown_as_the_answer(manager):
    manager.execute_tool.return_value = {"ok": True}
    steps = ({"tool_calls": [call("c1", "list_containers")]}, {"content": "La bozza a me", "cut": True})
    res, _ = run(model(*steps))
    assert res["final_response"] == "Sintesi ragionata."

    res, _ = run(model(*steps), llm=MagicMock(side_effect=LLMUnavailableError("server occupato")))
    assert "bozza" not in res["final_response"] and res["llm_unavailable"] is True


def test_a_failed_step_raises_the_selection_once_for_the_rest_of_the_turn(manager):
    manager.execute_tool.side_effect = [{"error": "container inesistente"}, {"ok": True}]
    native = model({"tool_calls": [call("c1", "stop_container", vmid=999)]},
                   {"tool_calls": [call("c2", "list_containers")]},
                   {"content": "fatto"})

    run(native)

    assert [c.kwargs["thinking"] for c in native.call_args_list] == ["low", "medium", "medium"]


def test_large_results_raise_the_synthesis(manager):
    manager.execute_tool.return_value = {"rows": "x" * 30000}
    native = model({"tool_calls": [call("c1", "list_containers")]}, {"content": "bozza"})
    _, llm = run(native)
    assert llm.call_args.kwargs["thinking"] == "high"


def test_difficulty_and_choice_reach_the_loop(manager):
    native = model({"content": "ok"})
    run(native, difficulty="hard", choice="high")
    assert native.call_args.kwargs["thinking"] == "high"  # act: `low` + 1 (hard) + 1 (Alto)


# --- chiamate di servizio -----------------------------------------------------------------------------

def test_service_calls_stay_off_unless_configured():
    with patch.object(settings, "reasoning_service_levels", "auto_review=low, title=bogus, answer=high, route = medium"):
        assert service_level("auto_review") == "low"
        assert service_level("route") == "medium"
        assert service_level("title") == "off"  # livello non valido
        assert service_level("answer") == "off"  # non è una chiamata di servizio
    assert service_level("auto_review") == "off"


def test_call_llm_gives_a_service_call_its_configured_level():
    provider = MagicMock()
    provider.effective_model.return_value = "Strata-Qwen4-35B-A3B-Compact"
    provider.chat.return_value = {"content": "ok"}
    with patch.object(llm_calls, "get_provider", return_value=provider), \
            patch.object(settings, "reasoning_service_levels", "auto_review=low"):
        llm_calls.call_llm("x", stream_mode="none", tag=PUBLIC_TAG, role="auto_review")
        llm_calls.call_llm("x", stream_mode="none", tag=PUBLIC_TAG, role="title")
        llm_calls.call_llm("x", stream_mode="none", tag=PUBLIC_TAG, role="answer")  # risposta di un turno "Spento"
    review, title, answer = (c.kwargs["reasoning"] for c in provider.chat.call_args_list)
    assert (review.enabled, review.effort) == (True, "low")
    assert not title.enabled and not answer.enabled


def test_a_reasoning_router_gets_room_for_its_json():
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps({"mode": "chat", "difficulty": "easy"})}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        route_turn("ciao", tag=PUBLIC_TAG)
        with patch.object(settings, "reasoning_service_levels", "route=low"):
            route_turn("ciao", tag=PUBLIC_TAG)
    assert [c.kwargs["max_tokens"] for c in provider.chat.call_args_list] == [ROUTER_MAX_TOKENS, ROUTER_MAX_TOKENS_WITH_REASONING]
