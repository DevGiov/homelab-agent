# ruff: noqa: F401, F811
# Le fixture degli altri file di test si importano per nome: pytest le trova nel modulo
"""T4b: il piano che si esegue (docs/tasks/T4B_CONTRACT.md, punti 1-4).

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
    call_tool,
    cli_entry,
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
from app.agent.agent_prompts import RICH_ANSWER_RULE
from app.agent.mode_policy import get_mode_policy
from app.api import agent_runner
from app.core.config import settings
from app.executors import clis
from app.memory import thread_store
from app.projects import execution, names, plan, service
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
    assert client.get(f"/v1/projects/{slug}/approve-check").status_code == 200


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
    assert client.get("/v1/projects/non-c-e/approve-check").status_code == 404


def test_the_plan_routes_need_the_api_key(on, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import api
    monkeypatch.setattr(settings, "api_secret_key", "chiave-api-di-test")
    anonymous = TestClient(api)

    calls = [("PUT", "/v1/projects/x/plan", {"items": []}), ("GET", "/v1/projects/x/approve-check", None),
             ("POST", "/v1/projects/x/thread", None), ("POST", "/v1/projects/x/items/pi_1/retry", None),
             ("POST", "/v1/projects/x/items/pi_1/skip", None), ("POST", "/v1/projects/x/stop", None)]
    for method, path, body in calls:
        assert anonymous.request(method, path, json=body).status_code in (401, 403), (method, path)


# --- Il tool (punto 2) -------------------------------------------------------------------------------

def test_set_plan_is_an_act_and_plan_tool_not_an_ask_one(real_registry):
    clis.remember({"clis": [cli_entry("claude", "Claude Code"), cli_entry("agy", "agy"), cli_entry("grok", "Grok")]})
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


# --- La conversazione del progetto (punto 3) ---------------------------------------------------------

def thread_of(slug=SLUG):
    return pstore.get(slug)["thread_id"]


def thread_texts(slug=SLUG):
    return [m["content"] for m in thread_store.get_thread_messages(thread_of(slug))]


def test_the_thread_is_created_once_with_a_title_and_an_intro(client, proj):
    first = client.post(f"/v1/projects/{SLUG}/thread")

    assert first.status_code == 200
    thread_id = first.json()["thread_id"]
    assert thread_id and pstore.get(SLUG)["thread_id"] == thread_id
    assert thread_store.get_thread_title(thread_id) == "Progetto: Il NAS"
    [intro] = thread_store.get_thread_messages(thread_id)
    assert intro["sender"] == "assistant" and "Il NAS" in intro["content"] and "project_set_plan" in intro["content"]
    assert client.post(f"/v1/projects/{SLUG}/thread").json() == {"thread_id": thread_id}
    assert client.post(f"/v1/projects/{SLUG}/thread").json() == {"thread_id": thread_id}
    assert len(thread_store.get_thread_messages(thread_id)) == 1
    assert client.get("/v1/projects").json()["projects"][0]["thread_id"] == thread_id
    assert client.get(f"/v1/projects/{SLUG}").json()["thread_id"] == thread_id
    assert client.post("/v1/projects/non-c-e/thread").status_code == 404


def test_two_calls_at_the_same_time_make_one_thread(proj):
    results = []
    barrier = threading.Barrier(4)

    def make():
        barrier.wait()
        results.append(execution.ensure_thread(SLUG))

    threads = [threading.Thread(target=make) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(set(results)) == 1 and len(thread_store.get_thread_messages(results[0])) == 1


def test_a_deleted_conversation_is_reopened_with_the_same_id(client, proj):
    thread_id = client.post(f"/v1/projects/{SLUG}/thread").json()["thread_id"]
    thread_store.delete_thread_messages(thread_id)
    assert thread_store.get_thread_messages(thread_id) == []

    again = client.post(f"/v1/projects/{SLUG}/thread").json()["thread_id"]

    assert again == thread_id and len(thread_store.get_thread_messages(thread_id)) == 1


def test_a_task_born_in_the_project_thread_belongs_to_the_project(world, thread, client, proj):
    thread_id = client.post(f"/v1/projects/{SLUG}/thread").json()["thread_id"]
    world.routes["fai la ricerca"] = "act"
    world.routes["pensaci"] = "plan"

    in_project = _turn("fai la ricerca", thread_id)["task"]["task_id"]
    planned = _turn("pensaci", thread_id)["task"]["task_id"]
    elsewhere = _turn("fai la ricerca", thread)["task"]["task_id"]

    for task_id in (in_project, planned):
        assert store.get(task_id)["project"] == SLUG and store.get(task_id)["project_item"] is None
        _finished(task_id)
    _finished(elsewhere)
    assert store.get(elsewhere)["project"] is None
    assert {t["task_id"] for t in store.project_tasks(SLUG)} == {in_project, planned}
    assert client.get(f"/v1/projects/{SLUG}").json()["tasks"][0]["project"] == SLUG


def test_an_explicit_project_wins_over_the_thread(proj):
    pstore.create("altro-progetto", "Altro")
    thread_id = execution.ensure_thread(SLUG)

    task = manager_module.create_task(thread_id, "r", "act", {}, None, project="altro-progetto")
    plain = manager_module.create_task(thread_id, "r", "act", {}, None)

    assert task["project"] == "altro-progetto" and plain["project"] == SLUG


def test_the_external_tool_in_the_project_thread_takes_the_project(on, mgr, real_registry, proj):
    on.add(SLUG)
    thread_id = execution.ensure_thread(SLUG)
    args = {"cli": "claude", "repo": REPO, "request": "Rifattorizza x.py"}

    def finish(task_id):  # un solo lavoro alla volta sullo stesso progetto e repository: il primo si chiude
        assert _until(lambda: store.get(task_id)["job_id"])
        on.complete(store.get(task_id)["job_id"])
        assert _until(lambda: store.get(task_id)["status"] == "completed")

    res = call_tool(real_registry, args, thread_id=thread_id)
    finish(res["task_id"])
    explicit = call_tool(real_registry, {**args, "project": SLUG}, thread_id="t-altra")

    assert store.get(res["task_id"])["project"] == SLUG
    assert store.get(explicit["task_id"])["project"] == SLUG
    finish(explicit["task_id"])
    outside = call_tool(real_registry, {**args, "request": "Un altro lavoro"}, thread_id="t-altra")
    assert store.get(outside["task_id"])["project"] is None


def test_a_task_started_from_the_web_ui_in_the_project_thread_belongs_to_it(client, on, mgr, proj):
    on.add(SLUG)
    thread_id = execution.ensure_thread(SLUG)

    res = post(client, thread_id=thread_id)

    assert res.status_code == 201 and res.json()["project"] == SLUG


INSTRUCTION = ("Questa è la conversazione del progetto il-nas (fase plan). Il contesto è nei file del progetto: usa "
               "project_read.")


def test_the_turns_of_the_project_thread_have_the_extra_instruction_line(proj):
    pstore.update(SLUG, phase="plan")
    thread_id = execution.ensure_thread(SLUG)
    graph = _AnsweringGraph()

    _start(graph, thread_id)

    answer, selection, no_system = _system_prompts(graph)
    # La riga arriva alle risposte, alla scelta dei tool e al piano; il contenuto dei file non c'è. Le risposte della Web UI
    # hanno prima la regola sui blocchi `chart` e `mermaid`
    assert answer == f"Sei l'agente.\n\n{RICH_ANSWER_RULE}\n\n{INSTRUCTION}"
    assert selection == f"Scegli il tool.\n\n{INSTRUCTION}"
    assert no_system == f"{RICH_ANSWER_RULE}\n\n{INSTRUCTION}"
    assert execution.thread_instruction(thread_id) == INSTRUCTION
    pstore.update(SLUG, phase="running")
    assert "(fase running)" in execution.thread_instruction(thread_id)


def test_other_conversations_get_no_extra_line(proj):
    execution.ensure_thread(SLUG)
    graph = _AnsweringGraph()

    _start(graph, f"t-altra-{time.time_ns()}")

    assert _system_prompts(graph) == [f"Sei l'agente.\n\n{RICH_ANSWER_RULE}", "Scegli il tool.", RICH_ANSWER_RULE]
    assert execution.thread_instruction("t-altra") is None and execution.thread_instruction(None) is None


def test_the_instruction_line_reaches_the_plan_role_and_not_the_other_roles(proj):
    from app.llm import roles
    pstore.update(SLUG, phase="plan")
    token = llm_calls.turn_instruction_var.set(INSTRUCTION)
    seen = []

    class Provider:
        def effective_model(self, model):
            return "m"

        def chat(self, messages, **kwargs):
            seen.append((kwargs["role"], [m["content"] for m in messages if m["role"] == "system"]))
            return {"content": "ok", "reasoning_content": ""}

    try:
        from unittest.mock import patch
        with patch.object(llm_calls, "get_provider", return_value=Provider()):
            for role in (roles.PLAN, roles.ROUTE, roles.TITLE, roles.ANSWER):
                llm_calls.call_llm("q", system_prompt="Base.", tag=flows.PUBLIC_TAG, role=role)
    finally:
        llm_calls.turn_instruction_var.reset(token)

    assert dict(seen) == {roles.PLAN: [f"Base.\n\n{INSTRUCTION}"], roles.ROUTE: ["Base."], roles.TITLE: ["Base."],
                          roles.ANSWER: [f"Base.\n\n{INSTRUCTION}"]}


# --- L'esecuzione (punto 4) --------------------------------------------------------------------------

CLOUD = "cloud-test"


@pytest.fixture
def env(world, on, monkeypatch):
    """Il grafo finto dei task locali e il runner finto degli esterni, con il provider predefinito "cloud" (i task locali
    del piano partono insieme) e il giro del follow veloce. Ciò che il test lascia in coda o in corso si annulla."""
    from app.llm import providers
    monkeypatch.setitem(providers._SETTINGS, "default_provider", CLOUD)
    monkeypatch.setattr(settings, "tasks_cloud_parallel", 4)
    monkeypatch.setattr(external, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(external, "CANCEL_WAIT_SECONDS", 0.05)
    set_fields(max_parallel_total=4, max_parallel_per_cli=3)
    on.add(SLUG, "Il NAS")
    world.runner = on
    # Anche i lavori `ask` girano nel grafo finto (il `world` di test_tasks finge solo act e plan)
    monkeypatch.setattr(graph_module, "ask_graph_node", world.subgraph)
    world.graph = graph_module.build_graph()
    monkeypatch.setattr(agent_runner, "get_app_graph", lambda: world.graph)
    yield world
    manager = manager_module.get_manager()
    for task in store.by_status(store.SUBMITTED):
        manager.cancel(task["task_id"])
    for task_id in manager.running():
        try:
            manager.cancel(task_id)
        except Exception:
            pass
    for event in world.gates.values():
        event.set()
    assert _until(lambda: not manager.running()), "un task è rimasto in esecuzione"


def footer(key, slug=SLUG):
    return f"Lavoro {key} del progetto {slug}. Il contesto è nei file del progetto (project_read)."


def text_of(key, request=None, slug=SLUG):
    """La richiesta con cui parte il task locale di un lavoro: quella del lavoro più la riga in fondo."""
    return f"{request or f'Fai {key}.'}\n\n{footer(key, slug)}"


def start_project(client, items, slug=SLUG, approve=True):
    """Il progetto con il suo piano, e (se `approve`) approvato dalla Web UI."""
    if not pstore.get(slug):
        pstore.create(slug, "Il NAS")
    pstore.update(slug, phase="plan")
    assert put_plan(client, items, slug).status_code == 200
    return client.post(f"/v1/projects/{slug}/approve") if approve else None


def wait_item(key, status, slug=SLUG):
    assert _until(lambda: statuses(slug).get(key) == status), (key, status, statuses(slug))


def item_row(key, slug=SLUG):
    return next(i for i in pstore.items(slug) if i["key"] == key)


def item_task(key, slug=SLUG):
    assert _until(lambda: item_row(key, slug)["task_id"]), f"il lavoro {key} non ha un task"
    return store.get(item_row(key, slug)["task_id"])


def phase(slug=SLUG):
    return pstore.get(slug)["phase"]


def wait_phase(expected, slug=SLUG):
    assert _until(lambda: phase(slug) == expected), (expected, phase(slug))


def job_of(env, task):
    """Il job del task sul runner finto, quando il lavoratore l'ha salvato nel task."""
    assert _until(lambda: store.get(task["task_id"])["job_id"]), "il task non ha ancora il suo job"
    return env.runner.job_for(task["task_id"])


