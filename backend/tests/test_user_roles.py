"""I ruoli creati dalla Web UI (docs/users/U4_ROLES_CONTRACT.md). Nomi e valori inventati."""
# ruff: noqa: F811
import json
import os
import sqlite3
import threading
import time

import pytest

from app.agent import guest_gate
from app.api import agent_runner
from app.core.config import settings
from app.memory import incognito_store, profile
from app.registry.base import BaseToolRegistry
from app.registry.manager import get_registry_manager
from app.security import approvals, audit_log, flows, policy
from app.security.flows import Label
from app.users import chats, grants, requests, roles, store
from tests.test_guest import (  # noqa: F401
    ADMIN_DATA,
    MARK,
    _seed_admin_data,
    _wait,
    ask,
    code,
    enter,
    installation,
    invite,
    model,
    owner,
    session_of,
)
from tests.test_login import PASSWORD, browser

GIVE, STATE, LIGHT, WIPE = "gioco__give_item", "gioco__server_status", "casa__HassTurnOn", "gioco__delete_world"
SPEC = {"tools": {"web_search": "free", STATE: "free", GIVE: "ask"}, "turns_per_day": 50, "turn_seconds": 60,
        "max_input_chars": 1000, "max_answer_tokens": 1024, "keep_days": 30}


class Servers(BaseToolRegistry):
    """I server MCP: ciò che chiamano resta in `calls`."""
    name = "mcp"

    def __init__(self):
        self.tools = {STATE: True, GIVE: False, LIGHT: False, WIPE: False, "proxmox-mcp__exec_lxc_command": False,
                      "proxmox-mcp__resize_lxc_disk": False, "proxmox-mcp__start_container": False}
        self.calls, self.result, self.hold = [], {"ok": MARK}, None

    def get_tools(self):
        return [{"name": n, "description": f"descrizione di {n}", "parameters": {"type": "object", "properties": {
            "item": {"type": "string"}, "command": {"type": "string"}}}, "registry": "mcp"} for n in self.tools]

    def execute_tool(self, tool_name, args):
        self.calls.append((tool_name, dict(args), roles.current()))
        if self.hold is not None:
            self.hold.wait(5)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture(autouse=True)
def servers(monkeypatch):
    found = Servers()
    monkeypatch.setitem(get_registry_manager()._registries, "mcp", found)
    view, setting = policy.declared_read_only, policy.tool_setting
    found.risk = {}
    monkeypatch.setattr(policy, "declared_read_only", lambda n: found.tools.get(n) or view(n))
    monkeypatch.setattr(policy, "tool_setting", lambda n: setting(n).__class__(**{**setting(n).__dict__, "risk": found.risk[n]})
                        if n in found.risk else setting(n))
    return found


def make(owner, label="Giocatore", **changes):
    res = owner.post("/v1/roles", json={"label": label, **SPEC, **changes})
    assert res.status_code == 201, res.text
    return res.json()["role"]["id"]


def join(owner, role, name="Nives"):
    res = owner.post("/v1/auth/users", json={"name": name, "password": PASSWORD, "expires_in_days": None, "role": role})
    assert res.status_code == 201, res.text
    return enter(name)


@pytest.fixture
def role(owner):
    return make(owner)


@pytest.fixture
def player(owner, role):
    return join(owner, role)


def user_id(name="Nives"):
    return store.by_name(name).id


def say(client, text="Ciao", **body):
    """Un turno e la sua conversazione salvata, quando la risposta è scritta."""
    found = ask(client, text, **body)
    _wait(lambda: not any(t.name == "guest-watch" and t.is_alive() for t in threading.enumerate()))
    return found


# --- 1. Il ruolo ---

def test_a_role_is_made_changed_and_removed(owner, role):
    body = owner.get("/v1/roles").json()
    assert [(r["label"], r["builtin"], r["users"]) for r in body["roles"]] == [
        ("Amministratore", True, 1), ("Ospite", True, 0), ("Giocatore", False, 0)]
    res = owner.put(f"/v1/roles/{role}", json={"label": "Amico", **SPEC, "keep_days": 0})
    assert res.json()["role"]["label"] == "Amico" and store.saved_role(role).keep_days == 0
    assert owner.delete(f"/v1/roles/{role}").status_code == 204 and store.saved_role(role) is None
    assert owner.delete(f"/v1/roles/{role}").status_code == 404 and owner.put(f"/v1/roles/{role}", json={"label": "x", **SPEC}).status_code == 404


