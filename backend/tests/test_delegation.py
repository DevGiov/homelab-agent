"""W16: delegazione `auto | always | never` (docs/status/10-USAGE-2026-12-14.md, ISS-62).

La funzione che decide, il campo `effort` del router, le impostazioni `tasks.delegation_*` e il campo `delegation`
della richiesta. Il comportamento dentro il grafo (task creato o no) sta in test_tasks.py."""
import itertools
import json
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.agent.mode_router import RouteDecision, route_turn
from app.agent.nodes.delegate import CONTINUE, DELEGATE, delegate_choice, delegation_of, should_delegate
from app.agent.tool_groups import ToolGroup
from app.api.schemas import ChatRequest
from app.core import runtime_settings as rs
from app.security.flows import PUBLIC_TAG
from app.tasks import config as tasks_config

# --- La funzione di decisione: ogni ramo -----------------------------------------------------------

# (setting, mode, effort, channel) -> delegato?
CASES = [
    # never: mai, qualunque cosa dica il modello
    *[("never", m, e, c, False) for m in ("act", "plan") for e in ("quick", "long", None) for c in (None, "telegram")],
    # always: act e plan, qualunque sforzo
    *[("always", m, e, c, True) for m in ("act", "plan") for e in ("quick", "long", None) for c in (None, "telegram")],
    # auto, plan: delega sempre
    *[("auto", "plan", e, c, True) for e in ("quick", "long", None) for c in (None, "telegram")],
    # auto, act: lo sforzo decide
    ("auto", "act", "long", None, True), ("auto", "act", "long", "telegram", True),
    ("auto", "act", "quick", None, False), ("auto", "act", "quick", "telegram", False),
    # auto, act, nessuna risposta del modello: la Web UI resta nel turno, ogni canale delega
    ("auto", "act", None, None, False), ("auto", "act", None, "telegram", True), ("auto", "act", None, "voice", True),
]


@pytest.mark.parametrize("setting, mode, effort, channel, expected", CASES)
def test_should_delegate_every_branch(setting, mode, effort, channel, expected):
    assert should_delegate(setting, mode, effort, channel) is expected


@pytest.mark.parametrize("setting, effort, channel", list(itertools.product(
    ("auto", "always", "never"), ("quick", "long", None), (None, "telegram"))))
def test_chat_and_ask_never_delegate(setting, effort, channel):
    for mode in ("chat", "ask", "task", None, ""):
        assert should_delegate(setting, mode, effort, channel) is False


@pytest.mark.parametrize("setting, mode, effort, groups, expected", [
    # un lavoro breve con i soli tool interni si fa subito
    ("always", "act", "quick", ["code"], False), ("always", "act", "quick", [], False),
    ("always", "act", "quick", ["calendar", "mcp:server"], True), ("always", "act", "long", ["code"], True),
    ("always", "act", "quick", None, True), ("always", "plan", "long", ["code"], True),
    # la casa risponde in pochi secondi
    ("always", "act", "quick", ["things"], False), ("always", "act", "long", ["things"], True),
    # una ricerca lunga lascerebbe la chiamata in silenzio
    ("always", "ask", "long", ["web"], True), ("auto", "ask", "long", ["web"], True),
    ("always", "ask", "quick", ["web"], False), ("always", "ask", None, None, False), ("never", "ask", "long", ["web"], False),
    ("always", "chat", "long", [], False),
])
def test_a_call_delegates_what_would_leave_it_silent(setting, mode, effort, groups, expected):
    assert should_delegate(setting, mode, effort, "voice", groups) is expected
    state = _state(mode, effort)
    state["route_decision"]["tool_groups"] = groups
    assert delegation_of(state, _config(setting, "voice"))["delegated"] is expected


def test_the_mcp_server_of_the_house_is_as_quick_as_the_house():
    groups = [ToolGroup("mcp:casa", "", ("casa__HassTurnOn", "casa__GetLiveContext")), ToolGroup("mcp:server", "", ("server__exec",))]
    with patch("app.agent.tool_groups.router_groups", return_value=groups):
        assert should_delegate("always", "act", "quick", "voice", ["mcp:casa", "things"]) is False
        assert should_delegate("always", "act", "quick", "voice", ["mcp:casa", "mcp:server"]) is True


def _state(mode="act", effort=None, **extra):
    return {"mode": mode, "route_decision": {"mode": mode, "effort": effort}, "task": "fai", **extra}


def _config(setting="auto", channel=None):
    return {"configurable": {"delegate": {"delegation": setting, "channel": channel}}}


def test_without_delegate_options_the_turn_continues_whatever_the_decision():
    assert delegation_of(_state("act", "long"), {"configurable": {}}) is None
    assert delegate_choice(_state("act", "long"), {"configurable": {}}) == CONTINUE
    assert delegate_choice(_state("act", "long"), None) == CONTINUE


def test_delegate_choice_follows_the_decision_and_reports_it():
    assert delegation_of(_state("act", "long"), _config("auto")) == {"setting": "auto", "effort": "long", "delegated": True}
    assert delegation_of(_state("act", "quick"), _config("auto")) == {"setting": "auto", "effort": "quick", "delegated": False}
    assert delegate_choice(_state("act", "long"), _config("auto")) == DELEGATE
    assert delegate_choice(_state("act", "quick"), _config("auto")) == CONTINUE
    assert delegate_choice(_state("act", None), _config("auto", "telegram")) == DELEGATE
    assert delegate_choice(_state("act", None), _config("auto", None)) == CONTINUE
    assert delegate_choice(_state("act", "quick"), _config("always")) == DELEGATE
    assert delegate_choice(_state("plan", "long"), _config("never")) == CONTINUE
    assert delegate_choice(_state("chat", "long"), _config("always")) == CONTINUE


