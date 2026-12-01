# ruff: noqa: F401, F811
# Le fixture degli altri file di test si importano per nome: pytest le trova nel modulo
"""T4b: il piano che si esegue (docs/tasks/T4B_CONTRACT.md, punti 1 e 2).

Il runner è finto (`ProjectsRunner` di test_projects) e il grafo dei task locali è quello di `test_tasks` (`World`): i lavori
`local` sono task veri nel `TaskManager`, senza chiamate a un modello e senza rete. Le attese sono eventi o `_until`."""
import sqlite3
import threading
import time

import pytest
from test_agent_runner_stream import _AnsweringGraph, _start, _system_prompts
from test_projects import (
    COMMIT,
    PROJECTS_REPO,
    SECRET_TEXT,
    ProjectsRunner,
    _clean_projects,
    call,
    err,
    fake,
    new_project,
    on,
)
from test_tasks import _finished, _status, _turn, thread, world
from test_tasks_external import (
    OTHER_REPO,
    REPO,
    _clean_settings,
    _until,
    client,
    events,
    final_message,
    mgr,
    post,
    real_registry,
    set_fields,
    wait_job,
    wait_status,
)

from app.agent import graph as graph_module
from app.agent import llm_calls, tool_catalog
from app.agent.mode_policy import get_mode_policy
from app.api import agent_runner
from app.core.config import settings
from app.memory import thread_store
from app.projects import names, plan, service
from app.projects import store as pstore
from app.security import flows, policy
from app.security.flows import Label
from app.tasks import external, gate, store
from app.tasks import manager as manager_module

SLUG = "il-nas"


def item(key, executor="local", **over):
    """Un lavoro del piano, come lo scrive l'agente."""
    base = {"key": key, "title": f"Lavoro {key}", "request": f"Fai {key}.", "executor": executor}
    if executor != "local":
        base["repo"] = REPO
    return {**base, **over}


def put_plan(client, items, slug=SLUG):
    return client.put(f"/v1/projects/{slug}/plan", json={"items": items})


@pytest.fixture
def proj():
    """Un progetto in `draft` (solo nel database: nessuna chiamata al runner)."""
    pstore.create(SLUG, "Il NAS")
    return SLUG


def keys(slug=SLUG):
    return [i["key"] for i in pstore.items(slug)]


def statuses(slug=SLUG):
    return {i["key"]: i["status"] for i in pstore.items(slug)}


# --- I dati (punto 1) --------------------------------------------------------------------------------