def test_the_roles_of_the_code_do_not_change(owner):
    for name in roles.BUILTIN:
        assert code(owner.put(f"/v1/roles/{name}", json={"label": "x", **SPEC})) == "builtin"
        assert code(owner.delete(f"/v1/roles/{name}")) == "builtin"
    for label in ("Giocatore", "GIOCATORE", "ospite", "Amministratore"):
        res = owner.post("/v1/roles", json={"label": label, **SPEC})
        assert res.status_code == (201 if label == "Giocatore" else 409)


@pytest.mark.parametrize("change", [
    {"turns_per_day": 0}, {"turns_per_day": 501}, {"turn_seconds": 5}, {"max_input_chars": 9000}, {"max_answer_tokens": 9000},
    {"keep_days": -1}, {"keep_days": 366}, {"label": "  "}, {"tools": {"web_search": "always"}}, {"id": "admin"}])
def test_a_role_has_limits(owner, change):
    assert owner.post("/v1/roles", json={"label": "Prova", **SPEC, **change}).status_code == 422


def test_a_role_in_use_stays(owner, role, player):
    assert code(owner.delete(f"/v1/roles/{role}")) == "in_use" and store.saved_role(role)


def test_nobody_becomes_an_admin(owner, role, player):
    for value in ("admin", "r_inventato", ""):
        assert code(owner.put(f"/v1/auth/users/{user_id()}/role", json={"role": value})) == "bad_role"
        assert code(owner.post("/v1/auth/users", json={"name": "Altro", "password": PASSWORD, "expires_in_days": 1, "role": value})) == "bad_role"
    admin = store.list_users()[0]
    assert code(owner.put(f"/v1/auth/users/{admin.id}/role", json={"role": role})) == "not_a_guest"
    store.set_role(admin.id, role)
    assert store.by_id(admin.id).role == "admin"
    with pytest.raises(store.NotAllowed):
        store.set_role(user_id(), "admin")
    with pytest.raises(store.NotAllowed):
        store.create_guest("Terzo", PASSWORD, None, "admin")


def test_a_role_that_is_gone_is_a_guest(owner, player):
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("DELETE FROM roles")
    assert player.get("/v1/guest").json()["role_label"] == "Ospite" and player.get("/v1/threads").status_code == 403


def test_roles_and_requests_are_the_admins_and_from_the_browser(owner, player):
    _, key = store.create_key(store.list_users()[0].id, "script")
    for method, path in [("GET", "/v1/roles"), ("POST", "/v1/roles"), ("GET", "/v1/user-requests"), ("POST", "/v1/user-requests/x/approve")]:
        assert code(player.request(method, path)) == "not_allowed"
        assert code(browser().request(method, path, headers={"X-API-Key": key})) == "browser_only"


# --- 2. Gli strumenti ---

def test_what_can_be_given(owner, servers):
    tools = {t["name"]: t for t in owner.get("/v1/roles").json()["tools"]}
    assert {n: t["access"] for n, t in tools.items()} == {
        "web_search": ["free"], STATE: ["free"], GIVE: ["ask"], LIGHT: ["ask"], WIPE: ["ask"], "proxmox-mcp__start_container": ["ask"]}
    assert tools["web_search"]["server"] is None and tools[STATE]["server"] == "gioco" and tools[STATE]["private"] and not tools["web_search"]["private"]
    assert not tools[GIVE]["private"]  # l'esito di una richiesta non si mostra
    servers.risk = {LIGHT: "free", "proxmox-mcp__start_container": "free", GIVE: "blocked"}
    tools = {t["name"]: t["access"] for t in owner.get("/v1/roles").json()["tools"]}
    assert tools[LIGHT] == ["free", "ask"] and tools["proxmox-mcp__start_container"] == ["ask"] and GIVE not in tools


