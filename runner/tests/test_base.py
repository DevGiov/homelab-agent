"""The commit a job starts from: fetched from the remote, without touching the checkout (T5A_CONTRACT, 1.1)."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import git, init_repo, process_gone, submit, wait_status, wait_until

from agent_runner import base, gitops
from agent_runner.store import Store

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")


@dataclass
class Cloned:
    path: Path  # ws/cloned, the checkout on the runner's machine: nobody pulls here
    remote: Path  # its bare `origin`
    seed: Path  # somebody else's clone, the one that publishes


def commit(repo: Path, name: str, date: str | None = None, branch: str | None = None) -> str:
    if branch:
        git("checkout", "-q", branch, cwd=repo)
    (repo / name).write_text(name + "\n")
    git("add", "-A", cwd=repo)
    old = os.environ.get("GIT_COMMITTER_DATE")
    if date:
        os.environ["GIT_COMMITTER_DATE"] = date
    try:
        git(*IDENTITY, "commit", "-q", "-m", name, cwd=repo)
    finally:
        if date:
            os.environ.pop("GIT_COMMITTER_DATE")
        if old:
            os.environ["GIT_COMMITTER_DATE"] = old
    return git("rev-parse", "HEAD", cwd=repo)


def publish(cloned: Cloned, name: str, branch: str = "main", date: str | None = None) -> str:
    sha = commit(cloned.seed, name, date=date, branch=branch)
    git("push", "-q", "origin", branch, cwd=cloned.seed)
    return sha


@pytest.fixture
def cloned(tmp_path: Path, workspace: Path) -> Cloned:
    """A remote with `main` (its default) and `dev`; the runner's clone has both, on `main`."""
    remote, seed, path = tmp_path / "origin.git", tmp_path / "seed", workspace / "cloned"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    init_repo(seed, {"README.md": "hello\n"})
    git("remote", "add", "origin", str(remote), cwd=seed)
    git("branch", "dev", cwd=seed)
    git("push", "-q", "origin", "main", "dev", cwd=seed)
    git("clone", "-q", str(remote), str(path), cwd=tmp_path)
    git("branch", "-q", "--track", "dev", "origin/dev", cwd=path)
    return Cloned(path, remote, seed)


def declare(workspace: Path, branch: str) -> None:
    (workspace / "workspace.toml").write_text(f'[[repo]]\npath = "cloned"\nkind = "own"\nbranch = "{branch}"\n')


def run(client, **extra: object) -> dict:
    return wait_status(client, submit(client, "EDIT:job.txt=1", cli="agy", repo="cloned", **extra), "completed")


def worktree_event(job: dict) -> dict:
    return next(e["data"] for e in job["events"] if e["kind"] == "worktree")


def parent(cloned: Cloned, job: dict) -> str:
    return git("rev-parse", f"{job['branch']}~1", cwd=cloned.path)


def test_fetches_and_leaves_the_checkout_alone(client, workspace, cloned):
    declare(workspace, "main")
    old = git("rev-parse", "HEAD", cwd=cloned.path)
    new = publish(cloned, "new.txt", date="2026-12-24T10:30:00+01:00")
    (cloned.path / "README.md").write_text("work in progress\n")
    (cloned.path / "draft.txt").write_text("draft\n")
    before = git("status", "--porcelain", cwd=cloned.path)

    job = run(client)

    assert parent(cloned, job) == new and job["base_sha"] == new
    assert git("rev-parse", "HEAD", cwd=cloned.path) == old
    assert git("rev-parse", "main", cwd=cloned.path) == old
    assert git("symbolic-ref", "--short", "HEAD", cwd=cloned.path) == "main"
    assert git("status", "--porcelain", cwd=cloned.path) == before
    assert (cloned.path / "README.md").read_text() == "work in progress\n"
    assert not (cloned.path / "new.txt").exists()
    expected = {"base_sha": new, "base_used": "origin/main", "base_date": "2026-12-24T10:30:00+01:00",
                "fetched": True, "fetch_error": None, "left_out": 0}
    assert {key: job[key] for key in expected} == expected
    assert {key: worktree_event(job)[key] for key in expected} == expected
    assert not [e for e in job["events"] if e["kind"] == "fetch_failed"]