def test_an_old_database_gets_the_new_columns_and_the_items_table(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with sqlite3.connect(settings.tasks_db_path) as conn:
        conn.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, origin_channel TEXT, "
                     "origin_chat TEXT, request TEXT NOT NULL, mode TEXT NOT NULL, options_json TEXT NOT NULL, "
                     "provider TEXT, status TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0, "
                     "status_reason TEXT, tag_json TEXT, result_message_id TEXT, created_at TEXT NOT NULL, "
                     "started_at TEXT, finished_at TEXT, reverted_at TEXT, executor TEXT, repo TEXT, job_id TEXT, project TEXT)")
        conn.execute("CREATE TABLE projects (slug TEXT PRIMARY KEY, title TEXT NOT NULL, phase TEXT NOT NULL, "
                     "code_repo TEXT, code_branch TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("INSERT INTO projects VALUES ('vecchio', 'Vecchio', 'plan', NULL, NULL, 'a', 'a')")
        conn.execute("INSERT INTO tasks (task_id, thread_id, request, mode, options_json, status, created_at) "
                     "VALUES ('tsk_old', 't', 'r', 'act', '{}', 'completed', '2026-11-01T10:00:00+00:00')")

    store.init_db()
    pstore.init_db()
    store.init_db()
    pstore.init_db()  # idempotente

    assert store.summary(store.get("tsk_old"))["project_item"] is None
    assert pstore.get("vecchio")["thread_id"] is None
    assert pstore.items("vecchio") == []
    created = pstore.replace_items("vecchio", [{**item("aa"), "mode": "act", "depends_on": [], "tag": None}])
    assert created[0]["id"].startswith("pi_") and len(created[0]["id"]) == 15 and created[0]["status"] == "planned"
    task = store.create("t", "r", "act", {}, None, None, project="vecchio", project_item=created[0]["id"])
    assert store.summary(store.get(task["task_id"]))["project_item"] == created[0]["id"]


def test_the_summary_has_the_thread_and_the_items_per_state(client, on):
    slug = new_project(client)["slug"]

    body = client.get("/v1/projects").json()["projects"][0]
    assert body["thread_id"] is None
    assert body["items"] == {"planned": 0, "running": 0, "done": 0, "failed": 0, "canceled": 0, "skipped": 0}
    assert put_plan(client, [item("aa"), item("bb", depends_on=["aa"])], slug).status_code == 200
    first = pstore.items(slug)[0]
    pstore.update_item(first["id"], status="done")

    body = client.get("/v1/projects").json()["projects"][0]
    assert body["items"] == {"planned": 1, "running": 0, "done": 1, "failed": 0, "canceled": 0, "skipped": 0}


def test_the_detail_has_the_full_rows_of_the_plan_and_the_thread(client, on):
    slug = new_project(client)["slug"]
    put_plan(client, [item("aa", title="Primo", request="Prima cosa"), item("bb", "claude", depends_on=["aa"])], slug)

    body = client.get(f"/v1/projects/{slug}").json()

    assert body["thread_id"] is None
    assert [i["key"] for i in body["items"]] == ["aa", "bb"]
    first, second = body["items"]
    assert set(first) == {"id", "slug", "position", "key", "title", "request", "executor", "repo", "mode", "depends_on",
                          "tag", "status", "reason", "task_id", "created_at", "updated_at"}
    assert (first["slug"], first["position"], first["title"], first["request"]) == (slug, 0, "Primo", "Prima cosa")
    assert (first["executor"], first["repo"], first["mode"], first["depends_on"]) == ("local", None, "act", [])
    assert (second["position"], second["executor"], second["repo"], second["mode"], second["depends_on"]) == (
        1, "claude", REPO, None, ["aa"])
    assert (first["status"], first["reason"], first["task_id"]) == ("planned", None, None)
    assert first["tag"]["label"] == "public"
    assert body["item_counts"]["planned"] == 2


# --- La validazione del piano (punto 2) --------------------------------------------------------------

BAD_PLANS = {
    "vuoto": ([], "da 1 a 30"),
    "troppi": ([item(f"lavoro-{n}") for n in range(31)], "da 1 a 30"),
    "chiave doppia": ([item("aa"), item("aa")], "già usata"),
    "chiave con maiuscole": ([item("Prima")], "chiave"),
    "chiave corta": ([item("a")], "chiave"),
    "chiave mancante": ([{"title": "t", "request": "r", "executor": "local"}], "chiave"),
    "dipendenza che non c'è": ([item("aa", depends_on=["fantasma"])], "fantasma"),
    "dipende da sé": ([item("aa", depends_on=["aa"])], "sé stesso"),
    "ciclo": ([item("aa", depends_on=["cc"]), item("bb", depends_on=["aa"]), item("cc", depends_on=["bb"])], "ciclo"),
    "dipendenze non una lista": ([item("aa", depends_on="bb")], "depends_on"),
    "esecutore ignoto": ([item("aa", executor="gemini")], "esecutore"),
    "esterno senza repo": ([{**item("aa", "claude"), "repo": None}], "repo"),
    "repo fuori dal runner": ([item("aa", "claude", repo="progetti/sconosciuto")], "non è fra quelli del runner"),
    "mode su un esterno": ([item("aa", "grok", mode="act")], "mode"),
    "mode ignoto": ([item("aa", mode="plan")], "mode"),
    "titolo vuoto": ([item("aa", title="  ")], "title"),
    "titolo lungo": ([item("aa", title="t" * 201)], "title"),
    "richiesta vuota": ([item("aa", request="")], "request"),
    "richiesta lunga": ([item("aa", request="r" * 8001)], "request"),
}


@pytest.mark.parametrize("name", list(BAD_PLANS))
def test_a_bad_plan_is_422_with_the_reason_and_leaves_the_old_plan(client, on, name):
    slug = new_project(client)["slug"]
    assert put_plan(client, [item("buono")], slug).status_code == 200
    items, reason = BAD_PLANS[name]

    res = put_plan(client, items, slug)

    assert (res.status_code, err(res)["code"]) == (422, "bad_plan"), name
    assert reason in err(res)["message"], (name, err(res)["message"])
    assert keys(slug) == ["buono"]


def test_a_malformed_body_is_a_bad_plan_not_a_server_error(client, on):
    slug = new_project(client)["slug"]

    for body in ({"items": "no"}, {"items": ["a"]}, {"items": [1]}):
        res = client.put(f"/v1/projects/{slug}/plan", json=body)
        assert (res.status_code, err(res)["code"]) == (422, "bad_plan"), body


def test_limits_are_inclusive_and_the_cycle_message_names_the_keys(client, on):
    slug = new_project(client)["slug"]
    assert put_plan(client, [item(f"lavoro-{n}") for n in range(30)], slug).status_code == 200
    assert put_plan(client, [item("ab")], slug).status_code == 200
    assert put_plan(client, [item("a" * 63, title="t" * 200, request="r" * 8000)], slug).status_code == 200

    res = put_plan(client, [item("uno", depends_on=["due"]), item("due", depends_on=["uno"])], slug)

    assert "uno -> due -> uno" in err(res)["message"]


def test_a_valid_plan_is_saved_with_defaults_and_ignores_a_repo_on_a_local_job(client, on):
    slug = new_project(client)["slug"]
    plan_items = [item("aa", repo="progetti/ignorato"), item("bb", mode="ask", depends_on=["aa", "aa"]),
                  item("cc", "agy", repo=OTHER_REPO, depends_on=["bb"])]

    res = put_plan(client, plan_items, slug)

    assert res.status_code == 200
    rows = res.json()["items"]
    assert [(r["key"], r["executor"], r["repo"], r["mode"], r["depends_on"]) for r in rows] == [
        ("aa", "local", None, "act", []), ("bb", "local", None, "ask", ["aa"]), ("cc", "agy", OTHER_REPO, None, ["bb"])]
    assert [r["position"] for r in rows] == [0, 1, 2]


def test_the_plan_is_replaced_as_a_whole(client, on):
    slug = new_project(client)["slug"]
    put_plan(client, [item("aa"), item("bb"), item("cc")], slug)
    old_ids = {i["id"] for i in pstore.items(slug)}

    res = put_plan(client, [item("cc"), item("dd", depends_on=["cc"])], slug)

    assert res.status_code == 200 and keys(slug) == ["cc", "dd"]
    assert not old_ids & {i["id"] for i in pstore.items(slug)}
    assert [i["position"] for i in pstore.items(slug)] == [0, 1]
    assert client.get(f"/v1/projects/{slug}").json()["items"][0]["key"] == "cc"


def test_an_external_plan_needs_the_runner_and_a_local_plan_does_not(client, fake):
    pstore.create(SLUG, "Il NAS")

    assert put_plan(client, [item("aa")]).status_code == 200
    res = put_plan(client, [item("aa", "claude")])

    assert (res.status_code, err(res)["code"]) == (409, "projects_unavailable") and fake.calls == []


def test_a_plan_from_the_web_ui_labels_each_item_by_its_text(client, on):
    slug = new_project(client)["slug"]

    put_plan(client, [item("aa"), item("bb", request=f"Usa la chiave {SECRET_TEXT} per entrare."),
                      item("cc", request="Scrivi a mario.rossi@example.com")], slug)

    labels = {i["key"]: i["tag"]["label"] for i in pstore.items(slug)}
    assert labels == {"aa": "public", "bb": "secret", "cc": "private"}


# --- plan_locked (punto 2) ---------------------------------------------------------------------------

def test_the_plan_is_locked_from_the_approved_phase_on(client, on):
    slug = new_project(client)["slug"]
    put_plan(client, [item("aa")], slug)

    for phase in ("approved", "running", "verify", "done"):
        pstore.update(slug, phase=phase)
        res = put_plan(client, [item("nuovo")], slug)
        assert (res.status_code, err(res)["code"]) == (409, "plan_locked"), phase
        assert keys(slug) == ["aa"]
    for phase in ("draft", "research", "context", "plan"):
        pstore.update(slug, phase=phase)
        assert put_plan(client, [item(f"in-{phase}")], slug).status_code == 200, phase
    # Con la fase di nuovo `plan` si cambia, e un piano sbagliato sulla fase chiusa dà prima plan_locked
    pstore.update(slug, phase="approved")
    assert err(put_plan(client, [], slug))["code"] == "plan_locked"


def test_an_unknown_project_is_404(client, on):
    assert put_plan(client, [item("aa")], "non-c-e").status_code == 404


def test_the_plan_routes_need_the_api_key(on, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import api
    monkeypatch.setattr(settings, "api_secret_key", "chiave-api-di-test")
    anonymous = TestClient(api)

    calls = [("PUT", "/v1/projects/x/plan", {"items": []})]
    for method, path, body in calls:
        assert anonymous.request(method, path, json=body).status_code in (401, 403), (method, path)


# --- Il tool (punto 2) -------------------------------------------------------------------------------

def test_set_plan_is_an_act_and_plan_tool_not_an_ask_one(real_registry):
    for mode in ("act", "plan"):
        assert "projects" in get_mode_policy(mode).allowed_registries
    assert "project_set_plan" in [t["name"] for t in real_registry.get_tools_for_mode(["projects"])]
    ask = [t["name"] for t in real_registry.get_tools_for_mode(get_mode_policy("ask").allowed_registries)]
    assert "project_set_plan" not in ask and "project_restore_plan" not in ask
    schema = next(t for t in real_registry.get_tools_for_mode(["projects"]) if t["name"] == "project_set_plan")
    assert schema["parameters"]["required"] == ["slug", "items"]
    assert schema["parameters"]["properties"]["items"]["items"]["properties"]["executor"]["enum"] == [
        "local", "claude", "agy", "grok"]


def test_set_plan_is_an_action_that_asks_for_approval_in_normal_mode(proj):
    assert not policy.is_view_tool("project_set_plan") and policy.classify_tool("project_set_plan") == "risky"
    assert policy.get_tool_metadata("project_set_plan")["category"] == "projects.plan"

    asked = policy.enforce_guardrails("project_set_plan", {"slug": SLUG, "items": [item("aa"), item("bb")]},
                                      security_mode="normal")

    assert asked["approval_required"] is True
    assert f"Scrive il piano del progetto `{SLUG}` (2 lavori)" in asked["message"]
    assert policy.enforce_guardrails("project_set_plan", {"slug": SLUG, "items": []}, security_mode="dangerous") is None


def test_set_plan_has_no_exit_and_a_public_result():
    assert flows.destination_for_tool("project_set_plan", {"slug": SLUG, "items": []}) is None
    assert flows.result_tag("project_set_plan", {}, {}).label == Label.PUBLIC
    assert flows.result_tag("project_restore_plan", {}, {}).label == Label.INTERNAL


def test_the_tool_writes_the_plan_and_stores_the_tag_of_the_call(proj, real_registry):
    private = flows.tag_of(Label.PRIVATE, "ha letto la posta")

    res = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa"), item("bb", depends_on=["aa"])]}, tag=private)

    assert res["count"] == 2 and [i["key"] for i in res["items"]] == ["aa", "bb"] and "tag" not in res["items"][0]
    rows = pstore.items(SLUG)
    assert [r["tag"]["label"] for r in rows] == ["private", "private"] and rows[0]["tag"]["reasons"] == ["ha letto la posta"]
    # Nessuna approvazione per l'uscita: il piano resta nel database, anche con un'etichetta alta
    secret = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("ss")]}, tag=flows.tag_of(Label.SECRET, "t"))
    assert secret["count"] == 1 and pstore.items(SLUG)[0]["tag"]["label"] == "secret"


