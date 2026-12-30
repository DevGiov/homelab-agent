"""Il ruolo ospite (docs/users/U3_GUEST_CONTRACT.md): un ospite non legge, non trova e non altera niente dell'amministratore."""
import asyncio
import contextvars
import dataclasses
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import date, timedelta

import pytest
from fastapi.routing import APIWebSocketRoute

from app.agent import guest_gate, mode_router, tool_groups
from app.agent.agent_loop import AgentLoop
from app.agent.nodes.retrieve_memory import retrieve_memory_node
from app.agent.stream_session import StreamSession, create_session, current_session_var, remove_session
from app.api import agent_runner, guest_runner
from app.api.deps import limiter
from app.channels import call
from app.core import runtime_settings
from app.core.config import settings
from app.llm import providers
from app.llm import roles as llm_roles
from app.llm.providers import CloudOpenAIProvider, LLMUnavailableError, OpenAICompatProvider
from app.memory import episodes, facts, incognito_store, procedures, profile, thread_store
from app.projects import execution as project_execution
from app.registry import web_search_service
from app.registry.manager import get_registry_manager
from app.security import approvals, audit_log, flows, network
from app.security.flows import Label
from app.tasks import gate
from app.users import auth, passwords, roles, store, throttle
from tests.test_login import KEY, OPEN, OTHER_KEYS, PASSWORD, _routes, browser, login

MARK = "parolaunica-ospite-7431"
ANSWER = "Domani sereno."


class Model(OpenAICompatProvider):
    """Il modello di casa: al router risponde JSON, al turno risponde `answer` o le chiamate di tool in coda."""

    def __init__(self, name="casa", url="http://localhost:1/v1", clearance=Label.PRIVATE):
        super().__init__(url, "modello-di-prova", name=name)
        self.clearance = clearance
        self.calls = []
        self.answer = ANSWER
        self.search = False
        self.tool_calls = []
        self.fail = False
        self.hold = None  # un Event: le risposte degli ospiti aspettano lì
        self.entered = threading.Event()

    def supports_tools(self, model=None):
        return True

    def accepts_images(self, model=None):
        return False

    def list_models(self):
        return ["modello-di-prova"]

    def list_models_with_details(self):
        return [{"id": "modello-di-prova"}]

    def health(self):
        return True

    def _chat(self, messages, *, model=None, max_tokens=4096, reasoning=None, stream_callback=None, json_mode=False,
              json_schema=None, tools=None, tool_choice=None):
        self.calls.append({"text": json.dumps(messages, ensure_ascii=False, default=str), "tools": tools,
                           "max_tokens": max_tokens, "background": gate.background_var.get() is not None,
                           "guest": roles.current() is not None, "json": bool(json_mode or json_schema)})
        if json_mode or json_schema:
            return self._reply(json.dumps({"mode": "act", "web_search_needed": self.search, "difficulty": "easy",
                                           "web_search_query": "meteo domani" if self.search else None}))
        if self.fail:
            return {**self._reply(""), "error": f"errore interno {MARK}", "error_kind": "server_error"}
        if self.hold is not None and roles.current() is not None:
            self.entered.set()
            sess = current_session_var.get()
            while not self.hold.wait(0.02) and not (sess is not None and sess.is_stopped()):
                pass
        if self.tool_calls and tools:
            name, arguments = self.tool_calls.pop(0)
            return {**self._reply(""), "tool_calls": [{"id": f"c{len(self.calls)}", "name": name,
                                                       "arguments": json.dumps(arguments)}]}
        if stream_callback:
            stream_callback({"type": "content", "delta": self.answer})
        return self._reply(self.answer)

    @staticmethod
    def _reply(content):
        return {"content": content, "reasoning_content": "", "metrics": {}}


@pytest.fixture(autouse=True)
def installation(tmp_path, monkeypatch):
    monkeypatch.setattr(type(settings), "users_db_path", property(lambda self: str(tmp_path / "users.db")))
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    monkeypatch.setattr(passwords, "_N", 2 ** 4)
    passwords.nobody.cache_clear()
    throttle.reset()
    limiter.reset()
    store.init_db()
    incognito_store.clear()
    monkeypatch.setattr(guest_gate, "_current", None)
    yield tmp_path
    previous = guest_gate.current()
    if previous is not None:
        previous.stop()
        _wait(lambda: not agent_runner.thread_has_active_turn(previous.thread_id))
    passwords.nobody.cache_clear()
    throttle.reset()
    limiter.reset()


@pytest.fixture
def model():
    fake = Model()
    providers.register_provider(fake)
    providers.set_provider_settings("casa", "casa")
    yield fake
    if fake.hold is not None:
        fake.hold.set()


@pytest.fixture
def owner():
    client = browser()
    res = client.post("/v1/auth/setup", json={"name": "Zebedeo", "password": PASSWORD}, headers={"X-API-Key": KEY})
    assert res.status_code == 201
    return client


def invite(owner, name="Ospite", days=7):
    res = owner.post("/v1/auth/users", json={"name": name, "password": PASSWORD, "expires_in_days": days})
    assert res.status_code == 201, res.text
    return res.json()["user"]["id"]


