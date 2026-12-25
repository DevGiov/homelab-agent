# ruff: noqa: F401, F811
# Le fixture dei task esterni e dei progetti si importano per nome: pytest le trova nel modulo
"""T7.1, punto 3 (docs/tasks/T7_1_CONTRACT.md): le CLI dal runner, dove possono andare i dati, avviare e pubblicare un
lavoro, chi può avviarlo. Il runner è quello finto di test_projects; nessuna chiamata a un modello."""
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest
from test_projects import ProjectsRunner, _clean_projects, err, fake, new_project, on
from test_tasks_external import (
    KEY,
    OTHER_REPO,
    REPO,
    TOKEN,
    TOOL_ARGS,
    URL,
    _clean_settings,
    _until,
    cli_entry,
    client,
    detail,
    events,
    final_message,
    mgr,
    post,
    real_registry,
    run_task,
    set_fields,
    wait_status,
)

from app.core import runtime_settings
from app.core.config import settings
from app.executors import client as runner_client
from app.executors import clis
from app.executors import config as executors_config
from app.executors import service as executors_service
from app.memory import chat_modes
from app.projects import plan, service
from app.registry.executors_tool import ExecutorsRegistry
from app.security import approvals, auto_review, flows, permissions
from app.security.flows import Label
from app.tasks import external, gate, store

PRIVATE_TEXT = "Scrivi a mario.rossi@example.com per il preventivo."
SECRET_TEXT = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"


def add_local(fake, cli_id="opencode", name="OpenCode", **flags):
    """Una CLI con il modello in casa, nell'area protetta."""
    fake.clis.append(cli_entry(cli_id, name, **{"local": True, "commands": True, **flags}))
    clis.expire()
    return cli_id


def tool_schema():
    [tool] = ExecutorsRegistry().get_tools()
    return tool["parameters"]["properties"]["cli"]


def finish(fake, task_id, status="completed", **over):
    assert _until(lambda: store.get(task_id)["job_id"])
    fake.complete(store.get(task_id)["job_id"], **over)
    wait_status(task_id, status)


def answer(fake, mgr, task_id, thread_id, **over):
    """Il job finisce e il lavoratore ha chiuso tutto: il testo del messaggio finale."""
    finish(fake, task_id, **over)
    assert _until(lambda: task_id not in mgr.running())
    return final_message(thread_id, task_id)["content"]


def create(client, **over):
    res = post(client, **over)
    assert res.status_code == 201, res.text
    return res.json()["task_id"], res.json()["thread_id"]


def published(fake):
    return fake.calls_to("POST", r"/jobs/[0-9a-f]+/publish")


# --- 3.1: l'elenco delle CLI ----------------------------------------------------------------------------

def test_the_list_is_the_runners_and_a_copy_stays_for_when_it_does_not_answer(client, on, mgr):
    on.clis = [cli_entry("codex", "Codex CLI"), cli_entry("claude", "Claude Code"), {"id": "NON valido", "name": "x"}]

    res = client.get("/v1/executors").json()
    assert [(c["id"], c["name"]) for c in res["clis"]] == [("codex", "Codex CLI"), ("claude", "Claude Code")]
    assert res["clis"][0] == {"id": "codex", "name": "Codex CLI", "enabled": True, "available": True, "running": 0,
                              "today": 0, "commands": False, "resume": False, "local": False}

    on.down = True
    clis.reset()  # come dopo un riavvio: la memoria è vuota, resta la copia
    res = client.get("/v1/executors").json()
    assert [(c["id"], c["available"]) for c in res["clis"]] == [("codex", False), ("claude", False)]
    assert tool_schema()["enum"] == ["codex", "claude"] and "'codex' = Codex CLI" in tool_schema()["description"]
    # Con il runner spento il tool accetta gli id della copia: si ferma sul runner, non sulla CLI
    assert post(client, cli="codex").json()["detail"]["code"] == "runner_unreachable"
    assert post(client, cli="agy").json()["detail"]["code"] == "unknown_cli"


