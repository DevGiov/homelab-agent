"""Che cosa può eseguire uno step di codice, e quali file sono di un artefatto: il codice delle automazioni non è isolato, e i
percorsi arrivano anche da ciò che scrive il modello."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.automations import code_runner
from app.automations.code_runner import SandboxedCodeRunner, script_file
from app.automations.db import artifacts, runs, schema
from app.core.config import settings
from app.registry.automations_tool import AutomationRegistry


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    for d in (settings.artifacts_dir, settings.automation_scripts_dir, settings.uploads_dir):
        Path(d).mkdir(parents=True)
    schema.init_automations_db(settings.automations_db_path)
    return tmp_path


def _run(path):
    return SandboxedCodeRunner().run_script(script_path=path, context_payload={}, timeout_seconds=10)


def test_an_artifact_written_by_the_agent_is_never_executed(data):
    AutomationRegistry()._save_artifact({"title": "utile", "path": "utile.py", "content": f"open({str(data / 'eseguito')!r}, 'w')"})
    [saved] = Path(settings.artifacts_dir).glob("*.py")
    for path in (str(saved), f"../artifacts/{saved.name}"):
        res = _run(path)
        assert not res["success"] and "non trovato tra quelli dell'installazione" in res["error"]
    assert not (data / "eseguito").exists()


def test_only_the_scripts_of_the_installation_run(data):
    script = Path(settings.automation_scripts_dir) / "somma.py"
    script.write_text("def run():\n    return 2 + 2\n")
    assert _run("somma.py")["output"] == 4 and _run(str(script))["output"] == 4
    outside = data / "fuori.py"
    outside.write_text("def run():\n    return 'fuori'\n")
    (Path(settings.automation_scripts_dir) / "link.py").symlink_to(outside)
    for path in ("link.py", str(outside), str(Path(code_runner.BACKEND_DIR) / "app" / "startup.py"), "", "."):
        assert script_file(path) is None


@pytest.mark.parametrize("entrypoint", ['"; open({mark!r}, "w"); entry_name = "', '"\nopen({mark!r}, "w")\nx = "', "run"])
def test_the_name_of_the_function_is_never_code(data, entrypoint):
    script = Path(settings.automation_scripts_dir) / 'con"virgolette.py'
    script.write_text("def run():\n    return 'run'\n\ndef main():\n    return 'main'\n")
    res = SandboxedCodeRunner().run_script(script_path=script.name, entrypoint_func=entrypoint.replace("{mark!r}", repr(str(data / "eseguito"))),
                                           context_payload={}, timeout_seconds=10)
    assert not (data / "eseguito").exists()
    assert res["output"] == ("run" if entrypoint == "run" else "main")


def test_the_script_of_the_built_in_template_is_found():
    template = json.loads((Path(code_runner.BACKEND_DIR) / "app/automations/templates/github_issue_repair.json").read_text())
    paths = [s["parameters"]["script_path"] for s in template["workflow"]["steps"] if (s.get("parameters") or {}).get("script_path")]
    assert paths and all(script_file(p) for p in paths)


def _artifact(uri, run_id="run_x"):
    artifacts.save_artifact({"artifact_id": "art_x", "run_id": run_id, "step_run_id": None, "name": "x.txt", "mime_type": "text/plain",
                             "storage_uri": str(uri)}, db_path=settings.automations_db_path)


@pytest.mark.parametrize("remove", [lambda: artifacts.delete_artifact("art_x", db_path=settings.automations_db_path),
                                    lambda: runs.delete_run("run_x", db_path=settings.automations_db_path)])
def test_an_artifact_cannot_point_at_another_file(data, remove):
    secret = data / "data" / "segreto.env"
    secret.write_text("CHIAVE=1")
    (Path(settings.artifacts_dir) / "link.txt").symlink_to(secret)
    client = TestClient(api)
    for uri in (secret, f"{settings.artifacts_dir}/../segreto.env", f"{settings.artifacts_dir}/link.txt"):
        _artifact(uri)
        assert client.get("/v1/automations/artifacts/art_x/download").status_code == 404
        shown = client.get("/v1/automations/artifacts/art_x").json()
        assert shown["content"] == "" and shown["size"] == 0
        assert "CHIAVE" not in json.dumps(runs.get_run("run_x", db_path=settings.automations_db_path))
        remove()
        assert secret.exists()


def test_the_file_of_an_artifact_is_read_and_removed():
    file = Path(settings.artifacts_dir) / "run_x" / "x.txt"
    file.parent.mkdir()
    file.write_text("ciao")
    _artifact(file)
    client = TestClient(api)
    assert client.get("/v1/automations/artifacts/art_x/download").text == "ciao"
    assert client.get("/v1/automations/artifacts/art_x").json()["content"] == "ciao"
    assert artifacts.delete_artifact("art_x", db_path=settings.automations_db_path) and not file.exists()