def enter(name="Ospite"):
    client = browser()
    res = login(client, name=name)
    assert res.status_code == 200, res.text
    return client


@pytest.fixture
def guest(owner):
    invite(owner)
    return enter()


def events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ") and line != "data: [DONE]"]


def ask(client, text="Che tempo farà domani?", **body):
    res = client.post("/v1/guest/message", json={"text": text, **body})
    assert res.status_code == 200, res.text
    assert res.text.rstrip().endswith("data: [DONE]")
    return events(res.text)


def code(res):
    return res.json()["detail"]["code"]


def _wait(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condizione non raggiunta"
        time.sleep(0.02)


class Background:
    """Il turno di un ospite in un thread a parte, mentre il test fa altro."""

    def __init__(self, client, model, text="Ciao"):
        model.hold = model.hold or threading.Event()
        model.entered.clear()
        self.events = None
        self.thread = threading.Thread(target=lambda: setattr(self, "events", ask(client, text)), daemon=True)
        self.thread.start()
        assert model.entered.wait(5), "il turno dell'ospite non è arrivato al modello"

    def ended(self, seconds=5.0):
        self.thread.join(seconds)
        assert not self.thread.is_alive(), "lo stream non si è fermato"
        return self.events


def session_of(client):
    return store.session_user(client.cookies["agent_session"])[1]  # `me` a un ospite non lo dice


def user_row(user_id, **values):
    with sqlite3.connect(settings.users_db_path) as conn:
        for column, value in values.items():
            conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (value, user_id))


# --- 1. Utenti e ruoli ---

def test_the_guest_knows_its_role(owner, guest):
    assert guest.get("/v1/auth/me").json()["role"] == "guest"
    assert owner.get("/v1/auth/me").json()["role"] == "admin"
    assert roles.GUEST.tools == {"web_search": "free"}
    assert (roles.GUEST.turns_per_day, roles.GUEST.turn_seconds, roles.GUEST.max_input_chars) == (30, 120, 2000)


def test_the_users_of_before_are_admins(tmp_path):
    os.remove(settings.users_db_path)
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
                     "password_hash TEXT NOT NULL, created_at TEXT NOT NULL, password_changed_at TEXT NOT NULL)")
        conn.execute("INSERT INTO users VALUES ('u1', 'Ada', 'x', '2026-01-01', '2026-01-01')")
    store.init_db()
    user = store.by_id("u1")
    assert user.role == "admin" and user.expires_at is None


def test_an_unknown_role_is_a_guest(owner, model):
    user_id = invite(owner, "Nuovo")
    client = enter("Nuovo")
    user_row(user_id, role="capo")
    assert client.get("/v1/auth/me").json()["role"] == "guest"
    assert client.get("/v1/threads").status_code == 403


def test_an_expired_guest_does_not_enter_and_its_sessions_close(owner, guest):
    user_id = store.list_users()[1].id
    sid = session_of(guest)
    assert store.session_open(sid)
    user_row(user_id, expires_at="2020-01-01T00:00:00+00:00")
    assert auth.Caller(store.by_id(user_id), session_id=sid).revoked()
    assert not store.session_open(sid)
    assert guest.get("/v1/guest").status_code == 401
    assert code(login(browser(), name="Ospite")) == "wrong_credentials"


def test_an_expired_guest_is_turned_away_at_the_request(owner, guest):
    user_row(store.list_users()[1].id, expires_at="2020-01-01T00:00:00+00:00")
    assert code(guest.get("/v1/guest")) == "login_required"


def test_an_admin_never_expires(owner):
    user_row(store.list_users()[0].id, expires_at="2020-01-01T00:00:00+00:00")
    assert owner.get("/v1/threads").status_code == 200


def test_a_guest_has_no_named_keys(owner):
    user_id = invite(owner)
    with pytest.raises(store.NotAllowed):
        store.create_key(user_id, "telefono")
    # Nemmeno una chiave nata quando non era un ospite
    user_row(user_id, role="admin")
    _, key = store.create_key(user_id, "telefono")
    user_row(user_id, role="guest")
    assert store.key_user(key) is None
    assert browser().get("/v1/guest", headers={"X-API-Key": key}).status_code == 401


# --- 2. Negato se non dichiarato ---

def test_every_route_refuses_a_guest(owner, guest):
    """Una route nuova è chiusa agli ospiti da sola: si apre solo se sta in questo elenco."""
    open_to_guests = OPEN | {"/v1/auth/me", "/v1/auth/logout", "/v1/guest", "/v1/guest/message", "/v1/guest/stop",
                             "/v1/guest/chat", "/v1/guest/chats", "/v1/guest/chats/{chat_id}", "/v1/guest/requests",
                             "/v1/guest/telegram"}
    checked = 0
    for route in _routes():
        if route.path in open_to_guests:
            continue
        path = route.path
        for name in route.param_convertors:
            path = path.replace("{%s}" % name, "x").replace("{%s:path}" % name, "x")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            res = guest.request(method, path)
            if route.path in OTHER_KEYS:
                assert res.status_code in (401, 404), (method, route.path, res.status_code)
            else:
                assert res.status_code == 403 and code(res) == "not_allowed", (method, route.path, res.status_code)
            checked += 1
    assert checked > 150
    assert {r.path for r in _routes(kind=APIWebSocketRoute)} == {"/v1/voice/call", "/v1/devices/call"}