def test_a_cli_the_runner_no_longer_has_keeps_its_name(client, on, mgr):
    client.get("/v1/executors")
    on.clis = [cli_entry("claude", "Claude Code")]
    clis.expire()
    client.get("/v1/executors")

    assert [c.id for c in clis.listed()] == ["claude"]
    assert clis.name("grok") == "Grok" and clis.name("mai-vista") == "mai-vista"
    assert clis.find("grok") is None and post(client, cli="grok").json()["detail"]["code"] == "unknown_cli"


def test_building_a_tool_schema_never_waits_for_the_runner(monkeypatch, on):
    release = threading.Event()
    calls = []

    def hang(request):
        calls.append(request.url.path)
        release.wait(5)
        raise httpx.ConnectError("lento", request=request)

    monkeypatch.setattr(runner_client, "TRANSPORT", httpx.MockTransport(hang))
    started = time.monotonic()
    try:
        assert "enum" not in tool_schema()  # nessun elenco ancora: l'id è libero
        tool_schema()
        assert time.monotonic() - started < 1.0
        assert _until(lambda: calls == ["/info"])  # una lettura sola, in disparte
    finally:
        release.set()


def test_a_fresh_list_is_not_read_again_at_every_turn(on):
    assert [c.id for c in clis.current()] == ["claude", "agy", "grok"]
    for _ in range(3):
        tool_schema()
        clis.current()

    assert len(on.calls_to("GET", "/info")) == 1
    clis.expire()
    clis.current()
    assert len(on.calls_to("GET", "/info")) == 2


def test_the_old_switches_become_disabled_clis_once():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        for key, value in (("claude", "false"), ("agy", "true"), ("grok", "false")):
            conn.execute("INSERT INTO runtime_settings (section, key, value_json, updated_at) VALUES ('executors', ?, ?, 'x')",
                         (key, value))

    executors_config.migrate_settings()

    assert runtime_settings.get("executors", "disabled_clis") == ["claude", "grok"]
    set_fields(disabled_clis=["agy"])
    executors_config.migrate_settings()
    assert runtime_settings.get("executors", "disabled_clis") == ["agy"]
    with sqlite3.connect(settings.mcp_db_path) as conn:
        keys = {r[0] for r in conn.execute("SELECT key FROM runtime_settings WHERE section = 'executors'")}
    assert keys == {"disabled_clis"}


def test_disabled_clis_are_refused_and_validated(client, on, mgr):
    set_fields(disabled_clis=["agy"])

    assert post(client, cli="agy").json()["detail"]["code"] == "cli_disabled"
    assert [c["enabled"] for c in client.get("/v1/executors").json()["clis"]] == [True, False, True]
    for bad in ("agy", ["AGY"], [1], [""]):
        assert client.patch("/v1/settings/executors", json={"fields": {"disabled_clis": bad}}).status_code == 422, bad


def test_an_approved_repository_must_be_one_of_the_runners(client, on):
    def save(repos):
        return client.patch("/v1/settings/executors", json={"fields": {"approved_repos": repos}})

    res = save([REPO, "progetti/inventato"])
    assert res.status_code == 422 and "progetti/inventato" in res.text
    assert runtime_settings.get("executors", "approved_repos") == []
    assert save([REPO]).status_code == 200
    assert client.get("/v1/settings/executors").json()["approved_repos"] == {"value": [REPO], "source": "ui"}
    on.down = True
    res = save([REPO, OTHER_REPO])
    assert (res.status_code, res.json()["detail"]["code"]) == (502, "runner_unreachable")
    # Togliere tutto non ha bisogno del runner
    assert save([]).status_code == 200


# --- 3.2: dove possono andare i dati ---------------------------------------------------------------------