def test_declared_branch_wins_over_default_and_checkout(client, workspace, cloned):
    declare(workspace, "dev")
    publish(cloned, "on-main.txt")
    tip = publish(cloned, "on-dev.txt", branch="dev")
    job = run(client)
    assert (job["base_used"], job["base_sha"]) == ("origin/dev", tip)


@pytest.mark.parametrize("manifest", [None, "gone"])
def test_without_declared_branch_the_remote_default(client, workspace, cloned, manifest):
    if manifest:
        declare(workspace, manifest)  # declared, but nowhere to be found
    tip = publish(cloned, "on-main.txt")
    git("checkout", "-q", "dev", cwd=cloned.path)
    job = run(client)
    assert (job["base_used"], job["base_sha"]) == ("origin/main", tip)


def test_remote_default_as_it_is_now(client, cloned):
    """The remote moved its default branch after the clone: `origin/HEAD` here still says `main`."""
    tip = publish(cloned, "on-dev.txt", branch="dev")
    git("symbolic-ref", "HEAD", "refs/heads/dev", cwd=cloned.remote)
    job = run(client)
    assert (job["base_used"], job["base_sha"]) == ("origin/dev", tip)


def test_declared_branch_only_local(client, workspace, cloned):
    git("checkout", "-q", "-b", "private", cwd=cloned.path)
    tip = commit(cloned.path, "private.txt")
    git("checkout", "-q", "main", cwd=cloned.path)
    declare(workspace, "private")
    job = run(client)
    assert (job["base_used"], job["base_sha"], job["left_out"]) == ("private", tip, 0)


def test_named_branch_remote_wins_over_older_local(client, cloned):
    local = git("rev-parse", "dev", cwd=cloned.path)
    tip = publish(cloned, "on-dev.txt", branch="dev")
    job = run(client, base_ref="dev")
    assert (job["base_used"], job["base_sha"], job["left_out"]) == ("origin/dev", tip, 0)
    assert job["base_ref"] == "dev" and git("rev-parse", "dev", cwd=cloned.path) == local


def test_named_branch_new_on_the_remote(client, cloned):
    """Neither a local branch nor, yet, a remote-tracking one: the request fetches before refusing it."""
    git("branch", "feature", "main", cwd=cloned.seed)
    tip = publish(cloned, "feature.txt", branch="feature")
    job = run(client, base_ref="feature")
    assert (job["base_used"], job["base_sha"]) == ("origin/feature", tip)


def test_named_branch_known_only_as_remote_tracking(client, cloned):
    git("branch", "feature", "main", cwd=cloned.seed)
    tip = publish(cloned, "feature.txt", branch="feature")
    git("fetch", "-q", "origin", cwd=cloned.path)
    git("remote", "set-url", "origin", str(cloned.remote) + ".gone", cwd=cloned.path)
    job = run(client, base_ref="feature")
    assert (job["base_used"], job["base_sha"], job["fetched"]) == ("origin/feature", tip, False)


def test_local_branch_tag_and_commit_as_they_are(client, cloned):
    first = git("rev-parse", "HEAD", cwd=cloned.path)
    git("tag", "v1", cwd=cloned.path)
    git("checkout", "-q", "-b", "mine", cwd=cloned.path)
    mine = commit(cloned.path, "mine.txt")
    git("checkout", "-q", "main", cwd=cloned.path)
    publish(cloned, "later.txt")
    for ref, sha in (("mine", mine), ("v1", first), (first[:10], first), ("HEAD", first)):
        job = run(client, base_ref=ref)
        assert (job["base_used"], job["base_sha"], job["left_out"]) == (ref, sha, 0), ref
    assert git("tag", cwd=cloned.path) == "v1", "a local tag survives the prune"


def test_unknown_ref_is_still_refused(client, cloned):
    response = client.post("/jobs", json={"cli": "agy", "repo": "cloned", "brief": "x", "base_ref": "nowhere"})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "bad_base_ref"


def test_prune(client, cloned):
    git("checkout", "-q", "-b", "temp", cwd=cloned.seed)
    git("push", "-q", "origin", "temp", cwd=cloned.seed)
    git("fetch", "-q", "origin", cwd=cloned.path)
    git("push", "-q", "origin", "--delete", "temp", cwd=cloned.seed)
    git("config", "fetch.pruneTags", "true", cwd=cloned.path)
    git("tag", "kept", cwd=cloned.path)
    run(client)
    assert git("branch", "-r", "--list", "origin/temp", cwd=cloned.path) == ""
    assert git("tag", cwd=cloned.path) == "kept"


