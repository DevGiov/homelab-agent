"""T5a: i task per gli esecutori esterni (docs/tasks/T5A_CONTRACT.md, punti 2-7).

Il runner è finto (`FakeRunner`, un `httpx.MockTransport`): nessuna rete e nessuna CLI vera. I task girano nel
`TaskManager` vero, con un tempo di attesa tra una lettura del job e la successiva ridotto; il registry è quello vero
(un tool MCP non c'è). Nessuna chiamata a un modello."""
import json
import re
import sqlite3
import threading
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.mode_policy import get_mode_policy
from app.agent.stream_session import remove_session
from app.api.main import api
from app.core import runtime_settings
from app.core.config import settings
from app.executors import client as runner_client
from app.executors import clis
from app.memory import thread_store
from app.registry import manager as registry_module
from app.registry.manager import ToolRegistryManager
from app.registry.mcp import MCPRegistry
from app.security import approvals, flows
from app.security.flows import Label
from app.tasks import external, gate, store
from app.tasks import manager as manager_module
from app.tasks.manager import RESTART_REASON, TaskManager

KEY = "chiave-api-di-test"
TOKEN = "token-del-runner-di-prova-0123456789"
URL = "http://runner.test:8765"
REPO = "progetti/agent-projects"
OTHER_REPO = "progetti/altro"
SECRET_TEXT = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
DIFF_STAT = " backend/app/x.py | 4 ++--\n 1 file changed, 2 insertions(+), 2 deletions(-)"


def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def cli_entry(cli_id, name, **flags):
    """Una voce di `clis` in `GET /info` (T7_1_CONTRACT, 2.1)."""
    return {"id": cli_id, "name": name, "commands": False, "resume": False, "local": False, "available": True, **flags}


