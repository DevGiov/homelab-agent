"""Which model a job of a CLI with `local` uses (T7_4_CONTRACT 4.1). The model server is a stand-in in a thread that answers
`GET /v1/models` and `GET /running` like llama-swap; no real server is ever asked."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import OpenWorkplace, starts, submit, wait_status, wait_until
from fastapi.testclient import TestClient

from agent_runner import models
from agent_runner.api import create_app
from agent_runner.config import parse
from agent_runner.sandbox_config import parse_model

CONFIGURED = "base-70b"
CONTEXT = 100_000


class Server:
    """The models of the server and what it has loaded; a test changes them as it goes."""

    def __init__(self) -> None:
        self.models: list[dict] = [entry(CONFIGURED), entry("big-32b", context_length=131072),
                                   entry("other-8b", context_window=65536)]
        self.running: list[dict] = []
        self.running_status = 200
        self.running_delay = 0.0
        self.paths: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.paths.append(self.path)
                if self.path == "/v1/models":
                    self.answer(200, {"object": "list", "data": outer.models})
                elif self.path == "/running":
                    time.sleep(outer.running_delay)
                    self.answer(outer.running_status, {"running": outer.running})
                else:
                    self.answer(404, {})

            def answer(self, status: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"

    def load(self, *names: str, state: str = "ready") -> None:
        self.running = [{"model": name, "state": state} for name in names]


def entry(name: str, watchdog: dict | None = None, **fields: object) -> dict:
    meta = {"meta": {"llamaswap": {"watchdog": watchdog}}} if watchdog is not None else {}
    return {"id": name, "object": "model", **meta, **fields}


@pytest.fixture
def server() -> Iterator[Server]:
    fake = Server()
    threading.Thread(target=fake.http.serve_forever, daemon=True).start()
    yield fake
    fake.http.shutdown()
    fake.http.server_close()


class Seen(OpenWorkplace):
    """Keeps what the job gave to the area and to the gateway."""

    jobs: list[tuple[dict, str | None]] = []

    async def open(self) -> None:
        name = self.gateway.model.name if self.gateway.model else None
        Seen.jobs.append(({key: value for key, value in self.area.env.items() if key.startswith("MODEL_")}, name))


@pytest.fixture
def app(make_app, server: Server, fakes: dict[str, Path]):
    Seen.jobs = []
    coder = {"name": "Coder", "wrapper": str(fakes["claude"]), "output": "json", "resume": True, "sandbox": True, "local": True}
    plain = {"name": "Plain", "wrapper": str(fakes["grok"])}

    def factory(url: str | None = None, **model: object):
        return make_app(extra={"clis": {"coder": coder, "plain": plain},
                               "model": {"url": url or server.url, "name": CONFIGURED, "context": CONTEXT, **model}},
                        workplace=Seen)

    return factory


def run(client, **extra: object) -> dict:
    return wait_status(client, submit(client, "EDIT:a.txt=1", cli="coder", **extra), "completed")


# ── the choice ─────────────────────────────────────────────────────────────────


def test_a_job_takes_the_loaded_model_and_hands_it_to_the_area_and_the_gateway(app, server: Server) -> None:
    server.load("big-32b")
    with app() as client:
        job = run(client)
        listed = client.get("/jobs").json()
    assert job["model"] == "big-32b" and listed[0]["model"] == "big-32b"
    env, gateway_model = Seen.jobs[0]
    assert gateway_model == "big-32b"
    assert (env["MODEL_NAME"], env["MODEL_CONTEXT"], env["MODEL_MAX_OUTPUT"]) == ("big-32b", "131072", "32000")


def test_the_answer_is_at_most_a_quarter_of_the_window(app, server: Server) -> None:
    server.load("other-8b")
    with app() as client:
        assert run(client)["model"] == "other-8b"
    env = Seen.jobs[0][0]
    assert (env["MODEL_CONTEXT"], env["MODEL_MAX_OUTPUT"]) == ("65536", "16384")


@pytest.mark.parametrize(("settings", "entries", "running"), [
    ({"follow_loaded": False}, [], [("big-32b", "ready")]),
    ({}, [entry("x", context_length=200_000, watchdog={"persistent": True})], [("x", "ready")]),
    ({}, [entry("x", context_length=200_000, watchdog={"gpu": "second-card"})], [("x", "ready")]),
    ({}, [entry("x", context_length=32767)], [("x", "ready")]),
    ({"min_context": 100_001}, [entry("x", context_length=100_000)], [("x", "ready")]),
    ({}, [entry("x")], [("x", "ready")]),  # nobody says its window
    ({}, [entry("x", context_length=True)], [("x", "ready")]),
    ({}, [entry("x", context_length=200_000)], [("x", "stopping")]),
    ({}, [], [("not-in-the-list", "ready")]),
    ({}, [], []),
], ids=["follow-off", "persistent", "own-card", "too-small", "under-min", "no-window", "bool-window", "stopping", "unlisted",
        "nothing-loaded"])
def test_otherwise_the_configured_model(app, server: Server, settings, entries, running) -> None:
    server.models += entries
    server.running = [{"model": name, "state": state} for name, state in running]
    with app(**settings) as client:
        assert run(client)["model"] == CONFIGURED
    assert Seen.jobs[0][0]["MODEL_CONTEXT"] == str(CONTEXT)


def test_the_window_of_the_server_wins_over_the_configured_one(app, server: Server) -> None:
    server.models[0] = entry(CONFIGURED, context_length=40_000)
    with app() as client:
        run(client)
    assert (Seen.jobs[0][0]["MODEL_CONTEXT"], Seen.jobs[0][0]["MODEL_MAX_OUTPUT"]) == ("40000", "10000")


def test_a_loaded_model_of_exactly_the_minimum_is_taken(app, server: Server) -> None:
    server.models.append(entry("x", context_length=32768))
    server.load("x")
    with app() as client:
        assert run(client)["model"] == "x"


def test_the_configured_model_without_a_declared_window_can_be_the_loaded_one(app, server: Server) -> None:
    server.load("big-32b", CONFIGURED)  # both fit: the configured one
    with app() as client:
        assert run(client)["model"] == CONFIGURED


def test_a_ready_model_before_one_still_loading_and_a_small_one_does_not_hide_it(app, server: Server) -> None:
    server.models.append(entry("tiny", watchdog={"persistent": True}))
    server.running = [{"model": "tiny", "state": "ready"}, {"model": "other-8b", "state": "starting"},
                      {"model": "big-32b", "state": "ready"}]
    with app() as client:
        assert run(client)["model"] == "big-32b"


def test_a_model_still_loading_is_taken(app, server: Server) -> None:
    server.load("big-32b", state="starting")
    with app() as client:
        assert run(client)["model"] == "big-32b"


def test_a_server_without_running_or_too_slow_means_the_configured_model(app, server: Server,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    server.load("big-32b")
    server.running_status = 404
    with app() as client:
        assert run(client)["model"] == CONFIGURED
        server.running_status, server.running_delay = 200, 1.0
        monkeypatch.setattr(models, "TIMEOUT", 0.2)
        assert run(client)["model"] == CONFIGURED


def test_a_server_that_does_not_answer_means_the_configured_model(app) -> None:
    with app(url="http://127.0.0.1:9/v1") as client:
        assert run(client)["model"] == CONFIGURED


def test_the_choice_is_made_when_the_job_starts(app, server: Server, tmp_path: Path) -> None:
    server.load("other-8b")
    with app() as client:
        first = submit(client, "SLEEP:1", cli="coder")
        wait_until(lambda: starts(tmp_path), what="first invocation")
        second = submit(client, "EDIT:b.txt=1", cli="coder")  # in the queue: one job per CLI
        assert client.get(f"/jobs/{second}").json()["model"] is None
        server.load("big-32b")
        assert wait_status(client, first, "completed")["model"] == "other-8b"
        assert wait_status(client, second, "completed")["model"] == "big-32b"


def test_a_resumed_job_keeps_its_model(app, server: Server, tmp_path: Path) -> None:
    server.load("big-32b")
    with app() as client:
        job_id = submit(client, "SLEEP:30", cli="coder")
        wait_until(lambda: starts(tmp_path), what="first invocation")
        server.load("other-8b")
        assert client.post(f"/jobs/{job_id}/notes", json={"text": "EDIT:n.txt=1"}).json()["mode"] == "interrupt"
        assert wait_status(client, job_id, "completed")["model"] == "big-32b"
    assert len(starts(tmp_path)) == 2 and len(Seen.jobs) == 1 and server.paths.count("/running") == 1


def test_a_cli_that_is_not_local_has_no_model_and_asks_nothing(app, server: Server) -> None:
    server.load("big-32b")
    with app() as client:
        job = wait_status(client, submit(client, "EDIT:a.txt=1", cli="plain"), "completed")
    assert job["model"] is None and server.paths == [] and Seen.jobs == [({}, None)]


# ── a job that asks for a model ────────────────────────────────────────────────


def test_the_model_a_job_asks_for_wins_over_the_loaded_one(app, server: Server) -> None:
    server.load("big-32b")
    with app() as client:
        assert run(client, model="other-8b")["model"] == "other-8b"
    assert Seen.jobs[0][1] == "other-8b" and Seen.jobs[0][0]["MODEL_CONTEXT"] == "65536"


def test_an_asked_model_without_a_window_gets_the_minimum(app, server: Server) -> None:
    server.models.append(entry("x"))
    with app(min_context=40_000) as client:
        assert run(client, model="x")["model"] == "x"
    assert (Seen.jobs[0][0]["MODEL_CONTEXT"], Seen.jobs[0][0]["MODEL_MAX_OUTPUT"]) == ("40000", "10000")


@pytest.mark.parametrize(("cli", "model", "status", "code"), [
    ("coder", "nope", 422, "unknown_model"),
    ("coder", "embed", 422, "model_not_usable"),
    ("coder", "short", 422, "model_not_usable"),
    ("plain", CONFIGURED, 422, "model_unsupported"),
])
def test_a_model_a_job_cannot_ask_for(app, server: Server, cli, model, status, code) -> None:
    server.models += [entry("embed", watchdog={"persistent": True}), entry("short", context_length=4096)]
    with app() as client:
        answer = client.post("/jobs", json={"cli": cli, "repo": "proj", "brief": "x", "model": model})
        assert (answer.status_code, answer.json()["detail"]["code"]) == (status, code)
        assert client.get("/jobs").json() == []


def test_without_the_list_only_the_configured_model_can_be_asked(app) -> None:
    with app(url="http://127.0.0.1:9/v1") as client:
        answer = client.post("/jobs", json={"cli": "coder", "repo": "proj", "brief": "x", "model": "big-32b"})
        assert (answer.status_code, answer.json()["detail"]["code"]) == (503, "models_unavailable")
        assert run(client, model=CONFIGURED)["model"] == CONFIGURED


# ── GET /models ────────────────────────────────────────────────────────────────


def test_the_list_of_the_models_a_job_can_use(app, server: Server) -> None:
    server.models += [entry("embed", context_length=200_000, watchdog={"persistent": True}),
                      entry("short", context_length=4096), entry("x")]
    server.load("embed", "other-8b")
    with app() as client:
        body = client.get("/models").json()
        assert client.get("/models", headers={"X-Runner-Token": "no"}).status_code == 401
    assert body == {"default": "other-8b", "in_use": "other-8b", "models": [
        {"name": "other-8b", "context": 65536, "loaded": True, "configured": False},
        {"name": CONFIGURED, "context": CONTEXT, "loaded": False, "configured": True},
        {"name": "big-32b", "context": 131072, "loaded": False, "configured": False},
        {"name": "x", "context": 32768, "loaded": False, "configured": False},
    ]}


def test_a_loaded_model_that_does_not_fit_is_still_the_one_in_use(app, server: Server) -> None:
    server.models.append(entry("short", context_length=4096))
    server.load("short")
    with app() as client:
        body = client.get("/models").json()
    assert (body["default"], body["in_use"]) == (CONFIGURED, "short")
    assert "short" not in [model["name"] for model in body["models"]]


def test_the_list_without_a_server(app) -> None:
    with app(url="http://127.0.0.1:9/v1") as client:
        answer = client.get("/models")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (503, "models_unavailable")


def test_without_a_model_table_the_list_is_empty(tmp_path: Path, workspace: Path) -> None:
    (tmp_path / "secret").write_text("x" * 20)
    config = parse({"workspace_root": str(workspace), "data_dir": str(tmp_path / "d"), "token_file": str(tmp_path / "secret"),
                    "clis": {"plain": {"name": "Plain", "wrapper": "/bin/true"}}})
    with TestClient(create_app(config, OpenWorkplace)) as client:
        answer = client.get("/models", headers={"X-Runner-Token": "x" * 20})
    assert answer.json() == {"models": [], "default": None, "in_use": None}


# ── the configuration ──────────────────────────────────────────────────────────


def test_the_two_keys_of_the_table() -> None:
    table = {"url": "http://x:8080/v1", "name": "m", "context": 1}
    assert (parse_model(table).follow_loaded, parse_model(table).min_context) == (True, 32768)
    read = parse_model({**table, "follow_loaded": False, "min_context": 5})
    assert (read.follow_loaded, read.min_context) == (False, 5)


@pytest.mark.parametrize("keys", [{"follow_loaded": "yes"}, {"follow_loaded": 1}, {"min_context": 0}, {"min_context": "8"}])
def test_bad_values_of_the_two_keys(keys: dict) -> None:
    with pytest.raises(ValueError, match="model\\."):
        parse_model({"url": "http://x:8080/v1", "name": "m", "context": 1, **keys})


# ── the window of a profile that does not declare it ───────────────────────────


@pytest.mark.parametrize(("command", "window"), [
    ("/opt/llama-server --port 1 -m /m/a-c 4096.gguf -c 65536 --jinja", 65536),
    ("llama-server --ctx-size=131072 --parallel 2", 65536),
    ("llama-server -c 0", None), ("llama-server --cache-ram 4096 -ctk q8_0", None), ("ssh host start", None), (None, None)])
def test_the_window_is_read_from_the_command(command: str | None, window: int | None) -> None:
    assert models.window_of(command) == window


def test_a_loaded_profile_without_a_declared_window_is_followed(app, server: Server) -> None:
    server.models.append(entry("quiet-30b"))
    server.running = [{"model": "quiet-30b", "state": "ready", "cmd": "llama-server -c 49152 --jinja"}]
    with app() as client:
        assert client.get("/models").json()["default"] == "quiet-30b"
        server.running[0]["cmd"] = "llama-server -c 8192"  # too small for a job
        assert client.get("/models").json()["default"] == CONFIGURED


@pytest.mark.parametrize("said", [{"type": "peer"}, {"peerID": "cloud"}])
def test_a_model_of_somebody_else_is_not_offered(app, server: Server, said: dict) -> None:
    server.models.append({**entry("cloud-1t", context_length=200_000), "meta": {"llamaswap": said}})
    server.load("cloud-1t")
    with app() as client:
        said = client.get("/models").json()
        assert said["default"] == CONFIGURED and "cloud-1t" not in [m["name"] for m in said["models"]]
        assert client.post("/jobs", json={"cli": "coder", "repo": "proj", "brief": "x", "model": "cloud-1t"}).status_code == 422
