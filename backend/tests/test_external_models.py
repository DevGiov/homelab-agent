# ruff: noqa: F401, F811
# Le fixture dei task esterni e dei progetti si importano per nome: pytest le trova nel modulo
"""Il modello di un lavoro di una CLI con il modello in casa (docs/tasks/T7_4_CONTRACT.md, 4.1; T7_1_CONTRACT 3.3): si
chiede da «Nuovo lavoro esterno» e da «Continua», va al runner, e il risultato dice quale è stato usato. Il runner è quello
finto di test_projects; nessuna chiamata a un modello."""
import sqlite3

import pytest
from test_external_t7 import add_local, answer, create, finish
from test_projects import ProjectsRunner, _clean_projects, err, fake, new_project, on
from test_projects_t7 import card_of, done, job_of, project
from test_tasks_external import REPO, _clean_settings, _until, client, mgr, post, set_fields

from app.core.config import settings
from app.tasks import store

MODELS = {"models": [{"name": "big-32b", "context": 131072, "loaded": True, "configured": False},
                     {"name": "base-70b", "context": 65536, "loaded": False, "configured": True}],
          "default": "big-32b", "in_use": "big-32b"}


def job_bodies(fake):
    return [body for _, _, body in fake.calls_to("POST", "/jobs")]


def test_the_model_asked_for_is_stored_sent_and_said_at_the_end(client, on, mgr):
    cli = add_local(on)

    task_id, thread_id = create(client, cli=cli, model="  base-70b ")

    assert store.get(task_id)["model"] == "base-70b"
    assert job_of(on, task_id)
    assert job_bodies(on)[0]["model"] == "base-70b"
    assert client.get(f"/v1/tasks/{task_id}").json()["model"] == "base-70b"
    on.job_for(task_id)["model"] = "base-70b"
    text = answer(on, mgr, task_id, thread_id)
    assert "ha finito su `progetti/agent-projects` in 1 min 5 s, con il modello `base-70b`." in text
    assert client.get(f"/v1/tasks/{task_id}").json()["external"]["model"] == "base-70b"


def test_without_a_model_the_runner_chooses_and_the_result_says_which(client, on, mgr):
    cli = add_local(on)

    task_id, thread_id = create(client, cli=cli, model="   ")

    assert job_of(on, task_id) and "model" not in job_bodies(on)[0]
    assert store.get(task_id)["model"] is None
    on.job_for(task_id)["model"] = "big-32b"  # la scelta del runner
    assert "con il modello `big-32b`." in answer(on, mgr, task_id, thread_id)
    view = client.get(f"/v1/tasks/{task_id}").json()
    assert (view["model"], view["external"]["model"]) == (None, "big-32b")


def test_a_job_without_a_model_says_nothing_of_it(client, on, mgr):
    task_id, thread_id = create(client)

    assert "con il modello" not in answer(on, mgr, task_id, thread_id)


@pytest.mark.parametrize(("cli", "model", "code"), [
    ("claude", "base-70b", "model_unsupported"),
    ("opencode", "x" * 201, "bad_model"),
    ("opencode", "a\nb", "bad_model"),
])
def test_a_model_that_cannot_be_asked_creates_nothing(client, on, mgr, cli, model, code):
    add_local(on)

    res = post(client, cli=cli, model=model)

    assert (res.status_code, res.json()["detail"]["code"]) == (422, code)
    assert [t for t in store.list_tasks("all") if t["executor"]] == [] and not job_bodies(on)


def test_a_project_continues_with_the_asked_model_and_its_card_says_the_used_one(client, on, mgr):
    cli = add_local(on)
    slug = project(client)

    res = client.post(f"/v1/projects/{slug}/continue", json={"cli": cli, "model": "base-70b"})

    assert res.status_code == 201, res.text
    task_id = res.json()["task_id"]
    assert res.json()["model"] == "base-70b"
    job_of(on, task_id)["model"] = "base-70b"
    assert job_bodies(on)[0]["model"] == "base-70b"
    done(mgr, on, task_id)
    assert "da OpenCode (modello base-70b): test passati" in card_of(on, slug).section("Storia")


def test_continuing_with_another_cli_refuses_a_model(client, on, mgr):
    slug = project(client)

    res = client.post(f"/v1/projects/{slug}/continue", json={"cli": "claude", "model": "base-70b"})

    assert (res.status_code, res.json()["detail"]["code"]) == (422, "model_unsupported")


def test_the_list_of_the_models_is_the_runners(client, on):
    on.models = MODELS

    assert client.get("/v1/executors/models").json() == {**MODELS, "reason": None}


def test_without_the_runner_the_list_is_empty_and_says_why(client, on):
    on.models = MODELS
    empty = {"models": [], "default": None, "in_use": None}

    on.models_error = (503, "models_unavailable")
    body = client.get("/v1/executors/models").json()
    assert body == {**empty, "reason": "errore models_unavailable"}
    on.down = True
    body = client.get("/v1/executors/models").json()
    assert {**body, "reason": ""} == {**empty, "reason": ""} and "non risponde" in body["reason"]


def test_switched_off_the_list_does_not_ask_the_runner(client, fake):
    body = client.get("/v1/executors/models").json()

    assert body["models"] == [] and "non sono attivi" in body["reason"] and not fake.calls


def test_a_database_of_before_gets_the_column(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    store.init_db()
    with sqlite3.connect(settings.tasks_db_path) as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN model")

    store.init_db()

    task = store.create("thread_1", "x", "act", {}, None, None, executor="opencode", repo=REPO, model="base-70b")
    assert task["model"] == "base-70b"
