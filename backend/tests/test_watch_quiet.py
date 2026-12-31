"""Le ore di silenzio degli avvisi (docs/automations/WATCHES_DESIGN.md, 4): si controlla lo stesso, i messaggi aspettano la fine,
le allerte no."""
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.automations.watches import judge, quiet, service, store
from app.core.config import settings
from app.registry import web_search
from app.security import flows, network, policy
from app.security.flows import Label
from tests.test_watches import SHOP, WORLD, ad, alerts, both, shop, world  # noqa: F401

NIGHT, END = "2027-01-11 02:00", "2027-01-11 09:00"
FAILING, STOPPED = "non riesce a controllare", "Ho fermato l'avviso"
DOWN = {"error": "giù"}


def rome(local):
    return datetime.fromisoformat(local).replace(tzinfo=ZoneInfo("Europe/Rome")).astimezone(timezone.utc)


@pytest.fixture
def house(world, monkeypatch):  # noqa: F811
    """La casa è in Italia e tace da mezzanotte alle 9. `at`: il giro dello scheduler a quell'ora di casa."""
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    monkeypatch.setattr(settings, "watch_quiet_hours", "00:00-09:00")

    def at(local, answer=None):
        if answer is not None:
            world.servers.answer = answer
        world.now = rome(local)
        before = len(world.hub.sent)
        service.tick(world.now)
        return [m["text"] for m in world.hub.sent[before:]]

    world.at = at
    yield world
    monkeypatch.undo()
    time.tzset()


def outcome(watch):
    return store.get(watch["id"])["last_outcome"]


def held_until(watch):
    return service.view(store.get(watch["id"]))["held_until"]


def fail_thrice(house):
    """Tre controlli non riusciti di notte, l'ultimo alle 5."""
    return [t for hour in ("01", "03", "05") for t in _checked(house, f"2027-01-11 {hour}:00", DOWN)]


def _checked(house, local, answer):
    """Un controllo a quell'ora, che l'avviso lo abbia in programma o no."""
    for watch in store.all_watches():
        store.update(watch["id"], next_check_at=store.stamp(rome(local)))
    return house.at(local, answer)


# --- Le novità --------------------------------------------------------------------------------------

def test_the_news_of_a_night_leave_together_at_the_end(house):
    watch = house.new(below=200)
    assert _checked(house, NIGHT, shop(ad(1, 100))) == []
    assert (outcome(watch), held_until(watch)) == ("quiet", "09:00")
    assert _checked(house, "2027-01-11 08:00", shop(ad(1, 100), ad(2, 120))) == []
    assert house.at("2027-01-11 08:59") == []
    texts = house.at(END)
    assert len(texts) == 1 and "2 novità" in texts[0] and "Portatile 1" in texts[0] and "Portatile 2" in texts[0]
    assert (outcome(watch), held_until(watch)) == ("found", "")
    assert house.at("2027-01-11 09:01") == [] and _checked(house, "2027-01-11 12:00", None) == []


def test_they_do_not_wait_for_the_next_check(house):
    watch = house.new(below=200, every_minutes=60 * 24 * 7)
    assert _checked(house, NIGHT, shop(ad(1, 100))) == []
    calls = len(house.servers.calls)
    assert len(house.at("2027-01-11 09:01")) == 1
    assert len(house.servers.calls) == calls and store.get(watch["id"])["unread"] == 1


def test_an_alert_leaves_at_once_and_the_rest_of_the_watch_waits(house):
    house.servers.answer = alerts(0)
    watch = house.new(tool=WORLD, what="Allerta meteo a Borgofinto")
    other = {"id": "vento:1", "level": 1, "text": "Raffiche sul crinale"}
    both_kinds = alerts(2)
    texts = _checked(house, NIGHT, {**both_kinds, "alerts": [*both_kinds["alerts"], other]})
    assert len(texts) == 1 and "livello 2" in texts[0] and "Raffiche" not in texts[0]
    assert held_until(watch) == "09:00"
    texts = house.at(END)
    assert len(texts) == 1 and "Raffiche" in texts[0] and "livello 2" not in texts[0]