def test_the_tool_asks_in_normal_mode_and_writes_nothing_until_approved(proj, real_registry):
    asked = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa")]}, security="normal")

    assert asked["approval_required"] is True and pstore.items(SLUG) == []


def test_the_tool_answers_with_the_error_and_its_code(proj, real_registry, on):
    on.add(SLUG)
    bad = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa", depends_on=["x"])]})
    assert bad["code"] == "bad_plan" and "x" in bad["error"]
    assert call(real_registry, "project_set_plan", {"slug": SLUG, "items": "no"})["code"] == "bad_plan"
    assert call(real_registry, "project_set_plan", {"items": [item("aa")]})["code"] == "bad_request"
    assert call(real_registry, "project_set_plan", {"slug": "non-c-e", "items": [item("aa")]})["code"] == "project_not_found"
    ok = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa")]})
    assert ok["count"] == 1
    pstore.update(SLUG, phase="approved")
    locked = call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("bb")]})
    assert locked["code"] == "plan_locked" and locked["error"] and keys() == ["aa"]
    for phase in ("running", "verify", "done"):
        pstore.update(SLUG, phase=phase)
        assert call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("bb")]})["code"] == "plan_locked"


def test_project_read_includes_the_items(proj, real_registry, on):
    on.add(SLUG)
    call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa"), item("bb", "grok", depends_on=["aa"])]})

    state = call(real_registry, "project_read", {"slug": SLUG})

    assert [(i["key"], i["executor"], i["repo"], i["depends_on"], i["status"]) for i in state["items"]] == [
        ("aa", "local", None, [], "planned"), ("bb", "grok", REPO, ["aa"], "planned")]
    assert state["items"][0]["request"] == "Fai aa." and "tag" not in state["items"][0]
    only_file = call(real_registry, "project_read", {"slug": SLUG, "path": "plan.md"})
    assert "items" not in only_file


