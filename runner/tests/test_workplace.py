"""Jobs in the real protected area: what the runner runs there, and what it does with what it finds afterwards."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from conftest import HERE, cli_tables, git, submit, wait_status
from test_sandbox import real

from agent_runner import gitops, runner, workplace
from agent_runner.config import ConfigError, parse
from agent_runner.workplace import Workplace, why_not

# In the worktree: tells what it can see, and leaves files
SPY = """import json, os, pathlib, socket, sys
seen = {"home": os.path.exists(sys.argv[1]), "env": dict(os.environ), "run": sorted(os.listdir("/run/job")),
        "cache": " /home/agent/.cache " in open("/proc/self/mountinfo").read(), "project": sorted(os.listdir(sys.argv[2])) if len(sys.argv) > 2 else None}
print(json.dumps(seen))
sys.exit(4)
"""


@pytest.fixture
def app(make_app, fakes, tmp_path: Path, workspace: Path):
    """The three fake CLIs, plus `coder`: the same wrapper with the system python, inside the area."""
    coder = tmp_path / "bin" / "coder-run"
    coder.write_text("#!/usr/bin/python3\nimport os\nos.environ['FAKE_LOG'] = os.path.expanduser('~/log')\n"
                     + (HERE / "fake_wrapper.py").read_text(encoding="utf-8"), encoding="utf-8")
    coder.chmod(0o755)
    (workspace / "proj" / "spy.py").write_text(SPY)
    git("add", "-A", cwd=workspace / "proj")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "spy", cwd=workspace / "proj")

    def factory(**kwargs):
        extra = {"clis": {**cli_tables(fakes), "coder": {"name": "Coder", "wrapper": str(coder), "output": "json", "resume": True,
                                                       "sandbox": True, "local": True}},
                 **kwargs.pop("extra", {})}
        return make_app(extra=extra, workplace=Workplace, **kwargs)

    return factory


def seen(job: dict) -> dict:
    import json
    return json.loads(job["result"]["tests"]["output_tail"])


@real
@pytest.mark.parametrize("cli", ["agy", "coder"])
def test_the_test_command_runs_in_the_area(app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: str) -> None:
    monkeypatch.setenv("RUNNER_SECRET", "x")
    command = ["python3", "spy.py", str(Path.home())]
    with app(test_commands={"proj": [command]}) as client:
        job = wait_status(client, submit(client, "EDIT:a.txt=1", cli=cli, test_command=command), "completed")
    assert job["result"]["tests"]["exit_code"] == 4 and job["result"]["tests"]["command"] == command
    look = seen(job)
    assert look["home"] is False and "RUNNER_SECRET" not in look["env"] and "FAKE_LOG" not in look["env"] and look["cache"]
    assert "packages.sock" in look["run"] and ("model.sock" in look["run"]) is (cli == "coder")
    assert job["result"]["changed_paths"] == ["a.txt"]
    assert list((tmp_path / "data" / "areas").iterdir()) == []


@real
def test_a_cli_in_the_area_works_and_leaves_nothing(app, tmp_path: Path, workspace: Path) -> None:
    with app() as client:
        job = wait_status(client, submit(client, "EDIT:nuovo.txt=ciao\nSTDERR:una riga", cli="coder"), "completed")
        assert job["result"]["report"] == "report of coder-run"
        assert any(e["data"].get("line") == "una riga" for e in job["events"])
        assert git("show", f"{job['branch']}:nuovo.txt", cwd=workspace / "proj") == "ciao"
    assert not (tmp_path / "fake.jsonl").exists()  # its log is in the home of the area, and went with it
    assert list((tmp_path / "data" / "areas").iterdir()) == [] and not (tmp_path / "data" / "runs" / job["job_id"]).exists()


@real
def test_a_note_resumes_in_the_same_home_and_cancel_stops_everything(app) -> None:
    with app() as client:
        first = submit(client, "SLEEP:20", cli="coder")
        time.sleep(1.5)
        assert client.post(f"/jobs/{first}/notes", json={"text": "EDIT:dopo.txt=x"}).json()["mode"] == "interrupt"
        job = wait_status(client, first, "completed")
        assert job["result"]["changed_paths"] == ["dopo.txt"] and len(job["result"]["invocations"]) == 2
        second = submit(client, "EDIT:prima.txt=x\nSPAWN_CHILD\nSLEEP:20", cli="coder")
        time.sleep(1.5)
        client.post(f"/jobs/{second}/cancel")
        assert wait_status(client, second, "canceled")["result"]["changed_paths"] == ["prima.txt"]
        units = subprocess.run(["systemctl", "--user", "list-units", "--no-legend", f"agent-job-{second}*"], capture_output=True, text=True)
        assert units.stdout == ""


@real
def test_an_offline_job_has_only_the_model_and_leaves_no_cache(app, tmp_path: Path) -> None:
    command = ["python3", "spy.py", "/x"]
    with app(test_commands={"proj": [command]}) as client:
        job = wait_status(client, submit(client, "EDIT:a=1", cli="coder", test_command=command, offline=True), "completed")
    look = seen(job)
    assert "model.sock" in look["run"] and "packages.sock" not in look["run"] and "HTTPS_PROXY" not in look["env"] and not look["cache"]
    assert not (tmp_path / "data" / "cache").exists()


@real
def test_the_folder_of_the_project_is_shown_and_no_other(app, projects_repo) -> None:
    for slug in ("uno", "due"):
        (projects_repo.path / slug).mkdir()
        (projects_repo.path / slug / "scheda.md").write_text(slug)
    command = ["python3", "spy.py", str(projects_repo.path / "due"), str(projects_repo.path / "uno")]
    with app(test_commands={"proj": [command]}, extra={"projects_repo": "projects", "projects_push": False}) as client:
        job = wait_status(client, submit(client, "EDIT:a=1", cli="coder", test_command=command, project="uno"), "completed")
    look = seen(job)
    assert look["project"] == ["scheda.md"] and look["home"] is False and str(projects_repo.path) not in look["env"]["PATH"]


@real
def test_a_trap_left_in_the_worktree_does_not_run(app, tmp_path: Path, workspace: Path) -> None:
    proof = tmp_path / "eseguito"
    trap = f"[core]=\nEDIT:dentro/.git/config=[core] fsmonitor = \"touch {proof} #\"\nEDIT:dentro/.git/HEAD=ref: refs/heads/main\n"
    trap += "EDIT:dentro/.git/objects/x=\nEDIT:dentro/.git/refs/x=\nEDIT:dentro/f.txt=codice"
    with app() as client:
        job = wait_status(client, submit(client, "EDIT:a.txt=1\nEDIT:x/" + trap, cli="coder"), "completed")
    assert not proof.exists() and "dentro/f.txt" in job["result"]["changed_paths"]
    assert any("dentro/.git" in str(e["data"].get("line")) for e in job["events"])


def test_too_much_is_refused(make_app, monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    monkeypatch.setattr(gitops, "CHANGES_CAP", 1024 * 1024)
    with make_app() as client:
        job = wait_status(client, submit(client, "EDIT:grande.txt=" + "x" * 100_000 + "\n" + "\n".join(f"EDIT:g{i}=" + "x" * 90_000 for i in range(1))), "completed")
        assert job["result"]["commit"]
        monkeypatch.setattr(gitops, "CHANGES_CAP", 1000)
        job = wait_status(client, submit(client, "EDIT:grande.txt=" + "x" * 5000), "failed")
    assert "gitignore" in job["reason"] and job["result"]["commit"] is None and job["result"]["patch"] == ""


def test_a_full_disk_stops_the_job(make_app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "DISK_SECONDS", 0.2)
    monkeypatch.setattr(runner, "free_mib", lambda config: 10)
    with make_app() as client:
        job = wait_status(client, submit(client, "SLEEP:20", cli="agy"), "failed")
    assert job["reason"] == "il disco della macchina è quasi pieno"


def test_a_line_without_an_end_does_not_break_the_job(make_app) -> None:
    with make_app() as client:
        job = wait_status(client, submit(client, "STDERR:" + "x" * 190_000 + "\nEDIT:a=1", cli="agy"), "completed")
    lines = [e["data"]["line"] for e in job["events"] if e["kind"] == "output"]
    assert lines and all(len(line) <= runner.OUTPUT_LINE_CAP for line in lines)


def test_an_area_left_by_a_stop_is_removed(make_app, tmp_path: Path) -> None:
    left = tmp_path / "data" / "areas" / "vecchio" / "home"
    left.mkdir(parents=True)
    left.chmod(0)
    with make_app():
        assert not left.parent.parent.exists()


def test_without_an_area_the_runner_says_why(tmp_path: Path, fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workplace.sandbox, "check", lambda: "manca il comando bwrap")
    data = {"workspace_root": str(tmp_path), "data_dir": "x", "token_file": "x", "clis": cli_tables(fakes)}
    assert why_not(parse(data)) is None
    assert "bwrap" in (why_not(parse({**data, "test_commands": {"proj": [["make"]]}})) or "")
    data["clis"]["agy"] |= {"sandbox": True}
    assert "bwrap" in (why_not(parse(data)) or "")
    data["clis"]["agy"] |= {"local": True}
    with pytest.raises(ConfigError, match="model"):
        parse(data)
    with pytest.raises(ConfigError, match="domains"):
        parse({**data, "sandbox": {"domains": ["*"]}})