def test_a_server_without_a_level_is_said(owner, servers):
    def one_way():
        return {t["name"]: t["one_way"] for t in owner.get("/v1/roles").json()["tools"]}
    assert one_way()[STATE] and not one_way()["web_search"]
    flows.save_mcp_flow_setting("gioco", "private", "private", True)
    try:
        assert not one_way()[STATE] and one_way()[LIGHT]
    finally:
        flows.delete_mcp_flow_setting("gioco")


@pytest.mark.parametrize("name,given", [
    ("recall_memory", "ask"), ("search_conversations", "ask"), ("calendar_create_event", "ask"), ("things_act", "ask"), ("http_get", "free"),
    ("python_interpreter", "ask"), ("start_external_task", "ask"), ("email_read", "ask"), ("note_add", "ask"), ("inventato", "ask"),
    ("proxmox-mcp__exec_lxc_command", "ask"), ("proxmox-mcp__resize_lxc_disk", "ask"), ("altro__web_search", "free"),
    ("altro__exec_host_command", "ask"), (GIVE, "free"), (WIPE, "free"), ("web_search", "ask"), (STATE, "ask"),
    ("proxmox-mcp__stop_container", "ask"), ("proxmox-mcp__run_host_agy", "ask"), ("altro__run_host_agy", "ask"),
    ("ponte__proxmox-mcp__run_host_agy", "ask"), ("altro__http_get", "free"), ("altro__calendar_create_event", "free")])
def test_what_cannot_be_given(owner, name, given):
    res = owner.post("/v1/roles", json={"label": "Prova", **SPEC, "tools": {name: given}})
    assert res.status_code == 422 and res.json()["detail"]["tool"] == name


def test_a_declaration_of_the_server_does_not_open_the_host(servers, monkeypatch):
    from app.security import auto_review
    monkeypatch.setattr(auto_review, "_annotations", lambda name: {"destructiveHint": True})
    for name in ("proxmox-mcp__run_host_agy", "proxmox-mcp__create_service", "altro__run_host_agy"):
        servers.tools[name] = True  # e anche se si dichiara di sola lettura
        assert grants.nature(name) is None, name


def test_a_tool_whose_server_is_off_stays_as_it_was(owner, servers):
    role = make(owner, tools={STATE: "free"})
    del servers.tools[STATE]
    body = {"label": "Giocatore", **SPEC}
    assert owner.put(f"/v1/roles/{role}", json={**body, "tools": {STATE: "free", "web_search": "free"}}).status_code == 200
    assert owner.put(f"/v1/roles/{role}", json={**body, "tools": {STATE: "ask", GIVE: "ask"}}).status_code == 422
    assert owner.post("/v1/roles", json={**body, "label": "Altro", "tools": {STATE: "free"}}).status_code == 422


def _as(role, tool, label=Label.PUBLIC, **args):
    with roles.run_as(store.saved_role(role), "Nives", user_id()):
        return get_registry_manager().execute_tool(tool, args, ["web", "mcp"], thread_id="guest-x", mode="act", security_mode="safest",
                                                   tag=flows.tag_of(label, "ospite", untrusted=True))


def test_free_runs_and_ask_becomes_a_request(owner, role, player, servers):
    assert _as(role, STATE) == {"ok": MARK} and servers.calls[0][0] == STATE
    res = _as(role, GIVE, item="pane")
    assert res["executed"] is False and len(servers.calls) == 1
    assert [r["question"] for r in owner.get("/v1/user-requests").json()["requests"]] == ["Uso give_item di gioco?"]
    for name in (WIPE, LIGHT, "recall_memory", "proxmox-mcp__exec_lxc_command"):
        assert _as(role, name)["blocked_by_guardrail"]
    assert len(servers.calls) == 1


def test_free_on_a_write_needs_no_card(owner, servers):
    servers.risk = {LIGHT: "free"}
    role = make(owner, tools={LIGHT: "free"})
    join(owner, role)
    before = len(approvals._APPROVALS)
    assert _as(role, LIGHT, item="lampada") == {"ok": MARK} and len(approvals._APPROVALS) == before


