"""Server MCP registrati: catalogo aggregato, instradamento, impostazioni per tool, policy e API."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.mcp import hub as hub_module
from app.mcp import store
from app.mcp.store import MCPServer, ToolSetting
from app.security.policy import enforce_guardrails, is_view_tool

EXTRA_URL = "http://creative.test/mcp"

# Server finti per URL: tool esposti, guasto simulato e chiamate ricevute
FAKE_SERVERS: dict = {}


class FakeMCPClient:
    def __init__(self, url: str, api_key: str = ""):
        self.url = url
        self.api_key = api_key

    def list_tools(self):
        server = FAKE_SERVERS[self.url]
        if server.get("down"):
            raise RuntimeError("server irraggiungibile")
        return [{"name": n, "description": f"desc {n}", "inputSchema": {"type": "object", "properties": {}},
                 "annotations": dict(server.get("annotations", {}).get(n, {}))} for n in server["tools"]]

    def call_tool(self, name, arguments):
        FAKE_SERVERS[self.url]["calls"].append((name, arguments, self.api_key))
        return {"ok": name}

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_mcp(monkeypatch):
    FAKE_SERVERS.clear()
    FAKE_SERVERS[settings.metamcp_url] = {"tools": ["proxmox-mcp__list_containers", "proxmox-mcp__stop_container"], "calls": []}
    FAKE_SERVERS[EXTRA_URL] = {"tools": ["session_status", "app_command"], "calls": []}
    Path(settings.mcp_db_path).unlink(missing_ok=True)
    store._invalidate_tool_settings()
    monkeypatch.setattr(hub_module, "MCPClient", FakeMCPClient)
    hub_module.get_mcp_hub.cache_clear()
    yield
    hub_module.get_mcp_hub.cache_clear()
    store._invalidate_tool_settings()


def add_extra_server(**overrides) -> MCPServer:
    server = MCPServer(id="creative", name="Creative", url=EXTRA_URL, token="segreto", **overrides)
    store.save_server(server)
    hub_module.get_mcp_hub().invalidate("creative")
    return server


def names(tools):
    return sorted(t["name"] for t in tools)


class TestHub:
    def test_catalog_aggregates_servers_with_prefix_only_for_added_ones(self):
        add_extra_server()
        tools = hub_module.get_mcp_hub().tools()
        assert names(tools) == ["creative__app_command", "creative__session_status", "proxmox-mcp__list_containers", "proxmox-mcp__stop_container"]
        assert {t["name"]: t["server"] for t in tools}["creative__session_status"] == "creative"

    def test_call_is_routed_to_the_owning_server_with_its_token(self):
        add_extra_server()
        hub = hub_module.get_mcp_hub()
        assert hub.call_tool("creative__session_status", {"x": 1}) == {"ok": "session_status"}
        assert FAKE_SERVERS[EXTRA_URL]["calls"] == [("session_status", {"x": 1}, "segreto")]
        assert FAKE_SERVERS[settings.metamcp_url]["calls"] == []

    def test_disabled_tool_leaves_the_catalog_and_cannot_run(self):
        store.save_tool_setting("proxmox-mcp__stop_container", ToolSetting(enabled=False))
        hub = hub_module.get_mcp_hub()
        assert "proxmox-mcp__stop_container" not in names(hub.tools())
        assert "proxmox-mcp__stop_container" in names(hub.tools(include_disabled=True))
        assert "disattivato" in hub.call_tool("proxmox-mcp__stop_container", {})["error"]

    def test_new_server_is_visible_without_waiting_for_the_cache(self):
        hub = hub_module.get_mcp_hub()
        assert len(hub.tools()) == 2
        add_extra_server()
        assert len(hub.tools()) == 4

    def test_disabled_server_is_not_queried(self):
        add_extra_server(enabled=False)
        assert all(t["server"] == "metamcp" for t in hub_module.get_mcp_hub().tools())

    def test_unreachable_server_keeps_its_last_known_tools(self):
        add_extra_server()
        hub = hub_module.get_mcp_hub()
        hub.tools()
        FAKE_SERVERS[EXTRA_URL]["down"] = True
        hub.refresh(force=True)
        assert "creative__session_status" in names(hub.tools())
        status = hub.status()["creative"]
        assert not status.ok and "irraggiungibile" in status.error

    def test_name_collision_keeps_the_first_server(self):
        FAKE_SERVERS[EXTRA_URL]["tools"] = ["session_status"]
        FAKE_SERVERS[settings.metamcp_url]["tools"].append("creative__session_status")
        add_extra_server()
        tools = hub_module.get_mcp_hub().tools()
        assert [t["server"] for t in tools if t["name"] == "creative__session_status"] == ["metamcp"]

    def test_deleting_a_server_removes_its_tool_settings(self):
        add_extra_server()
        store.save_tool_setting("creative__app_command", ToolSetting(risk="blocked"))
        store.delete_server("creative")
        assert store.tool_settings() == {}


class TestPolicy:
    def test_view_risk_makes_a_tool_read_only(self):
        assert not is_view_tool("creative__app_command")
        store.save_tool_setting("creative__app_command", ToolSetting(risk="view"))
        assert is_view_tool("creative__app_command")
        assert enforce_guardrails("creative__app_command", {}, security_mode="normal") is None

    def test_confirm_risk_asks_even_for_a_read_tool(self):
        assert is_view_tool("proxmox-mcp__list_containers")
        store.save_tool_setting("proxmox-mcp__list_containers", ToolSetting(risk="confirm"))
        assert enforce_guardrails("proxmox-mcp__list_containers", {}, security_mode="normal")["approval_required"]

    def test_read_only_hint_makes_an_auto_tool_read_only(self):
        """ISS-50: un tool che il server dichiara di sola lettura non chiede conferma con il rischio `auto`."""
        FAKE_SERVERS[EXTRA_URL]["annotations"] = {
            "session_status": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}}
        add_extra_server()
        entry = next(t for t in hub_module.get_mcp_hub().tools() if t["name"] == "creative__session_status")
        assert entry["annotations"]["readOnlyHint"] is True

        assert is_view_tool("creative__session_status")
        assert not is_view_tool("creative__app_command")  # nessun suggerimento: resta una modifica
        assert enforce_guardrails("creative__session_status", {"q": "x"}, security_mode="normal") is None
        from app.security.policy import get_tool_metadata
        assert get_tool_metadata("creative__session_status")["read_only"] is True

    def test_read_only_and_destructive_together_stay_a_modification(self):
        FAKE_SERVERS[EXTRA_URL]["annotations"] = {"app_command": {"readOnlyHint": True, "destructiveHint": True}}
        add_extra_server()
        hub_module.get_mcp_hub().tools()
        assert not is_view_tool("creative__app_command")

    def test_the_risk_chosen_by_the_user_wins_over_the_hint(self):
        FAKE_SERVERS[EXTRA_URL]["annotations"] = {"session_status": {"readOnlyHint": True}}
        add_extra_server()
        hub_module.get_mcp_hub().tools()
        store.save_tool_setting("creative__session_status", ToolSetting(risk="confirm"))
        assert not is_view_tool("creative__session_status")
        assert enforce_guardrails("creative__session_status", {}, security_mode="normal")["approval_required"]

    def test_a_read_only_tool_is_not_stopped_by_words_read_on_the_web(self):
        """ISS-50: la provenienza vale per le azioni che modificano; una ricerca dichiarata di sola lettura non la usa."""
        from app.security.provenance import Provenance

        FAKE_SERVERS[EXTRA_URL]["annotations"] = {"session_status": {"readOnlyHint": True}}
        add_extra_server()
        hub_module.get_mcp_hub().tools()
        provenance = Provenance((("ricerca web iniziale", "global burden of alcohol and smoking"),), ("ciao",))
        assert enforce_guardrails("creative__session_status", {"query": "alcohol smoking burden"}, security_mode="normal",
                                  provenance=provenance) is None

    def test_blocked_risk_wins_even_in_dangerous_mode(self):
        store.save_tool_setting("proxmox-mcp__list_containers", ToolSetting(risk="blocked"))
        guard = enforce_guardrails("proxmox-mcp__list_containers", {}, security_mode="dangerous")
        assert guard["blocked"] and "bloccato" in guard["reason"]


FREE = "creative__app_command"


class TestFreeTool:
    """«Libero» (docs/home/HOME_DESIGN.md, fase H0): nessuna conferma, ma resta un'azione."""

    @pytest.fixture(autouse=True)
    def free_tool(self):
        from app.security import permissions

        add_extra_server()
        store.save_tool_setting(FREE, ToolSetting(risk="free"))
        yield
        permissions.revoke_thread_permissions("t-free")

    @pytest.mark.parametrize("mode", ["auto", "normal", "dangerous"])
    def test_it_runs_without_a_confirmation(self, mode):
        assert enforce_guardrails(FREE, {"luce": "studio"}, security_mode=mode, thread_id="t-free") is None

    def test_safest_still_asks(self):
        assert enforce_guardrails(FREE, {}, security_mode="safest", thread_id="t-free")["approval_required"]

    @pytest.mark.parametrize("mode", ["auto", "normal", "dangerous"])
    def test_an_isolated_conversation_asks_and_the_user_decides(self, mode, monkeypatch):
        from app.memory import chat_modes
        from app.security import approvals, policy

        monkeypatch.setattr(chat_modes, "current", lambda thread_id=None: chat_modes.ChatModes(isolated=True))
        guard = enforce_guardrails(FREE, {}, security_mode=mode, thread_id="t-free")
        assert guard["risk_reason"].startswith(policy.ISOLATED_REASON)
        assert approvals.get_approval_request(guard["request_id"]).status == "pending"

    def test_it_is_still_an_action(self):
        from app.agent import tool_catalog
        from app.security import policy

        assert not is_view_tool(FREE) and policy.classify_tool(FREE) == "risky"
        assert policy.leaves_trace(FREE) and tool_catalog.is_modifying(FREE)
        assert policy.get_tool_metadata(FREE) == {
            "risk": "risky", "action_type": "execute", "category": "other", "read_only": False,
            "requires_approval": False, "reversible": False}
        definition = tool_catalog.native_tool_definitions([{"name": FREE, "description": "comando"}])[0]
        assert definition["function"]["description"].startswith("[EXECUTE]")

    def test_the_effect_is_recorded_and_the_reviewer_is_not_called(self, monkeypatch):
        from app.agent import tool_catalog
        from app.registry.manager import get_registry_manager
        from app.security import auto_review

        monkeypatch.setattr(auto_review, "review", lambda *a, **kw: pytest.fail("il revisore non si chiama"))
        with tool_catalog.collect_effects() as collected:
            result = get_registry_manager().execute_tool(FREE, {"luce": "studio"}, ["mcp"], thread_id="t-free",
                                                         mode="act", security_mode="auto")
        assert result == {"ok": "app_command"}
        assert [e["effect"]["tool"] for e in collected.items] == [FREE]

    def test_an_automation_runs_it_without_a_confirmation(self):
        from app.registry.manager import get_registry_manager

        result = get_registry_manager().execute_tool(FREE, {}, ["mcp"], mode="act", security_mode="auto",
                                                     automation_id="auto_luci", run_id="run_1", step_run_id="sr_1")
        assert result == {"ok": "app_command"}

    def test_a_dangerous_command_stays_blocked(self):
        store.save_tool_setting("proxmox-mcp__exec_lxc_command", ToolSetting(risk="free"))
        guard = enforce_guardrails("proxmox-mcp__exec_lxc_command", {"command": "rm -rf /"}, security_mode="normal")
        assert guard["blocked"]

    def test_a_database_that_listed_the_old_values_accepts_it_and_keeps_its_rows(self):
        import sqlite3

        Path(settings.mcp_db_path).unlink()
        conn = sqlite3.connect(settings.mcp_db_path)
        conn.execute("CREATE TABLE mcp_tool_settings (tool_name TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, "
                     "risk TEXT NOT NULL DEFAULT 'auto' CHECK (risk IN ('auto', 'view', 'confirm', 'blocked')))")
        conn.execute("INSERT INTO mcp_tool_settings VALUES ('a__b', 0, 'blocked')")
        conn.commit()
        conn.close()
        store._invalidate_tool_settings()
        store.save_tool_setting(FREE, ToolSetting(risk="free"))
        assert store.tool_settings() == {"a__b": ToolSetting(enabled=False, risk="blocked"), FREE: ToolSetting(risk="free")}