def test_a_guest_cannot_start_a_call(guest, monkeypatch):
    from app.api.routes import voice
    monkeypatch.setattr(voice, "unable", lambda *a: "entrato")
    with guest.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start"})
        assert ws.receive_json()["message"] == auth.NOT_ALLOWED


def test_the_guest_routes_are_only_for_guests(owner, guest):
    assert code(owner.get("/v1/guest")) == "not_a_guest"
    assert code(owner.post("/v1/guest/message", json={"text": "ciao"})) == "not_a_guest"
    assert browser().get("/v1/guest").status_code == 401
    foreign = browser(Origin="https://altrove.example", Cookie=f"{auth.COOKIE}={guest.cookies[auth.COOKIE]}")
    assert code(foreign.post("/v1/guest/message", json={"text": "ciao"})) == "foreign_origin"


def test_login_required_with_no_users_opens_nothing_to_guests(monkeypatch):
    monkeypatch.setattr(settings, "login_required", True)
    client = browser(**{"X-API-Key": KEY})
    for method, path in [("GET", "/v1/guest"), ("POST", "/v1/guest/message"), ("DELETE", "/v1/guest/chat"),
                         ("GET", "/v1/threads"), ("GET", "/v1/auth/users")]:
        assert client.request(method, path).status_code == 401, path


def test_before_the_first_user_there_are_no_guests():
    client = browser(**{"X-API-Key": KEY})
    assert code(client.get("/v1/guest")) == "no_login"
    assert code(client.get("/v1/auth/users")) == "no_login"


def test_a_guest_can_leave(guest):
    token = guest.cookies[auth.COOKIE]
    assert guest.post("/v1/auth/logout").status_code == 204
    assert browser(Cookie=f"{auth.COOKIE}={token}").get("/v1/guest").status_code == 401


# --- 3. Le route dell'ospite ---

def test_what_a_guest_sees(owner, guest, monkeypatch):
    status = guest.get("/v1/guest").json()
    assert set(status) == {"name", "assistant_name", "turns_left", "turns_per_day", "expires_at", "busy", "role_label",
                           "max_input_chars", "keep_days", "tools", "telegram"}
    assert status["telegram"]["allowed"] is False and code(guest.post("/v1/guest/telegram")) == "not_allowed"
    assert status["tools"] == [{"title": "Cerca sul web", "access": "free"}] and status["keep_days"] == 0
    assert (status["name"], status["turns_left"], status["turns_per_day"], status["busy"]) == ("Ospite", 30, 30, False)
    assert status["expires_at"]


def test_a_turn_answers_and_shows_only_the_answer(guest, model):
    out = ask(guest)
    assert [e["type"] for e in out] == ["content", "final"]
    assert out[0] == {"type": "content", "delta": ANSWER}
    assert out[-1] == {"type": "final", "response": {"response": ANSWER}}
    assert guest.get("/v1/guest").json()["turns_left"] == 29


def test_the_search_shows_only_its_name(guest, model, monkeypatch):
    from app.registry import web_search
    seen = []

    def search(query, count=8, **kwargs):
        seen.append(query)
        return {"success": True, "query": query, "provider_used": "Prova", "latency_ms": 1, "summary_text": "Sereno.",
                "sources": [{"title": "Meteo", "url": "https://esempio.org/meteo", "snippet": "sereno"}]}

    monkeypatch.setattr(web_search, "execute_search", search)
    model.search = True
    model.tool_calls = [("web_search", {"query": "meteo settimana"})]
    out = ask(guest)
    assert seen == ["meteo domani", "meteo settimana"]
    assert [e for e in out if e["type"] == "step"] == [{"type": "step", "tool": "web_search", "title": "Cerca sul web"}] * 2
    assert {e["type"] for e in out} <= {"step", "content", "content_reset", "final"}
    assert out[-1]["response"] == {"response": ANSWER}


def test_a_failure_says_nothing_of_itself(guest, model):
    model.fail = True
    out = ask(guest)
    assert out[-1] == {"type": "error", "error": guest_runner.FAILED_MESSAGE}
    assert MARK not in json.dumps(out)


def test_an_event_nobody_declared_does_not_pass():
    for event in [{"type": "reasoning", "delta": MARK}, {"type": "metrics", "metrics": {}}, {"type": "mode", "mode": "act"},
                  {"type": "provider_fallback", "from": "a", "to": "b"}, {"type": "approval_required", "request_id": "x"},
                  {"type": "plan"}, {"type": "progress", "text": MARK}, {"type": "model_loading", "model": MARK},
                  {"type": "step", "phase": "start", "tool": "exec_lxc_command"},
                  {"type": "step", "phase": "end", "tool": "web_search", "result": MARK}]:
        assert guest_runner._visible(event) is None, event
    assert guest_runner._visible({"type": "content", "delta": "a", "model": MARK}) == {"type": "content", "delta": "a"}
    assert guest_runner._visible({"type": "final", "response": {"response": "[Mode: ASK]\nciao", "model": MARK}}) == {
        "type": "final", "response": {"response": "ciao"}}
    assert guest_runner._visible({"type": "error", "error": MARK}) == {"type": "error", "error": guest_runner.FAILED_MESSAGE}


