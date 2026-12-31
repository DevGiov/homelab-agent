"""Il viaggio in calendario e sul telefono (docs/maps/TRIP_CARD_CONTRACT.md, 7): le route del pulsante, gli strumenti del modello e
chi decide che un viaggio esca verso Telegram. Horizon e la Bot API sono finti; i testi li prova test_trip_share_text.py."""
import json
import logging
import threading
import time
import uuid

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.agent import tool_catalog, tool_groups
from app.agent.nodes import delegate
from app.agent.stream_session import current_session_var
from app.api.main import api
from app.calendar import db as calendar_db
from app.channels import hub as hub_module
from app.channels.telegram import TelegramChannel
from app.core.config import settings
from app.devices import origin
from app.memory import chat_modes, incognito_store, thread_store
from app.registry.base import current_thread_var
from app.registry.manager import ToolRegistryManager
from app.registry.trips_tool import TripsRegistry
from app.security import (
    approval_question,
    approvals,
    audit_log,
    auto_mode_config,
    auto_review,
    flows,
    permissions,
    policy,
)
from app.security.flows import Label
from app.trips import horizon, share
from app.users import grants, roles
from tests.test_telegram import TOKEN, BotApi, api_error
from tests.test_trips import ANSWER, MARK, STOPS, TRIP_ID, TRIP_PATH, FakeHorizon, broken, fake, reply  # noqa: F401

OTHER = "fedcba9876543210"
CHAT = 700_100_200
PAGE = "https://mappe.example.org"
CAPABILITY = "flow:channel:telegram:private"
NO_TIMES = broken(stops=[{**STOPS[0], "leave": None}, {**STOPS[1], "arrive": None}])


@pytest.fixture
def client(monkeypatch, fake):  # noqa: F811
    monkeypatch.setattr(settings, "horizon_public_url", PAGE)
    return TestClient(api)


@pytest.fixture
def bot(monkeypatch):
    """Il hub dell'applicazione con Telegram collegato."""
    bot_api, hub = BotApi(), hub_module.ChannelHub()
    channel = TelegramChannel(TOKEN, frozenset({CHAT, CHAT + 1}), hub, transport=httpx.MockTransport(bot_api.handler))
    hub.register(channel)
    channel._client = channel._make_client()
    monkeypatch.setattr(hub_module, "_hub", hub)
    yield bot_api
    channel._client.close()


@pytest.fixture
def no_channel(monkeypatch):
    monkeypatch.setattr(hub_module, "_hub", hub_module.ChannelHub())


@pytest.fixture(autouse=True)
def clean_calendar():
    yield
    for trip_id in (TRIP_ID, OTHER):
        calendar_db.delete_event(share.event_uid(trip_id))


def press(client, action, trip_id=TRIP_ID, **kwargs):
    return client.post(f"/v1/trips/{action}", json={"trip_id": trip_id}, **kwargs)


def refused(res, status, code):
    detail = res.json()["detail"]
    assert (res.status_code, detail["code"]) == (status, code), res.text
    assert len(detail["message"].split()) > 3 and TRIP_ID not in detail["message"]


def event():
    return calendar_db.get_event(share.event_uid(TRIP_ID))


def exits(thread_id=None):
    return [(e["registry"], e["flow"], e["label"], e["destination"]) for e in audit_rows() if e["thread_id"] == thread_id]


def audit_rows():
    conn = audit_log._get_conn()
    try:
        rows = conn.execute("SELECT registry, flow, label, destination, thread_id FROM audit_log WHERE destination = 'channel:telegram' "
                            "ORDER BY id").fetchall()
    finally:
        conn.close()
    return [dict(zip(("registry", "flow", "label", "destination", "thread_id"), row, strict=True)) for row in rows]


def run(tool, args=None, thread=None, *, security="normal", tag=flows.PUBLIC_TAG, registries=("trips",), **kwargs):
    return ToolRegistryManager().execute_tool(tool, {"trip_id": TRIP_ID} if args is None else args, list(registries),
                                              thread_id=thread or f"t-trip-{uuid.uuid4().hex[:8]}", mode="act",
                                              security_mode=security, tag=tag, **kwargs)


# --- I pulsanti della scheda -----------------------------------------------------------------------------

