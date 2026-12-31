# ruff: noqa: F401, F811
# Le fixture dei task esterni si importano per nome: pytest le trova nel modulo
"""T4a: i progetti (docs/tasks/T4A_CONTRACT.md, punti 2-6).

Il runner è finto (`ProjectsRunner`: il `FakeRunner` dei task esterni più le route `/projects`, con i file in memoria, e un
`httpx.MockTransport`): nessuna rete e nessun git. I task girano nel `TaskManager` vero; nessuna chiamata a un modello."""
import hashlib
import re
import sqlite3
import uuid

import httpx
import pytest
from test_tasks_external import (
    OTHER_REPO,
    REPO,
    TOKEN,
    FakeRunner,
    _clean_settings,
    _until,
    call_tool,
    client,
    detail,
    events,
    fake,
    final_message,
    mgr,
    on,
    post,
    real_registry,
    run_task,
    set_fields,
    wait_status,
)

from app.agent import tool_catalog
from app.agent.mode_policy import get_mode_policy
from app.api.main import api
from app.core.config import settings
from app.executors import client as runner_client
from app.projects import card as cards
from app.projects import names, service
from app.projects import store as pstore
from app.registry.projects_tool import ProjectsReadRegistry, ProjectsRegistry
from app.security import flows, policy
from app.security.flows import Label
from app.tasks import gate, store
from app.tasks import manager as manager_module

PROJECTS_REPO = "progetti/agent-projects"
SECRET_TEXT = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
PRIVATE_TEXT = "Scrivi a mario.rossi@example.com per il preventivo."
COMMIT = "abc1234"