@pytest.mark.parametrize("extra", [{"thread_id": "thread_1"}, {"images": []}, {"provider": "altro"}, {"model": "x"},
                                   {"security_mode": "dangerous"}, {"incognito": False}])
def test_a_guest_chooses_nothing_but_the_text(guest, model, extra):
    res = guest.post("/v1/guest/message", json={"text": "ciao", **extra})
    assert res.status_code == 422
    assert not model.calls and guest.get("/v1/guest").json()["turns_left"] == 30


@pytest.mark.parametrize("text", ["", "   ", "a" * 2001])
def test_the_text_has_a_limit(guest, model, text):
    assert guest.post("/v1/guest/message", json={"text": text}).status_code == 422
    assert not model.calls


def test_the_conversation_is_the_sessions_own_and_stays_in_memory(owner, guest, model, installation, caplog):
    second_tab = enter()
    caplog.set_level(logging.DEBUG)
    ask(guest, f"Ricorda {MARK}")
    assert MARK not in caplog.text
    thread_id = f"guest-{session_of(guest)}"
    assert [m["content"] for m in incognito_store.history(thread_id)] == [f"Ricorda {MARK}", ANSWER]
    model.calls.clear()
    ask(second_tab, "Che cosa ho detto?")
    assert not any(MARK in c["text"] for c in model.calls)
    assert not thread_store.get_thread_messages(thread_id)
    assert thread_id not in owner.get("/v1/threads").text
    # Nessun file dei dati porta ciò che l'ospite ha scritto
    for folder in (settings.data_dir, str(installation)):
        for root, _, files in os.walk(folder):
            for name in files:
                with open(os.path.join(root, name), "rb") as f:
                    assert MARK.encode() not in f.read(), name


def test_the_conversation_goes_on_and_can_be_forgotten(guest, model):
    ask(guest, f"Ricorda {MARK}")
    model.calls.clear()
    ask(guest, "Che cosa ho detto?", keep=2)
    assert any(MARK in c["text"] for c in model.calls)
    thread_id = f"guest-{session_of(guest)}"
    assert guest.delete("/v1/guest/chat").status_code == 204
    assert not incognito_store.has(thread_id)
    model.calls.clear()
    ask(guest, "E adesso?", keep=4)
    assert not any(MARK in c["text"] for c in model.calls)


def test_logout_and_a_new_password_forget_the_conversation(owner, guest, model):
    ask(guest)
    first = f"guest-{session_of(guest)}"
    assert incognito_store.has(first)
    guest.post("/v1/auth/logout")
    assert not incognito_store.has(first)

    again = enter()
    ask(again)
    second = f"guest-{session_of(again)}"
    user_id = store.list_users()[1].id
    assert owner.post(f"/v1/auth/users/{user_id}/password", json={"password": PASSWORD + "!"}).status_code == 204
    assert not incognito_store.has(second)
    assert again.get("/v1/guest").status_code == 401


def test_only_a_local_model_serves_guests(owner, guest, model):
    remote = Model("lontano", "https://esempio.org/v1", Label.PRIVATE)
    proxy = Model("proxy", "http://localhost:1/v1", Label.INTERNAL)
    for fake in (remote, proxy):
        providers.register_provider(fake)
        providers.set_provider_settings(fake.name, "casa")
        assert code(guest.post("/v1/guest/message", json={"text": "ciao"})) == "no_local_model"
        assert not fake.calls
    providers.set_provider_settings("manca", "casa")
    assert code(guest.post("/v1/guest/message", json={"text": "ciao"})) == "no_local_model"
    assert not model.calls and guest.get("/v1/guest").json()["turns_left"] == 30


def test_what_counts_as_in_house():
    assert Model().in_house()
    assert Model(url="http://10.1.2.3:8080/v1").in_house()
    assert not Model(url="https://esempio.org/v1").in_house()
    assert not Model(clearance=Label.INTERNAL).in_house()
    cloud = CloudOpenAIProvider("http://localhost:1/v1", ["m"], "nuvola", api_key="k")
    cloud.clearance = Label.PRIVATE  # un servizio a pagamento resta tale anche dietro un indirizzo di casa
    assert not cloud.in_house()


def test_no_call_of_a_guest_turn_leaves_the_house(model):
    """Vale per ogni chiamata, anche dei ripieghi e dei modelli dei ruoli, non solo per il provider del turno."""
    remote = Model("lontano", "https://esempio.org/v1", Label.PRIVATE)
    tag = flows.PUBLIC_TAG
    with roles.run_as(roles.GUEST, "Ospite"):
        with pytest.raises(LLMUnavailableError):
            remote.chat([{"role": "user", "content": "ciao"}], tag=tag, role=llm_roles.ANSWER)
        model.chat([{"role": "user", "content": "ciao"}], tag=tag, role=llm_roles.ANSWER, max_tokens=100_000)
        stopped = gate.background_var.set(lambda: True)
        try:
            res = model.chat([{"role": "user", "content": "ancora"}], tag=tag, role=llm_roles.ANSWER)
        finally:
            gate.background_var.reset(stopped)
    assert not remote.calls and len(model.calls) == 1 and res["error"]
    assert model.calls[0]["max_tokens"] == roles.GUEST.max_answer_tokens