def finish_all(world):
    for event in world.gates.values():
        event.set()


def test_approve_with_items_starts_the_running_phase_and_only_the_jobs_without_dependencies(client, env):
    for key in ("aa", "cc"):
        env.gate(text_of(key))
    res = start_project(client, [item("aa"), item("bb", depends_on=["aa"]), item("cc")])

    assert res.status_code == 200 and res.json()["phase"] == "running"
    assert pstore.events(SLUG)[-1]["type"] == "phase" and pstore.events(SLUG)[-1]["data"] == {
        "from": "plan", "to": "running", "by": "user"}
    assert env.entered[text_of("aa")].wait(5) and env.entered[text_of("cc")].wait(5)
    assert statuses() == {"aa": "running", "bb": "planned", "cc": "running"}
    tasks = store.project_tasks(SLUG)
    assert len(tasks) == 2 and {t["project_item"] for t in tasks} == {item_row("aa")["id"], item_row("cc")["id"]}
    assert all(t["project"] == SLUG and t["status"] == "working" for t in tasks)
    assert item_row("bb")["task_id"] is None and item_row("aa")["task_id"] == item_task("aa")["task_id"]
    assert client.get("/v1/projects").json()["projects"][0]["items"]["running"] == 2


def test_the_local_task_is_made_like_a_delegated_one_with_the_footer_and_the_default_options(client, env):
    start_project(client, [item("aa", request="Cerca i modelli di NAS."), item("bb", mode="ask", depends_on=["aa"])])
    wait_phase("running")

    task = item_task("aa")
    _finished(task["task_id"])
    ask = item_task("bb")
    _finished(ask["task_id"])

    assert task["request"] == "Cerca i modelli di NAS.\n\nLavoro aa del progetto il-nas. Il contesto è nei file del " \
                              "progetto (project_read)."
    assert (task["mode"], ask["mode"]) == ("act", "ask")
    assert task["thread_id"] == thread_of() and task["executor"] is None and task["repo"] is None
    assert task["options"]["security_mode"] == "auto" and task["options"]["web_search"] == "auto"
    assert task["options"]["provider"] == CLOUD and task["provider"] == CLOUD and "model" in task["options"]
    assert task["tag"] == item_row("aa")["tag"]
    assert env.node_states[0]["task"] == task["request"] and env.node_states[0]["security_mode"] == "auto"


