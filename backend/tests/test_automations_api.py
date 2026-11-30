"""Test per gli endpoint REST FastAPI di Automations & Loops."""

import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.main import api
from app.automations.db import approvals as approvals_db
from app.automations.db import schema as schema_db
from app.core.config import settings


class TestAutomationsAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.test_dir = tempfile.mkdtemp()
        cls.orig_data_dir = settings.data_dir
        settings.data_dir = cls.test_dir
        cls.db_path = settings.automations_db_path
        schema_db.init_automations_db(cls.db_path)
        cls.client = TestClient(api)
        cls.headers = {"X-API-Key": settings.api_secret_key} if settings.api_secret_key else {}

    @classmethod
    def tearDownClass(cls):
        settings.data_dir = cls.orig_data_dir
        shutil.rmtree(cls.test_dir, ignore_errors=True)

    def _payload(self, auto_id, **extra):
        return {"id": auto_id, "name": "Con provider", "model": "m-1", **extra,
                "workflow": {"initial_step_id": "s", "steps": [{"step_id": "s", "name": "S", "type": "agentic_task",
                                                                 "prompt_template": "Riassumi"}]}}

    def test_the_provider_of_the_model_is_stored_with_it_and_must_exist(self):
        from app.llm import providers
        from app.llm.providers import CloudOpenAIProvider

        providers.register_provider(CloudOpenAIProvider("https://nuvola.example/v1", ["cloud-a"], "nuvola"))
        bad = self.client.post("/v1/automations", json=self._payload("auto_prov_bad", provider="fantasma"), headers=self.headers)
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["detail"]["code"], "unknown_provider")
        self.assertIn("'fantasma'", bad.json()["detail"]["message"])
        self.assertEqual(self.client.get("/v1/automations/auto_prov_bad", headers=self.headers).status_code, 404)

        ok = self.client.post("/v1/automations", json=self._payload("auto_prov", provider="nuvola"), headers=self.headers)
        self.assertEqual(ok.status_code, 201)
        got = self.client.get("/v1/automations/auto_prov", headers=self.headers).json()
        self.assertEqual((got["provider"], got["model"]), ("nuvola", "m-1"))
        # L'aggiornamento valida allo stesso modo; senza provider vale il predefinito
        put = self.client.put("/v1/automations/auto_prov", json=self._payload("auto_prov", provider="fantasma"), headers=self.headers)
        self.assertEqual(put.status_code, 422)
        put = self.client.put("/v1/automations/auto_prov", json=self._payload("auto_prov"), headers=self.headers)
        self.assertEqual((put.status_code, put.json()["provider"]), (200, None))

    def test_crud_and_run_endpoints(self):
        """Test completo: Creazione automazione -> Trigger run -> Query run details."""
        auto_payload = {
            "id": "auto_api_demo",
            "name": "API Demo Automation",
            "description": "Test via REST API",
            "version": 1,
            "enabled": True,
            "workflow": {
                "initial_step_id": "step_main",
                "steps": [
                    {
                        "step_id": "step_main",
                        "name": "Main Step",
                        "type": "deterministic_action",
                        "action_or_tool": "test_echo",
                        "parameters": {"msg": "hello"}
                    }
                ]
            },
            "permission_policy": {
                "allowed_tools": ["test_echo"],
                "security_mode": "normal"
            }
        }

        # 1. Creazione
        res_post = self.client.post("/v1/automations", json=auto_payload, headers=self.headers)
        self.assertEqual(res_post.status_code, 201)
        self.assertEqual(res_post.json()["id"], "auto_api_demo")

        # 2. Elenco
        res_list = self.client.get("/v1/automations", headers=self.headers)
        self.assertEqual(res_list.status_code, 200)
        items = res_list.json()
        self.assertTrue(any(x["id"] == "auto_api_demo" for x in items))

        # 3. Dettaglio
        res_get = self.client.get("/v1/automations/auto_api_demo", headers=self.headers)
        self.assertEqual(res_get.status_code, 200)
        self.assertEqual(res_get.json()["name"], "API Demo Automation")

        # 4. Trigger Run (Sincrono per test)
        with patch("app.automations.runner.get_registry_manager") as mock_mgr_factory:
            mock_mgr = MagicMock()
            mock_mgr.execute_tool.return_value = {"reply": "echoed_hello"}
            mock_mgr_factory.return_value = mock_mgr

            res_run = self.client.post(
                "/v1/automations/auto_api_demo/run?sync=true",
                json={"dry_run": False},
                headers=self.headers
            )
            self.assertEqual(res_run.status_code, 202)
            run_data = res_run.json()
            run_id = run_data["run_id"]
            self.assertEqual(run_data["status"], "completed")

        # 5. Query Runs
        res_runs = self.client.get("/v1/automations/runs?automation_id=auto_api_demo", headers=self.headers)
        self.assertEqual(res_runs.status_code, 200)
        self.assertTrue(len(res_runs.json()) >= 1)

        # 6. Dettaglio Run
        res_detail = self.client.get(f"/v1/automations/runs/{run_id}", headers=self.headers)
        self.assertEqual(res_detail.status_code, 200)
        detail_data = res_detail.json()
        self.assertEqual(detail_data["status"], "completed")
        self.assertEqual(len(detail_data["step_runs"]), 1)
        self.assertEqual(detail_data["step_runs"][0]["step_id"], "step_main")

    def test_templates_catalog_endpoint(self):
        """Verifica che l'endpoint templates ritorni una lista (anche se vuota o con template)."""
        res = self.client.get("/v1/automations/templates", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.json(), list)

    def test_chat_session_approval_resolution_and_deletion(self):
        """Verifica che un'approvazione da chat thread (es. run_id='t_safest') possa essere risolta o eliminata senza errore 400."""
        from datetime import datetime, timedelta, timezone

        # 1. Inserisci approvazione originata da chat (senza run_id reale su automations.db)
        approvals_db.create_automation_approval({
            "request_id": "apr_test_chat_1",
            "run_id": "t_safest",
            "tool_name": "exec_lxc_command",
            "arguments": {"vmid": 125, "command": "echo test"},
            "command_preview": "echo test",
            "risk_reason": "Guardrail require approval",
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }, db_path=self.db_path)

        # Risolvi tramite endpoint delle automazioni: la richiesta torna dal database, il tool non parte davvero
        with patch("app.registry.manager.get_registry_manager") as mock_manager:
            res_resolve = self.client.post(
                "/v1/automations/runs/t_safest/approvals/apr_test_chat_1/resolve",
                json={"action": "approve", "resolved_by": "user"},
                headers=self.headers
            )
            self.assertEqual(res_resolve.status_code, 200)
            data = res_resolve.json()
            self.assertIn(data["status"], ["resolved", "approved"])
            mock_manager.return_value.execute_approved_tool.assert_called_once_with("apr_test_chat_1")

        # Verifica stato aggiornato su DB
        appr = approvals_db.get_automation_approval("apr_test_chat_1", db_path=self.db_path)
        self.assertEqual(appr["status"], "approved")

        # 2. Test eliminazione esplicita
        approvals_db.create_automation_approval({
            "request_id": "apr_test_chat_2",
            "run_id": "t_safest",
            "tool_name": "exec_lxc_command",
            "arguments": {"vmid": 125, "command": "echo delete me"},
            "command_preview": "echo delete me",
            "status": "pending",
        }, db_path=self.db_path)

        res_del = self.client.delete("/v1/automations/approvals/apr_test_chat_2", headers=self.headers)
        self.assertEqual(res_del.status_code, 200)
        self.assertEqual(res_del.json()["status"], "deleted")
        self.assertIsNone(approvals_db.get_automation_approval("apr_test_chat_2", db_path=self.db_path))

    def test_clear_expired_approvals_endpoint(self):
        """Verifica la pulizia massiva delle richieste scadute."""
        approvals_db.create_automation_approval({
            "request_id": "apr_past_expired",
            "run_id": "t_chat_past",
            "tool_name": "exec_lxc_command",
            "arguments": {},
            "status": "pending",
            "expires_at": "2020-01-01T00:00:00+00:00",
        }, db_path=self.db_path)

        res_clear = self.client.post("/v1/automations/approvals/clear-expired", headers=self.headers)
        self.assertEqual(res_clear.status_code, 200)
        self.assertGreaterEqual(res_clear.json()["cleared_count"], 1)

        appr = approvals_db.get_automation_approval("apr_past_expired", db_path=self.db_path)
        self.assertEqual(appr["status"], "expired")

    def test_automations_registry_tools(self):
        """Verifica che l'AutomationRegistry esponga i tool e ritorni i template canonici."""
        from app.registry.automations_tool import AutomationRegistry
        reg = AutomationRegistry()
        tools = reg.get_tools()
        tool_names = [t["name"] for t in tools]
        self.assertIn("list_automation_templates", tool_names)
        self.assertIn("list_automations", tool_names)
        self.assertIn("get_automation_details", tool_names)
        self.assertIn("create_automation_from_template", tool_names)

        # Test esecuzione list_automation_templates
        templates = reg.execute_tool("list_automation_templates", {})
        self.assertIsInstance(templates, list)
        tpl_ids = [t["id"] for t in templates]
        self.assertIn("tpl-daily-email-briefing", tpl_ids)
        self.assertIn("tpl-github-issue-repair", tpl_ids)

        # Test alias matching in get_automation_details
        details = reg.execute_tool("get_automation_details", {"automation_id": "tpl_email_briefing"})
        self.assertEqual(details.get("id"), "tpl-daily-email-briefing")

    def test_resolve_approval_create_automation_from_template(self):
        """Verifica che la risoluzione di un'approvazione per create_automation_from_template crei l'automazione senza errore di registry."""
        from app.security import approvals
        req = approvals.ApprovalRequest(
            request_id="apr_test_tpl_create",
            tool_name="create_automation_from_template",
            arguments={
                "template_id": "tpl-daily-email-briefing",
                "custom_name": "Test Daily Briefing Auto",
                "custom_cron": "0 9 * * *",
                "enabled": True
            },
            thread_id="thread_test_create",
            mode="plan"
        )
        approvals._APPROVALS[req.request_id] = req

        res = self.client.post(
            f"/v1/approvals/{req.request_id}/resolve",
            json={"action": "approve", "resolved_by": "user"},
            headers=self.headers
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "approved")
        self.assertNotIn("error", data.get("result", {}))
        self.assertEqual(data["result"].get("status"), "created")

    def test_create_automation_from_raw_llm_proposal(self):
        """Verifica che un payload raw/flessibile generato da LLM venga normalizzato e salvato con successo (HTTP 201)."""
        raw_proposal = {
            "id": "ai-paper-daily-briefing",
            "name": "Daily AI Papers Briefing",
            "description": "Ogni giorno alle 10:00 recupera gli ultimi paper su arXiv...",
            "triggers": [
                {
                    "type": "cron",
                    "schedule": "0 10 * * *",
                    "timezone": "Europe/Rome"
                }
            ],
            "workflow": [
                {
                    "step_id": "fetch_arxiv",
                    "action": "http_get",
                    "params": {
                        "url": "https://export.arxiv.org/api/query?search_query=cat:cs.AI"
                    }
                },
                {
                    "step_id": "parse_and_score",
                    "action": "llm_call",
                    "params": {
                        "prompt": "Analizza i seguenti abstract..."
                    }
                }
            ],
            "permission_policy": {
                "network_outbound": ["arxiv.org"],
                "file_access": ["read_write:/homelab/reports/"]
            },
            "budget": {
                "max_tokens_per_run": 12000,
                "timeout_seconds": 300
            }
        }

        res = self.client.post("/v1/automations", json=raw_proposal, headers=self.headers)
        self.assertEqual(res.status_code, 201, f"Expected 201 Created, got {res.status_code}: {res.text}")
        data = res.json()
        self.assertEqual(data["id"], "ai-paper-daily-briefing")
        self.assertEqual(data["triggers"][0]["cron_expression"], "0 10 * * *")
        self.assertTrue(data["triggers"][0]["id"].startswith("trg_"))
        self.assertEqual(data["workflow"]["initial_step_id"], "fetch_arxiv")
        self.assertEqual(len(data["workflow"]["steps"]), 2)
        self.assertEqual(data["workflow"]["steps"][0]["type"], "deterministic_action")
        self.assertEqual(data["workflow"]["steps"][1]["type"], "agentic_task")
        self.assertEqual(data["budget"]["max_tokens"], 12000)
        self.assertEqual(data["budget"]["max_duration_seconds"], 300)