def etag_of(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


class ProjectsRunner(FakeRunner):
    """Il runner con il repository dei progetti: `projects` è slug -> {"title", "files": {percorso: contenuto}}."""

    def __init__(self):
        super().__init__()
        self.projects_repo = PROJECTS_REPO
        self.projects = {}
        self.writes = []  # (slug, path, corpo della PUT)
        self.pushed = True
        self.commits = 0
        self.fail_commit = False  # il runner risponde 500 commit_failed alle scritture
        self.remote = {}  # (slug, percorso) -> contenuto scritto da un'altra macchina: si vede solo chiedendo `fresh`

    def add(self, slug, title="Un progetto", **files):
        self.projects[slug] = {"title": title, "files": {"README.md": f"# {title}\n\nObiettivo.\n", "brief.md": "# Brief\n",
                                                         "plan.md": "# Piano\n", **files}}

    def handler(self, request):
        if request.url.params.get("fresh") == "true":
            for (slug, path), content in self.remote.items():
                self.projects[slug]["files"][path] = content
            self.remote.clear()
        return super().handler(request)

    def _route(self, method, path, body):
        if (method, path) == ("GET", "/info"):
            res = super()._route(method, path, body)
            import json as _json
            data = _json.loads(res.content)
            data["projects_repo"] = self.projects_repo
            return httpx.Response(200, json=data)
        if path.startswith("/projects"):
            if not self.projects_repo:
                return self._error(404, "projects_disabled")
            return self._projects(method, path, body)
        return super()._route(method, path, body)

    def _commit(self):
        self.commits += 1
        return f"{COMMIT}{self.commits}"

    def _projects(self, method, path, body):
        if (method, path) == ("GET", "/projects"):
            return httpx.Response(200, json={"repo": self.projects_repo, "projects": [
                {"slug": s, "title": p["title"], "updated_at": "2026-12-01T10:00:00+00:00", "files": len(p["files"])}
                for s, p in self.projects.items()]})
        if method in ("POST", "PUT") and self.fail_commit:
            return self._error(500, "commit_failed")
        if (method, path) == ("POST", "/projects"):
            if body["slug"] in self.projects:
                return self._error(409, "project_exists")
            self.add(body["slug"], body["title"])
            self.projects[body["slug"]]["files"]["README.md"] = f"# {body['title']}\n\n{body['goal']}\n"
            return httpx.Response(201, json={"slug": body["slug"], "commit": self._commit(), "pushed": self.pushed,
                                             "push_error": None})
        removed = re.fullmatch(r"/projects/([^/]+)", path)
        if removed and method == "DELETE":
            if self.fail_commit:
                return self._error(500, "commit_failed")
            if self.projects.pop(removed.group(1), None) is None:
                return self._error(404, "project_not_found")
            return httpx.Response(200, json={"slug": removed.group(1), "commit": self._commit(), "pushed": self.pushed,
                                             "push_error": None if self.pushed else "rete assente"})
        match = re.fullmatch(r"/projects/([^/]+)/files(?:/(.+))?", path)
        project = self.projects.get(match.group(1)) if match else None
        if project is None:
            return self._error(404, "project_not_found")
        rel = match.group(2)
        if rel is None:
            files = [{"path": p, "size": len(c), "etag": etag_of(c)} for p, c in sorted(project["files"].items())]
            return httpx.Response(200, json={"slug": match.group(1), "files": files})
        if method == "GET":
            if rel not in project["files"]:
                return self._error(404, "file_not_found")
            content = project["files"][rel]
            return httpx.Response(200, json={"path": rel, "content": content, "size": len(content), "etag": etag_of(content)})
        if method == "PUT":
            self.writes.append((match.group(1), rel, body))
            current = project["files"].get(rel)
            if "etag" in body and (current is None if body["etag"] else current is not None) or \
                    ("etag" in body and body["etag"] and current is not None and etag_of(current) != body["etag"]):
                return httpx.Response(409, json={"detail": {"code": "conflict", "message": "Il file è cambiato.",
                                                            "etag": etag_of(current) if current is not None else None}})
            if current == body["content"]:
                return httpx.Response(200, json={"path": rel, "etag": etag_of(current), "commit": None, "created": False,
                                                 "pushed": True, "push_error": None})
            project["files"][rel] = body["content"]
            return httpx.Response(200, json={"path": rel, "etag": etag_of(body["content"]), "commit": self._commit(),
                                             "created": current is None, "pushed": self.pushed,
                                             "push_error": None if self.pushed else "rete assente"})
        return self._error(405, "method_not_allowed")

    def files(self, slug):
        return self.projects[slug]["files"]

    def project_calls(self, method=None):
        return [c for c in self.calls if c[1].startswith("/projects") and (method is None or c[0] == method)]


@pytest.fixture(autouse=True)
def _clean_projects():
    def wipe():
        try:
            with sqlite3.connect(settings.tasks_db_path) as conn:
                conn.execute("DELETE FROM project_events")
                conn.execute("DELETE FROM project_items")
                conn.execute("DELETE FROM projects")
                conn.execute("DELETE FROM task_events WHERE task_id IN (SELECT task_id FROM tasks WHERE project IS NOT NULL)")
                conn.execute("DELETE FROM tasks WHERE project IS NOT NULL")
        except sqlite3.OperationalError:
            pass

    wipe()
    yield
    wipe()


@pytest.fixture
def fake(monkeypatch):  # noqa: F811 - il runner di questo file ha anche i progetti
    runner = ProjectsRunner()
    monkeypatch.setattr(runner_client, "TRANSPORT", httpx.MockTransport(runner.handler))
    return runner


@pytest.fixture
def on(monkeypatch, fake):  # noqa: F811
    for attr, value in (("executors_enabled", True), ("executors_runner_url", "http://runner.test:8765"),
                        ("executors_runner_token", TOKEN)):
        monkeypatch.setattr(settings, attr, value)
        settings.__pydantic_fields_set__.add(attr)
    return fake


def new_project(client, **over):
    body = {"title": "Ricerca sul NAS", "goal": "Scegliere un NAS entro gennaio."}
    res = client.post("/v1/projects", json={**body, **over})
    assert res.status_code == 201, res.text
    return res.json()


def err(res):
    return res.json()["detail"]


# --- I dati (punto 2) --------------------------------------------------------------------------------

def test_the_phases_and_their_italian_labels():
    assert names.PHASES == ("draft", "research", "context", "plan", "approved", "running", "verify", "done")
    assert [names.PHASE_LABELS[p] for p in names.PHASES] == [
        "Bozza", "Ricerca", "Contesto", "Piano", "Approvato", "In esecuzione", "Verifica", "Fatto"]
    assert names.AGENT_PHASES == ("draft", "research", "context", "plan", "verify")


def test_an_old_database_gets_the_project_column_and_the_tables(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with sqlite3.connect(settings.tasks_db_path) as conn:
        conn.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, origin_channel TEXT, "
                     "origin_chat TEXT, request TEXT NOT NULL, mode TEXT NOT NULL, options_json TEXT NOT NULL, "
                     "provider TEXT, status TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0, "
                     "status_reason TEXT, tag_json TEXT, result_message_id TEXT, created_at TEXT NOT NULL, "
                     "started_at TEXT, finished_at TEXT, reverted_at TEXT, executor TEXT, repo TEXT, job_id TEXT)")
        conn.execute("INSERT INTO tasks (task_id, thread_id, request, mode, options_json, status, created_at) "
                     "VALUES ('tsk_old', 't', 'r', 'act', '{}', 'completed', '2026-11-01T10:00:00+00:00')")

    store.init_db()
    store.init_db()
    pstore.init_db()
    pstore.init_db()  # idempotente

    assert store.get("tsk_old")["project"] is None
    assert store.summary(store.get("tsk_old"))["project"] is None
    new = store.create("t", "r", "act", {}, None, None, executor="grok", repo=REPO, project="un-progetto")
    assert store.summary(store.get(new["task_id"]))["project"] == "un-progetto"
    assert pstore.create("un-progetto", "Titolo")["phase"] == "draft"
    assert pstore.create("un-progetto", "Altro") is None  # lo slug è unico
    pstore.add_event("un-progetto", "created", {"title": "Titolo"})
    assert [e["type"] for e in pstore.events("un-progetto")] == ["created"]


def test_the_event_list_keeps_the_last_fifty_in_order():
    pstore.create("tanti", "Tanti")
    for i in range(60):
        pstore.add_event("tanti", "file", {"path": f"f{i}.md"})

    shown = pstore.events("tanti")

    assert len(shown) == 50 and shown[0]["data"]["path"] == "f10.md" and shown[-1]["data"]["path"] == "f59.md"


# --- La destinazione (punto 3) -----------------------------------------------------------------------

def test_the_flow_rules_of_the_projects_destination():
    dest = flows.projects_destination()

    assert (dest.id, dest.kind, dest.clearance) == ("projects:files", "projects", Label.INTERNAL)
    assert flows.PROJECTS_CLEARANCE == Label.INTERNAL
    assert flows.can_flow(flows.tag_of(Label.INTERNAL, "t"), dest).allowed
    assert not flows.can_flow(flows.tag_of(Label.PRIVATE, "t"), dest).allowed
    assert not flows.can_flow(flows.tag_of(Label.SECRET, "t"), dest).allowed
    for tool in ("project_write_file", "project_create"):
        assert flows.destination_for_tool(tool, {"slug": "x"}) == dest
    for tool in ("project_list", "project_read", "project_set_phase", "project_restore_file"):
        assert flows.destination_for_tool(tool, {"slug": "x"}) is None


def test_what_a_project_read_returns_is_internal_and_untrusted():
    for tool in ("project_list", "project_read"):
        tag = flows.result_tag(tool, {"slug": "x"}, {})
        assert tag.label == Label.INTERNAL and tag.untrusted
    assert flows.result_tag("project_set_phase", {}, {}).label == Label.PUBLIC
    assert flows.result_tag("project_restore_file", {}, {}).label == Label.INTERNAL


# --- La lista (punto 4) ------------------------------------------------------------------------------

def test_the_list_without_the_section_ready_has_the_rows_and_makes_no_call(client, fake):
    pstore.create("vecchio", "Un progetto già nel database")

    res = client.get("/v1/projects")

    assert res.status_code == 200
    body = res.json()
    assert body["available"] is False and "Impostazioni" in body["reason"] and body["repo"] is None
    assert [p["slug"] for p in body["projects"]] == ["vecchio"]
    assert fake.calls == []


def test_the_list_says_when_the_runner_is_down_or_has_no_projects_repo(client, on):
    pstore.create("vecchio", "Vecchio")
    on.down = True
    down = client.get("/v1/projects").json()
    assert down["available"] is False and down["reason"] and [p["slug"] for p in down["projects"]] == ["vecchio"]
    assert down["repo"] is None
    on.down = False
    on.projects_repo = None
    off = client.get("/v1/projects").json()
    assert off["available"] is False and "repository dei progetti" in off["reason"] and off["repo"] is None
    assert [p["slug"] for p in off["projects"]] == ["vecchio"]
    assert on.project_calls() == []  # lo dice /info: non si chiede l'elenco a un runner senza repository


def test_a_runner_folder_unknown_to_the_database_is_imported_as_a_draft(client, on):
    on.add("dal-runner", "Titolo del runner")
    pstore.create("gia-noto", "Titolo mio")
    on.add("gia-noto", "Titolo del runner per il noto")

    body = client.get("/v1/projects").json()

    assert body["available"] is True and body["reason"] is None and body["repo"] == PROJECTS_REPO
    by_slug = {p["slug"]: p for p in body["projects"]}
    assert set(by_slug) == {"dal-runner", "gia-noto"}
    assert by_slug["dal-runner"]["title"] == "Titolo del runner" and by_slug["dal-runner"]["phase"] == "draft"
    assert by_slug["gia-noto"]["title"] == "Titolo mio"  # il database vince
    assert by_slug["dal-runner"]["tasks"] == {"total": 0, "active": 0}
    assert set(by_slug["dal-runner"]) == {"slug", "title", "phase", "code_repo", "code_branch", "created_at", "updated_at",
                                          "tasks", "thread_id", "items"}
    assert [e["type"] for e in pstore.events("dal-runner")] == ["created"]
    # Una seconda lettura non importa di nuovo
    client.get("/v1/projects")
    assert len(pstore.events("dal-runner")) == 1


def test_a_runner_folder_with_a_bad_slug_is_not_imported(client, on):
    on.projects["Non Valido"] = {"title": "x", "files": {}}

    assert client.get("/v1/projects").json()["projects"] == []


def test_the_task_counts_of_a_project_are_total_and_active(client, on):
    pstore.create("conti", "Conti")
    for status in ("submitted", "working", "completed", "failed"):
        task = store.create("t-conti", "r", "act", {}, None, None, executor="claude", repo=REPO, project="conti")
        store.set_status(task["task_id"], status)
    other = store.create("t-conti", "altro", "act", {}, None, None)  # senza progetto: non conta
    store.set_status(other["task_id"], "completed")  # e non resta in coda per lo scheduler degli altri test

    [project] = client.get("/v1/projects").json()["projects"]

    assert project["tasks"] == {"total": 4, "active": 2}


# --- Creare (punti 3 e 4) ----------------------------------------------------------------------------

def test_a_project_is_created_with_a_slug_from_the_title(client, on):
    summary = new_project(client, title="Ricerca sul NAS: più veloce!  ")

    assert summary["slug"] == "ricerca-sul-nas-piu-veloce"
    assert summary["title"] == "Ricerca sul NAS: più veloce!" and summary["phase"] == "draft"
    assert summary["code_repo"] is None and summary["tasks"] == {"total": 0, "active": 0}
    [(_, _, body)] = on.project_calls("POST")
    assert body == {"slug": "ricerca-sul-nas-piu-veloce", "title": "Ricerca sul NAS: più veloce!",
                    "goal": "Scegliere un NAS entro gennaio."}
    assert [e["type"] for e in pstore.events(summary["slug"])] == ["created"]
    assert pstore.get(summary["slug"]) is not None


def test_a_given_slug_is_used_and_validated_and_the_derived_one_is_cut(client, on):
    assert new_project(client, slug="mio-slug")["slug"] == "mio-slug"
    long_title = "Un titolo molto lungo che supera di parecchio i quaranta caratteri"
    derived = new_project(client, title=long_title)["slug"]
    assert derived == "un-titolo-molto-lungo-che-supera-di-pare" and len(derived) <= 40
    for bad in ("Maiuscole", "-trattino", "a", "con spazio", "x" * 64, "../etc"):
        res = client.post("/v1/projects", json={"title": "T", "goal": "", "slug": bad})
        assert (res.status_code, err(res)["code"]) == (422, "bad_slug"), bad
    res = client.post("/v1/projects", json={"title": "!!!", "goal": ""})  # niente da cui ricavare uno slug
    assert (res.status_code, err(res)["code"]) == (422, "bad_slug")


def test_the_title_and_goal_are_validated(client, on):
    assert client.post("/v1/projects", json={"title": "", "goal": "x"}).status_code == 422
    assert client.post("/v1/projects", json={"title": "t" * 201, "goal": "x"}).status_code == 422
    assert client.post("/v1/projects", json={"title": "ok", "goal": "g" * 20001}).status_code == 422
    assert client.post("/v1/projects", json={"title": "ok", "goal": ""}).status_code == 201


def test_an_existing_project_is_409(client, on):
    new_project(client, slug="doppio")
    res = client.post("/v1/projects", json={"title": "Altro", "goal": "", "slug": "doppio"})
    assert (res.status_code, err(res)["code"]) == (409, "project_exists")
    # Una cartella che il database non conosce: lo dice il runner
    on.add("solo-runner")
    res = client.post("/v1/projects", json={"title": "Altro", "goal": "", "slug": "solo-runner"})
    assert (res.status_code, err(res)["code"]) == (409, "project_exists")
    assert pstore.get("solo-runner") is None


def test_a_linked_code_repo_must_be_one_of_the_runners(client, on):
    summary = new_project(client, code_repo=OTHER_REPO, code_branch="main")

    assert (summary["code_repo"], summary["code_branch"]) == (OTHER_REPO, "main")
    assert [e["type"] for e in pstore.events(summary["slug"])] == ["created", "linked"]
    assert pstore.events(summary["slug"])[1]["data"] == {"code_repo": OTHER_REPO, "code_branch": "main"}
    res = client.post("/v1/projects", json={"title": "Altro", "goal": "", "code_repo": "progetti/inesistente"})
    assert (res.status_code, err(res)["code"]) == (422, "unknown_repo")
    assert len(on.project_calls("POST")) == 1  # il runner non ha creato niente


def test_creation_needs_the_section_and_the_runner(client, on):
    on.down = True
    res = client.post("/v1/projects", json={"title": "Giù", "goal": ""})
    assert (res.status_code, err(res)["code"]) == (502, "runner_unreachable")
    on.down = False
    on.projects_repo = None
    res = client.post("/v1/projects", json={"title": "Senza", "goal": ""})
    assert (res.status_code, err(res)["code"]) == (409, "projects_unavailable")
    set_fields(enabled=False)
    res = client.post("/v1/projects", json={"title": "Spento", "goal": ""})
    assert (res.status_code, err(res)["code"]) == (409, "projects_unavailable")
    assert store.get("x") is None and pstore.list_all() == []


def test_a_secret_in_a_new_project_never_leaves(client, on):
    for allow in (False, True):
        res = client.post("/v1/projects", json={"title": "Chiavi", "goal": f"Usa {SECRET_TEXT}", "allow_exit": allow})
        assert res.status_code == 409
        body = err(res)
        assert body["code"] == "flow_denied" and body["can_override"] is False and body["label"] == "secret"
        assert body["destination"] == "projects:files" and body["message"]
    assert on.project_calls("POST") == [] and pstore.list_all() == []


def test_a_private_goal_needs_the_confirmation_and_records_it(client, on):
    res = client.post("/v1/projects", json={"title": "Preventivo", "goal": PRIVATE_TEXT})

    assert res.status_code == 409
    body = err(res)
    assert body["code"] == "flow_denied" and body["can_override"] is True and body["label"] == "private"
    assert on.project_calls("POST") == [] and pstore.list_all() == []
    ok = client.post("/v1/projects", json={"title": "Preventivo", "goal": PRIVATE_TEXT, "allow_exit": True})
    assert ok.status_code == 201
    assert [e["type"] for e in pstore.events("preventivo")] == ["created", "exit_confirmed"]
    assert pstore.events("preventivo")[1]["data"] == {"label": "private", "destination": "projects:files"}


# --- Il progetto (punto 4) ---------------------------------------------------------------------------

def test_the_project_has_files_tasks_and_events(client, on, mgr):
    summary = new_project(client)
    slug = summary["slug"]
    task = client.post("/v1/tasks/external", json={"cli": "claude", "repo": REPO, "request": "Fai x", "project": slug}).json()

    res = client.get(f"/v1/projects/{slug}")

    assert res.status_code == 200
    body = res.json()
    assert body["slug"] == slug and body["phase"] == "draft" and body["files_error"] is None
    assert [f["path"] for f in body["files"]][:3] == ["README.md", "brief.md", "plan.md"]  # poi i file del task
    assert set(body["files"][0]) == {"path", "size", "etag"}
    assert [t["task_id"] for t in body["tasks"]] == [task["task_id"]] and body["tasks"][0]["project"] == slug
    assert body["events"][0]["type"] == "created"


def test_the_project_without_the_runner_has_the_rows_and_no_files(client, on):
    slug = new_project(client)["slug"]
    on.down = True

    body = client.get(f"/v1/projects/{slug}").json()

    assert body["files"] is None and body["files_error"] and body["title"] == "Ricerca sul NAS"
    assert body["events"][0]["type"] == "created"


def test_an_unknown_project_is_404_and_a_runner_folder_is_imported_on_demand(client, on):
    res = client.get("/v1/projects/non-c-e")
    assert (res.status_code, err(res)["code"]) == (404, "project_not_found")
    on.add("appena-nata", "Appena nata")

    body = client.get("/v1/projects/appena-nata").json()

    assert body["title"] == "Appena nata" and body["phase"] == "draft"


# --- Le fasi (punto 2 e 4) ---------------------------------------------------------------------------

def test_the_user_can_move_the_phase_anywhere_but_approved(client, on):
    slug = new_project(client)["slug"]
    for phase in ("plan", "done", "draft", "verify", "research"):
        res = client.patch(f"/v1/projects/{slug}", json={"phase": phase})
        assert res.status_code == 200 and res.json()["phase"] == phase
    res = client.patch(f"/v1/projects/{slug}", json={"phase": "approved"})
    assert (res.status_code, err(res)["code"]) == (422, "use_approve")
    res = client.patch(f"/v1/projects/{slug}", json={"phase": "fatto"})
    assert (res.status_code, err(res)["code"]) == (422, "bad_phase")
    assert pstore.get(slug)["phase"] == "research"
    phases = [e["data"] for e in pstore.events(slug) if e["type"] == "phase"]
    assert phases[0] == {"from": "draft", "to": "plan", "by": "user"} and len(phases) == 5
    # La stessa fase non scrive un evento
    client.patch(f"/v1/projects/{slug}", json={"phase": "research"})
    assert len([e for e in pstore.events(slug) if e["type"] == "phase"]) == 5


def test_approve_gives_the_approved_phase_once(client, on):
    slug = new_project(client)["slug"]
    client.patch(f"/v1/projects/{slug}", json={"phase": "plan"})

    res = client.post(f"/v1/projects/{slug}/approve")

    assert res.status_code == 200 and res.json()["phase"] == "approved"
    assert pstore.events(slug)[-1] == {**pstore.events(slug)[-1], "type": "phase",
                                       "data": {"from": "plan", "to": "approved", "by": "user"}}
    again = client.post(f"/v1/projects/{slug}/approve")
    assert (again.status_code, err(again)["code"]) == (409, "already_approved")
    for later in ("running", "verify", "done"):
        pstore.update(slug, phase=later)
        res = client.post(f"/v1/projects/{slug}/approve")
        assert (res.status_code, err(res)["code"]) == (409, "already_approved"), later
    assert client.post("/v1/projects/non-c-e/approve").status_code == 404


def test_approve_works_from_the_first_phase(client, on):
    slug = new_project(client)["slug"]

    assert client.post(f"/v1/projects/{slug}/approve").json()["phase"] == "approved"


def test_the_user_edits_the_title_and_the_linked_repo(client, on):
    slug = new_project(client)["slug"]

    res = client.patch(f"/v1/projects/{slug}", json={"title": "Un titolo nuovo", "code_repo": REPO, "code_branch": "dev"})

    assert res.status_code == 200
    assert (res.json()["title"], res.json()["code_repo"], res.json()["code_branch"]) == ("Un titolo nuovo", REPO, "dev")
    assert pstore.events(slug)[-1]["type"] == "linked"
    bad = client.patch(f"/v1/projects/{slug}", json={"code_repo": "progetti/inesistente"})
    assert (bad.status_code, err(bad)["code"]) == (422, "unknown_repo")
    assert client.patch(f"/v1/projects/{slug}", json={"title": ""}).status_code == 422
    cleared = client.patch(f"/v1/projects/{slug}", json={"code_repo": None}).json()
    assert cleared["code_repo"] is None and cleared["code_branch"] is None
    assert client.patch(f"/v1/projects/{slug}", json={}).json()["title"] == "Un titolo nuovo"
    assert client.patch("/v1/projects/non-c-e", json={"title": "x"}).status_code == 404


# --- I file (punto 4) --------------------------------------------------------------------------------

def test_a_file_is_read_from_the_runner(client, on):
    slug = new_project(client)["slug"]

    res = client.get(f"/v1/projects/{slug}/files/plan.md")

    assert res.status_code == 200
    assert res.json() == {"path": "plan.md", "content": "# Piano\n", "size": 8, "etag": etag_of("# Piano\n")}
    missing = client.get(f"/v1/projects/{slug}/files/nuovo.md")
    assert (missing.status_code, err(missing)["code"]) == (404, "file_not_found")
    assert client.get("/v1/projects/non-c-e/files/plan.md").status_code == 404
    other = new_project(client, slug=slug + "-2")["slug"]
    on.files(other)["note/idee.md"] = "idee"
    assert client.get(f"/v1/projects/{other}/files/note/idee.md").json()["content"] == "idee"


BAD_PATHS = ["../fuori.md", "a/../b.md", ".nascosto.md", "dir/.x.md", "programma.exe", "senza-estensione", "AGENTS.md",
             "sotto/AGENTS.md", "a/b/c/d/e/f/g.md", "spazi nel nome.md", "x" * 101 + ".md", "/assoluto.md", "a//b.md"]


@pytest.mark.parametrize("path", BAD_PATHS)
def test_a_bad_path_is_refused_before_the_runner(client, on, path):
    slug = new_project(client)["slug"]
    on.calls.clear()

    with pytest.raises(service.ProjectError) as read:
        service.read_file(slug, path)
    with pytest.raises(service.ProjectError) as write:
        service.write_file(slug, path, "x")
    assert (read.value.status, read.value.code) == (422, "bad_path") and write.value.code == "bad_path"
    assert on.project_calls() == []
    # Anche il client del runner non mette mai un valore non controllato in un indirizzo
    rc = runner_client.from_settings()
    with pytest.raises(runner_client.RunnerError) as direct:
        rc.project_file(slug, path)
    assert direct.value.code == "bad_path" and on.project_calls() == []
    # Il percorso si controlla prima delle uscite: un contenuto con un segreto in un percorso sbagliato è un percorso sbagliato
    with pytest.raises(service.ProjectError) as first:
        service.write_file(slug, path, SECRET_TEXT)
    assert first.value.code == "bad_path"


@pytest.mark.parametrize("path", ["spazi%20nel%20nome.md", ".nascosto.md", "programma.exe", "AGENTS.md", "a/b/c/d/e/f/g.md"])
def test_a_bad_path_over_http_is_422_and_makes_no_call(client, on, path):
    slug = new_project(client)["slug"]
    on.calls.clear()

    for res in (client.get(f"/v1/projects/{slug}/files/{path}"),
                client.put(f"/v1/projects/{slug}/files/{path}", json={"content": "x"})):
        assert (res.status_code, err(res)["code"]) == (422, "bad_path"), (path, res.text)
    assert on.project_calls() == []


def test_the_agent_tools_refuse_a_bad_path_too(on):
    pstore.create("tool-slug", "Tool")
    on.add("tool-slug")
    registry = ProjectsRegistry()

    res = registry.execute_tool("project_write_file", {"slug": "tool-slug", "path": "../x.md", "content": "x"})

    assert res["code"] == "bad_path" and on.writes == []


def test_a_file_is_written_through_the_runner_with_its_commit(client, on):
    slug = new_project(client)["slug"]
    before = pstore.get(slug)["updated_at"]

    res = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "# Piano\n\n1. Misurare.\n"})

    assert res.status_code == 200
    body = res.json()
    assert body["path"] == "plan.md" and body["commit"] and body["created"] is False
    assert body["pushed"] is True and body["push_error"] is None and body["etag"] == etag_of("# Piano\n\n1. Misurare.\n")
    assert on.files(slug)["plan.md"] == "# Piano\n\n1. Misurare.\n"
    [(_, _, sent)] = [w for w in on.writes]  # `content` e basta: niente etag, il messaggio lo sceglie il runner
    assert sent == {"content": "# Piano\n\n1. Misurare.\n"}
    event = pstore.events(slug)[-1]
    assert event["type"] == "file" and event["data"] == {"path": "plan.md", "commit": body["commit"], "by": "user"}
    assert pstore.get(slug)["updated_at"] >= before


