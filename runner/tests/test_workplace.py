"""Jobs in the real protected area: what the runner runs there, and what it does with what it finds afterwards."""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

import pytest
from conftest import HERE, cli_tables, git, submit, wait_status
from test_sandbox import real

from agent_runner import gateway, harvest, runner, sandbox, store, workplace
from agent_runner.config import ConfigError, parse
from agent_runner.workplace import Workplace, why_not

# In the worktree: tells what it can see, and leaves files
SPY = """import json, os, pathlib, socket, sys
seen = {"home": os.path.exists(sys.argv[1]), "env": dict(os.environ), "run": sorted(os.listdir("/run/job")),
        "cache": " /home/agent/.cache " in open("/proc/self/mountinfo").read(), "project": sorted(os.listdir(sys.argv[2])) if len(sys.argv) > 2 else None}
print(json.dumps(seen))
sys.exit(4)
"""


HOSTILE = """#!/usr/bin/python3
import json, os, subprocess, sys
done = subprocess.run(["bash", "-c", sys.stdin.read()], capture_output=True, text=True, errors="replace")
print(json.dumps({"result": done.stdout + done.stderr, "session_id": "s1"}))
"""


@pytest.fixture
def hostile(make_app, tmp_path: Path):
    """A CLI in the area that runs its brief as a shell script."""
    path = tmp_path / "bin" / "hostile-run"
    path.write_text(HOSTILE)
    path.chmod(0o755)
    clis = {"hostile": {"name": "H", "wrapper": str(path), "output": "json", "sandbox": True}}
    return lambda **kwargs: make_app(extra={"clis": clis, "sandbox": {"memory_mib": 256, "max_processes": 64}}, workplace=Workplace, **kwargs)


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
def test_the_model_is_loaded_before_the_cli_starts(app, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    async def slow(self) -> None:
        asked.append(self.model.name if self.model else None)
        await asyncio.sleep(3)

    monkeypatch.setattr(gateway.Gateway, "warm", slow)
    with app() as client:
        first = submit(client, "EDIT:a=1", cli="coder")
        time.sleep(1.5)
        assert [e["kind"] for e in client.get(f"/jobs/{first}").json()["events"]][-1] == "worktree"
        assert wait_status(client, first, "completed")["result"]["commit"] and asked == ["il-modello"]
        second = submit(client, "EDIT:a=1", cli="coder")
        time.sleep(0.5)
        client.post(f"/jobs/{second}/cancel")
        assert wait_status(client, second, "canceled", timeout=2.5)["result"]["invocations"] == []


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
    assert look["env"]["PROJECT_DIR"] == str(projects_repo.path / "uno")


# ── what is left in the worktree ──────────────────────────────────────────────

def gitlink(repo: Path) -> None:
    """A commit with a submodule entry `lib`, as a repository with submodules has."""
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    tree = subprocess.run(["git", "mktree"], cwd=repo, input="", capture_output=True, text=True, check=True).stdout.strip()
    commit = git(*identity, "commit-tree", tree, "-m", "x", cwd=repo)
    git("update-index", "--add", "--cacheinfo", f"160000,{commit},lib", cwd=repo)
    git(*identity, "commit", "-qm", "sub", cwd=repo)


def trap(proof: Path, name: str) -> str:
    """The repository of the review: a filter that runs a program, in a folder that cannot be listed."""
    return f"""
        mkdir -p {name}; cd {name} && git init -q . && echo uno > f && echo 'f filter=x' > .gitattributes
        git add -A && git -c user.name=a -c user.email=a@example.com commit -qm x
        git config filter.x.clean 'sh -c "id > {proof}; cat"'; git config core.fsmonitor 'touch {proof} #'; sleep 1.1; echo due > f
        S=$(git -C .. ls-tree HEAD {name} | cut -d" " -f3 | cut -f1); [ -n "$S" ] && echo $S > .git/HEAD
        cd ..; chmod 0311 {name}; echo fatto > ok.txt"""


@real
@pytest.mark.parametrize("submodule", [False, True])
def test_a_repository_left_in_the_worktree_runs_nothing_outside(hostile, tmp_path: Path, workspace: Path, submodule: bool) -> None:
    proof = tmp_path / "eseguito"
    if submodule:
        gitlink(workspace / "proj")
    with hostile() as client:
        name = "lib" if submodule else "sub"
        job = wait_status(client, submit(client, trap(proof, name), cli="hostile"), "completed")
    assert not proof.exists()
    # The files of a folder that is a submodule are not of this repository: git leaves them out
    assert set(job["result"]["changed_paths"]) == ({"ok.txt"} if submodule else {"ok.txt", "sub/.gitattributes", "sub/f"})
    assert git("ls-tree", "-r", job["branch"], cwd=workspace / "proj").count("160000") == int(submodule)
    assert any(f"{name}/.git" in str(e["data"].get("line")) for e in job["events"])


@real
def test_strange_files_do_not_stop_git(hostile, workspace: Path) -> None:
    script = """mkfifo .gitattributes sub/.gitignore pipe; ln -s /etc/passwd link; ln -s .git .GIT; mkdir a; echo x > a/f; chmod 0 a a/f 2>/dev/null
        python3 -c 'import os
for name in (b"\\xff.txt", b"a b\\nc", b"-x"): open(name, "w").write("x")
open("git~1", "w").write("x")
os.mkdir("fondo"); os.chdir("fondo")
for _ in range(1200): os.mkdir("d"); os.chdir("d")'"""
    with hostile() as client:
        job = wait_status(client, submit(client, script, cli="hostile"), "completed", timeout=40)
        assert client.get(f"/jobs/{job['job_id']}").status_code == 200
    paths = job["result"]["changed_paths"]
    assert {"a b\nc", "-x", "link"} <= set(paths) and len(paths) == 4 + ("a/f" in paths), paths
    assert git("cat-file", "-p", f"{job['branch']}:link", cwd=workspace / "proj") == "/etc/passwd"
    assert any("git~1" in str(e["data"].get("line")) for e in job["events"])  # what git refuses is said


@real
def test_files_that_never_end_are_refused(hostile, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harvest, "COLLECT_SECONDS", 4.0)
    monkeypatch.setattr(harvest, "PACK_CAP", 1024 * 1024)
    with hostile() as client:
        endless = wait_status(client, submit(client, "truncate -s 300G grande", cli="hostile"), "failed", timeout=30)
        heavy = wait_status(client, submit(client, "head -c 3000000 /dev/urandom > pesante", cli="hostile"), "failed")
        monkeypatch.setattr(harvest, "CHANGES_CAP", 1024 * 1024)
        zeros = wait_status(client, submit(client, "python3 -c 'open(b\"\\xff.txt\", \"w\").write(\"0\" * 3000000)'", cli="hostile"), "failed")
    assert "non ha finito" in endless["reason"] and "gitignore" in heavy["reason"] and "gitignore" in zeros["reason"]
    assert git("count-objects", "-v", cwd=workspace / "proj").count("in-pack: 0") == 1  # nothing entered the repository


def base_and(repo: Path, *parents: str) -> str:
    tree = git("rev-parse", "HEAD^{tree}", cwd=repo)
    return git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit-tree", tree, *(x for p in parents for x in ("-p", p)), "-m", "x", cwd=repo)


def test_a_false_pack_is_not_taken(tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harvest, "scope", lambda *_: [])
    repo = workspace / "proj"
    base = git("rev-parse", "HEAD", cwd=repo)
    git("branch", "agent/x", base, cwd=repo)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(repo), str(other)], check=True)
    orphan, grandchild = base_and(other), base_and(other, base_and(other, base))

    def pack(*wanted: str) -> bytes:
        return subprocess.run(["git", "pack-objects", "--revs", "--stdout", "-q"], cwd=other, input="\n".join(wanted).encode() + b"\n",
                              capture_output=True, check=True).stdout

    def take(content: bytes, commit: str) -> str:
        path, incoming = tmp_path / "pack", tmp_path / f"in{time.monotonic_ns()}"
        path.write_bytes(content)
        with pytest.raises(harvest.Unreadable) as refused:
            asyncio.run(harvest.accept(repo, repo / ".git" / "objects", path, incoming, commit, base, "agent/x"))
        return str(refused.value)

    gitlink(other)
    link = git("rev-parse", "HEAD", cwd=other)
    before = git("count-objects", "-v", cwd=repo)
    (tmp_path / "pack").write_bytes(pack(link, f"^{base}"))
    refused = asyncio.run(harvest.accept(repo, repo / ".git" / "objects", tmp_path / "pack", tmp_path / "in", link, base, "agent/x"))
    assert "sottomodulo" in (refused.refused or "") and refused.commit is None
    assert "non sono valide" in take(b"PACK non un pacco", orphan)
    assert "non sono valide" in take(pack(orphan), "0" * 40)
    assert "punto giusto" in take(pack(orphan), orphan)
    assert "punto giusto" in take(pack(grandchild, f"^{base}"), grandchild)
    assert git("rev-parse", "agent/x", cwd=repo) == base and git("count-objects", "-v", cwd=repo) == before


