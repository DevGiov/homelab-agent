import unittest

import pytest

from app.agent.agent_loop import run_agent_loop
from app.agent.mode_policy import ModePolicy, get_mode_policy
from app.registry.code_exec import CodeExecRegistry
from app.registry.firecracker_sandbox import FirecrackerSandbox
from app.registry.manager import get_registry_manager


class TestModesAndRegistries(unittest.TestCase):
    def test_mode_policies(self):
        chat_p = get_mode_policy("chat")
        self.assertEqual(chat_p.max_tool_calls, 0)
        self.assertEqual(chat_p.allowed_registries, [])
        self.assertFalse(chat_p.allow_react_loop)

        ask_p = get_mode_policy("ask")
        self.assertEqual(ask_p.max_tool_calls, 5)
        self.assertIn("web", ask_p.allowed_registries)
        self.assertIn("code", ask_p.allowed_registries)
        self.assertIn("automations", ask_p.allowed_registries)

        act_p = get_mode_policy("act")
        self.assertIn("mcp", act_p.allowed_registries)
        self.assertEqual(act_p.max_tool_calls, 10)

    def test_registry_manager(self):
        mgr = get_registry_manager()
        tools_ask = mgr.get_tools_for_mode(["web", "code"])
        names = [t["name"] for t in tools_ask]
        self.assertIn("web_search", names)
        self.assertIn("python_interpreter", names)

    @pytest.mark.live  # richiede la microVM Firecracker reale sull'host Proxmox
    def test_code_exec_sandbox(self):
        reg = CodeExecRegistry()
        res = reg.execute_tool("python_interpreter", {"code": "print(2 + 2)"})
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("output").strip(), "4")
        self.assertIn("sandboxed", res)
        # Verify that sandboxed is True when real Firecracker microVM runs
        self.assertTrue(res.get("sandboxed"))

    def test_sandbox_never_falls_back_to_local_execution(self):
        sb = FirecrackerSandbox()
        sb.api_url = "http://127.0.0.1:9"  # nessuna API Firecracker in ascolto
        res = sb.execute_code("print(3 * 3)")
        self.assertTrue(res.get("sandbox_unavailable"))
        self.assertFalse(res.get("success"))
        self.assertFalse(res.get("sandboxed"))
        self.assertEqual(res.get("output"), "")

    def test_sandbox_execute_local(self):
        res = FirecrackerSandbox().execute_local("print(3 * 3)")
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("output").strip(), "9")
        self.assertFalse(res.get("sandboxed"))

    def test_agent_loop_chat_mode(self):
        def dummy_llm(prompt, system_prompt=None, thinking="off", reasoning_phase=None, tag=None, role=None):
            return {"content": "Ciao! Risposta chat mock.", "reasoning_content": ""}

        res = run_agent_loop(
            task="Ciao chi sei?",
            mode="chat",
            call_llm_fn=dummy_llm
        )
        self.assertEqual(res["final_response"], "Ciao! Risposta chat mock.")
        self.assertEqual(len(res["execution_trace"]), 0)

    def test_execute_approved_tool_includes_automations_and_email(self):
        """Verifica che execute_approved_tool cerchi su tutti i registry registrati (inclusi automations ed email)."""
        from app.security import approvals
        mgr = get_registry_manager()

        req = approvals.ApprovalRequest(
            request_id="apr_test_automations_reg",
            tool_name="list_automation_templates",
            arguments={},
            thread_id="test_thread",
            mode="plan"
        )
        req.status = "approved"
        approvals._APPROVALS[req.request_id] = req

        res = mgr.execute_approved_tool(req.request_id)
        self.assertIsInstance(res, list)
        self.assertTrue(any(t.get("id") == "tpl-daily-email-briefing" or t.get("template_id") == "tpl-daily-email-briefing" for t in res))

    def test_a_mode_policy_promises_no_time_limit(self):
        # Nessuno applica un limite di tempo alla modalità: un campo così farebbe credere il contrario (ISS-42)
        self.assertNotIn("timeout_seconds", ModePolicy.model_fields)


if __name__ == "__main__":
    unittest.main()


def test_a_tool_written_without_its_server_is_told_its_name(monkeypatch):
    """Si suggerisce soltanto, e solo quando non c'è dubbio: niente parte con un nome che nessuno ha chiamato."""
    manager = get_registry_manager()
    names = ["mappe__trip_update", "uno__search", "due__search"]
    monkeypatch.setattr(manager, "get_tools_for_mode", lambda allowed: [{"name": n} for n in names])
    told = manager.execute_tool("trip_update", {}, ["mcp"])
    assert told["tool_not_found"] and "'mappe__trip_update'" in told["error"]
    assert "nome completo" not in manager.execute_tool("search", {}, ["mcp"])["error"]
    assert "nome completo" not in manager.execute_tool("update", {}, ["mcp"])["error"]