def test_the_button_puts_the_trip_in_the_calendar_once(fake, client):  # noqa: F811
    first = press(client, "calendar")
    assert first.status_code == 200 and first.json() == {"status": "created", "uid": share.event_uid(TRIP_ID)}
    fake.routes[TRIP_PATH] = reply(body=broken(title="Cambiato"))
    assert press(client, "calendar").json() == {"status": "updated", "uid": share.event_uid(TRIP_ID)}
    assert event()["summary"] == "Cambiato" and f"{PAGE}/t/{TRIP_ID}" in event()["description"]
    # Lo stile della mappa qui non serve: un Horizon senza impostazioni non ferma il calendario
    assert "/api/v1/settings" not in fake.requests


def test_the_button_sends_the_trip_to_the_phone(client, bot):
    res = press(client, "phone")
    assert res.status_code == 204 and res.content == b""
    [sent] = bot.of("sendMessage")
    assert sent["chat_id"] == CHAT  # il primo utente ammesso, come le altre notifiche
    assert sent["text"].startswith(f"{MARK} → Valcerta\nPartenza sabato 20 marzo, 09:30")
    assert sent["link_preview_options"] == {"is_disabled": True}
    rows = sent["reply_markup"]["inline_keyboard"]
    assert [[b["text"] for b in row] for row in rows] == [["Apri in Google Maps"], ["Apri il viaggio"]]
    assert rows[0][0]["url"].startswith("https://www.google.com/maps/dir/?api=1&") and MARK not in rows[0][0]["url"]
    assert rows[1][0]["url"] == f"{PAGE}/t/{TRIP_ID}"
    # L'uscita resta nell'audit come scelta dell'utente, senza dire quale viaggio
    assert exits()[-1] == ("channel", "approved", "private", "channel:telegram")
    last = audit_log.get_recent(limit=1)[0]
    assert TRIP_ID not in str(last) and MARK not in str(last)


def test_names_written_by_others_stay_text_on_the_phone(fake, client, bot):  # noqa: F811
    bad = "<b>[clicca](https://cattivo.example)</b> **x**"
    fake.routes[TRIP_PATH] = reply(body=broken(title=bad))
    assert press(client, "phone").status_code == 204
    assert bot.texts()[0].startswith("&lt;b&gt;[clicca](https://cattivo.example)&lt;/b&gt; **x**")


def test_a_long_trip_is_split_with_the_buttons_at_the_end(fake, client, bot):  # noqa: F811
    middle = [{**STOPS[1], "place": {**STOPS[1]["place"], "name": f"{i} " + "x" * 90}, "unsure": "y" * 90} for i in range(20)]
    fake.routes[TRIP_PATH] = reply(body=broken(stops=[STOPS[0], *middle, STOPS[1]]))
    assert press(client, "phone").status_code == 204
    sent = bot.of("sendMessage")
    assert len(sent) > 1 and all(len(p["text"]) <= 4096 for p in sent)
    assert ["reply_markup" in p for p in sent] == [False] * (len(sent) - 1) + [True]


@pytest.mark.parametrize("action", ["calendar", "phone"])
def test_a_trip_that_cannot_be_read_goes_nowhere(fake, client, bot, monkeypatch, action):  # noqa: F811
    fake.routes[TRIP_PATH] = reply(500, {"detail": "rotto"})
    refused(press(client, action), 502, "unavailable")
    fake.routes.pop(TRIP_PATH)
    refused(press(client, action), 404, "not_found")
    monkeypatch.setattr(settings, "horizon_url", "")
    refused(press(client, action), 404, "not_configured")
    assert event() is None and bot.calls == []


def test_without_a_departure_the_calendar_asks_for_it_and_the_phone_does_not_need_it(fake, client, bot):  # noqa: F811
    fake.routes[TRIP_PATH] = reply(body=NO_TIMES)
    res = press(client, "calendar")
    refused(res, 409, "no_departure")
    assert "ora di partenza" in res.json()["detail"]["message"] and event() is None
    assert press(client, "phone").status_code == 204 and "Partenza" not in bot.texts()[0]


def test_a_calendar_that_does_not_write_is_said(client, monkeypatch):
    import sqlite3

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(calendar_db, "save_event", full)
    refused(press(client, "calendar"), 502, "calendar_failed")


