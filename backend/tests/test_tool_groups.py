"""W14: i tool del primo passo li sceglie il modello (il router, per gruppi), non tutti a ogni turno.

Modelli finti: nessuna chiamata reale. Gruppi scelti -> solo quei tool; nessuna risposta -> tutti; i tool usati prima e
quelli nominati restano; l'ampliamento; l'elenco identico tra i passi."""
import json
import logging
from unittest.mock import MagicMock, patch

import pytest

from app.agent import mode_router, tool_groups
from app.agent.agent_loop import AgentLoop, run_agent_loop
from app.agent.tool_groups import REQUEST_MORE_TOOLS, ToolGroup, narrowed_names, valid_groups
from app.memory import thread_store
from app.security.flows import PUBLIC_TAG


def _tool(name, server=None):
    return {"name": name, "description": f"{name} descrizione", "parameters": {"type": "object", "properties": {}},
            **({"server": server} if server else {})}


BY_REGISTRY = {
    "mcp": [_tool("proxmox-mcp__list_containers", "mm"), _tool("proxmox-mcp__stop_container", "mm"),
            _tool("scout__papers_search", "mm")],
    "web": [_tool("web_search"), _tool("http_get")],
    "memory": [_tool("recall_memory"), _tool("search_conversations"), _tool("knowledge_search"), _tool("propose_procedure")],
    "calendar": [_tool("calendar_list_events"), _tool("calendar_create_event")],
    "projects": [_tool("project_list")],
}
ALL = [t for tools in BY_REGISTRY.values() for t in tools]
ALL_NAMES = [t["name"] for t in ALL]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = ALL
    mgr.get_tools_by_registry.side_effect = lambda registries: {r: BY_REGISTRY[r] for r in registries if r in BY_REGISTRY}
    mgr.execute_tool.return_value = {"ok": True}
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def call(call_id, name, **arguments):
    return {"id": call_id, "name": name, "arguments": json.dumps(arguments)}


def model(*steps):
    return MagicMock(side_effect=[{"content": "", "reasoning_content": "", **step} for step in steps])


def run(native, task="elenca i container", **kwargs):
    # Risposta e scelta dei tool allo stesso livello: la risposta del passo è quella finale (test_turn_reasoning.py)
    kwargs.setdefault("meta", {"reasoning": {"choice": "off"}})
    return run_agent_loop(task, "act", call_llm_fn=MagicMock(return_value={"content": "sintesi"}),
                          call_llm_structured_fn=MagicMock(), call_llm_native_fn=native, **kwargs)


def sent(native, step=0):
    """I nomi dei tool inviati al passo `step` (senza `request_more_tools`)."""
    tools = native.call_args_list[step].args[2]
    return [t["function"]["name"] for t in tools if t["function"]["name"] != REQUEST_MORE_TOOLS]


def has_request_more(native, step=0):
    return any(t["function"]["name"] == REQUEST_MORE_TOOLS for t in native.call_args_list[step].args[2])


# --- i gruppi del catalogo ---------------------------------------------------------------------------

def test_groups_come_from_the_registries_and_split_mcp_by_server(manager):
    manager.get_tools_by_registry.side_effect = None
    manager.get_tools_by_registry.return_value = {**{k: BY_REGISTRY[k] for k in ("mcp", "web")},
                                                  "projects_read": BY_REGISTRY["projects"]}
    groups = {g.name: g for g in tool_groups.build_groups(manager, ["mcp", "web", "projects_read"])}
    assert set(groups) == {"mcp:proxmox-mcp", "mcp:scout", "web", "projects"}
    assert groups["mcp:proxmox-mcp"].tools == ("proxmox-mcp__list_containers", "proxmox-mcp__stop_container")
    assert "proxmox-mcp__list_containers" in groups["mcp:proxmox-mcp"].line()
    assert groups["projects"].tools == ("project_list",)  # il registry di sola lettura è lo stesso gruppo


def test_an_mcp_tool_without_a_prefix_is_grouped_by_its_server():
    mgr = MagicMock()
    mgr.get_tools_by_registry.return_value = {"mcp": [_tool("plain_tool", "srv")]}
    assert tool_groups.tool_to_group(mgr, ["mcp"]) == {"plain_tool": "mcp:srv"}


def test_valid_groups_keeps_known_names_and_tells_no_answer_from_empty():
    known = ["web", "mcp:scout"]
    assert valid_groups(["web", "WEB", "nope"], known) == ["web"]
    assert valid_groups([], known) == []  # una scelta: nessun gruppo
    assert valid_groups(["nope"], known) is None  # nessun nome valido: nessuna decisione
    for bad in (None, "web", {"web": 1}, [1, 2], [["web"]]):
        assert valid_groups(bad, known) is None


