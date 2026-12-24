"""Impostazioni modificabili dalla Web UI, fase R3 (docs/settings/RUNTIME_SETTINGS_DESIGN.md, 12): indirizzo e chiave del
server MCP predefinito.

La chiave legata al suo indirizzo, le conferme, la revoca di ciò che era stato scelto per il server di prima, il catalogo
dopo un cambio, la prova di connessione. Nessuna rete: i server MCP sono finti."""
import json
import logging
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.core import runtime_settings as rs
from app.core.config import Settings, settings
from app.mcp import client as client_module
from app.mcp import config as mcp_config
from app.mcp import hub as hub_module
from app.mcp import store
from app.mcp.store import MCPServer, ToolSetting
from app.observability import health
from app.security import flows, permissions

KEY = "chiave-di-prova-per-le-api"
ENV_URL = "http://meta.example.test:12008/mcp"
NEW_URL = "http://nuovo.example.test/mcp"
THIRD_URL = "http://terzo.example.test/mcp"
EXTRA_URL = "http://creative.example.test/mcp"
ENV_KEY = "sk_mt_dal_env_0123456789"
UI_KEY = "sk_mt_dalla_ui_abcdefghij"

SERVERS: dict = {}
CLIENTS: list = []


class FakeClient:
    """Un server MCP per indirizzo; ogni richiesta registra con quale chiave è arrivata."""

    def __init__(self, url: str, api_key: str = ""):
        self.url, self.api_key, self.closed = url, api_key, threading.Event()
        CLIENTS.append(self)

    def list_tools(self):
        server = SERVERS.get(self.url, {"down": True})
        server.setdefault("seen", []).append(self.api_key)
        if server.get("during"):
            server.pop("during")()
        if server.get("down"):
            raise RuntimeError("server irraggiungibile")
        return [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}, "annotations": {}}
                for n in server["tools"]]

    def call_tool(self, name, arguments):
        SERVERS[self.url].setdefault("calls", []).append((name, self.api_key))
        return {"ok": name}

    def close(self):
        self.closed.set()


def _wipe():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        conn.execute("DELETE FROM runtime_settings WHERE section = 'metamcp'")
        conn.execute("DELETE FROM mcp_flow_settings")
    with sqlite3.connect(settings.mcp_db_path) as conn:
        for table in ("mcp_tool_settings", "mcp_servers"):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                conn.execute(f"DELETE FROM {table}")
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        conn.execute("DELETE FROM tool_permissions")
    with permissions._session_lock:
        permissions._SESSION_PERMISSIONS.clear()
    store._invalidate_tool_settings()
    hub_module.get_mcp_hub.cache_clear()


class Env:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch

    def set(self, attr, value):
        self.monkeypatch.setattr(settings, attr, value)
        settings.__pydantic_fields_set__.add(attr)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """Un `.env` con `ENV_URL` e `ENV_KEY`, qualunque sia quello della macchina."""
    rs.init_db()
    saved_set = settings.__pydantic_fields_set__
    object.__setattr__(settings, "__pydantic_fields_set__", set(saved_set))
    e = Env(monkeypatch)
    e.set("metamcp_url", ENV_URL)
    e.set("metamcp_api_key", ENV_KEY)
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    SERVERS.clear()
    CLIENTS.clear()
    SERVERS[ENV_URL] = {"tools": ["proxmox-mcp__list_containers", "proxmox-mcp__stop_container"]}
    SERVERS[NEW_URL] = {"tools": ["altro__leggi"]}
    SERVERS[THIRD_URL] = {"tools": ["terzo__leggi"]}
    SERVERS[EXTRA_URL] = {"tools": ["app_command"]}
    monkeypatch.setattr(hub_module, "MCPClient", FakeClient)
    _wipe()
    yield e
    _wipe()
    object.__setattr__(settings, "__pydantic_fields_set__", saved_set)


@pytest.fixture
def client():
    return TestClient(api, headers={"X-API-Key": KEY})


def _get(client):
    res = client.get("/v1/settings/metamcp")
    assert res.status_code == 200, res.text
    return res.json()


_UNSET = object()


def _patch(client, url=_UNSET, key=_UNSET, confirm=None):
    body = {}
    if url is not _UNSET:
        body["fields"] = {"url": url}
    if key is not _UNSET:
        body["secrets"] = {"api_key": key}
    if confirm is not None:
        body["confirm"] = confirm
    return client.patch("/v1/settings/metamcp", json=body)