def test_telegram_not_connected(client, no_channel):
    refused(press(client, "phone"), 409, "not_connected")


def test_no_chat_to_write_to(client, bot, monkeypatch):
    monkeypatch.setattr(TelegramChannel, "owner_chat", lambda self: None)
    refused(press(client, "phone"), 409, "no_chat")
    assert bot.calls == []


@pytest.mark.parametrize("failure, status, code", [
    ((403, "Forbidden: bot can't initiate conversation with a user"), 409, "no_chat"),
    ((400, "Bad Request: chat not found"), 409, "no_chat"),
    ((500, "Internal Server Error"), 502, "not_sent"),
])
def test_what_telegram_answers_becomes_a_plain_sentence(client, bot, failure, status, code):
    bot.failures["sendMessage"] = [api_error(*failure), api_error(*failure)]
    res = press(client, "phone")
    refused(res, status, code)
    assert failure[1] not in res.text


def test_a_channel_that_cannot_confirm_private_data_gets_nothing(client, bot):
    channel = hub_module.get_hub().get("telegram")
    channel._caps = type(channel._caps)(max_message_length=4096, text_format="html", buttons=True, confirm_up_to=None)
    refused(press(client, "phone"), 409, "not_allowed")
    assert bot.calls == []


def test_a_secret_is_never_sent_even_if_chosen(bot):
    with pytest.raises(hub_module.NotDelivered, match="not_allowed"):
        hub_module.get_hub().send_chosen("telegram", "x", Label.SECRET, [], what="prova")
    assert bot.calls == []


def test_a_refused_button_leaves_the_links_in_the_text_and_no_address_in_the_logs(client, bot, caplog):
    caplog.set_level(logging.DEBUG)
    bot.failures["sendMessage"] = [api_error(400, f"Bad Request: inline keyboard button URL '{PAGE}/t/{TRIP_ID}' is invalid: Wrong HTTP URL")]
    assert press(client, "phone").status_code == 204
    text = bot.texts()[-1]
    assert f"\nApri il viaggio: {PAGE}/t/{TRIP_ID}" in text and "\nApri in Google Maps: https://www.google.com/maps/dir/?" in text
    assert TRIP_ID not in caplog.text and TRIP_ID not in (hub_module.get_hub().get("telegram").last_error or "")


# --- I log ------------------------------------------------------------------------------------------------

def test_no_address_of_this_service_holds_a_trip_and_the_access_log_keeps_its_lines(client, bot):
    """Il server vero, con il suo log degli accessi: le tre richieste ci sono, il viaggio no."""
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    names = ("uvicorn.access", "uvicorn.error", "httpx", "trips", "channels", "channels.telegram", "calendar.db", "registry_manager")
    keep, levels = Keep(), {n: logging.getLogger(n).level for n in names}
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=0, log_config=None, lifespan="off"))
    for name in names:
        logging.getLogger(name).addHandler(keep)
        logging.getLogger(name).setLevel(logging.DEBUG)
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as web:
            codes = [web.post(f"/v1/trips/{a}", json={"trip_id": TRIP_ID}).status_code for a in ("read", "calendar", "phone")]
            opened = web.get(f"/v1/calendar/events/{share.event_uid(TRIP_ID)}")
    finally:
        server.should_exit = True
        worker.join(10)
        for name in names:
            logging.getLogger(name).removeHandler(keep)
            logging.getLogger(name).setLevel(levels[name])
    assert codes == [200, 200, 204] and opened.status_code == 200
    written = "\n".join(lines)
    for action in ("read", "calendar", "phone"):
        assert f'"POST /v1/trips/{action} HTTP/1.1" 20' in written
    assert TRIP_ID not in written and MARK not in written and "Valcerta" not in written


# --- Chi può --------------------------------------------------------------------------------------------------

