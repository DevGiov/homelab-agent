"""ISS-45: l'automazione avviata dalla chat parte in background, con un contesto suo."""
import threading
from types import SimpleNamespace
from unittest.mock import patch

from app.agent.stream_session import StreamSession, current_session_var
from app.registry.automations_tool import AutomationRegistry


def test_trigger_returns_at_once_and_the_run_does_not_see_the_chat_session():
    release, ran = threading.Event(), threading.Event()
    seen = {}

    class FakeRunner:
        def __init__(self, db_path=None):
            pass

        def start_run(self, automation_id, **kw):
            return SimpleNamespace(run_id="run_bg_1")

        def execute_run(self, run_id):
            seen["session"] = current_session_var.get()
            release.wait(5)
            ran.set()

    token = current_session_var.set(StreamSession("t_chat"))
    try:
        with patch("app.automations.runner.AutomationRunner", FakeRunner):
            out = AutomationRegistry().execute_tool("trigger_automation_run", {"automation_id": "a1"})
    finally:
        current_session_var.reset(token)

    assert out["status"] == "started" and out["run_id"] == "run_bg_1"
    assert not ran.is_set()  # il tool non ha aspettato la run
    release.set()
    assert ran.wait(5)
    assert seen["session"] is None  # uno stop della chat non tocca la run
