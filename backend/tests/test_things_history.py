"""Lo storico delle cose (consumi, temperature): stesse regole di livelli ed etichette della lettura di adesso.

Home Assistant è il server finto dei test delle cose; la casa è inventata, il fuso Europe/Rome."""
import time
from datetime import datetime

import pytest
from fake_home_assistant import FakeHome
from test_things import PERSON, PLUG, approvals, asks, choose, home, run, server, tid  # noqa: F401

from app.connectors import history, service
from app.connectors.base import ThingError
from app.security import flows
from app.security.flows import Label

POWER, ENERGY = "sensor.presa_potenza", "sensor.presa_energia"
FROM, TO = "2026-12-01", "2026-12-02"


@pytest.fixture(autouse=True)
def rome(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def meters(home: FakeHome):  # noqa: F811
    home.statistics, home.history, home.statistics_fail = {}, {}, False
    home.queries.clear()
    home.add(POWER, "120", "Potenza presa", "kit", device_class="power", state_class="measurement", unit_of_measurement="W")
    home.add(ENERGY, "12.5", "Energia presa", "kit", device_class="energy", state_class="total_increasing",
             unit_of_measurement="kWh")
    choose(POWER, "free")
    choose(ENERGY, "free")
    return home


def _ms(text):
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def _read(resource_id=POWER, **args):
    return run("things_read", id=tid(resource_id), **{"from": FROM, "to": TO, **args})


def test_the_statistics_of_a_measure_in_local_time_with_the_unit(meters):
    meters.statistics[POWER] = [{"start": _ms("2026-12-01T00:00+01:00"), "min": 2.0, "mean": 10.12345, "max": 90.0},
                                {"start": _ms("2026-12-02T00:00+01:00"), "min": 3.0, "mean": 11.0, "max": 80.0}]
    result = _read()
    assert (result["per"], result["from"], result["to"]) == ("hour", "2026-12-01T00:00+01:00", "2026-12-03T00:00+01:00")
    thing = result["things"][0]
    assert (thing["name"], thing["unit"]) == ("Potenza presa", "W") and "total_change" not in thing
    assert thing["rows"][0] == {"start": "2026-12-01T00:00+01:00", "min": 2.0, "mean": 10.123, "max": 90.0}
    asked = meters.queries[0]
    assert asked["statistic_ids"] == [POWER] and asked["period"] == "hour" and asked["types"] == ["min", "mean", "max"]
    assert asked["start_time"] == "2026-11-30T23:00:00+00:00" and asked["end_time"] == "2026-12-02T23:00:00+00:00"
    assert len(meters.queries) == 1 and meters.commands == []


def test_a_counter_gives_the_change_per_period_and_the_total(meters):
    meters.statistics[ENERGY] = [{"start": _ms("2026-12-01T00:00+01:00"), "change": 1.25},
                                 {"start": _ms("2026-12-02T00:00+01:00"), "change": 2.0}]
    thing = _read(ENERGY, per="day")["things"][0]
    assert meters.queries[0]["types"] == ["change"] and meters.queries[0]["period"] == "day"
    assert thing["total_change"] == 3.25 and [r["change"] for r in thing["rows"]] == [1.25, 2.0]


@pytest.mark.parametrize("failing", [False, "refused", "closed"])
def test_without_statistics_the_states_are_summarised_and_the_end_is_asked(meters, failing):
    meters.statistics_fail = failing
    meters.history[POWER] = [{"state": "100", "last_changed": "2026-11-30T22:00:00+00:00"},
                             {"state": "400", "last_changed": "2026-12-01T08:45:00+00:00"},
                             {"state": "unavailable", "last_changed": "2026-12-01T09:00:00+00:00"},
                             {"state": "200", "last_changed": "2026-12-01T09:30:00+00:00"}]
    rows = _read(**{"from": "2026-12-01T09:00", "to": "2026-12-01T11:00"})["things"][0]["rows"]
    # 100 W per tre quarti d'ora e 400 per uno; poi mezz'ora senza dato, che non conta, e 200
    assert rows == [{"start": "2026-12-01T09:00+01:00", "min": 100.0, "mean": 175.0, "max": 400.0},
                    {"start": "2026-12-01T10:00+01:00", "min": 200.0, "mean": 200.0, "max": 200.0}]
    asked = meters.queries[-1]
    assert asked["type"] == "history" and asked["filter_entity_id"] == POWER
    assert asked["end_time"] == "2026-12-01T10:00:00+00:00" and "minimal_response" in asked


def test_a_counter_from_the_states_survives_its_reset(meters):
    meters.history[ENERGY] = [{"state": "10", "last_changed": "2026-11-30T23:00:00+00:00"},
                              {"state": "12", "last_changed": "2026-12-01T09:00:00+00:00"},
                              {"state": "0.5", "last_changed": "2026-12-02T09:00:00+00:00"},
                              {"state": "1.5", "last_changed": "2026-12-02T10:00:00+00:00"}]
    thing = _read(ENERGY, per="day")["things"][0]
    assert [r["change"] for r in thing["rows"]] == [2.0, 1.5] and thing["total_change"] == 3.5 and thing["unit"] == "kWh"


def test_a_counter_that_did_not_move_is_zero_and_the_time_before_its_first_value_is_missing(meters):
    meters.history[ENERGY] = [{"state": "10", "last_changed": "2026-12-01T09:00:00+00:00"},
                              {"state": "11", "last_changed": "2026-12-03T09:00:00+00:00"}]
    rows = _read(ENERGY, **{"from": "2026-11-30", "to": "2026-12-03", "per": "day"})["things"][0]["rows"]
    assert [(r["start"][:10], r["change"]) for r in rows] == [("2026-12-01", 0.0), ("2026-12-02", 0.0), ("2026-12-03", 1.0)]


def test_a_thing_without_numbers_says_so_and_the_others_still_answer(meters):
    choose(PLUG, "confirm")
    meters.history[PLUG] = [{"state": "on", "last_changed": "2026-12-01T09:00:00+00:00"}]
    meters.statistics[POWER] = [{"start": _ms("2026-12-01T00:00+01:00"), "min": 1.0, "mean": 1.0, "max": 1.0}]
    waiting = len(approvals.get_pending_approvals("t-cose"))
    result = _read(PLUG, other_ids=[tid(POWER)])
    plug, power = result["things"]
    assert "non ha valori numerici" in plug["error"] and len(power["rows"]) == 1
    assert not asks(result) and len(approvals.get_pending_approvals("t-cose")) == waiting


def test_no_data_says_why(meters):
    thing = _read()["things"][0]
    assert thing["rows"] == [] and "pochi giorni" in thing["note"]


def test_at_most_200_rows_the_most_recent_ones_and_the_total_is_of_all(meters):
    for entity in (POWER, ENERGY):
        keys = ("change",) if entity == ENERGY else ("min", "mean", "max")
        meters.statistics[entity] = [{"start": _ms("2026-12-01T00:00+01:00") + i * 3_600_000, **{k: 1.0 for k in keys}}
                                     for i in range(240)]
    power, energy = _read(other_ids=[tid(ENERGY)], to="2026-12-12", per="hour")["things"]
    assert len(power["rows"]) == len(energy["rows"]) == 100
    assert power["rows"][-1]["start"] == "2026-12-10T23:00+01:00" and "ultime 100 righe di 240" in power["note"]
    assert energy["total_change"] == 240.0


def test_a_thing_outside_the_table_is_like_one_that_was_never_there(meters):
    meters.queries.clear()
    assert _read("sensor.mai_esistito")["error"] == service.UNKNOWN
    assert _read(other_ids=[tid("sensor.mai_esistito")])["error"] == service.UNKNOWN and meters.queries == []
    assert "Al massimo 5" in _read(other_ids=[tid(f"sensor.s{i}") for i in range(5)])["error"]


def test_the_history_of_a_private_thing_is_private_and_kept_from_a_model_that_cannot_get_it(meters, monkeypatch):
    from app.agent import llm_calls

    choose(POWER, "private")
    meters.statistics[POWER] = [{"start": _ms("2026-12-01T00:00+01:00"), "min": 1.0, "mean": 1.0, "max": 1.0}]
    result = _read()
    assert result["things"][0]["rows"] and result["data_label"] == "private"
    assert flows.result_tag("things_read", {}, result).label == Label.PRIVATE
    choose(ENERGY, "free")
    assert _read(ENERGY)["data_label"] == "internal"
    monkeypatch.setattr(llm_calls, "recall_destination",
                        lambda: flows.Destination("provider:nuvola", "model", Label.INTERNAL))
    meters.queries.clear()
    withheld = _read()
    assert withheld["things"][0]["withheld"] == service.WITHHELD and "rows" not in withheld["things"][0]
    assert withheld["data_label"] == "internal" and meters.queries == []


def test_a_person_has_no_numbers_and_reading_now_is_unchanged(meters):
    choose(PERSON, "private")
    meters.history[PERSON] = [{"state": "home", "last_changed": "2026-12-01T09:00:00+00:00"}]
    assert "non ha valori numerici" in _read(PERSON)["things"][0]["error"]
    assert run("things_read", id=tid(PERSON))["state"] == "home"


@pytest.mark.parametrize("args, words", [
    ({"from": "", "to": TO}, "serve `from`"), ({"from": "ieri"}, "AAAA-MM-GG"), ({"per": "week"}, "`hour` oppure `day`"),
    ({"from": "2026-12-03"}, "vuoto"),
])
def test_a_period_that_cannot_be_read_is_explained(meters, args, words):
    assert words in _read(**args)["error"] and meters.queries == []


def test_the_period():
    now = datetime(2026, 12, 28, 18, 30).astimezone()
    short, long_ = history.period("2026-12-27", now=now), history.period("2026-12-23T18:00", now=now)
    assert short.per == "hour" and long_.per == "day" and long_.start.isoformat() == "2026-12-23T00:00:00+01:00"
    assert short.end == now and history.period("2026-12-01", "2026-12-31", now=now).end == now
    old = history.period("2025-01-01", per="hour", now=now)
    assert old.clipped and old.start.isoformat() == "2026-11-27T18:00:00+01:00" and not short.clipped
    with pytest.raises(ThingError):
        history.period(None, now=now)


def test_a_clipped_period_says_so(meters):
    assert "al massimo 31 giorni" in _read(**{"from": "2026-01-01", "per": "hour"})["note"]


def test_the_day_the_clocks_change_has_its_hours():
    span = history.period("2026-10-25", "2026-10-25", "hour", now=datetime(2026, 12, 28).astimezone())
    assert len(history.summarize([(span.start, 1.0)], span, None).rows) == 25