def test_only_the_administrator_reaches_the_routes(fake, client, bot, monkeypatch, tmp_path):  # noqa: F811
    from tests.test_login import PASSWORD, browser, login

    monkeypatch.setattr(type(settings), "users_db_path", property(lambda self: str(tmp_path / "users.db")))
    from app.users import store
    store.init_db()
    admin = browser()
    assert admin.post("/v1/auth/setup", json={"name": "Ada", "password": PASSWORD}).status_code == 201
    created = admin.post("/v1/auth/users", json={"name": "Ospite", "password": PASSWORD, "expires_in_days": 1})
    assert created.status_code in (200, 201), created.text
    guest = browser()
    assert login(guest, name="Ospite").status_code == 200
    for action in ("read", "calendar", "phone"):
        assert press(guest, action).status_code == 403
        assert press(browser(), action).status_code == 401
        # La pagina di un altro servizio con il cookie dell'amministratore
        assert press(admin, action, headers={"Origin": "https://altro.example"}).status_code == 403
    assert fake.requests == [] and bot.calls == [] and event() is None
    assert press(admin, "calendar").status_code == 200


@pytest.mark.parametrize("tool", ["trip_to_calendar", "trip_to_phone"])
def test_no_role_can_have_the_tools(fake, client, bot, tool):  # noqa: F811
    assert grants.nature(tool) is None
    given = roles.Role(id="custom", label="Amici", tools={tool: roles.FREE})
    for role in (roles.GUEST, given):
        assert grants.access(role, tool) is None
        token = roles.role_var.set(role)
        try:
            result = run(tool)
            offered = {t["name"] for t in chat_modes.offered_tools(TripsRegistry().get_tools())}
        finally:
            roles.role_var.reset(token)
        assert result["blocked_by_guardrail"] and "approval_required" not in result
        assert role is given or not offered
    assert fake.requests == [] and bot.calls == [] and event() is None


# --- Gli strumenti ----------------------------------------------------------------------------------------------

def test_the_tools_are_there_only_with_horizon(client, monkeypatch):
    tools = {t["name"]: t for t in TripsRegistry().get_tools()}
    assert set(tools) == {"trip_to_calendar", "trip_to_phone"}
    for tool in tools.values():
        assert list(tool["parameters"]["properties"]) == ["trip_id"] and "required" not in tool["parameters"]
    monkeypatch.setattr(settings, "horizon_url", "")
    assert TripsRegistry().get_tools() == []


def test_the_calendar_tool_writes_without_asking_and_says_no_name_written_by_others(client):
    result = run("trip_to_calendar")
    uid = share.event_uid(TRIP_ID)
    assert (result["status"], result["uid"]) == ("created", uid) and f"(#event-{uid})" in result["message"]
    assert MARK not in str(result) and TRIP_ID not in str(result)
    assert run("trip_to_calendar")["status"] == "updated"
    assert event()["summary"] == f"{MARK} → Valcerta"


def test_the_calendar_tool_works_where_an_event_loop_is_running(client):
    import asyncio

    async def inside():
        return TripsRegistry().execute_tool("trip_to_calendar", {"trip_id": TRIP_ID})

    assert asyncio.run(inside())["status"] == "created"


def test_without_a_departure_the_model_has_to_ask(fake, client):  # noqa: F811
    fake.routes[TRIP_PATH] = reply(body=NO_TIMES)
    result = run("trip_to_calendar")
    assert result["code"] == "no_departure" and "Chiedi all'utente quando parte" in result["error"] and event() is None


@pytest.mark.parametrize("trip_id", ["ieri", "0123456789ABCDEF", f"{TRIP_ID}0", f"../{TRIP_ID}"])
def test_an_id_that_is_not_one_never_reaches_horizon(fake, client, trip_id):  # noqa: F811
    assert run("trip_to_calendar", {"trip_id": trip_id})["error"]
    assert fake.requests == []


def said(thread, *steps):
    thread_store.save_assistant_message(thread, {"response": "Fatto.", "execution_trace": list(steps)})


def step(tool, trip_id, **more):
    return {"step_id": 1, "tool_name": tool, "args": {}, "result": {"trip_id": trip_id, **more}}


@pytest.mark.parametrize("server", ["horizon", "mappe-di-casa"])
def test_without_an_id_it_is_the_last_trip_of_the_conversation(fake, client, server):  # noqa: F811
    thread, elsewhere = f"t-trip-{uuid.uuid4().hex[:8]}", f"t-trip-{uuid.uuid4().hex[:8]}"
    fake.routes[f"/api/v1/trips/{OTHER}"] = reply(body={**ANSWER, "title": "Un altro"})
    said(elsewhere, step(f"{server}__trip_plan", OTHER))
    said(thread, step(f"{server}__trip_plan", OTHER), step(f"{server}__trip_update", TRIP_ID))
    said(thread, step(f"{server}__trip_get", OTHER, error="non c'è"), step(f"{server}__other", OTHER), step("trip_plan", OTHER))
    assert run("trip_to_calendar", {}, thread)["uid"] == share.event_uid(TRIP_ID)
    assert calendar_db.get_event(share.event_uid(OTHER)) is None


