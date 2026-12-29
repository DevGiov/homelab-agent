"""Login (docs/users/USERS_DESIGN.md, 3): attivazione, sessioni, chiavi con nome, tentativi, richieste da altre pagine."""
import asyncio
import contextlib
import sqlite3
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection, Request

from app.api.main import api
from app.core.config import settings
from app.users import auth, passwords, store, throttle

KEY = "chiave-installazione"
PASSWORD = "una frase lunga"
PAGE = {"Origin": "http://testserver"}


@pytest.fixture(autouse=True)
def users(tmp_path, monkeypatch):
    monkeypatch.setattr(type(settings), "users_db_path", property(lambda self: str(tmp_path / "users.db")))
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    monkeypatch.setattr(passwords, "_N", 2 ** 4)
    passwords.nobody.cache_clear()
    throttle.reset()
    store.init_db()
    yield
    passwords.nobody.cache_clear()
    throttle.reset()


def browser(**headers):
    return TestClient(api, headers={**PAGE, **headers})


@pytest.fixture
def owner():
    client = browser()
    res = client.post("/v1/auth/setup", json={"name": "Ada", "password": PASSWORD}, headers={"X-API-Key": KEY})
    assert res.status_code == 201
    return client


def login(client, password=PASSWORD, name="Ada"):
    return client.post("/v1/auth/login", json={"name": name, "password": password})


# --- Prima del primo utente ---

def test_before_the_first_user_nothing_changes():
    client = browser()
    assert client.get("/v1/auth/open").status_code == 204
    assert client.get("/v1/threads", headers={"X-API-Key": KEY}).status_code == 200
    assert client.get("/v1/threads").status_code == 401
    assert client.get("/v1/auth/me", headers={"X-API-Key": KEY}).json() == {"login": False, "session_id": None, "user": None,
                                                                              "role": None}
    assert client.get("/v1/auth/keys", headers={"X-API-Key": KEY}).json()["detail"]["code"] == "no_login"


def test_the_first_user_needs_the_installation_key_and_the_own_page():
    body = {"name": "Ada", "password": PASSWORD}
    assert browser().post("/v1/auth/setup", json=body).status_code == 401
    foreign = browser(Origin="https://altrove.example").post("/v1/auth/setup", json=body, headers={"X-API-Key": KEY})
    assert foreign.status_code == 403 and not store.active()


def test_only_one_first_user(owner):
    with pytest.raises(store.Exists):
        store.create_first("Bea", PASSWORD)
    assert owner.post("/v1/auth/setup", json={"name": "Bea", "password": PASSWORD}).status_code == 409


# --- Dopo ---

def test_with_a_user_the_installation_key_opens_nothing(owner):
    stranger = browser()
    assert stranger.get("/v1/auth/open").status_code == 401
    assert stranger.get("/v1/threads", headers={"X-API-Key": KEY}).json()["detail"]["code"] == "login_required"
    assert owner.get("/v1/threads").status_code == 200
    assert owner.get("/v1/auth/me").json()["user"]["name"] == "Ada"


OPEN = {"/v1/health", "/v1/auth/open", "/v1/auth/login"}
# Hanno una chiave loro: del dispositivo, dell'automazione
OTHER_KEYS = {"/v1/devices/message", "/v1/automations/{auto_id}/webhook/{token}"}


def _routes(router=api, kind=APIRoute):
    """Tutte le route, anche quelle dei router inclusi: FastAPI le tiene annidate."""
    found = []
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        found += _routes(inner, kind) if inner is not None else [route] if isinstance(route, kind) else []
    return found


def test_every_route_wants_a_login(owner):
    """Senza accesso nessuna route risponde, tranne quelle di questo elenco. Una route nuova entra qui da sola."""
    stranger, checked = browser(**{"X-API-Key": KEY}), 0
    for route in _routes():
        if route.path in OPEN:
            continue
        path = route.path
        for name in route.param_convertors:
            path = path.replace("{%s}" % name, "x").replace("{%s:path}" % name, "x")
        assert "{" not in path
        for method in route.methods - {"HEAD", "OPTIONS"}:
            status = stranger.request(method, path).status_code
            if route.path in OTHER_KEYS:
                assert status in (401, 404), (method, route.path, status)
            else:
                assert status == 401, (method, route.path, status)
            checked += 1
    assert checked > 150 and {r.path_format for r in _routes()} >= set(api.openapi()["paths"])


def test_websockets_are_known():
    """Le chiamate controllano da sole chi parla: una route nuova va aggiunta ai test delle chiamate, poi qui."""
    assert {r.path for r in _routes(kind=APIWebSocketRoute)} == {"/v1/voice/call", "/v1/devices/call"}