def test_a_finished_task_starts_the_jobs_that_depended_on_it(client, env):
    gate_a = env.gate(text_of("aa"))
    env.gate(text_of("bb"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"]), item("cc", depends_on=["bb"])])
    assert env.entered[text_of("aa")].wait(5)
    assert statuses() == {"aa": "running", "bb": "planned", "cc": "planned"}

    gate_a.set()

    wait_item("aa", "done")
    assert env.entered[text_of("bb")].wait(5)
    assert statuses()["bb"] == "running" and statuses()["cc"] == "planned"
    assert item_row("aa")["task_id"] and item_row("aa")["reason"] is None
    env.gates[text_of("bb")].set()
    wait_item("cc", "done")
    assert [t["status"] for t in store.project_tasks(SLUG)] == ["completed"] * 3


def test_a_job_waits_for_all_its_dependencies_and_a_skipped_one_counts_as_done(client, env):
    gate_a = env.gate(text_of("aa"))
    env.behaviours[text_of("bb")] = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))
    start_project(client, [item("aa"), item("bb"), item("cc", depends_on=["aa", "bb"])])
    wait_item("bb", "failed")

    gate_a.set()

    wait_item("aa", "done")
    assert statuses()["cc"] == "planned"  # `bb` è fallito: `cc` non parte
    client.post(f"/v1/projects/{SLUG}/items/{item_row('bb')['id']}/skip")
    wait_item("cc", "done")
    assert statuses() == {"aa": "done", "bb": "skipped", "cc": "done"}


def test_a_failed_task_stops_its_dependents_and_writes_the_message(client, env):
    env.behaviours[text_of("aa")] = lambda state: (_ for _ in ()).throw(RuntimeError("il disco è pieno"))
    env.gate(text_of("cc"))
    start_project(client, [item("aa", title="La ricerca"), item("bb", depends_on=["aa"]), item("cc")])

    wait_item("aa", "failed")

    row = item_row("aa")
    assert row["reason"] == "il disco è pieno" and row["task_id"]
    assert store.get(row["task_id"])["status"] == "failed"
    message = "Il lavoro La ricerca non è riuscito: il disco è pieno. Riprovalo o saltalo dalla pagina del progetto."
    assert _until(lambda: message in thread_texts())
    assert statuses()["bb"] == "planned" and phase() == "running"
    # L'altro ramo del piano continua
    assert env.entered[text_of("cc")].wait(5) and statuses()["cc"] == "running"
    assert len(store.project_tasks(SLUG)) == 2


