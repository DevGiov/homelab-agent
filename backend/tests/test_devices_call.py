"""La chiamata di un dispositivo (`/v1/devices/call`): il protocollo di quella della Web UI con le regole della sezione 4 di
docs/channels/DEVICES_DESIGN.md. Microfono, trascrizione, sintesi e turni sono quelli finti di test_call; nessuna rete."""
import asyncio
import sqlite3
import time

import anyio
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_call import Line, final, phone  # noqa: F401
from test_channels import FakeChannel
from test_tasks import _until

from app.api import agent_runner
from app.api.main import api
from app.api.routes import devices as device_routes
from app.channels import call, call_audio, call_news, telegram
from app.channels import hub as hub_module
from app.channels.base import VOICE
from app.core import runtime_settings
from app.core.config import settings
from app.devices import conversation, profile, registry
from app.devices import phone as to_phone
from app.memory import thread_store
from app.security import flows
from app.tasks import store

WAIT_SECONDS = 10


def bounded(ws):
    """Il socket di prova aspetta per sempre: se un evento non arriva, qui il test fallisce invece di restare appeso."""
    async def receive():
        with anyio.fail_after(WAIT_SECONDS):
            return await ws._send_rx.receive()

    ws.receive = lambda: ws.portal.call(receive)
    return ws


def make(kind="speaker", name="Speaker", room="Cucina", **fields):
    return registry.create(name, kind, room=room, **fields)


class Telegram(FakeChannel):
    def __init__(self, owner="42"):
        super().__init__(telegram.CHANNEL_ID)
        self.owner = owner

    def owner_chat(self):
        return self.owner


@pytest.fixture
def telegram_hub(monkeypatch):
    hub = hub_module.ChannelHub()
    monkeypatch.setattr(hub_module, "_hub", hub)
    return hub


@pytest.fixture
def house(phone):  # noqa: F811
    with TestClient(api) as client:
        open_lines = []

        def dial(key, path="/v1/devices/call", start=None, **kwargs):
            manager = client.websocket_connect(path, **kwargs)
            line = Line(bounded(manager.__enter__()))
            open_lines.append((manager, line))
            line.ws.send_json(start or {"type": "start", "device_key": key, "protocol": 1})
            line.until("ready")
            line.until("state", state="listening")
            return line

        client.dial = dial
        yield client
        for manager, line in open_lines:
            try:
                if "ended" not in line.kinds():
                    line.end()
            finally:
                manager.__exit__(None, None, None)


def ask(phone, line, word="domanda"):  # noqa: F811
    """Una frase, e il turno che ne nasce."""
    before = len(phone.turns)
    phone.words = [word]
    line.say()
    line.until("turn")
    assert len(phone.turns) == before + 1
    return phone.turns[-1][1]


def said_after_the_greeting(phone):  # noqa: F811
    return phone.texts()[1:]


def test_a_device_talks_in_its_own_conversation(phone, house):  # noqa: F811
    device, key = make(name="Speaker cucina")
    line = house.dial(key)
    session = ask(phone, line, "che ore sono")
    task, _, options = phone.turns[0]
    assert (task, options["channel"], options["channel_chat"]) == ("che ore sono", VOICE, device.id)
    assert options["device"] == {"name": "Speaker cucina", "room": "Cucina"} and "security_mode" not in options
    assert session.thread_id == conversation.current(device)
    assert thread_store.get_thread_title(session.thread_id) == "Speaker cucina"
    session.note_content(flows.PUBLIC_TAG)
    session.put({"type": "content", "delta": "Sono le cinque. "})
    line.until("audio")
    assert phone.texts()[-1] == "Sono le cinque. "


def age(thread_id, seconds):
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        conn.execute("UPDATE thread_messages SET created_at = datetime('now', ?) WHERE thread_id = ?",
                     (f"-{seconds} seconds", thread_id))


def test_the_conversation_continues_for_ten_minutes():
    device, _ = make(name="Orologio")
    first = conversation.current(device)
    assert conversation.current(device) == first  # ancora vuota: non se ne apre un'altra
    thread_store.save_user_message(first, "ciao")
    age(first, 590)
    assert conversation.current(device) == first
    age(first, 601)
    second = conversation.current(device)
    assert second != first and thread_store.get_thread_title(second) == "Orologio"
    assert thread_store.get_thread_messages(first)  # quella di prima resta nell'elenco
    other, _ = make(name="Altro")
    assert conversation.current(other) not in (first, second)


