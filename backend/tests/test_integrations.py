"""Unit test per modulo Integrazioni, Cifratura Credenziali, Parametri e Tool Automazioni."""

import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from imap_server import FakeImap, message

from app.automations.db.schema import init_automations_db
from app.automations.models import AutomationDefinition
from app.automations.templating import render_template
from app.integrations import imap
from app.integrations.manager import IntegrationManager, mask_secrets
from app.registry.manager import get_registry_manager
from app.security.secret_box import decrypt_secrets, encrypt_secrets


class TestIntegrationsAndParameters(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_integrations.db")
        init_automations_db(self.db_path)
        self.mgr = IntegrationManager(db_path=self.db_path)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_encryption_and_decryption(self):
        secrets = {"imap_password": "MySuperSecretPassword123!", "api_token": "ghp_abc123"}
        encrypted = encrypt_secrets(secrets)
        self.assertNotEqual(encrypted, "{}")
        self.assertNotIn("MySuperSecretPassword123!", encrypted)

        decrypted = decrypt_secrets(encrypted)
        self.assertEqual(decrypted, secrets)

    def test_mask_secrets(self):
        secrets = {"imap_password": "Secret", "token": ""}
        masked = mask_secrets(secrets)
        self.assertEqual(masked["imap_password"], "••••••••")
        self.assertTrue(masked["has_imap_password"])
        self.assertEqual(masked["token"], "")
        self.assertFalse(masked["has_token"])

    def test_crud_integration(self):
        data = {
            "id": "email_fastmail",
            "service_type": "email",
            "name": "Fastmail Personale",
            "config": {"imap_host": "imap.fastmail.com", "imap_port": 993, "imap_user": "user@fastmail.com"},
            "secrets": {"imap_password": "app-specific-pwd"},
        }
        saved = self.mgr.save_integration(data)
        self.assertEqual(saved["id"], "email_fastmail")
        self.assertEqual(saved["secrets"]["imap_password"], "••••••••")
        self.assertTrue(saved["secrets"]["has_imap_password"])

        # Recupero con decrypt=True
        detail = self.mgr.get_integration("email_fastmail", decrypt=True)
        self.assertEqual(detail["secrets"]["imap_password"], "app-specific-pwd")

        # Verifica lista
        items = self.mgr.list_integrations()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "email_fastmail")

        # Eliminazione
        del_res = self.mgr.delete_integration("email_fastmail")
        self.assertTrue(del_res)
        self.assertIsNone(self.mgr.get_integration("email_fastmail"))

    def _tested_mailbox(self, **changes):
        """L'esito della prova di una casella sul server finto, e lo stato salvato."""
        server = FakeImap()
        self.addCleanup(server.close)
        for uid in (1, 2, 3):
            server.add(uid, message())
        self.mgr.save_integration({
            "id": "email_test",
            "service_type": "email",
            "name": "Test IMAP",
            "config": {"imap_host": "127.0.0.1", "imap_port": server.port, "imap_user": "user@test.local", "imap_use_ssl": False},
            "secrets": {"imap_password": server.password, **changes},
        })
        res = self.mgr.test_connection("email_test")
        self.assertEqual(server.violations, [])  # sola lettura anche qui
        return res, self.mgr.get_integration("email_test")

    def test_email_connection_test_success(self):
        res, item = self._tested_mailbox()
        self.assertTrue(res["success"], res)
        self.assertIn("INBOX contiene 3 messaggi", res["message"])
        self.assertEqual(item["status"], "connected")

    def test_email_connection_test_with_a_wrong_password(self):
        res, item = self._tested_mailbox(imap_password="sbagliata")
        self.assertEqual((res["success"], res["error"]), (False, imap.REFUSED))
        self.assertEqual((item["status"], item["last_error"]), ("error", imap.REFUSED))  # mai il testo del server

    def test_email_connection_test_without_a_password_does_not_look_elsewhere(self):
        with patch.dict(os.environ, {"IMAP_PASSWORD": "segreta-finta"}):
            res, _ = self._tested_mailbox(imap_password="")
        self.assertEqual((res["success"], res["error"]), (False, imap.INCOMPLETE))

    def testrender_template_dynamic_variables_and_config(self):
        context = {
            "inputs": {"category": "cs.AI", "limit": 5},
            "config": {"category": "cs.AI"},
            "run_id": "run_12345",
            "steps": {"fetch": {"output": {"count": 10}}},
        }
        rendered = render_template(
            "Cerca {{inputs.category}} con max {{inputs.limit}} su data {{date}} per run {{run_id}} e output {{steps.fetch.output.count}}.",
            context
        )
        self.assertIn("cs.AI", rendered)
        self.assertIn("max 5", rendered)
        self.assertIn("run_12345", rendered)
        self.assertIn("output 10", rendered)

        # Test shell date syntax normalization
        shell_path = "/homelab/reports/ai-papers-briefing-$(date +%Y-%m-%d).md"
        norm_path = render_template(shell_path, context)
        self.assertNotIn("$(date", norm_path)
        self.assertTrue(norm_path.startswith("/homelab/reports/ai-papers-briefing-20"))

    def test_automation_definition_with_parameters(self):
        raw_def = {
            "id": "auto_test_params",
            "name": "Test Parameters",
            "parameters": {"email": "alert@homelab.local", "threshold": 80},
            "workflow": [
                {
                    "step_id": "step_1",
                    "action": "http_get",
                    "params": {"url": "https://example.com/api?th={{inputs.threshold}}"}
                }
            ]
        }
        auto_def = AutomationDefinition(**raw_def)
        self.assertEqual(auto_def.parameters["email"], "alert@homelab.local")
        self.assertEqual(auto_def.parameters["threshold"], 80)
        self.assertEqual(auto_def.workflow.steps[0].action_or_tool, "http_get")
        self.assertIn("http_get", auto_def.permission_policy.allowed_tools)

    def test_template_auto_expansion(self):
        # Quando un LLM passa un template come action
        raw_def = {
            "id": "auto_from_tpl_name",
            "name": "Briefing Mattutino Test",
            "workflow": [
                {
                    "name": "Genera Briefing",
                    "action": "daily_email_briefing"
                }
            ]
        }
        auto_def = AutomationDefinition(**raw_def)
        # Deve essere stato espanso nei 4 step reali del template
        self.assertGreaterEqual(len(auto_def.workflow.steps), 3)
        step_tools = [s.action_or_tool for s in auto_def.workflow.steps if s.action_or_tool]
        self.assertIn("email_fetch_unread", step_tools)

    def test_http_get_tool(self):
        reg_mgr = get_registry_manager()
        # Test con un endpoint mock o httpbin/arxiv
        with patch("app.security.network._open") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.headers = {"Content-Type": "application/json"}
            mock_resp.read.return_value = b'{"status": "ok", "items": [1, 2, 3]}'
            mock_open.return_value.__enter__.return_value = mock_resp

            res = reg_mgr.execute_tool(
                "http_get",
                {"url": "https://export.arxiv.org/api/query"},
                allowed_registries=["web"]
            )
            self.assertEqual(res.get("status"), 200)
            self.assertEqual(res.get("data"), {"status": "ok", "items": [1, 2, 3]})


if __name__ == "__main__":
    unittest.main()