def test_the_troubles_of_an_alerts_watch_wait(house):
    house.servers.answer = alerts(0)
    house.new(tool=WORLD, what="Allerta meteo a Borgofinto")
    assert fail_thrice(house) == []
    assert FAILING in house.at(END)[0]


def test_an_alert_the_limit_held_yesterday_leaves_at_midnight(house, monkeypatch):
    monkeypatch.setattr(service, "NOTICES_PER_DAY", 1)
    house.servers.answer = alerts(0)
    house.new(tool=WORLD)
    assert len(_checked(house, "2027-01-10 20:00", alerts(1))) == 1
    assert _checked(house, "2027-01-10 22:00", alerts(2)) == []
    assert "livello 2" in house.at("2027-01-11 00:01")[0]


def test_news_held_by_the_limit_of_the_day_leave_the_next_day_without_a_check(house, monkeypatch):
    monkeypatch.setattr(service, "NOTICES_PER_DAY", 1)
    monkeypatch.setattr(settings, "watch_quiet_hours", "")
    watch = house.new(below=200, every_minutes=60 * 24 * 7)
    assert len(_checked(house, "2027-01-10 12:00", shop(ad(1, 100)))) == 1
    assert _checked(house, "2027-01-10 14:00", shop(ad(2, 100))) == []
    assert outcome(watch) == "capped" and house.at("2027-01-10 23:59") == []
    assert "Portatile 2" in house.at("2027-01-11 00:00")[0] and outcome(watch) == "found"


def test_the_limit_counts_messages_on_the_day_they_leave(house, monkeypatch):
    monkeypatch.setattr(service, "NOTICES_PER_DAY", 1)
    watch = house.new(below=200)
    assert _checked(house, "2027-01-11 00:30", shop(ad(1, 100))) == []
    assert len(house.at(END)) == 1
    assert _checked(house, "2027-01-11 12:00", shop(ad(2, 100))) == []
    assert outcome(watch) == "capped"


def test_a_page_that_changes_all_night_is_said_once(house, monkeypatch):
    class Page:
        status, headers, final_url, body = 200, {"content-type": "text/plain"}, "https://example.org/a", b"uno"

    monkeypatch.setattr(network, "require_approval_unless_listed", lambda *a, **k: None)
    monkeypatch.setattr(network, "fetch", lambda url, **k: Page)
    house.new(tool="http_get", args={"url": "https://example.org/a"})
    for hour, body in (("02", b"due"), ("04", b"tre"), ("06", b"quattro")):
        Page.body = body
        assert _checked(house, f"2027-01-11 {hour}:00", None) == []
    texts = house.at(END)
    assert len(texts) == 1 and "una novità" in texts[0] and texts[0].count("la pagina è cambiata") == 1


def test_what_waits_keeps_its_label(house, monkeypatch):
    def classed(label):
        monkeypatch.setattr(flows, "mcp_flow_settings", lambda: {"scout": flows.McpFlowSetting(label, True, Label.PUBLIC, True)})

    house.new(below=200)
    classed(Label.PRIVATE)
    _checked(house, NIGHT, shop(ad(1, 100)))
    classed(Label.PUBLIC)
    _checked(house, "2027-01-11 05:00", shop(ad(1, 100)))
    assert _checked(house, "2027-01-11 06:00", DOWN) == []
    house.at(END)
    assert house.hub.sent[-1]["tag"].label == Label.PRIVATE
    _checked(house, "2027-01-11 12:00", shop(ad(2, 100)))
    assert house.hub.sent[-1]["tag"].label == Label.PUBLIC, "ciò che è partito non pesa più"


# --- I guai -----------------------------------------------------------------------------------------