def test_after_ten_minutes_a_phrase_starts_a_new_conversation(phone, house):  # noqa: F811
    device, key = make()
    line = house.dial(key)
    first = ask(phone, line)
    final(first, "Sì.", sensitivity=flows.PUBLIC_TAG.to_dict())
    line.until("state", state="listening")
    thread_store.save_user_message(first.thread_id, "domanda")
    age(first.thread_id, 700)
    assert ask(phone, line).thread_id != first.thread_id


# --- La chiave ------------------------------------------------------------------------------------------------

def _refused(client, start, **kwargs):
    with client.websocket_connect("/v1/devices/call", **kwargs) as ws:
        bounded(ws)
        ws.send_json(start)
        return ws.receive_json()


def test_only_an_enabled_devices_key_opens_the_call(monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(settings, "api_secret_key", "chiave-api")
    client, (device, key) = TestClient(api), make()
    unknown = {"type": "error", "message": "Chiave del dispositivo mancante o non valida."}
    for start in ({"type": "start", "protocol": 1}, {"type": "start", "protocol": 1, "device_key": "chiave-api"},
                  {"type": "start", "protocol": 1, "device_key": "x" * 43}):
        assert _refused(client, start) == unknown
    registry.update(device.id, enabled=False)
    assert _refused(client, {"type": "start", "protocol": 1, "device_key": key}) == unknown
    # La chiave del dispositivo non è quella dell'API: la chiamata della Web UI non si apre
    with client.websocket_connect("/v1/voice/call") as ws:
        bounded(ws)
        ws.send_json({"type": "start", "api_key": key})
        assert ws.receive_json() == {"type": "error", "message": "Chiave API mancante o non valida."}


@pytest.mark.parametrize("extra", [{"security_mode": "dangerous"}, {"thread_id": "thread_1"}, {"provider": "x"},
                                   {"api_key": "x"}, {"protocol": 2}])
def test_the_device_chooses_nothing_else(extra):
    _, key = make()
    with pytest.raises(WebSocketDisconnect):
        _refused(TestClient(api), {"type": "start", "device_key": key, "protocol": 1, **extra})


def test_a_device_is_not_a_page(phone, house):  # noqa: F811
    _, key = make()
    house.dial(key, headers={"origin": "https://altrove.example"})


# --- Ciò che si può dire ----------------------------------------------------------------------------------------

def label(name):
    return flows.tag_of(name, "prova") if name != "public" else flows.PUBLIC_TAG


@pytest.mark.parametrize("clearance, written, heard", [
    ("internal", "internal", True), ("internal", "public", True), ("internal", "private", False), ("internal", None, False),
    ("private", "private", True), ("private", None, True), ("private", "secret", False), ("public", "internal", False),
])
def test_an_answer_above_the_clearance_is_not_spoken(phone, house, clearance, written, heard):  # noqa: F811
    _, key = make(clearance=clearance)
    line = house.dial(key)
    session = ask(phone, line)
    if written:
        session.note_content(label(written))
    session.put({"type": "content", "delta": "Primo dato. Secondo dato. "})
    final(session, "Primo dato. Secondo dato.")
    line.until("state", state="listening")
    assert said_after_the_greeting(phone) == (["Primo dato. ", "Secondo dato. "] if heard else [call.PRIVATE_DATA])


def test_a_sentence_with_a_personal_datum_is_checked_by_itself(phone, house):  # noqa: F811
    _, key = make()
    line = house.dial(key)
    session = ask(phone, line)
    session.note_content(flows.PUBLIC_TAG)
    session.put({"type": "content", "delta": "Eccolo. Il conto è IT60X0542811101000000123456. Poi altro. "})
    final(session)
    line.until("state", state="listening")
    assert said_after_the_greeting(phone) == ["Eccolo. ", call.PRIVATE_DATA]


@pytest.mark.parametrize("sensitivity, heard", [(flows.PUBLIC_TAG.to_dict(), True), (None, False)])
def test_an_answer_that_was_not_streamed_needs_its_label_too(phone, house, sensitivity, heard):  # noqa: F811
    _, key = make()
    line = house.dial(key)
    final(ask(phone, line), "Tutto spento.", sensitivity=sensitivity)
    line.until("state", state="listening")
    assert said_after_the_greeting(phone) == ["Tutto spento." if heard else call.PRIVATE_DATA]


def test_the_check_on_what_was_heard_sees_what_was_really_said(phone, house):  # noqa: F811
    _, key = make()
    line = house.dial(key)
    session = ask(phone, line)
    phone.speech_seconds = 3
    session.put({"type": "content", "delta": "Il saldo è alto. "})
    line.until("audio")
    phone.words = [None, "basta"]
    line.say()
    line.until("resume")
    line.say()
    line.until("heard", text="basta")
    assert phone.checks[-1][0].words == call.PRIVATE_DATA


def test_fixed_phrases_and_fillers_are_said_even_by_a_public_device(phone, house, telegram_hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(call, "WAITING", ((0.05, ("Vediamo.",)),))
    _, key = make(clearance="public")
    line = house.dial(key)
    assert phone.texts() == [call.READY, "Vediamo."]
    for ending, expected in ((dict(task={"task_id": "tsk_x"}), call.DELEGATED), (dict(approval_required=True), to_phone.IN_APP),
                             (None, call.FAILED)):
        session = ask(phone, line)
        line.until("audio")  # il riempitivo, già pronto
        if ending is None:
            session.put({"type": "error", "error": "modello spento"})
        else:
            final(session, **ending)
        line.until("state", state="listening")
        assert phone.texts()[-1] == expected
    assert call.PRIVATE_DATA not in phone.texts()


def test_a_clearance_lowered_during_a_call_holds_from_the_next_sentence(phone, house):  # noqa: F811
    device, key = make()
    line = house.dial(key)
    assert house.patch(f"/v1/devices/{device.id}", json={"clearance": "public"}).status_code == 200
    final(ask(phone, line), "Interno.", sensitivity=label("internal").to_dict())
    line.until("state", state="listening")
    assert said_after_the_greeting(phone) == [call.PRIVATE_DATA]


def test_the_web_call_has_no_clearance_of_its_own(phone, house):  # noqa: F811
    line = house.dial("", path="/v1/voice/call", start={"type": "start"})
    final(ask(phone, line), "Riservato.", sensitivity=label("private").to_dict())
    line.until("audio")
    assert phone.texts()[-1] == "Riservato."


# --- Le conferme ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("channel, phrase", [(Telegram(), to_phone.SENT), (Telegram(owner=None), to_phone.IN_APP),
                                             (None, to_phone.IN_APP)])