def test_a_canceled_task_cancels_its_job_without_a_message_and_stops_the_dependents(client, env):
    gate_a = env.gate(text_of("aa"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])
    assert env.entered[text_of("aa")].wait(5)
    task_id = item_task("aa")["task_id"]

    assert client.post(f"/v1/tasks/{task_id}/cancel").status_code == 200
    gate_a.set()

    wait_item("aa", "canceled")
    assert statuses()["bb"] == "planned" and phase() == "running"
    assert not any("non è riuscito" in t for t in thread_texts())


def test_retry_runs_a_failed_job_again_and_the_plan_goes_on(client, env):
    env.behaviours[text_of("aa")] = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])
    wait_item("aa", "failed")
    first_task = item_row("aa")["task_id"]
    del env.behaviours[text_of("aa")]

    res = client.post(f"/v1/projects/{SLUG}/items/{item_row('aa')['id']}/retry")

    assert res.status_code == 200 and res.json()["id"] == item_row("aa")["id"]
    wait_item("bb", "done")
    assert item_row("aa")["status"] == "done" and item_row("aa")["task_id"] != first_task
    assert item_row("aa")["reason"] is None
    wait_phase("verify")


def test_retry_and_skip_only_apply_to_the_right_states_and_phases(client, env):
    gate_a = env.gate(text_of("aa"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])
    assert env.entered[text_of("aa")].wait(5)
    running_id, planned_id = item_row("aa")["id"], item_row("bb")["id"]

    for action in ("retry", "skip"):
        res = client.post(f"/v1/projects/{SLUG}/items/{running_id}/{action}")
        assert (res.status_code, err(res)["code"]) == (409, "item_not_retryable" if action == "retry" else "item_not_skippable")
    assert err(client.post(f"/v1/projects/{SLUG}/items/{planned_id}/retry"))["code"] == "item_not_retryable"
    assert client.post(f"/v1/projects/{SLUG}/items/pi_nonesiste/retry").status_code == 404
    assert client.post(f"/v1/projects/{SLUG}/items/{planned_id}/skip").status_code == 200
    assert statuses() == {"aa": "running", "bb": "skipped"}
    gate_a.set()
    wait_phase("verify")
    # Un lavoro di un altro progetto non si tocca da qui
    pstore.create("altro-progetto", "Altro")
    pstore.update("altro-progetto", phase="running")
    assert client.post(f"/v1/projects/altro-progetto/items/{planned_id}/skip").status_code == 404
    # Fuori dalle fasi running e verify: not_running
    for slug_phase in ("draft", "plan", "approved", "done"):
        pstore.update(SLUG, phase=slug_phase)
        for action in ("retry", "skip"):
            res = client.post(f"/v1/projects/{SLUG}/items/{planned_id}/{action}")
            assert (res.status_code, err(res)["code"]) == (409, "not_running"), (slug_phase, action)


def test_skip_a_failed_job_lets_its_dependents_run(client, env):
    env.behaviours[text_of("aa")] = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])
    wait_item("aa", "failed")

    res = client.post(f"/v1/projects/{SLUG}/items/{item_row('aa')['id']}/skip")

    assert res.status_code == 200 and res.json()["status"] == "skipped"
    wait_item("bb", "done")
    wait_phase("verify")


def test_skip_the_last_open_job_moves_the_project_to_verify(client, env):
    env.behaviours[text_of("aa")] = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))
    start_project(client, [item("aa")])
    wait_item("aa", "failed")

    client.post(f"/v1/projects/{SLUG}/items/{item_row('aa')['id']}/skip")

    wait_phase("verify")


def test_retry_in_the_verify_phase_goes_back_to_running(client, env):
    gate_a = env.gate(text_of("aa"))
    start_project(client, [item("aa")])
    gate_a.set()
    wait_phase("verify")
    row = item_row("aa")
    pstore.update_item(row["id"], status="failed", reason="vecchio")
    env.gates[text_of("aa")] = threading.Event()
    env.gates[text_of("aa")].set()

    res = client.post(f"/v1/projects/{SLUG}/items/{row['id']}/retry")

    assert res.status_code == 200
    wait_item("aa", "done")
    wait_phase("verify")
    phases = [e["data"] for e in pstore.events(SLUG) if e["type"] == "phase"]
    assert {"from": "verify", "to": "running", "by": "user"} in phases


def test_every_job_done_moves_the_project_to_verify_with_a_message(client, env):
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])

    wait_phase("verify")

    assert statuses() == {"aa": "done", "bb": "done"}
    # L'evento si scrive subito dopo la fase: sotto carico si può leggere la fase prima dell'evento
    moved = {"from": "running", "to": "verify", "by": "agent"}
    assert _until(lambda: [e["data"] for e in pstore.events(SLUG) if e["type"] == "phase"][-1] == moved)
    done_text = "Tutti i lavori del piano sono finiti: controlla il risultato e porta il progetto a Fatto."
    assert _until(lambda: thread_texts()[-1] == done_text)
    assert thread_texts().count(done_text) == 1