@pytest.mark.parametrize("requested", [None, "main"])
def test_unpublished_local_commits_are_counted(client, workspace, cloned, requested):
    declare(workspace, "main")
    commit(cloned.path, "one.txt")
    mine = commit(cloned.path, "two.txt")
    tip = publish(cloned, "theirs.txt")
    job = run(client, **({"base_ref": requested} if requested else {}))
    assert (job["base_used"], job["base_sha"], job["left_out"]) == ("origin/main", tip, 2)
    assert worktree_event(job)["left_out"] == 2
    assert git("rev-parse", "main", cwd=cloned.path) == mine


def test_no_network_runs_from_what_is_there(client, workspace, cloned):
    declare(workspace, "main")
    known = git("rev-parse", "origin/main", cwd=cloned.path)
    publish(cloned, "unseen.txt")
    git("remote", "set-url", "origin", str(cloned.remote) + ".gone", cwd=cloned.path)
    job = run(client)
    assert (job["base_used"], job["base_sha"], job["fetched"]) == ("origin/main", known, False)
    assert "repository" in job["fetch_error"]
    events = [e for e in job["events"] if e["kind"] == "fetch_failed"]
    assert [e["data"]["reason"] for e in events] == [job["fetch_error"]]
    assert worktree_event(job)["fetched"] is False and worktree_event(job)["fetch_error"] == job["fetch_error"]


def test_no_remote_keeps_working(client, workspace):
    head = git("rev-parse", "HEAD", cwd=workspace / "proj")
    job = wait_status(client, submit(client, "EDIT:a.txt=1", cli="agy"), "completed")
    assert (job["base_used"], job["base_sha"], job["fetched"], job["left_out"]) == ("main", head, False, 0)
    assert job["fetch_error"]


def uploadpack(tmp_path: Path, cloned: Cloned, body: str) -> None:
    """Git runs this in place of `git-upload-pack` when the clone talks to its local remote."""
    script = tmp_path / "uploadpack.sh"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    git("config", "remote.origin.uploadpack", str(script), cwd=cloned.path)


def test_failure_reason_has_no_credentials(client, cloned, tmp_path):
    uploadpack(tmp_path, cloned, "echo 'fatal: https://bob:hun@ter2@example.invalid/x.git and "
                                 "https://tok3n@example.invalid and ssh://bob:s3@cret@example.invalid/y' >&2\nexit 1\n")
    job = run(client)
    assert job["fetched"] is False and "example.invalid/x.git" in job["fetch_error"]
    for secret in ("hun", "ter2", "tok3n", "s3", "cret", "bob"):
        assert secret not in job["fetch_error"], secret


def test_fetch_has_a_timeout(client, workspace, cloned, tmp_path, monkeypatch):
    declare(workspace, "main")
    monkeypatch.setattr(gitops, "FETCH_TIMEOUT", 0.5)
    uploadpack(tmp_path, cloned, "sleep 30\n")
    job = run(client)
    assert job["fetched"] is False and "timeout" in job["fetch_error"]


@pytest.mark.parametrize("manifest", ["main", None])  # the fetch alone, then the question about the default branch too
def test_fetch_never_prompts(client, workspace, cloned, tmp_path, monkeypatch, manifest):
    if manifest:
        declare(workspace, manifest)
    for name in ("GIT_ASKPASS", "SSH_ASKPASS"):
        monkeypatch.setenv(name, "/bin/false")
    seen = tmp_path / "env"
    uploadpack(tmp_path, cloned, f'env > "{seen}"\nps -o sid= -p $$ >> "{seen}.sid"\nexec git-upload-pack "$@"\n')
    run(client)
    env = dict(line.split("=", 1) for line in seen.read_text().splitlines() if "=" in line)
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ASKPASS"] == "" and env["SSH_ASKPASS"] == ""
    assert env["SSH_ASKPASS_REQUIRE"] == "never" and env["GCM_INTERACTIVE"] == "never"
    sessions = Path(f"{seen}.sid").read_text().split()
    assert str(os.getsid(0)) not in sessions, "ssh must have no terminal to ask on"