class FakeRunner:
    """Il runner (runner/agent_runner/api.py) con i job in memoria. Registra ogni chiamata; un job nasce `working` con la
    worktree e la prima invocazione, e lo finisce il test (`complete`)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.down = False
        self.repos = [{"path": REPO, "branch": "main", "kind": "own"}, {"path": OTHER_REPO, "branch": "main", "kind": "own"}]
        self.clis = [cli_entry("claude", "Claude Code", resume=True), cli_entry("agy", "agy (Gemini)"),
                     cli_entry("grok", "Grok")]
        self.branches = []  # i rami wip/ e agent/ di `GET /branches`
        self.branches_error = None  # (status, code)
        self.limits = {"max_parallel_total": 3, "max_parallel_per_cli": 2, "max_jobs_per_day_per_cli": 20,
                       "max_minutes_per_job": 60}
        self.jobs = {}
        self.calls = []
        self.tokens = set()
        self.branch_gone = False
        self.remote = "git@github.com:acme/widgets.git"
        self.base = {}  # da dove parte il job (T5A 1.1): vuoto, come un runner di prima
        self.publish_error = None  # (status, code): il runner rifiuta la pubblicazione
        self.remote_delete_error = None  # il ramo remoto non si elimina (il locale sì)
        self.models = {"models": [], "default": None, "in_use": None}  # `GET /models`
        self.models_error = None  # (status, code)

    # --- il lato del runner ----------------------------------------------------------------------

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            if self.down:
                raise httpx.ConnectError("irraggiungibile", request=request)
            body = json.loads(request.content) if request.content else None
            if request.url.path == "/branches":
                body = {"repo": request.url.params.get("repo")}
            self.calls.append((request.method, request.url.path, body))
            self.tokens.add(request.headers.get("X-Runner-Token"))
            if request.headers.get("X-Runner-Token") != TOKEN:
                return self._error(401, "unauthorized")
            return self._route(request.method, request.url.path, body)

    @staticmethod
    def _error(status, code):
        return httpx.Response(status, json={"detail": {"code": code, "message": f"errore {code}"}})

    def _route(self, method, path, body):
        if (method, path) == ("GET", "/info"):
            today = {c["id"]: sum(1 for j in self.jobs.values() if j["cli"] == c["id"]) for c in self.clis}
            return httpx.Response(200, json={"clis": self.clis, "limits": self.limits, "jobs_today": today})
        if (method, path) == ("GET", "/branches"):
            if self.branches_error:
                return self._error(*self.branches_error)
            return httpx.Response(200, json={"repo": body["repo"], "default": "main", "fetched": True,
                                             "fetch_error": None, "branches": self.branches})
        if (method, path) == ("GET", "/models"):
            return self._error(*self.models_error) if self.models_error else httpx.Response(200, json=self.models)
        if (method, path) == ("GET", "/repos"):
            return httpx.Response(200, json={"repos": self.repos})
        if (method, path) == ("POST", "/jobs"):
            job_id = uuid.uuid4().hex[:12]
            job = {"job_id": job_id, "cli": body["cli"], "repo": body["repo"], "status": "working", "reason": None,
                   "minutes": (body.get("limits") or {}).get("minutes"), "branch": f"agent/{job_id}",
                   "branch_deleted": False, "brief": body["brief"], "result": None, "notes": [], "events": [],
                   "base_ref": body.get("base_ref"), "project": body.get("project"), "offline": body.get("offline", False),
                   "model": body.get("model"), "base_sha": "abc", **self.base}
            self.jobs[job_id] = job
            self._event(job, "worktree", {"path": f"/runs/{job_id}", "branch": job["branch"], "base_sha": "abc", **self.base})
            self._event(job, "invocation", {"number": 1, "kind": "brief", "resume": None, "minutes": 45})
            return httpx.Response(202, json={"job_id": job_id, "status": "submitted"})
        match = re.fullmatch(r"/jobs/([0-9a-f]+)(/notes|/cancel|/branch|/publish)?", path)
        job = self.jobs.get(match.group(1)) if match else None
        if job is None:
            return self._error(404, "not_found")
        tail = match.group(2)
        if (method, tail) == ("GET", None):
            return httpx.Response(200, json=job)
        finished = job["status"] in ("completed", "failed", "canceled")
        if (method, tail) == ("POST", "/notes"):
            if finished:
                return self._error(409, "job_finished")
            job["notes"].append(body["text"])
            self._event(job, "note", {"note_id": len(job["notes"]), "text": body["text"], "mode": "queued"})
            return httpx.Response(202, json={"job_id": job["job_id"], "note_id": len(job["notes"]), "mode": "queued"})
        if (method, tail) == ("POST", "/cancel"):
            if finished:
                return self._error(409, "job_finished")
            job["cancel_requested"] = True
            return httpx.Response(202, json={"job_id": job["job_id"], "status": "working", "cancel_requested": True})
        if (method, tail) == ("DELETE", "/branch"):
            if self.branch_gone or job["branch_deleted"]:
                return self._error(404, "branch_not_found")
            job["branch_deleted"] = True
            published = bool(job.get("published_at"))
            remote_deleted = None if not published else self.remote_delete_error is None
            return httpx.Response(200, json={"job_id": job["job_id"], "branch": job["branch"], "deleted": True,
                                             "remote_deleted": remote_deleted,
                                             "remote_error": self.remote_delete_error if published else None})
        if (method, tail) == ("POST", "/publish"):
            if self.publish_error:
                return self._error(*self.publish_error)
            job["published_at"] = job.get("published_at") or "2026-12-01T11:00:00+00:00"
            link = "https://github.com/acme/widgets/compare/abc...agent/" + job["job_id"] + "?expand=1"
            return httpx.Response(200, json={"job_id": job["job_id"], "branch": job["branch"],
                                             "remote": "https://github.com/acme/widgets.git", "compare_url": link,
                                             "published_at": job["published_at"]})
        return self._error(404, "not_found")

    @staticmethod
    def _event(job, kind, data):
        job["events"].append({"id": len(job["events"]) + 1, "job_id": job["job_id"], "ts": "2026-12-01T10:00:00+00:00",
                              "kind": kind, "data": data})

    # --- il lato del test ------------------------------------------------------------------------

    def job_for(self, task_id):
        """Il job del task (lo cerca per `job_id` salvato nel task)."""
        return self.jobs[store.get(task_id)["job_id"]]

    def complete(self, job_id, report="Ho cambiato x.py e i test passano.", changed=("backend/app/x.py",),
                 diff_stat=DIFF_STAT, tests=(0, False), commit="c0ffee1", seconds=65.4, status="completed",
                 reason=None):
        """Il job finisce: invocazione e test negli eventi, poi lo stato e il risultato."""
        with self.lock:
            job = self.jobs[job_id]
            self._event(job, "invocation_end", {"number": 1, "exit_code": 0, "interrupted_for_note": False,
                                                "timed_out": False, "seconds": seconds - 5})
            result_tests = None
            if tests is not None:
                self._event(job, "tests", {"command": ["make", "test"]})
                self._event(job, "tests_end", {"exit_code": tests[0], "timed_out": tests[1]})
                result_tests = {"command": ["make", "test"], "exit_code": tests[0], "timed_out": tests[1],
                                "output_tail": "..."}
            job["result"] = {"report": report, "session_id": None, "diff_stat": diff_stat, "patch": "",
                             "patch_truncated": False, "changed_paths": list(changed), "tests": result_tests,
                             "commit": commit if changed else None, "seconds": seconds, "invocations": []}
            job["status"], job["reason"] = status, reason
            self._event(job, "status", {"status": status, "reason": reason})

    def new_job(self, cli="claude", repo=REPO, brief="brief"):
        """Un job già sul runner, come se un backend precedente lo avesse inviato."""
        with self.lock:
            created = self._route("POST", "/jobs", {"cli": cli, "repo": repo, "brief": brief})
            self.calls.clear()
            return self.jobs[json.loads(created.content)["job_id"]]

    def calls_to(self, method, path_pattern):
        with self.lock:
            return [(m, p, b) for m, p, b in self.calls if m == method and re.fullmatch(path_pattern, p)]


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch):
    """Nessun valore della UI o del `.env` per gli esecutori, prima e dopo ogni test."""
    runtime_settings.init_db()

    def wipe():
        try:
            with sqlite3.connect(settings.mcp_db_path) as conn:
                conn.execute("DELETE FROM runtime_settings WHERE section = 'executors'")
            # I task esterni dei test precedenti contano nel limite giornaliero e negli scheduler
            with sqlite3.connect(settings.tasks_db_path) as conn:
                conn.execute("DELETE FROM task_events WHERE task_id IN (SELECT task_id FROM tasks WHERE executor IS NOT NULL)")
                conn.execute("DELETE FROM tasks WHERE executor IS NOT NULL")
        except sqlite3.OperationalError:  # un test che usa un database suo (`data_dir` temporanea)
            pass

    wipe()
    monkeypatch.setattr(settings, "api_secret_key", "")
    for attr in ("executors_enabled", "executors_runner_url", "executors_runner_token"):
        monkeypatch.setattr(settings, attr, type(settings).model_fields[attr].default)
        settings.__pydantic_fields_set__.discard(attr)
    yield
    wipe()


@pytest.fixture
def fake(monkeypatch):
    runner = FakeRunner()
    monkeypatch.setattr(runner_client, "TRANSPORT", httpx.MockTransport(runner.handler))
    return runner


@pytest.fixture
def on(monkeypatch, fake):
    """Gli esecutori pronti: acceso, con indirizzo e token (dal `.env`)."""
    for attr, value in (("executors_enabled", True), ("executors_runner_url", URL), ("executors_runner_token", TOKEN)):
        monkeypatch.setattr(settings, attr, value)
        settings.__pydantic_fields_set__.add(attr)
    return fake


def set_fields(**fields):
    runtime_settings.update("executors", {"fields": fields})


@pytest.fixture
def mgr(monkeypatch):
    """Un TaskManager nuovo (anche per le route e i tool) con il giro del follow veloce."""
    manager = TaskManager()
    monkeypatch.setattr(manager_module, "_manager", manager)
    monkeypatch.setattr(external, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(gate, "INTERACTIVE_GRACE_SECONDS", 0.0)
    yield manager
    # Ciò che il test lascia in coda o in corso si annulla (senza aspettare il runner), per non lasciare thread in giro
    monkeypatch.setattr(external, "CANCEL_WAIT_SECONDS", 0.05)
    for task in store.by_status(store.SUBMITTED):
        manager.cancel(task["task_id"])
    for task_id in manager.running():
        try:
            manager.cancel(task_id)
        except Exception:
            pass
    assert _until(lambda: not manager.running()), "un task è rimasto in esecuzione"


@pytest.fixture
def client():
    return TestClient(api)


def post(client, **over):
    body = {"thread_id": None, "cli": "claude", "repo": REPO, "request": "Aggiungi un test per x.py"}
    return client.post("/v1/tasks/external", json={**body, **over})


def detail(res):
    return res.json()["detail"]


def events(task_id, kind=None):
    return [e["data"] for e in store.events(task_id) if kind is None or e["type"] == kind]


def wait_job(fake, count=1):
    assert _until(lambda: len(fake.jobs) >= count), "il lavoratore non ha inviato il job"


def wait_status(task_id, status):
    assert _until(lambda: store.get(task_id)["status"] == status), (status, store.get(task_id)["status"])


def final_message(thread_id, task_id):
    assert _until(lambda: any(m.get("task_id") == task_id and m["sender"] == "assistant"
                              for m in thread_store.get_thread_messages(thread_id)))
    return next(m for m in thread_store.get_thread_messages(thread_id)
                if m.get("task_id") == task_id and m["sender"] == "assistant")


def run_task(client, fake, **over):
    """Un task creato dalla Web UI e già inviato al runner: (id del task, id del thread, job)."""
    res = post(client, **over)
    assert res.status_code == 201, res.text
    task_id, thread_id = res.json()["task_id"], res.json()["thread_id"]
    assert _until(lambda: store.get(task_id)["job_id"])
    return task_id, thread_id, fake.job_for(task_id)


# --- Le impostazioni (punto 2) ---------------------------------------------------------------------------

def test_the_section_has_defaults_and_no_runner_call_without_url_and_token(client, fake):
    res = client.get("/v1/settings/executors").json()

    assert {k: res[k]["value"] for k in res if isinstance(res[k], dict) and "value" in res[k]} == {
        "enabled": False, "runner_url": "", "disabled_clis": [], "approved_repos": [], "max_parallel_total": 2,
        "max_parallel_per_cli": 1, "max_jobs_per_day_per_cli": 10, "max_minutes_per_job": 45}
    assert res["secrets"] == {"runner_token": {"set": False, "source": None}}
    assert res["status"]["runner"]["reachable"] is False and res["status"]["runner"]["error"]
    assert fake.calls == []


def test_settings_are_validated(client):
    def patch(**fields):
        return client.patch("/v1/settings/executors", json={"fields": fields})

    assert patch(runner_url="http://runner.test:8765/percorso").status_code == 422
    assert patch(runner_url="ftp://runner.test").status_code == 422
    assert patch(runner_url=5).status_code == 422
    for key, bad in (("max_parallel_total", 0), ("max_parallel_total", 5), ("max_parallel_per_cli", 4),
                     ("max_jobs_per_day_per_cli", 101), ("max_minutes_per_job", 4), ("max_minutes_per_job", 241),
                     ("max_minutes_per_job", "45"), ("max_parallel_total", True)):
        assert patch(**{key: bad}).status_code == 422, (key, bad)
    assert patch(enabled="si").status_code == 422
    assert patch(disabled_clis=1).status_code == 422
    assert patch(max_parallel_total=4, max_parallel_per_cli=3, max_jobs_per_day_per_cli=100,
                 max_minutes_per_job=240, runner_url=URL + "/", disabled_clis=["grok"]).status_code == 200
    assert client.get("/v1/settings/executors").json()["runner_url"] == {"value": URL, "source": "ui"}
    assert client.post("/v1/settings/executors/reset").json()["max_parallel_total"] == {"value": 2, "source": "default"}


def test_the_token_is_a_write_only_credential_and_the_status_comes_from_the_runner(monkeypatch, fake):
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    keyed = TestClient(api, headers={"X-API-Key": KEY})

    short = keyed.patch("/v1/settings/executors", json={"secrets": {"runner_token": "corto"}})
    assert short.status_code == 422 and "corto" not in short.text
    res = keyed.patch("/v1/settings/executors", json={"fields": {"enabled": True, "runner_url": URL},
                                                      "secrets": {"runner_token": TOKEN}})

    assert res.status_code == 200 and TOKEN not in res.text
    assert res.json()["secrets"] == {"runner_token": {"set": True, "source": "ui"}}
    runner = res.json()["status"]["runner"]
    assert runner == {"reachable": True, "error": None, "clis": fake.clis, "limits": fake.limits,
                      "jobs_today": {"claude": 0, "agy": 0, "grok": 0}}
    assert fake.tokens == {TOKEN}
    fake.down = True
    down = keyed.get("/v1/settings/executors").json()["status"]["runner"]
    assert down["reachable"] is False and down["error"] and TOKEN not in down["error"] and down["clis"] == fake.clis  # la copia


def test_the_values_of_the_env_file_are_the_base(client, on):
    res = client.get("/v1/settings/executors").json()

    assert res["enabled"] == {"value": True, "source": "env"}
    assert res["runner_url"] == {"value": URL, "source": "env"}
    assert res["secrets"]["runner_token"] == {"set": True, "source": "env"}
    assert res["status"]["runner"]["reachable"] is True


# --- Il task dalla Web UI (punto 5.1) ----------------------------------------------------------------------

def test_a_task_is_created_with_its_message_in_a_new_conversation(client, on, mgr):
    res = post(client, request="Aggiungi un test per x.py")

    assert res.status_code == 201
    summary = res.json()
    assert summary["executor"] == "claude" and summary["repo"] == REPO
    assert summary["mode"] == "act" and summary["provider"] is None
    task = store.get(summary["task_id"])
    assert task["tag"]["label"] == "public"
    assert thread_store.get_thread_title(summary["thread_id"]) == "Claude Code: Aggiungi un test per x.py"
    [user] = [m for m in thread_store.get_thread_messages(summary["thread_id"]) if m["sender"] == "user"]
    assert user["content"] == f"[Claude Code · {REPO}] Aggiungi un test per x.py"
    assert user["task_id"] == summary["task_id"]
    assert _until(lambda: store.get(summary["task_id"])["status"] == "working")


def test_a_task_in_an_open_conversation_keeps_its_thread_and_title(client, on, mgr):
    thread = f"t-ext-{uuid.uuid4().hex[:8]}"
    thread_store.set_thread_title(thread, "Una conversazione")

    res = post(client, thread_id=thread, cli="grok")

    assert res.status_code == 201 and res.json()["thread_id"] == thread
    assert thread_store.get_thread_title(thread) == "Una conversazione"
    assert thread_store.get_thread_messages(thread)[0]["content"].startswith(f"[Grok · {REPO}]")


def test_the_request_is_validated(client, on, mgr):
    assert post(client, request="").status_code == 422
    assert post(client, request="   ").status_code == 422
    assert post(client, request="x" * 8001).status_code == 422
    assert post(client, repo="").status_code == 422


def test_each_refusal_has_its_status_and_code(client, on, mgr):
    # 409 executors_disabled
    set_fields(enabled=False)
    res = post(client)
    assert (res.status_code, detail(res)["code"]) == (409, "executors_disabled")
    set_fields(enabled=True)
    # 422 unknown_cli e cli_disabled
    res = post(client, cli="gemini")
    assert (res.status_code, detail(res)["code"]) == (422, "unknown_cli")
    set_fields(disabled_clis=["agy"])
    res = post(client, cli="agy")
    assert (res.status_code, detail(res)["code"]) == (422, "cli_disabled")
    # 422 unknown_repo
    res = post(client, repo="progetti/inesistente")
    assert (res.status_code, detail(res)["code"]) == (422, "unknown_repo")
    # 502 runner_unreachable
    on.down = True
    res = post(client)
    assert (res.status_code, detail(res)["code"]) == (502, "runner_unreachable")
    assert on.calls_to("POST", "/jobs") == []


def test_a_missing_token_is_executors_disabled(client, on, mgr, monkeypatch):
    monkeypatch.setattr(settings, "executors_runner_token", "")

    res = post(client)

    assert (res.status_code, detail(res)["code"]) == (409, "executors_disabled")


def test_the_daily_limit_counts_the_tasks_of_that_cli_created_today(client, on, mgr):
    set_fields(max_jobs_per_day_per_cli=2, max_parallel_total=4, max_parallel_per_cli=3)
    assert post(client).status_code == 201
    assert post(client, allow_double=True).status_code == 201

    res = post(client, allow_double=True)

    assert (res.status_code, detail(res)["code"]) == (429, "daily_limit")
    assert post(client, cli="grok", allow_double=True).status_code == 201  # un'altra CLI ha il suo conto


def test_the_daily_limit_does_not_count_yesterday(client, on, mgr):
    set_fields(max_jobs_per_day_per_cli=1)
    old = store.create("t-old", "vecchio", "act", {}, None, None, executor="claude", repo=REPO)
    store.update(old["task_id"], created_at="2020-01-01T10:00:00+00:00")
    store.set_status(old["task_id"], store.COMPLETED)

    assert post(client).status_code == 201
    assert post(client).status_code == 429


def test_a_private_conversation_cannot_send_its_brief_without_the_users_confirmation(client, on, mgr):
    thread = f"t-ext-{uuid.uuid4().hex[:8]}"
    thread_store.set_thread_sensitivity(thread, "private")

    res = post(client, thread_id=thread)

    assert res.status_code == 409
    body = detail(res)
    assert body["code"] == "flow_denied" and body["can_override"] is True
    assert body["label"] == "private" and body["destination"] == "executor:claude" and body["message"]
    assert store.list_tasks("all", thread) == []
    # Con la conferma dell'utente il task parte, e l'evento registra etichetta e destinazione
    ok = post(client, thread_id=thread, allow_exit=True)
    assert ok.status_code == 201
    assert events(ok.json()["task_id"], "exit_confirmed") == [{"label": "private", "destination": "executor:claude"}]
    assert _until(lambda: store.get(ok.json()["task_id"])["job_id"])  # il brief parte: il controllo del lavoratore la conosce


def test_a_secret_never_leaves_even_with_the_confirmation(client, on, mgr):
    for allow in (False, True):
        res = post(client, request=f"Usa questa chiave {SECRET_TEXT}", allow_exit=allow)
        assert res.status_code == 409
        assert detail(res)["code"] == "flow_denied" and detail(res)["can_override"] is False
        assert detail(res)["label"] == "secret"
    assert on.calls_to("POST", "/jobs") == []


# --- Lo scheduler (punto 6.1) ----------------------------------------------------------------------------

def test_external_tasks_have_their_own_slots_total_and_per_cli(client, on, mgr):
    set_fields(max_parallel_total=2, max_parallel_per_cli=1, max_jobs_per_day_per_cli=50)
    claude1 = post(client, request="uno").json()["task_id"]
    claude2 = post(client, request="due", allow_double=True).json()["task_id"]
    agy = post(client, cli="agy", request="tre", allow_double=True).json()["task_id"]
    grok = post(client, cli="grok", request="quattro", allow_double=True).json()["task_id"]

    assert _until(lambda: store.get(agy)["status"] == "working")
    wait_job(on, 2)
    # Un posto per CLI: il secondo di Claude aspetta; due in tutto: Grok aspetta
    assert store.get(claude1)["status"] == "working"
    assert store.get(claude2)["status"] == "submitted"
    assert store.get(grok)["status"] == "submitted"
    assert sorted(mgr.external_running().items()) == [("agy", 1), ("claude", 1)]
    time.sleep(0.1)
    assert len(on.jobs) == 2

    # Libero Claude: parte il suo secondo task (il più vecchio che ha un posto), poi Grok quando ne libera uno
    on.complete(on.job_for(claude1)["job_id"])
    assert _until(lambda: store.get(claude1)["status"] == "completed")
    assert _until(lambda: store.get(claude2)["status"] == "working")
    assert store.get(grok)["status"] == "submitted"
    on.complete(on.job_for(agy)["job_id"])
    assert _until(lambda: store.get(grok)["status"] == "working")


def test_per_cli_limit_can_be_raised_and_never_blocks_the_other_clis(client, on, mgr):
    set_fields(max_parallel_total=4, max_parallel_per_cli=2, max_jobs_per_day_per_cli=50)
    ids = [post(client, request=f"lavoro {i}", allow_double=True).json()["task_id"] for i in range(3)]
    other = post(client, cli="grok", request="altro", allow_double=True).json()["task_id"]

    assert _until(lambda: store.get(other)["status"] == "working")
    assert _until(lambda: [store.get(i)["status"] for i in ids].count("working") == 2)
    assert [store.get(i)["status"] for i in ids].count("submitted") == 1


def test_an_external_task_takes_no_slot_of_the_local_and_cloud_ones(client, on, mgr, monkeypatch):
    release = threading.Event()
    started = []

    def fake_work(self, task, sess, resume):
        started.append(task["task_id"])
        release.wait(10)
        remove_session(manager_module.task_key(task["task_id"]))  # come il lavoratore vero: chiude il turno
        with self._lock:
            self._runs.pop(task["task_id"], None)

    monkeypatch.setattr(TaskManager, "_work", fake_work)
    set_fields(max_parallel_total=1)
    try:
        external_id = post(client).json()["task_id"]
        assert _until(lambda: store.get(external_id)["status"] == "working")
        local = store.create("t-local", "locale", "act", {}, None, None)
        mgr.schedule()
        # Il posto esterno è occupato, ma il task del nostro loop parte lo stesso
        assert _until(lambda: local["task_id"] in started)
    finally:
        release.set()


# --- Il lavoratore (punto 6.2) ----------------------------------------------------------------------------

def test_the_brief_goes_to_the_runner_with_the_limits_and_the_token(client, on, mgr):
    set_fields(max_minutes_per_job=30)

    task_id, _, job = run_task(client, on, request="Aggiungi un test per x.py")

    [(_, _, body)] = on.calls_to("POST", "/jobs")
    assert body["cli"] == "claude" and body["repo"] == REPO and body["limits"] == {"minutes": 30}
    assert body["brief"].startswith("Aggiungi un test per x.py\n\nRepository: " + REPO + ". Lavori in una worktree")
    assert body["brief"].endswith("cosa non hai potuto fare.")
    assert on.tokens == {TOKEN}
    [job_event] = events(task_id, "job")
    assert job_event == {"job_id": job["job_id"], "branch": f"agent/{job['job_id']}", "offline": False, "local": False}
    assert store.get(task_id)["status"] == "working"


def test_a_completed_job_becomes_a_message_with_diff_and_tests_and_an_effect(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)
    # Gli eventi del runner diventano passi
    assert _until(lambda: store.summary(store.get(task_id))["steps_done"] >= 2)
    summary = store.summary(store.get(task_id))
    assert summary["current_step"] == "Claude Code al lavoro"
    assert summary["external"] == {"job_id": job["job_id"], "branch": job["branch"], "diff_stat": None,
                                   "changed_paths": None, "commit": None, "tests": None, "seconds": None, "model": None,
                                   "branch_deleted": False, "published": None}

    on.complete(job["job_id"])

    wait_status(task_id, "completed")
    message = final_message(thread_id, task_id)["content"]
    assert message.startswith(f"**Claude Code** ha finito su `{REPO}` in 1 min 5 s.\n\nHo cambiato x.py e i test passano.")
    assert f"**Modifiche** sul ramo `{job['branch']}`, non pubblicato:\n```\n{DIFF_STAT}\n```" in message
    assert message.endswith("**Test:** passati")
    sensitivity = final_message(thread_id, task_id)["sensitivity"]
    assert sensitivity["label"] == "internal"
    summary = store.summary(store.get(task_id))
    assert summary["external"] == {
        "job_id": job["job_id"], "branch": job["branch"], "diff_stat": DIFF_STAT, "changed_paths": ["backend/app/x.py"],
        "commit": "c0ffee1", "tests": {"command": ["make", "test"], "exit_code": 0, "timed_out": False},
        "seconds": 65.4, "model": None, "branch_deleted": False, "published": None}
    assert summary["effects"] == {"total": 1, "reversible": 1}
    [effect] = events(task_id, "effect")
    assert effect == {"tool": "start_external_task", "args": {"job_id": job["job_id"]},
                      "summary": f"Ramo {job['branch']} in {REPO} (1 file)",
                      "inverse": {"tool": "external_delete_branch", "args": {"job_id": job["job_id"]}},
                      "reversible": True, "note": ""}
    steps = [e["summary"] for e in events(task_id, "step") if e["phase"] == "end"]
    assert steps == ["Inviato a Claude Code", f"Worktree pronta sul ramo {job['branch']}", "Finito in 1 min", "Test passati"]


def test_a_job_without_changes_says_so_and_records_no_effect(client, on, mgr):
    task_id, thread_id, job = run_task(client, on, cli="grok")

    on.complete(job["job_id"], report="Non c'era nulla da fare.", changed=(), diff_stat="", tests=None, seconds=42)

    wait_status(task_id, "completed")
    message = final_message(thread_id, task_id)["content"]
    assert message.startswith(f"**Grok** ha finito su `{REPO}` in 42 s.\n\nNon c'era nulla da fare.\n\nNessun file cambiato.")
    assert message.endswith("**Test:** non eseguiti")
    assert events(task_id, "effect") == []
    assert store.summary(store.get(task_id))["effects"] == {"total": 0, "reversible": 0}


def test_the_step_and_the_message_say_where_the_job_started_from(client, on, mgr):
    on.base = {"base_sha": "abc1234def5678", "base_used": "origin/dev", "base_date": "2026-12-24T23:30:00+01:00",
               "fetched": True, "fetch_error": None, "left_out": 0}

    task_id, thread_id, job = run_task(client, on)
    on.complete(job["job_id"])
    wait_status(task_id, "completed")

    line = "Parte da origin/dev, commit abc1234 del 24/12/2026."
    step = f"Worktree pronta sul ramo {job['branch']}. {line}"
    assert step in [e["summary"] for e in events(task_id, "step")]
    message = final_message(thread_id, task_id)["content"]
    assert f"in 1 min 5 s.\n\n{line}\n\nHo cambiato x.py" in message
    assert "Attenzione" not in message


@pytest.mark.parametrize("left_out, warning", [
    (1, "Attenzione: 1 commit locale non è sul remoto ed è rimasto fuori."),
    (3, "Attenzione: 3 commit locali non sono sul remoto e sono rimasti fuori."),
])
def test_a_failed_fetch_and_commits_left_out_are_warned(client, on, mgr, left_out, warning):
    on.base = {"base_sha": "abc1234def5678", "base_used": "dev", "base_date": "2026-12-01T10:00:00+00:00",
               "fetched": False, "fetch_error": "fatal: could not read from remote", "left_out": left_out}
    stale = ("Attenzione: il runner non ha potuto aggiornare il repository dal remoto, il codice può essere vecchio "
             "(fatal: could not read from remote).")

    task_id, thread_id, job = run_task(client, on)
    on.complete(job["job_id"])
    wait_status(task_id, "completed")

    [step] = {e["summary"] for e in events(task_id, "step") if e["summary"].startswith("Worktree")}
    assert step == f"Worktree pronta sul ramo {job['branch']}. Parte da dev, commit abc1234 del 01/12/2026. {stale} {warning}"
    message = final_message(thread_id, task_id)["content"]
    assert f"{stale}\n\n{warning}\n\nHo cambiato x.py" in message


def test_the_base_of_a_job_reads_without_a_date_or_the_new_fields():
    assert external.base_line({"base_sha": "abc"}) is None and external.base_warnings({"base_sha": "abc"}) == []
    assert external.base_line({"base_used": "v1", "base_sha": "abc"}) == "Parte da v1, commit abc."


def test_the_test_line_tells_failed_and_timed_out_runs(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)
    on.complete(job["job_id"], tests=(2, False))
    wait_status(task_id, "completed")
    assert final_message(thread_id, task_id)["content"].endswith("**Test:** falliti (codice 2)")
    assert "Test falliti (codice 2)" in [e["summary"] for e in events(task_id, "step")]

    task_id, thread_id, job = run_task(client, on)
    on.complete(job["job_id"], tests=(None, True))
    wait_status(task_id, "completed")
    assert final_message(thread_id, task_id)["content"].endswith("**Test:** oltre il tempo")


def test_a_failed_job_fails_the_task_with_the_runners_reason_and_keeps_its_branch(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)

    on.complete(job["job_id"], status="failed", reason="tempo massimo superato (45 minuti)")

    wait_status(task_id, "failed")
    task = store.get(task_id)
    assert task["status_reason"] == "tempo massimo superato (45 minuti)"
    assert "tempo massimo superato" in final_message(thread_id, task_id)["content"]
    # Il runner ha fatto il commit: il ramo c'è, e si può eliminare
    assert store.summary(task)["effects"] == {"total": 1, "reversible": 1}
    assert store.summary(task)["external"]["commit"] == "c0ffee1"


def test_a_job_that_cannot_be_submitted_fails_the_task(client, on, mgr, monkeypatch):
    def refuse(self, *a, **k):
        raise runner_client.RunnerError("il wrapper di claude non è eseguibile", 422, "cli_unavailable")

    monkeypatch.setattr(runner_client.RunnerClient, "create_job", refuse)

    task_id = post(client).json()["task_id"]

    wait_status(task_id, "failed")
    assert "cli_unavailable" not in store.get(task_id)["status_reason"]
    assert "non è eseguibile" in store.get(task_id)["status_reason"]
    assert store.get(task_id)["job_id"] is None


def test_the_brief_exit_is_checked_on_the_task_label_unless_the_user_confirmed(client, on, mgr):
    # Un task che nasce `private` senza conferma (per esempio da una nota arrivata in coda) non parte
    task = store.create("t-q", "Lavoro", "act", {}, None, {"label": "private", "untrusted": False, "reasons": ["test"]},
                        executor="claude", repo=REPO)
    mgr.schedule()

    wait_status(task["task_id"], "failed")
    assert "executor:claude" in store.get(task["task_id"])["status_reason"]
    assert on.calls_to("POST", "/jobs") == []


def test_a_runner_that_does_not_answer_is_retried_then_fails_the_task(client, on, mgr, monkeypatch):
    monkeypatch.setattr(external, "UNREACHABLE_SECONDS", 0.3)
    task_id, _, job = run_task(client, on)

    on.down = True
    time.sleep(0.15)
    assert store.get(task_id)["status"] == "working"  # un errore di rete non chiude il task
    on.down = False
    time.sleep(0.1)
    assert store.get(task_id)["status"] == "working"
    on.down = True

    wait_status(task_id, "failed")
    assert store.get(task_id)["status_reason"] == "runner irraggiungibile"


def test_a_job_the_runner_no_longer_knows_fails_the_task(client, on, mgr):
    task_id, _, job = run_task(client, on)

    with on.lock:
        del on.jobs[job["job_id"]]

    wait_status(task_id, "failed")
    assert "il runner non risponde sul lavoro" in store.get(task_id)["status_reason"]


def test_the_task_follows_the_job_again_after_a_pause_of_the_runner(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)
    on.down = True
    time.sleep(0.1)
    on.down = False

    on.complete(job["job_id"])

    wait_status(task_id, "completed")


# --- Pausa, annullamento e note (punti 5-7) ------------------------------------------------------------------

def test_pause_is_not_available(client, on, mgr):
    task_id, _, _ = run_task(client, on)

    res = client.post(f"/v1/tasks/{task_id}/pause")

    assert res.status_code == 409 and detail(res) == {"code": "not_pausable"}
    assert store.get(task_id)["status"] == "working"


def test_cancel_stops_the_job_on_the_runner_and_ends_canceled(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)

    res = client.post(f"/v1/tasks/{task_id}/cancel")

    assert res.status_code == 200 and res.json()["cancel_requested"] is True
    assert _until(lambda: on.calls_to("POST", f"/jobs/{job['job_id']}/cancel"))
    assert store.get(task_id)["status"] == "working"  # aspetta lo stato finale del job
    on.complete(job["job_id"], status="canceled", reason="annullato", tests=None)
    wait_status(task_id, "canceled")
    assert store.get(task_id)["status_reason"] == "annullato dall'utente"
    assert "Task annullato" in final_message(thread_id, task_id)["content"]
    # Il runner aveva già fatto il commit: il ramo si può eliminare
    assert store.summary(store.get(task_id))["effects"]["reversible"] == 1


def test_cancel_ends_the_task_even_if_the_runner_never_answers(client, on, mgr, monkeypatch):
    monkeypatch.setattr(external, "CANCEL_WAIT_SECONDS", 0.2)
    task_id, _, job = run_task(client, on)

    client.post(f"/v1/tasks/{task_id}/cancel")

    wait_status(task_id, "canceled")
    assert on.calls_to("POST", f"/jobs/{job['job_id']}/cancel")


def test_cancel_of_a_queued_external_task_does_not_call_the_runner(client, on, mgr):
    set_fields(max_parallel_per_cli=1)
    first = post(client).json()["task_id"]
    second = post(client, allow_double=True).json()["task_id"]
    assert _until(lambda: store.get(first)["job_id"])
    assert store.get(second)["status"] == "submitted"

    res = client.post(f"/v1/tasks/{second}/cancel")

    assert res.status_code == 200 and store.get(second)["status"] == "canceled"
    assert len(on.jobs) == 1 and len(on.calls_to("POST", r"/jobs/[0-9a-f]+/cancel")) == 0
    on.complete(on.job_for(first)["job_id"])
    assert _until(lambda: store.get(first)["status"] == "completed")
    time.sleep(0.1)
    assert len(on.jobs) == 1  # il task annullato non parte quando il posto si libera


def test_a_note_goes_to_the_running_job_and_is_marked_read(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)

    res = client.post(f"/v1/tasks/{task_id}/notes", json={"text": "Usa pytest -x"})

    assert res.status_code == 200
    assert [(m, b) for m, _, b in on.calls_to("POST", f"/jobs/{job['job_id']}/notes")] == [("POST", {"text": "Usa pytest -x"})]
    [note] = events(task_id, "note")
    assert note["read_at"] and note["applied"] is True
    assert any(m["content"] == "Nota per il task: Usa pytest -x" for m in thread_store.get_thread_messages(thread_id))
    on.complete(job["job_id"])
    wait_status(task_id, "completed")
    assert "non lette dal task" not in final_message(thread_id, task_id)["content"]


def test_a_note_for_a_queued_task_enters_its_brief(client, on, mgr):
    set_fields(max_parallel_per_cli=1)
    first = post(client).json()["task_id"]
    second = post(client, request="Secondo lavoro", allow_double=True).json()["task_id"]
    assert _until(lambda: store.get(first)["job_id"])

    client.post(f"/v1/tasks/{second}/notes", json={"text": "Attento ai test"})
    assert on.calls_to("POST", r"/jobs/[0-9a-f]+/notes") == []  # nessun job: la nota resta nel registro
    on.complete(on.job_for(first)["job_id"])
    wait_job(on, 2)

    [(_, _, body)] = [c for c in on.calls_to("POST", "/jobs") if "Secondo lavoro" in c[2]["brief"]]
    assert body["brief"].startswith("Secondo lavoro\n\nNota dell'utente: Attento ai test\n\nRepository: ")
    assert events(second, "note")[0]["read_at"]
    assert on.calls_to("POST", r"/jobs/[0-9a-f]+/notes") == []


def test_a_note_the_runner_does_not_take_stays_unread_and_is_retried(client, on, mgr, monkeypatch):
    task_id, thread_id, job = run_task(client, on)
    on.down = True

    client.post(f"/v1/tasks/{task_id}/notes", json={"text": "Una nota"})
    assert "read_at" not in events(task_id, "note")[0]
    on.down = False

    assert _until(lambda: "read_at" in events(task_id, "note")[0])  # il follow la riprova
    assert [b for _, _, b in on.calls_to("POST", f"/jobs/{job['job_id']}/notes")] == [{"text": "Una nota"}]


def test_a_note_above_the_executor_level_is_held_back_and_closes_the_result(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)

    client.post(f"/v1/tasks/{task_id}/notes", json={"text": f"Chiave segreta {SECRET_TEXT}"})
    time.sleep(0.15)
    on.complete(job["job_id"])
    wait_status(task_id, "completed")

    assert on.calls_to("POST", f"/jobs/{job['job_id']}/notes") == []
    assert "non lette dal task" in final_message(thread_id, task_id)["content"]


def test_the_note_response_says_whether_the_executor_gets_it(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)

    ok = client.post(f"/v1/tasks/{task_id}/notes", json={"text": "Usa pytest -x"})
    held = client.post(f"/v1/tasks/{task_id}/notes", json={"text": f"Chiave segreta {SECRET_TEXT}"})

    assert ok.status_code == 200 and ok.json()["note_notice"] is None
    assert held.status_code == 200 and held.json()["task_id"] == task_id
    # La nota è salvata ma non parte: la risposta dice perché, e dove la si troverà
    notice = held.json()["note_notice"]
    assert notice.startswith("Nota salvata, ma l'esecutore non la riceve: ") and "executor:" in notice
    assert notice.endswith("La troverai in fondo al risultato.")
    assert [b for _, _, b in on.calls_to("POST", f"/jobs/{job['job_id']}/notes")] == [{"text": "Usa pytest -x"}]
    on.complete(job["job_id"])
    wait_status(task_id, "completed")


def test_the_note_response_says_the_runner_did_not_answer(client, on, mgr):
    task_id, thread_id, job = run_task(client, on)
    on.down = True

    res = client.post(f"/v1/tasks/{task_id}/notes", json={"text": "Una nota"})
    on.down = False

    assert res.json()["note_notice"] == "Nota salvata: il runner non ha risposto, riprovo a inviarla all'esecutore."
    assert _until(lambda: "read_at" in events(task_id, "note")[0])


def test_a_note_before_the_job_starts_has_no_notice(client, on, mgr):
    set_fields(max_parallel_per_cli=1)
    first = post(client).json()["task_id"]
    second = post(client, request="Secondo lavoro", allow_double=True).json()["task_id"]
    assert _until(lambda: store.get(first)["job_id"])

    res = client.post(f"/v1/tasks/{second}/notes", json={"text": "Attento ai test"})

    assert res.json()["note_notice"] is None  # entra nel brief: partirà con lui
    on.complete(on.job_for(first)["job_id"])
    wait_job(on, 2)


# --- Ritorno indietro (punto 6.9) -------------------------------------------------------------------------

@pytest.fixture
def real_registry(monkeypatch):
    """Il registry vero (senza server MCP) per il ritorno indietro."""
    monkeypatch.setattr(MCPRegistry, "get_tools", lambda self: [])
    registry = ToolRegistryManager()
    monkeypatch.setattr(registry_module, "get_registry_manager", lambda: registry)
    return registry


def completed_task(client, fake):
    task_id, thread_id, job = run_task(client, fake)
    fake.complete(job["job_id"])
    wait_status(task_id, "completed")
    return task_id, thread_id, job


def test_revert_deletes_the_branch_on_the_runner(client, on, mgr, real_registry):
    task_id, thread_id, job = completed_task(client, on)

    res = client.post(f"/v1/tasks/{task_id}/revert")

    assert res.status_code == 202
    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    assert [(m, p) for m, p, _ in on.calls if m == "DELETE"] == [("DELETE", f"/jobs/{job['job_id']}/branch")]
    [revert] = events(task_id, "revert")
    assert revert["ok"] is True and revert["tool"] == "external_delete_branch"
    assert job["branch_deleted"] is True
    summary = store.summary(store.get(task_id))
    assert summary["external"]["branch_deleted"] is True and summary["effects"]["reversible"] == 0
    assert any(m["content"].startswith("Ho annullato quello che il task aveva fatto")
               for m in thread_store.get_thread_messages(thread_id))


def test_a_branch_the_runner_no_longer_has_counts_as_undone(client, on, mgr, real_registry):
    task_id, _, job = completed_task(client, on)
    on.branch_gone = True

    client.post(f"/v1/tasks/{task_id}/revert")

    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    assert events(task_id, "revert")[0]["ok"] is True
    assert events(task_id, "revert_done") == [{"undone": 1, "manual": 0}]
    assert store.summary(store.get(task_id))["external"]["branch_deleted"] is True


def test_an_unreachable_runner_leaves_the_branch_to_do_by_hand(client, on, mgr, real_registry):
    task_id, thread_id, _ = completed_task(client, on)
    on.down = True

    client.post(f"/v1/tasks/{task_id}/revert")

    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    assert events(task_id, "revert")[0]["ok"] is False
    assert events(task_id, "revert_done") == [{"undone": 0, "manual": 1}]
    assert store.summary(store.get(task_id))["external"]["branch_deleted"] is False


def test_the_inverse_tool_is_not_visible_to_the_model(real_registry):
    names = [t["name"] for t in real_registry.get_tools_for_mode(["executors"])]

    assert names == ["start_external_task"]
    assert "external_delete_branch" not in [t["name"] for t in real_registry.get_tools_for_mode(
        get_mode_policy("act").allowed_registries)]


# --- Pubblicare il ramo (T5B_CONTRACT, punto 2) ------------------------------------------------------------

PUBLISHED = {"remote": "https://github.com/acme/widgets.git", "at": "2026-12-01T11:00:00+00:00"}


def publish_call(client, task_id):
    return client.post(f"/v1/tasks/{task_id}/publish")


def test_publish_pushes_the_branch_and_records_it_in_the_task(client, on, mgr):
    task_id, _, job = completed_task(client, on)
    on.calls.clear()

    res = publish_call(client, task_id)

    assert res.status_code == 200, res.text
    link = f"https://github.com/acme/widgets/compare/abc...agent/{job['job_id']}?expand=1"
    assert res.json()["external"]["published"] == {**PUBLISHED, "compare_url": link}
    assert on.calls == [("POST", f"/jobs/{job['job_id']}/publish", None)]
    assert on.tokens == {TOKEN}
    assert events(task_id, "published") == [{**PUBLISHED, "compare_url": link}]
    # lo stesso nel dettaglio del task e nell'elenco
    assert client.get(f"/v1/tasks/{task_id}").json()["external"]["published"]["at"] == PUBLISHED["at"]
    listed = next(t for t in client.get("/v1/tasks?status=all").json() if t["task_id"] == task_id)
    assert listed["external"]["published"]["remote"] == PUBLISHED["remote"]


def test_publishing_again_is_idempotent_and_adds_no_second_event(client, on, mgr):
    task_id, _, _ = completed_task(client, on)

    assert publish_call(client, task_id).status_code == 200
    again = publish_call(client, task_id)

    assert again.status_code == 200 and again.json()["external"]["published"]["at"] == PUBLISHED["at"]
    assert len(events(task_id, "published")) == 1
    assert len(on.calls_to("POST", r"/jobs/[0-9a-f]+/publish")) == 2


def test_publish_of_an_unknown_task_is_404(client, on, mgr):
    assert publish_call(client, "tsk_nope").status_code == 404


def test_a_task_that_is_not_external_cannot_be_published(client, on, mgr):
    task = store.create("t", "r", "act", {}, None, None)

    res = publish_call(client, task["task_id"])

    assert res.status_code == 409 and detail(res)["code"] == "not_external"
    assert on.calls == []


def test_a_job_without_a_commit_has_nothing_to_publish_and_the_runner_is_not_asked(client, on, mgr):
    task_id, _, job = run_task(client, on)
    on.complete(job["job_id"], changed=())
    wait_status(task_id, "completed")
    on.calls.clear()

    res = publish_call(client, task_id)

    assert res.status_code == 409 and detail(res)["code"] == "nothing_to_publish"
    assert on.calls == []
    assert events(task_id, "published") == []


def test_a_task_still_running_has_nothing_to_publish(client, on, mgr):
    task_id, _, job = run_task(client, on)
    on.calls.clear()

    res = publish_call(client, task_id)

    assert res.status_code == 409 and detail(res)["code"] == "nothing_to_publish"
    # Il lavoratore continua a leggere il job mentre gira: conta solo che nessuno abbia chiesto la pubblicazione
    assert not [c for c in on.calls if c[1].endswith("/publish")]


def test_a_branch_the_revert_deleted_cannot_be_published(client, on, mgr, real_registry):
    task_id, _, job = completed_task(client, on)
    client.post(f"/v1/tasks/{task_id}/revert")
    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    on.calls.clear()

    res = publish_call(client, task_id)

    assert res.status_code == 409 and detail(res)["code"] == "branch_deleted"
    assert on.calls == []


def test_a_reverted_task_cannot_be_published_even_while_the_revert_runs(client, on, mgr):
    task_id, _, _ = completed_task(client, on)
    assert store.claim_revert(task_id)

    res = publish_call(client, task_id)

    assert res.status_code == 409 and detail(res)["code"] == "branch_deleted"
    assert on.calls_to("POST", r"/jobs/[0-9a-f]+/publish") == []


@pytest.mark.parametrize("status, code", [
    (409, "no_remote"), (409, "publish_rejected"), (502, "publish_failed"), (404, "branch_not_found"),
    (409, "nothing_to_publish"), (409, "job_running"),
])
def test_the_codes_of_the_runner_pass_through(client, on, mgr, status, code):
    task_id, _, _ = completed_task(client, on)
    on.publish_error = (status, code)

    res = publish_call(client, task_id)

    assert res.status_code == status and detail(res)["code"] == code
    assert detail(res)["message"] == f"errore {code}"
    assert events(task_id, "published") == []
    assert store.summary(store.get(task_id))["external"]["published"] is None


def test_an_unknown_error_of_the_runner_is_runner_unreachable(client, on, mgr):
    task_id, _, _ = completed_task(client, on)
    on.publish_error = (401, "unauthorized")

    res = publish_call(client, task_id)

    assert res.status_code == 502 and detail(res)["code"] == "runner_unreachable"


def test_a_runner_that_does_not_answer_is_runner_unreachable(client, on, mgr):
    task_id, _, _ = completed_task(client, on)
    on.down = True

    res = publish_call(client, task_id)

    assert res.status_code == 502 and detail(res)["code"] == "runner_unreachable"
    assert events(task_id, "published") == []


def test_executors_switched_off_cannot_publish(client, on, mgr):
    task_id, _, _ = completed_task(client, on)
    set_fields(enabled=False)
    on.calls.clear()

    res = publish_call(client, task_id)

    assert res.status_code == 409 and detail(res)["code"] == "executors_disabled"
    assert on.calls == []


def test_publish_is_not_a_tool(on, real_registry):
    from app.registry import executors_tool
    from app.registry.executors_tool import ExecutorsRegistry

    registry = ExecutorsRegistry()
    assert [t["name"] for t in registry.get_tools()] == ["start_external_task"]
    assert [t["name"] for t in registry.internal_tools()] == ["external_delete_branch"]
    everything = {t["name"] for t in real_registry.get_tools_for_mode(get_mode_policy("act").allowed_registries)}
    assert not any("publish" in name for name in everything)
    assert executors_tool.ExecutorsRegistry().execute_tool("external_publish", {"job_id": "x"}).get("error")
    assert "publish" not in flows._TOOL_FLOWS and "external_publish" not in flows._TOOL_FLOWS


def test_the_revert_of_a_published_branch_says_the_remote_one_went_too(client, on, mgr, real_registry):
    task_id, thread_id, job = completed_task(client, on)
    assert publish_call(client, task_id).status_code == 200

    client.post(f"/v1/tasks/{task_id}/revert")

    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    assert [(m, p) for m, p, _ in on.calls if m == "DELETE"] == [("DELETE", f"/jobs/{job['job_id']}/branch")]
    assert events(task_id, "revert_done") == [{"undone": 1, "manual": 0}]
    message = next(m["content"] for m in thread_store.get_thread_messages(thread_id)
                   if m["content"].startswith("Ho annullato quello che il task aveva fatto"))
    assert f"anche il ramo pubblicato su {PUBLISHED['remote']}" in message


def test_the_revert_of_an_unpublished_branch_does_not_mention_a_remote(client, on, mgr, real_registry):
    task_id, thread_id, _ = completed_task(client, on)

    client.post(f"/v1/tasks/{task_id}/revert")

    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    message = next(m["content"] for m in thread_store.get_thread_messages(thread_id)
                   if m["content"].startswith("Ho annullato quello che il task aveva fatto"))
    assert "pubblicato" not in message


def test_a_remote_branch_that_stays_is_left_to_do_by_hand(client, on, mgr, real_registry):
    task_id, thread_id, _ = completed_task(client, on)
    publish_call(client, task_id)
    on.remote_delete_error = "git push: remote hung up"

    client.post(f"/v1/tasks/{task_id}/revert")

    assert _until(lambda: any(e["type"] == "revert_done" for e in store.events(task_id)))
    assert events(task_id, "revert_done") == [{"undone": 1, "manual": 1}]
    message = next(m["content"] for m in thread_store.get_thread_messages(thread_id)
                   if m["content"].startswith("Ho annullato quello che il task aveva fatto"))
    assert "anche il ramo pubblicato" not in message
    assert f"il ramo pubblicato su {PUBLISHED['remote']} non si è eliminato (git push: remote hung up)" in message
    assert store.summary(store.get(task_id))["external"]["branch_deleted"] is True


# --- Il riavvio (punto 6.10) ------------------------------------------------------------------------------

def test_recover_follows_again_a_working_task_that_has_its_job(client, on, mgr):
    # Il backend si è fermato mentre il job girava sul runner: il task è `working` con il suo job_id, e due passi già salvati
    job = on.new_job()
    thread_id = f"t-rec-{uuid.uuid4().hex[:8]}"
    task = store.create(thread_id, "Lavoro", "act", {}, None, None, executor="claude", repo=REPO)
    task_id = task["task_id"]
    store.update(task_id, job_id=job["job_id"])
    store.add_event(task_id, "job", {"job_id": job["job_id"], "branch": job["branch"]})
    for phase in ("start", "end"):
        store.add_event(task_id, "step", {"phase": phase, "index": external.WORKTREE_STEP, "tool": "claude",
                                          "summary": "Worktree pronta", "ok": True if phase == "end" else None})
    store.set_status(task_id, "working")
    clis.refresh()  # la copia dell'elenco c'è da prima del riavvio
    assert mgr.running() == []

    mgr.recover()

    assert _until(lambda: mgr.running() == [task_id])
    on.complete(job["job_id"])
    wait_status(task_id, "completed")
    assert on.calls_to("POST", "/jobs") == []  # nessun secondo job
    # I passi già registrati non si ripetono; il resto entra
    worktree = [e for e in events(task_id, "step") if e["index"] == external.WORKTREE_STEP]
    assert len(worktree) == 2
    assert "Finito in 1 min" in [e["summary"] for e in events(task_id, "step")]
    assert len(events(task_id, "effect")) == 1
    assert final_message(thread_id, task_id)["content"].startswith("**Claude Code** ha finito")


def test_recover_fails_a_working_task_that_never_got_a_job(client, on, mgr):
    task = store.create("t-rec", "Lavoro", "act", {}, None, None, executor="claude", repo=REPO)
    store.set_status(task["task_id"], "working")

    TaskManager().recover()

    assert store.get(task["task_id"])["status"] == "failed"
    assert store.get(task["task_id"])["status_reason"] == RESTART_REASON


def test_recover_starts_the_queued_external_tasks(client, on, mgr):
    task = store.create("t-rec2", "Lavoro", "act", {}, None, None, executor="agy", repo=REPO)

    mgr.recover()

    assert _until(lambda: store.get(task["task_id"])["job_id"])


# --- Il tool start_external_task (punto 5.2) ------------------------------------------------------------------

TOOL_ARGS = {"cli": "claude", "repo": REPO, "request": "Rifattorizza x.py e aggiungi i test"}


def call_tool(registry, args=None, tag=None, thread_id="t-chat", security="dangerous", registries=("executors",), **kw):
    """Il tool. La conferma che chiede sempre (T7_1_CONTRACT, 1.3) si dà qui, se la scheda non porta anche un'uscita di
    dati: quella la decide il test."""
    args = args or TOOL_ARGS

    def run(**more):
        return registry.execute_tool("start_external_task", args, list(registries), thread_id=thread_id, mode="act",
                                     security_mode=security, tag=tag or flows.PUBLIC_TAG, **kw, **more)

    res = run()
    if res.get("approval_required") and approvals.FLOW_REASON_PREFIX not in res["risk_reason"]:
        approvals.resolve_approval(res["request_id"], action="approve")
        res = run(approved_request=approvals.approved_request_for(res["request_id"], "start_external_task", args,
                                                                  thread_id, "act"))
    return res


def test_only_the_act_modes_have_the_executors_registry():
    assert "executors" in get_mode_policy("act").allowed_registries
    assert "executors" in get_mode_policy("plan").allowed_registries
    assert "executors" not in get_mode_policy("ask").allowed_registries
    assert "executors" not in get_mode_policy("chat").allowed_registries


def test_the_tool_creates_a_task_in_the_conversation(on, mgr, real_registry):
    res = call_tool(real_registry)

    assert res["status"] == "submitted"
    assert res["message"] == f"Ho affidato il lavoro a Claude Code su {REPO}: ti scrivo qui quando ha finito."
    task = store.get(res["task_id"])
    assert (task["thread_id"], task["executor"], task["repo"], task["mode"]) == ("t-chat", "claude", REPO, "act")
    assert task["request"] == TOOL_ARGS["request"] and task["tag"]["label"] == "public"
    # Non salva un messaggio dell'utente
    assert [m for m in thread_store.get_thread_messages("t-chat") if m["task_id"] == res["task_id"]] == []
    assert _until(lambda: store.get(res["task_id"])["job_id"])
    assert on.calls_to("POST", "/jobs")[0][2]["brief"].startswith(TOOL_ARGS["request"])


def test_inside_a_task_the_conversation_is_the_one_the_task_started_from(on, mgr, real_registry):
    parent = store.create("t-origin", "Lavoro del loop", "act", {}, None, None)
    store.set_status(parent["task_id"], "working")  # sta girando: lo scheduler non lo fa partire una seconda volta
    token = gate.task_id_var.set(parent["task_id"])
    try:
        res = call_tool(real_registry, thread_id=manager_module.task_key(parent["task_id"]))
    finally:
        gate.task_id_var.reset(token)

    assert store.get(res["task_id"])["thread_id"] == "t-origin"
    # La chiamata non è un effetto del task che la fa: l'effetto è il ramo, quando il job finisce
    assert events(parent["task_id"], "effect") == []


def test_the_tool_asks_for_approval_in_normal_mode(on, mgr, real_registry):
    res = real_registry.execute_tool("start_external_task", TOOL_ARGS, ["executors"], thread_id="t-chat", mode="act",
                                     security_mode="normal", tag=flows.PUBLIC_TAG)

    assert res.get("approval_required") is True and "task_id" not in res
    assert store.list_tasks("all", "t-chat") == []


def test_the_tool_returns_the_same_errors_as_the_api(on, mgr, real_registry):
    assert call_tool(real_registry, {**TOOL_ARGS, "cli": "gemini"})["code"] == "unknown_cli"
    assert call_tool(real_registry, {**TOOL_ARGS, "repo": "progetti/inesistente"})["code"] == "unknown_repo"
    assert call_tool(real_registry, {**TOOL_ARGS, "request": ""})["code"] == "invalid_request"
    set_fields(disabled_clis=["grok"])
    assert call_tool(real_registry, {**TOOL_ARGS, "cli": "grok"})["code"] == "cli_disabled"
    on.down = True
    res = call_tool(real_registry)
    assert res["code"] == "runner_unreachable" and res["error"]
    on.down = False
    set_fields(enabled=False)
    assert call_tool(real_registry)["code"] == "executors_disabled"
    set_fields(enabled=True, max_jobs_per_day_per_cli=1)
    assert "task_id" in call_tool(real_registry)
    assert call_tool(real_registry)["code"] == "daily_limit"


def test_the_data_exit_check_of_the_registry_applies_to_the_brief(on, mgr, real_registry):
    private = flows.tag_of(Label.PRIVATE, "test")
    secret = flows.tag_of(Label.SECRET, "test")

    # Internal può uscire verso l'esecutore
    assert "task_id" in call_tool(real_registry, tag=flows.tag_of(Label.INTERNAL, "test"))
    # Private chiede la conferma dell'uscita, con il testo che uscirebbe
    res = call_tool(real_registry, tag=private)
    assert res["approval_required"] is True and "executor:claude" in res["risk_reason"]
    assert TOOL_ARGS["request"] in res["command_preview"]
    # Un segreto è bloccato prima del tool
    res = call_tool(real_registry, tag=secret)
    assert res["blocked_by_flow"] is True and "executor:claude" in res["error"]
    assert len(store.list_tasks("all", "t-chat")) == 1


def test_a_confirmed_exit_of_the_tool_is_recorded_on_the_task(on, mgr, real_registry):
    private = flows.tag_of(Label.PRIVATE, "test")
    asked = call_tool(real_registry, tag=private)
    approvals.resolve_approval(asked["request_id"], action="approve", resolved_by="test")
    request = approvals.approved_request_for(asked["request_id"], "start_external_task", TOOL_ARGS, "t-chat", "act")

    # Come l'agent loop dopo l'approvazione: la stessa chiamata, con la richiesta approvata e lo stesso tag
    res = call_tool(real_registry, tag=private, security="normal", approved_request=request)

    assert res["status"] == "submitted"
    assert events(res["task_id"], "exit_confirmed") == [{"label": "private", "destination": "executor:claude"}]
    assert store.get(res["task_id"])["tag"]["label"] == "private"


def test_the_flow_rules_of_the_executor_destination():
    dest = flows.destination_for_tool("start_external_task", {"cli": "agy"})

    assert (dest.id, dest.kind, dest.clearance) == ("executor:agy", "executor", Label.INTERNAL)
    assert flows.EXECUTOR_CLEARANCE == Label.INTERNAL
    assert flows.can_flow(flows.tag_of(Label.INTERNAL, "t"), dest).allowed
    assert not flows.can_flow(flows.tag_of(Label.PRIVATE, "t"), dest).allowed
    assert not flows.can_flow(flows.tag_of(Label.SECRET, "t"), dest).allowed
    assert flows.destination_for_tool("external_delete_branch", {"job_id": "x"}) is None
    assert flows.executor_destination("grok").id == "executor:grok"


# --- Le letture per la Web UI (punto 7) ------------------------------------------------------------------------

def test_executors_with_a_section_not_ready_make_no_call_to_the_runner(client, fake):
    set_fields(disabled_clis=["agy"])

    res = client.get("/v1/executors")

    assert res.status_code == 200
    body = res.json()
    assert body["ready"] is False and body["runner"]["reachable"] is False and body["runner"]["error"]
    assert body["clis"] == []  # l'elenco è del runner: senza averlo mai sentito non c'è
    assert body["limits"] == {"max_parallel_total": 2, "max_parallel_per_cli": 1, "max_jobs_per_day_per_cli": 10,
                              "max_minutes_per_job": 45}
    assert fake.calls == []
    assert client.get("/v1/executors/repos").status_code == 409


def test_executors_switched_off_make_no_call_even_with_url_and_token(client, on):
    set_fields(enabled=False)
    on.calls.clear()  # salvare una sezione ne rilegge lo stato dal runner

    body = client.get("/v1/executors").json()

    assert body["ready"] is False and body["runner"]["reachable"] is False
    assert on.calls == []


def test_executors_with_the_runner_ready_show_availability_load_and_effective_limits(client, on, mgr):
    on.clis = [cli_entry("claude", "Claude Code"), cli_entry("grok", "Grok"), cli_entry("agy", "agy", available=False)]
    on.limits = {"max_parallel_total": 1, "max_parallel_per_cli": 3, "max_jobs_per_day_per_cli": 5,
                 "max_minutes_per_job": 240}
    set_fields(max_parallel_total=3, max_parallel_per_cli=2, max_jobs_per_day_per_cli=10, max_minutes_per_job=30)
    task_id, _, _ = run_task(client, on)

    body = client.get("/v1/executors").json()

    assert body["ready"] is True and body["runner"] == {"reachable": True, "error": None}
    by_id = {c["id"]: c for c in body["clis"]}
    assert (by_id["claude"]["available"], by_id["claude"]["running"], by_id["claude"]["today"]) == (True, 1, 1)
    assert (by_id["agy"]["available"], by_id["grok"]["available"]) == (False, True)
    # Il tetto della macchina è quello vero: il limite effettivo è il più basso dei due
    assert body["limits"] == {"max_parallel_total": 1, "max_parallel_per_cli": 2, "max_jobs_per_day_per_cli": 5,
                              "max_minutes_per_job": 30}


def test_executors_say_when_the_runner_is_down(client, on, mgr):
    on.down = True

    body = client.get("/v1/executors").json()

    assert body["ready"] is True and body["runner"]["reachable"] is False and body["runner"]["error"]
    assert all(c["available"] is False for c in body["clis"])


def test_the_repos_are_those_of_the_runner(client, on):
    res = client.get("/v1/executors/repos")

    assert res.status_code == 200 and res.json() == {"repos": on.repos}
    on.down = True
    res = client.get("/v1/executors/repos")
    assert res.status_code == 502 and detail(res)["code"] == "runner_unreachable"
    set_fields(enabled=False)
    res = client.get("/v1/executors/repos")
    assert res.status_code == 409 and detail(res)["code"] == "executors_disabled"


# --- I dati (punto 3) ----------------------------------------------------------------------------------

def test_an_old_database_gets_the_new_columns(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with sqlite3.connect(settings.tasks_db_path) as conn:
        conn.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, origin_channel TEXT, "
                     "origin_chat TEXT, request TEXT NOT NULL, mode TEXT NOT NULL, options_json TEXT NOT NULL, "
                     "provider TEXT, status TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0, "
                     "status_reason TEXT, tag_json TEXT, result_message_id TEXT, created_at TEXT NOT NULL, "
                     "started_at TEXT, finished_at TEXT, reverted_at TEXT)")
        conn.execute("INSERT INTO tasks (task_id, thread_id, request, mode, options_json, status, created_at) "
                     "VALUES ('tsk_old', 't', 'r', 'act', '{}', 'completed', '2026-11-01T10:00:00+00:00')")

    store.init_db()
    store.init_db()  # idempotente

    old = store.get("tsk_old")
    assert (old["executor"], old["repo"], old["job_id"]) == (None, None, None)
    new = store.create("t", "r", "act", {}, None, None, executor="grok", repo=REPO)
    assert store.update(new["task_id"], job_id="abc")["job_id"] == "abc"
    summary = store.summary(store.get(new["task_id"]))
    assert (summary["executor"], summary["repo"], summary["external"]) == ("grok", REPO, None)