def test_a_later_turn_rereads_which_trip_an_answer_was_about():
    """I risultati degli strumenti restano nel loro turno: senza l'id «parto un'ora dopo» farebbe un viaggio nuovo."""
    thread = f"t-trip-{uuid.uuid4().hex[:8]}"
    said(thread, step("horizon__trip_plan", TRIP_ID), step("horizon__trip_get", OTHER, error="non c'è"))
    said(thread, step("horizon__places_search", OTHER))
    said(thread, step("horizon__trip_update", OTHER), {"step_id": 2, "tool_name": "calendar_delete_event", "args": {},
        "approval_required": True, "request_id": "apr_1", "question": "Elimino l'evento?"})
    first, second, third = (m["content"] for m in thread_store.get_history(thread) if m["role"] == "assistant")
    assert f"trip_id {TRIP_ID}" in first and "horizon__trip_update" in first and OTHER not in first
    assert "trip_id" not in second
    assert "Elimino l'evento?" in third and f"trip_id {OTHER}" in third


def test_an_incognito_chat_rereads_it_too():
    thread = f"t-trip-{uuid.uuid4().hex[:8]}"
    incognito_store.add(thread, "assistant", "Tre ore.", tag={"label": "private"}, trips=[(TRIP_ID, "mappe")])
    incognito_store.add(thread, "assistant", "Prego.", tag={"label": "private"}, trips=[])
    assert [f"trip_id {TRIP_ID}" in m["content"] for m in incognito_store.history(thread)] == [True, False]
    incognito_store.delete(thread)


def test_without_an_id_and_without_a_trip_nothing_is_guessed(fake, client):  # noqa: F811
    assert run("trip_to_calendar", {})["error"].startswith("In questa conversazione non c'è un viaggio")

    class Session:
        thread_id = f"t-trip-{uuid.uuid4().hex[:8]}"
        execution_trace = [{"tool_name": "horizon__trip_plan", "ok": True}]

    # Un viaggio calcolato in questo turno non è ancora nella conversazione salvata: prenderne uno vecchio sarebbe sbagliato
    said(Session.thread_id, step("horizon__trip_plan", OTHER))
    token = current_session_var.set(Session)
    try:
        assert "passa il suo `trip_id`" in run("trip_to_calendar", {}, Session.thread_id)["error"]
    finally:
        current_session_var.reset(token)
    assert fake.requests == []


# --- Un viaggio esce verso Telegram solo con il sì di una persona -------------------------------------------------

@pytest.mark.parametrize("security", ["normal", "safest", "dangerous", "auto"])
@pytest.mark.parametrize("tag", [None, flows.PUBLIC_TAG, flows.tag_of(Label.PRIVATE, "memoria:fatto")], ids=["none", "public", "private"])
def test_the_model_never_sends_it_by_itself(client, bot, monkeypatch, security, tag):
    """In ogni modalità, e qualunque cosa dica di sé la chiamata: un viaggio è privato anche quando l'id non lo è. Il revisore
    che direbbe sempre di sì non basta."""
    asked = []
    monkeypatch.setattr(auto_review, "config", lambda: auto_mode_config.AutoModeConfig(phase="on"))
    monkeypatch.setattr("app.registry.manager.auto_mode_config", lambda: auto_mode_config.AutoModeConfig(phase="on"))
    monkeypatch.setattr(auto_review, "_ask_model", lambda *a: asked.append(a[2]) or auto_review.ReviewerAnswer(
        decision="approve", reason="L'ha chiesto"))
    result = run("trip_to_phone", security=security, tag=tag)
    assert result["approval_required"] and bot.calls == []
    request = approvals.get_approval_request(result["request_id"])
    assert CAPABILITY in (request.command_prefix, request.flow_capability) and request.status == "pending"
    # La richiesta può arrivare su Telegram, e il revisore la legge: né nomi né orari
    assert request.command_preview == flows.PHONE_PREVIEW and MARK not in str(vars(request))
    assert (security == "auto") == bool(asked)
    if asked:
        assert result["auto_review"]["class"] == "data_exit_detected" and MARK not in asked[0]


