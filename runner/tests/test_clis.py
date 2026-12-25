"""The CLIs are configuration: `[clis.<id>]` tables, what each key changes, and a CLI taken away (T7_1_CONTRACT 2.1)."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from conftest import cli_tables, fake_log, starts, submit, wait_status, wait_until

from agent_runner.config import ConfigError, parse

# ── the configuration ──────────────────────────────────────────────────────────


@pytest.fixture
def config_data(tmp_path: Path, workspace: Path) -> dict:
    return {"workspace_root": str(workspace), "data_dir": str(tmp_path / "d"), "token_file": str(tmp_path / "t")}


def table(**keys: object) -> dict:
    return {"name": "Some CLI", "wrapper": "/bin/true", **keys}


def without(key: str) -> dict:
    return {k: v for k, v in table().items() if k != key}


def test_defaults_and_configuration_order(config_data):
    config = parse({**config_data, "clis": {"zeta": table(), "alpha": table(name="A")}})
    assert list(config.clis) == ["zeta", "alpha"]
    spec = config.clis["zeta"]
    assert (spec.id, spec.name, spec.wrapper) == ("zeta", "Some CLI", Path("/bin/true"))
    assert (spec.output, spec.resume, spec.sandbox, spec.local, spec.paths) == ("text", False, False, False, ())
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.resume = True  # type: ignore[misc]


def test_every_key_is_read(config_data):
    cli = table(output="json", resume=True, sandbox=True, local=True, paths=["/opt/cli/bin", "~/tools"])
    model = {"url": "http://127.0.0.1:9/v1", "name": "m", "context": 1000}
    spec = parse({**config_data, "clis": {"open-code": cli}, "model": model}).clis["open-code"]
    assert (spec.output, spec.resume, spec.sandbox, spec.local) == ("json", True, True, True)
    assert spec.paths == (Path("/opt/cli/bin"), Path.home() / "tools")


def test_the_longest_id_and_name(config_data):
    config = parse({**config_data, "clis": {"a" * 31: table(name="n" * 40)}})
    assert list(config.clis) == ["a" * 31]


def test_wrappers_is_refused_with_the_way_out(config_data):
    for extra in ({}, {"clis": {"claude": table()}}):
        with pytest.raises(ConfigError, match=r"\[clis\.<id>\]") as refused:
            parse({**config_data, "wrappers": {"claude": "/bin/true"}, **extra})
        assert "[wrappers]" in str(refused.value)


@pytest.mark.parametrize("clis", [None, {}, [], "claude"])
def test_at_least_one_cli(config_data, clis):
    data = config_data if clis is None else {**config_data, "clis": clis}
    with pytest.raises(ConfigError, match="almeno una CLI"):
        parse(data)


@pytest.mark.parametrize("cli", ["Claude", "1cli", "-cli", "my_cli", "cli.x", "a" * 32, "", "cli\n"])
def test_bad_ids(config_data, cli):
    with pytest.raises(ConfigError, match="id di CLI non valido"):
        parse({**config_data, "clis": {cli: table()}})


@pytest.mark.parametrize(("entry", "message"), [
    ("/bin/true", "clis.x deve essere una tabella"),
    (table(model="m"), "chiavi sconosciute in clis.x: model"),
    (without("name"), "manca clis.x.name"),
    (without("wrapper"), "manca clis.x.wrapper"),
    (table(name=""), "clis.x.name"),
    (table(name="   "), "clis.x.name"),
    (table(name="n" * 41), "clis.x.name"),
    (table(name=3), "clis.x.name"),
    (table(wrapper=""), "clis.x.wrapper deve essere un percorso"),
    (table(wrapper=3), "clis.x.wrapper deve essere un percorso"),
    (table(wrapper="scripts/run"), "clis.x.wrapper deve essere un percorso assoluto"),
    (table(output="xml"), "clis.x.output"),
    (table(output=True), "clis.x.output"),
    (table(resume="yes"), "clis.x.resume"),
    (table(sandbox=1), "clis.x.sandbox"),
    (table(local="no", sandbox=True), "clis.x.local"),
    (table(local=True), "clis.x.local vuole sandbox = true"),
    (table(local=True, sandbox=False), "clis.x.local vuole sandbox = true"),
    (table(paths="/opt"), "clis.x.paths deve essere una lista"),
    (table(paths=[3]), "clis.x.paths deve essere un percorso"),
    (table(paths=["bin"]), "clis.x.paths deve essere un percorso assoluto"),
])
def test_bad_tables(config_data, entry, message):
    with pytest.raises(ConfigError) as refused:
        parse({**config_data, "clis": {"x": entry}})
    assert message in str(refused.value)


# ── what the keys change ───────────────────────────────────────────────────────


@pytest.fixture
def clis(fakes: dict[str, Path]) -> dict[str, dict]:
    """The four combinations of `output` and `resume`, under names that say nothing about them."""
    wrapper = str(fakes["grok"])
    return {
        "both": {"name": "Both", "wrapper": wrapper, "output": "json", "resume": True},
        "only-json": {"name": "Only JSON", "wrapper": wrapper, "output": "json"},
        "only-resume": {"name": "Only resume", "wrapper": wrapper, "resume": True},
        "claude": {"name": "Claude in name only", "wrapper": wrapper},
    }


@pytest.mark.parametrize(("cli", "json_output", "resume"), [
    ("both", True, True), ("only-json", True, False), ("only-resume", False, True), ("claude", False, False),
])
def test_output_and_resume_decide_the_command_and_the_report(make_app, clis, tmp_path, cli, json_output, resume):
    with make_app(extra={"clis": clis}) as client:
        job = wait_status(client, submit(client, "EDIT:a.txt=1", cli=cli), "completed")
    argv = starts(tmp_path)[0]["argv"]
    assert ("--json" in argv) is json_output
    assert ("--session-id" in argv) is resume
    assert job["result"]["report"] == "report of grok-delegate"  # parsed out of the JSON, or stdout as it is
    if resume:
        session = argv[argv.index("--session-id") + 1]
        assert len(session) == 36
    else:
        session = "sess-1" if json_output else None  # what the CLI says itself, if it answers in JSON
    if not (resume and json_output):  # the fake echoes the id it was given
        assert job["session_id"] == session


@pytest.mark.parametrize(("cli", "mode"), [
    ("both", "interrupt"), ("only-resume", "interrupt"), ("only-json", "queued"), ("claude", "queued"),
])
def test_only_resume_lets_a_note_interrupt(make_app, clis, tmp_path, cli, mode):
    with make_app(extra={"clis": clis}) as client:
        job_id = submit(client, "SLEEP:30" if mode == "interrupt" else "SLEEP:1", cli=cli)
        wait_until(lambda: starts(tmp_path), what="first invocation")
        assert client.post(f"/jobs/{job_id}/notes", json={"text": "EDIT:n.txt=1"}).json()["mode"] == mode
        wait_status(client, job_id, "completed")
    second = starts(tmp_path)[1]
    if mode == "interrupt":
        assert second["prompt"] == "EDIT:n.txt=1"
        first_argv = starts(tmp_path)[0]["argv"]
        assert second["argv"][second["argv"].index("--resume") + 1] == first_argv[first_argv.index("--session-id") + 1]
    else:
        assert "--resume" not in second["argv"] and "Il compito originale" in second["prompt"]
        assert not [e for e in fake_log(tmp_path) if e["event"] == "sigint"]


def test_a_session_id_alone_does_not_let_a_note_interrupt(make_app, clis, tmp_path):
    # a JSON answer gives the job a session id, but this CLI cannot resume it: its second invocation is not stopped
    with make_app(extra={"clis": clis}) as client:
        job_id = submit(client, "SLEEP:1", cli="only-json")
        wait_until(lambda: starts(tmp_path), what="first invocation")
        client.post(f"/jobs/{job_id}/notes", json={"text": "SLEEP:2"})
        wait_until(lambda: len(starts(tmp_path)) == 2, what="second invocation")
        assert client.get(f"/jobs/{job_id}").json()["session_id"] == "sess-1"
        assert client.post(f"/jobs/{job_id}/notes", json={"text": "EDIT:n.txt=1"}).json()["mode"] == "queued"
        wait_status(client, job_id, "completed")
    assert len(starts(tmp_path)) == 3
    assert not [e for e in fake_log(tmp_path) if e["event"] == "sigint"]


@pytest.mark.parametrize(("cli", "report", "session"), [
    ("only-json", "done", "s-9"), ("claude", '{"result": "done", "session_id": "s-9"}', None),
])
def test_only_a_json_cli_has_its_stdout_parsed(make_app, clis, cli, report, session):
    with make_app(extra={"clis": clis}) as client:
        job = wait_status(client, submit(client, 'ANSWER:{"result": "done", "session_id": "s-9"}', cli=cli), "completed")
    assert job["result"]["report"] == report
    assert job["session_id"] == session


@pytest.mark.parametrize(("sandbox", "passed"), [(True, False), (False, True)])
def test_allow_work_is_not_passed_to_a_sandboxed_cli(make_app, fakes, tmp_path, sandbox, passed):
    tables = {"agy": {"name": "agy", "wrapper": str(fakes["agy"]), "sandbox": sandbox}}
    with make_app(extra={"clis": tables}, allow_work=["work/secret"]) as client:
        wait_status(client, submit(client, "EDIT:a.txt=1", cli="agy", repo="work/secret"), "completed")
    assert ("--allow-work" in starts(tmp_path)[0]["argv"]) is passed


# ── /info and a wrapper that cannot run ────────────────────────────────────────


def test_info_describes_every_cli(make_app, fakes, tmp_path):
    plain = tmp_path / "not-executable"
    plain.write_text("x")
    tables = {
        "zed": {"name": "Zed", "wrapper": str(fakes["grok"]), "sandbox": True, "local": True, "resume": True},
        "off": {"name": "Off", "wrapper": str(plain)},
        "gone": {"name": "Gone", "wrapper": str(tmp_path / "nowhere")},
        "dir": {"name": "Folder", "wrapper": str(tmp_path), "sandbox": True},
    }
    with make_app(extra={"clis": tables}) as client:
        body = client.get("/info").json()
        refused = {cli: client.post("/jobs", json={"cli": cli, "repo": "proj", "brief": "x"}) for cli in ("off", "gone", "dir")}
    assert body["clis"] == [
        {"id": "zed", "name": "Zed", "commands": True, "resume": True, "local": True, "available": True},
        {"id": "off", "name": "Off", "commands": False, "resume": False, "local": False, "available": False},
        {"id": "gone", "name": "Gone", "commands": False, "resume": False, "local": False, "available": False},
        {"id": "dir", "name": "Folder", "commands": True, "resume": False, "local": False, "available": False},
    ]
    assert list(body["jobs_today"]) == ["zed", "off", "gone", "dir"]
    for response in refused.values():
        assert response.status_code == 422 and response.json()["detail"]["code"] == "cli_unavailable"


# ── a CLI taken out of the configuration ───────────────────────────────────────


def test_jobs_of_a_removed_cli(make_app, fakes, tmp_path):
    with make_app(limits={"max_parallel_total": 1}) as client:
        done = submit(client, "EDIT:done.txt=1", cli="grok")
        wait_status(client, done, "completed")
        running = submit(client, "SLEEP:60", cli="agy")
        kept = submit(client, "SLEEP:30", cli="agy")
        removed = submit(client, "EDIT:a.txt=1", cli="grok")
        wait_until(lambda: starts(tmp_path, "agy"), what="running")

    only_agy = {"agy": cli_tables(fakes)["agy"]}
    with make_app(limits={"max_parallel_total": 1}, extra={"clis": only_agy}) as client:
        job = client.get(f"/jobs/{removed}").json()  # at once, although the only slot is taken
        assert job["status"] == "failed"
        assert job["reason"] == "la CLI grok non è più nella configurazione del runner"
        assert job["finished_at"] and job["started_at"] is None
        assert [e["data"]["status"] for e in job["events"] if e["kind"] == "status"] == ["submitted", "failed"]
        assert client.get(f"/jobs/{kept}").json()["status"] == "working"
        assert client.get(f"/jobs/{running}").json()["status"] == "failed"

        finished = client.get(f"/jobs/{done}").json()
        assert finished["status"] == "completed" and finished["cli"] == "grok"
        assert finished["result"]["changed_paths"] == ["done.txt"]
        assert done in [j["job_id"] for j in client.get("/jobs").json()]
        assert client.post(f"/jobs/{done}/notes", json={"text": "x"}).status_code == 409
        assert list(client.get("/info").json()["jobs_today"]) == ["agy"]
        client.post(f"/jobs/{kept}/cancel")
        wait_status(client, kept, "canceled")
    assert len(starts(tmp_path, "grok")) == 1


# ── a job's project and offline ────────────────────────────────────────────────


def job_body(**extra: object) -> dict:
    return {"cli": "claude", "repo": "proj", "brief": "EDIT:a.txt=1", **extra}


def test_project_and_offline_are_off_by_default(client):
    job = wait_status(client, submit(client, "EDIT:a.txt=1"), "completed")
    assert job["project"] is None and job["offline"] is False


def test_a_job_keeps_its_project_and_offline(make_app, fakes, projects_repo):
    (projects_repo.path / "alpha").mkdir()
    tables = {"claude": {**cli_tables(fakes)["claude"], "sandbox": True}}
    with make_app(extra={"clis": tables, "projects_repo": "projects"}) as client:
        response = client.post("/jobs", json=job_body(project="alpha", offline=True))
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        job = wait_status(client, job_id, "completed")
        listed = client.get("/jobs").json()[0]
    assert (job["project"], job["offline"]) == ("alpha", True)
    assert (listed["project"], listed["offline"]) == ("alpha", True)


def test_offline_needs_a_sandbox(client):
    response = client.post("/jobs", json=job_body(offline=True))
    assert response.status_code == 422 and response.json()["detail"]["code"] == "offline_unsupported"
    assert client.get("/jobs").json() == []
    assert client.post("/jobs", json=job_body(offline=False)).status_code == 202


@pytest.mark.parametrize("slug", ["missing", "", "../proj", "Alpha", "linked", "a-file"])
def test_project_must_be_a_folder_of_the_projects_repository(pclient, projects_repo, tmp_path, slug):
    (projects_repo.path / "Alpha").mkdir()  # not a valid slug
    (projects_repo.path / "linked").symlink_to(tmp_path / "outside")
    (projects_repo.path / "a-file").write_text("x")
    response = pclient.post("/jobs", json=job_body(project=slug))
    assert response.status_code == 422 and response.json()["detail"]["code"] == "project_not_found"
    assert pclient.get("/jobs").json() == []


def test_project_without_a_projects_repository(client):
    response = client.post("/jobs", json=job_body(project="alpha"))
    assert response.status_code == 422 and response.json()["detail"]["code"] == "project_not_found"