def test_the_quota_of_the_day(guest, model, monkeypatch):
    monkeypatch.setattr(roles, "GUEST", dataclasses.replace(roles.GUEST, turns_per_day=2))
    ask(guest)
    ask(guest)
    res = guest.post("/v1/guest/message", json={"text": "ancora"})
    assert res.status_code == 429 and code(res) == "quota"
    assert guest.get("/v1/guest").json()["turns_left"] == 0
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    monkeypatch.setattr(store, "_today", lambda: tomorrow)
    assert guest.get("/v1/guest").json()["turns_left"] == 2
    ask(guest)


def test_the_quota_is_checked_and_counted_together(owner):
    user_id = invite(owner)
    results, ready = [], threading.Barrier(20)

    def take():
        ready.wait()
        results.append(store.take_turn(user_id, 5))

    threads = [threading.Thread(target=take) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 5 and store.turns_used(user_id) == 5
    assert not store.take_turn(invite(owner, "Bea"), 0)


def test_one_guest_at_a_time(owner, guest, model):
    invite(owner, "Bea")
    other = enter("Bea")
    turn = Background(guest, model)
    res = other.post("/v1/guest/message", json={"text": "tocca a me"})
    assert res.status_code == 409 and code(res) == "busy"
    assert other.get("/v1/guest").json() | {"busy": True} == other.get("/v1/guest").json()
    assert other.get("/v1/guest").json()["turns_left"] == 30
    # Nessuno ferma il turno di un altro
    assert other.post("/v1/guest/stop").status_code == 204 and turn.thread.is_alive()
    model.hold.set()
    assert turn.ended()[-1]["type"] == "final"
    _wait(lambda: not guest_runner.busy())
    model.hold = None
    ask(other)


def test_no_guest_starts_while_the_admin_works_or_a_call_is_on(guest, model, monkeypatch):
    admin = create_session("conversazione-dell-amministratore")
    try:
        assert code(guest.post("/v1/guest/message", json={"text": "ciao"})) == "busy"
    finally:
        remove_session(admin.thread_id)
    monkeypatch.setattr(call, "_live", {"web": object()})
    assert code(guest.post("/v1/guest/message", json={"text": "ciao"})) == "busy"
    assert not model.calls


def test_the_admin_never_waits_for_a_guest(owner, guest, model):
    turn = Background(guest, model)
    assert model.calls[-1]["background"]  # il modello di casa gli dà la precedenza più bassa
    res = owner.post("/v1/chat", json={"input": "e io?", "force_mode": "chat"})
    assert res.status_code == 200 and ANSWER in res.json()["response"]
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.BUSY_MESSAGE}


def test_a_call_stops_the_guest(guest, model, monkeypatch):
    turn = Background(guest, model)

    class Socket:
        async def send_json(self, data):
            pass

        async def close(self):
            pass

    class Call:
        socket = Socket()
        profile = call.CallProfile(revoked=lambda: None)

        async def run(self):
            return "fine"

    monkeypatch.setattr(call, "_live", {})
    guest_gate.current().guest_alongside = model.default_model  # nemmeno chi può lavorare insieme all'amministratore resta
    asyncio.run(call.serve(Call(), "web"))
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.BUSY_MESSAGE}


def test_a_guest_stops_its_own_turn(guest, model):
    turn = Background(guest, model)
    assert guest.post("/v1/guest/stop").status_code == 204
    assert turn.ended()[-1]["type"] == "final"


def test_deleting_the_user_stops_the_stream(owner, guest, model):
    thread_id = f"guest-{session_of(guest)}"
    turn = Background(guest, model)
    assert owner.delete(f"/v1/auth/users/{store.list_users()[1].id}").status_code == 204
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.FAILED_MESSAGE}
    assert not incognito_store.has(thread_id)


def test_a_session_closed_by_another_process_stops_the_stream(guest, model):
    """`python -m app.users reset` non avvisa questo processo: il turno si accorge da sé."""
    sid = session_of(guest)
    turn = Background(guest, model)
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.FAILED_MESSAGE}
    assert not incognito_store.has(f"guest-{sid}")


def test_a_turn_has_a_time_limit(guest, model, monkeypatch):
    monkeypatch.setattr(roles, "GUEST", dataclasses.replace(roles.GUEST, turn_seconds=0.3))
    turn = Background(guest, model)
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.FAILED_MESSAGE}


def test_a_guest_who_leaves_frees_the_place():
    """Non c'è modo di riagganciarsi a un turno: chi si scollega lo ferma."""
    sess = StreamSession("guest-x")

    async def gone():
        return True

    async def read():
        return [chunk async for chunk in guest_runner.stream(sess, gone)]

    assert asyncio.run(read()) == []
    assert sess.is_stopped() and not sess.subscribers