def test_after_the_yes_that_message_leaves_and_the_next_one_asks_again(client, bot):
    thread = f"t-trip-{uuid.uuid4().hex[:8]}"
    before = len(audit_rows())
    asked = run("trip_to_phone", thread=thread)
    approvals.resolve_approval(asked["request_id"], "approve")
    done = ToolRegistryManager().execute_approved_tool(asked["request_id"])
    assert done["status"] == "sent" and MARK not in str(done)
    assert len(bot.of("sendMessage")) == 1
    # Una riga sola per l'uscita: chiesta, poi approvata
    assert [e[1] for e in exits(thread)] == ["ask", "approved"] and len(audit_rows()) == before + 2
    assert run("trip_to_phone", thread=thread)["approval_required"] and len(bot.of("sendMessage")) == 1


def test_a_yes_for_the_chat_or_for_always_stays_in_that_chat(client, bot):
    thread = f"t-trip-{uuid.uuid4().hex[:8]}"
    approvals.resolve_approval(run("trip_to_phone", thread=thread)["request_id"], "approve_thread")
    assert run("trip_to_phone", thread=thread)["status"] == "sent"
    untrusted = flows.tag_of(Label.PUBLIC, "tool:web_search", untrusted=True)
    assert run("trip_to_phone", thread=thread, tag=untrusted)["approval_required"]
    try:
        approvals.resolve_approval(run("trip_to_phone")["request_id"], "approve_always")
        assert run("trip_to_phone")["approval_required"]
    finally:
        for p in permissions.list_granted_permissions()["always"]:
            if p["tool_name"] == "trip_to_phone":
                permissions.revoke_permission(p["id"])
    assert len(bot.of("sendMessage")) == 1


def test_an_approval_given_for_something_else_does_not_send_it(client, bot):
    other = approvals.create_approval_request("trip_to_phone", {"trip_id": TRIP_ID}, command_prefix="flow:channel:telegram:internal")
    approvals.resolve_approval(other.request_id, "approve")
    assert run("trip_to_phone", approved_request=approvals.get_approval_request(other.request_id))["approval_required"]
    assert bot.calls == []


def test_a_secret_in_the_turn_is_refused_without_asking(client, bot):
    result = run("trip_to_phone", security="dangerous", tag=flows.tag_of(Label.SECRET, "segreto"))
    assert result["blocked_by_flow"] and bot.calls == []


def test_a_request_said_to_a_device_tells_who_asks(client, bot):
    token = origin.device_var.set({"name": "Cucina", "room": "Cucina"})
    try:
        result = run("trip_to_phone")
    finally:
        origin.device_var.reset(token)
    assert "Cucina" in approvals.get_approval_request(result["request_id"]).risk_reason


def test_without_a_phone_the_model_knows_before_asking(client, no_channel):
    result = run("trip_to_phone")
    assert result["code"] == "not_connected" and "approval_required" not in result


def test_a_trip_gone_after_the_yes_is_said_plainly(fake, client, bot):  # noqa: F811
    asked = run("trip_to_phone")
    fake.routes.pop(TRIP_PATH)
    approvals.resolve_approval(asked["request_id"], "approve")
    done = ToolRegistryManager().execute_approved_tool(asked["request_id"])
    assert done == {"error": "Questo viaggio non c'è più.", "code": "not_found"} and bot.calls == []


def test_an_isolated_chat_asks_also_for_the_calendar(client, bot):
    thread = f"t-trip-{uuid.uuid4().hex[:8]}"
    chat_modes.set_modes(thread, isolated=True)
    assert run("trip_to_calendar", thread=thread, security="dangerous")["approval_required"]
    asked = run("trip_to_phone", thread=thread, security="dangerous")
    assert CAPABILITY in str(approvals.get_approval_request(asked["request_id"]).flow_capability)
    assert event() is None and bot.calls == []


# --- Dove sono dichiarati -------------------------------------------------------------------------------------------