def test_login_and_logout(owner):
    other = browser()
    res = login(other, name=" ada ")
    assert res.status_code == 200
    cookie = res.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/v1" in cookie and "Secure" not in cookie
    token = other.cookies[auth.COOKIE]
    assert other.get("/v1/threads").status_code == 200
    assert other.post("/v1/auth/logout").status_code == 204
    assert auth.COOKIE not in other.cookies
    # Il valore di prima non vale più, anche se qualcuno l'ha tenuto
    assert browser(Cookie=f"{auth.COOKIE}={token}").get("/v1/threads").status_code == 401
    assert owner.get("/v1/threads").status_code == 200


def test_the_cookie_is_secure_behind_https(owner):
    assert "Secure" in browser(**{"X-Forwarded-Proto": "https"}).post(
        "/v1/auth/login", json={"name": "Ada", "password": PASSWORD}).headers["set-cookie"]


def test_wrong_name_and_wrong_password_look_the_same(owner):
    wrong = [login(browser(), "sbagliata!!"), login(browser(), name="Nessuno")]
    assert {r.status_code for r in wrong} == {401}
    assert wrong[0].json() == wrong[1].json()


def test_too_many_wrong_passwords_wait(owner, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(throttle.time, "monotonic", lambda: now[0])
    client = browser()
    assert [login(client, "sbagliata!!").status_code for _ in range(6)] == [401] * 5 + [429]
    blocked = login(client)
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) <= 31  # nemmeno quella giusta
    assert owner.get("/v1/threads").status_code == 200  # chi è dentro resta dentro
    now[0] += 31
    assert login(client, "sbagliata!!").status_code == 401
    now[0] += 31
    assert login(client).status_code == 429  # l'attesa raddoppia
    now[0] += 60
    assert login(client).status_code == 200
    assert login(client, "sbagliata!!").status_code == 401 and login(client).status_code == 200


def test_the_owner_is_not_locked_out_by_somebody_else(owner):
    """Chi sbaglia apposta sul nome del proprietario blocca chi non è mai entrato, non un browser conosciuto."""
    known = browser()
    login(known)
    known.post("/v1/auth/logout")
    stranger = browser()
    assert [login(stranger, "sbagliata!!").status_code for _ in range(6)][-1] == 429
    assert login(browser()).status_code == 429
    assert login(known).status_code == 200
    body = {"current": PASSWORD, "new": "un'altra frase lunga"}
    assert owner.post("/v1/auth/password", json=body).status_code == 204
    assert login(browser(), body["new"]).status_code == 200  # la password nuova riparte da zero
    # Un cookie inventato non dà un conto nuovo
    guesses = [login(browser(Cookie=f"{auth.KNOWN_COOKIE}=inventato{i}"), "sbagliata!!").status_code for i in range(6)]
    assert guesses[-1] == 429


def test_many_names_do_not_take_the_wait_away(monkeypatch):
    monkeypatch.setattr(throttle, "_MAX_NAMES", 20)
    for _ in range(5):
        throttle.attempt("ada")
    for i in range(100):
        throttle.attempt(f"nome{i}")
    assert throttle.attempt("ada") > 0 and len(throttle._failures) <= 20


def test_many_logins_together_do_not_hold_the_app(owner, monkeypatch):
    """Oltre i posti si risponde subito, senza contare un errore e senza calcolare niente."""
    monkeypatch.setattr(passwords, "matches", lambda *a: pytest.fail("calcolata"))
    with contextlib.ExitStack() as taken:
        for _ in range(6):
            taken.enter_context(passwords.place())
        res = login(browser())
    assert res.status_code == 429 and res.json()["detail"]["code"] == "busy" and res.headers["Retry-After"]
    assert not throttle._failures


def test_login_required_holds_without_users(monkeypatch):
    """`LOGIN_REQUIRED` sta fuori dai dati: un database degli utenti perso non riapre tutto."""
    monkeypatch.setattr(settings, "login_required", True)
    client = browser(**{"X-API-Key": KEY})
    assert client.get("/v1/auth/open").status_code == 401
    assert client.get("/v1/threads").status_code == 401
    assert client.post("/v1/auth/setup", json={"name": "Eva", "password": PASSWORD}).status_code == 401
    assert login(client).json()["detail"]["code"] == "no_user"  # la pagina dice come crearne uno