def test_a_stopped_runner_leaves_no_fetch_behind(cloned, tmp_path):
    pid = tmp_path / "pid"
    uploadpack(tmp_path, cloned, f'echo $$ > "{pid}"\nexec sleep 30\n')

    async def stop_while_fetching() -> None:
        task = asyncio.create_task(gitops.fetch(cloned.path))
        while not (pid.exists() and pid.read_text().strip()):
            await asyncio.sleep(0.02)
        stopped = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert time.monotonic() - stopped < 10, "killed, not waited for"

    asyncio.run(stop_while_fetching())
    wait_until(lambda: process_gone(int(pid.read_text())), 5, "the fetch to die")


def test_fetch_and_worktree_inside_the_repository_lock(client, cloned, monkeypatch):
    runner = client.app.state.runner
    held = []
    for owner, name in ((gitops, "fetch"), (base, "choose"), (gitops, "add_worktree")):
        real = getattr(owner, name)

        async def spy(*args, _real=real, _name=name):
            held.append((_name, runner.lock(cloned.path.resolve()).locked()))
            return await _real(*args)

        monkeypatch.setattr(owner, name, spy)
    run(client)
    assert held == [("fetch", True), ("choose", True), ("add_worktree", True)]


def test_database_from_before(tmp_path):
    path = tmp_path / "old.sqlite3"
    Store(path).close()
    db = sqlite3.connect(path)
    for column in ("base_used", "base_date", "fetched", "fetch_error", "left_out", "project", "offline", "model"):
        db.execute(f"ALTER TABLE jobs DROP COLUMN {column}")
    db.execute("INSERT INTO jobs (id, cli, repo, brief, minutes, status, day, created_at, branch) "
               "VALUES ('j1', 'agy', 'proj', 'b', 1, 'completed', 'd', 't', 'agent/j1')")
    db.commit()
    db.close()
    store = Store(path)
    job = store.get("j1")
    assert job is not None
    assert [job[k] for k in ("base_used", "base_date", "fetched", "fetch_error", "left_out")] == [None] * 5
    assert job["project"] is None and job["offline"] is False and job["model"] is None
    store.update("j1", project="alpha", offline=True)
    assert (store.get("j1")["project"], store.get("j1")["offline"]) == ("alpha", True)
    store.close()


# ── GET /branches (T7_1_CONTRACT 2.3) ──────────────────────────────────────────


def leave(cloned: Cloned, branch: str, name: str, date: str, start: str = "main") -> str:
    """Somebody else leaves a commit on `branch` and publishes it."""
    git("checkout", "-q", "-B", branch, start, cwd=cloned.seed)
    sha = commit(cloned.seed, name, date=date)
    git("push", "-q", "origin", branch, cwd=cloned.seed)
    return sha


def branches(client, repo: str = "cloned") -> dict:
    response = client.get("/branches", params={"repo": repo})
    assert response.status_code == 200, response.text
    return response.json()


def test_branches_of_work_newest_first_after_a_fetch(client, workspace, cloned):
    old = leave(cloned, "agent/abc123", "old.txt", "2026-12-01T08:00:00+01:00")
    new = leave(cloned, "wip/pc/notifiche", "new.txt", "2026-12-20T09:30:00+01:00")
    for ignored in ("feature/x", "wipe/x", "agents/x"):
        leave(cloned, ignored, "other.txt", "2026-12-21T09:00:00+01:00")
    git("branch", "wip/never-pushed", cwd=cloned.path)
    publish(cloned, "later.txt", date="2026-12-22T10:00:00+01:00")  # main moves on: both are one behind
    head = git("rev-parse", "HEAD", cwd=cloned.path)

    body = branches(client)

    assert {k: body[k] for k in ("repo", "default", "fetched", "fetch_error")} == {
        "repo": "cloned", "default": "main", "fetched": True, "fetch_error": None}
    assert body["branches"] == [
        {"name": "wip/pc/notifiche", "sha": new, "date": "2026-12-20T09:30:00+01:00", "subject": "new.txt",
         "ahead": 1, "behind": 1},
        {"name": "agent/abc123", "sha": old, "date": "2026-12-01T08:00:00+01:00", "subject": "old.txt",
         "ahead": 1, "behind": 1},
    ]
    assert git("rev-parse", "HEAD", cwd=cloned.path) == head  # the checkout stays where it was
    assert git("status", "--porcelain", cwd=cloned.path) == ""