def test_the_etag_goes_to_the_runner_and_a_conflict_passes_through(client, on):
    slug = new_project(client)["slug"]
    current = etag_of("# Piano\n")

    ok = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "A", "etag": current})
    assert ok.status_code == 200 and on.writes[-1][2]["etag"] == current
    stale = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "B", "etag": current})
    assert stale.status_code == 409
    assert err(stale)["code"] == "conflict" and err(stale)["etag"] == etag_of("A") and err(stale)["message"]
    assert on.files(slug)["plan.md"] == "A"
    # "etag": null vuol dire "il file non deve esistere"
    exists = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "C", "etag": None})
    assert (exists.status_code, err(exists)["code"]) == (409, "conflict") and "etag" in on.writes[-1][2]
    assert on.writes[-1][2]["etag"] is None
    created = client.put(f"/v1/projects/{slug}/files/note/nuovo.md", json={"content": "N", "etag": None})
    assert created.status_code == 200 and created.json()["created"] is True


def test_an_unchanged_file_makes_no_commit_and_no_event(client, on):
    slug = new_project(client)["slug"]
    events_before = len(pstore.events(slug))

    res = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "# Piano\n"})

    assert res.status_code == 200 and res.json()["commit"] is None
    assert len(pstore.events(slug)) == events_before