def test_a_failing_source_is_said_at_the_end(house):
    watch = house.new()
    assert fail_thrice(house) == []
    assert held_until(watch) == "09:00"
    texts = house.at(END)
    assert len(texts) == 1 and FAILING in texts[0]
    assert _checked(house, "2027-01-11 12:00", DOWN) == [] and house.at("2027-01-11 12:01") == []


def test_a_trouble_over_before_the_end_is_not_said_and_the_next_one_is(house):
    watch = house.new()
    fail_thrice(house)
    assert _checked(house, "2027-01-11 07:00", shop()) == []
    assert house.at(END) == [] and held_until(watch) == ""
    texts = [t for hour in (10, 14, 20) for t in _checked(house, f"2027-01-11 {hour}:00", DOWN)]
    assert len(texts) == 1 and FAILING in texts[0]


def test_a_source_back_at_night_still_lets_the_missing_model_be_said(house):
    house.new(condition="in buone condizioni", every_minutes=60 * 24 * 7)
    fail_thrice(house)
    house.model.failure = judge.NotJudged(True)
    _checked(house, "2027-01-11 06:00", shop(ad(1, 100)))  # la fonte è ripartita: quel guaio non si dice
    assert house.at(END) == []
    texts = house.at("2027-01-11 18:30")
    assert len(texts) == 1 and "non riesco a valutare" in texts[0]


def test_a_missing_model_is_said_at_the_end(house):
    house.new(condition="in buone condizioni", every_minutes=60 * 24 * 7)
    house.model.failure = judge.NotJudged(True)
    _checked(house, "2027-01-10 12:00", shop(ad(1, 100)))
    assert house.at("2027-01-11 01:00") == [] and store.held(store.all_watches()[0]["id"])
    texts = house.at(END)
    assert len(texts) == 1 and "non riesco a valutare" in texts[0]


def test_a_model_back_before_the_end_leaves_only_the_news(house):
    house.new(condition="in buone condizioni", every_minutes=60 * 24 * 7)
    house.model.failure = judge.NotJudged(True)
    _checked(house, "2027-01-10 12:00", shop(ad(1, 100)))
    house.at("2027-01-11 01:00")
    house.model.failure = None
    assert house.at("2027-01-11 02:00") == []
    texts = house.at(END)
    assert len(texts) == 1 and "Portatile 1" in texts[0]
    assert not store.get(store.all_watches()[0]["id"])["trouble_told"]


@pytest.mark.parametrize("back", [False, True])
def test_a_silent_source_waits_and_is_not_said_if_it_answers_again(house, back):
    house.servers.answer = both([], [])
    house.new(below=200)
    for day in (11, 12, 13, 14):
        assert _checked(house, f"2027-01-{day} 02:00", both([], down="subito")) == []
    if back:
        _checked(house, "2027-01-14 05:00", both([], []))
    texts = house.at("2027-01-14 09:00")
    assert texts == [] if back else len(texts) == 1 and "«subito» non risponde" in texts[0]


# --- Fermato, scaduto, in pausa, eliminato ----------------------------------------------------------

def stop_at_night(house, monkeypatch, local="2027-01-11 03:00"):
    monkeypatch.setattr(policy, "declared_read_only", lambda name: False)
    texts = _checked(house, local, None)
    monkeypatch.setattr(policy, "declared_read_only", lambda name: name in (SHOP, WORLD))
    return texts


def test_a_watch_stopped_at_night_says_so_at_the_end_after_its_news(house, monkeypatch):
    monkeypatch.setattr(service, "NOTICES_PER_DAY", 0)  # chiudendosi, il limite non vale
    watch = house.new(below=200)
    _checked(house, NIGHT, shop(ad(1, 100)))
    assert stop_at_night(house, monkeypatch) == []
    assert store.get(watch["id"])["status"] == store.HALTED and held_until(watch) == "09:00"
    texts = house.at(END)
    assert len(texts) == 2 and "Portatile 1" in texts[0] and STOPPED in texts[1]
    assert outcome(watch) == "halted" and house.at("2027-01-11 09:01") == []