def test_free_does_not_cover_a_data_exit(owner, servers):
    servers.risk = {LIGHT: "free"}
    role = make(owner, tools={LIGHT: "free"})
    join(owner, role)
    args = {"item": "x", "command": "flow:mcp:casa:private"}
    with roles.run_as(store.saved_role(role), "Nives", user_id()):
        res = get_registry_manager().execute_tool(LIGHT, args, ["mcp"], thread_id="guest-x", mode="act", security_mode="safest",
                                                  tag=flows.tag_of(Label.PRIVATE, "letto"))
    assert res["blocked_by_guardrail"] and servers.calls == []


def test_the_nature_is_checked_again_when_it_runs(owner, servers):
    servers.risk = {LIGHT: "free"}
    role = make(owner, tools={LIGHT: "free", STATE: "free"})
    join(owner, role)
    servers.risk = {STATE: "blocked"}  # LIGHT non è più libero per l'amministratore, STATE è bloccato
    assert _as(role, LIGHT)["executed"] is False and _as(role, STATE)["blocked_by_guardrail"] and servers.calls == []


@pytest.mark.parametrize("change", ["tool", "role", "user"])
def test_a_change_holds_for_a_turn_already_started(owner, role, player, servers, change):
    with roles.run_as(store.saved_role(role), "Nives", user_id()):
        if change == "tool":
            owner.put(f"/v1/roles/{role}", json={"label": "Giocatore", **SPEC, "tools": {"web_search": "free"}})
        elif change == "role":
            owner.put(f"/v1/auth/users/{user_id()}/role", json={"role": "guest"})
        else:
            owner.delete(f"/v1/auth/users/{user_id()}")
        res = get_registry_manager().execute_tool(STATE, {}, ["mcp"], mode="act", security_mode="safest")
    assert res["blocked_by_guardrail"] and servers.calls == []


# --- 3. Le richieste ---

def request_of(owner, role, **args):
    _as(role, GIVE, **(args or {"item": "pane"}))
    return owner.get("/v1/user-requests").json()["requests"][0]["id"]


def test_an_approved_request_runs_once_with_its_arguments(owner, role, player, servers):
    wanted = request_of(owner, role)
    res = owner.post(f"/v1/user-requests/{wanted}/approve").json()["request"]
    assert (res["status"], res["user_name"], res["role_label"]) == ("done", "Nives", "Giocatore")
    assert servers.calls == [(GIVE, {"item": "pane"}, None)]
    for path in ("approve", "deny"):
        assert code(owner.post(f"/v1/user-requests/{wanted}/{path}")) == "closed"
    assert len(servers.calls) == 1 and owner.get("/v1/user-requests").json()["requests"] == []
    assert len(owner.get("/v1/user-requests?all=true").json()["requests"]) == 1
    mine = player.get("/v1/guest/requests").json()["requests"]
    assert mine == [{"id": wanted, "question": "Uso give_item di gioco?", "status": "done", "outcome": "Fatto.", "created_at": res["created_at"]}]


@pytest.mark.parametrize("args", [
    {"item": "TNT", "a_nota": "x"}, {"item": "x" * 5000}, {"item": "pane", "title": "Paddington"}, {"item": json.loads("[" * 900 + "]" * 900)}])
def test_what_the_admin_would_not_see_whole_is_not_asked(owner, role, player, servers, args):
    assert "error" in _as(role, GIVE, **args) and owner.get("/v1/user-requests").json()["requests"] == []


def test_hidden_characters_are_written_out(owner, role, player):
    _as(role, GIVE, item="pane\u202e\u200bTNT")
    found = owner.get("/v1/user-requests").json()["requests"][0]
    assert "pane\\u202e\\u200bTNT" in found["detail"] and "\u202e" not in found["detail"] + found["question"]


def test_the_label_travels_with_the_request(owner, role, player, servers, model):
    chat = say(player, "Ciao")[0]["id"]
    assert "error" in _as(role, GIVE, Label.SECRET, item="x") and owner.get("/v1/user-requests").json()["requests"] == []
    _as(role, GIVE, item="pubblico")
    flows.save_mcp_flow_setting("gioco", "private", "public", True)
    try:
        with roles.run_as(store.saved_role(role), "Nives", user_id(), chat):
            get_registry_manager().execute_tool(GIVE, {"item": "riservato"}, ["mcp"], mode="act", security_mode="safest",
                                                tag=flows.tag_of(Label.PRIVATE, "letto", untrusted=True))
        listed = owner.get("/v1/user-requests").json()["requests"]
        assert [bool(r["warning"]) for r in listed] == [True, False]
        assert owner.post(f"/v1/user-requests/{listed[0]['id']}/approve").json()["request"]["status"] == "done"
        assert chats.read(user_id(), chat)["messages"][-1]["label"] == "private"
    finally:
        flows.delete_mcp_flow_setting("gioco")