def test_a_failed_push_is_reported_and_the_commit_stays(client, on):
    slug = new_project(client)["slug"]
    on.pushed = False

    res = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": "Nuovo"})

    assert res.status_code == 200
    assert res.json()["pushed"] is False and res.json()["push_error"] == "rete assente" and res.json()["commit"]
    assert pstore.events(slug)[-1]["type"] == "file"


def test_a_runner_error_of_its_own_keeps_its_code(client, on):
    slug = new_project(client)["slug"]
    on.fail_commit = True
    res = client.put(f"/v1/projects/{slug}/files/a.md", json={"content": "x"})
    assert (res.status_code, err(res)["code"]) == (502, "commit_failed")
    res = client.post("/v1/projects", json={"title": "Altro"})
    assert (res.status_code, err(res)["code"]) == (502, "commit_failed")


def test_a_write_to_an_unknown_project_or_with_a_down_runner_fails_cleanly(client, on):
    slug = new_project(client)["slug"]
    assert client.put("/v1/projects/non-c-e/files/a.md", json={"content": "x"}).status_code == 404
    assert client.put(f"/v1/projects/{slug}/files/a.md", json={}).status_code == 422
    on.down = True
    res = client.put(f"/v1/projects/{slug}/files/a.md", json={"content": "x"})
    assert (res.status_code, err(res)["code"]) == (502, "runner_unreachable")
    res = client.get(f"/v1/projects/{slug}/files/plan.md")
    assert (res.status_code, err(res)["code"]) == (502, "runner_unreachable")
    on.down = False
    on.projects_repo = None
    res = client.put(f"/v1/projects/{slug}/files/a.md", json={"content": "x"})
    assert (res.status_code, err(res)["code"]) == (409, "projects_unavailable")