def test_only_a_cli_the_runner_declares_local_has_clearance_private(on):
    add_local(on)
    clis.current()

    assert flows.executor_destination("opencode").clearance == Label.PRIVATE
    assert flows.executor_destination("claude").clearance == Label.INTERNAL
    assert flows.executor_destination("sconosciuta").clearance == Label.INTERNAL
    # Solo il vero/falso del runner: una stringa o un numero non rendono una CLI "in casa"
    for i, value in enumerate(("true", "no", 1)):
        add_local(on, f"finta{i}", "Finta", local=value)
    clis.current()
    assert [clis.is_local(f"finta{i}") for i in range(3)] == [False, False, False]


def test_private_data_goes_to_a_local_cli_offline_and_nowhere_else(client, on, mgr):
    add_local(on)

    refused = post(client, request=PRIVATE_TEXT)
    assert refused.status_code == 409 and detail(refused)["code"] == "flow_denied"
    # `local` viene solo dal runner: scritto nella richiesta non conta
    assert post(client, request=PRIVATE_TEXT, local=True).status_code == 409
    task_id, _ = create(client, cli="opencode", request=PRIVATE_TEXT)
    assert _until(lambda: store.get(task_id)["job_id"])
    assert on.job_for(task_id)["offline"] is True
    assert events(task_id, "job")[0]["local"] is True and events(task_id, "exit_confirmed") == []
    secret = post(client, cli="opencode", request=f"usa {SECRET_TEXT}", allow_exit=True, allow_double=True)
    assert secret.status_code == 409 and detail(secret)["can_override"] is False


def test_internal_work_is_online_and_a_confirmed_exit_offline_only_in_a_sandbox(client, on, mgr):
    set_fields(max_parallel_total=4, max_parallel_per_cli=3)
    on.clis = [cli_entry("claude", "Claude Code"), cli_entry("chiusa", "Chiusa", commands=True)]

    internal, _ = create(client, request="Aggiungi un test")
    assert _until(lambda: store.get(internal)["job_id"]) and on.job_for(internal)["offline"] is False
    boxed, _ = create(client, cli="chiusa", request=PRIVATE_TEXT, allow_exit=True, allow_double=True)
    assert _until(lambda: store.get(boxed)["job_id"]) and on.job_for(boxed)["offline"] is True
    plain, _ = create(client, request=PRIVATE_TEXT, repo=OTHER_REPO, allow_exit=True, allow_double=True)
    # Senza area protetta il runner rifiuterebbe `offline`
    assert _until(lambda: store.get(plain)["job_id"]) and on.job_for(plain)["offline"] is False


def test_a_cli_that_stops_being_local_does_not_get_the_private_brief(client, on, mgr):
    add_local(on)
    client.get("/v1/executors")
    on.clis[-1]["local"] = False  # la copia dice ancora `local`, il runner no

    task_id, _ = create(client, cli="opencode", request=PRIVATE_TEXT)

    wait_status(task_id, "failed")
    assert on.calls_to("POST", "/jobs") == []


def test_a_private_note_goes_only_to_a_local_job_that_started_offline(client, on, mgr):
    set_fields(max_parallel_per_cli=2)
    add_local(on)
    private_task, _ = create(client, cli="opencode", request=PRIVATE_TEXT)
    online_task, _ = create(client, cli="opencode", repo=OTHER_REPO, request="Aggiungi un test")
    assert _until(lambda: store.get(private_task)["job_id"] and store.get(online_task)["job_id"])

    first = client.post(f"/v1/tasks/{private_task}/notes", json={"text": "Anche luigi.verdi@example.com"})
    second = client.post(f"/v1/tasks/{online_task}/notes", json={"text": "Anche luigi.verdi@example.com"})

    assert first.status_code < 300 and second.status_code < 300
    assert _until(lambda: on.job_for(private_task)["notes"] == ["Anche luigi.verdi@example.com"])
    assert on.job_for(online_task)["notes"] == []
    client.post(f"/v1/tasks/{private_task}/notes", json={"text": f"token {SECRET_TEXT}"})
    time.sleep(0.2)
    assert on.job_for(private_task)["notes"] == ["Anche luigi.verdi@example.com"]


