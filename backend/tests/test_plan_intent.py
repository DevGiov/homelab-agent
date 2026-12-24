"""Chi sei e automazioni nel piano: le decide il modello, non parole chiave."""
import json
from unittest.mock import MagicMock, patch

from app.agent import mode_router
from app.agent.mode_router import classify_plan_intent, route_turn
from app.agent.nodes import chat as chat_node
from app.agent.nodes import plan as plan_node
from app.security.flows import PUBLIC_TAG

_AUTOMATION_MARKER = "mode: PLAN, automation proposal"


def _router_provider(payload: dict) -> MagicMock:
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps(payload)}
    return provider


def _plan_state(task: str, route_decision=None) -> dict:
    state = {"task": task, "tag": PUBLIC_TAG}
    if route_decision is not None:
        state["route_decision"] = route_decision
    return state


def _run_plan_node(monkeypatch, state: dict, classify=None):
    """Esegue il nodo del piano con il modello finto; restituisce (risultato, prompt di sistema della stesura)."""
    drafted = {}

    def fake_draft(user_prompt, system_prompt, **kwargs):
        drafted["system_prompt"] = system_prompt
        return {"content": "1. Primo passo", "reasoning_content": ""}

    monkeypatch.setattr(plan_node, "draft_plan", fake_draft)
    monkeypatch.setattr(plan_node, "plan_system_prompt", lambda: "NORMAL PLAN PROMPT")
    monkeypatch.setattr(plan_node, "generate_plan_structure", lambda *a, **k: None)
    if classify is not None:
        monkeypatch.setattr(plan_node.router, "classify_plan_intent", classify)
    return plan_node.plan_graph_node(state), drafted["system_prompt"]


# --- chat: "chi sei" non ha più la risposta fissa ---

def test_chat_who_are_you_goes_to_the_model(monkeypatch):
    call = MagicMock(return_value={"content": "Sono il tuo assistente personale.", "reasoning_content": ""})
    monkeypatch.setattr(chat_node.llm_calls, "call_llm", call)

    for task in ("Chi sei?", "Presentati", "chi sei tu"):
        call.reset_mock()
        res = chat_node.chat_graph_node({"task": task})
        call.assert_called_once()
        assert res["final_response"] == "Sono il tuo assistente personale."
        assert "If asked who you are" in call.call_args.kwargs["system_prompt"]
        assert task in call.call_args.args[0]


# --- router: il campo intent ---

def test_router_reads_the_intent_from_the_model():
    with patch("app.agent.mode_router.get_provider", return_value=_router_provider(
            {"mode": "plan", "web_search_needed": False, "web_search_query": None, "intent": "automation", "reasoning": "x"})):
        decision = route_turn("ogni mattina mandami il meteo", tag=PUBLIC_TAG)
    assert decision.intent == "automation"
    assert decision.to_dict()["intent"] == "automation"


def test_router_intent_missing_or_invalid_is_none():
    for payload in ({"mode": "plan"}, {"mode": "plan", "intent": "boh"}, {"mode": "plan", "intent": None}):
        with patch("app.agent.mode_router.get_provider", return_value=_router_provider(payload)):
            assert route_turn("migra il database", tag=PUBLIC_TAG).intent is None


def test_router_salvages_the_intent_from_truncated_json():
    salvaged = mode_router._salvage_router_fields('{"mode": "plan", "web_search_needed": false, "intent": "automation", "reas')
    assert salvaged["intent"] == "automation"


def test_router_prompt_asks_for_the_intent_field():
    provider = _router_provider({"mode": "chat"})
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        route_turn("parlami del DLSS 5", tag=PUBLIC_TAG)
    system_prompt = provider.chat.call_args.args[0][0]["content"]
    assert '"intent": "automation" | "plan"' in system_prompt


def test_classify_plan_intent_follows_the_model_and_fails_safe():
    with patch("app.agent.mode_router.get_provider", return_value=_router_provider({"intent": "automation"})):
        assert classify_plan_intent("jeden Morgen das Wetter schicken", None, PUBLIC_TAG) == "automation"
    with patch("app.agent.mode_router.get_provider", return_value=_router_provider({"intent": "plan"})):
        assert classify_plan_intent("automatizza", None, PUBLIC_TAG) == "plan"
    with patch("app.agent.mode_router.get_provider", return_value=_router_provider({"intent": "???"})):
        assert classify_plan_intent("automatizza", None, PUBLIC_TAG) == "plan"
    failing = MagicMock()
    failing.chat.side_effect = RuntimeError("offline")
    with patch("app.agent.mode_router.get_provider", return_value=failing):
        assert classify_plan_intent("automatizza", None, PUBLIC_TAG) == "plan"
    empty = MagicMock()
    empty.chat.return_value = {"content": ""}
    with patch("app.agent.mode_router.get_provider", return_value=empty):
        assert classify_plan_intent("automatizza", None, PUBLIC_TAG) == "plan"


# --- nodo del piano ---

def test_plan_node_automation_follows_the_intent_not_the_words(monkeypatch):
    # Nessuna delle vecchie parole chiave: decide il campo del router
    classify = MagicMock(side_effect=AssertionError("l'intento del router basta"))
    res, system_prompt = _run_plan_node(
        monkeypatch, _plan_state("ogni mattina mandami il meteo", {"mode": "plan", "intent": "automation"}), classify)
    assert _AUTOMATION_MARKER in system_prompt
    assert res["plan"]["is_automation"] is True
    assert res["final_response"] == "1. Primo passo"


def test_plan_node_keywords_no_longer_force_an_automation(monkeypatch):
    res, system_prompt = _run_plan_node(
        monkeypatch, _plan_state("automatizza il backup", {"mode": "plan", "intent": "plan"}))
    assert system_prompt == "NORMAL PLAN PROMPT"
    assert res["plan"]["is_automation"] is False
    assert res["final_response"] == "Ho generato un piano di esecuzione. Scegli se eseguirlo o modificarlo."


def test_plan_node_asks_the_model_when_the_router_did_not_decide(monkeypatch):
    classify = MagicMock(return_value="automation")
    res, system_prompt = _run_plan_node(monkeypatch, _plan_state("jeden Morgen das Wetter", {"mode": "plan", "intent": None}), classify)
    classify.assert_called_once()
    assert classify.call_args.args[0] == "jeden Morgen das Wetter"
    assert _AUTOMATION_MARKER in system_prompt
    assert res["plan"]["is_automation"] is True


def test_plan_node_without_route_decision_and_model_down_is_a_normal_plan(monkeypatch):
    failing = MagicMock()
    failing.chat.side_effect = RuntimeError("offline")
    with patch("app.agent.mode_router.get_provider", return_value=failing):
        res, system_prompt = _run_plan_node(monkeypatch, _plan_state("crea automazione per il meteo"))
    assert system_prompt == "NORMAL PLAN PROMPT"
    assert res["plan"]["is_automation"] is False
