"""Fixtures: a throwaway workspace with git repos, fake wrappers, and a runner app on top of them.

Everything is offline. The wrappers are copies of fake_wrapper.py: no real CLI is ever started.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_runner import harvest
from agent_runner.api import create_app
from agent_runner.config import parse
from agent_runner.sandbox import PROGRAMS
from agent_runner.workplace import Workplace

TOKEN = "test-token-0123456789abcdef"
HERE = Path(__file__).parent
WRAPPERS = {"claude": "claude-delegate", "agy": "agy-call", "grok": "grok-delegate"}


def git(*args: str, cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def init_repo(path: Path, files: dict[str, str]) -> str:
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", cwd=path)
    for name, content in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(content, encoding="utf-8")
    git("add", "-A", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init", cwd=path)
    return git("rev-parse", "HEAD", cwd=path)


CHECK_PY = """import json, os, sys
with open(os.environ["CHECK_OUT"], "w") as f:
    json.dump(sys.argv[1:], f)
for i in range(3000):
    print("line", i)
sys.exit(5)
"""


@pytest.fixture(autouse=True)
def hermetic_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake.jsonl"))
    monkeypatch.setenv("CHECK_OUT", str(tmp_path / "check-argv.json"))


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    root.mkdir()
    git("init", "-q", "-b", "main", cwd=root)  # the workspace root is itself a repo: a plain subfolder is not a repo root
    init_repo(root / "proj", {"README.md": "hello\n", "AGENTS.md": "rules\n", "check.py": CHECK_PY, "sub/x.txt": "x\n"})
    init_repo(root / "work" / "secret", {"README.md": "secret\n"})
    (root / "plain").mkdir()
    init_repo(tmp_path / "outside", {"README.md": "outside\n"})
    (root / "link").symlink_to(tmp_path / "outside")
    return root


@pytest.fixture
def fakes(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    source = (HERE / "fake_wrapper.py").read_text(encoding="utf-8")
    out = {}
    for cli, name in WRAPPERS.items():
        path = bin_dir / name
        path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
        path.chmod(0o755)
        out[cli] = path
    return out


class OpenWorkplace(Workplace):
    """The commands run on this machine as they are: for the tests about everything else but the protected area."""

    async def open(self) -> None:
        pass

    def wrapper(self, command: list[str]) -> list[str]:
        return command

    tests = wrapper

    def collect(self, base_sha: str, message: str) -> list[str]:
        return [sys.executable, str(PROGRAMS["collect.py"]), self._request(str(self.folder / "git"), base_sha, message)]


def cli_tables(fakes: dict[str, Path]) -> dict[str, dict]:
    """The `[clis.<id>]` tables of the three fake wrappers: claude answers in JSON and can resume, the others do not."""
    tables = {cli: {"name": cli, "wrapper": str(path)} for cli, path in fakes.items()}
    tables["claude"] |= {"output": "json", "resume": True}
    return tables


@pytest.fixture
def make_app(tmp_path: Path, workspace: Path, fakes: dict[str, Path],
             monkeypatch: pytest.MonkeyPatch) -> Callable[..., TestClient]:
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o600)

    def factory(limits: dict | None = None, allow_work: list[str] | None = None,
                test_commands: dict[str, list[list[str]]] | None = None, extra: dict | None = None,
                workplace: type[Workplace] = OpenWorkplace) -> TestClient:
        config = parse({
            "workspace_root": str(workspace),
            "data_dir": str(tmp_path / "data"),
            "token_file": str(token_file),
            "clis": cli_tables(fakes),
            "model": {"url": "http://127.0.0.1:9/v1", "name": "il-modello", "context": 1000},
            "limits": {"stop_grace_seconds": 1, **(limits or {})},
            "allow_work": allow_work or [],
            "test_commands": test_commands or {},
            **(extra or {}),
        })
        if workplace is OpenWorkplace:  # these tests run also where systemd is not there
            monkeypatch.setattr(harvest, "scope", lambda *_: [])
        client = TestClient(create_app(config, workplace))
        client.headers["X-Runner-Token"] = TOKEN
        return client

    return factory


@dataclass
class ProjectsRepo:
    path: Path  # the checkout, ws/projects
    remote: Path  # the local bare repository it pushes to


@pytest.fixture
def projects_repo(tmp_path: Path, workspace: Path) -> ProjectsRepo:
    """ws/projects: a repository with a local bare `origin`, on `main`, with an identity of its own."""
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    path = workspace / "projects"
    init_repo(path, {"README.md": "projects\n"})
    git("config", "user.name", "Projects Test", cwd=path)
    git("config", "user.email", "projects@example.invalid", cwd=path)
    git("remote", "add", "origin", str(remote), cwd=path)
    git("push", "-q", "-u", "origin", "main", cwd=path)
    return ProjectsRepo(path, remote)


@pytest.fixture
def pclient(make_app: Callable[..., TestClient], projects_repo: ProjectsRepo) -> Iterator[TestClient]:
    with make_app(extra={"projects_repo": "projects"}) as c:
        yield c


@pytest.fixture
def client(make_app: Callable[..., TestClient]) -> Iterator[TestClient]:
    with make_app() as c:
        yield c


def fake_log(tmp_path: Path) -> list[dict]:
    path = tmp_path / "fake.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def wait_until(predicate: Callable[[], object], timeout: float = 15.0, what: str = "condition") -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def submit(client: TestClient, brief: str, cli: str = "claude", repo: str = "proj", **extra: object) -> str:
    response = client.post("/jobs", json={"cli": cli, "repo": repo, "brief": brief, **extra})
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def wait_status(client: TestClient, job_id: str, *statuses: str, timeout: float = 15.0) -> dict:
    def done() -> dict | None:
        job = client.get(f"/jobs/{job_id}").json()
        return job if job["status"] in statuses else None

    return wait_until(done, timeout, f"job {job_id} in {statuses}")  # type: ignore[return-value]


def starts(tmp_path: Path, cli: str | None = None) -> list[dict]:
    return [e for e in fake_log(tmp_path) if e["event"] == "start" and (cli is None or e["cli"] == WRAPPERS[cli])]


def process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return True
    return state == "Z"