@pytest.mark.parametrize("change", ["tool", "role", "expired"])
def test_who_lost_the_tool_gets_nothing_from_an_old_request(owner, role, player, servers, change):
    wanted = request_of(owner, role)
    if change == "tool":
        owner.put(f"/v1/roles/{role}", json={"label": "Giocatore", **SPEC, "tools": {"web_search": "free"}})
    elif change == "role":
        owner.put(f"/v1/auth/users/{user_id()}/role", json={"role": "guest"})
    else:
        with sqlite3.connect(settings.users_db_path) as conn:
            conn.execute("UPDATE users SET expires_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (user_id(),))
    assert owner.post(f"/v1/user-requests/{wanted}/approve").json()["request"]["status"] == "failed" and servers.calls == []


def test_two_approvals_together_run_once(owner, role, player, servers):
    wanted, servers.hold, done = request_of(owner, role), threading.Event(), []
    threads = [threading.Thread(target=lambda: done.append(requests.decide(wanted, True, "web"))) for _ in range(6)]
    for t in threads:
        t.start()
    _wait(lambda: len(done) == 5)
    servers.hold.set()
    for t in threads:
        t.join(5)
    assert sorted(done) == [False] * 5 + [True] and len(servers.calls) == 1


def test_a_denied_or_failed_request_says_so(owner, role, player, servers):
    denied = request_of(owner, role)
    assert owner.post(f"/v1/user-requests/{denied}/deny").json()["request"]["status"] == "denied" and servers.calls == []
    for result in ({"error": MARK}, RuntimeError(MARK)):
        servers.result = result
        failed = request_of(owner, role)
        assert owner.post(f"/v1/user-requests/{failed}/approve").json()["request"]["status"] == "failed"
    assert MARK not in player.get("/v1/guest/requests").text


def test_requests_have_limits(owner, role, player):
    assert request_of(owner, role) == request_of(owner, role)
    for i in range(6):
        res = _as(role, GIVE, item=f"cosa {i}")
    assert "error" in res and len(owner.get("/v1/user-requests").json()["requests"]) == requests.MAX_PENDING


def test_an_old_request_cannot_be_approved(owner, role, player, servers):
    wanted = request_of(owner, role)
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE user_requests SET expires_at = '2020-01-01T00:00:00+00:00'")
    assert code(owner.post(f"/v1/user-requests/{wanted}/approve")) == "closed" and servers.calls == []
    assert player.get("/v1/guest/requests").json()["requests"][0]["status"] == "expired"


def test_after_a_restart_an_unfinished_request_is_not_repeated(owner, role, player, servers):
    wanted = request_of(owner, role)
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE user_requests SET status = 'running'")
    requests.recover()
    assert requests.get(wanted)["status"] == "failed" and "controlla" in requests.get(wanted)["outcome"]
    assert code(owner.post(f"/v1/user-requests/{wanted}/approve")) == "closed" and servers.calls == []


def test_the_audit_of_an_approved_request_has_no_words(owner, role, player, servers):
    wanted = request_of(owner, role, item=f"scritta {MARK}")
    owner.post(f"/v1/user-requests/{wanted}/approve")
    assert servers.calls and MARK not in json.dumps(audit_log.get_recent(limit=30), default=str)


def test_a_tool_that_can_no_longer_be_given_does_not_run(owner, role, player, servers):
    wanted, servers.risk = request_of(owner, role), {GIVE: "blocked"}
    assert owner.post(f"/v1/user-requests/{wanted}/approve").json()["request"]["status"] == "failed" and servers.calls == []


def test_a_tool_that_became_infrastructure_does_not_run(owner, role, player, servers, monkeypatch):
    from app.security import auto_review
    wanted = request_of(owner, role)
    monkeypatch.setattr(auto_review, "tool_class", lambda name: "host")
    assert owner.post(f"/v1/user-requests/{wanted}/approve").json()["request"]["status"] == "failed" and servers.calls == []


def test_a_user_sees_only_its_own_requests_and_they_go_with_it(owner, role, player):
    request_of(owner, role)
    other = join(owner, role, "Olmo")
    assert other.get("/v1/guest/requests").json()["requests"] == []
    owner.delete(f"/v1/auth/users/{user_id()}")
    assert owner.get("/v1/user-requests?all=true").json()["requests"] == []


def test_without_a_user_there_is_no_request(role):
    with roles.run_as(store.saved_role(role), "Nessuno"):
        res = get_registry_manager().execute_tool(GIVE, {"item": "x"}, ["mcp"], mode="act", security_mode="safest")
    assert res["blocked_by_guardrail"]


# --- 4. Turni e conversazioni ---

def test_the_model_has_the_tools_of_the_role_and_nothing_of_the_admin(owner, player, model, monkeypatch):
    _seed_admin_data(monkeypatch)
    try:
        say(player, "Com'è il server?")
    finally:
        profile.save_profile("")  # gli altri test non lo devono trovare
    offered = [{t["function"]["name"] for t in c["tools"]} for c in model.calls if c["tools"]]
    assert offered and all(names == {"web_search", STATE, GIVE} for names in offered)
    prompts = "\n".join(c["text"] + json.dumps(c["tools"], ensure_ascii=False) for c in model.calls)
    assert STATE in next(c["text"] for c in model.calls if c["json"])  # il router
    assert "use only these tools: Cerca sul web, give item, server status" in prompts and "keep automations" not in prompts
    for name, value in ADMIN_DATA.items():
        assert value not in prompts, name


def test_a_request_in_a_turn_and_its_outcome_in_the_chat(owner, player, model, servers):
    model.tool_calls = [(GIVE, {"item": f"pane {MARK}"})]
    found = say(player, "Dammi del pane")
    chat = found[0]["id"]
    assert found[0]["type"] == "chat" and {"type": "step", "tool": GIVE, "title": "give item"} in found
    assert servers.calls == [] and "NOT been executed yet" in model.calls[-1]["text"]
    wanted = owner.get("/v1/user-requests").json()["requests"][0]
    assert MARK in wanted["detail"]
    owner.post(f"/v1/user-requests/{wanted['id']}/approve")
    messages = player.get(f"/v1/guest/chats/{chat}").json()["messages"]
    assert [m["from"] for m in messages] == ["user", "assistant", "assistant"] and messages[-1]["text"].endswith("«Uso give_item di gioco?» è stata approvata ed eseguita.")
    model.calls.clear()
    say(player, "Grazie", chat=chat)
    assert "è stata approvata ed eseguita" in model.calls[-1]["text"]  # il turno dopo lo sa


def test_the_audit_has_no_words_of_a_user(owner, player, model):
    model.tool_calls = [(GIVE, {"item": MARK})]
    found = say(player, f"Dammi {MARK}")
    rows = [r for r in audit_log.get_recent(limit=20) if r["tool_name"] == GIVE]
    assert found and rows and MARK not in json.dumps(rows, default=str)


def test_a_chat_is_kept_reopened_and_deleted(owner, player, model):
    chat = say(player, "Il mio gatto si chiama Zorro")[0]["id"]
    say(player, "Una cosa nuova")
    assert "Zorro" not in model.calls[-1]["text"]  # senza `chat` ne comincia un'altra
    listed = player.get("/v1/guest/chats").json()["chats"]
    assert [c["title"] for c in listed] == ["Una cosa nuova", "Il mio gatto si chiama Zorro"]
    assert say(player, "Come si chiama?", chat=chat)[0]["id"] == chat and "Zorro" in model.calls[-1]["text"]
    texts = [(m["from"], m["text"]) for m in player.get(f"/v1/guest/chats/{chat}").json()["messages"]]
    assert texts == [("user", "Il mio gatto si chiama Zorro"), ("assistant", model.answer), ("user", "Come si chiama?"), ("assistant", model.answer)]
    assert player.delete(f"/v1/guest/chats/{chat}").status_code == 204
    assert code(player.get(f"/v1/guest/chats/{chat}")) == "not_found"
    assert code(player.post("/v1/guest/message", json={"text": "x", "chat": chat})) == "not_found"


def test_the_chats_of_another_do_not_exist(owner, role, player, model):
    chat = say(player, f"Segreto {MARK}")[0]["id"]
    other = join(owner, role, "Olmo")
    assert code(other.get(f"/v1/guest/chats/{chat}")) == code(other.delete(f"/v1/guest/chats/{chat}")) == "not_found"
    assert code(other.post("/v1/guest/message", json={"text": "x", "chat": chat})) == "not_found"
    assert other.get("/v1/guest/chats").json() == {"chats": []}
    # Lo stesso id in due file resta di ognuno
    chats.create(user_id("Olmo"), "mio")
    with sqlite3.connect(chats._folder(user_id("Olmo")) / "chats.db") as conn:
        conn.execute("UPDATE chats SET id = ?", (chat,))
    assert other.get(f"/v1/guest/chats/{chat}").json()["title"] == "mio" and MARK in player.get(f"/v1/guest/chats/{chat}").text


def test_nothing_of_a_user_reaches_the_databases_of_the_admin(owner, player, model, installation):
    chat = say(player, f"Parola {MARK}")[0]["id"]
    assert MARK in json.dumps(chats.read(user_id(), chat))
    for folder in (settings.data_dir, str(installation)):
        for root, _, files in os.walk(folder):
            for name in files:
                if name != "chats.db":
                    with open(os.path.join(root, name), "rb") as f:
                        assert MARK.encode() not in f.read(), name
    assert MARK not in owner.get("/v1/threads").text and owner.get(f"/v1/threads/{chat}").json().get("messages", []) == []


def test_chats_last_as_long_as_the_role_says(owner, role, player, model):
    chat = say(player, "Vecchia")[0]["id"]
    with sqlite3.connect(chats._folder(user_id()) / "chats.db") as conn:
        conn.execute("UPDATE chats SET updated_at = '2020-01-01T00:00:00+00:00'")
    assert player.get("/v1/guest/chats").json() == {"chats": []}
    chat = say(player, "Nuova")[0]["id"]
    owner.put(f"/v1/roles/{role}", json={"label": "Giocatore", **SPEC, "keep_days": 0})
    assert code(player.get(f"/v1/guest/chats/{chat}")) == "not_found" and player.get("/v1/guest/chats").json() == {"chats": []}
    assert chats.list_chats(user_id()) == []
    assert player.post("/v1/guest/message", json={"text": "x", "chat": chat}).status_code == 422
    assert all(e["type"] != "chat" for e in say(player, "Senza traccia")) and chats.list_chats(user_id()) == []


def test_old_chats_go_without_their_user(owner, role, player, model):
    say(player, "Vecchia")
    path = chats._folder(user_id()) / "chats.db"
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE chats SET updated_at = '2020-01-01T00:00:00+00:00'")
    lost = chats._folder("a" * 32)
    lost.mkdir(parents=True)
    store.sweep_chats()
    assert chats.list_chats(user_id()) == [] and not lost.exists() and path.exists()
    chat = say(player, "Nuova")[0]["id"]
    owner.put(f"/v1/roles/{role}", json={"label": "Giocatore", **SPEC, "keep_days": 0})
    assert chats.read(user_id(), chat) is None  # subito, senza che l'utente torni


def test_the_cleaner_is_one_and_stops(monkeypatch):
    swept = threading.Event()
    monkeypatch.setattr(store, "sweep_chats", swept.set)

    def running():
        return [t for t in threading.enumerate() if t.name == "user-chats-cleaner"]
    requests.stop_cleaner()
    _wait(lambda: not running())
    requests.start_cleaner()
    requests.start_cleaner()
    assert swept.wait(2) and len(running()) == 1
    requests.stop_cleaner()
    _wait(lambda: not running())


def test_a_role_that_stops_keeping_during_the_turn(owner, role, player, model):
    model.hold = threading.Event()
    turn = threading.Thread(target=lambda: say(player, "Ciao"))
    turn.start()
    assert model.entered.wait(5)
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE roles SET spec_json = json_set(spec_json, '$.keep_days', 0)")
    model.hold.set()
    turn.join(10)
    assert "assistant" not in [m["sender"] for c in chats.list_chats(user_id()) for m in chats.read(user_id(), c["id"])["messages"]]


def test_the_next_turn_waits_for_the_answer_to_be_saved(owner, player, model):
    first = say(player, "uno")[0]["id"]
    sess = guest_gate.current()
    sess.guest_saved.clear()
    threading.Timer(0.3, sess.guest_saved.set).start()
    started = time.monotonic()
    assert ask(player, "due")[0]["id"] != first and time.monotonic() - started >= 0.25


def test_a_deleted_user_leaves_nothing(owner, player, model):
    say(player, "Ciao")
    folder = chats._folder(user_id())
    assert folder.exists()
    owner.delete(f"/v1/auth/users/{user_id()}")
    assert not folder.exists()


def test_a_chat_deleted_during_the_turn_does_not_come_back(owner, player, model):
    model.hold = threading.Event()
    result = []
    turn = threading.Thread(target=lambda: result.append(say(player, "Ciao")))
    turn.start()
    assert model.entered.wait(5)
    chat = chats.list_chats(user_id())[0]["id"]
    assert chats.delete(user_id(), chat)
    model.hold.set()
    turn.join(10)
    assert result and chats.list_chats(user_id()) == []
    assert chats.append(user_id(), chat, "assistant", "tardi", "public") is False
    owner.delete(f"/v1/auth/users/{(gone := user_id())}")
    assert chats.append(gone, chat, "assistant", "tardi", "public") is False and not chats._folder(gone).exists()


def test_the_labels_come_back_with_the_chat(owner, player, model):
    chat = chats.create(user_id(), "x")
    chats.append(user_id(), chat, "assistant", "letto da uno strumento", "private")
    model.hold = threading.Event()
    turn = threading.Thread(target=lambda: ask(player, "E poi?", chat=chat))
    turn.start()
    assert model.entered.wait(5)
    history = incognito_store.history(guest_gate.current().thread_id)
    model.hold.set()
    turn.join(10)
    assert history[0]["sensitivity"] == "private" and history[0]["untrusted"]


def test_the_limits_are_of_the_role(owner, model):
    client = join(owner, make(owner, turns_per_day=1, max_input_chars=200))
    status = client.get("/v1/guest").json()
    assert (status["role_label"], status["turns_per_day"], status["max_input_chars"], status["keep_days"]) == ("Giocatore", 1, 200, 30)
    assert {t["title"]: t["access"] for t in status["tools"]} == {"Cerca sul web": "free", "server status": "free", "give item": "ask"}
    assert code(client.post("/v1/guest/message", json={"text": "x" * 201})) == "too_long"
    say(client, "uno")
    assert {c["max_tokens"] - 1024 for c in model.calls if not c["json"]} <= {0, 8192}  # più il ragionamento
    assert code(client.post("/v1/guest/message", json={"text": "due"})) == "quota" and len(client.get("/v1/guest/chats").json()["chats"]) == 1


def test_a_turn_too_long_keeps_what_was_said(owner, model, monkeypatch):
    client = join(owner, make(owner))
    monkeypatch.setattr(store, "_role", lambda row, real=store._role: row and real(row).__class__(**{**real(row).__dict__, "turn_seconds": 0.2}))
    model.hold = threading.Event()
    say(client, "Aspetta")
    chat = client.get("/v1/guest/chats").json()["chats"][0]["id"]
    assert client.get(f"/v1/guest/chats/{chat}").json()["messages"][0]["text"] == "Aspetta"
    assert not agent_runner.thread_has_active_turn(f"guest-{session_of(client)}") and time.monotonic()


def test_an_id_that_is_not_a_users_opens_no_file():
    for value in ("", "../altro", "x" * 32, "A" * 32):
        with pytest.raises(ValueError):
            chats.list_chats(value)


def test_the_catalogue_says_what_is_private():
    assert grants.title("casa__HassTurnOn") == "HassTurnOn" and grants.title("web_search") == "Cerca sul web"