# --- 3.3: avviare e pubblicare un lavoro -----------------------------------------------------------------

def test_the_base_branch_reaches_the_runner_and_the_summary(client, on, mgr):
    task_id, _ = create(client, base_ref="wip/studio/notifiche", publish=True)

    assert _until(lambda: store.get(task_id)["job_id"])
    assert on.job_for(task_id)["base_ref"] == "wip/studio/notifiche"
    summary = client.get(f"/v1/tasks/{task_id}").json()
    assert (summary["base_ref"], summary["publish"]) == ("wip/studio/notifiche", True)
    for bad in ("-x", "a..b", "a b", "x" * 201):
        res = post(client, base_ref=bad, allow_double=True)
        assert (res.status_code, detail(res)["code"]) == (422, "bad_base_ref"), bad


def test_the_branch_is_published_at_the_end_when_the_user_asked(client, on, mgr):
    task_id, thread_id = create(client, publish=True)

    text = answer(on, mgr, task_id, thread_id)

    assert len(published(on)) == 1
    job_id = store.get(task_id)["job_id"]
    link = f"https://github.com/acme/widgets/compare/abc...agent/{job_id}?expand=1"
    assert f"pubblicato ([confronta]({link}))" in text and "non pubblicato" not in text
    assert client.get(f"/v1/tasks/{task_id}").json()["external"]["published"]["compare_url"] == link


def test_an_approved_repository_publishes_by_itself(client, on, mgr):
    set_fields(approved_repos=[REPO])
    task_id, thread_id = create(client)

    assert "pubblicato ([confronta]" in answer(on, mgr, task_id, thread_id)
    assert len(published(on)) == 1
    other, other_thread = create(client, repo=OTHER_REPO)
    assert "non pubblicato" in answer(on, mgr, other, other_thread)
    assert len(published(on)) == 1


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", ".gitlab-ci.yml", ".circleci/config.yml"])
def test_a_branch_that_changes_the_ci_waits_for_the_user(client, on, mgr, path):
    set_fields(approved_repos=[REPO])
    task_id, thread_id = create(client, publish=True)

    text = answer(on, mgr, task_id, thread_id, changed=("a.py", path))
    assert "non pubblicato" in text and path in text and published(on) == []
    assert client.post(f"/v1/tasks/{task_id}/publish").status_code == 200 and len(published(on)) == 1


def test_no_publication_without_authorization_or_commit(client, on, mgr):
    task_id, thread_id = create(client)
    text = answer(on, mgr, task_id, thread_id)
    assert "non pubblicato" in text and "automatica" not in text

    empty, empty_thread = create(client, publish=True)
    answer(on, mgr, empty, empty_thread, changed=(), diff_stat="")
    assert published(on) == []
    assert executors_service.auto_publish(empty) == (None, None)  # senza commit non ci si prova nemmeno


def test_a_cancel_that_arrived_with_the_job_done_stops_the_publication(client, on, mgr):
    task_id, thread_id = create(client)
    answer(on, mgr, task_id, thread_id)
    store.update(task_id, publish=1, cancel_requested=1)  # l'"annulla" incrociato con la fine del job

    assert executors_service.auto_publish(task_id) == (None, None) and published(on) == []
    store.update(task_id, cancel_requested=0)
    assert executors_service.auto_publish(task_id)[0] is not None and len(published(on)) == 1


def test_a_secret_is_refused_without_asking_anyone(on, mgr, real_registry):
    res = run_tool(real_registry, tag=flows.tag_of(Label.SECRET, "test"))

    assert res["blocked_by_flow"] is True and not res.get("approval_required")
    assert approvals.get_pending_approvals("t-human") == [] and external_tasks() == []