# --- l'elenco da inviare -----------------------------------------------------------------------------

def _narrow(groups, manager, **kw):
    return narrowed_names(ALL, groups, manager=manager, allowed_registries=list(BY_REGISTRY), **kw)


def test_only_the_chosen_groups_plus_the_memory_core(manager):
    assert _narrow(["web"], manager) == ["web_search", "http_get", "recall_memory", "search_conversations", "knowledge_search"]


def test_no_decision_sends_everything(manager):
    assert _narrow(None, manager) is None


def test_every_group_chosen_sends_everything(manager):
    assert _narrow(["mcp:proxmox-mcp", "mcp:scout", "web", "memory", "calendar", "projects"], manager) is None


def test_a_note_can_be_written_whatever_the_router_chose(manager):
    """«Ricordami che voglio…»: senza `note_add` tra i tool il modello cercava in memoria e l'appunto andava perso."""
    with_notes = {**BY_REGISTRY, "notes": [_tool("note_add"), _tool("note_list")]}
    manager.get_tools_by_registry.side_effect = lambda registries: {r: with_notes[r] for r in registries if r in with_notes}
    tools = [t for group in with_notes.values() for t in group]
    names = narrowed_names(tools, [], manager=manager, allowed_registries=list(with_notes))
    assert "note_add" in names and "note_list" not in names


def test_the_mcp_server_of_the_house_never_comes_without_the_whole_list(manager):
    """Il router sceglieva solo quel server, che mostra luci e TV: «il citofono non esiste», mentre era tra le cose."""
    house = {**BY_REGISTRY, "mcp": [*BY_REGISTRY["mcp"], _tool("casa__homeassistant__GetLiveContext", "casa"),
                                    _tool("casa__intent__HassTurnOn", "casa")],
             "things": [_tool("things_list"), _tool("things_act")]}
    manager.get_tools_by_registry.side_effect = lambda registries: {r: house[r] for r in registries if r in house}
    tools = [t for group in house.values() for t in group]

    def chosen(*groups):
        return narrowed_names(tools, list(groups), manager=manager, allowed_registries=list(house))

    assert {"casa__intent__HassTurnOn", "things_list", "things_act"} <= set(chosen("mcp:casa"))
    assert "things_list" not in chosen("mcp:scout") and "things_list" not in chosen("web")
    assert "casa__intent__HassTurnOn" not in chosen("things")  # l'elenco completo basta da solo


def test_an_empty_choice_keeps_only_the_core(manager):
    assert _narrow([], manager) == ["recall_memory", "search_conversations", "knowledge_search"]


def test_tools_used_recently_stay_in(manager):
    names = _narrow(["web"], manager, recent_tools=["proxmox-mcp__stop_container", "gone_tool"])
    assert "proxmox-mcp__stop_container" in names and "proxmox-mcp__list_containers" not in names
    assert "gone_tool" not in names


def test_tools_named_in_the_request_stay_in_with_or_without_the_server_prefix(manager):
    names = _narrow([], manager, task="usa proxmox-mcp__list_containers e poi calendar_create_event, non calendar_list")
    assert "proxmox-mcp__list_containers" in names and "calendar_create_event" in names
    assert "calendar_list_events" not in names  # un prefisso del nome non è il nome
    assert "proxmox-mcp__stop_container" not in names
    assert "scout__papers_search" in _narrow([], manager, task="Run papers_search please")


def test_a_tool_outside_every_group_is_never_hidden(manager):
    extra = [*ALL, _tool("mystery")]
    names = narrowed_names(extra, ["web"], manager=manager, allowed_registries=list(BY_REGISTRY))
    assert "mystery" in names and "calendar_list_events" not in names


def test_a_failing_catalog_sends_everything(manager):
    manager.get_tools_by_registry.side_effect = RuntimeError("boom")
    assert _narrow(["web"], manager) is None


# --- il loop -----------------------------------------------------------------------------------------

def test_the_first_step_sends_only_the_tools_of_the_chosen_groups(manager):
    native = model({"content": "fatto"})

    run(native, tool_groups=["web"])

    assert sent(native) == ["web_search", "http_get", "recall_memory", "search_conversations", "knowledge_search"]
    assert has_request_more(native)