def _move(client, url=NEW_URL, key=UI_KEY):
    res = _patch(client, url, key, confirm=True)
    assert res.status_code == 200, res.text
    return res.json()


def _code(res):
    return res.json()["detail"]["code"]


def _rows():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        return dict(conn.execute("SELECT key, value_json FROM runtime_settings WHERE section = 'metamcp'").fetchall())


def _builtin():
    server = store.builtin_server()
    return (server.url, server.token) if server else None


def _catalog():
    return sorted(t["name"] for t in hub_module.get_mcp_hub().tools(include_disabled=True))


def _sent_keys(url):
    return SERVERS[url].get("seen", [])


# --- Valori di base ---------------------------------------------------------------------------------

def test_the_env_values_are_the_base(client):
    body = _get(client)
    assert body["url"] == {"value": ENV_URL, "source": "env"}
    assert body["secrets"] == {"api_key": {"set": True, "source": "env"}}
    assert body["status"] == {"ok": True, "tool_count": 2, "error": None, "key_withheld": False}
    assert body["can_store_secrets"] is True
    assert _builtin() == (ENV_URL, ENV_KEY)


def test_without_an_env_value_the_default_is_the_base(client, env):
    for attr in ("metamcp_url", "metamcp_api_key"):
        env.monkeypatch.setattr(settings, attr, Settings.model_fields[attr].default)
        settings.__pydantic_fields_set__.discard(attr)
    body = _get(client)
    assert body["url"] == {"value": Settings.model_fields["metamcp_url"].default, "source": "default"}
    assert body["secrets"] == {"api_key": {"set": False, "source": None}}


def test_the_ui_values_are_used_by_every_reader(client, monkeypatch):
    _move(client)
    assert _builtin() == (NEW_URL, UI_KEY)
    assert [t.url for t in health.targets() if t.service == "mcp:metamcp"] == [NEW_URL]
    server = client.get("/v1/mcp/servers").json()[0]
    assert (server["url"], server["has_token"], server["builtin"]) == (NEW_URL, True, True)

    pinged = []

    async def get(self, url, **kwargs):
        pinged.append((str(url), kwargs.get("headers")))
        raise OSError("niente rete")

    monkeypatch.setattr("httpx.AsyncClient.get", get)
    assert client.get("/v1/status").status_code == 200
    assert ("http://nuovo.example.test", None) in pinged
    assert not any("meta.example.test" in url for url, _ in pinged)

    assert hub_module.get_mcp_hub().call_tool("altro__leggi", {}) == {"ok": "altro__leggi"}
    assert SERVERS[NEW_URL]["calls"] == [("altro__leggi", UI_KEY)]


def test_without_an_address_there_is_no_default_server(client, monkeypatch):
    res = _patch(client, "")  # nessuna conferma: nessuno riceve niente
    assert res.status_code == 200, res.text
    assert res.json()["status"] == {"ok": None, "tool_count": 0, "error": None, "key_withheld": False}
    assert store.builtin_server() is None and store.get_server("metamcp") is None
    assert client.get("/v1/mcp/servers").json() == [] and _catalog() == []
    assert not [t for t in health.targets() if t.service.startswith("mcp:")]
    assert client.post("/v1/mcp/servers/metamcp/test").status_code == 404
    assert client.post("/v1/mcp/servers", json={"id": "metamcp", "name": "x", "url": EXTRA_URL}).status_code == 409

    async def get(self, url, **kwargs):
        raise OSError("niente rete")

    monkeypatch.setattr("httpx.AsyncClient.get", get)
    assert [s["name"] for s in client.get("/v1/status").json()["services"]] == ["llamacpp"]


def test_the_default_server_is_not_edited_from_the_server_routes(client):
    assert client.put("/v1/mcp/servers/metamcp", json={"name": "x", "url": NEW_URL}).status_code == 400
    assert client.delete("/v1/mcp/servers/metamcp").status_code == 400
    assert _builtin() == (ENV_URL, ENV_KEY)


@pytest.mark.parametrize("url", ["ftp://x", "meta", 3, "http://"])
def test_an_invalid_address_is_422(client, url):
    assert _patch(client, url, UI_KEY, confirm=True).status_code == 422
    assert _rows() == {}