@pytest.fixture
def api():
    from app.api.main import api as app

    return TestClient(app)


class TestApi:
    def test_create_list_update_delete(self, api):
        res = api.post("/v1/mcp/servers", json={"id": "creative", "name": "Creative", "url": EXTRA_URL, "token": "segreto"})
        assert res.status_code == 201
        assert res.json()["status"] == {"ok": True, "tool_count": 2, "error": None, "checked_at": res.json()["status"]["checked_at"]}

        servers = {s["id"]: s for s in api.get("/v1/mcp/servers").json()}
        assert servers["metamcp"]["builtin"] and servers["creative"]["has_token"]
        assert "token" not in servers["creative"]

        # token omesso: resta quello salvato
        api.put("/v1/mcp/servers/creative", json={"name": "Creative 2", "url": EXTRA_URL})
        assert store.get_server("creative").token == "segreto"
        # token vuoto: rimosso
        api.put("/v1/mcp/servers/creative", json={"name": "Creative 2", "url": EXTRA_URL, "token": ""})
        assert store.get_server("creative").token == ""

        assert api.delete("/v1/mcp/servers/creative").status_code == 200
        assert [s["id"] for s in api.get("/v1/mcp/servers").json()] == ["metamcp"]

    def test_validation(self, api):
        assert api.post("/v1/mcp/servers", json={"id": "metamcp", "name": "x", "url": EXTRA_URL}).status_code == 409
        # l'id coinciderebbe con il namespace di tool già esposti da MetaMCP
        assert api.post("/v1/mcp/servers", json={"id": "proxmox-mcp", "name": "x", "url": EXTRA_URL}).status_code == 409
        assert api.post("/v1/mcp/servers", json={"id": "Non Valido", "name": "x", "url": EXTRA_URL}).status_code == 422
        assert api.post("/v1/mcp/servers", json={"id": "ok-id", "name": "x", "url": "ftp://x"}).status_code == 422
        assert api.put("/v1/mcp/servers/metamcp", json={"name": "x", "url": EXTRA_URL}).status_code == 400
        assert api.delete("/v1/mcp/servers/metamcp").status_code == 400
        assert api.delete("/v1/mcp/servers/assente").status_code == 404

    def test_connection_test_before_saving(self, api):
        assert api.post("/v1/mcp/servers/test", json={"url": EXTRA_URL}).json()["tools"] == ["session_status", "app_command"]
        FAKE_SERVERS[EXTRA_URL]["down"] = True
        assert api.post("/v1/mcp/servers/test", json={"url": EXTRA_URL}).json()["ok"] is False

    def test_tool_settings(self, api):
        tools = {t["name"]: t for t in api.get("/v1/mcp/tools").json()}
        assert tools["proxmox-mcp__list_containers"]["access"] == "view"
        assert tools["proxmox-mcp__stop_container"]["access"] == "execute"

        res = api.put("/v1/mcp/tools/proxmox-mcp__stop_container", json={"enabled": False, "risk": "blocked"})
        assert res.json() == {"name": "proxmox-mcp__stop_container", "enabled": False, "risk": "blocked", "access": "execute"}
        assert "proxmox-mcp__stop_container" in [t["name"] for t in api.get("/v1/mcp/tools").json()]
        free = api.put("/v1/mcp/tools/proxmox-mcp__stop_container", json={"enabled": True, "risk": "free"}).json()
        assert free["risk"] == "free" and free["access"] == "execute"
        assert api.put("/v1/mcp/tools/assente", json={"enabled": True, "risk": "auto"}).status_code == 404
        assert api.put("/v1/mcp/tools/proxmox-mcp__stop_container", json={"enabled": True, "risk": "x"}).status_code == 422
        # Torna al default: il database dei test è condiviso, e un tool bloccato qui bloccherebbe il rollback dei piani altrove
        assert api.put("/v1/mcp/tools/proxmox-mcp__stop_container", json={"enabled": True, "risk": "auto"}).status_code == 200