@pytest.mark.parametrize("how", ["session", "key"])
def test_a_stream_stops_when_the_access_is_closed(owner, monkeypatch, how):
    from app.api import deps
    monkeypatch.setattr(deps, "REVOKED_EVERY_S", 0)
    if how == "key":
        made = owner.post("/v1/auth/keys", json={"name": "script"}).json()
        headers, close = {"x-api-key": made["value"]}, lambda: owner.delete(f"/v1/auth/keys/{made['key']['id']}")
    else:
        headers, close = {"cookie": f"{auth.COOKIE}={owner.cookies[auth.COOKIE]}"}, lambda: owner.post("/v1/auth/logout")

    async def receive():
        await asyncio.sleep(3600)

    async def listen():
        request = Request({"type": "http", "method": "GET", "path": "/", "state": {}, "query_string": b"",
                           "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}, receive)
        deps.current_caller(request, headers.get("x-api-key"))
        stops = deps.stops_listening(request)
        before = await stops()
        await asyncio.to_thread(close)
        return before, await stops()

    assert asyncio.run(listen()) == (False, True)


@pytest.mark.parametrize("module, name", [("chat", "thread_stream_endpoint"), ("tasks", "task_stream")])
def test_the_streams_ask_if_they_must_stop(module, name):
    import importlib
    import inspect
    source = inspect.getsource(getattr(importlib.import_module(f"app.api.routes.{module}"), name))
    assert "stops_listening(request)" in source


def test_a_huge_body_is_refused_before_it_is_read(monkeypatch):
    from app.api import main
    monkeypatch.setattr(main.BodyLimit, "MAX_BYTES", 1000)
    client = browser()
    assert client.post("/v1/auth/login", content=b"x" * 2000).status_code == 413
    assert client.post("/v1/auth/login", content=(b"x" * 500 for _ in range(4))).status_code == 413  # senza dire quanto


def test_a_foreign_page_cannot_act_with_the_cookie(owner):
    token = owner.cookies[auth.COOKIE]
    for origin in ("https://altrove.example", "null", None):
        client = TestClient(api, headers={"Cookie": f"{auth.COOKIE}={token}", **({"Origin": origin} if origin else {})})
        res = client.post("/v1/notes", json={"text": "da un'altra pagina"})
        assert res.status_code == 403 and res.json()["detail"]["code"] == "foreign_origin", origin
    assert browser(Origin="https://altrove.example").post(
        "/v1/auth/login", json={"name": "Ada", "password": PASSWORD}).status_code == 403


def test_named_keys(owner):
    made = owner.post("/v1/auth/keys", json={"name": "script"})
    value, key = made.json()["value"], made.json()["key"]
    assert owner.post("/v1/auth/keys", json={"name": "SCRIPT"}).status_code == 409
    script = TestClient(api, headers={"X-API-Key": value})  # niente Origin: non è un browser
    assert script.post("/v1/notes", json={"text": "da uno script"}).status_code < 300
    # Una chiave non ne crea altre, non cambia la password e non chiude sessioni
    assert script.post("/v1/auth/keys", json={"name": "altra"}).json()["detail"]["code"] == "browser_only"
    assert script.delete("/v1/auth/sessions").status_code == 403
    listed = owner.get("/v1/auth/keys").json()["keys"]
    assert [k["name"] for k in listed] == ["script"] and listed[0]["last_used_at"] and "key_hash" not in listed[0]
    assert owner.delete(f"/v1/auth/keys/{key['id']}").status_code == 204
    assert script.get("/v1/threads").status_code == 401


def test_nothing_readable_is_stored(owner):
    value = owner.post("/v1/auth/keys", json={"name": "script"}).json()["value"]
    with sqlite3.connect(settings.users_db_path) as conn:
        dump = "\n".join(conn.iterdump())
    for secret in (value, owner.cookies[auth.COOKIE], PASSWORD):
        assert secret not in dump


def test_a_new_password_closes_the_other_sessions(owner):
    other = browser()
    login(other)
    token = owner.cookies[auth.COOKIE]
    body = {"current": PASSWORD, "new": "un'altra frase lunga"}
    assert owner.post("/v1/auth/password", json={**body, "current": "sbagliata!!"}).status_code == 401
    assert owner.post("/v1/auth/password", json=body).status_code == 204
    assert owner.get("/v1/threads").status_code == 200 and other.get("/v1/threads").status_code == 401
    assert browser(Cookie=f"{auth.COOKIE}={token}").get("/v1/threads").status_code == 401  # una copia del cookie di prima
    key = owner.post("/v1/auth/keys", json={"name": "script"}).json()["value"]
    script = TestClient(api, headers={"X-API-Key": key})
    assert owner.post("/v1/auth/password", json={"current": body["new"], "new": PASSWORD}).status_code == 204
    assert script.get("/v1/threads").status_code == 200  # le chiavi restano, se non si chiede altro
    assert owner.post("/v1/auth/password", json={**body, "revoke_keys": True}).status_code == 204
    assert script.get("/v1/threads").status_code == 401
    assert login(browser()).status_code == 401 and login(browser(), body["new"]).status_code == 200


def test_sessions_can_be_closed(owner):
    login(browser(**{"User-Agent": "Telefono"}))
    listed = owner.get("/v1/auth/sessions").json()["sessions"]
    assert {(s["client"], s["current"]) for s in listed} == {("Telefono", False), ("testclient", True)}
    phone = next(s for s in listed if not s["current"])
    assert owner.delete(f"/v1/auth/sessions/{phone['id']}").status_code == 204
    assert owner.delete(f"/v1/auth/sessions/{phone['id']}").status_code == 404
    login(browser())
    assert owner.delete("/v1/auth/sessions").status_code == 204
    assert len(owner.get("/v1/auth/sessions").json()["sessions"]) == 1


@pytest.mark.parametrize("step, days", [(timedelta(days=31), 1), (timedelta(days=20), 5)])
def test_a_session_ends(owner, monkeypatch, step, days):
    """Dopo 30 giorni senza uso, e comunque dopo 90."""
    clock = [store._now()]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    seen = []
    for _ in range(days):
        clock[0] += step
        seen.append(owner.get("/v1/threads").status_code)
    assert seen == [200] * (days - 1) + [401]


def test_a_validation_error_does_not_repeat_the_password(owner):
    res = owner.post("/v1/auth/password", json={"current": PASSWORD, "new": "corta-pw"})
    assert res.status_code == 422 and "corta-pw" not in res.text and PASSWORD not in res.text


def test_a_webhook_does_not_open_with_the_installation_key(monkeypatch):
    from app.automations.routes import webhooks
    monkeypatch.setattr(webhooks.definitions_db, "get_definition", lambda *a, **k: {"enabled": True, "triggers": []})
    monkeypatch.setattr(webhooks, "get_runner", lambda *a, **k: pytest.fail("partita"))
    store.create_first("Ada", PASSWORD)
    route = next(r.path for r in _routes() if "webhook" in r.path and "token" in r.path)
    assert browser().post(route.replace("{auto_id}", "a").replace("{token}", KEY)).status_code == 401


def test_files_never_open_as_a_page(owner):
    headers = owner.get("/v1/threads").headers
    assert headers["x-content-type-options"] == "nosniff" and headers["content-security-policy"].startswith("sandbox;")


# --- Chiamate ---

def _call(client, **start):
    with client.websocket_connect("/v1/voice/call") as ws:
        ws.send_json({"type": "start", **start})
        return ws.receive_json()["message"]


def test_a_call_wants_a_login(owner, monkeypatch):
    from app.api.routes import voice
    monkeypatch.setattr(voice, "unable", lambda *a: "entrato")
    assert _call(owner) == "entrato"
    assert _call(browser(), api_key=KEY) == auth.MISSING
    # Con il cookie serve anche l'origine: un WebSocket lo apre qualunque pagina
    assert _call(TestClient(api, headers={"Cookie": f"{auth.COOKIE}={owner.cookies[auth.COOKIE]}"})) == auth.FOREIGN


def test_a_call_ends_with_its_session(owner, monkeypatch):
    from app.api.routes import voice
    monkeypatch.setattr(voice, "unable", lambda *a: None)
    ws = HTTPConnection({"type": "websocket", "headers": [
        (b"cookie", f"{auth.COOKIE}={owner.cookies[auth.COOKIE]}".encode()), (b"origin", b"http://testserver"),
        (b"host", b"testserver")]})
    revoked = voice._prepare(ws, voice.CallStart(type="start"))[2].revoked  # la chiamata lo chiede a ogni frase
    assert revoked() is None
    owner.post("/v1/auth/logout")
    assert revoked()
    assert auth.Caller().revoked()  # chi era entrato prima che ci fosse un login


# --- Riga di comando ---

def test_reset_from_the_container(owner, monkeypatch, capsys):
    from app.users import __main__ as cli
    old_key = owner.post("/v1/auth/keys", json={"name": "vecchia"}).json()["value"]
    monkeypatch.setattr("sys.argv", ["users", "reset", "ada"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: "rimessa da dentro")
    assert cli.main() == 0
    assert owner.get("/v1/threads").status_code == 401
    assert login(browser(), "rimessa da dentro").status_code == 200
    assert TestClient(api, headers={"X-API-Key": old_key}).get("/v1/threads").status_code == 401
    monkeypatch.setattr("sys.argv", ["users", "create", "Eva"])
    assert cli.main() == 1  # un utente c'è già
    monkeypatch.setattr("sys.argv", ["users", "key", "Ada", "diagnosi"])
    capsys.readouterr()
    assert cli.main() == 0
    value = capsys.readouterr().out.strip()
    assert TestClient(api, headers={"X-API-Key": value}).get("/v1/threads").status_code == 200