@pytest.mark.parametrize("key", ["", "con spazi", "a\nb", "chiavè", 7])
def test_an_invalid_key_is_422_and_is_not_repeated(client, key):
    res = _patch(client, key=key)
    assert res.status_code == 422 and (not isinstance(key, str) or not key or key not in res.text)
    assert _rows() == {}


# --- La chiave è legata al suo indirizzo --------------------------------------------------------------

@pytest.mark.parametrize("key", [_UNSET, None])
def test_the_env_key_does_not_follow_a_new_address(client, key):
    res = _patch(client, NEW_URL, key, confirm=True)
    assert res.status_code == 409 and _code(res) == "secret_required"
    assert ENV_KEY not in res.text
    assert _rows() == {} and _builtin() == (ENV_URL, ENV_KEY) and _sent_keys(NEW_URL) == []


def test_a_new_address_with_its_key_is_saved(client):
    body = _move(client)
    assert body["url"] == {"value": NEW_URL, "source": "ui"}
    assert body["secrets"] == {"api_key": {"set": True, "source": "ui"}}
    assert body["status"]["ok"] is True
    assert _sent_keys(NEW_URL) == [UI_KEY]
    assert UI_KEY not in json.dumps(body) and UI_KEY not in json.dumps(_rows())


def test_the_saved_key_does_not_follow_another_address(client):
    _move(client)
    res = _patch(client, THIRD_URL, confirm=True)
    assert res.status_code == 409 and _code(res) == "secret_required"
    assert _builtin() == (NEW_URL, UI_KEY) and _sent_keys(THIRD_URL) == []


def test_back_to_the_env_address_does_not_carry_the_saved_key(client):
    _move(client)
    res = _patch(client, None, confirm=True)
    assert res.status_code == 409 and _code(res) == "secret_required"
    assert UI_KEY not in _sent_keys(ENV_URL)
    # Togliendo anche la chiave della UI, indirizzo e chiave tornano insieme quelli del .env
    res = _patch(client, None, None, confirm=True)
    assert res.status_code == 200, res.text
    assert _builtin() == (ENV_URL, ENV_KEY)


def test_removing_the_saved_key_does_not_send_the_env_one_elsewhere(client):
    _move(client)
    res = _patch(client, key=None)
    assert res.status_code == 409 and _code(res) == "secret_required"
    assert _builtin() == (NEW_URL, UI_KEY) and ENV_KEY not in _sent_keys(NEW_URL)


def test_without_an_env_key_a_new_address_can_have_no_key(client, env):
    env.set("metamcp_api_key", "")
    _move(client)
    res = _patch(client, THIRD_URL, None, confirm=True)
    assert res.status_code == 200, res.text
    assert _builtin() == (THIRD_URL, "") and _sent_keys(THIRD_URL) == [""]
    assert "__secrets__" not in _rows()


def test_the_same_address_keeps_the_key_and_asks_nothing(client):
    res = _patch(client, ENV_URL + "/")
    assert res.status_code == 200, res.text
    assert _builtin() == (ENV_URL, ENV_KEY)
    res = _patch(client, key=UI_KEY)
    assert res.status_code == 200, res.text
    assert _builtin() == (ENV_URL, UI_KEY)


def test_a_final_slash_in_the_env_does_not_make_another_address(client, env):
    env.set("metamcp_url", ENV_URL + "/")
    SERVERS[ENV_URL + "/"] = SERVERS[ENV_URL]
    res = _patch(client, ENV_URL)  # la UI salva senza la barra: stesso server, né chiave né conferma
    assert res.status_code == 200, res.text
    assert _builtin() == (ENV_URL, ENV_KEY)


def test_an_env_key_added_later_is_not_sent_to_the_ui_address(client, env):
    env.set("metamcp_api_key", "")
    _patch(client, NEW_URL, confirm=True)
    env.set("metamcp_api_key", ENV_KEY)
    assert _builtin() == (NEW_URL, "")
    hub_module.get_mcp_hub().invalidate("metamcp")
    assert _get(client)["status"]["key_withheld"] is True
    assert ENV_KEY not in _sent_keys(NEW_URL)


def test_an_env_address_that_changes_does_not_send_its_key_to_the_saved_one(client, env):
    assert _patch(client, ENV_URL).status_code == 200  # salvato dalla UI, uguale al .env di adesso
    env.set("metamcp_url", THIRD_URL)
    env.set("metamcp_api_key", "sk_mt_del_terzo_server_0000")
    assert _builtin() == (ENV_URL, "")


