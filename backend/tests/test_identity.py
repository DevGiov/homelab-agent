"""L'assistente è generale: nessun prompt nomina un ambito, le istruzioni di un gruppo di tool arrivano solo con quei tool, nome
e carattere li decide l'utente (docs/identity/IDENTITY_DESIGN.md)."""
import re
from unittest.mock import MagicMock

import pytest

from app.agent import agent_prompts as prompts
from app.agent import identity, tool_guides
from app.agent import mode_router as router
from app.agent.agent_loop import run_agent_loop
from app.agent.nodes import chat, plan
from app.core import runtime_settings as rs
from app.memory import facts
from app.security import flows

# Ciò che un prompt comune non deve nominare: porterebbe lì ogni risposta
DOMAIN = re.compile(r"home ?lab|proxmox|\blxc\b|pi-?hole|\bpct\b|github issue|briefing", re.I)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(identity, "current", lambda: identity.Identity())


def _chat_prompt(monkeypatch) -> str:
    seen = {}
    monkeypatch.setattr(chat.llm_calls, "call_llm", lambda prompt, system_prompt=None, **k: seen.update(system=system_prompt) or {"content": "ok"})
    chat.chat_graph_node({"task": "Ciao", "tag": flows.PUBLIC_TAG.to_dict()})
    return seen["system"]


def test_no_common_prompt_names_a_domain(monkeypatch):
    written = {
        "chat": _chat_prompt(monkeypatch),
        "senza tool": prompts.no_tools_system_prompt("chat"),
        "nativo": prompts.native_system_prompt("act", progress_notes=True),
        "selezione": prompts.tool_selection_system_prompt("act", "(catalogo)"),
        "diretta": prompts.direct_answer_system_prompt("ask", "(catalogo)"),
        "semplice": prompts.plain_answer_system_prompt("ask"),
        "sintesi": prompts.tool_synthesis_system_prompt(),
        "sintesi finale": prompts.final_synthesis_system_prompt(),
    }
    named = {name: DOMAIN.findall(text) for name, text in written.items() if DOMAIN.search(text)}
    assert not named
    assert all("the user's personal assistant" in text for text in written.values())


def test_the_plan_names_only_what_its_catalog_names(monkeypatch):
    monkeypatch.setattr(plan, "_plan_tools", lambda: [])
    assert not DOMAIN.search(plan.plan_system_prompt())


def test_the_router_is_not_of_a_domain(monkeypatch):
    provider = MagicMock(supports_json_mode=True)
    provider.chat.return_value = {"content": '{"mode": "chat", "web_search_needed": false}', "reasoning_content": ""}
    monkeypatch.setattr(router, "get_provider", lambda *a, **k: provider)
    monkeypatch.setattr(router, "get_dynamic_capabilities_summary", lambda force_refresh=False: "(capacità)")
    router.route_turn("Ciao", tag=flows.PUBLIC_TAG)
    system = provider.chat.call_args.args[0][0]["content"]
    assert "personal assistant" in system and not re.search(r"home ?lab|proxmox", system, re.I)


class _Manager:
    def get_tools_by_registry(self, registries):
        tools = {"automations": ["create_custom_automation"], "web": ["web_search"], "memory": ["recall_memory"]}
        return {r: [{"name": n} for n in tools[r]] for r in registries if r in tools}


@pytest.mark.parametrize("names, expected", [
    (None, True),                                       # tutti i tool
    (["web_search", "create_custom_automation"], True),
    (["web_search", "recall_memory"], False),
])
def test_a_guide_comes_only_with_its_tools(names, expected):
    text = tool_guides.for_tools(_Manager(), ["automations", "web", "memory"], names)
    assert (text == tool_guides.AUTOMATIONS_GUIDE) is expected and bool(text) is expected


def test_a_registry_not_allowed_brings_no_guide():
    assert tool_guides.for_tools(_Manager(), ["web"], None) == ""