def test_a_runner_error_keeps_its_status_and_code(client, on, monkeypatch):
    slug = new_project(client)["slug"]
    original = on._projects

    def refuse(method, path, body):
        if method == "PUT":
            return httpx.Response(413, json={"detail": {"code": "too_large", "message": "Il file è troppo grande."}})
        return original(method, path, body)

    monkeypatch.setattr(on, "_projects", refuse)

    res = client.put(f"/v1/projects/{slug}/files/grande.md", json={"content": "x"})

    assert (res.status_code, err(res)["code"], err(res)["message"]) == (413, "too_large", "Il file è troppo grande.")


def test_a_secret_in_a_file_never_leaves_even_with_the_confirmation(client, on):
    slug = new_project(client)["slug"]
    for allow in (False, True):
        res = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": f"chiave {SECRET_TEXT}", "allow_exit": allow})
        assert res.status_code == 409
        assert err(res)["code"] == "flow_denied" and err(res)["can_override"] is False and err(res)["label"] == "secret"
    assert on.writes == [] and on.files(slug)["plan.md"] == "# Piano\n"


def test_a_private_file_needs_the_confirmation_and_records_it(client, on):
    slug = new_project(client)["slug"]

    res = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": PRIVATE_TEXT})

    assert res.status_code == 409
    body = err(res)
    assert body["code"] == "flow_denied" and body["can_override"] is True and body["label"] == "private"
    assert body["destination"] == "projects:files"
    assert on.writes == []
    ok = client.put(f"/v1/projects/{slug}/files/plan.md", json={"content": PRIVATE_TEXT, "allow_exit": True})
    assert ok.status_code == 200 and on.files(slug)["plan.md"] == PRIVATE_TEXT
    kinds = [e["type"] for e in pstore.events(slug)]
    assert kinds[-2:] == ["exit_confirmed", "file"]
    assert pstore.events(slug)[-2]["data"] == {"label": "private", "destination": "projects:files", "path": "plan.md"}


def test_every_route_needs_the_api_key(on, monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "chiave-api-di-test")
    anonymous = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(api)

    calls = [("GET", "/v1/projects", None), ("POST", "/v1/projects", {"title": "x", "goal": ""}),
             ("GET", "/v1/projects/x", None), ("PATCH", "/v1/projects/x", {"title": "y"}),
             ("POST", "/v1/projects/x/approve", None), ("GET", "/v1/projects/x/files/a.md", None),
             ("PUT", "/v1/projects/x/files/a.md", {"content": "x"})]
    for method, path, body in calls:
        res = anonymous.request(method, path, json=body)
        assert res.status_code in (401, 403), (method, path, res.status_code)
    assert on.calls == []


# --- I tool (punto 5) --------------------------------------------------------------------------------

TOOLS = ["project_list", "project_read", "project_create", "project_write_file", "project_set_phase", "project_set_plan"]


