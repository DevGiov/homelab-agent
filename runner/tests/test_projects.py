"""The projects repository of the runner: name rules, files, etags, git flow (T4A_CONTRACT 1.1-1.4).

Every test works on a throwaway repository `ws/projects` with a local bare remote: no network.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from conftest import TOKEN, ProjectsRepo, git, submit, wait_status

from agent_runner import projects
from agent_runner.config import ConfigError, parse
from agent_runner.projects import ProjectError, etag_of, split_path

IDENT = ["-c", "user.name=other", "-c", "user.email=other@example.invalid"]


def put(client, slug, path, content="x\n", **body):
    return client.put(f"/projects/{slug}/files/{path}", json={"content": content, **body})


def code(response) -> str:
    return response.json()["detail"]["code"]


def new_project(client, slug="alpha", title="Alpha", goal="Do the thing"):
    response = client.post("/projects", json={"slug": slug, "title": title, "goal": goal})
    assert response.status_code == 201, response.text
    return response.json()


def head(repo: Path) -> str:
    return git("rev-parse", "main", cwd=repo)


def commits(repo: Path) -> list[str]:
    return git("log", "--format=%s", cwd=repo).splitlines()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def other_clone(projects_repo: ProjectsRepo, tmp_path: Path) -> Path:
    clone = tmp_path / "clone"
    git("clone", "-q", str(projects_repo.remote), str(clone), cwd=tmp_path)
    return clone


def commit_in(clone: Path, name: str, content: str = "from elsewhere\n") -> None:
    (clone / name).parent.mkdir(parents=True, exist_ok=True)
    (clone / name).write_text(content)
    git("add", "-A", cwd=clone)
    git(*IDENT, "commit", "-q", "-m", f"add {name}", cwd=clone)


# -- configuration ------------------------------------------------------------------------------------------------


def base_config(workspace: Path, tmp_path: Path, **extra) -> dict:
    return {"workspace_root": str(workspace), "data_dir": str(tmp_path / "d"), "token_file": str(tmp_path / "t"),
            "clis": {"claude": {"name": "Claude Code", "wrapper": "/bin/true"}}, **extra}


def test_config_defaults(workspace, tmp_path):
    config = parse(base_config(workspace, tmp_path))
    assert config.projects_repo is None
    assert (config.projects_branch, config.projects_push, config.projects_max_file_kib) == ("main", True, 512)


def test_config_accepts_projects_keys(workspace, projects_repo, tmp_path):
    config = parse(base_config(workspace, tmp_path, projects_repo="projects", projects_branch="trunk",
                               projects_push=False, limits={"projects_max_file_kib": 8}))
    assert config.projects_repo == projects_repo.path.resolve()
    assert (config.projects_branch, config.projects_push, config.projects_max_file_kib) == ("trunk", False, 8)


@pytest.mark.parametrize("extra", [
    {"projects_repo": "../outside"},  # outside workspace_root
    {"projects_repo": "plain"},  # a folder, not a repository root
    {"projects_repo": "proj/sub"},  # inside a repository, not its root
    {"projects_repo": "work/secret"},  # under work/
    {"projects_repo": "missing"},
    {"projects_repo": "link"},  # a symlink that resolves outside the root
    {"projects_repo": 3},
    {"projects_branch": ""},
    {"projects_branch": "-x"},
    {"projects_branch": "a..b"},
    {"projects_branch": "x y"},
    {"projects_push": "yes"},
    {"limits": {"projects_max_file_kib": 0}},
    {"limits": {"projects_max_file_kib": 1.5}},
    {"projects_unknown": 1},
])
def test_config_rejects(workspace, projects_repo, tmp_path, extra):
    with pytest.raises(ConfigError):
        parse(base_config(workspace, tmp_path, **extra))


def test_config_still_rejects_unknown_limit(workspace, tmp_path):
    with pytest.raises(ConfigError):
        parse(base_config(workspace, tmp_path, limits={"projects_max_kib": 8}))


def test_info_shows_projects_repo(pclient, client):
    assert pclient.get("/info").json()["projects_repo"] == "projects"
    assert client.get("/info").json()["projects_repo"] is None


def test_disabled_without_projects_repo(client):
    calls = [("get", "/projects", None), ("post", "/projects", {"slug": "alpha", "title": "t", "goal": ""}),
             ("get", "/projects/alpha/files", None), ("get", "/projects/alpha/files/a.md", None),
             ("put", "/projects/alpha/files/a.md", {"content": "x"}), ("delete", "/projects/alpha", None)]
    for method, path, body in calls:
        response = client.request(method, path, json=body)
        assert response.status_code == 404, (method, path)
        assert code(response) == "projects_disabled"


def test_routes_need_the_token(pclient):
    del pclient.headers["X-Runner-Token"]
    for method, path in [("get", "/projects"), ("post", "/projects"), ("get", "/projects/alpha/files"),
                         ("get", "/projects/alpha/files/a.md"), ("put", "/projects/alpha/files/a.md"),
                         ("delete", "/projects/alpha")]:
        response = pclient.request(method, path, json={})
        assert response.status_code == 401, (method, path)
    assert pclient.get("/projects", headers={"X-Runner-Token": TOKEN}).status_code == 200


# -- names --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("slug", ["", "a", "A1", "-ab", "a_b", "a.b", "../x", "a/b", "ab\n", "x" * 64, "é1", "a b"])
def test_bad_slugs(pclient, slug):
    response = pclient.post("/projects", json={"slug": slug, "title": "t", "goal": ""})
    assert response.status_code == 422
    assert code(response) == "bad_slug"
    assert commits(pclient.app.state.runner.config.projects_repo) == ["init"]


@pytest.mark.parametrize("slug", ["ab", "a-1", "0x", "x" * 63])
def test_good_slugs(pclient, slug):
    assert new_project(pclient, slug)["slug"] == slug


GOOD_PATHS = ["a.md", "notes.txt", "d.json", "c.yaml", "c.yml", "c.toml", "t.csv", "a/b/c/d/e/f.md", "_x.md", "A-b_c.1.md",
              "x" * 96 + ".md"]
BAD_PATHS = [
    "", "a", "a.exe", "a.md.exe", "a.sh", ".md", ".hidden.md", "a/.hidden.md", ".git/config.md", "a/../b.md", "../a.md",
    "./a.md", "a//b.md", "a/", "/a.md", "a b.md", "a\\b.md", "a:b.md", "é.md", "a.md\n", "a/b/c/d/e/f/g.md", "x" * 101 + ".md",
    "AGENTS.md", "agents.md", "sub/AGENTS.md", "a/b/Agents.md", "AGENTS.md/x.md",
]


@pytest.mark.parametrize("path", GOOD_PATHS)
def test_good_paths(path):
    assert split_path(path) == path.split("/")


@pytest.mark.parametrize("path", BAD_PATHS)
def test_bad_paths(path):
    with pytest.raises(ProjectError) as err:
        split_path(path)
    assert (err.value.status, err.value.code) == (422, "bad_path")


@pytest.mark.parametrize("path", [".hidden.md", "a.exe", "noext", "a/b/c/d/e/f/g.md", "a%20b.md", "AGENTS.md",
                                  "sub/agents.md", "%2e%2e/x.md", "a/%2e%2e/b.md", "a%5Cb.md", "a.sh"])
def test_bad_paths_over_http(pclient, path):
    new_project(pclient)
    for response in (put(pclient, "alpha", path), pclient.get(f"/projects/alpha/files/{path}")):
        assert response.status_code == 422, (path, response.text)
        assert code(response) == "bad_path"
    assert not (pclient.app.state.runner.config.projects_repo / "alpha" / "a.exe").exists()


def test_nested_path_creates_folders(pclient, projects_repo):
    new_project(pclient)
    assert put(pclient, "alpha", "a/b/c.md", "deep\n").status_code == 200
    assert (projects_repo.path / "alpha/a/b/c.md").read_text() == "deep\n"


def test_symlinks_cannot_be_followed(pclient, projects_repo, tmp_path):
    new_project(pclient)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "secret.md").write_text("secret\n")
    folder = projects_repo.path / "alpha"
    (folder / "evil").symlink_to(outside)
    (folder / "file.md").symlink_to(outside / "secret.md")
    (folder / "dangling.md").symlink_to(outside / "missing.md")
    (projects_repo.path / "linked").symlink_to(outside)
    before = head(projects_repo.path)

    for response in (put(pclient, "alpha", "evil/new.md"), put(pclient, "alpha", "evil/secret.md", "pwn\n"),
                     pclient.get("/projects/alpha/files/evil/secret.md"), put(pclient, "alpha", "file.md", "pwn\n"),
                     pclient.get("/projects/alpha/files/file.md"), put(pclient, "alpha", "dangling.md", "pwn\n")):
        assert response.status_code == 422, response.text
        assert code(response) == "bad_path"
    assert put(pclient, "linked", "x.md").status_code == 404  # a symlink where the project folder should be
    assert pclient.get("/projects/linked/files").status_code == 404
    assert pclient.post("/projects", json={"slug": "linked", "title": "t", "goal": ""}).status_code == 409

    assert (outside / "secret.md").read_text() == "secret\n"
    assert sorted(p.name for p in outside.iterdir()) == ["secret.md"]
    assert head(projects_repo.path) == before
    listed = [f["path"] for f in pclient.get("/projects/alpha/files").json()["files"]]
    assert listed == ["README.md", "brief.md", "plan.md"]  # the symlinks are not listed
    assert "linked" not in [p["slug"] for p in pclient.get("/projects").json()["projects"]]


def test_symlinks_inside_the_project_are_refused_too(pclient, projects_repo):
    new_project(pclient)
    folder = projects_repo.path / "alpha"
    (folder / "real").mkdir()
    (folder / "real" / "x.md").write_text("real\n")
    (folder / "alias").symlink_to(folder / "real")  # points inside the project: still a link
    (folder / "alias.md").symlink_to(folder / "README.md")
    before = (folder / "README.md").read_text()
    for response in (put(pclient, "alpha", "alias/x.md", "pwn\n"), pclient.get("/projects/alpha/files/alias/x.md"),
                     put(pclient, "alpha", "alias.md", "pwn\n"), pclient.get("/projects/alpha/files/alias.md")):
        assert (response.status_code, code(response)) == (422, "bad_path")
    assert (folder / "README.md").read_text() == before and (folder / "real" / "x.md").read_text() == "real\n"
    assert [f["path"] for f in pclient.get("/projects/alpha/files").json()["files"]] == [
        "README.md", "brief.md", "plan.md", "real/x.md"]


def test_a_file_in_the_middle_of_the_path_is_refused(pclient):
    new_project(pclient)
    response = put(pclient, "alpha", "README.md/x.md")
    assert (response.status_code, code(response)) == (422, "bad_path")


def test_agents_md_is_never_written_or_listed(pclient, projects_repo):
    new_project(pclient)
    folder = projects_repo.path / "alpha"
    (folder / "sub").mkdir()
    (folder / "AGENTS.md").write_text("rules\n")
    (folder / "sub" / "agents.md").write_text("rules\n")
    for path in ("AGENTS.md", "sub/agents.md", "sub/AGENTS.md"):
        assert put(pclient, "alpha", path, "pwn\n").status_code == 422
        assert pclient.get(f"/projects/alpha/files/{path}").status_code == 422
    assert (folder / "AGENTS.md").read_text() == "rules\n"
    assert "AGENTS.md" not in [f["path"] for f in pclient.get("/projects/alpha/files").json()["files"]]
    assert [f["path"] for f in pclient.get("/projects/alpha/files").json()["files"]] == ["README.md", "brief.md", "plan.md"]


# -- creation -----------------------------------------------------------------------------------------------------


def test_create_project(pclient, projects_repo):
    result = new_project(pclient, "alpha", "Alpha one", "Ship it")
    assert set(result) == {"slug", "commit", "pushed", "push_error"}
    assert result["pushed"] is True and result["push_error"] is None
    folder = projects_repo.path / "alpha"
    assert (folder / "README.md").read_text() == "# Alpha one\n\nShip it\n"
    assert (folder / "brief.md").read_text() == "# Brief\n"
    assert (folder / "plan.md").read_text() == "# Piano\n"
    assert commits(projects_repo.path) == ["project alpha: create", "init"]
    assert git("rev-parse", "HEAD", cwd=projects_repo.path) == result["commit"]
    assert sorted(git("show", "--name-only", "--format=", "HEAD", cwd=projects_repo.path).split()) == [
        "alpha/README.md", "alpha/brief.md", "alpha/plan.md"]
    assert git("status", "--porcelain", cwd=projects_repo.path) == ""
    assert head(projects_repo.remote) == result["commit"]


def test_create_twice_is_a_conflict(pclient, projects_repo):
    new_project(pclient)
    before = head(projects_repo.path)
    response = pclient.post("/projects", json={"slug": "alpha", "title": "Again", "goal": ""})
    assert (response.status_code, code(response)) == (409, "project_exists")
    assert (projects_repo.path / "alpha/README.md").read_text() == "# Alpha\n\nDo the thing\n"
    assert head(projects_repo.path) == before


def test_create_refuses_an_existing_folder_even_if_untracked(pclient, projects_repo):
    (projects_repo.path / "mine").mkdir()
    response = pclient.post("/projects", json={"slug": "mine", "title": "t", "goal": ""})
    assert (response.status_code, code(response)) == (409, "project_exists")


@pytest.mark.parametrize("body", [
    {"slug": "ok-slug", "title": "", "goal": ""},
    {"slug": "ok-slug", "title": "x" * 201, "goal": ""},
    {"slug": "ok-slug", "title": "t", "goal": "x" * 20_001},
    {"slug": "ok-slug", "title": "t", "goal": "", "extra": 1},
])
def test_create_validates_the_body(pclient, projects_repo, body):
    assert pclient.post("/projects", json=body).status_code == 422
    assert not (projects_repo.path / "ok-slug").exists()


@pytest.mark.parametrize("title", ["two\nlines", "nul\0here"])
def test_title_is_one_line_of_text(pclient, projects_repo, title):
    response = pclient.post("/projects", json={"slug": "ok-slug", "title": title, "goal": ""})
    assert (response.status_code, code(response)) == (422, "bad_content")
    assert not (projects_repo.path / "ok-slug").exists()


def test_create_accepts_the_longest_title_and_goal(pclient):
    new_project(pclient, "big", "t" * 200, "g" * 20_000)


def test_create_failure_leaves_nothing_behind(make_app, projects_repo):
    lock = projects_repo.path / ".git" / "index.lock"  # un altro git al lavoro: add e commit falliscono
    lock.write_text("")
    with make_app(extra={"projects_repo": "projects"}) as client:
        response = client.post("/projects", json={"slug": "alpha", "title": "t", "goal": ""})
        assert (response.status_code, code(response)) == (500, "commit_failed")
        assert not (projects_repo.path / "alpha").exists()
    lock.unlink()
    assert git("status", "--porcelain", cwd=projects_repo.path) == ""


# -- reading and writing ------------------------------------------------------------------------------------------


def test_write_read_and_etag(pclient, projects_repo):
    new_project(pclient)
    created = put(pclient, "alpha", "notes/a.md", "hello è\n")
    assert created.status_code == 200
    body = created.json()
    assert set(body) == {"path", "etag", "commit", "created", "pushed", "push_error"}
    assert body["created"] is True and body["pushed"] is True and body["push_error"] is None
    assert body["path"] == "notes/a.md"
    assert body["etag"] == sha("hello è\n") == etag_of("hello è\n".encode())
    assert body["commit"] == git("rev-parse", "HEAD", cwd=projects_repo.path)
    assert commits(projects_repo.path)[0] == "project alpha: update notes/a.md"

    read = pclient.get("/projects/alpha/files/notes/a.md").json()
    assert read == {"path": "notes/a.md", "content": "hello è\n", "size": len("hello è\n".encode()), "etag": body["etag"]}

    updated = put(pclient, "alpha", "notes/a.md", "v2\n", message="second version", etag=body["etag"]).json()
    assert updated["created"] is False and updated["etag"] == sha("v2\n")
    assert commits(projects_repo.path)[0] == "project alpha: second version"
    assert head(projects_repo.remote) == updated["commit"]


def test_missing_things_are_404(pclient):
    new_project(pclient)
    assert code(pclient.get("/projects/alpha/files/none.md")) == "file_not_found"
    assert code(pclient.get("/projects/nope/files")) == "project_not_found"
    assert code(pclient.get("/projects/nope/files/a.md")) == "project_not_found"
    assert code(put(pclient, "nope", "a.md")) == "project_not_found"
    assert pclient.get("/projects/alpha/files/sub").status_code == 422  # no extension
    assert pclient.get("/projects/alpha/files/sub.md").status_code == 404
    assert code(pclient.get("/projects/BAD/files")) == "bad_slug"


def test_a_folder_is_not_a_file(pclient, projects_repo):
    new_project(pclient)
    (projects_repo.path / "alpha" / "dir.md").mkdir()
    assert code(pclient.get("/projects/alpha/files/dir.md")) == "file_not_found"
    assert (put(pclient, "alpha", "dir.md").status_code, code(put(pclient, "alpha", "dir.md"))) == (422, "bad_path")


def test_etag_conflicts(pclient, projects_repo):
    new_project(pclient)
    first = put(pclient, "alpha", "a.md", "one\n").json()
    before = head(projects_repo.path)

    stale = put(pclient, "alpha", "a.md", "two\n", etag=sha("something else\n"))
    assert (stale.status_code, code(stale)) == (409, "conflict")
    assert stale.json()["detail"]["etag"] == first["etag"]
    assert (projects_repo.path / "alpha/a.md").read_text() == "one\n"

    must_not_exist = put(pclient, "alpha", "a.md", "two\n", etag=None)
    assert (must_not_exist.status_code, code(must_not_exist)) == (409, "conflict")
    assert must_not_exist.json()["detail"]["etag"] == first["etag"]

    gone = put(pclient, "alpha", "missing.md", "x\n", etag=first["etag"])
    assert (gone.status_code, code(gone)) == (409, "conflict")
    assert gone.json()["detail"]["etag"] is None
    assert not (projects_repo.path / "alpha/missing.md").exists()
    assert head(projects_repo.path) == before

    fresh = put(pclient, "alpha", "new.md", "x\n", etag=None)  # null: "must not exist"
    assert fresh.status_code == 200 and fresh.json()["created"] is True
    assert put(pclient, "alpha", "a.md", "three\n", etag=first["etag"]).status_code == 200
    assert put(pclient, "alpha", "a.md", "four\n").status_code == 200  # no etag: no check


def test_etag_change_made_outside_is_detected(pclient, projects_repo):
    new_project(pclient)
    first = put(pclient, "alpha", "a.md", "one\n").json()
    (projects_repo.path / "alpha/a.md").write_text("edited on the PC\n")
    response = put(pclient, "alpha", "a.md", "two\n", etag=first["etag"])
    assert (response.status_code, code(response)) == (409, "conflict")
    assert response.json()["detail"]["etag"] == sha("edited on the PC\n")


def test_identical_content_makes_no_commit(pclient, projects_repo):
    new_project(pclient)
    first = put(pclient, "alpha", "a.md", "same\n").json()
    before = commits(projects_repo.path)
    again = put(pclient, "alpha", "a.md", "same\n", message="no change")
    assert again.status_code == 200
    body = again.json()
    assert body["commit"] is None and body["created"] is False and body["etag"] == first["etag"]
    assert commits(projects_repo.path) == before
    also = put(pclient, "alpha", "a.md", "same\n", etag=first["etag"]).json()
    assert also["commit"] is None


def test_commit_holds_only_that_file(pclient, projects_repo):
    new_project(pclient)
    folder = projects_repo.path / "alpha"
    (folder / "plan.md").write_text("# Piano\nuncommitted edit\n")  # a change of the user, not ours
    (folder / "stray.md").write_text("untracked\n")
    git("add", "stray.md", cwd=folder)  # staged by someone else
    put(pclient, "alpha", "a.md", "ours\n")
    assert git("show", "--name-only", "--format=", "HEAD", cwd=projects_repo.path) == "alpha/a.md"
    status = git("status", "--porcelain", cwd=projects_repo.path).splitlines()
    assert sorted(line.strip() for line in status) == ["A  alpha/stray.md", "M alpha/plan.md"]  # the user's changes are still theirs


def test_commit_message_default_and_custom(pclient, projects_repo):
    new_project(pclient)
    put(pclient, "alpha", "a.md", "1\n")
    put(pclient, "alpha", "a.md", "2\n", message="  tidy up  ")
    put(pclient, "alpha", "a.md", "3\n", message="")
    assert commits(projects_repo.path)[:3] == ["project alpha: update a.md", "project alpha: tidy up", "project alpha: update a.md"]
    assert put(pclient, "alpha", "a.md", "4\n", message="x" * 201).status_code == 422
    assert code(put(pclient, "alpha", "a.md", "4\n", message="a\0b")) == "bad_content"


def test_content_rules(make_app, projects_repo):
    with make_app(limits={"projects_max_file_kib": 1}, extra={"projects_repo": "projects"}) as client:
        new_project(client)
        assert code(put(client, "alpha", "a.md", "nul\0byte")) == "bad_content"
        lone = client.put("/projects/alpha/files/a.md", content=b'{"content": "\\ud800 lone surrogate"}',
                          headers={"Content-Type": "application/json"})
        assert (lone.status_code, code(lone)) == (422, "bad_content")
        too_big = put(client, "alpha", "a.md", "x" * 1025)
        assert (too_big.status_code, code(too_big)) == (413, "too_large")
        assert put(client, "alpha", "a.md", "x" * 1024).status_code == 200
        assert put(client, "alpha", "b.md", "é" * 513).status_code == 413  # the limit counts bytes
        assert put(client, "alpha", "c.md", "").status_code == 200  # empty is text
        # a file that is too big, or not text, made outside is neither listed nor read
        (projects_repo.path / "alpha/big.md").write_text("y" * 2000)
        (projects_repo.path / "alpha/bin.md").write_bytes(b"\xff\xfe\x00")
        listed = [f["path"] for f in client.get("/projects/alpha/files").json()["files"]]
        assert "big.md" not in listed and "bin.md" not in listed
        assert client.get("/projects/alpha/files/big.md").status_code == 413
        assert client.get("/projects/alpha/files/bin.md").status_code == 422


def test_listing_files(pclient, projects_repo):
    new_project(pclient)
    put(pclient, "alpha", "z/deep.md", "z\n")
    put(pclient, "alpha", "a.csv", "1,2\n")
    folder = projects_repo.path / "alpha"
    (folder / ".hidden.md").write_text("h\n")
    (folder / "image.png").write_bytes(b"\x89PNG")
    (folder / ".git-like").mkdir()
    (folder / ".git-like" / "x.md").write_text("h\n")
    (folder / "d1/d2/d3/d4/d5/d6").mkdir(parents=True)
    (folder / "d1/d2/d3/d4/d5/d6/too-deep.md").write_text("h\n")
    listing = pclient.get("/projects/alpha/files").json()
    assert listing["slug"] == "alpha"
    assert [f["path"] for f in listing["files"]] == ["README.md", "a.csv", "brief.md", "plan.md", "z/deep.md"]
    one = next(f for f in listing["files"] if f["path"] == "a.csv")
    assert one == {"path": "a.csv", "size": 4, "etag": sha("1,2\n")}


def test_list_projects(pclient, projects_repo):
    new_project(pclient, "newest", "The newest", "goal")
    old = projects_repo.path / "old-one"
    old.mkdir()
    (old / "plan.md").write_text("# Piano\n")  # no README: the title is the slug
    git("add", "-A", cwd=projects_repo.path)
    env = {**os.environ, "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z", "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z"}
    subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=projects_repo.path, env=env, check=True)
    (projects_repo.path / "not a slug").mkdir()
    (projects_repo.path / "X").mkdir()
    (projects_repo.path / "plain-file.md").write_text("x\n")
    listing = pclient.get("/projects").json()
    assert listing["repo"] == "projects"
    assert [p["slug"] for p in listing["projects"]] == ["newest", "old-one"]
    newest, old_one = listing["projects"]
    assert newest["title"] == "The newest" and newest["files"] == 3
    assert old_one["title"] == "old-one" and old_one["files"] == 1
    assert old_one["updated_at"].startswith("2020-01-01T00:00:00")
    assert newest["updated_at"] > old_one["updated_at"]


# -- git ----------------------------------------------------------------------------------------------------------


def test_push_reaches_the_remote(pclient, projects_repo):
    new_project(pclient)
    result = put(pclient, "alpha", "a.md", "pushed\n").json()
    assert result["pushed"] is True
    assert head(projects_repo.remote) == head(projects_repo.path) == result["commit"]
    assert git("show", "main:alpha/a.md", cwd=projects_repo.remote) == "pushed"
    assert git("for-each-ref", "--format=%(refname)", cwd=projects_repo.remote) == "refs/heads/main"


def test_commits_use_the_runner_identity_not_the_repository_one(pclient, projects_repo):
    new_project(pclient)
    put(pclient, "alpha", "a.md", "x\n")
    authors = git("log", "--format=%an <%ae>|%cn", "-2", cwd=projects_repo.path).splitlines()
    assert authors == ["agent-runner <agent-runner@localhost>|agent-runner"] * 2


def test_push_only_goes_to_the_configured_branch(make_app, projects_repo):
    git("checkout", "-q", "-b", "trunk", cwd=projects_repo.path)
    git("push", "-q", "-u", "origin", "trunk", cwd=projects_repo.path)
    main_before = head(projects_repo.remote)
    with make_app(extra={"projects_repo": "projects", "projects_branch": "trunk"}) as client:
        result = new_project(client)
        assert result["pushed"] is True
        assert git("rev-parse", "trunk", cwd=projects_repo.remote) == result["commit"]
    assert head(projects_repo.remote) == main_before


def test_push_disabled(make_app, projects_repo):
    with make_app(extra={"projects_repo": "projects", "projects_push": False}) as client:
        before = head(projects_repo.remote)
        result = new_project(client)
        assert result["pushed"] is False and result["push_error"] is None
        written = put(client, "alpha", "a.md", "local\n").json()
        assert written["pushed"] is False and written["commit"]
        assert head(projects_repo.remote) == before
        assert head(projects_repo.path) == written["commit"]


def test_a_failing_push_keeps_the_commit_and_the_next_write_retries(pclient, projects_repo, tmp_path):
    new_project(pclient)
    moved = tmp_path / "remote-away.git"
    projects_repo.remote.rename(moved)
    failed = put(pclient, "alpha", "a.md", "while offline\n")
    assert failed.status_code == 200  # the file is saved, only the push failed
    body = failed.json()
    assert body["pushed"] is False and body["push_error"] and body["commit"]
    assert head(projects_repo.path) == body["commit"]
    assert commits(projects_repo.path)[0] == "project alpha: update a.md"
    assert (projects_repo.path / "alpha/a.md").read_text() == "while offline\n"

    still = put(pclient, "alpha", "b.md", "still offline\n").json()  # a pull that fails does not stop a write
    assert still["pushed"] is False and still["commit"]

    moved.rename(projects_repo.remote)
    healed = put(pclient, "alpha", "c.md", "back online\n").json()
    assert healed["pushed"] is True and healed["push_error"] is None
    assert head(projects_repo.remote) == healed["commit"]
    assert git("log", "--format=%s", "-4", cwd=projects_repo.remote).splitlines() == [
        "project alpha: update c.md", "project alpha: update b.md", "project alpha: update a.md", "project alpha: create"]


def test_a_rejected_push_is_never_forced(pclient, projects_repo, tmp_path, monkeypatch):
    from agent_runner.projects import Projects
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "elsewhere.md")
    git("push", "-q", "origin", "main", cwd=clone)
    remote_head = head(projects_repo.remote)

    async def no_pull(self):  # the remote moves after our pull: the race a force would win
        return None

    monkeypatch.setattr(Projects, "prepare", no_pull)
    body = put(pclient, "alpha", "a.md", "ours\n").json()
    assert body["pushed"] is False and body["push_error"] and body["commit"]
    assert head(projects_repo.remote) == remote_head


def test_a_push_that_hangs_is_cut(pclient, projects_repo, monkeypatch):
    from agent_runner import projects
    new_project(pclient)
    hook = projects_repo.remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nsleep 30\n")
    hook.chmod(0o755)
    monkeypatch.setattr(projects, "PUSH_TIMEOUT", 1.0)
    started = time.monotonic()
    body = put(pclient, "alpha", "a.md", "slow remote\n").json()
    assert time.monotonic() - started < 10
    assert body["pushed"] is False and "timeout" in body["push_error"]
    assert body["commit"]


def test_wrong_branch(pclient, projects_repo):
    new_project(pclient)
    git("checkout", "-q", "-b", "other", cwd=projects_repo.path)
    before = commits(projects_repo.path)
    for response in (put(pclient, "alpha", "a.md"),
                     pclient.post("/projects", json={"slug": "beta", "title": "t", "goal": ""})):
        assert (response.status_code, code(response)) == (409, "projects_wrong_branch")
    assert commits(projects_repo.path) == before
    assert not (projects_repo.path / "alpha/a.md").exists() and not (projects_repo.path / "beta").exists()
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=projects_repo.path) == "other"  # we never switch branches
    assert pclient.get("/projects/alpha/files").status_code == 200  # reading does not need the branch


def test_detached_head_is_the_wrong_branch(pclient, projects_repo):
    new_project(pclient)
    git("checkout", "-q", "--detach", cwd=projects_repo.path)
    assert code(put(pclient, "alpha", "a.md")) == "projects_wrong_branch"


def test_diverged_branch(pclient, projects_repo, tmp_path):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "remote-side.md")
    git("push", "-q", "origin", "main", cwd=clone)
    (projects_repo.path / "local-side.md").write_text("local\n")  # a local commit the remote does not have
    git("add", "-A", cwd=projects_repo.path)
    git(*IDENT, "commit", "-q", "-m", "local only", cwd=projects_repo.path)
    local = head(projects_repo.path)
    for response in (put(pclient, "alpha", "a.md"),
                     pclient.post("/projects", json={"slug": "beta", "title": "t", "goal": ""})):
        assert (response.status_code, code(response)) == (409, "projects_diverged")
    assert head(projects_repo.path) == local
    assert not (projects_repo.path / "alpha/a.md").exists()
    assert git("rev-parse", "main", cwd=projects_repo.remote) == git("rev-parse", "HEAD", cwd=clone)  # nothing forced


def test_write_pulls_what_others_pushed(pclient, projects_repo, tmp_path):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "alpha/from-pc.md", "written on the PC\n")
    git("push", "-q", "origin", "main", cwd=clone)
    result = put(pclient, "alpha", "a.md", "ours\n").json()
    assert result["pushed"] is True
    assert (projects_repo.path / "alpha/from-pc.md").read_text() == "written on the PC\n"
    assert head(projects_repo.remote) == result["commit"]
    assert "add alpha/from-pc.md" in commits(projects_repo.remote)
    assert pclient.get("/projects/alpha/files/from-pc.md").json()["content"] == "written on the PC\n"


def content(pclient, path: str, **params) -> str | None:
    response = pclient.get(f"/projects/alpha/files/{path}", params=params)
    return response.json()["content"] if response.status_code == 200 else None


def test_a_fresh_read_sees_at_once_what_another_machine_pushed(pclient, projects_repo, tmp_path):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "alpha/scheda.md", "left by the PC\n")
    git("push", "-q", "origin", "main", cwd=clone)
    assert content(pclient, "scheda.md") is None  # the copy is recent: no network for a plain read
    assert content(pclient, "scheda.md", fresh="true") == "left by the PC\n"
    assert content(pclient, "scheda.md") == "left by the PC\n"


def test_a_plain_read_brings_an_old_copy_up_to_date(pclient, projects_repo, tmp_path, monkeypatch):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "alpha/one.md")
    commit_in(clone, "beta/README.md", "# Beta\n")
    git("push", "-q", "origin", "main", cwd=clone)
    assert [p["slug"] for p in pclient.get("/projects").json()["projects"]] == ["alpha"]
    monkeypatch.setattr(projects, "READ_FRESHNESS", 0.0)
    assert {p["slug"] for p in pclient.get("/projects").json()["projects"]} == {"alpha", "beta"}
    commit_in(clone, "alpha/two.md")
    git("push", "-q", "origin", "main", cwd=clone)
    assert "two.md" in [f["path"] for f in pclient.get("/projects/alpha/files").json()["files"]]


def test_a_read_works_when_the_remote_is_not_there_or_has_diverged(pclient, projects_repo, tmp_path):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "alpha/theirs.md")
    git("push", "-q", "origin", "main", cwd=clone)
    commit_in(projects_repo.path, "alpha/ours.md", "ours\n")
    assert content(pclient, "ours.md", fresh="true") == "ours\n"  # diverged: the copy as it is, nothing merged
    assert not (projects_repo.path / "alpha/theirs.md").exists()
    git("remote", "set-url", "origin", str(tmp_path / "gone"), cwd=projects_repo.path)
    assert content(pclient, "ours.md", fresh="true") == "ours\n"


def test_a_local_commit_not_pushed_goes_out_with_the_next_write(pclient, projects_repo):
    new_project(pclient)
    (projects_repo.path / "local.md").write_text("local\n")
    git("add", "-A", cwd=projects_repo.path)
    git("commit", "-q", "-m", "left behind", cwd=projects_repo.path)
    result = put(pclient, "alpha", "a.md").json()
    assert head(projects_repo.remote) == result["commit"]
    assert "left behind" in commits(projects_repo.remote)


def test_the_lock_is_shared_with_the_jobs(pclient, projects_repo):
    runner = pclient.app.state.runner
    lock = runner.lock(projects_repo.path.resolve())
    new_project(pclient)
    pclient.portal.call(lock.acquire)
    done = threading.Event()
    result: dict = {}

    def write() -> None:
        result["response"] = put(pclient, "alpha", "a.md", "waited\n")
        done.set()

    thread = threading.Thread(target=write)
    thread.start()
    try:
        assert not done.wait(0.7), "the write did not wait for the repository lock"
        assert not (projects_repo.path / "alpha/a.md").exists()
    finally:
        pclient.portal.call(lock.release)
    assert done.wait(10)
    thread.join()
    assert result["response"].status_code == 200
    assert (projects_repo.path / "alpha/a.md").read_text() == "waited\n"


def test_reads_and_creation_wait_for_the_lock_too(pclient, projects_repo):
    runner = pclient.app.state.runner
    lock = runner.lock(projects_repo.path.resolve())
    new_project(pclient)
    pclient.portal.call(lock.acquire)
    done = threading.Event()

    def create() -> None:
        pclient.post("/projects", json={"slug": "beta", "title": "t", "goal": ""})
        done.set()

    thread = threading.Thread(target=create)
    thread.start()
    try:
        assert not done.wait(0.7)
        assert not (projects_repo.path / "beta").exists()
    finally:
        pclient.portal.call(lock.release)
    assert done.wait(10)
    thread.join()


def test_a_job_in_the_projects_repository_is_left_as_it_was(pclient, projects_repo):
    new_project(pclient)
    remote_before = git("for-each-ref", cwd=projects_repo.remote)
    job_id = submit(pclient, "EDIT:a.txt=1", repo="projects")
    job = wait_status(pclient, job_id, "completed")
    assert job["branch"] == f"agent/{job_id}"
    assert git("for-each-ref", cwd=projects_repo.remote) == remote_before  # the job branch is not pushed
    assert put(pclient, "alpha", "a.md").json()["pushed"] is True


# -- deleting a project (T7_1_CONTRACT 2.4) ----------------------------------------------------------------------


def delete(client, slug: str = "alpha"):
    return client.delete(f"/projects/{slug}")


def test_delete_removes_the_folder_with_one_commit_and_pushes(pclient, projects_repo):
    new_project(pclient)
    new_project(pclient, "alpha-2")  # a name that starts the same way
    put(pclient, "alpha", "notes/deep/a.md", "kept by history\n")
    (projects_repo.path / "alpha/empty").mkdir()  # git does not see it
    before = head(projects_repo.path)
    (projects_repo.path / "staged.md").write_text("staged\n")  # somebody else's work: not part of the commit
    git("add", "staged.md", cwd=projects_repo.path)
    (projects_repo.path / "README.md").write_text("modified\n")

    response = delete(pclient)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"slug": "alpha", "commit": head(projects_repo.path), "pushed": True, "push_error": None}
    assert not (projects_repo.path / "alpha").exists()
    assert (projects_repo.path / "alpha-2/README.md").is_file()
    assert git("rev-parse", "HEAD~1", cwd=projects_repo.path) == before
    assert commits(projects_repo.path)[0] == "project alpha: delete"
    assert git("show", "--name-status", "--no-renames", "--format=", "HEAD", cwd=projects_repo.path).splitlines() == [
        "D\talpha/README.md", "D\talpha/brief.md", "D\talpha/notes/deep/a.md", "D\talpha/plan.md"]
    assert git("show", "HEAD~1:alpha/notes/deep/a.md", cwd=projects_repo.path) == "kept by history"
    assert git("status", "--porcelain", cwd=projects_repo.path).splitlines() == ["M README.md", "A  staged.md"]
    assert head(projects_repo.remote) == body["commit"]
    assert code(delete(pclient)) == "project_not_found"


@pytest.mark.parametrize("slug", ["missing", "README.md"])
def test_delete_of_what_is_not_a_project(pclient, projects_repo, slug):
    response = delete(pclient, slug)
    assert response.status_code in (404, 422)
    assert code(response) == ("project_not_found" if slug == "missing" else "bad_slug")
    assert (projects_repo.path / "README.md").is_file()


def test_delete_never_follows_a_symlink(pclient, projects_repo, tmp_path):
    outside = tmp_path / "outside-the-repo"
    outside.mkdir()
    (outside / "precious.md").write_text("precious\n")
    new_project(pclient)
    (projects_repo.path / "alpha/dir-link").symlink_to(outside)
    (projects_repo.path / "alpha/file-link.md").symlink_to(outside / "precious.md")
    (projects_repo.path / "linked").symlink_to(outside)
    git("add", "-A", cwd=projects_repo.path)
    git(*IDENT, "commit", "-q", "-m", "links", cwd=projects_repo.path)

    response = delete(pclient, "linked")  # a symlink in the place of a project is not one
    assert (response.status_code, code(response)) == (404, "project_not_found")
    assert (projects_repo.path / "linked").is_symlink()

    assert delete(pclient).status_code == 200
    assert not (projects_repo.path / "alpha").exists()
    assert (outside / "precious.md").read_text() == "precious\n"


@pytest.mark.parametrize("change", ["modified", "untracked", "ignored", "removed"])
def test_delete_keeps_a_folder_with_what_git_does_not_hold(pclient, projects_repo, change):
    new_project(pclient)
    folder = projects_repo.path / "alpha"
    if change == "modified":
        (folder / "brief.md").write_text("edited by hand\n")
    elif change == "untracked":
        (folder / "new.md").write_text("new\n")
    elif change == "ignored":
        (projects_repo.path / ".git/info/exclude").write_text("*.local\n")
        (folder / "secret.local").write_text("ignored\n")
    else:
        (folder / "brief.md").unlink()
    before, files = head(projects_repo.path), sorted(p.name for p in folder.iterdir())
    response = delete(pclient)
    assert (response.status_code, code(response)) == (409, "project_uncommitted")
    assert head(projects_repo.path) == before
    assert sorted(p.name for p in folder.iterdir()) == files


def test_delete_of_empty_folders_makes_no_commit(pclient, projects_repo):
    (projects_repo.path / "hollow/inner").mkdir(parents=True)
    before = head(projects_repo.path)
    assert delete(pclient, "hollow").json() == {"slug": "hollow", "commit": None, "pushed": False, "push_error": None}
    assert not (projects_repo.path / "hollow").exists()
    assert head(projects_repo.path) == before


def test_delete_pulls_first(pclient, projects_repo, tmp_path):
    new_project(pclient)
    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "alpha/from-pc.md")
    git("push", "-q", "origin", "main", cwd=clone)
    body = delete(pclient).json()
    assert body["pushed"] is True and head(projects_repo.remote) == body["commit"]
    assert "D\talpha/from-pc.md" in git("show", "--name-status", "--format=", "HEAD", cwd=projects_repo.remote)


def test_delete_needs_the_branch_and_a_fast_forward(pclient, projects_repo, tmp_path):
    new_project(pclient)
    git("checkout", "-q", "-b", "other", cwd=projects_repo.path)
    assert code(delete(pclient)) == "projects_wrong_branch"
    git("checkout", "-q", "main", cwd=projects_repo.path)

    clone = other_clone(projects_repo, tmp_path)
    commit_in(clone, "remote-side.md")
    git("push", "-q", "origin", "main", cwd=clone)
    (projects_repo.path / "local-side.md").write_text("local\n")
    git("add", "-A", cwd=projects_repo.path)
    git(*IDENT, "commit", "-q", "-m", "local only", cwd=projects_repo.path)
    local = head(projects_repo.path)
    assert code(delete(pclient)) == "projects_diverged"
    assert head(projects_repo.path) == local and (projects_repo.path / "alpha/README.md").is_file()


def test_delete_with_a_failing_push_keeps_the_commit(pclient, projects_repo, tmp_path):
    new_project(pclient)
    projects_repo.remote.rename(tmp_path / "remote-away.git")
    body = delete(pclient).json()
    assert body["pushed"] is False and body["push_error"]
    assert body["commit"] == head(projects_repo.path)
    assert not (projects_repo.path / "alpha").exists()


@pytest.mark.parametrize("breaks", ["rm", "commit"])
def test_delete_that_cannot_commit_leaves_the_project(pclient, projects_repo, breaks):
    new_project(pclient)
    before = head(projects_repo.path)
    if breaks == "rm":  # another git at work: the removal cannot even start
        (projects_repo.path / ".git/index.lock").write_text("")
    else:  # the files are already gone when the commit fails, on the branch it cannot move
        (projects_repo.path / ".git/refs/heads/main.lock").write_text("")
    try:
        response = delete(pclient)
    finally:
        (projects_repo.path / ".git/refs/heads/main.lock").unlink(missing_ok=True)
        (projects_repo.path / ".git/index.lock").unlink(missing_ok=True)
    assert (response.status_code, code(response)) == (500, "commit_failed")
    assert head(projects_repo.path) == before
    assert (projects_repo.path / "alpha/README.md").read_text() == "# Alpha\n\nDo the thing\n"
    assert git("status", "--porcelain", cwd=projects_repo.path) == ""


def test_delete_waits_for_the_lock(pclient, projects_repo):
    new_project(pclient)
    lock = pclient.app.state.runner.lock(projects_repo.path.resolve())
    pclient.portal.call(lock.acquire)
    done = threading.Event()

    def remove() -> None:
        delete(pclient)
        done.set()

    thread = threading.Thread(target=remove)
    thread.start()
    try:
        assert not done.wait(0.7)
        assert (projects_repo.path / "alpha").exists()
    finally:
        pclient.portal.call(lock.release)
    assert done.wait(10)
    thread.join()
    assert not (projects_repo.path / "alpha").exists()