def test_stop_cancels_the_running_tasks_and_goes_back_to_approved_and_approve_restarts(client, env):
    gate_a = env.gate(text_of("aa"))
    env.gate(text_of("cc"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"]), item("cc")])
    assert env.entered[text_of("aa")].wait(5) and env.entered[text_of("cc")].wait(5)
    tasks = {k: item_task(k)["task_id"] for k in ("aa", "cc")}

    res = client.post(f"/v1/projects/{SLUG}/stop")

    assert res.status_code == 200 and res.json()["phase"] == "approved"
    assert statuses() == {"aa": "canceled", "bb": "planned", "cc": "canceled"}
    finish_all(env)
    for task_id in tasks.values():
        _status(task_id, "canceled")
    assert [t["status"] for t in store.project_tasks(SLUG)] == ["canceled", "canceled"]
    # Fermo: la fine dei task non fa partire niente e non cambia i lavori
    time.sleep(0.1)
    assert statuses() == {"aa": "canceled", "bb": "planned", "cc": "canceled"} and phase() == "approved"
    assert not any("non è riuscito" in t for t in thread_texts())
    # Si riparte da `approved`: la fase torna running; i lavori annullati si riprovano a mano
    again = client.post(f"/v1/projects/{SLUG}/approve")
    assert again.status_code == 200 and again.json()["phase"] == "running"
    assert statuses() == {"aa": "canceled", "bb": "planned", "cc": "canceled"}
    client.post(f"/v1/projects/{SLUG}/items/{item_row('aa')['id']}/retry")
    wait_item("bb", "done")
    assert gate_a.is_set()


def test_stop_is_only_for_a_running_project(client, env):
    start_project(client, [item("aa")], approve=False)

    for phase_ in ("plan", "approved", "verify", "done"):
        pstore.update(SLUG, phase=phase_)
        res = client.post(f"/v1/projects/{SLUG}/stop")
        assert (res.status_code, err(res)["code"]) == (409, "not_running"), phase_
    assert client.post("/v1/projects/non-c-e/stop").status_code == 404


def test_the_approve_rules(client, env):
    pstore.create(SLUG, "Il NAS")
    pstore.update(SLUG, phase="plan")

    # Senza lavori: approved, e una seconda volta già approvato
    first = client.post(f"/v1/projects/{SLUG}/approve")
    assert first.status_code == 200 and first.json()["phase"] == "approved"
    assert pstore.events(SLUG)[-1]["data"] == {"from": "plan", "to": "approved", "by": "user"}
    second = client.post(f"/v1/projects/{SLUG}/approve")
    assert (second.status_code, err(second)["code"]) == (409, "already_approved")
    # Un piano chiuso non si scrive e con la fase `approved` e dei lavori (di prima) /approve porta a running
    pstore.update(SLUG, phase="plan")
    put_plan(client, [item("aa"), item("bb")])
    pstore.update(SLUG, phase="approved")
    env.gate(text_of("aa")), env.gate(text_of("bb"))
    third = client.post(f"/v1/projects/{SLUG}/approve")
    assert third.status_code == 200 and third.json()["phase"] == "running"
    assert pstore.events(SLUG)[-1]["data"] == {"from": "approved", "to": "running", "by": "user"}
    # Da running o oltre: sempre già approvato, anche con dei lavori
    for later in ("running", "verify", "done"):
        pstore.update(SLUG, phase=later)
        res = client.post(f"/v1/projects/{SLUG}/approve")
        assert (res.status_code, err(res)["code"]) == (409, "already_approved"), later
    assert client.post("/v1/projects/non-c-e/approve").status_code == 404


def test_approve_from_any_early_phase_with_items_runs(client, env):
    for phase_ in ("draft", "research", "context", "plan"):
        slug = f"da-{phase_}"
        pstore.create(slug, f"Da {phase_}")
        pstore.replace_items(slug, [{**item("aa"), "mode": "act", "depends_on": [], "tag": None}])
        pstore.update(slug, phase=phase_)

        res = client.post(f"/v1/projects/{slug}/approve")

        assert res.status_code == 200 and res.json()["phase"] == "running", phase_
        assert pstore.events(slug)[-1]["data"] == {"from": phase_, "to": "running", "by": "user"}
        wait_phase("verify", slug)


def test_the_patch_cannot_set_running(client, env):
    start_project(client, [item("aa")], approve=False)

    for target in ("running", "approved"):
        res = client.patch(f"/v1/projects/{SLUG}", json={"phase": target})
        assert (res.status_code, err(res)["code"]) == (422, "use_approve"), target
    assert phase() == "plan" and store.project_tasks(SLUG) == []
    # Si torna a `plan` con il PATCH, e il piano si cambia
    pstore.update(SLUG, phase="approved")
    assert err(put_plan(client, [item("nuovo")]))["code"] == "plan_locked"
    assert client.patch(f"/v1/projects/{SLUG}", json={"phase": "plan"}).status_code == 200
    assert put_plan(client, [item("nuovo")]).status_code == 200


def test_advance_does_nothing_unless_the_phase_is_running(client, env):
    start_project(client, [item("aa")], approve=False)

    for phase_ in ("draft", "research", "context", "plan", "approved", "verify", "done"):
        pstore.update(SLUG, phase=phase_)
        execution.advance(SLUG)
        assert statuses() == {"aa": "planned"} and store.project_tasks(SLUG) == [], phase_
    execution.advance("non-c-e")  # nessun errore per un progetto che non c'è


def test_two_advances_at_the_same_time_make_one_task_per_job(client, env, monkeypatch):
    env.gate(text_of("aa"))
    start_project(client, [item("aa")], approve=False)
    pstore.update(SLUG, phase="running")
    calls, second_in, release = [], threading.Event(), threading.Event()
    original = pstore.update_item

    def slow_update(item_id, **fields):
        calls.append(fields)
        if len(calls) == 1:
            assert release.wait(5)  # il primo `advance` è fermo dopo aver letto i lavori, prima di scriverne lo stato
        else:
            second_in.set()
        return original(item_id, **fields)

    monkeypatch.setattr(pstore, "update_item", slow_update)
    first = threading.Thread(target=execution.advance, args=(SLUG,))
    first.start()
    assert _until(lambda: len(calls) == 1)
    second = threading.Thread(target=execution.advance, args=(SLUG,))
    second.start()

    assert not second_in.wait(0.3), "il secondo advance è entrato mentre il primo teneva il lock"
    release.set()
    first.join(5)
    second.join(5)

    assert len(store.project_tasks(SLUG)) == 1 and statuses() == {"aa": "running"}


def test_a_secret_job_never_goes_to_an_external_agent(client, env, real_registry):
    pstore.create(SLUG, "Il NAS")
    call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa", "claude"), item("bb", depends_on=["aa"])]},
         tag=flows.tag_of(Label.SECRET, "ha letto una chiave"))
    pstore.update(SLUG, phase="plan")

    res = client.post(f"/v1/projects/{SLUG}/approve")

    assert res.status_code == 200
    wait_item("aa", "failed")
    assert item_row("aa")["reason"] == "Contiene un segreto: non può andare a executor:claude."
    assert env.runner.calls_to("POST", "/jobs") == [] and store.project_tasks(SLUG) == []
    assert statuses()["bb"] == "planned" and phase() == "running"
    assert _until(lambda: any("non è riuscito" in t for t in thread_texts()))


def test_a_private_plan_is_confirmed_by_the_approval_and_goes_to_the_external_agent(client, env, real_registry):
    pstore.create(SLUG, "Il NAS")
    call(real_registry, "project_set_plan", {"slug": SLUG, "items": [item("aa", "claude", request="Scrivi a mario.rossi@example.com")]},
         tag=flows.tag_of(Label.PRIVATE, "ha letto la posta"))
    pstore.update(SLUG, phase="plan")

    client.post(f"/v1/projects/{SLUG}/approve")

    task = item_task("aa")
    wait_job(env.runner)
    assert task["executor"] == "claude" and task["repo"] == REPO and task["project"] == SLUG
    assert task["project_item"] == item_row("aa")["id"] and task["tag"]["label"] == "private"
    assert events(task["task_id"], "exit_confirmed") == [{"label": "private", "destination": "executor:claude"}]
    [(_, _, body)] = env.runner.calls_to("POST", "/jobs")
    assert body["cli"] == "claude" and body["repo"] == REPO and body["brief"].startswith("Scrivi a mario.rossi@example.com")


def test_an_external_job_at_the_daily_limit_fails_only_that_job(client, env):
    set_fields(max_jobs_per_day_per_cli=1)
    store.create("t-altro", "già fatto oggi", "act", {}, None, None, executor="claude", repo=REPO)
    env.gate(text_of("cc"))
    start_project(client, [item("aa", "claude"), item("bb", depends_on=["aa"]), item("cc"),
                           item("dd", "grok")])

    wait_item("aa", "failed")

    assert "Già 1 lavori affidati a Claude Code oggi" in item_row("aa")["reason"]
    assert env.entered[text_of("cc")].wait(5)
    assert statuses()["cc"] == "running" and item_row("dd")["task_id"] and statuses()["bb"] == "planned"
    assert phase() == "running"
    assert _until(lambda: any("Il lavoro Lavoro aa non è riuscito: Già 1 lavori" in t for t in thread_texts()))
    assert [t["executor"] for t in store.project_tasks(SLUG) if t["executor"]] == ["grok"]


def test_an_external_job_runs_and_the_plan_goes_on_when_the_runner_finishes_it(client, env):
    gate_c = env.gate(text_of("cc"))
    start_project(client, [item("aa", mode="ask"), item("bb", "claude", depends_on=["aa"]), item("cc", depends_on=["bb"])])

    wait_item("aa", "done")
    task = item_task("bb")
    wait_job(env.runner)
    assert task["status"] in ("submitted", "working") and statuses()["cc"] == "planned"
    brief = env.runner.calls_to("POST", "/jobs")[0][2]["brief"]
    assert brief.startswith("Fai bb.\n\n") and "\n\nRepository:" in brief
    env.runner.complete(job_of(env, task)["job_id"])

    wait_item("bb", "done")
    assert env.entered[text_of("cc")].wait(5) and statuses()["cc"] == "running"
    gate_c.set()
    wait_phase("verify")
    assert _until(lambda: f"tasks/{task['task_id']}/report.md" in env.runner.files(SLUG))


def test_the_report_of_an_external_job_is_in_the_project_before_the_next_job_starts(client, env, monkeypatch):
    order = []
    write, route = service.write_task_file, env.runner._route

    def slow_report(slug, path, content, *args):
        if path.endswith("/report.md"):
            order.append("report scritto: inizio")
            time.sleep(0.3)  # il runner è lento a salvare il rapporto: il lavoro dopo non deve partire prima
        result = write(slug, path, content, *args)
        if path.endswith("/report.md"):
            order.append("report scritto: fine")
        return result

    def watch_jobs(method, path, body):
        if (method, path) == ("POST", "/jobs"):
            order.append("job inviato")
        return route(method, path, body)

    monkeypatch.setattr(service, "write_task_file", slow_report)
    monkeypatch.setattr(env.runner, "_route", watch_jobs)
    start_project(client, [item("aa", "claude"), item("bb", "grok", depends_on=["aa"])])
    first = item_task("aa")
    assert _until(lambda: order == ["job inviato"])
    env.runner.complete(job_of(env, first)["job_id"])

    wait_item("bb", "running")
    assert _until(lambda: order.count("job inviato") == 2)

    assert order == ["job inviato", "report scritto: inizio", "report scritto: fine", "job inviato"]


def test_a_failed_or_canceled_external_job_updates_its_item(client, env):
    start_project(client, [item("aa", "claude", title="La modifica"), item("bb", "grok")])
    task_a, task_b = item_task("aa"), item_task("bb")
    wait_job(env.runner, 2)
    env.runner.complete(job_of(env, task_a)["job_id"], status="failed", reason="la CLI è andata in errore",
                        changed=(), tests=None)
    assert client.post(f"/v1/tasks/{task_b['task_id']}/cancel").status_code == 200
    env.runner.complete(job_of(env, task_b)["job_id"], status="canceled", reason="annullato", tests=None)

    wait_item("aa", "failed")
    wait_item("bb", "canceled")

    assert item_row("aa")["reason"] == "la CLI è andata in errore"
    assert _until(lambda: "Il lavoro La modifica non è riuscito: la CLI è andata in errore. "
                          "Riprovalo o saltalo dalla pagina del progetto." in thread_texts())
    assert sum("non è riuscito" in t for t in thread_texts()) == 1


def test_reverting_a_finished_task_does_not_change_the_job(client, env, real_registry):
    start_project(client, [item("aa", "claude")])
    task = item_task("aa")
    wait_job(env.runner)
    env.runner.complete(job_of(env, task)["job_id"])
    wait_item("aa", "done")

    res = client.post(f"/v1/tasks/{task['task_id']}/revert")

    assert res.status_code == 202
    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task["task_id"])))
    assert statuses() == {"aa": "done"} and phase() == "verify"