def test_without_an_answer_from_the_router_all_the_tools_go(manager):
    native = model({"content": "fatto"})

    run(native)  # tool_groups=None

    assert sent(native) == ALL_NAMES
    assert not has_request_more(native)


def test_recent_and_named_tools_reach_the_model(manager):
    native = model({"content": "fatto"})

    run(native, task="chiama scout__papers_search", tool_groups=["web"], recent_tools=["calendar_list_events"])

    names = sent(native)
    assert "scout__papers_search" in names and "calendar_list_events" in names and "calendar_create_event" not in names


def test_the_tool_list_is_identical_between_steps(manager):
    native = model({"tool_calls": [call("c1", "web_search", query="x")]},
                   {"tool_calls": [call("c2", "http_get", url="https://example.org")]},
                   {"content": "fatto"})

    run(native, tool_groups=["web"])

    first, second, third = (native.call_args_list[i].args[2] for i in range(3))
    assert first == second == third
    # e lo stesso contenuto, non solo gli stessi nomi: il prefisso del prompt non cambia
    assert json.dumps(first, sort_keys=True) == json.dumps(third, sort_keys=True)


def test_request_more_tools_widens_from_the_next_step(manager):
    native = model({"tool_calls": [call("c1", REQUEST_MORE_TOOLS)]},
                   {"tool_calls": [call("c2", "calendar_list_events")]},
                   {"content": "fatto"})

    res = run(native, tool_groups=["web"])

    assert has_request_more(native, 0) and sent(native, 0) != ALL_NAMES
    assert sent(native, 1) == ALL_NAMES and not has_request_more(native, 1)
    assert sent(native, 2) == ALL_NAMES
    assert manager.execute_tool.call_args.args[0] == "calendar_list_events"
    assert res["final_response"] == "fatto"
    # La richiesta non è un passo del trace e ha la sua risposta come messaggio `tool`
    history = native.call_args_list[1].kwargs["history"]
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"][0] == "c1"
    assert [t["tool_name"] for t in res["execution_trace"]] == ["calendar_list_events"]


def test_calling_a_tool_that_was_not_sent_runs_it_and_keeps_the_list(manager):
    """L'elenco resta quello del primo passo: cambiarlo farebbe rileggere al server tutto il prompt."""
    native = model({"tool_calls": [call("c1", "proxmox-mcp__list_containers")]}, {"content": "fatto"})

    run(native, tool_groups=["web"])

    assert manager.execute_tool.call_args.args[0] == "proxmox-mcp__list_containers"
    assert sent(native, 1) == sent(native, 0) != ALL_NAMES


def test_a_tool_that_does_not_exist_does_not_widen(manager):
    native = model({"tool_calls": [call("c1", "invented_tool")]}, {"content": "fatto"})

    run(native, tool_groups=["web"])

    assert sent(native, 1) == sent(native, 0)


def test_request_more_tools_when_already_wide_is_answered_without_effect(manager):
    native = model({"tool_calls": [call("c1", REQUEST_MORE_TOOLS)]}, {"content": "fatto"})

    run(native)

    manager.execute_tool.assert_not_called()
    assert sent(native, 1) == ALL_NAMES


def test_request_more_tools_next_to_a_real_call_still_runs_the_call(manager):
    native = model({"tool_calls": [call("c1", REQUEST_MORE_TOOLS), call("c2", "web_search", query="x")]}, {"content": "fatto"})

    run(native, tool_groups=["web"])

    assert manager.execute_tool.call_args.args[0] == "web_search"
    assert sent(native, 1) == ALL_NAMES


def test_the_choice_survives_a_checkpoint(manager):
    native = model({"tool_calls": [call("c1", "web_search", query="x")]})
    loop = AgentLoop("t", "act", None, MagicMock(), MagicMock(), None, None, None, "normal", call_llm_native_fn=native,
                     tool_groups=["web"])
    loop._native_step(1, "sys", loop._native_tool_defs())
    state = loop.checkpoint({"step_id": 1, "tool_name": "web_search"})

    restored = AgentLoop.restore(json.loads(json.dumps(state)), MagicMock(), MagicMock(), native)

    assert [t["function"]["name"] for t in restored._native_tool_defs()] == [t["function"]["name"] for t in loop._native_tool_defs()]


def test_the_first_step_logs_tools_and_prompt_size(manager, caplog):
    native = model({"content": "fatto"})

    with caplog.at_level(logging.INFO, logger="agent_loop"):
        run(native, tool_groups=["web"])

    lines = [r.getMessage() for r in caplog.records if "Contesto del primo passo" in r.getMessage()]
    assert len(lines) == 1 and "6 tool" in lines[0] and f"{len(ALL)} nel catalogo" in lines[0] and "token di prompt" in lines[0]


