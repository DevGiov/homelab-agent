"""wrappers/opencode-run inside the real area, with a stand-in for `opencode` that prints the events of the real one."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from test_sandbox import area, real  # noqa: F401  (the fixture)

from agent_runner import sandbox

WRAPPER = Path(__file__).parents[1] / "wrappers" / "opencode-run"
FAKE = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
prompt = sys.stdin.read()
config = json.loads((Path.home() / ".config/opencode/opencode.json").read_text())
rules = (Path.home() / ".config/opencode/AGENTS.md").read_text()
Path("seen.json").write_text(json.dumps({"argv": sys.argv[1:], "prompt": prompt, "config": config, "rules": rules, "cwd": os.getcwd(),
    "lock": json.loads((Path.home() / ".config/opencode/package-lock.json").read_text()),
    "modules": (Path.home() / ".config/opencode/node_modules").is_dir()}))
def say(kind, message="m1", **part):
    print(json.dumps({"type": kind, "sessionID": "ses_1", "part": {"messageID": message, **part}}), flush=True)
if "DORMI" in prompt: time.sleep(30)
print("riga che non è JSON")
say("text", text="ci penso")
say("tool_use", tool="bash", state={"input": {"command": "make\\n test"}})
say("tool_use", tool="edit", state={"input": {"filePath": "a.py"}})
if "ERRORE" in prompt:
    print(json.dumps({"type": "error", "sessionID": "ses_1", "error": {"name": "APIError", "data": {"message": "modello assente"}}}))
    sys.exit(1)
if "MUTO" in prompt: sys.exit(0)
say("text", "m2", text="Rapporto:")
say("text", "m2", text="fatto")
"""


@pytest.fixture
def run(area: sandbox.Area, tmp_path: Path):  # noqa: F811
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "opencode").write_text(FAKE)
    (programs / "opencode").chmod(0o755)
    area.programs, area.read_only = (programs,), (WRAPPER,)
    area.env = {"MODEL_URL": sandbox.MODEL_URL, "MODEL_NAME": "il-modello", "MODEL_CONTEXT": "131072", "MODEL_MAX_OUTPUT": "32000"}

    def call(prompt: str, *extra: str) -> tuple[subprocess.CompletedProcess, dict]:
        argv = area.argv([str(WRAPPER), "--dir", str(area.worktree), *extra, "-"])
        done = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=30)
        seen = area.worktree / "seen.json"
        return done, json.loads(seen.read_text()) if seen.exists() else {}

    return call


@real
def test_the_report_is_the_last_message(run) -> None:
    done, seen = run("il brief", "--timeout", "1m", "--session-id", "ignorato")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"result": "Rapporto:\nfatto", "session_id": "ses_1"}
    assert done.stderr.splitlines() == ["bash: make test", "edit: a.py"]
    assert seen["argv"] == ["run", "--format", "json"] and seen["prompt"] == "il brief"
    assert "AGENTS.md" in seen["rules"]


@real
def test_the_configuration_has_one_model_and_no_way_out(run, area: sandbox.Area) -> None:  # noqa: F811
    _, seen = run("x")
    config = seen["config"]
    provider = config["provider"]["local"]
    assert config["enabled_providers"] == ["local"] and provider["options"]["baseURL"] == "http://127.0.0.1:8080/v1"
    assert provider["models"]["coder"]["limit"] == {"context": 131072, "output": 32000}
    denied = {key for key, value in config["permission"].items() if value == "deny"}
    assert denied >= {"webfetch", "websearch", "question"} and config["mcp"] == {}
    assert config["permission"]["external_directory"] == {"*": "deny"} and "progetto" not in seen["rules"]
    assert config["share"] == "disabled" and config["autoupdate"] is False and "--auto" not in seen["argv"]
    assert seen["cwd"] == str(area.worktree)
    # What makes it skip the installation of its library for plugins (Npm.install of 1.18.21)
    assert "@opencode-ai/plugin" in seen["lock"]["packages"][""]["dependencies"] and seen["modules"]


@real
def test_the_folder_of_the_project_is_open_and_named(run, area: sandbox.Area) -> None:  # noqa: F811
    area.env["PROJECT_DIR"] = "/w/schede/demo"
    _, seen = run("x")
    assert list(seen["config"]["permission"]["external_directory"].items()) == [("*", "deny"), ("/w/schede/demo/*", "allow")]
    assert "`/w/schede/demo`, in sola lettura" in seen["rules"]


@real
def test_a_note_resumes_the_session(run) -> None:
    _, seen = run("una nota", "--resume", "ses_1")
    assert seen["argv"] == ["run", "--format", "json", "--session", "ses_1"] and seen["prompt"] == "una nota"


@real
def test_a_note_that_stops_the_first_run_finds_its_session(run) -> None:
    run("il brief", "--session-id", "nostro")
    _, seen = run("una nota", "--resume", "nostro")
    assert seen["argv"][-2:] == ["--session", "ses_1"] and seen["prompt"] == "una nota"


@real
def test_stopped_before_the_session_exists_the_brief_is_not_lost(run) -> None:
    run("DORMI", "--session-id", "nostro", "--timeout", "1s")
    _, seen = run("sveglia", "--resume", "nostro", "--timeout", "1s")
    assert "--session" not in seen["argv"] and seen["prompt"] == "DORMI\n\nNota dell'utente: sveglia"


@real
@pytest.mark.parametrize(("prompt", "extra", "code", "reason"), [
    ("ERRORE", [], 1, "Error: modello assente"), ("DORMI", ["--timeout", "1s"], 124, "Error: tempo finito (1s)"),
])
def test_a_failure_says_why(run, prompt: str, extra: list[str], code: int, reason: str) -> None:
    done, _ = run(prompt, *extra)
    assert done.returncode == code and reason in done.stderr and done.stdout == ""


def test_it_does_not_start_outside_of_the_area(tmp_path: Path) -> None:
    done = subprocess.run([str(WRAPPER), "--dir", str(tmp_path), "-"], input="x", capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MODEL_URL": "http://x"}, timeout=20)
    assert done.returncode == 2 and "area protetta" in done.stderr and not (tmp_path / ".config").exists()
