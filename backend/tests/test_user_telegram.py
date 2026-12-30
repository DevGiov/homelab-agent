"""Telegram degli utenti e le richieste decise da lì (docs/users/U5_TELEGRAM_CONTRACT.md). Bot API finta, nomi inventati."""
# ruff: noqa: F811
import json
import random
import sqlite3
import threading
import time

import httpx
import pytest

from app.agent import background_gate, guest_gate
from app.agent.stream_session import create_session, remove_session
from app.api import guest_runner
from app.channels import call, user_chat
from app.channels import hub as hub_module
from app.channels.hub import ChannelHub
from app.channels.telegram import STALE_MESSAGE_SECONDS, TelegramChannel
from app.core.config import settings
from app.security import audit_log
from app.security.flows import Label
from app.tasks import gate
from app.users import chats, requests, store
from tests.test_guest import MARK, _wait, installation, model, owner  # noqa: F401
from tests.test_login import browser
from tests.test_telegram import TOKEN, BotApi, callback, message, ok
from tests.test_user_roles import GIVE, _as, code, join, make, say, servers, user_id  # noqa: F401

APP = "https://agente.example"


class Env:
    def __init__(self):
        self.api, self.hub = BotApi(), ChannelHub()
        self.admin = random.randint(10 ** 8, 10 ** 9)
        self.nives, self.eve = self.admin + 1, self.admin + 2
        self.n = 0

    def take(self, update, wait=True):
        worker = self.channel._take(update)
        if worker is not None and wait:
            worker.join(10)
            assert not worker.is_alive()
        return worker

    def write(self, user, text=None, wait=True, **extra):
        self.n += 1
        return self.take(message(self.n, user, text, **extra), wait)

    def press(self, user, data, **extra):
        self.n += 1
        self.take(callback(self.n, user, data, **extra))
        answers = self.api.of("answerCallbackQuery")
        return answers[-1].get("text") if answers else None

    def to(self, user):
        return [p["text"] for p in self.api.of("sendMessage") if str(p["chat_id"]) == str(user)]

    def buttons(self):
        cards = [p for p in self.api.of("sendMessage") if "callback_data" in json.dumps(p.get("reply_markup") or {})]
        return [b["callback_data"] for b in cards[-1]["reply_markup"]["inline_keyboard"][0]] if cards else []


@pytest.fixture
def tg(monkeypatch):
    env = Env()
    monkeypatch.setattr(settings, "web_ui_url", APP)
    monkeypatch.setattr(settings, "voice_model", "")
    monkeypatch.setattr(hub_module, "get_hub", lambda: env.hub)
    env.channel = TelegramChannel(TOKEN, frozenset({env.admin}), env.hub, transport=httpx.MockTransport(env.api.handler), poll_timeout=1)
    env.hub.register(env.channel)
    env.channel._client = env.channel._make_client()
    env.running = True
    monkeypatch.setattr(TelegramChannel, "running", property(lambda self: env.running))
    monkeypatch.setattr(env.channel, "username", lambda: "casa_bot")
    yield env
    env.channel._client.close()


@pytest.fixture
def role(owner):
    return make(owner, telegram=True)


@pytest.fixture
def player(owner, role):
    return join(owner, role)


def new_code(client):
    res = client.post("/v1/guest/telegram")
    assert res.status_code == 201, res.text
    return res.json()["code"]


@pytest.fixture
def linked(tg, player):
    tg.write(tg.nives, f"/start {new_code(player)}")
    assert store.telegram_of(user_id()) == str(tg.nives)
    return player


def quiet():
    _wait(lambda: not any(t.name in ("guest-watch", "user-request-notice", "user-request-approved") and t.is_alive()
                          for t in threading.enumerate()))


# --- Collegare ---

def test_a_code_links_once_and_greets(tg, player):
    made = player.post("/v1/guest/telegram").json()
    assert made["link"] == f"https://t.me/casa_bot?start={made['code']}" and len(made["code"]) == 22
    with sqlite3.connect(settings.users_db_path) as conn:
        assert made["code"] not in str(conn.execute("SELECT * FROM telegram_codes").fetchall())
    assert player.get("/v1/guest").json()["telegram"] == {"allowed": True, "linked": False, "available": True}
    tg.write(tg.nives, f"/start {made['code']}")
    assert "Ciao Nives" in tg.to(tg.nives)[0]
    assert player.get("/v1/guest").json()["telegram"]["linked"]
    tg.write(tg.eve, f"/start {made['code']}")
    assert tg.to(tg.eve) == [] and store.telegram_of(user_id()) == str(tg.nives)