def test_an_unreadable_saved_key_is_not_carried_to_a_new_address(client, monkeypatch):
    _move(client)
    monkeypatch.setattr(settings, "api_secret_key", "un'altra-chiave")
    client = TestClient(api, headers={"X-API-Key": "un'altra-chiave"})
    assert _builtin() == (NEW_URL, "")
    res = _patch(client, THIRD_URL, confirm=True)
    assert res.status_code == 409 and _code(res) == "secret_required"
    test = client.post("/v1/settings/metamcp/test").json()
    assert test["ok"] is False and "non si legge" in test["error"]


def test_saving_a_key_without_api_secret_key_is_409_and_saves_nothing(client, monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "")
    res = _patch(client, NEW_URL, UI_KEY, confirm=True)
    assert res.status_code == 409 and _code(res) == "no_secret_key"
    assert _rows() == {} and _builtin() == (ENV_URL, ENV_KEY)


# --- Conferme ---------------------------------------------------------------------------------------

def test_another_address_wants_a_confirmation(client):
    res = _patch(client, NEW_URL, UI_KEY)
    assert res.status_code == 409 and _code(res) == "confirm_required"
    message = res.json()["detail"]["message"]
    assert "riceve gli argomenti" in message and "permessi" in message and NEW_URL not in message
    assert _rows() == {} and _sent_keys(NEW_URL) == []


def test_bringing_back_a_different_env_address_wants_a_confirmation(client):
    _move(client)
    res = _patch(client, None, None)
    assert res.status_code == 409 and _code(res) == "confirm_required"
    assert _builtin() == (NEW_URL, UI_KEY)


# --- Ciò che era stato scelto per il server di prima ---------------------------------------------------

def _choose():
    """Scelte per il server predefinito e per uno aggiunto dalla UI, e permessi di tool di ogni genere."""
    store.save_server(MCPServer(id="creative", name="Creative", url=EXTRA_URL))
    for scope in ("proxmox-mcp", "proxmox-mcp__stop_container", "senza-prefisso", "creative", "creative__app_command"):
        flows.save_mcp_flow_setting(scope, "public", "private")
    for name in ("proxmox-mcp__stop_container", "senza_prefisso", "creative__app_command"):
        store.save_tool_setting(name, ToolSetting(risk="view"))
    permissions.grant_permission("proxmox-mcp__stop_container", "always")
    permissions.grant_permission("proxmox-mcp__exec_lxc_command", "always", command_prefix="systemctl restart")
    permissions.grant_permission("calendar_delete_event", "always")
    permissions.grant_permission("proxmox-mcp__start_container", "thread", thread_id="t1")
    permissions.grant_permission("proxmox-mcp__x", "thread", thread_id="t1", command_prefix="flow:mcp:proxmox-mcp")
    permissions.grant_permission("web_search", "thread", thread_id="t1", command_prefix="flow:search:web")


def _choices():
    granted = permissions.list_granted_permissions()
    return (sorted(flows.mcp_flow_settings()), sorted(store.tool_settings()),
            sorted(p["tool_name"] for p in granted["always"]), sorted(granted["session"].get("t1", [])))


def test_another_address_resets_the_choices_made_for_the_default_server(client):
    _choose()
    before = _choices()
    assert _patch(client, NEW_URL, UI_KEY).status_code == 409
    assert _choices() == before  # senza conferma non si tocca nulla

    _move(client)
    assert _choices() == (["creative", "creative__app_command"], ["creative__app_command"],
                          ["calendar_delete_event"], ["web_search:flow:search:web"])
    assert flows.mcp_setting_for("proxmox-mcp__stop_container") == flows.McpFlowSetting()
    assert store.tool_setting("proxmox-mcp__stop_container") == ToolSetting()
    assert not permissions.is_tool_preapproved("proxmox-mcp__stop_container", {}, thread_id="t1")


def test_a_change_that_keeps_the_address_keeps_the_choices(client):
    _choose()
    before = _choices()
    assert _patch(client, ENV_URL + "/").status_code == 200
    assert _patch(client, key=UI_KEY).status_code == 200
    assert client.post("/v1/settings/metamcp/reset").status_code == 200
    assert _choices() == before