def test_the_messages_of_the_run_go_to_the_project_thread_created_if_missing(client, env):
    pstore.create(SLUG, "Il NAS")
    assert thread_of() is None
    env.behaviours[text_of("aa")] = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))

    start_project(client, [item("aa")])
    wait_item("aa", "failed")

    assert thread_of() is not None
    assert thread_store.get_thread_title(thread_of()) == "Progetto: Il NAS"
    # Il messaggio del piano e quello del task arrivano da due fili: l'ordine tra loro non conta
    assert _until(lambda: any("non è riuscito" in text for text in thread_texts()))
    assert thread_texts()[0].startswith("Questa è la conversazione del progetto")
    assert client.post(f"/v1/projects/{SLUG}/thread").json()["thread_id"] == thread_of()


# --- Il riavvio (punto 4) ----------------------------------------------------------------------------

def test_recover_closes_the_jobs_whose_task_ended_and_goes_on(client, env):
    pstore.create(SLUG, "Il NAS")
    pstore.update(SLUG, phase="plan")
    put_plan(client, [item("aa"), item("bb", depends_on=["aa"])])
    pstore.update(SLUG, phase="running")
    first = item_row("aa")
    # Il lavoro girava, il task è finito mentre il servizio era spento: l'avviso non è arrivato
    task = store.create(thread_of() or execution.ensure_thread(SLUG), "r", "act", {}, None, None, project=SLUG,
                        project_item=first["id"])
    store.set_status(task["task_id"], "completed")
    pstore.update_item(first["id"], status="running", task_id=task["task_id"])

    manager_module.get_manager().recover()

    wait_item("aa", "done")
    wait_item("bb", "done")
    wait_phase("verify")