def test_a_device_never_asks_for_a_spoken_approval(phone, house, telegram_hub, channel, phrase):  # noqa: F811
    if channel:
        telegram_hub.register(channel)
    _, key = make(clearance="public")
    line = house.dial(key)
    final(ask(phone, line), approval_required=True, request_id="apr_x")
    line.until("audio")
    assert phone.texts()[-1] == phrase
    line.until("state", state="listening")
    assert call.APPROVAL not in phone.texts()


# --- I lavori in background -----------------------------------------------------------------------------------

def _job(origin_chat, request, tag=flows.PUBLIC_TAG):
    return store.create("t-lavoro-disp", request, "act", {}, "llamacpp", tag=tag.to_dict(),
                        origin_channel=VOICE if origin_chat else None, origin_chat=origin_chat)


def _set(task, status):
    store.set_status(task["task_id"], status)
    return task


def test_a_device_hears_only_its_own_jobs(phone, house, monkeypatch):  # noqa: F811
    monkeypatch.setattr(call_news, "spoken", lambda task: (f"Finito {task['request']}.", flows.Tag.from_dict(task["tag"])))
    device, key = make()
    line = house.dial(key)
    web, other, mine = (_set(_job(chat, name), store.WORKING) for chat, name in
                        ((None, "web"), ("dev_altro", "altro"), (device.id, "mio")))
    time.sleep(0.2)
    _set(web, store.COMPLETED), _set(other, store.COMPLETED)
    time.sleep(0.2)
    _set(mine, store.COMPLETED)
    assert line.until("news")["task_id"] == mine["task_id"]
    line.until("audio")
    assert said_after_the_greeting(phone) == ["Finito mio."] and line.kinds().count("news") == 1


