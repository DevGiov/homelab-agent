"""Argomenti legati all'utente (docs/users/U6_FIXED_ARGS_CONTRACT.md): uno strumento che vale solo per chi lo chiede."""
# ruff: noqa: F811
import json
import sqlite3
import threading

import pytest

from app.core.config import settings
from app.registry.manager import get_registry_manager
from app.security import flows
from app.users import roles, store
from tests.test_guest import installation, model, owner  # noqa: F401
from tests.test_login import PASSWORD, browser
from tests.test_user_roles import GIVE, STATE, _wait, code, join, make, say, servers, user_id  # noqa: F401

SCHEMA = {"type": "object", "required": ["player", "item"], "properties": {
    "player": {"type": "string", "description": "who gets it"}, "item": {"type": "string"}, "count": {"type": "integer"},
    "slot": {"type": "string", "enum": ["hand", "bag"]}}}


@pytest.fixture(autouse=True)
def game(servers):
    servers.schema = {n: json.loads(json.dumps(SCHEMA)) for n in (GIVE, STATE)}
    plain = servers.get_tools
    servers.get_tools = lambda: [{**t, "parameters": servers.schema.get(t["name"], t["parameters"])} for t in plain()]
    return servers


@pytest.fixture
def role(owner):
    return make(owner, fixed={GIVE: "player"})


@pytest.fixture
def player(owner, role):
    client = join(owner, role)
    assert named(owner, "Nives_7").status_code == 200
    return client


def named(owner, game_name, user="Nives"):
    return owner.put(f"/v1/auth/users/{user_id(user)}/game-name", json={"game_name": game_name})


def spec(owner, role, **changes):
    found = next(r for r in owner.get("/v1/roles").json()["roles"] if r["id"] == role)
    return {**{k: v for k, v in found.items() if k not in ("id", "builtin", "users")}, **changes}


def call(tool=GIVE, user="Nives", **args):
    """Una chiamata del modello nel turno di un utente, con il ruolo di adesso."""
    who = store.by_name(user)
    with roles.run_as(who.own_role(), user, who.id):
        return get_registry_manager().execute_tool(tool, args, ["web", "mcp"], thread_id="guest-x", mode="act", security_mode="safest",
                                                   tag=flows.tag_of("public", "utente", untrusted=True))


def waiting(owner):
    return owner.get("/v1/user-requests").json()["requests"]


# --- Dati ---

def test_the_admin_ties_an_argument_and_names_a_user(owner, role, player):
    body = owner.get("/v1/roles").json()
    assert next(r for r in body["roles"] if r["id"] == role)["fixed"] == {GIVE: "player"}
    assert next(r for r in body["roles"] if r["id"] == "guest")["fixed"] == {}
    tools = {t["name"]: t["text_args"] for t in body["tools"]}
    assert tools[GIVE] == ["item", "player"] and tools["web_search"] == []  # non i numeri, non gli elenchi chiusi
    assert [u["game_name"] for u in owner.get("/v1/auth/users").json()["users"]] == [None, "Nives_7"]


@pytest.mark.parametrize("fixed", [{GIVE: "count"}, {GIVE: "slot"}, {GIVE: "nessuno"}, {GIVE: "Player"}, {"gioco__altro": "player"},
                                   {"web_search": "query"}])
def test_what_cannot_be_tied(owner, role, fixed):
    res = owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed=fixed))
    assert res.status_code == 422 and code(res) == "bad_fixed" and res.json()["detail"]["tool"] in fixed


def test_a_server_that_is_off_keeps_its_ties(owner, role, game):
    del game.tools[GIVE]
    assert owner.put(f"/v1/roles/{role}", json=spec(owner, role)).status_code == 200
    assert code(owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={GIVE: "item"}))) == "bad_fixed"


def test_game_names(owner, role, player):
    other = {"name": "Oreste", "password": PASSWORD, "expires_in_days": None, "role": role}
    assert code(owner.post("/v1/auth/users", json={**other, "game_name": "NIVES_7"})) == "name_taken"
    assert owner.post("/v1/auth/users", json={**other, "game_name": "Oreste"}).json()["user"]["game_name"] == "Oreste"
    assert code(named(owner, "nives_7", "Oreste")) == "name_taken"
    assert named(owner, "nives_7").status_code == 200  # il suo, scritto diverso
    assert named(owner, ".Nives_7").json()["user"]["game_name"] == ".Nives_7"  # da Bedrock
    for bad in ("", "a b", "x" * 33, "@a", "a\n", "a;op", 'a"', ".", "..a", "a.b", "a."):
        assert named(owner, bad).status_code == 422
    assert named(owner, None).json()["user"]["game_name"] is None
    assert named(owner, None, "Oreste").status_code == 200  # senza nome si può essere in tanti


def test_only_the_admin_names(owner, player):
    path = f"/v1/auth/users/{user_id()}/game-name"
    assert player.put(path, json={"game_name": "Altro"}).status_code == 403
    assert browser().put(path, json={"game_name": "Altro"}).status_code == 401
    assert store.by_name("Nives").game_name == "Nives_7"


def test_a_database_of_before_opens(tmp_path):
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("DROP INDEX users_game_name")
        conn.execute("ALTER TABLE users DROP COLUMN game_name")
    store.init_db()
    store.init_db()
    assert store.create_guest("Nives", PASSWORD, None, game_name="N").game_name == "N"