def test_no_publication_above_internal(client, on, mgr):
    add_local(on)
    set_fields(approved_repos=[REPO])
    task_id, thread_id = create(client, cli="opencode", request=PRIVATE_TEXT, publish=True)

    assert "non pubblicato" in answer(on, mgr, task_id, thread_id)
    assert published(on) == []


def test_no_publication_of_a_failed_or_canceled_job(client, on, mgr):
    set_fields(approved_repos=[REPO])
    failed, _ = create(client, publish=True)
    assert _until(lambda: store.get(failed)["job_id"])
    on.complete(store.get(failed)["job_id"], status="failed", reason="rotto")
    wait_status(failed, "failed")
    canceled, _ = create(client, publish=True)
    assert _until(lambda: store.get(canceled)["job_id"])
    assert client.post(f"/v1/tasks/{canceled}/cancel").status_code < 300
    on.complete(store.get(canceled)["job_id"])  # il runner l'ha finito lo stesso
    wait_status(canceled, "canceled")

    assert _until(lambda: not mgr.running())
    assert published(on) == []


def test_a_publication_that_fails_leaves_the_task_completed_and_says_why(client, on, mgr):
    on.publish_error = (502, "publish_failed")
    task_id, thread_id = create(client, publish=True)

    text = answer(on, mgr, task_id, thread_id)

    assert store.get(task_id)["status"] == "completed"
    assert "non pubblicato" in text and "La pubblicazione automatica non è riuscita: errore publish_failed" in text


def test_the_tool_takes_the_base_branch_but_never_the_publication(on, mgr, real_registry):
    args = {**TOOL_ARGS, "base_ref": "wip/studio/x", "publish": True, "allow_double": True}
    first = approve_and_run(real_registry, args)
    second = approve_and_run(real_registry, args)

    task = store.get(first["task_id"])
    assert (task["base_ref"], task["publish"]) == ("wip/studio/x", False)
    assert second["code"] == "already_working"  # il doppio lavoro lo conferma l'utente, non il modello
    assert "publish" not in ExecutorsRegistry().get_tools()[0]["parameters"]["properties"]


def test_a_second_job_on_the_same_branch_or_project_asks_first(client, on, mgr):
    new_project(client, code_repo=REPO)
    slug = "ricerca-sul-nas"
    first, _ = create(client, project=slug)

    same = post(client)
    assert same.status_code == 409
    assert (detail(same)["code"], detail(same)["can_override"], detail(same)["task_id"]) == ("already_working", True, first)
    same_project = post(client, repo=OTHER_REPO, project=slug)
    assert detail(same_project)["code"] == "already_working"
    assert post(client, base_ref="wip/studio/altro").status_code == 201
    assert post(client, repo=OTHER_REPO).status_code == 201
    assert post(client, allow_double=True).status_code == 201


def test_the_items_of_an_approved_plan_run_together(client, on, mgr):
    new_project(client, code_repo=REPO)
    slug = "ricerca-sul-nas"
    plan.set_plan(slug, [{"key": k, "request": "Fai " + k, "executor": "claude", "repo": REPO} for k in ("uno", "due")])

    assert client.post(f"/v1/projects/{slug}/approve").status_code == 200

    items = client.get(f"/v1/projects/{slug}").json()["items"]
    assert [i["status"] for i in items] == ["running", "running"]


def test_the_plan_knows_the_clis_of_the_runner(client, on, mgr):
    new_project(client)
    add_local(on)
    item = {"key": "uno", "request": "Fai", "executor": "opencode", "repo": REPO}

    plan.set_plan("ricerca-sul-nas", [item])
    with pytest.raises(service.ProjectError) as bad:
        plan.set_plan("ricerca-sul-nas", [{**item, "executor": "gemini"}])

    assert "local, claude, agy, grok, opencode" in bad.value.message