def test_an_alert_ready_when_it_closes_at_night_leaves_at_once(house, monkeypatch):
    monkeypatch.setattr(service, "NOTICES_PER_DAY", 0)
    house.servers.answer = alerts(0)
    watch = house.new(tool=WORLD)
    _checked(house, NIGHT, alerts(2))  # il limite del giorno la trattiene
    store.update(watch["id"], expires_at=store.stamp(rome("2027-01-11 03:00")))
    texts = house.at("2027-01-11 03:00")
    assert len(texts) == 1 and "livello 2" in texts[0]
    assert "è scaduto" in house.at(END)[0]


def test_an_expiry_at_night_waits_and_drops_the_old_troubles(house):
    watch = house.new(below=200)
    _checked(house, "2027-01-11 00:30", shop(ad(1, 100)))
    fail_thrice(house)
    store.update(watch["id"], expires_at=store.stamp(rome("2027-01-11 06:00")))
    assert house.at("2027-01-11 06:00") == [] and store.get(watch["id"])["status"] == store.EXPIRED
    texts = house.at(END)
    assert len(texts) == 2 and "Portatile 1" in texts[0] and "è scaduto" in texts[1]


@pytest.mark.parametrize("how", ["pause", "delete"])
def test_nothing_of_a_watch_the_user_stopped_or_deleted(house, how):
    watch = house.new(below=200)
    _checked(house, "2027-01-11 00:30", shop(ad(1, 100)))
    fail_thrice(house)
    assert store.held(watch["id"])
    getattr(service, how)(watch["id"])
    assert house.at(END) == [] and store.held(watch["id"]) == []
    if how == "pause":
        assert held_until(watch) == ""
        service.resume(watch["id"])
        texts = house.at("2027-01-11 10:00")
        assert len(texts) == 1 and "Portatile 1" in texts[0], "la novità trovata non si perde; il guaio di allora non conta più"


def test_a_pause_during_a_check_sends_nothing(house, monkeypatch):
    watch = house.new(below=200)
    real = house.servers.execute_tool

    def paused_meanwhile(name, args):
        service.pause(watch["id"])
        return real(name, args)

    monkeypatch.setattr(house.servers, "execute_tool", paused_meanwhile)
    assert _checked(house, "2027-01-11 12:00", shop(ad(1, 100))) == []


def test_the_page_says_nothing_waits_on_a_paused_watch(house):
    watch = house.new(below=200)
    _checked(house, NIGHT, shop(ad(1, 100)))
    service.pause(watch["id"])
    assert held_until(watch) == ""


def test_a_stop_undone_before_the_end_is_not_said(house, monkeypatch):
    watch = house.new()
    stop_at_night(house, monkeypatch)
    service.resume(watch["id"])
    assert house.at(END) == []


def test_a_watch_deleted_while_a_message_is_being_held(house):
    watch = house.new()
    store.delete(watch["id"])
    store.hold(watch["id"], "failing", "testo", flows.PUBLIC_TAG.to_dict())
    assert store.held(watch["id"]) == []


def test_a_message_that_telegram_refuses_is_not_sent_again(house):
    watch = house.new()
    fail_thrice(house)
    house.hub.broken = True
    house.at(END)
    house.hub.broken = False
    assert house.at("2027-01-11 09:01") == [] and store.get(watch["id"])["undelivered"] == 1


def test_nothing_leaves_during_a_voice_call(house):
    house.new(below=200)
    _checked(house, NIGHT, shop(ad(1, 100)))
    house.in_call = True
    assert house.at(END) == []
    house.in_call = False
    assert len(house.at("2027-01-11 09:05")) == 1


# --- «Controlla adesso» -----------------------------------------------------------------------------

def test_who_presses_check_is_awake(house):
    watch = house.new(below=200)
    _checked(house, NIGHT, shop(ad(1, 100)))
    house.servers.answer, house.now = shop(ad(1, 100), ad(2, 100)), rome("2027-01-11 03:00")
    assert service.check_now(watch["id"])["last_outcome"] == "found"
    assert len(house.hub.sent) == 1 and "2 novità" in house.hub.sent[0]["text"]
    assert house.at(END) == []


