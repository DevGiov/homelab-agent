"""T5b: publishing a job's branch to `origin` (docs/tasks/T5B_CONTRACT.md, point 1). No network: the remote is a local
bare repository; GitHub addresses are a `url` that only reads back (the push goes to `pushurl`) or pure functions."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from conftest import git, submit, wait_status

from agent_runner import gitops
from agent_runner.store import Store

CREDENTIAL = "ghp_secretsecretsecret"


@pytest.fixture
def remote(tmp_path: Path, workspace: Path) -> Path:
    """A bare `origin` for ws/proj that already has `main`."""
    bare = tmp_path / "origin.git"
    git("init", "-q", "--bare", "-b", "main", str(bare), cwd=tmp_path)
    repo = workspace / "proj"
    git("remote", "add", "origin", str(bare), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return bare


def finished_job(client, brief="EDIT:new.txt=hello"):
    job_id = submit(client, brief)
    wait_status(client, job_id, "completed")
    return job_id


def publish(client, job_id):
    return client.post(f"/jobs/{job_id}/publish")


def code(response) -> str:
    return response.json()["detail"]["code"]


def remote_branches(bare: Path) -> list[str]:
    return git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=bare).splitlines()


def events(client, job_id, kind):
    return [e["data"] for e in client.get(f"/jobs/{job_id}").json()["events"] if e["kind"] == kind]


# ── the table of conditions ────────────────────────────────────────────────────

def test_publish_needs_the_token_and_a_known_job(client, remote):
    assert client.post("/jobs/abc/publish", headers={"X-Runner-Token": "no"}).status_code == 401
    response = publish(client, "nonexistent")
    assert response.status_code == 404 and code(response) == "not_found"


def test_a_running_job_cannot_be_published(client, remote):
    job_id = submit(client, "SLEEP:30")
    response = publish(client, job_id)
    assert response.status_code == 409 and code(response) == "job_running"
    client.post(f"/jobs/{job_id}/cancel")
    wait_status(client, job_id, "canceled")


def test_a_job_without_a_commit_has_nothing_to_publish(client, remote):
    job_id = submit(client, "STDERR:nothing to change")
    wait_status(client, job_id, "completed")
    response = publish(client, job_id)
    assert response.status_code == 409 and code(response) == "nothing_to_publish"
    assert remote_branches(remote) == ["refs/heads/main"]


def test_a_deleted_or_missing_branch_is_not_found(client, workspace, remote):
    gone = finished_job(client)
    assert client.delete(f"/jobs/{gone}/branch").status_code == 200
    response = publish(client, gone)
    assert response.status_code == 404 and code(response) == "branch_not_found"

    lost = finished_job(client, "EDIT:other.txt=x")
    git("branch", "-D", f"agent/{lost}", cwd=workspace / "proj")  # removed by hand: the flag still says it exists
    response = publish(client, lost)
    assert response.status_code == 404 and code(response) == "branch_not_found"
    assert remote_branches(remote) == ["refs/heads/main"]


def test_no_origin_is_no_remote(client, workspace):
    job_id = finished_job(client)
    response = publish(client, job_id)
    assert response.status_code == 409 and code(response) == "no_remote"
    assert client.get(f"/jobs/{job_id}").json()["published_at"] is None


def test_a_remote_that_cannot_be_reached_is_publish_failed(client, workspace, remote, tmp_path):
    job_id = finished_job(client)
    git("remote", "set-url", "origin", str(tmp_path / "does-not-exist.git"), cwd=workspace / "proj")
    response = publish(client, job_id)
    assert response.status_code == 502 and code(response) == "publish_failed"
    assert response.json()["detail"]["message"]
    assert client.get(f"/jobs/{job_id}").json()["published_at"] is None


def test_the_error_of_a_remote_with_credentials_never_shows_them(client, workspace, remote):
    job_id = finished_job(client)
    git("remote", "set-url", "origin", f"https://someone:{CREDENTIAL}@127.0.0.1:9/o/r.git", cwd=workspace / "proj")
    response = publish(client, job_id)
    assert response.status_code == 502 and code(response) == "publish_failed"
    assert CREDENTIAL not in response.text and "someone" not in response.text


def test_a_push_that_hangs_is_cut_at_the_timeout(client, remote, monkeypatch):
    job_id = finished_job(client)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nsleep 30\n")
    hook.chmod(0o755)
    monkeypatch.setattr(gitops, "PUBLISH_TIMEOUT", 1.0)
    started = time.monotonic()
    response = publish(client, job_id)
    assert time.monotonic() - started < 10
    assert response.status_code == 502 and code(response) == "publish_failed" and "timeout" in response.text
    assert client.get(f"/jobs/{job_id}").json()["published_at"] is None


def test_a_hook_that_declines_is_publish_rejected(client, remote):
    job_id = finished_job(client)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no pushes today' >&2\nexit 1\n")
    hook.chmod(0o755)
    response = publish(client, job_id)
    assert response.status_code == 409 and code(response) == "publish_rejected"
    assert remote_branches(remote) == ["refs/heads/main"]


# ── the push ───────────────────────────────────────────────────────────────────

def test_publish_creates_only_the_job_branch_on_the_remote(client, workspace, remote):
    repo = workspace / "proj"
    git("branch", "unrelated", cwd=repo)  # a local branch that must not travel
    main_before = git("rev-parse", "main", cwd=remote)
    job_id = finished_job(client)
    branch = f"agent/{job_id}"

    response = publish(client, job_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["job_id"] == job_id and body["branch"] == branch
    assert body["remote"] == str(remote) and body["compare_url"] is None  # not a GitHub address
    assert remote_branches(remote) == [f"refs/heads/{branch}", "refs/heads/main"]
    assert git("rev-parse", branch, cwd=remote) == git("rev-parse", branch, cwd=repo)
    assert git("rev-parse", "main", cwd=remote) == main_before
    published_at = client.get(f"/jobs/{job_id}").json()["published_at"]
    assert published_at == body["published_at"]
    assert client.get("/jobs").json()[0]["published_at"] == published_at
    assert events(client, job_id, "published") == [{"remote": str(remote), "compare_url": None}]


def test_the_push_command_is_the_exact_refspec_and_never_forced(client, remote, monkeypatch):
    job_id = finished_job(client)
    calls = []
    real = gitops.git

    async def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return await real(*args, **kwargs)

    monkeypatch.setattr(gitops, "git", spy)
    assert publish(client, job_id).status_code == 200
    pushes = [args for args, _ in calls if args[0] == "push"]
    ref = f"refs/heads/agent/{job_id}"
    assert pushes == [("push", "origin", f"{ref}:{ref}")]
    [push_kwargs] = [kwargs for args, kwargs in calls if args[0] == "push"]
    assert push_kwargs["timeout"] == 60.0


def test_a_diverged_remote_branch_is_rejected_and_left_alone(client, workspace, remote, tmp_path):
    job_id = finished_job(client)
    branch = f"agent/{job_id}"
    # someone else already has `agent/<id>` on the remote, with another history
    other = tmp_path / "other"
    git("clone", "-q", str(remote), str(other), cwd=tmp_path)
    git("checkout", "-q", "-b", branch, cwd=other)
    (other / "theirs.txt").write_text("theirs\n")
    git("add", "-A", cwd=other)
    git("-c", "user.name=o", "-c", "user.email=o@example.invalid", "commit", "-q", "-m", "theirs", cwd=other)
    git("push", "-q", "origin", branch, cwd=other)
    theirs = git("rev-parse", branch, cwd=remote)

    response = publish(client, job_id)

    assert response.status_code == 409 and code(response) == "publish_rejected"
    assert response.json()["detail"]["message"]
    assert git("rev-parse", branch, cwd=remote) == theirs  # not forced
    assert client.get(f"/jobs/{job_id}").json()["published_at"] is None
    assert events(client, job_id, "published") == []


def test_a_github_remote_gets_the_address_without_credentials_and_the_compare_link(client, workspace, remote):
    repo = workspace / "proj"
    base = git("rev-parse", "HEAD", cwd=repo)
    job_id = finished_job(client)
    # `url` is what the runner reads and shows; the push goes to `pushurl`, the local bare repository
    git("config", "remote.origin.url", f"https://someone:{CREDENTIAL}@github.com/acme/widgets.git", cwd=repo)
    git("config", "remote.origin.pushurl", str(remote), cwd=repo)

    response = publish(client, job_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["remote"] == "https://github.com/acme/widgets.git"
    assert body["compare_url"] == f"https://github.com/acme/widgets/compare/{base}...agent/{job_id}?expand=1"
    assert CREDENTIAL not in response.text
    detail = client.get(f"/jobs/{job_id}").json()
    assert CREDENTIAL not in str(detail["events"]) and CREDENTIAL not in str(detail)
    assert f"refs/heads/agent/{job_id}" in remote_branches(remote)


def test_publishing_again_pushes_again_and_keeps_the_first_date(client, workspace, remote):
    job_id = finished_job(client)
    first = publish(client, job_id).json()
    time.sleep(1.1)  # the timestamps have a resolution of one second
    second = publish(client, job_id)
    assert second.status_code == 200
    assert second.json()["published_at"] == first["published_at"]
    assert second.json()["compare_url"] == first["compare_url"]
    assert len(events(client, job_id, "published")) == 1
    assert remote_branches(remote).count(f"refs/heads/agent/{job_id}") == 1


# ── pure functions: addresses ──────────────────────────────────────────────────

@pytest.mark.parametrize("url, expected", [
    ("https://user:token@github.com/o/r.git", "https://github.com/o/r.git"),
    ("https://token@github.com/o/r", "https://github.com/o/r"),
    ("http://user:pw@host:8080/o/r.git", "http://host:8080/o/r.git"),
    ("ssh://user:pw@host/o/r.git", "ssh://host/o/r.git"),
    ("ssh://git@host/o/r.git", "ssh://git@host/o/r.git"),
    ("git@github.com:o/r.git", "git@github.com:o/r.git"),
    ("/srv/git/r.git", "/srv/git/r.git"),
    ("fatal: unable to access 'https://u:t@host/o/r.git/': Could not resolve host",
     "fatal: unable to access 'https://host/o/r.git/': Could not resolve host"),
])
def test_strip_credentials(url, expected):
    assert gitops.strip_credentials(url) == expected


@pytest.mark.parametrize("remote, link", [
    ("git@github.com:acme/widgets.git", "https://github.com/acme/widgets/compare/BASE...agent/J?expand=1"),
    ("git@github.com:acme/widgets", "https://github.com/acme/widgets/compare/BASE...agent/J?expand=1"),
    ("https://github.com/acme/widgets.git", "https://github.com/acme/widgets/compare/BASE...agent/J?expand=1"),
    ("https://github.com/acme/widgets", "https://github.com/acme/widgets/compare/BASE...agent/J?expand=1"),
    ("https://github.com/acme/my.repo.git", "https://github.com/acme/my.repo/compare/BASE...agent/J?expand=1"),
    ("https://gitlab.com/acme/widgets.git", None),
    ("git@gitlab.com:acme/widgets.git", None),
    ("https://github.com.evil.example/acme/widgets.git", None),
    ("https://github.com/acme", None),
    ("https://github.com/acme/widgets/extra.git", None),
    ("/srv/git/widgets.git", None),
])
def test_compare_url_forms(remote, link):
    assert gitops.compare_url(remote, "BASE", "agent/J") == link


def test_compare_url_needs_the_base():
    assert gitops.compare_url("git@github.com:acme/widgets.git", None, "agent/J") is None


# ── deleting the branch ────────────────────────────────────────────────────────

def test_delete_of_a_published_branch_deletes_the_remote_one_too(client, workspace, remote):
    job_id = finished_job(client)
    branch = f"agent/{job_id}"
    publish(client, job_id)
    assert f"refs/heads/{branch}" in remote_branches(remote)

    response = client.delete(f"/jobs/{job_id}/branch")

    assert response.status_code == 200
    assert response.json() == {"job_id": job_id, "branch": branch, "deleted": True,
                               "remote_deleted": True, "remote_error": None}
    assert remote_branches(remote) == ["refs/heads/main"]  # only that one branch went
    assert git("branch", "--list", branch, cwd=workspace / "proj") == ""
    assert events(client, job_id, "branch_deleted") == [{"branch": branch, "remote_deleted": True, "remote_error": None}]


def test_delete_of_an_unpublished_branch_leaves_the_remote_alone(client, workspace, remote):
    job_id = finished_job(client)
    # someone pushed a branch with that name by hand: the job never published it, so it is not ours to delete
    git("push", "-q", "origin", f"agent/{job_id}", cwd=workspace / "proj")

    response = client.delete(f"/jobs/{job_id}/branch")

    assert response.status_code == 200
    assert response.json()["remote_deleted"] is None and response.json()["remote_error"] is None
    assert f"refs/heads/agent/{job_id}" in remote_branches(remote)


def test_a_remote_that_fails_does_not_stop_the_local_delete(client, workspace, remote, tmp_path):
    job_id = finished_job(client)
    branch = f"agent/{job_id}"
    repo = workspace / "proj"
    publish(client, job_id)
    git("config", "remote.origin.url", f"https://someone:{CREDENTIAL}@127.0.0.1:9/o/r.git", cwd=repo)

    response = client.delete(f"/jobs/{job_id}/branch")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True and body["remote_deleted"] is False and body["remote_error"]
    assert CREDENTIAL not in response.text and "someone" not in response.text
    assert git("branch", "--list", branch, cwd=repo) == ""
    assert client.get(f"/jobs/{job_id}").json()["branch_deleted"] is True
    assert f"refs/heads/{branch}" in remote_branches(remote)  # still there: the answer said so


def test_a_remote_branch_already_gone_counts_as_deleted(client, workspace, remote):
    job_id = finished_job(client)
    publish(client, job_id)
    git("branch", "-D", f"agent/{job_id}", cwd=remote)
    git("worktree", "prune", cwd=workspace / "proj")

    response = client.delete(f"/jobs/{job_id}/branch")

    assert response.status_code == 200
    assert response.json()["remote_deleted"] is True and response.json()["remote_error"] is None


# ── the store ──────────────────────────────────────────────────────────────────

def test_an_old_database_gets_the_published_at_column(tmp_path):
    path = tmp_path / "old" / "jobs.db"
    path.parent.mkdir()
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE jobs (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, cli TEXT NOT NULL, "
                     "repo TEXT NOT NULL, brief TEXT NOT NULL, base_ref TEXT, base_sha TEXT, test_command TEXT, "
                     "minutes INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, day TEXT NOT NULL, "
                     "created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, session_id TEXT, branch TEXT NOT NULL, "
                     "branch_deleted INTEGER NOT NULL DEFAULT 0, result TEXT)")
        conn.execute("INSERT INTO jobs (id, cli, repo, brief, minutes, status, day, created_at, branch) "
                     "VALUES ('old', 'claude', 'proj', 'b', 5, 'completed', '2026-11-01', '2026-11-01T10:00:00+00:00', 'agent/old')")
    store = Store(path)
    assert store.get("old")["published_at"] is None
    store.update("old", published_at="2026-12-01T10:00:00+00:00")
    store.close()
    store = Store(path)  # opening it again is harmless
    assert store.get("old")["published_at"] == "2026-12-01T10:00:00+00:00"
    store.close()