# --- Il ritorno indietro del tool (punto 2) ----------------------------------------------------------

def test_the_plan_is_reversible_with_the_previous_plan(proj, real_registry):
    call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("vecchio"), item("secondo", depends_on=["vecchio"])]},
         tag=flows.tag_of(Label.INTERNAL, "t"))
    before = pstore.items(SLUG)

    with tool_catalog.collect_effects() as collector:
        call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("nuovo")]})

    [recorded] = collector.items
    effect = recorded["effect"]
    assert effect["reversible"] is True and effect["tool"] == "project_set_plan"
    assert effect["inverse"]["tool"] == "project_restore_plan"
    assert [i["key"] for i in effect["inverse"]["args"]["items"]] == ["vecchio", "secondo"]
    assert keys() == ["nuovo"]
    # L'inversa è un tool interno: solo come compensazione, e rimette il piano di prima (anche l'etichetta)
    refused = call(real_registry, effect["inverse"]["tool"], effect["inverse"]["args"])
    assert refused.get("tool_not_found") is True and keys() == ["nuovo"]
    undone = real_registry.execute_tool(effect["inverse"]["tool"], effect["inverse"]["args"], ["projects"], thread_id="t-prog",
                                        mode="revert", security_mode="dangerous", compensation=True)
    assert undone["count"] == 2 and keys() == ["vecchio", "secondo"]
    restored = pstore.items(SLUG)
    assert [(r["title"], r["request"], r["depends_on"], r["tag"]["label"]) for r in restored] == [
        (b["title"], b["request"], b["depends_on"], "internal") for b in before]