def test_a_plan_already_shown_stays_in_the_turn_for_every_setting():
    shown = {"plan_structure": {"steps": [{"id": 1, "tool": "start_container"}]}, "execute": True}
    for setting in ("auto", "always"):
        assert delegate_choice(_state("plan", "long", **shown), _config(setting)) == CONTINUE
        assert delegation_of(_state("act", "long", **shown), _config(setting))["delegated"] is False


# --- Il router: `effort` ---------------------------------------------------------------------------

def _route(answer, **kwargs):
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps({"web_search_needed": False, "web_search_query": None, **answer})}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        return route_turn("fai qualcosa", tag=PUBLIC_TAG, **kwargs), provider


@pytest.mark.parametrize("raw, expected", [("quick", "quick"), ("long", "long"), (" LONG ", "long"), ("medium", None),
                                           ("", None), (None, None), (3, None), (["long"], None)])
def test_the_router_parses_effort(raw, expected):
    decision, _ = _route({"mode": "act", "effort": raw})
    assert decision.effort == expected


def test_a_missing_effort_is_none():
    decision, _ = _route({"mode": "act"})
    assert decision.mode == "act" and decision.effort is None


def test_effort_survives_a_truncated_reply():
    provider = MagicMock()
    provider.chat.return_value = {"content": '{"mode": "act", "web_search_needed": false, "effort": "long", "reasoning": "tronc'}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        decision = route_turn("fai qualcosa", tag=PUBLIC_TAG)
    assert decision.mode == "act" and decision.effort == "long"


def test_effort_is_none_without_a_model_decision():
    # chiamata fallita: ripiego a parole chiave
    provider = MagicMock()
    provider.chat.return_value = {"content": ""}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        assert route_turn("spegni il container 101", tag=PUBLIC_TAG).effort is None


def test_the_prompt_defines_effort_and_the_decision_dict_carries_it():
    _, provider = _route({"mode": "act", "effort": "quick"})
    system = provider.chat.call_args[0][0][0]["content"]
    assert '"effort": "quick" | "long"' in system and "'quick'" in system and "'long'" in system
    assert RouteDecision(mode="act", effort="long").to_dict()["effort"] == "long"
    assert RouteDecision(mode="act").to_dict()["effort"] is None


def test_force_mode_does_not_change_how_the_mode_is_decided():
    decision, _ = _route({"mode": "chat", "effort": "long"}, force_mode="plan")
    assert decision.mode == "plan" and decision.effort == "long"


# --- Le impostazioni --------------------------------------------------------------------------------

def _field(key):
    return tasks_config.TASKS.field(key)


def test_the_tasks_section_has_the_delegation_fields_and_no_enabled():
    keys = [f.key for f in tasks_config.TASKS.fields]
    assert keys == ["delegation_web", "delegation_telegram", "delegation_other", "cloud_parallel"]
    assert [_field(k).default for k in keys[:3]] == ["auto", "auto", "always"]


@pytest.mark.parametrize("key", ["delegation_web", "delegation_telegram", "delegation_other"])
def test_delegation_values_are_validated(key):
    for ok in ("auto", "always", "never"):
        assert _field(key).validate(ok) == ok
    for bad in ("Auto", "yes", "", None, True, 1, ["auto"], {"a": 1}):
        with pytest.raises(rs.SettingsError):
            _field(key).validate(bad)


@pytest.mark.parametrize("raw, expected", [("auto", "auto"), (" Always ", "always"), ("never", "never")])
def test_env_values_are_normalized_and_invalid_ones_are_refused(raw, expected):
    assert _field("delegation_web").from_env(raw) == expected


def test_an_invalid_env_value_is_a_value_error():
    for bad in ("", "maybe", None):
        with pytest.raises(ValueError):
            _field("delegation_web").from_env(bad)


def test_defaults_through_the_runtime_settings(monkeypatch):
    from app.core.config import Settings, settings
    for attr in ("tasks_delegation_web", "tasks_delegation_telegram", "tasks_delegation_other"):
        monkeypatch.setattr(settings, attr, Settings.model_fields[attr].default)
        settings.__pydantic_fields_set__.discard(attr)
    resolved = rs.snapshot("tasks")
    assert [resolved.value(k) for k in ("delegation_web", "delegation_telegram", "delegation_other")] == \
        ["auto", "auto", "always"]


def test_the_setting_of_a_turn_is_the_message_choice_or_the_channel_default(monkeypatch):
    from app.api import agent_runner
    from app.core.config import settings
    monkeypatch.setattr(settings, "tasks_delegation_web", "never")
    monkeypatch.setattr(settings, "tasks_delegation_telegram", "always")
    monkeypatch.setattr(settings, "tasks_delegation_other", "auto")
    assert agent_runner._delegation_setting(None, None) == "never"
    assert agent_runner._delegation_setting("telegram", None) == "always"
    assert agent_runner._delegation_setting("voice", None) == "auto"
    # il messaggio vince; un valore non valido non vale
    assert agent_runner._delegation_setting(None, "always") == "always"
    assert agent_runner._delegation_setting("telegram", "never") == "never"
    assert agent_runner._delegation_setting("telegram", "bogus") == "always"  # non vale: il default del canale


# --- La richiesta ------------------------------------------------------------------------------------

def test_chat_request_delegation_field():
    assert ChatRequest(input="x").delegation is None
    for value in ("auto", "always", "never"):
        assert ChatRequest(input="x", delegation=value).delegation == value
    with pytest.raises(ValidationError):
        ChatRequest(input="x", delegation="sempre")