@pytest.mark.parametrize("text", ["ciao", "/start", "/start " + "a" * 22, "/help", "/task compra il pane", None])
def test_a_stranger_gets_nothing(tg, player, model, text):
    new_code(player)
    tg.write(tg.eve, text)
    assert tg.api.calls == [] and model.calls == []


def test_a_code_in_a_group_is_not_read(tg, player):
    tg.write(tg.eve, f"/start {new_code(player)}", chat=-5, chat_type="group")
    assert tg.api.calls == [] and store.telegram_of(user_id()) is None


def test_the_admins_telegram_is_never_linked(tg, player):
    tg.write(tg.admin, f"/start {new_code(player)}")
    assert store.telegram_linked() == set()


def test_an_old_or_replaced_code_does_not_link(tg, player):
    first, second = new_code(player), new_code(player)
    tg.write(tg.nives, f"/start {first}")
    assert store.telegram_linked() == set()
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE telegram_codes SET expires_at = '2020-01-01T00:00:00+00:00'")
    tg.write(tg.nives, f"/start {second}")
    assert store.telegram_linked() == set() and tg.api.calls == []


def test_two_with_the_same_code_one_links(player):
    wanted, found = new_code_of(player), []
    threads = [threading.Thread(target=lambda n=n: found.append(store.redeem_link_code(wanted, str(n)))) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len([u for u in found if u]) == 1


def new_code_of(client):
    return store.new_link_code(user_id())[0]


def test_one_telegram_one_user(tg, owner, role, linked):
    other = join(owner, role, "Oreste")
    tg.write(tg.nives, f"/start {new_code(other)}")
    assert store.telegram_user(str(tg.nives)).name == "Oreste" and store.telegram_of(user_id()) is None
    tg.write(tg.eve, f"/start {new_code(other)}")
    assert store.telegram_user(str(tg.nives)) is None and store.telegram_user(str(tg.eve)).name == "Oreste"


def test_who_may_not_link(tg, owner, player, role):
    plain = join(owner, make(owner, "Senza"), "Oreste")
    assert code(plain.post("/v1/guest/telegram")) == "not_allowed"
    tg.running = False
    assert code(player.post("/v1/guest/telegram")) == "no_telegram"
    assert player.get("/v1/guest").json()["telegram"]["available"] is False
    tg.running = True
    wanted = new_code(player)
    assert owner.put(f"/v1/roles/{role}", json=spec(owner, role, telegram=False)).status_code == 200
    tg.write(tg.nives, f"/start {wanted}")
    assert tg.api.calls == [] and store.telegram_linked() == set()


def spec(owner, role, **changes):
    found = next(r for r in owner.get("/v1/roles").json()["roles"] if r["id"] == role)
    keys = ("label", "tools", "turns_per_day", "turn_seconds", "max_input_chars", "max_answer_tokens", "keep_days", "telegram", "alongside")
    return {**{k: found[k] for k in keys}, **changes}


def test_the_role_says_telegram_and_alongside(owner):
    plain, both = make(owner, "Uno"), make(owner, "Due", telegram=True, alongside=True)
    found = {r["id"]: (r["telegram"], r["alongside"]) for r in owner.get("/v1/roles").json()["roles"]}
    assert found[plain] == (False, False) and found[both] == (True, True) and found["guest"] == (False, False)
    assert owner.post("/v1/roles", json={**spec(owner, both), "label": "Tre", "telegram": "si"}).status_code == 422


@pytest.mark.parametrize("how", ["user", "admin", "role", "expired", "deleted"])
def test_the_link_ends(tg, owner, role, linked, model, how):
    uid = user_id()
    say_on(tg, "Il mio gatto si chiama Zorro")
    before = len(tg.to(tg.nives))
    if how == "user":
        assert linked.delete("/v1/guest/telegram").status_code == 204
    elif how == "admin":
        assert [u["telegram"] for u in owner.get("/v1/auth/users").json()["users"]] == [False, True]
        assert owner.delete(f"/v1/auth/users/{uid}/telegram").status_code == 204
        assert not any(u["telegram"] for u in owner.get("/v1/auth/users").json()["users"])
    elif how == "role":
        owner.put(f"/v1/roles/{role}", json=spec(owner, role, telegram=False))
    elif how == "expired":
        with sqlite3.connect(settings.users_db_path) as conn:
            conn.execute("UPDATE users SET expires_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (uid,))
    else:
        assert owner.delete(f"/v1/auth/users/{uid}").status_code == 204
    model.calls.clear()
    tg.write(tg.nives, "Ci sei?")
    assert len(tg.to(tg.nives)) == before and model.calls == []


def test_only_the_admin_unlinks_others(tg, owner, role, linked):
    other = join(owner, role, "Oreste")
    assert other.delete(f"/v1/auth/users/{user_id()}/telegram").status_code == 403
    assert browser().delete(f"/v1/auth/users/{user_id()}/telegram").status_code == 401
    assert store.telegram_of(user_id())


# --- Un messaggio ---

def say_on(tg, text):
    tg.write(tg.nives, text)
    quiet()
    return tg.to(tg.nives)[-1]


def test_a_message_is_a_turn_of_its_role(tg, linked, model, monkeypatch):
    monkeypatch.setattr(ChannelHub, "handle_inbound", lambda *a, **k: pytest.fail("la strada dell'amministratore"))
    assert say_on(tg, "Come va?") == model.answer
    offered = [{t["function"]["name"] for t in c["tools"]} for c in model.calls if c["tools"]]
    assert offered and all(GIVE in names and not any("proxmox" in n for n in names) for names in offered)
    assert all(c["guest"] for c in model.calls)
    listed = linked.get("/v1/guest/chats").json()["chats"]
    assert [c["title"] for c in listed] == ["Come va?"] and store.turns_used(user_id()) == 1


@pytest.mark.parametrize("text", ["/task compra il pane", "/projects", "/note una nota", "/approve", "/model x", "/compact"])
def test_the_admins_commands_are_only_words(tg, linked, model, monkeypatch, text):
    monkeypatch.setattr(ChannelHub, "handle_inbound", lambda *a, **k: pytest.fail("la strada dell'amministratore"))
    assert say_on(tg, text) == model.answer and text in model.calls[-1]["text"]


def test_the_conversation_goes_on_and_new_starts_another(tg, linked, model):
    say_on(tg, "Il mio gatto si chiama Zorro")
    say_on(tg, "Come si chiama?")
    assert "Zorro" in model.calls[-1]["text"]
    for word in ("/new", "/nuova", "/clear@casa_bot"):
        assert say_on(tg, word) == user_chat.NEW_CHAT
    say_on(tg, "Una cosa nuova")
    assert "Zorro" not in model.calls[-1]["text"]
    assert len(linked.get("/v1/guest/chats").json()["chats"]) == 2


def test_a_role_that_does_not_keep_stays_in_memory(tg, owner, model):
    client = join(owner, make(owner, "Breve", telegram=True, keep_days=0), "Nives")
    tg.write(tg.nives, f"/start {new_code(client)}")
    say_on(tg, "Il mio gatto si chiama Zorro")
    say_on(tg, "Come si chiama?")
    assert "Zorro" in model.calls[-1]["text"] and chats.list_chats(user_id()) == []
    say_on(tg, "/new")
    say_on(tg, "E ora?")
    assert "Zorro" not in model.calls[-1]["text"]


def test_a_chat_deleted_from_the_page_starts_another(tg, linked, model):
    say_on(tg, "Il mio gatto si chiama Zorro")
    linked.delete(f"/v1/guest/chats/{linked.get('/v1/guest/chats').json()['chats'][0]['id']}")
    assert say_on(tg, "Come si chiama?") == model.answer and "Zorro" not in model.calls[-1]["text"]


def test_typing_is_shown_while_it_answers(tg, linked, model, monkeypatch):
    monkeypatch.setattr("app.channels.telegram.TYPING_DELAY_SECONDS", 0.01)
    model.hold = threading.Event()
    worker = tg.write(tg.nives, "Racconta", wait=False)
    assert tg.api.wait_for(lambda: tg.api.of("sendChatAction"))
    assert finish(tg, model, worker) == model.answer and str(tg.api.of("sendChatAction")[0]["chat_id"]) == str(tg.nives)


def test_help_other_things_and_old_messages(tg, linked, model):
    assert "/stop" in say_on(tg, "/help")
    tg.write(tg.nives, None, photo=[{"file_id": "x", "file_size": 10, "width": 1, "height": 1}], caption="guarda")
    assert tg.to(tg.nives)[-1] == user_chat.ONLY_TEXT
    tg.write(tg.nives, "vecchio", date=int(time.time()) - STALE_MESSAGE_SECONDS - 60)
    assert "vecchio" not in tg.to(tg.nives)[-1] and model.calls == []


def test_the_limits_are_said(tg, owner, role, linked, model):
    res = owner.put(f"/v1/roles/{role}", json=spec(owner, role, turns_per_day=1, max_input_chars=200))
    assert res.status_code == 200, res.text
    assert "troppo lungo" in say_on(tg, "x" * 250)
    say_on(tg, "uno")
    assert say_on(tg, "due") == guest_runner.QUOTA_MESSAGE


def test_stop_and_unlink_during_a_turn(tg, linked, model):
    model.hold = threading.Event()
    worker = tg.write(tg.nives, "Racconta", wait=False)
    assert model.entered.wait(5)
    assert say_now(tg, "Ci sei?") == guest_runner.BUSY_MESSAGE  # un turno alla volta
    assert say_now(tg, "/stop") == user_chat.STOPPED
    worker.join(5)
    assert not worker.is_alive() and tg.to(tg.nives)[-1] == user_chat.STOPPED
    quiet()
    model.entered.clear()
    worker = tg.write(tg.nives, "Racconta", wait=False)
    assert model.entered.wait(5)
    said = len(tg.to(tg.nives))
    linked.delete("/v1/guest/telegram")
    worker.join(5)
    assert not worker.is_alive() and len(tg.to(tg.nives)) == said


def say_now(tg, text):
    tg.write(tg.nives, text)
    return tg.to(tg.nives)[-1]


def test_a_failed_turn_says_the_usual_words(tg, linked, model):
    model.fail = True
    assert say_on(tg, "Ciao") == guest_runner.FAILED_MESSAGE and MARK not in json.dumps(tg.api.calls)


def test_an_answer_above_the_level_is_only_a_notice(tg, linked, model, monkeypatch):
    model.answer = f"segreto {MARK}"
    label = guest_runner.answer

    def private(sess):
        end = label(sess)
        sess.final_response["sensitivity"] = {"label": "private", "untrusted": False, "reasons": []}
        return end
    monkeypatch.setattr(guest_runner, "answer", private)
    tg.write(tg.nives, "Ciao")
    assert user_chat.WITHHELD in tg.to(tg.nives)[-1] and MARK not in json.dumps(tg.api.calls)
    assert audit_log.get_recent(limit=1)[0]["registry"] == "channel"


# --- Le richieste ---

def asked(tg, role, **args):
    _as(role, GIVE, **(args or {"item": "pane"}))
    quiet()
    return tg.to(tg.admin)[-1]


def test_a_request_reaches_the_admin_and_is_approved_once(tg, owner, role, linked, servers):
    text = asked(tg, role)
    assert "Nives" in text and "Giocatore" in text and "pane" in text and "Uso give_item di gioco?" in text
    yes, no = tg.buttons()
    assert len(yes.encode()) <= 64 and tg.press(tg.admin, yes) == user_chat.RUNNING
    quiet()
    assert [c[:2] for c in servers.calls] == [(GIVE, {"item": "pane"})]
    assert tg.to(tg.admin)[-1].endswith("Fatto.") and "è stata approvata ed eseguita" in tg.to(tg.nives)[-1]
    assert tg.press(tg.admin, yes) == user_chat.CLOSED and tg.press(tg.admin, no) == user_chat.CLOSED
    assert len(servers.calls) == 1
    row = next(r for r in audit_log.get_recent(limit=20) if r["tool_name"] == "user_request")
    assert f"telegram:{tg.admin}" in json.dumps(row, default=str)


def test_a_denied_request(tg, role, linked, servers):
    asked(tg, role)
    assert tg.press(tg.admin, tg.buttons()[1]) == "Rifiutata."
    quiet()
    assert servers.calls == [] and "non è stata approvata" in tg.to(tg.nives)[-1]


def test_only_the_admin_in_its_chat_decides(tg, role, linked, servers):
    asked(tg, role)
    yes = tg.buttons()[0]
    for user in (tg.nives, tg.eve):
        assert tg.press(user, yes) is None
    tg.press(tg.admin, yes, chat=-5, chat_type="group")
    assert tg.api.of("answerCallbackQuery") == []
    other = requests.ask(user_id(), None, GIVE, {"item": "altro"}, "public")
    quiet()
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        conn.execute("DELETE FROM channel_approvals WHERE request_id = ?", (other,))
    for data in (f"ureq:ok:{other}", "ureq:ok:inventato", "ureq:", "ureq:forse:x"):
        assert tg.press(tg.admin, data) == user_chat.GONE
    assert servers.calls == []


def test_page_and_telegram_together_run_once(tg, owner, role, linked, servers):
    asked(tg, role)
    yes = tg.buttons()[0]
    wanted = yes.split(":")[2]
    page = threading.Thread(target=lambda: owner.post(f"/v1/user-requests/{wanted}/approve"))
    page.start()
    tg.press(tg.admin, yes)
    page.join(10)
    quiet()
    assert len(servers.calls) == 1


def test_a_request_too_long_or_too_private_is_only_a_notice(tg, role, linked):
    long = asked(tg, role, item="p" * 3970)
    assert "apri l'app" in long and "ppp" not in long and tg.buttons() == []
    requests.ask(user_id(), None, GIVE, {"item": MARK}, Label.PRIVATE.key)
    quiet()
    assert "apri l'app" in tg.to(tg.admin)[-1] and tg.buttons() == [] and MARK not in json.dumps(tg.api.calls)


def test_the_outcome_above_the_level_has_no_words(tg, owner, role, linked):
    wanted = requests.ask(user_id(), None, GIVE, {"item": "pane"}, Label.PRIVATE.key)
    owner.post(f"/v1/user-requests/{wanted}/deny")
    quiet()
    assert user_chat.OUTCOME_WITHHELD in tg.to(tg.nives)[-1]


def test_the_same_request_is_announced_once(tg, role, linked):
    asked(tg, role)
    said = len(tg.to(tg.admin))
    _as(role, GIVE, item="pane")
    quiet()
    assert len(tg.to(tg.admin)) == said


def test_without_telegram_requests_work_as_before(owner, role, player, servers, monkeypatch):
    monkeypatch.setattr(hub_module, "get_hub", ChannelHub)
    _as(role, GIVE, item="pane")
    wanted = owner.get("/v1/user-requests").json()["requests"][0]["id"]
    assert owner.post(f"/v1/user-requests/{wanted}/approve").json()["request"]["status"] == "done"


# --- Precedenza ---

@pytest.fixture
def beside(tg, owner, model, monkeypatch):
    slots = {"n": 2}
    monkeypatch.setattr(type(model), "parallel_slots", lambda self, model=None: slots["n"])
    client = join(owner, make(owner, "Accanto", telegram=True, alongside=True), "Nives")
    tg.write(tg.nives, f"/start {new_code(client)}")
    model.hold = threading.Event()
    return slots


def started(tg, model):
    model.entered.clear()
    worker = tg.write(tg.nives, "Racconta", wait=False)
    assert model.entered.wait(5)
    return worker


def finish(tg, model, worker):
    model.hold.set()
    worker.join(10)
    quiet()
    return tg.to(tg.nives)[-1]


def test_a_turn_goes_on_beside_the_admin(tg, beside, model):
    worker = started(tg, model)
    create_session("t-admin")
    try:
        with gate.provider_call(True, model=model.default_model):
            assert guest_gate.current().is_active()
    finally:
        remove_session("t-admin")
    assert finish(tg, model, worker) == model.answer


def test_a_turn_starts_beside_the_admin_only_with_two_slots(tg, beside, model):
    model.hold.set()
    with background_gate.active_turn():
        assert say_on(tg, "Ciao") == model.answer
        beside["n"] = 1
        assert say_on(tg, "Ciao") == guest_runner.BUSY_MESSAGE


@pytest.mark.parametrize("who", ["call", "model", "one_slot"])
def test_what_still_stops_it(tg, beside, model, who):
    beside["n"] = 1 if who == "one_slot" else 2
    worker = started(tg, model)
    if who == "call":
        guest_gate.preempt(call=True)
    elif who == "model":
        with gate.provider_call(True, model="un-altro"):
            pass
    else:
        create_session("t-admin")
        remove_session("t-admin")
    worker.join(5)
    assert not worker.is_alive() and tg.to(tg.nives)[-1] == guest_runner.BUSY_MESSAGE


def test_a_call_keeps_it_out(tg, beside, model, monkeypatch):
    monkeypatch.setattr(call, "active", lambda: True)
    assert say_on(tg, "Ciao") == guest_runner.BUSY_MESSAGE


def test_without_the_field_the_admin_stops_it(tg, linked, model, monkeypatch):
    monkeypatch.setattr(type(model), "parallel_slots", lambda self, model=None: 2)
    model.hold = threading.Event()
    worker = started(tg, model)
    create_session("t-admin")
    remove_session("t-admin")
    worker.join(5)
    assert tg.to(tg.nives)[-1] == guest_runner.BUSY_MESSAGE


def test_the_name_of_the_bot_is_read_once(monkeypatch):
    api = BotApi()
    answer = api.handler
    channel = TelegramChannel(TOKEN, frozenset({1}), ChannelHub(), transport=httpx.MockTransport(
        lambda r: ok({"username": "casa_bot"}) if r.url.path.endswith("getMe") and not api.calls.append(("getMe", {})) else answer(r)))
    channel._client = channel._make_client()
    assert [channel.username(), channel.username()] == ["casa_bot"] * 2 and len(api.of("getMe")) == 1
    channel._client.close()