if __name__ == "__main__":
    unittest.main()



class TestRunCancel(unittest.TestCase):
    """ISS-44: si annulla solo una run non finita, e le sue approvazioni in attesa vengono negate."""

    setUpClass = classmethod(TestAutomationsAPI.setUpClass.__func__)
    tearDownClass = classmethod(TestAutomationsAPI.tearDownClass.__func__)
    _payload = TestAutomationsAPI._payload

    def _run(self, run_id, status):
        from app.automations.db import runs as runs_db
        self.client.post("/v1/automations", json=self._payload("auto_cancel"), headers=self.headers)
        runs_db.create_run({"run_id": run_id, "automation_id": "auto_cancel", "status": status}, db_path=self.db_path)

    def test_finished_run_is_not_cancellable(self):
        self._run("run_cancel_done", "completed")
        res = self.client.post("/v1/automations/runs/run_cancel_done/cancel", headers=self.headers)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["detail"]["code"], "not_cancellable")
        self.assertEqual(self.client.get("/v1/automations/runs/run_cancel_done", headers=self.headers).json()["status"], "completed")

    def test_cancel_denies_the_pending_approval_of_the_run(self):
        self._run("run_cancel_wait", "waiting_approval")
        approvals_db.create_automation_approval({"request_id": "apr_cancel_1", "run_id": "run_cancel_wait",
                                                 "tool_name": "proxmox-mcp__stop_container", "status": "pending",
                                                 "expires_at": "2099-01-01T00:00:00+00:00"},
                                                db_path=self.db_path)
        res = self.client.post("/v1/automations/runs/run_cancel_wait/cancel", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.get("/v1/automations/runs/run_cancel_wait", headers=self.headers).json()["status"], "cancelled")
        self.assertEqual(approvals_db.get_automation_approval("apr_cancel_1", db_path=self.db_path)["status"], "denied")
        self.assertEqual(approvals_db.list_pending_approvals(run_id="run_cancel_wait", db_path=self.db_path), [])