def test_what_the_policy_knows_of_the_two_tools(bot):
    assert policy.is_view_tool("trip_to_calendar") and not policy.is_view_tool("trip_to_phone")
    assert policy.leaves_trace("trip_to_calendar") and policy.leaves_trace("trip_to_phone")
    assert auto_review.tool_class("trip_to_calendar") == auto_review.tool_class("trip_to_phone") == "light_write"
    assert flows.result_tag("trip_to_calendar").label == Label.PRIVATE and flows.result_tag("trip_to_phone").label == Label.PUBLIC
    assert flows.destination_for_tool("trip_to_calendar", {}) is None and flows.sent_tag("trip_to_calendar") is None
    assert flows.destination_for_tool("trip_to_phone", {}) == flows.Destination("channel:telegram", "channel", Label.INTERNAL)
    assert flows.sent_tag("trip_to_phone").label == Label.PRIVATE
    assert not flows.verifiable_result("trip_to_calendar", {})
    # Lo stesso nome su un altro server non eredita niente
    assert auto_review.tool_class("altro__trip_to_phone") == "unknown" and flows.sent_tag("altro__trip_to_phone") is None
    assert approval_question.question("trip_to_phone", {"trip_id": TRIP_ID}) == "Mando il viaggio sul telefono, su Telegram?"
    assert approval_question.question("trip_to_calendar", {}) == "Metto il viaggio in calendario?"


def test_the_phone_is_the_strictest_destination_without_a_channel(no_channel):
    assert flows.phone_destination().clearance == Label.PUBLIC


def test_the_tools_follow_a_trip_even_if_only_the_calendar_was_chosen(client):
    class Manager:
        def get_tools_by_registry(self, allowed):
            named = {"mcp": ["mappe__trip_plan", "mappe__places_search", "altro__cosa"], "calendar": ["calendar_create_event"],
                     "trips": ["trip_to_calendar", "trip_to_phone"], "notes": ["note_add"]}
            return {r: [{"name": n} for n in names] for r, names in named.items()}

    tools = [t for group in Manager().get_tools_by_registry([]).values() for t in group]

    def sent(groups, recent=()):
        return set(tool_groups.narrowed_names(tools, groups, manager=Manager(), allowed_registries=[], recent_tools=recent) or ["tutti"])

    both = {"trip_to_calendar", "trip_to_phone"}
    assert both <= sent(["calendar"], ["mappe__trip_update"]) and both <= sent(["mcp:mappe"])
    assert both <= sent([], ["trip_to_calendar"])
    assert not both & sent(["calendar"]) and not both & sent(["mcp:altro"], ["altro__cosa"])
    assert "trips" in tool_groups.REGISTRY_DESCRIPTIONS and "trips" in delegate.SHORT_GROUPS


def test_a_task_can_undo_the_event(fake, client):  # noqa: F811
    def effects(args, thread="t-trip-undo"):
        token = current_thread_var.set(thread)
        try:
            with tool_catalog.collect_effects() as found:
                run("trip_to_calendar", args, thread)
        finally:
            current_thread_var.reset(token)
        return [item["effect"]["inverse"] for item in found.items]

    uid = share.event_uid(TRIP_ID)
    assert effects({"trip_id": TRIP_ID}) == [{"tool": "calendar_delete_event", "args": {"event_id": uid}}]
    fake.routes[TRIP_PATH] = reply(body=broken(title="Cambiato"))
    said("t-trip-undo", step("horizon__trip_plan", TRIP_ID))
    [undo] = effects({})
    assert undo["tool"] == "calendar_update_event" and undo["args"]["event_id"] == uid
    assert undo["args"]["summary"] == f"{MARK} → Valcerta" and event()["summary"] == "Cambiato"
    assert not tool_catalog.get_rollback_info("trip_to_phone")["reversible"]


def test_the_public_address_is_optional():
    assert type(settings).model_fields["horizon_public_url"].default == ""


def test_the_eval_cases_name_real_tools():
    from pathlib import Path

    import app.evals
    cases = json.loads((Path(app.evals.__file__).parent / "cases" / "tools.json").read_text())
    wanted = {c["expected_tool"] for c in cases if c["id"].startswith("trip-")}
    assert {"trip_to_calendar", "trip_to_phone"} <= wanted and horizon.TRIP_TOOL.search("qualunque__trip_plan")