def test_private_news_and_a_waiting_job_are_not_read(phone, house, telegram_hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(call_news.llm_calls, "call_llm", lambda *a, **k: {"content": "Il saldo è alto."})
    telegram_hub.register(Telegram())
    device, key = make()
    line = house.dial(key)
    private = _set(_job(device.id, "leggi il conto", flows.tag_of("private", "prova")), store.WORKING)
    time.sleep(0.2)
    _set(private, store.COMPLETED)
    line.until("news", task_id=private["task_id"])
    line.until("audio")
    assert phone.texts()[-1] == call.PRIVATE_DATA
    line.until("state", state="listening")
    waiting = _set(_job(device.id, "apri il cancello"), store.WORKING)
    time.sleep(0.2)
    _set(waiting, store.INPUT_REQUIRED)
    line.until("news", task_id=waiting["task_id"])
    line.until("audio")
    assert phone.texts()[-1] == to_phone.SENT
    assert not any("cancello" in text or "saldo" in text for text in phone.texts())
    _set(waiting, store.CANCELED)


# --- Una chiamata per ingresso, e la revoca ----------------------------------------------------------------------

def test_one_call_per_device_and_one_of_the_web_ui(phone, house):  # noqa: F811
    (_, first_key), (_, second_key) = make(name="uno"), make(name="due")
    web = house.dial("", path="/v1/voice/call", start={"type": "start"})
    one, two = house.dial(first_key), house.dial(second_key)
    for line in (web, one, two):  # nessuna ha chiuso le altre
        final(ask(phone, line), "Sì.", sensitivity=flows.PUBLIC_TAG.to_dict())
        line.until("state", state="listening")
    again = house.dial(first_key)
    assert one.until("ended")["reason"] == call.TAKEN_OVER
    for line in (web, two, again):
        ask(phone, line)


REVOCATIONS = {
    "disabled": (lambda client, i: client.patch(f"/v1/devices/{i}", json={"enabled": False}), "Dispositivo disattivato."),
    "deleted": (lambda client, i: client.delete(f"/v1/devices/{i}"), "Dispositivo eliminato."),
    "new key": (lambda client, i: client.post(f"/v1/devices/{i}/key"), "La chiave del dispositivo è cambiata."),
}


@pytest.mark.parametrize("how", REVOCATIONS)
def test_a_revoked_device_is_cut_off_in_the_middle_of_a_call(phone, house, how):  # noqa: F811
    revoke, reason = REVOCATIONS[how]
    device, key = make()
    other, other_key = make(name="altro")
    line, bystander = house.dial(key), house.dial(other_key)
    session = ask(phone, line, "apri il cancello")
    assert session.is_active()
    assert revoke(house, device.id).is_success
    assert line.until("ended")["reason"] == reason  # subito, senza che il dispositivo dica altro
    assert phone.stopped == [session.thread_id] and "audio" not in line.kinds()[line.kinds().index("turn"):]
    with house.websocket_connect("/v1/devices/call") as ws:
        bounded(ws)
        ws.send_json({"type": "start", "device_key": key, "protocol": 1})
        assert ws.receive_json()["type"] == "error"
    ask(phone, bystander)


def test_a_change_that_is_not_a_revocation_leaves_the_call(phone, house):  # noqa: F811
    device, key = make()
    line = house.dial(key)
    assert house.patch(f"/v1/devices/{device.id}", json={"room": "Studio", "enabled": True}).status_code == 200
    ask(phone, line)
    assert phone.turns[0][2]["device"]["room"] == "Studio"


@pytest.mark.parametrize("change", [lambda i: registry.update(i, enabled=False), registry.delete, registry.new_key])
def test_a_revocation_nobody_announced_stops_the_next_phrase(phone, house, change):  # noqa: F811
    device, key = make()
    line = house.dial(key)
    change(device.id)
    phone.words = ["apri il cancello"]
    line.say()
    line.until("ended")
    assert phone.turns == []


def test_a_device_revoked_while_its_call_was_starting_gets_nothing(phone, house, monkeypatch):  # noqa: F811
    device, key = make()
    monkeypatch.setattr(device_routes, "unable", lambda *a: registry.update(device.id, enabled=False) and None)
    with house.websocket_connect("/v1/devices/call") as ws:
        bounded(ws)
        ws.send_json({"type": "start", "device_key": key, "protocol": 1})
        line = Line(ws)
        assert line.until("ended")["reason"] == "Dispositivo disattivato."
    assert not {"ready", "state", "audio"} & set(line.kinds())


def test_a_device_that_is_gone_hears_only_public_things():
    """Fra l'eliminazione e il taglio della chiamata una frase può ancora essere in sintesi."""
    device, _ = make(kind="wearable")
    limit = profile.call_profile(device).clearance
    assert limit() == flows.Label.PRIVATE
    registry.delete(device.id)
    assert limit() == flows.Label.PUBLIC


def test_nothing_leaves_a_call_that_was_cut():
    sent = []

    class Socket:
        async def send_text(self, text):
            sent.append(text)

        async def receive(self):
            await asyncio.sleep(60)

    async def scenario():
        talk = call.Call(Socket(), call.CallOptions())
        await talk._send({"type": "uno"})
        talk.cut("basta")
        with pytest.raises(call.HungUp, match="basta"):
            await talk._send({"type": "due"})
        assert await talk.run() == "basta"

    asyncio.run(scenario())
    assert sent == ['{"type": "uno"}']


def test_the_audio_of_a_device_follows_the_rule_of_the_call(phone, house, monkeypatch):  # noqa: F811
    saved = []
    runtime_settings.reset("voice")
    monkeypatch.setattr(call_audio, "save", lambda samples, **k: saved.append(k["thread_id"]))
    _, key = make()
    line = house.dial(key)
    ask(phone, line)
    assert saved == []  # non conservato, finché l'utente non lo sceglie
    runtime_settings.update("voice", {"fields": {"keep_call_audio": "on"}})
    kept = house.dial(key)
    session = ask(phone, kept)
    kept.end()
    assert saved == [session.thread_id]
    runtime_settings.reset("voice")


@pytest.mark.parametrize("how", REVOCATIONS)
def test_a_revocation_also_stops_the_turn_of_a_call_that_was_replaced(phone, house, how):  # noqa: F811
    revoke, _ = REVOCATIONS[how]
    device, key = make()
    first = house.dial(key)
    session = ask(phone, first, "apri il cancello")
    second = house.dial(key)
    assert first.until("ended")["reason"] == call.TAKEN_OVER
    assert session.is_active() and phone.stopped == []  # chi subentra non ferma niente
    assert revoke(house, device.id).is_success
    assert phone.stopped == [session.thread_id] and not session.is_active()
    second.until("ended")


def test_a_revocation_while_the_phrase_is_being_sent_stops_its_turn(phone, house, monkeypatch):  # noqa: F811
    """La revoca arriva prima che il messaggio sia tra quelli da ritirare: chi lo manda ricontrolla."""
    device, key = make()
    line = house.dial(key)

    def submit(task, thread_id, **options):
        registry.update(device.id, enabled=False)
        call.revoke(device.id, "Dispositivo disattivato.")
        return phone.submit(task, thread_id, **options)

    monkeypatch.setattr(agent_runner, "submit_turn", submit)
    phone.words = ["apri il cancello"]
    line.say()
    assert line.until("ended")["reason"] == "Dispositivo disattivato."
    assert _until(lambda: phone.stopped == [phone.turns[0][1].thread_id])


def test_only_the_turns_still_working_are_kept_for_a_revocation(phone, house):  # noqa: F811
    device, key = make()
    line = house.dial(key)
    first = ask(phone, line)
    final(first, "Sì.", sensitivity=flows.PUBLIC_TAG.to_dict())
    line.until("state", state="listening")
    second = ask(phone, line, "ancora")
    assert [s.session for s in call._sent[device.id]] == [second]