def test_a_first_plan_reverts_to_an_empty_one(proj, real_registry):
    with tool_catalog.collect_effects() as collector:
        call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa")]})

    inverse = collector.items[0]["effect"]["inverse"]
    assert inverse == {"tool": "project_restore_plan", "args": {"slug": SLUG, "items": []}}
    real_registry.execute_tool(inverse["tool"], inverse["args"], ["projects"], thread_id="t", mode="revert",
                               security_mode="dangerous", compensation=True)
    assert pstore.items(SLUG) == []


def test_the_restore_does_not_touch_an_approved_plan(proj, real_registry):
    with tool_catalog.collect_effects() as collector:
        call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa")]})
    pstore.update(SLUG, phase="approved")
    inverse = collector.items[0]["effect"]["inverse"]

    res = real_registry.execute_tool(inverse["tool"], inverse["args"], ["projects"], thread_id="t", mode="revert",
                                     security_mode="dangerous", compensation=True)

    assert res["code"] == "plan_locked" and keys() == ["aa"]


def test_the_set_plan_tool_declares_a_reversal():
    assert tool_catalog.get_rollback_info("project_set_plan") == {"reversible": True}
    assert tool_catalog.get_rollback_info("project_restore_plan") == {"reversible": False}


def test_reverting_a_task_puts_the_previous_plan_back(client, on, mgr, real_registry):
    pstore.create(SLUG, "Il NAS")
    on.add(SLUG)
    call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("prima")]})
    task = store.create("t-prog", "Scrivi il piano", "act", {}, None, None)
    store.set_status(task["task_id"], "working")
    token = gate.task_id_var.set(task["task_id"])
    try:
        call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("dopo"), item("ancora")]})
    finally:
        gate.task_id_var.reset(token)
    store.set_status(task["task_id"], "completed")
    assert keys() == ["dopo", "ancora"]

    res = client.post(f"/v1/tasks/{task['task_id']}/revert")

    assert res.status_code == 202
    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task["task_id"])))
    assert keys() == ["prima"] and events(task["task_id"], "revert_done") == [{"undone": 1, "manual": 0}]