# --- 4. Dentro il turno ---

def test_the_model_sees_only_the_tools_of_the_role(guest, model):
    ask(guest)
    offered = [{t["function"]["name"] for t in c["tools"]} for c in model.calls if c["tools"]]
    assert offered and all(names == {"web_search"} for names in offered)
    assert all(c["guest"] for c in model.calls)


@pytest.mark.parametrize("name", ["exec_lxc_command", "altro__web_search", "recall_memory", "http_get"])
def test_only_the_tools_of_the_role_run(name, monkeypatch):
    manager = get_registry_manager()
    monkeypatch.setattr(manager, "_execute", lambda *a, **k: pytest.fail("il tool non doveva partire"))
    with roles.run_as(roles.GUEST, "Ospite"):
        res = manager.execute_tool(name, {"query": "x"}, ["web"], security_mode="dangerous")
    assert res["blocked_by_guardrail"]


def test_a_guest_never_asks_the_admin_for_anything():
    before = len(approvals._APPROVALS)
    secret = flows.tag_of(Label.SECRET, "prova")
    with roles.run_as(roles.GUEST, "Ospite"):
        with pytest.raises(approvals.NotForGuests):
            approvals.create_approval_request("web_search", {"query": "x"})
        # Una ricerca che da amministratore chiederebbe conferma: rifiutata, senza creare la richiesta
        res = get_registry_manager().execute_tool("web_search", {"query": "x"}, ["web"], tag=secret, security_mode="auto")
    assert res["blocked_by_guardrail"] and "request_id" not in res
    assert len(approvals._APPROVALS) == before
    admin = get_registry_manager().execute_tool("web_search", {"query": "x"}, ["web"], tag=secret, security_mode="auto")
    assert admin.get("approval_required") or admin.get("blocked_by_guardrail")


ADMIN_DATA = {name: f"riservato-{name}" for name in
              ("nome", "profilo", "fatto", "episodio", "nota", "piano", "progetto", "servizi", "gruppi", "persona-nota", "riepilogo")}


def _seed_admin_data(monkeypatch):
    """Un dato riconoscibile in ogni posto da cui un prompt prende qualcosa dell'amministratore."""
    d = ADMIN_DATA
    profile.save_profile(d["profilo"])
    monkeypatch.setattr(facts, "search_facts", lambda *a, **k: [
        {"id": 1, "thread_id": "altro", "content": d["fatto"], "score": 1.0, "created_at": "2026-01-01T00:00:00+00:00",
         "untrusted": False}])
    monkeypatch.setattr(episodes, "similar_episodes", lambda *a, **k: [
        {"content": d["episodio"], "created_at": "2026-01-01T00:00:00+00:00", "sensitivity": "internal"}])
    monkeypatch.setattr(facts, "list_entities", lambda **k: [{"name": d["persona-nota"]}])
    monkeypatch.setattr(procedures, "list_procedures", lambda **k: [{"tool_name": "web_search", "content": d["nota"]}])
    monkeypatch.setattr(procedures, "relevant_templates",
                        lambda *a, **k: [{"title": "Piano", "content": d["piano"]}])
    monkeypatch.setattr(project_execution, "thread_instruction",
                        lambda thread_id: None if thread_id.startswith("guest-") else d["progetto"])
    monkeypatch.setattr(mode_router, "get_dynamic_capabilities_summary", lambda **k: d["servizi"])
    monkeypatch.setattr(tool_groups, "router_groups",
                        lambda: [tool_groups.ToolGroup(name=d["gruppi"], description=d["gruppi"], tools=())])


def test_nothing_of_the_admin_reaches_the_prompts(owner, guest, model, monkeypatch):
    user_row(store.list_users()[0].id, name=ADMIN_DATA["nome"])
    runtime_settings.update("assistant", {"fields": {"name": "Marvino"}})
    try:
        _seed_admin_data(monkeypatch)
        ask(guest, "Che tempo farà domani?")
        prompts = "\n".join(c["text"] + json.dumps(c["tools"], ensure_ascii=False) for c in model.calls)
        assert any(c["json"] for c in model.calls)  # il router
        assert "Marvino" in prompts  # il nome dell'assistente sì
        for name, value in ADMIN_DATA.items():
            assert value not in prompts, name
        assert guest.get("/v1/guest").json()["assistant_name"] == "Marvino"

        # La prova che i dati sono messi dove un turno li legge davvero: l'amministratore li ha
        model.calls.clear()
        owner.post("/v1/chat", json={"input": "Che tempo farà domani?", "force_mode": "act"})
        mine = "\n".join(c["text"] + json.dumps(c["tools"], ensure_ascii=False) for c in model.calls)
        for name in ("profilo", "fatto", "episodio", "nota", "piano", "progetto", "servizi", "gruppi"):
            assert ADMIN_DATA[name] in mine, name
    finally:
        runtime_settings.reset("assistant")
        profile.save_profile("")