# --- Regole ---

def test_the_model_does_not_see_the_argument_and_the_server_fills_it(owner, role, player, model, game):
    owner.put(f"/v1/roles/{role}", json=spec(owner, role, tools={GIVE: "ask", STATE: "free"}, fixed={GIVE: "player", STATE: "player"}))
    model.tool_calls = [(STATE, {"item": "x"}), (GIVE, {"item": "pane"})]
    say(player, "Dammi del pane")
    for tool in (t["function"] for c in model.calls for t in c["tools"] or []):
        assert set(tool["parameters"]["properties"]) == {"item", "count", "slot"} and tool["parameters"]["required"] == ["item"]
        assert "player" not in json.dumps(tool) and "acts on Nives_7" in tool["description"]
    assert [c[:2] for c in game.calls] == [(STATE, {"item": "x", "player": "Nives_7"})]
    [wanted] = waiting(owner)
    assert '"player": "Nives_7"' in wanted["detail"]
    owner.post(f"/v1/user-requests/{wanted['id']}/approve")
    assert game.calls[-1][:2] == (GIVE, {"item": "pane", "player": "Nives_7"})


@pytest.mark.parametrize("args", [{"player": "Oreste"}, {"player": "Nives_7"}, {"Player": "Oreste"}, {"PLAYER": ""}, {"player": None},
                                  {"player": ["Oreste"]}, {"player ": "Oreste"}, {"target": "Oreste"}, {"\u0440layer": "Oreste"}])
@pytest.mark.parametrize("access", ["free", "ask"])
def test_the_model_never_names_it(owner, role, player, game, args, access):
    game.risk[GIVE] = "free"
    owner.put(f"/v1/roles/{role}", json=spec(owner, role, tools={GIVE: access}))
    assert "acts only on the person" in call(item="pane", **args)["error"]
    assert game.calls == [] and waiting(owner) == []


def test_another_argument_does_not_reach_who_approves_nor_the_server(owner, role, player, game):
    assert "error" in call(item="pane", target={"player": "Oreste"}) and waiting(owner) == [] and game.calls == []


def test_without_a_name_the_tool_is_not_there(owner, role, model, game):
    client = join(owner, role)
    say(client, "Dammi del pane")
    assert all(GIVE not in json.dumps(c["tools"]) and "give item" not in c["text"] for c in model.calls)
    assert "Give item" not in client.get("/v1/guest").text and "give item" not in client.get("/v1/guest").text
    assert "not available" in call(item="pane")["error"] and waiting(owner) == []


def test_two_users_each_get_their_own(owner, role, player, game):
    join(owner, role, "Oreste")
    named(owner, "Oreste_9", "Oreste")
    call(item="pane")
    call(item="pane", user="Oreste")
    assert sorted(json.loads(w["detail"])["player"] for w in waiting(owner)) == ["Nives_7", "Oreste_9"]


@pytest.mark.parametrize("change", ["renamed", "unnamed", "swapped", "tied_elsewhere"])
def test_an_old_request_does_not_go_to_another(owner, role, player, game, change):
    call(item="pane")
    [wanted] = waiting(owner)
    if change == "renamed":
        named(owner, "Nives_8")
    elif change == "unnamed":
        named(owner, None)
    elif change == "swapped":  # il nome di prima ora è di un altro
        named(owner, "Nives_8")
        join(owner, role, "Oreste")
        named(owner, "Nives_7", "Oreste")
    else:
        owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={GIVE: "item"}))
    assert owner.post(f"/v1/user-requests/{wanted['id']}/approve").json()["request"]["status"] == "failed" and game.calls == []


def test_a_request_born_before_the_tie_fails_too(owner, player, role, game):
    owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={}))
    call(item="pane", player="Oreste")
    [wanted] = waiting(owner)
    owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={GIVE: "player"}))
    assert owner.post(f"/v1/user-requests/{wanted['id']}/approve").json()["request"]["status"] == "failed" and game.calls == []


@pytest.mark.parametrize("change", ["renamed", "unnamed", "tied", "schema"])
def test_a_change_holds_for_a_turn_already_started(owner, role, player, model, game, change):
    if change == "tied":
        owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={}))
    model.hold, model.tool_calls = threading.Event(), [(GIVE, {"item": "pane", **({"player": "Oreste"} if change == "tied" else {})})]
    turn = threading.Thread(target=lambda: say(player, "Dammi del pane"))
    turn.start()
    assert model.entered.wait(5)
    if change == "renamed":
        named(owner, "Nives_8")
    elif change == "unnamed":
        named(owner, None)
    elif change == "tied":
        owner.put(f"/v1/roles/{role}", json=spec(owner, role, fixed={GIVE: "player"}))
    else:
        del game.schema[GIVE]["properties"]["player"]
    model.hold.set()
    turn.join(10)
    found = [json.loads(w["detail"])["player"] for w in waiting(owner)]
    assert found == (["Nives_8"] if change == "renamed" else []) and game.calls == []


def test_the_admin_is_not_tied(owner, role, player, game):
    tools = {t["name"]: t for t in get_registry_manager().get_tools_for_mode(["mcp"])}
    assert "player" in tools[GIVE]["parameters"]["properties"]  # lo schema di tutti non è cambiato