def test_the_tools_are_in_the_act_and_plan_modes_and_the_read_ones_in_ask(real_registry):
    for mode in ("act", "plan"):
        assert "projects" in get_mode_policy(mode).allowed_registries
        assert [t["name"] for t in real_registry.get_tools_for_mode(["projects"])] == TOOLS
    assert "projects" not in get_mode_policy("ask").allowed_registries
    assert [t["name"] for t in real_registry.get_tools_for_mode(get_mode_policy("ask").allowed_registries)
            if t["name"].startswith("project_")] == ["project_list", "project_read"]
    assert not any(r.startswith("projects") for r in get_mode_policy("chat").allowed_registries)
    # Il tool interno non lo vede nessuno
    for mode in ("act", "plan", "ask"):
        names_ = [t["name"] for t in real_registry.get_tools_for_mode(get_mode_policy(mode).allowed_registries)]
        assert "project_restore_file" not in names_ and "project_restore_plan" not in names_
    assert [t["name"] for t in ProjectsRegistry().internal_tools()] == ["project_restore_file", "project_restore_plan"]
    assert ProjectsReadRegistry().internal_tools() == []


def test_the_read_registry_cannot_run_a_write_tool(on):
    pstore.create("sola-lettura", "Sola lettura")
    on.add("sola-lettura")

    res = ProjectsReadRegistry().execute_tool("project_write_file", {"slug": "sola-lettura", "path": "a.md", "content": "x"})

    assert "error" in res and on.writes == []


def test_the_view_tools_need_no_approval_and_the_others_do():
    for tool in ("project_list", "project_read"):
        assert policy.is_view_tool(tool) and policy.classify_tool(tool) == "safe"
        assert policy.get_tool_metadata(tool)["category"] == "projects.read"
        assert policy.enforce_guardrails(tool, {"slug": "x"}, security_mode="normal") is None
    categories = {"project_create": "projects.write", "project_write_file": "projects.write",
                  "project_set_phase": "projects.phase", "project_restore_file": "projects.write"}
    for tool, category in categories.items():
        assert not policy.is_view_tool(tool) and policy.classify_tool(tool) == "risky"
        assert policy.get_tool_metadata(tool)["category"] == category


def test_the_approval_reason_says_what_is_written_and_where():
    write = policy.enforce_guardrails("project_write_file", {"slug": "nas", "path": "plan.md", "content": "x"},
                                      security_mode="normal")
    assert write["approval_required"] is True
    assert "Scrive `plan.md` nel progetto `nas` (commit e push nel repository dei progetti)" in write["message"]
    create = policy.enforce_guardrails("project_create", {"title": "Il NAS", "goal": "g"}, security_mode="normal")
    assert "Crea il progetto `Il NAS`" in create["message"] and "commit e push" in create["message"]
    phase = policy.enforce_guardrails("project_set_phase", {"slug": "nas", "phase": "plan"}, security_mode="normal")
    assert "Porta il progetto `nas` alla fase `plan`" in phase["message"]


def call(registry, tool, args, tag=None, security="dangerous", registries=("projects",), **kw):
    return registry.execute_tool(tool, args, list(registries), thread_id="t-prog", mode="act", security_mode=security,
                                 tag=tag or flows.PUBLIC_TAG, **kw)


def test_project_list_and_read_give_rows_files_tasks_and_events(on, real_registry):
    on.add("nas", "Il NAS", **{"note/idee.md": "tante idee"})
    listing = call(real_registry, "project_list", {})
    assert listing["available"] is True and [p["slug"] for p in listing["projects"]] == ["nas"]

    state = call(real_registry, "project_read", {"slug": "nas"})
    assert state["title"] == "Il NAS" and state["phase"] == "draft" and state["tasks"] == []
    assert [f["path"] for f in state["files"]] == ["README.md", "brief.md", "note/idee.md", "plan.md"]
    assert state["events"][0]["type"] == "created"

    content = call(real_registry, "project_read", {"slug": "nas", "path": "note/idee.md"})
    assert content["content"] == "tante idee" and content["etag"] == etag_of("tante idee") and content["truncated"] is False
    assert call(real_registry, "project_read", {"slug": "nas", "path": "manca.md"})["code"] == "file_not_found"
    assert call(real_registry, "project_read", {"slug": "non-c-e"})["code"] == "project_not_found"
    assert call(real_registry, "project_read", {})["code"] == "bad_request"
    assert call(real_registry, "project_read", {"slug": "nas", "path": "../x.md"})["code"] == "bad_path"


def test_a_long_file_is_cut_for_the_model(on, real_registry):
    on.add("lungo", **{"grande.md": "x" * 70000})

    res = call(real_registry, "project_read", {"slug": "lungo", "path": "grande.md"})

    assert len(res["content"]) == 60000 and res["truncated"] is True and res["size"] == 70000


def test_project_list_tells_when_the_section_is_off(client, fake, real_registry):
    pstore.create("noto", "Noto")

    res = call(real_registry, "project_list", {})

    assert res["available"] is False and [p["slug"] for p in res["projects"]] == ["noto"] and fake.calls == []


def test_project_create_makes_the_project_like_the_api(on, real_registry):
    res = call(real_registry, "project_create", {"title": "Rifare la rete", "goal": "Un obiettivo", "code_repo": REPO})

    assert res["slug"] == "rifare-la-rete" and res["phase"] == "draft" and res["code_repo"] == REPO
    assert on.files("rifare-la-rete")["README.md"] == "# Rifare la rete\n\nUn obiettivo\n"
    created = pstore.events("rifare-la-rete")[0]
    assert created["type"] == "created" and created["data"]["by"] == "agent"
    assert call(real_registry, "project_create", {"title": "Rifare la rete", "goal": "x"})["code"] == "project_exists"
    assert call(real_registry, "project_create", {"title": "", "goal": "x"})["code"] == "bad_request"
    assert call(real_registry, "project_create", {"title": "Altro progetto", "goal": "x", "code_repo": "no/no"})["code"] == "unknown_repo"


def test_project_write_file_writes_and_records_an_agent_event(on, real_registry):
    on.add("nas", "Il NAS")
    pstore.create("nas", "Il NAS")

    res = call(real_registry, "project_write_file", {"slug": "nas", "path": "plan.md", "content": "# Piano\n\n- uno\n",
                                                     "message": "primo piano"})

    assert res["path"] == "plan.md" and res["commit"] and res["pushed"] is True
    assert on.files("nas")["plan.md"] == "# Piano\n\n- uno\n"
    assert on.writes[-1][2] == {"content": "# Piano\n\n- uno\n", "message": "primo piano"}
    assert pstore.events("nas")[-1]["data"]["by"] == "agent"
    assert call(real_registry, "project_write_file", {"slug": "nas", "path": "plan.md"})["code"] == "bad_request"
    assert call(real_registry, "project_write_file", {"slug": "nas", "path": "AGENTS.md", "content": "x"})["code"] == "bad_path"
    assert call(real_registry, "project_write_file", {"slug": "no", "path": "a.md", "content": "x"})["code"] == "project_not_found"