def test_the_reset_to_the_env_resets_the_choices_when_the_address_changes(client):
    _move(client)
    _choose()
    res = client.post("/v1/settings/metamcp/reset")
    assert res.status_code == 200, res.text
    assert _builtin() == (ENV_URL, ENV_KEY)
    assert _choices()[0] == ["creative", "creative__app_command"]
    assert _choices()[2] == ["calendar_delete_event"]


def test_no_address_keeps_the_choices_until_another_one_arrives(client):
    _choose()
    before = _choices()
    assert _patch(client, "").status_code == 200
    assert _choices() == before
    _move(client)
    assert _choices()[0] == ["creative", "creative__app_command"]


def test_if_the_choices_cannot_be_reset_nothing_is_saved(client, monkeypatch):
    def fail(_keep):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(permissions, "revoke_all_except", fail)
    with pytest.raises(sqlite3.OperationalError):
        rs.update("metamcp", {"fields": {"url": NEW_URL}, "secrets": {"api_key": UI_KEY}, "confirm": True})
    assert _rows() == {} and _builtin() == (ENV_URL, ENV_KEY)


def test_every_tool_of_this_code_is_known_as_internal():
    """La revoca toglie i permessi di ciò che non è interno: un tool di questo codice non dichiarato li perderebbe."""
    from app.registry.manager import get_registry_manager
    for name, registry in get_registry_manager()._registries.items():
        if name != "mcp":
            missing = {t["name"] for t in registry.get_tools()} - flows.internal_tools()
            assert not missing, (name, missing)


# --- Il catalogo dopo un cambio ----------------------------------------------------------------------

def test_the_next_turn_sees_the_tools_of_the_new_server(client):
    assert _catalog() == ["proxmox-mcp__list_containers", "proxmox-mcp__stop_container"]
    old = CLIENTS[-1]
    _move(client)
    assert _catalog() == ["altro__leggi"]
    assert old.closed.wait(2)


def test_an_unreachable_new_server_is_saved_and_the_state_says_it(client):
    _catalog()
    SERVERS[NEW_URL]["down"] = True
    body = _move(client)
    assert body["url"]["value"] == NEW_URL
    assert body["status"]["ok"] is False and body["status"]["tool_count"] == 0
    assert "irraggiungibile" in body["status"]["error"]
    assert _catalog() == []  # i tool del server di prima non restano


def test_a_reload_started_before_the_change_does_not_keep_the_old_catalog(env):
    hub = hub_module.get_mcp_hub()

    def change():
        env.set("metamcp_url", NEW_URL)
        env.set("metamcp_api_key", "")
        hub.invalidate("metamcp")

    SERVERS[ENV_URL]["during"] = change
    assert _catalog() == ["altro__leggi"]
    assert hub.call_tool("proxmox-mcp__stop_container", {})["error"]
    assert "calls" not in SERVERS[ENV_URL] and "calls" not in SERVERS[NEW_URL]


def test_invalidate_drops_the_routes_of_that_server():
    hub = hub_module.get_mcp_hub()
    _catalog()
    hub.invalidate("metamcp")
    assert hub._routes == {} and hub.annotations("proxmox-mcp__stop_container") == {}


def test_changing_a_server_does_not_wait_for_its_running_call(client):
    _catalog()
    running, release = threading.Event(), threading.Event()

    def close():
        running.set()
        release.wait(5)

    CLIENTS[-1].close = close
    done = threading.Thread(target=hub_module.get_mcp_hub().invalidate, args=("metamcp",), daemon=True)
    done.start()
    done.join(2)
    finished = not done.is_alive()
    release.set()
    assert finished and running.wait(2)


# --- Se le impostazioni non si leggono ---------------------------------------------------------------

def test_the_env_values_are_used_when_the_settings_cannot_be_read(client, monkeypatch):
    _move(client)

    def fail(_section):
        raise sqlite3.DatabaseError("rovinato")

    monkeypatch.setattr(rs, "snapshot", fail)
    assert _builtin() == (ENV_URL, ENV_KEY)
    assert mcp_config.connection().url == ENV_URL


# --- Prova la connessione ------------------------------------------------------------------------------

def _test(client, url=_UNSET, key=_UNSET):
    body = {}
    if url is not _UNSET:
        body["fields"] = {"url": url}
    if key is not _UNSET:
        body["secrets"] = {"api_key": key}
    res = client.post("/v1/settings/metamcp/test", json=body or None)
    assert res.status_code == 200, res.text
    assert ENV_KEY not in res.text and UI_KEY not in res.text
    return res.json()