def test_branches_pruned_from_the_remote_disappear(client, cloned):
    leave(cloned, "wip/pc/gone", "a.txt", "2026-12-01T08:00:00+01:00")
    assert [b["name"] for b in branches(client)["branches"]] == ["wip/pc/gone"]
    git("push", "-q", "origin", "--delete", "wip/pc/gone", cwd=cloned.seed)
    assert branches(client)["branches"] == []


@pytest.mark.parametrize("name", ["wip", "agent"])
def test_a_branch_named_like_the_prefix_is_not_work(client, cloned, name):
    leave(cloned, name, "a.txt", "2026-12-01T08:00:00+01:00")
    assert branches(client)["branches"] == []


def test_branches_are_compared_with_the_declared_branch(client, workspace, cloned):
    declare(workspace, "dev")
    publish(cloned, "one.txt", branch="dev")
    publish(cloned, "two.txt", branch="dev")
    leave(cloned, "wip/pc/x", "x.txt", "2026-12-01T08:00:00+01:00", start="dev")
    publish(cloned, "three.txt", branch="dev")
    leave(cloned, "wip/pc/y", "y.txt", "2026-12-02T08:00:00+01:00", start="main")
    body = branches(client)
    assert body["default"] == "dev"  # the remote's default is main
    assert [(b["name"], b["ahead"], b["behind"]) for b in body["branches"]] == [("wip/pc/y", 1, 3), ("wip/pc/x", 1, 1)]


def test_at_most_fifty_branches_the_newest(client, cloned):
    git("checkout", "-q", "-B", "many", "main", cwd=cloned.seed)
    commit(cloned.seed, "old.txt", date="2026-12-01T08:00:00+01:00")
    names = [f"wip/pc/{n:02d}" for n in range(51)]
    for name in names:
        git("branch", name, cwd=cloned.seed)
    git("push", "-q", "origin", *names, cwd=cloned.seed)
    leave(cloned, "wip/pc/zz-newest", "new.txt", "2026-12-20T08:00:00+01:00")
    found = branches(client)["branches"]
    assert len(found) == 50 and found[0]["name"] == "wip/pc/zz-newest"


def test_branches_without_the_remote_answer_with_what_is_there(client, cloned):
    leave(cloned, "wip/pc/x", "x.txt", "2026-12-01T08:00:00+01:00")
    branches(client)
    cloned.remote.rename(cloned.remote.with_name("away.git"))
    body = branches(client)
    assert body["fetched"] is False and body["fetch_error"]
    assert [b["name"] for b in body["branches"]] == ["wip/pc/x"] and body["default"] == "main"


def test_branches_of_a_repository_without_a_remote(client):
    body = branches(client, "proj")
    assert (body["default"], body["fetched"], body["branches"]) == (None, False, [])


def test_branches_without_a_main_branch_have_no_distance(client, cloned):
    leave(cloned, "wip/pc/x", "x.txt", "2026-12-01T08:00:00+01:00")
    git("symbolic-ref", "HEAD", "refs/heads/nothing", cwd=cloned.remote)  # the remote names no default branch
    git("remote", "set-head", "origin", "--delete", cwd=cloned.path)
    body = branches(client)
    assert body["default"] is None
    assert [(b["name"], b["ahead"], b["behind"]) for b in body["branches"]] == [("wip/pc/x", None, None)]


@pytest.mark.parametrize(("repo", "status", "code"), [
    ("../outside", 422, "repo_outside_root"),
    ("/etc", 422, "repo_outside_root"),
    ("plain", 422, "repo_not_git"),
    ("work/secret", 403, "work_not_allowed"),
])
def test_branches_checks_the_repository_like_a_job(client, repo, status, code):
    response = client.get("/branches", params={"repo": repo})
    assert response.status_code == status and response.json()["detail"]["code"] == code


def test_branches_fetches_under_the_repository_lock(client, cloned, monkeypatch):
    runner = client.app.state.runner
    held = []
    for name in ("fetch", "remote_branches"):
        real = getattr(gitops, name)

        async def spy(*args, _real=real, _name=name):
            held.append((_name, runner.lock(cloned.path.resolve()).locked()))
            return await _real(*args)

        monkeypatch.setattr(gitops, name, spy)
    branches(client)
    assert held == [("fetch", True), ("remote_branches", True)]