def test_the_write_tool_asks_for_approval_in_normal_mode_and_blocks_a_secret(on, real_registry):
    pstore.create("nas", "Il NAS")
    on.add("nas")
    args = {"slug": "nas", "path": "plan.md", "content": "x"}

    asked = call(real_registry, "project_write_file", args, security="normal")
    assert asked["approval_required"] is True and on.writes == []
    # Un'etichetta sopra internal chiede la conferma dell'uscita, con il testo che uscirebbe
    private = call(real_registry, "project_write_file", args, tag=flows.tag_of(Label.PRIVATE, "t"))
    assert private["approval_required"] is True and "projects:files" in private["message"]
    assert "plan.md" in private["command_preview"] and on.writes == []
    # Un segreto è bloccato prima del tool; internal passa
    secret = call(real_registry, "project_write_file", args, tag=flows.tag_of(Label.SECRET, "t"))
    assert secret["blocked_by_flow"] is True and "projects:files" in secret["error"] and on.writes == []
    assert "commit" in call(real_registry, "project_write_file", args, tag=flows.tag_of(Label.INTERNAL, "t"))
    # Anche project_create è un'uscita
    created = call(real_registry, "project_create", {"title": "Segreto", "goal": "g"}, tag=flows.tag_of(Label.PRIVATE, "t"))
    assert created["approval_required"] is True and pstore.get("segreto") is None


def test_the_agent_can_set_only_its_phases(on, real_registry):
    pstore.create("nas", "Il NAS")

    for phase in ("research", "context", "plan", "verify", "draft"):
        res = call(real_registry, "project_set_phase", {"slug": "nas", "phase": phase})
        assert res["phase"] == phase
    assert pstore.events("nas")[-1]["data"] == {"from": "verify", "to": "draft", "by": "agent"}
    for phase in ("approved", "running", "done"):
        res = call(real_registry, "project_set_phase", {"slug": "nas", "phase": phase})
        assert res["code"] == "phase_needs_user" and res["error"], phase
        assert pstore.get("nas")["phase"] == "draft"
    assert call(real_registry, "project_set_phase", {"slug": "nas", "phase": "boh"})["code"] == "bad_phase"
    assert call(real_registry, "project_set_phase", {"slug": "no", "phase": "plan"})["code"] == "project_not_found"
    # Un agente che arriva ad `approved` non c'è: serve la Web UI
    assert pstore.get("nas")["phase"] == "draft"


def test_the_agent_cannot_leave_a_phase_the_user_set(on, real_registry):
    pstore.create("nas", "Il NAS")
    service.approve("nas")

    # Può solo portare il progetto nelle sue fasi: da `approved` torna a `plan` (la regola è sull'arrivo, non sulla partenza)
    assert call(real_registry, "project_set_phase", {"slug": "nas", "phase": "approved"})["code"] == "phase_needs_user"
    assert pstore.get("nas")["phase"] == "approved"


# --- Il ritorno indietro (punto 5) -------------------------------------------------------------------

def test_a_written_file_is_reversible_with_the_previous_content(on, real_registry):
    pstore.create("nas", "Il NAS")
    on.add("nas")
    on.files("nas")["plan.md"] = "Piano di prima"

    with tool_catalog.collect_effects() as collector:
        res = call(real_registry, "project_write_file", {"slug": "nas", "path": "plan.md", "content": "Piano nuovo"})

    assert res["commit"] and on.files("nas")["plan.md"] == "Piano nuovo"
    [item] = collector.items
    effect = item["effect"]
    assert effect["reversible"] is True and effect["tool"] == "project_write_file"
    assert effect["inverse"] == {"tool": "project_restore_file",
                                 "args": {"slug": "nas", "path": "plan.md", "content": "Piano di prima"}}
    # L'inversa è un tool interno: gira solo come compensazione
    refused = call(real_registry, effect["inverse"]["tool"], effect["inverse"]["args"])
    assert refused.get("tool_not_found") is True and on.files("nas")["plan.md"] == "Piano nuovo"
    undone = real_registry.execute_tool(effect["inverse"]["tool"], effect["inverse"]["args"], ["projects"],
                                        thread_id="t-prog", mode="revert", security_mode="dangerous", compensation=True)
    assert undone["commit"] and on.files("nas")["plan.md"] == "Piano di prima"
    assert on.writes[-1][2]["message"] == "ripristina plan.md"


def test_a_new_file_or_an_unreadable_before_has_no_inverse(on, real_registry):
    pstore.create("nas", "Il NAS")
    on.add("nas")

    with tool_catalog.collect_effects() as collector:
        call(real_registry, "project_write_file", {"slug": "nas", "path": "nuovo.md", "content": "n"})
    [item] = collector.items
    assert item["effect"]["reversible"] is False and item["effect"]["inverse"] is None
    assert item["effect"]["note"] == tool_catalog.MANUAL_NOTE
    # Un file identico non ha cambiato nulla: nessun effetto
    with tool_catalog.collect_effects() as collector:
        call(real_registry, "project_write_file", {"slug": "nas", "path": "plan.md", "content": "# Piano\n"})
    assert collector.recorded is True and collector.items == []


def test_the_write_tool_declares_a_reversal_and_the_others_do_not():
    assert tool_catalog.get_rollback_info("project_write_file") == {"reversible": True}
    for tool in ("project_create", "project_set_phase", "project_list", "project_read"):
        assert tool_catalog.get_rollback_info(tool) == {"reversible": False}


def test_reverting_a_task_restores_the_file(client, on, mgr, real_registry):
    pstore.create("nas", "Il NAS")
    on.add("nas")
    on.files("nas")["plan.md"] = "Piano di prima"
    task = store.create("t-prog", "Scrivi il piano", "act", {}, None, None)
    store.set_status(task["task_id"], "working")
    token = gate.task_id_var.set(task["task_id"])
    try:
        call(real_registry, "project_write_file", {"slug": "nas", "path": "plan.md", "content": "Piano nuovo"})
    finally:
        gate.task_id_var.reset(token)
    store.set_status(task["task_id"], "completed")
    assert on.files("nas")["plan.md"] == "Piano nuovo"
    summary = store.summary(store.get(task["task_id"]))
    assert summary["effects"] == {"total": 1, "reversible": 1}

    res = client.post(f"/v1/tasks/{task['task_id']}/revert")

    assert res.status_code == 202
    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task["task_id"])))
    assert on.files("nas")["plan.md"] == "Piano di prima"
    assert events(task["task_id"], "revert_done") == [{"undone": 1, "manual": 0}]
    assert manager_module.get_manager() is mgr


# --- I task esterni in un progetto (punto 6) ---------------------------------------------------------

def task_in_project(client, slug, **over):
    return post(client, project=slug, **over)


def test_a_task_names_its_project_and_an_unknown_one_is_422(client, on, mgr):
    slug = new_project(client)["slug"]

    res = task_in_project(client, slug)

    assert res.status_code == 201 and res.json()["project"] == slug
    assert store.get(res.json()["task_id"])["project"] == slug
    bad = task_in_project(client, "non-c-e")
    assert (bad.status_code, err(bad)["code"]) == (422, "unknown_project")
    assert on.calls_to("POST", "/jobs") == [] or len(on.calls_to("POST", "/jobs")) <= 1
    without = post(client, allow_double=True)
    assert without.status_code == 201 and without.json()["project"] is None
    assert [t["task_id"] for t in store.project_tasks(slug)] == [res.json()["task_id"]]