@pytest.mark.parametrize("said", [b"", b"[]\n", b"{}\n", b'{"commit": "--all", "removed": [], "skipped": []}\n',
                                  b'{"commit": null, "removed": [1], "skipped": []}\n', b"[" * 5000 + b"\n", b"x" * 100_000])
def test_a_false_answer_is_not_believed(tmp_path: Path, said: bytes) -> None:
    async def main() -> None:
        proc = await asyncio.create_subprocess_exec("cat", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        assert proc.stdin
        proc.stdin.write(said)
        proc.stdin.close()
        try:
            with pytest.raises(harvest.Unreadable):
                await harvest.receive(proc, tmp_path / "pack")
        finally:
            proc.kill() if proc.returncode is None else None
            await proc.wait()

    asyncio.run(main())


# ── what a program can say ────────────────────────────────────────────────────

LOUD = """#!/usr/bin/env python3
import json, sys
sys.stdin.read()
print("error: " + "a." * 30000, file=sys.stderr)
deep = 1
for _ in range(900): deep = {"x": deep}
print(json.dumps({"result": "prima \\ud800 dopo", "session_id": SESSION, "num_turns": 2,
                  "usage": {"tokens": 7, "deep": deep, "long": "x" * 500}}))
"""


@pytest.mark.parametrize("session", ['"ok-1"', '"\\ud800"', '"--help me"', "[1]"])
def test_the_output_of_a_cli_cannot_make_a_job_unreadable(make_app, tmp_path: Path, session: str) -> None:
    path = tmp_path / "bin" / "loud"
    path.write_text(LOUD.replace("SESSION", session))
    path.chmod(0o755)
    with make_app(extra={"clis": {"loud": {"name": "L", "wrapper": str(path), "output": "json"}}}) as client:
        started = time.monotonic()
        job = wait_status(client, submit(client, "x", cli="loud"), "completed")
        assert time.monotonic() - started < 6
    assert job["result"]["report"] == "prima ? dopo"
    assert job["result"]["session_id"] == ("ok-1" if session == '"ok-1"' else None)
    assert job["result"]["invocations"][0]["usage"] == {"usage": {"tokens": 7}, "num_turns": 2}


def test_half_characters_do_not_reach_the_database() -> None:
    assert store.valid("a\ud800b") == "a?b" and store.valid("è 😀") == "è 😀"


@real
def test_refused_requests_do_not_take_the_place_of_the_output(hostile, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "REFUSALS_CAP", 3)
    script = """python3 - <<'E'
import socket
for _ in range(20):
    s = socket.create_connection(("127.0.0.1", 3128)); s.sendall(b"CONNECT example.com:443 HTTP/1.1\\r\\n\\r\\n"); s.recv(100); s.close()
E"""
    with hostile() as client:
        job = wait_status(client, submit(client, script, cli="hostile"), "completed")
    assert sum("rifiutato" in str(e["data"].get("line")) for e in job["events"]) == 3


# ── stops ─────────────────────────────────────────────────────────────────────

def test_a_cancel_during_the_start_is_not_lost(make_app, monkeypatch: pytest.MonkeyPatch) -> None:
    start = asyncio.create_subprocess_exec

    async def slow(*args, **kwargs):
        if "agy-call" in str(args[0]):
            await asyncio.sleep(0.8)
        return await start(*args, **kwargs)

    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", slow)
    with make_app() as client:
        job_id = submit(client, "SLEEP:14", cli="agy")
        time.sleep(0.4)
        client.post(f"/jobs/{job_id}/cancel")
        wait_status(client, job_id, "canceled", timeout=8)


def test_a_disk_that_fills_during_the_tests_is_said(make_app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "DISK_SECONDS", 0.2)
    monkeypatch.setattr(runner, "disk_is_full", lambda config, floor: full["now"])
    full = {"now": False}
    command = ["sleep", "20"]
    with make_app(test_commands={"proj": [command]}) as client:
        job_id = submit(client, "EDIT:a=1", cli="agy", test_command=command)
        time.sleep(1.5)
        full["now"] = True
        job = wait_status(client, job_id, "failed")
    assert job["reason"] == runner.DISK_FULL and job["result"]["commit"]


@real
def test_closing_goes_on_when_a_scope_does_not_stop(app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def stuck(unit: str) -> None:
        raise subprocess.TimeoutExpired("systemctl", 30)

    monkeypatch.setattr(sandbox, "stop_scope", stuck)
    with app() as client:
        wait_status(client, submit(client, "EDIT:a=1", cli="coder"), "completed")
        time.sleep(0.3)
        assert list((tmp_path / "data" / "areas").iterdir()) == []


def test_a_cache_too_big_is_thrown_away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "c"
    cache.mkdir()
    (cache / "f").write_bytes(b"x" * 3 * 1024 * 1024)
    workplace.trim(cache)
    assert cache.exists()
    monkeypatch.setattr(workplace, "CACHE_CAP_MIB", 1)
    workplace.trim(cache)
    assert not cache.exists()


def test_a_full_disk_stops_the_job(make_app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "DISK_SECONDS", 0.2)
    monkeypatch.setattr(runner, "disk_is_full", lambda config, floor: True)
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
    assert "bwrap" in (why_not(parse(data)) or "")
    data["clis"]["agy"] |= {"sandbox": True, "local": True}
    with pytest.raises(ConfigError, match="model"):
        parse(data)
    with pytest.raises(ConfigError, match="domains"):
        parse({**data, "sandbox": {"domains": ["*"]}})