def test_memory_stays_shut_even_outside_incognito(monkeypatch):
    """La seconda difesa: anche un turno di un ospite che non fosse in incognito non richiama niente."""
    _seed_admin_data(monkeypatch)
    state = {"thread_id": "guest-y", "task": "ciao", "mode": "ask", "tag": flows.PUBLIC_TAG.to_dict()}
    try:
        with roles.run_as(roles.GUEST, "Ospite"):
            memory = retrieve_memory_node(state)["memory_context"]
    finally:
        profile.save_profile("")
    assert not any(value in (memory or "") for value in ADMIN_DATA.values())


def test_the_admins_people_and_guides_are_not_read(monkeypatch):
    monkeypatch.setattr(facts, "list_entities", lambda **k: pytest.fail("la memoria non si legge"))
    with roles.run_as(roles.GUEST, "Ospite"):
        loop = AgentLoop("ciao", "act", None, None, None, "guest-z", None, None, "safest")
        assert loop._persons() == []
        assert loop._guides(None) == ""
        assert agent_runner._input_tag("guest-z", "ciao", None, None, True).untrusted


def test_what_a_guest_writes_is_untrusted():
    with roles.run_as(roles.GUEST, "Ospite"):
        tag = agent_runner._input_tag("guest-z", "la mia email è ada@example.org", None, "secret", True)
    assert tag.untrusted and tag.label == Label.PRIVATE
    with roles.run_as(roles.GUEST, "Ospite"):
        assert agent_runner._input_tag("guest-z", "ciao", None, None, True).label == Label.PUBLIC


def test_the_audit_has_the_user_and_no_text(guest, model, monkeypatch):
    from app.registry import web_search
    monkeypatch.setattr(web_search, "execute_search", lambda query, count=8, **k: {
        "success": True, "query": query, "sources": [], "summary_text": MARK, "provider_used": "Prova", "latency_ms": 1})
    model.tool_calls = [("web_search", {"query": MARK})]
    ask(guest)
    rows = audit_log.get_recent(thread_id=f"guest-{session_of(guest)}")
    assert rows and MARK not in json.dumps(rows)
    assert json.loads(rows[0]["arguments_json"]) == {"incognito": True, "guest": "Ospite"}


def test_a_guest_reaches_no_host_of_the_admin(monkeypatch):
    monkeypatch.setattr(network, "allowed_patterns", lambda: ["10.0.0.5", "nas.local"])
    assert network.is_listed("10.0.0.5")
    with roles.run_as(roles.GUEST, "Ospite"):
        assert not network.is_listed("10.0.0.5")
        with pytest.raises(network.NetworkBlocked):
            network.check_url("http://10.0.0.5/admin")


def test_a_guest_search_neither_pays_nor_shares_the_cache(monkeypatch):
    monkeypatch.setattr(web_search_service.search_cache, "cached_call",
                        lambda *a, **k: pytest.fail("la cache dell'amministratore"))
    monkeypatch.setattr(web_search_service.search_config, "is_ready", lambda: True)
    monkeypatch.setattr(web_search_service, "search_brave_api", lambda *a, **k: pytest.fail("Brave si paga"))
    monkeypatch.setattr(web_search_service, "search_searxng_api", lambda *a, **k: [])
    monkeypatch.setattr(web_search_service, "search_ddgs_library", lambda *a, **k: [])
    with roles.run_as(roles.GUEST, "Ospite"):
        assert web_search_service._cached("searxng", "q", None, None, 1, lambda: "fresca") == "fresca"
        web_search_service.search_with_fallback("meteo domani")


# --- 5. Gestione ---

def test_the_admin_manages_guests(owner):
    user_id = invite(owner, "Bea", days=1)
    invite(owner, "Carlo", days=None)
    listed = {u["name"]: u for u in owner.get("/v1/auth/users").json()["users"]}
    assert listed["Zebedeo"]["role"] == "admin" and listed["Bea"]["role"] == "guest"
    assert listed["Bea"]["expires_at"] and listed["Carlo"]["expires_at"] is None and listed["Bea"]["turns_today"] == 0
    enter("Bea")
    store.take_turn(user_id, 30)
    bea = next(u for u in owner.get("/v1/auth/users").json()["users"] if u["id"] == user_id)
    assert bea["last_access_at"] and bea["turns_today"] == 1 and "password" not in json.dumps(bea)
    assert owner.delete(f"/v1/auth/users/{user_id}").status_code == 204
    assert code(login(browser(), name="Bea")) == "wrong_credentials"
    assert owner.delete(f"/v1/auth/users/{user_id}").status_code == 404


@pytest.mark.parametrize("body", [
    {"name": "Bea", "password": PASSWORD}, {"name": "Bea", "password": PASSWORD, "expires_in_days": 0},
    {"name": "Bea", "password": PASSWORD, "expires_in_days": 91}, {"name": "Bea", "password": "corta", "expires_in_days": 1},
    {"name": "Bea", "password": PASSWORD, "expires_in_days": 1, "role": "admin"}])
def test_a_guest_is_created_only_as_said(owner, body):
    res = owner.post("/v1/auth/users", json=body)
    assert res.status_code == 422 and PASSWORD not in res.text
    assert len(store.list_users()) == 1


def test_names_are_unique(owner):
    invite(owner, "Bea")
    res = owner.post("/v1/auth/users", json={"name": "bea", "password": PASSWORD, "expires_in_days": 1})
    assert res.status_code == 409 and code(res) == "exists"


