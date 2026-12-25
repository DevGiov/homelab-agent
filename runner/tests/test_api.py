"""Token, request validation and caps that are decided before a job runs."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import TOKEN, starts, submit, wait_status

from agent_runner.config import ConfigError, parse


def test_health_needs_no_token(client):
    response = client.get("/health", headers={"X-Runner-Token": ""})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["version"]


@pytest.mark.parametrize("headers", [{}, {"X-Runner-Token": "wrong"}, {"X-Runner-Token": TOKEN + "x"}, {"X-Runner-Token": TOKEN[:-1]}])
def test_token_is_required(make_app, headers):
    with make_app() as client:
        del client.headers["X-Runner-Token"]
        for method, path in [("get", "/jobs"), ("post", "/jobs"), ("get", "/jobs/abc"), ("post", "/jobs/abc/cancel"),
                             ("get", "/jobs/abc/stream"), ("delete", "/jobs/abc/branch"),
                             ("get", "/info"), ("get", "/repos"), ("get", "/branches?repo=proj")]:
            response = client.request(method, path, headers=headers, json={})
            assert response.status_code == 401, (method, path)
            assert response.json()["detail"]["code"] == "unauthorized"
        assert client.get("/jobs", headers={"X-Runner-Token": TOKEN}).status_code == 200


@pytest.mark.parametrize(("repo", "status", "code"), [
    ("../outside", 422, "repo_outside_root"),
    ("link", 422, "repo_outside_root"),  # a symlink that points out of the workspace
    ("/etc", 422, "repo_outside_root"),
    (".", 422, "repo_outside_root"),  # the root itself is not a project
    ("plain", 422, "repo_not_git"),  # a folder inside the root's own repo, not a repository root
    ("proj/sub", 422, "repo_not_git"),
    ("missing", 422, "repo_not_git"),
    ("work/secret", 403, "work_not_allowed"),
    ("work/../work/secret", 403, "work_not_allowed"),
])
def test_repo_validation(client, repo, status, code):
    response = client.post("/jobs", json={"cli": "claude", "repo": repo, "brief": "x"})
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert client.get("/jobs").json() == []


def test_work_repo_allowed_when_listed(make_app, tmp_path):
    with make_app(allow_work=["work/secret"]) as client:
        job_id = submit(client, "EDIT:a.txt=1", cli="grok", repo="work/secret")
        job = wait_status(client, job_id, "completed")
        assert job["repo"] == "work/secret"
    assert "--allow-work" in starts(tmp_path, "grok")[0]["argv"]


def test_allow_work_flag_only_for_work(client, tmp_path):
    wait_status(client, submit(client, "EDIT:a.txt=1", cli="grok"), "completed")
    assert "--allow-work" not in starts(tmp_path, "grok")[0]["argv"]


@pytest.mark.parametrize(("body", "code"), [
    ({"cli": "codex"}, "unknown_cli"),
    ({"limits": {"minutes": 46}}, "limit_too_high"),
    ({"base_ref": "nope"}, "bad_base_ref"),
    ({"base_ref": "--output=/tmp/x"}, "bad_base_ref"),
    ({"test_command": ["make", "test"]}, "test_command_not_allowed"),
])
def test_request_rejected(client, body, code):
    response = client.post("/jobs", json={"cli": "claude", "repo": "proj", "brief": "x", **body})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code


def test_request_schema_is_strict(client):
    assert client.post("/jobs", json={"cli": "claude", "repo": "proj", "brief": "x", "extra": 1}).status_code == 422
    assert client.post("/jobs", json={"cli": "claude", "repo": "proj", "brief": "x", "limits": {"hours": 1}}).status_code == 422
    assert client.post("/jobs", json={"cli": "claude", "repo": "proj", "brief": ""}).status_code == 422


def test_test_command_allow_list(make_app):
    allowed = [["make", "test"], ["python", "-m", "pytest", "-q"]]
    with make_app(test_commands={"proj": allowed}) as client:
        ok = client.post("/jobs", json={"cli": "agy", "repo": "proj", "brief": "x", "test_command": ["make", "test"]})
        assert ok.status_code == 202
        for wrong in (["make", "test", "extra"], ["make"], ["sh", "-c", "make test"], ["python", "-m", "pytest"]):
            response = client.post("/jobs", json={"cli": "agy", "repo": "proj", "brief": "x", "test_command": wrong})
            assert response.status_code == 422, wrong
        # the list belongs to the repo: another repo has none
        other = client.post("/jobs", json={"cli": "agy", "repo": "work/secret", "brief": "x", "test_command": ["make", "test"]})
        assert other.status_code == 403


def test_minutes_within_cap_are_passed_to_the_wrapper(client, tmp_path):
    job_id = submit(client, "EDIT:a.txt=1", cli="agy", limits={"minutes": 7})
    assert wait_status(client, job_id, "completed")["minutes"] == 7
    argv = starts(tmp_path, "agy")[0]["argv"]
    assert argv[argv.index("--timeout") + 1] == "7m"


def test_daily_limit(make_app):
    with make_app(limits={"max_jobs_per_day_per_cli": 2}) as client:
        for _ in range(2):
            submit(client, "EDIT:a.txt=1", cli="claude")
        response = client.post("/jobs", json={"cli": "claude", "repo": "proj", "brief": "x"})
        assert response.status_code == 429
        assert response.json()["detail"]["code"] == "daily_limit"
        submit(client, "EDIT:a.txt=1", cli="agy")  # the counter is per CLI


def test_list_and_filter(client):
    job_id = submit(client, "EDIT:a.txt=1", cli="agy")
    wait_status(client, job_id, "completed")
    assert [job["job_id"] for job in client.get("/jobs", params={"status": "completed"}).json()] == [job_id]
    assert client.get("/jobs", params={"status": "working"}).json() == []
    assert client.get("/jobs", params={"status": "bogus"}).status_code == 422
    assert client.get("/jobs/nope").status_code == 404


def test_config_example_parses_and_rejects_typos(tmp_path):
    import tomllib

    example = Path(__file__).parent.parent / "config.example.toml"
    data = tomllib.loads(example.read_text())
    data["workspace_root"] = str(tmp_path)
    config = parse(data)
    assert list(config.clis) == ["claude", "agy", "grok"]
    assert [(spec.output, spec.resume) for spec in config.clis.values()] == [("json", True), ("text", False), ("text", False)]
    assert (config.max_parallel_total, config.max_parallel_per_cli) == (2, 1)
    assert (config.max_jobs_per_day_per_cli, config.max_minutes_per_job) == (10, 45)
    with pytest.raises(ConfigError):
        parse({**data, "limits": {"max_parallel_totl": 3}})
    with pytest.raises(ConfigError):
        parse({**data, "test_commands": {"proj": ["make test"]}})  # a string, not argv


def test_info_reports_clis_caps_and_jobs_today(make_app):
    with make_app(limits={"max_jobs_per_day_per_cli": 7, "max_minutes_per_job": 30}) as client:
        submit(client, "EDIT:a.txt=1", cli="grok")
        body = client.get("/info").json()
    assert [cli["id"] for cli in body["clis"]] == ["claude", "agy", "grok"]  # configuration order
    assert body["limits"] == {"max_parallel_total": 2, "max_parallel_per_cli": 1, "max_jobs_per_day_per_cli": 7,
                              "max_minutes_per_job": 30}
    assert body["jobs_today"] == {"claude": 0, "agy": 0, "grok": 1}


MANIFEST = """
[[repo]]
path = "proj"
branch = "main"
kind = "own"

[[repo]]
path = "work/secret"
branch = "main"
kind = "work"

[[repo]]
path = "clone"
branch = "master"
kind = "clone"

[[repo]]
path = "missing"
kind = "own"

[[repo]]
path = "plain"
kind = "tooling"

[[repo]]
path = "../outside"
kind = "own"
"""


def test_repos_lists_manifest_repos_without_clones_or_work(make_app, workspace):
    (workspace / "workspace.toml").write_text(MANIFEST, encoding="utf-8")
    (workspace / "clone").mkdir()
    (workspace / "clone" / ".git").mkdir()
    with make_app() as client:
        assert client.get("/repos").json() == {"repos": [{"path": "proj", "branch": "main", "kind": "own"}]}
    with make_app(allow_work=["work/secret"]) as client:
        paths = [r["path"] for r in client.get("/repos").json()["repos"]]
    assert paths == ["proj", "work/secret"]


def test_repos_without_manifest_is_empty_and_bad_manifest_is_500(make_app, workspace):
    with make_app() as client:
        assert client.get("/repos").json() == {"repos": []}
        (workspace / "workspace.toml").write_text("[[repo]\npath = ", encoding="utf-8")
        response = client.get("/repos")
    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "bad_manifest"
