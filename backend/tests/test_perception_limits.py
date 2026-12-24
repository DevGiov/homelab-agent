"""Percezione: ciò che non si accetta, e ciò che non deve bloccare il resto (docs/perception/PERCEPTION_DESIGN.md, 3 e 10).
Il provider del modello è finto."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from perception_fakes import T0, WINDOW, drain, extract_prompts, obs, rows, setup, teardown

from app.api.main import api
from app.perception import extraction, limits, pipeline, store
from app.perception.contract import Observation


@pytest.fixture
def env(monkeypatch):
    yield setup(monkeypatch)
    teardown()


@pytest.fixture
def window(env, monkeypatch):
    """La finestra vera sull'ora del server."""
    monkeypatch.setattr(limits, "MAX_PAST", WINDOW[0])
    monkeypatch.setattr(limits, "MAX_FUTURE", WINDOW[1])
    return env


def ingest(*items, **options):
    return pipeline.ingest([Observation(**item) for item in items], **options)


def at(id_: str, when, **fields):
    return {**obs(id_, f"frase {id_}"), "at": when if isinstance(when, str) else when.isoformat(), **fields}


def states():
    return {r["id"]: r["state"] for r in rows("SELECT id, state FROM observations")}


def count(name: str) -> int:
    return store.counts().get(name, 0)


# --- L'ora ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("item", [
    at("x", "9999-12-31T23:30:00+00:00"),
    at("x", "0001-01-01T00:00:00+12:00"),
    at("x", "9999-12-31T23:59:59-12:00"),
    at("x", T0, until="9999-12-31T23:59:59-12:00"),
    at("x", T0 - timedelta(days=7, seconds=1)),
    at("x", T0 + timedelta(minutes=5, seconds=1)),
    at("x", T0, until=(T0 + timedelta(minutes=5, seconds=1)).isoformat()),
    at("x", T0 - timedelta(hours=30), until=(T0 - timedelta(hours=5)).isoformat()),
])
def test_an_hour_outside_the_window_loses_only_that_observation(window, item):
    result = ingest(item, at("buona", T0), now=T0)
    assert result == {"received": 2, "queued": 1, "discarded": 0, "duplicates": 0, "out_of_time": 1}
    drain(T0)
    assert states() == {"buona": "passed"} and count("out_of_time") == 1
    assert [r["id"] for r in rows("SELECT id FROM seen")] == ["buona"]


def test_the_edges_of_the_window_are_inside_and_the_hours_become_utc(window):
    result = ingest(at("vecchia", T0 - timedelta(days=7)),
                    at("lunga", T0 - timedelta(hours=23, minutes=55), until=(T0 + timedelta(minutes=5)).isoformat()),
                    at("roma", "2026-10-15T18:00:00+02:00"), now=T0)
    assert result["queued"] == 3 and result["out_of_time"] == 0
    assert rows("SELECT payload_json FROM observations WHERE id = 'roma'")[0]["payload_json"].count("2026-10-15T16:00:00Z") == 1


def test_the_answer_of_the_api_counts_what_is_out_of_time(window):
    now = datetime.now(timezone.utc)
    body = {"observations": [at("ora", now), at("lontana", "9999-12-31T23:30:00+00:00")]}
    response = TestClient(api).post("/v1/observations", json=body)
    assert response.status_code == 202, response.text
    assert response.json() == {"received": 2, "queued": 1, "discarded": 0, "duplicates": 0, "out_of_time": 1}


def test_a_date_of_the_model_beyond_the_calendar_is_no_date():
    assert extraction.normalize_date("9999-12-31T23:59:59-12:00") == ""


# --- Ciò che non si riesce a lavorare -------------------------------------------------------------------------

def test_a_row_that_cannot_be_read_is_set_aside_and_the_others_go_on(env):
    ingest(obs("guasta", "prima frase"), obs("dopo", "seconda frase", minutes=1))
    with store.connect() as conn:
        conn.execute("UPDATE observations SET payload_json = '{' WHERE id = 'guasta'")
    drain(T0)
    assert states() == {"guasta": "failed", "dopo": "passed"}
    assert count("observations_failed") == 1 and store.last_error()["stage"] == "gate"
    assert store.waiting()["observations"] == 0
    pipeline.purge(datetime.now(timezone.utc) + timedelta(days=36500))
    assert rows("SELECT * FROM observations") == []


def test_an_episode_that_raises_is_set_aside_and_the_others_are_extracted(env, monkeypatch):
    _, _, calls = env
    extract = extraction.extract

    def poisoned(observations, *args, **kwargs):
        if observations[0].source_id == "guasta":
            raise OverflowError("date value out of range")
        return extract(observations, *args, **kwargs)

    monkeypatch.setattr(extraction, "extract", poisoned)
    ingest(obs("a", source="guasta"), obs("b", "altro", source="studio", minutes=1))
    drain(T0)
    pipeline.episodes.close_all("test")
    drain(T0 + timedelta(hours=1))
    assert {r["source_id"]: r["state"] for r in rows("SELECT * FROM episodes")} == {"guasta": "failed", "studio": "done"}
    assert count("extraction_failed") == 1 and len(extract_prompts(calls)) == 1
    pipeline.purge(datetime.now(timezone.utc) + timedelta(days=36500))
    assert rows("SELECT * FROM episodes") == []


def test_a_model_that_is_down_loses_nothing(env):
    local = env[0]
    local.extract_answer = {"error": "timeout"}
    ingest(obs("a"))
    drain(T0)
    pipeline.episodes.close_all("test")
    for hour in range(1, 6):
        drain(T0 + timedelta(hours=hour))
    assert [r["state"] for r in rows("SELECT * FROM episodes")] == ["closed"] and states() == {"a": "passed"}