def test_the_admin_is_not_touched_from_here(owner):
    admin = store.list_users()[0].id
    assert code(owner.delete(f"/v1/auth/users/{admin}")) == "not_a_guest"
    assert code(owner.post(f"/v1/auth/users/{admin}/password", json={"password": PASSWORD + "!"})) == "not_a_guest"
    assert store.delete_guest(admin) is False
    assert login(browser(), name="Zebedeo").status_code == 200


def test_guests_are_managed_only_from_the_browser(owner):
    key = owner.post("/v1/auth/keys", json={"name": "script"}).json()["value"]
    script = browser(**{"X-API-Key": key})
    for method, path in [("GET", "/v1/auth/users"), ("POST", "/v1/auth/users"), ("DELETE", "/v1/auth/users/x"),
                         ("POST", "/v1/auth/users/x/password")]:
        assert code(script.request(method, path, json={})) == "browser_only", path


def test_guest_management_is_recorded_without_the_password(owner):
    user_id = invite(owner, "Bea")
    owner.post(f"/v1/auth/users/{user_id}/password", json={"password": "parola segreta nuova"})
    owner.delete(f"/v1/auth/users/{user_id}")
    rows = audit_log.get_recent(limit=10)
    recorded = json.dumps(rows)
    assert all(name in recorded for name in ("guest_create", "guest_password", "guest_delete"))
    assert "parola segreta nuova" not in recorded and PASSWORD not in recorded


def test_a_guest_who_fails_does_not_lock_the_admin_out(owner):
    invite(owner)
    for _ in range(12):
        login(browser(), "sbagliata davvero", name="Ospite")
    assert login(browser(), name="Zebedeo").status_code == 200
    assert login(browser(), name="Ospite").status_code == 429


# --- Dalla revisione indipendente (USERS_DESIGN, 11) -----------------------------------------------------------------

class Slow:
    """Uno stream del server del modello che non finisce mai da solo."""

    def __init__(self):
        self.lines, self.started = 0, threading.Event()

    def iter_lines(self):
        while self.lines < 500:
            self.lines += 1
            self.started.set()
            time.sleep(0.01)
            yield 'data: {"choices": [{"delta": {"content": "."}}]}'


def _consume(slow, role):
    """Una chiamata interna del turno (giudice, riparazione): senza la sessione, ma con la funzione che dice se fermarsi."""
    from app.tasks import gate
    provider = providers.OpenAICompatProvider.__new__(providers.OpenAICompatProvider)
    provider.name, provider.llama_cpp = "casa", True
    halted = threading.Event()

    def work():
        gate.background_var.set(halted.is_set)
        if role is not None:
            roles.role_var.set(role)
        provider._consume_stream(slow, None, None, time.time())

    thread = threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True)
    thread.start()
    assert slow.started.wait(5)
    halted.set()
    thread.join(10)
    assert not thread.is_alive()
    return slow.lines


def test_a_stopped_guest_leaves_the_model_even_in_an_internal_call():
    assert _consume(Slow(), roles.GUEST) < 100
    assert _consume(Slow(), None) == 500  # il lavoro di fondo dell'amministratore finisce la chiamata che ha iniziato


def test_an_automation_goes_before_a_guest(guest, model):
    from app.tasks import gate
    turn = Background(guest, model)
    with gate.provider_call(local=False):
        assert guest_gate.current().is_active()  # un modello cloud non aspetta l'ospite
    with gate.provider_call(local=True):
        pass
    model.hold.set()
    assert turn.ended()[-1] == {"type": "error", "error": guest_runner.BUSY_MESSAGE}


def test_the_calls_of_a_guest_do_not_stop_its_own_turn(guest, model):
    assert ask(guest)[-1]["type"] == "final"
    assert guest_gate.current().halted is None


def test_a_guest_does_not_take_the_admins_known_browser(owner):
    invite(owner)
    owner.post("/v1/auth/logout")
    assert login(owner, name="Ospite").status_code == 200
    owner.post("/v1/auth/logout")
    stranger = browser()
    for _ in range(6):
        login(stranger, "sbagliata davvero", name="Zebedeo")
    assert login(owner, name="Zebedeo").status_code == 200


def test_a_refused_tool_leaves_no_words_in_the_audit(guest, model):
    model.tool_calls = [(f"cerca_{MARK}", {})]
    ask(guest)
    rows = audit_log.get_recent(thread_id=f"guest-{session_of(guest)}")
    assert rows and MARK not in json.dumps(rows) and rows[0]["tool_name"] == "tool non consentito"


def test_the_admin_does_not_open_the_conversation_of_a_guest(owner, guest, model):
    ask(guest)
    thread = f"guest-{session_of(guest)}"
    for path in ("", "/stream", "/modes"):
        assert owner.get(f"/v1/threads/{thread}{path}").status_code == 404, path


def test_a_guest_does_not_learn_its_session(guest, owner):
    assert guest.get("/v1/auth/me").json()["session_id"] is None
    assert owner.get("/v1/auth/me").json()["session_id"]