def test_a_trouble_found_by_hand_is_said_at_once(house, monkeypatch):
    watch = house.new()
    house.now = rome(NIGHT)
    monkeypatch.setattr(policy, "declared_read_only", lambda name: False)
    service.check_now(watch["id"])
    assert STOPPED in house.hub.sent[0]["text"]


def test_an_unexpected_error_by_hand_is_said_at_once(house, monkeypatch):
    watch = house.new()
    store.update(watch["id"], failures=2)
    house.now = rome(NIGHT)
    monkeypatch.setattr(service, "_check", lambda *a: 1 / 0)
    service.check_now(watch["id"])
    assert FAILING in house.hub.sent[0]["text"]


# --- Le ore -----------------------------------------------------------------------------------------

def test_hours_across_midnight(house, monkeypatch):
    monkeypatch.setattr(settings, "watch_quiet_hours", "22:00-07:00")
    house.new(below=200)
    assert len(_checked(house, "2027-01-10 21:59", shop(ad(1, 100)))) == 1
    assert _checked(house, "2027-01-10 22:00", shop(ad(2, 100))) == []
    assert house.at("2027-01-11 00:00") == [] and house.at("2027-01-11 06:59") == []
    assert "Portatile 2" in house.at("2027-01-11 07:00")[0]


@pytest.mark.parametrize("instant, covered", [
    # 28 marzo 2027: dalle 02:00 si passa alle 03:00
    ("2027-03-28T00:59:00+00:00", True), ("2027-03-28T01:00:00+00:00", False),
    # 31 ottobre 2027: le 02 si ripetono, e dopo le 02:40 estive tornano le 02:10
    ("2027-10-31T00:40:00+00:00", False), ("2027-10-31T01:10:00+00:00", True),
])
def test_the_hours_are_those_of_the_clock_of_the_house(house, monkeypatch, instant, covered):
    monkeypatch.setattr(settings, "watch_quiet_hours", "00:00-02:30")
    assert quiet.covers(datetime.fromisoformat(instant)) is covered


@pytest.mark.parametrize("value, hours", [("", ""), (" 22:00-07:00 ", "22:00-07:00"), ("dalle 24 alle 9", "00:00-09:00"),
                                          ("24:00-09:00", "00:00-09:00")])
def test_the_setting(house, monkeypatch, value, hours):
    monkeypatch.setattr(settings, "watch_quiet_hours", value)
    assert quiet.hours() == hours
    assert quiet.covers(rome(NIGHT)) is bool(value.strip())


def test_the_default():
    assert type(settings).model_fields["watch_quiet_hours"].default == "00:00-09:00"


def test_the_page_says_the_hours_and_what_waits(house):
    house.new(below=200)
    _checked(house, NIGHT, shop(ad(1, 100)))
    client = TestClient(api, headers={"X-API-Key": settings.api_secret_key})
    body = client.get("/v1/automations/watches").json()
    assert body["quiet_hours"] == "00:00-09:00" and body["watches"][0]["held_until"] == "09:00"
    house.now = rome(END)
    assert client.get("/v1/automations/watches").json()["watches"][0]["held_until"] == ""


def test_a_search_that_waits_is_listed_as_waiting(house, monkeypatch):
    from app.registry.watches_tool import WatchesRegistry

    found = {"sources": [{"title": "Uscito", "url": "https://example.org/a"}], "summary_text": "testo"}
    monkeypatch.setattr(web_search, "execute_search", lambda query, count=8: found)
    house.new(tool="web_search", args={"query": "uscita"}, condition="annuncia l'uscita")
    found["sources"] = [{"title": "Uscito davvero", "url": "https://example.org/b"}]
    assert _checked(house, NIGHT, None) == []
    assert WatchesRegistry().execute_tool("watch_list", {})["watches"][0]["last_outcome"] == "novità in attesa: ore di silenzio"