def test_guides_stay_after_the_part_every_turn_shares():
    plain = prompts.native_system_prompt("act", progress_notes=True)
    assert prompts.native_system_prompt("act", progress_notes=True, guides="GUIDA") == plain + "GUIDA"
    assert prompts.tool_selection_system_prompt("act", "(catalogo)", "GUIDA").endswith("GUIDA")


def _native_prompts(monkeypatch, tool_groups, replies):
    """I prompt di sistema dei passi nativi di un turno `act` con i registry veri."""
    seen = []

    def native(prompt, system_prompt, tools, **kwargs):
        seen.append((system_prompt, {t["function"]["name"] for t in tools}))
        return replies[len(seen) - 1]

    run_agent_loop("Fai una cosa", "act", call_llm_fn=lambda *a, **k: {"content": "ok"}, call_llm_structured_fn=MagicMock(),
                   call_llm_native_fn=native, tool_groups=tool_groups, meta={"reasoning": {"choice": "off"}})
    return seen


def test_the_loop_sends_the_guide_of_the_chosen_groups(monkeypatch):
    done = [{"content": "Fatto."}]
    (without, _), = _native_prompts(monkeypatch, ["calendar"], done)
    (with_it, _), = _native_prompts(monkeypatch, ["automations"], done)
    assert tool_guides.AUTOMATIONS_GUIDE not in without
    assert with_it == without + tool_guides.AUTOMATIONS_GUIDE


def test_the_guide_arrives_when_the_model_asks_for_every_tool(monkeypatch):
    more = {"content": "", "tool_calls": [{"id": "c1", "name": "request_more_tools", "arguments": "{}"}]}
    first, second = _native_prompts(monkeypatch, ["calendar"], [more, {"content": "Fatto."}])
    assert tool_guides.AUTOMATIONS_GUIDE not in first[0] and tool_guides.AUTOMATIONS_GUIDE in second[0]
    assert "create_custom_automation" in second[1] - first[1]


def test_name_and_persona_open_every_prompt(monkeypatch):
    monkeypatch.setattr(identity, "current", lambda: identity.Identity("Ada", "Dammi del tu, sii ironico."))
    text = prompts.native_system_prompt("act")
    assert text.startswith("You are Ada, the user's personal assistant (mode: ACT).")
    assert "in their own words:\nDammi del tu, sii ironico.\n" in text


def test_settings_that_cannot_be_read_do_not_stop_a_turn(monkeypatch):
    monkeypatch.undo()

    def broken(section):
        raise RuntimeError("database occupato")

    monkeypatch.setattr(identity.rs, "snapshot", broken)
    assert identity.current() == identity.Identity()


@pytest.mark.parametrize("clean, value, saved", [
    (identity._name, "  Ada ", "Ada"),
    (identity._name, "", ""),
    (identity._persona, " Breve.\n\n\n\nMai emoji. ", "Breve.\n\nMai emoji."),
])
def test_values_are_tidied(clean, value, saved):
    assert clean(value) == saved


@pytest.mark.parametrize("clean, value", [
    (identity._name, "A" * 41), (identity._name, "Ada\nLovelace"), (identity._name, 3),
    (identity._persona, "x" * 601), (identity._persona, None),
    (identity._persona, "Scrivimi a mario.rossi@example.com"),
    (identity._persona, "La password del router è password: Tr0ub4dor&3xyz"),
])
def test_values_that_would_leak_or_overflow_are_refused(clean, value):
    with pytest.raises(rs.SettingsError):
        clean(value)


@pytest.mark.parametrize("key", ["persona", "name"])
def test_the_settings_refuse_the_name_of_a_person_known_in_memory(monkeypatch, key):
    """Il testo arriva a ogni modello: i rilevatori conoscono le persone della memoria, come per i messaggi."""
    monkeypatch.setattr(facts, "list_entities", lambda **k: [{"name": "Ludovica"}] if k.get("entity_type") == "person" else [])
    field = identity.ASSISTANT.field(key)
    with pytest.raises(rs.SettingsError):
        field.validate("Ludovica")
    assert field.validate("Aiuto") == "Aiuto"