def test_recover_fails_a_job_whose_task_was_interrupted_and_writes_the_message(client, env):
    pstore.create(SLUG, "Il NAS")
    pstore.update(SLUG, phase="plan")
    put_plan(client, [item("aa", title="A metà"), item("bb", depends_on=["aa"]), item("cc")])
    pstore.update(SLUG, phase="running")
    row = item_row("aa")
    task = store.create(execution.ensure_thread(SLUG), "r", "act", {}, None, None, project=SLUG, project_item=row["id"])
    store.set_status(task["task_id"], "working")
    pstore.update_item(row["id"], status="running", task_id=task["task_id"])

    manager_module.get_manager().recover()

    assert store.get(task["task_id"])["status"] == "failed"
    wait_item("aa", "failed")
    assert item_row("aa")["reason"] == manager_module.RESTART_REASON
    assert _until(lambda: f"Il lavoro A metà non è riuscito: {manager_module.RESTART_REASON}. Riprovalo o saltalo dalla "
                          "pagina del progetto." in thread_texts())
    # Gli altri lavori pronti ripartono, i dipendenti del fallito no
    wait_item("cc", "done")
    assert statuses()["bb"] == "planned" and phase() == "running"


def test_recover_restarts_a_running_project_and_resets_a_job_that_never_got_its_task(client, env):
    pstore.create(SLUG, "Il NAS")
    pstore.update(SLUG, phase="plan")
    put_plan(client, [item("aa"), item("bb")])
    pstore.update(SLUG, phase="running")
    pstore.update_item(item_row("aa")["id"], status="running")  # il servizio si è fermato prima di creare il task

    manager_module.get_manager().recover()

    wait_item("aa", "done")
    wait_item("bb", "done")
    wait_phase("verify")
    assert len(store.project_tasks(SLUG)) == 2


def test_recover_leaves_a_project_that_is_not_running_alone(client, env):
    start_project(client, [item("aa")], approve=False)
    for phase_ in ("plan", "approved", "verify"):
        pstore.update(SLUG, phase=phase_)

        manager_module.get_manager().recover()

        assert statuses() == {"aa": "planned"} and store.project_tasks(SLUG) == []


def test_recover_fails_a_job_whose_task_no_longer_exists(client, env):
    start_project(client, [item("aa")], approve=False)
    pstore.update(SLUG, phase="running")
    pstore.update_item(item_row("aa")["id"], status="running", task_id="tsk_sparito")

    execution.recover()

    assert statuses() == {"aa": "failed"} and "non esiste più" in item_row("aa")["reason"]


# --- approve-check (punto 4) -------------------------------------------------------------------------