def test_the_brief_of_a_project_task_ends_with_the_project_line(client, on, mgr):
    slug = new_project(client)["slug"]

    task_id, _, _ = run_task(client, on, project=slug, request="Aggiungi un test")

    [(_, _, body)] = on.calls_to("POST", "/jobs")
    footer = (f"Progetto: {slug}. Il contesto è nella cartella {PROJECTS_REPO}/{slug}/ del workspace: leggi README.md, "
              "brief.md e plan.md prima di cominciare.")
    assert body["brief"].startswith("Aggiungi un test\n\n") and "\n\nRepository: " + REPO in body["brief"]
    assert "cosa non hai potuto fare.\n" + footer + "\nChiudi il rapporto con le sezioni `## Stato`" in body["brief"]
    assert body["brief"].endswith("aggiornano la scheda del progetto.")
    assert store.get(task_id)["project"] == slug


def test_a_task_without_a_project_has_the_old_brief_and_writes_nothing(client, on, mgr):
    task_id, _, job = run_task(client, on)
    on.complete(job["job_id"])
    wait_status(task_id, "completed")

    [(_, _, body)] = on.calls_to("POST", "/jobs")
    assert "Progetto:" not in body["brief"] and body["brief"].endswith("cosa non hai potuto fare.")
    assert on.project_calls("PUT") == [] and on.writes == []


def test_the_worker_writes_brief_md_when_the_job_is_created_and_report_md_when_it_ends(client, on, mgr):
    slug = new_project(client)["slug"]

    task_id, thread_id, job = run_task(client, on, project=slug)

    brief_path = f"tasks/{task_id}/brief.md"
    assert _until(lambda: brief_path in on.files(slug))
    assert on.files(slug)[brief_path] == on.calls_to("POST", "/jobs")[0][2]["brief"] + "\n"
    assert f"tasks/{task_id}/report.md" not in on.files(slug)
    on.complete(job["job_id"])
    wait_status(task_id, "completed")
    report_path = f"tasks/{task_id}/report.md"
    assert _until(lambda: report_path in on.files(slug))
    report = on.files(slug)[report_path]
    assert report.startswith(f"# Rapporto del task {task_id}\n\n**Claude Code** ha finito su `{REPO}`")
    assert "Ho cambiato x.py e i test passano." in report
    written = [(w[1], w[2].get("message")) for w in on.writes if w[1].startswith("tasks/")]
    assert written == [(brief_path, f"task {task_id}: brief"), (report_path, f"task {task_id}: report")]
    def events():
        return [e for e in pstore.events(slug) if e["type"] == "file" and e["data"]["path"] != cards.FILE]
    # L'evento si scrive subito dopo il file: vederlo può volere un attimo in più
    assert _until(lambda: [e["data"]["path"] for e in events()] == [brief_path, report_path])
    file_events = events()
    assert all(e["data"]["by"] == "agent" and e["data"]["task_id"] == task_id for e in file_events)


def test_the_report_is_written_when_the_task_fails_or_is_canceled(client, on, mgr):
    slug = new_project(client)["slug"]
    failed_id, _, failed_job = run_task(client, on, project=slug, request="Uno")
    on.complete(failed_job["job_id"], status="failed", reason="la CLI è andata in errore", changed=(), tests=None)
    wait_status(failed_id, "failed")
    canceled_id, _, canceled_job = run_task(client, on, project=slug, request="Due")
    assert client.post(f"/v1/tasks/{canceled_id}/cancel").status_code == 200
    assert _until(lambda: on.calls_to("POST", f"/jobs/{canceled_job['job_id']}/cancel"))
    on.complete(canceled_job["job_id"], status="canceled", reason="annullato", tests=None)
    wait_status(canceled_id, "canceled")

    assert _until(lambda: f"tasks/{failed_id}/report.md" in on.files(slug))
    assert "la CLI è andata in errore" in on.files(slug)[f"tasks/{failed_id}/report.md"]
    assert _until(lambda: f"tasks/{canceled_id}/report.md" in on.files(slug))
    assert "Task annullato." in on.files(slug)[f"tasks/{canceled_id}/report.md"]


def test_a_task_that_never_got_a_job_still_writes_its_report(client, on, mgr, monkeypatch):
    slug = new_project(client)["slug"]
    private = client.post("/v1/tasks/external", json={"cli": "claude", "repo": REPO, "request": "Uno", "project": slug})
    task_id = private.json()["task_id"]
    assert _until(lambda: store.get(task_id)["job_id"])
    # Un'altra: il runner rifiuta il lavoro, il task fallisce prima del job
    on.down = False
    original = on._route

    def refuse(method, path, body):
        if (method, path) == ("POST", "/jobs"):
            return on._error(500, "boom")
        return original(method, path, body)

    monkeypatch.setattr(on, "_route", refuse)
    set_fields(max_parallel_total=3, max_parallel_per_cli=2)
    second = post(client, project=slug, request="Due", allow_double=True).json()["task_id"]

    wait_status(second, "failed")
    assert _until(lambda: f"tasks/{second}/report.md" in on.files(slug))
    assert f"tasks/{second}/brief.md" not in on.files(slug)


def test_a_failed_write_of_the_task_files_does_not_fail_the_task(client, on, mgr, monkeypatch):
    slug = new_project(client)["slug"]
    original = on._projects

    def broken(method, path, body):
        if method == "PUT" and "/files/tasks/" in path:
            return httpx.Response(500, json={"detail": {"code": "boom", "message": "no"}})
        return original(method, path, body)

    monkeypatch.setattr(on, "_projects", broken)

    task_id, _, job = run_task(client, on, project=slug)
    on.complete(job["job_id"])

    wait_status(task_id, "completed")
    assert store.get(task_id)["status_reason"] is None
    assert not any(p.startswith("tasks/") for p in on.files(slug))


def test_a_project_task_fails_clearly_when_the_runner_has_no_projects_repo(client, on, mgr):
    slug = new_project(client)["slug"]
    on.projects_repo = None

    res = task_in_project(client, slug)
    assert res.status_code == 201
    task_id = res.json()["task_id"]

    wait_status(task_id, "failed")
    assert "repository dei progetti" in store.get(task_id)["status_reason"] and on.calls_to("POST", "/jobs") == []


def test_the_tool_start_external_task_takes_a_project(on, mgr, real_registry):
    pstore.create("nas", "Il NAS")
    on.add("nas")
    args = {"cli": "claude", "repo": REPO, "request": "Rifattorizza x.py", "project": "nas"}

    res = call_tool(real_registry, args)

    assert "task_id" in res and store.get(res["task_id"])["project"] == "nas"
    assert _until(lambda: store.get(res["task_id"])["job_id"])
    assert "Progetto: nas. " in on.calls_to("POST", "/jobs")[0][2]["brief"]
    bad = call_tool(real_registry, {**args, "project": "non-c-e"})
    assert bad["code"] == "unknown_project"
    schema = next(t for t in real_registry.get_tools_for_mode(["executors"]))["parameters"]
    assert "project" in schema["properties"] and "project" not in schema["required"]


def test_unknown_runner_error_helpers(on):
    # Il client non mette mai un valore non controllato in un indirizzo
    rc = runner_client.from_settings()
    with pytest.raises(runner_client.RunnerError) as bad_slug:
        rc.project_files("../jobs")
    assert bad_slug.value.code == "bad_slug"
    with pytest.raises(runner_client.RunnerError) as bad_path:
        rc.project_file("ok-slug", "../../jobs/x.md")
    assert bad_path.value.code == "bad_path"
    assert on.calls == []
    assert uuid.uuid4()