def test_a_draft_is_tried_without_saving_it(client):
    _choose()
    before = _choices()
    assert _test(client, NEW_URL, UI_KEY) == {"ok": True, "tools": 1, "error": None}
    assert _sent_keys(NEW_URL) == [UI_KEY]
    assert _rows() == {} and _choices() == before and _builtin() == (ENV_URL, ENV_KEY)
    assert CLIENTS[-1].closed.is_set()


def test_without_a_draft_the_values_of_now_are_tried(client):
    assert _test(client) == {"ok": True, "tools": 2, "error": None}
    assert _sent_keys(ENV_URL) == [ENV_KEY]
    _move(client)
    assert _test(client)["tools"] == 1
    assert _sent_keys(NEW_URL)[-1] == UI_KEY


@pytest.mark.parametrize("key", [_UNSET, None])
def test_a_new_address_is_not_tried_with_the_key_of_the_old_one(client, key):
    result = _test(client, NEW_URL, key)
    assert result["ok"] is False and result["tools"] is None and "chiave" in result["error"]
    assert _sent_keys(NEW_URL) == []
    _move(client)
    result = _test(client, THIRD_URL, key)
    assert result["ok"] is False and _sent_keys(THIRD_URL) == []


def test_a_test_that_fails_or_has_no_address(client):
    SERVERS[NEW_URL]["down"] = True
    assert _test(client, NEW_URL, UI_KEY) == {"ok": False, "tools": None, "error": "server irraggiungibile"}
    result = _test(client, "", UI_KEY)
    assert result["ok"] is False and "indirizzo" in result["error"]


def test_a_draft_that_is_not_valid_is_422(client):
    for body in ({"fields": {"url": "ftp://x"}}, {"fields": {"token": "x"}}, {"confirm": True},
                 {"secrets": {"api_key": "con spazi"}}):
        assert client.post("/v1/settings/metamcp/test", json=body).status_code == 422, body
    assert TestClient(api).post("/v1/settings/metamcp/test").status_code == 401


# --- La chiave non torna, nemmeno in un errore ----------------------------------------------------------

@pytest.mark.parametrize("key", [UI_KEY, "sk\\con\\barre"])
def test_an_error_that_repeats_the_key_is_cleaned(client, monkeypatch, caplog, key):
    """Il client vero, con un errore che contiene la chiave come arriva da un'intestazione (dentro un gruppo, come li
    solleva il trasporto)."""
    async def refuse(self):
        raise ExceptionGroup("trasporto", [ValueError(f"Illegal header value {self.headers['Authorization'].encode()!r}")])

    monkeypatch.setattr(client_module.MCPClient, "_open", refuse)
    monkeypatch.setattr(hub_module, "MCPClient", client_module.MCPClient)
    forms = (key, key.replace("\\", "\\\\"))
    with caplog.at_level(logging.DEBUG):
        result = client.post("/v1/settings/metamcp/test", json={"fields": {"url": NEW_URL},
                                                                "secrets": {"api_key": key}}).json()
        body = _move(client, key=key)
        listed = client.get("/v1/mcp/servers").json()
        mcp = client_module.MCPClient(NEW_URL, api_key=key)
        with pytest.raises(RuntimeError) as called:
            mcp.call_tool("x", {})
        mcp.close()
    assert result["ok"] is False and "Illegal header value b'Bearer ***'" in result["error"]
    assert "***" in body["status"]["error"]
    for text in (json.dumps(result), json.dumps(body), json.dumps(listed), str(called.value), caplog.text):
        assert not any(form in text for form in forms)


def test_the_audit_log_has_names_only(client):
    from app.security import audit_log
    start = max([e["id"] for e in audit_log.get_recent(limit=1)] or [0])
    _move(client)
    client.post("/v1/settings/metamcp/reset")
    entries = [e for e in audit_log.get_recent(limit=200) if e["registry"] == "settings" and e["id"] > start]
    assert [e["tool_name"] for e in reversed(entries)] == ["settings_update", "settings_reset"]
    text = json.dumps(entries)
    assert json.loads(entries[-1]["arguments_json"]) == {"section": "metamcp", "by": "user", "fields": ["url"],
                                                         "secrets": ["api_key"], "confirm": True}
    assert UI_KEY not in text and "nuovo.example" not in text