def test_approve_check_counts_the_exits_and_the_secrets(client, on, proj):
    pstore.replace_items(SLUG, [
        {**item("uno"), "mode": "act", "depends_on": [], "tag": flows.tag_of(Label.PRIVATE, "t").to_dict()},
        {**item("due", "claude"), "mode": None, "depends_on": [], "tag": flows.PUBLIC_TAG.to_dict()},
        {**item("tre", "agy"), "mode": None, "depends_on": [], "tag": flows.tag_of(Label.INTERNAL, "t").to_dict()},
        {**item("quattro", "grok"), "mode": None, "depends_on": [], "tag": flows.tag_of(Label.PRIVATE, "t").to_dict()},
        {**item("cinque", "claude"), "mode": None, "depends_on": [], "tag": flows.tag_of(Label.PRIVATE, "t").to_dict()},
        {**item("sei", "claude"), "mode": None, "depends_on": [], "tag": flows.tag_of(Label.SECRET, "t").to_dict()}])

    res = client.get(f"/v1/projects/{SLUG}/approve-check")

    assert res.status_code == 200
    assert res.json() == {"items": 6, "external": 5, "exits_above_internal": 2, "secrets": 1}


def test_approve_check_of_an_empty_plan_and_of_a_local_one(client, on, proj):
    assert client.get(f"/v1/projects/{SLUG}/approve-check").json() == {
        "items": 0, "external": 0, "exits_above_internal": 0, "secrets": 0}
    put_plan(client, [item("aa"), item("bb")])
    assert client.get(f"/v1/projects/{SLUG}/approve-check").json() == {
        "items": 2, "external": 0, "exits_above_internal": 0, "secrets": 0}


# --- Il cambio di fase non scavalca l'esecuzione (T-1, T-2) --------------------------------------------

def test_the_phase_does_not_change_while_jobs_are_running_and_nothing_else_is_written(client, env):
    env.gate(text_of("aa"))
    start_project(client, [item("aa"), item("bb", depends_on=["aa"])])
    assert env.entered[text_of("aa")].wait(5)

    res = client.patch(f"/v1/projects/{SLUG}", json={"phase": "plan", "title": "Altro nome"})

    assert (res.status_code, err(res)["code"]) == (409, "items_running")
    assert phase() == "running" and pstore.get(SLUG)["title"] == "Il NAS" and statuses() == {"aa": "running", "bb": "planned"}
    # Il tool dell'agente ha la stessa regola
    with pytest.raises(service.ProjectError) as raised:
        service.agent_set_phase(SLUG, "verify")
    assert raised.value.code == "items_running"
    # Prima "Ferma": poi la fase si cambia
    assert client.post(f"/v1/projects/{SLUG}/stop").status_code == 200
    assert client.patch(f"/v1/projects/{SLUG}", json={"phase": "plan"}).json()["phase"] == "plan"
    finish_all(env)


def test_from_running_verify_and_done_come_from_advance_or_after_a_stop(client, env):
    start_project(client, [item("aa", "claude")])
    # Il lavoro è fallito: il progetto resta `running`, senza lavori in corso
    pstore.update_item(item_row("aa")["id"], status="failed", reason="x")
    assert phase() == "running"

    for target in ("verify", "done"):
        res = client.patch(f"/v1/projects/{SLUG}", json={"phase": target})
        assert (res.status_code, err(res)["code"]) == (409, "use_advance"), target
        assert phase() == "running"
    # Tornare indietro, senza lavori in corso, si può; e dopo uno stop (fase `approved`) si può andare a Verifica
    pstore.update(SLUG, phase="running")
    assert client.patch(f"/v1/projects/{SLUG}", json={"phase": "plan"}).status_code == 200
    pstore.update(SLUG, phase="approved")
    assert client.patch(f"/v1/projects/{SLUG}", json={"phase": "verify"}).json()["phase"] == "verify"


def test_advance_still_moves_to_verify_when_all_jobs_are_done(client, env):
    start_project(client, [item("aa")])
    wait_item("aa", "done")
    wait_phase("verify")


def test_set_plan_refuses_while_jobs_are_running(client, env):
    pstore.create(SLUG, "Il NAS")
    pstore.update(SLUG, phase="plan")
    assert put_plan(client, [item("aa")]).status_code == 200
    pstore.update_item(item_row("aa")["id"], status="running")

    res = put_plan(client, [item("nuovo")])

    assert (res.status_code, err(res)["code"]) == (409, "items_running")
    assert keys() == ["aa"] and statuses() == {"aa": "running"}


# --- Il titolo del lavoro è facoltativo (ISS-61) -------------------------------------------------------------

def test_a_job_without_a_title_gets_the_start_of_its_request(client, on, proj):
    long_request = "Controlla lo stato dei dischi del NAS e scrivi un riepilogo con gli errori SMART trovati negli ultimi giorni."
    res = put_plan(client, [{"key": "aa", "request": long_request, "executor": "local"},
                            {"key": "bb", "title": None, "request": "  Fai\n  il backup  ", "executor": "local"},
                            item("cc", title="Titolo mio")])

    assert res.status_code == 200
    titles = {i["key"]: i["title"] for i in res.json()["items"]}
    assert titles["bb"] == "Fai il backup" and titles["cc"] == "Titolo mio"
    assert titles["aa"] == "Controlla lo stato dei dischi del NAS e scrivi un riepilogo…" and len(titles["aa"]) <= plan.DERIVED_TITLE + 1
    # Un titolo dato ma vuoto resta un errore: la richiesta ha ancora bisogno di un testo
    assert put_plan(client, [item("dd", title="  ")]).status_code == 422
    assert put_plan(client, [{"key": "ee", "executor": "local"}]).status_code == 422


def test_the_set_plan_tool_does_not_require_a_title():
    from app.registry.projects_tool import ProjectsRegistry
    schema = next(t for t in ProjectsRegistry().get_tools() if t["name"] == "project_set_plan")
    assert "title" not in schema["parameters"]["properties"]["items"]["items"]["required"]