def test_the_branches_of_a_repository_come_from_the_runner(client, on):
    on.branches = [{"name": "wip/studio/notifiche", "sha": "abc1234", "date": "2026-12-25T05:10:00+01:00",
                    "subject": "x", "ahead": 2, "behind": 0}]

    res = client.get("/v1/executors/branches", params={"repo": REPO})
    assert res.json() == {"repo": REPO, "default": "main", "fetched": True, "fetch_error": None, "branches": on.branches}
    on.branches_error = (422, "repo_not_git")
    res = client.get("/v1/executors/branches", params={"repo": "x"})
    assert (res.status_code, detail(res)["code"]) == (422, "repo_not_git")
    on.down = True
    assert client.get("/v1/executors/branches", params={"repo": REPO}).status_code == 502
    set_fields(enabled=False)
    assert detail(client.get("/v1/executors/branches", params={"repo": REPO}))["code"] == "executors_disabled"


# --- 1.3: un lavoro esterno lo avvia una persona ---------------------------------------------------------

def run_tool(registry, args=None, security="dangerous", thread_id="t-human", **kw):
    return registry.execute_tool("start_external_task", args or TOOL_ARGS, ["executors"], thread_id=thread_id,
                                 mode="act", security_mode=security, tag=kw.pop("tag", flows.PUBLIC_TAG), **kw)


def approve_and_run(registry, args=None, thread_id="t-human", action="approve", **kw):
    res = run_tool(registry, args, thread_id=thread_id, **kw)
    assert res.get("approval_required"), res
    approvals.resolve_approval(res["request_id"], action=action)
    request = approvals.approved_request_for(res["request_id"], "start_external_task", args or TOOL_ARGS, thread_id, "act")
    return run_tool(registry, args, thread_id=thread_id, approved_request=request, **kw)


def external_tasks():
    return [t for t in store.list_tasks("all") if t["executor"]]


@pytest.mark.parametrize("security", ["dangerous", "normal", "safest", "auto"])
@pytest.mark.parametrize("permission", [None, "thread", "always"])
def test_no_mode_and_no_permission_starts_an_external_job_without_a_person(monkeypatch, on, mgr, real_registry,
                                                                           security, permission):
    reviewed = []
    monkeypatch.setattr(auto_review, "review", lambda *a, **k: reviewed.append(a))
    thread = f"t-{security}-{permission}"
    granted = permissions.grant_permission("start_external_task", permission, thread_id=thread) if permission else None
    try:
        res = run_tool(real_registry, security=security, thread_id=thread)
        in_automation = run_tool(real_registry, security=security, thread_id=thread, automation_id="auto_1")
    finally:
        if permission == "always":
            permissions.revoke_permission(granted["id"])

    assert res["approval_required"] and in_automation["approval_required"]
    assert external_tasks() == [] and reviewed == []
    assert approvals.get_approval_request(res["request_id"]).status == "pending"


def test_an_isolated_chat_permission_does_not_start_it_either(on, mgr, real_registry):
    chat_modes.set_modes("t-isolata", isolated=True)
    permissions.grant_permission("start_external_task", "thread", thread_id="t-isolata")

    assert run_tool(real_registry, thread_id="t-isolata")["approval_required"]
    assert external_tasks() == []


@pytest.mark.parametrize("action", ["approve_thread", "approve_always"])
def test_a_yes_is_for_that_call_only(on, mgr, real_registry, action):
    tag = flows.tag_of(Label.PRIVATE, "test")

    res = approve_and_run(real_registry, action=action, thread_id=f"t-{action}", security="normal", tag=tag)

    assert "task_id" in res
    assert not permissions.is_tool_preapproved("start_external_task", TOOL_ARGS, thread_id=f"t-{action}")
    again = run_tool(real_registry, {**TOOL_ARGS, "repo": OTHER_REPO}, security="normal", thread_id=f"t-{action}", tag=tag)
    # Nemmeno l'uscita di dati della stessa scheda è diventata un permesso
    assert again["approval_required"] and flows.is_flow_capability(
        approvals.get_approval_request(again["request_id"]).flow_capability)