def test_the_context_line_is_logged_once_per_turn(manager, caplog):
    native = model({"tool_calls": [call("c1", "web_search", query="x")]}, {"content": "fatto"})

    with caplog.at_level(logging.INFO, logger="agent_loop"):
        run(native, tool_groups=["web"])

    assert sum("Contesto del primo passo" in r.getMessage() for r in caplog.records) == 1


def test_a_note_approved_during_the_turn_does_not_change_the_tool_list(manager):
    notes = iter([{}, {"web_search": ["nota nuova"]}, {"web_search": ["altra"]}])
    native = model({"tool_calls": [call("c1", "web_search", query="x")]}, {"content": "fatto"})

    with patch("app.memory.procedures.approved_tool_notes", side_effect=lambda: next(notes)):
        run(native, tool_groups=["web"])

    assert native.call_args_list[0].args[2] == native.call_args_list[1].args[2]


# --- il router ---------------------------------------------------------------------------------------

GROUPS = [ToolGroup("web", "search the web", ("web_search",)), ToolGroup("mcp:scout", "tools of scout", ("scout__papers_search",))]


def _route(answer, groups=GROUPS):
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps({"mode": "ask", "web_search_needed": False, **answer})}
    with patch("app.agent.mode_router.get_provider", return_value=provider), \
            patch("app.agent.mode_router.tool_groups.router_groups", return_value=groups):
        decision = mode_router.route_turn("cerca un paper", tag=PUBLIC_TAG)
    return decision, provider


def test_the_router_offers_the_groups_and_returns_the_chosen_ones():
    decision, provider = _route({"tool_groups": ["mcp:scout", "bogus"]})

    system = provider.chat.call_args.args[0][0]["content"]
    assert "- web: search the web (web_search)" in system and "- mcp:scout: tools of scout" in system
    assert '"tool_groups"' in system
    assert decision.tool_groups == ["mcp:scout"]
    assert decision.to_dict()["tool_groups"] == ["mcp:scout"]


def test_an_empty_router_choice_is_a_choice():
    assert _route({"tool_groups": []})[0].tool_groups == []


@pytest.mark.parametrize("answer", [{}, {"tool_groups": None}, {"tool_groups": "web"}, {"tool_groups": ["nope"]}])
def test_no_valid_answer_from_the_router_means_no_decision(answer):
    assert _route(answer)[0].tool_groups is None


def test_without_a_catalog_the_router_does_not_ask_for_groups():
    decision, provider = _route({"tool_groups": ["web"]}, groups=[])
    assert "tool_groups" not in provider.chat.call_args.args[0][0]["content"]
    assert decision.tool_groups is None


def test_a_truncated_router_answer_keeps_a_closed_list_only():
    closed = mode_router._salvage_router_fields('{"mode": "ask", "tool_groups": ["web", "mcp:scout"], "reas')
    assert closed["tool_groups"] == ["web", "mcp:scout"]
    assert "tool_groups" not in mode_router._salvage_router_fields('{"mode": "ask", "tool_groups": ["web", "mc')


def test_the_scope_of_a_turn_comes_from_the_route_decision():
    from app.agent.turn_resume import tool_scope

    assert tool_scope({"route_decision": {"tool_groups": ["web"]}, "recent_tools": ["a"]}) == {"tool_groups": ["web"], "recent_tools": ["a"]}
    assert tool_scope({}) == {"tool_groups": None, "recent_tools": []}


# --- i tool dei passi recenti del thread --------------------------------------------------------------

def test_recent_tool_names_come_from_the_last_assistant_traces():
    thread = "t-w14-recent"
    thread_store.init_db()
    thread_store.delete_thread_messages(thread)
    for i, tools in enumerate([["old_tool"], ["web_search", "http_get"], None, ["web_search", "calendar_list_events"]]):
        thread_store.save_user_message(thread, f"q{i}")
        thread_store.save_assistant_message(thread, {"response": f"a{i}", "mode": "act",
                                                     "execution_trace": [{"tool_name": t} for t in tools] if tools else None})
    assert thread_store.recent_tool_names(thread, messages=3) == ["web_search", "http_get", "calendar_list_events"]
    assert "old_tool" in thread_store.recent_tool_names(thread, messages=10)
    assert thread_store.recent_tool_names("nessuno") == []
    thread_store.delete_thread_messages(thread)
