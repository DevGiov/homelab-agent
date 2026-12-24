"""Percezione: ciò che non si accetta, e ciò che non deve bloccare il resto (docs/perception/PERCEPTION_DESIGN.md, 3 e 10).
Il provider del modello è finto."""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from perception_fakes import T0, WINDOW, drain, extract_prompts, gate_prompts, obs, rows, setup, teardown

from app.api.main import api
from app.perception import extraction, limits, model, pipeline, store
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


def test_a_row_that_fails_does_not_reach_the_prompts_of_the_next_ones(env, monkeypatch):
    _, _, calls = env
    add = pipeline.episodes.add

    def failing(observation, *args):
        if observation.id == "guasta":
            raise ValueError("riga guasta")
        return add(observation, *args)

    monkeypatch.setattr(pipeline.episodes, "add", failing)
    ingest(obs("guasta", "frase zafferano"), obs("dopo", "seconda frase", minutes=1))
    drain(T0)
    assert states() == {"guasta": "failed", "dopo": "passed"}
    assert "zafferano" not in gate_prompts(calls)[-1]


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


# --- Quanto ----------------------------------------------------------------------------------------------------

client = TestClient(api)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(env, monkeypatch):
    fake = Clock()
    monkeypatch.setattr(limits, "_clock", fake)
    return fake


def device():
    made = client.post("/v1/devices", json={"name": "s", "kind": "speaker"}).json()
    return made["device"]["id"], {"Authorization": f"Bearer {made['key']}"}


def send(headers, *items):
    return client.post("/v1/observations", headers=headers, json={"observations": list(items)})


def batch(prefix: str, size: int, source: str):
    # Lontane fra loro nel tempo: il limite per fonte, contato su `at`, non le scarta
    return [obs(f"{prefix}-{i}", f"frase {prefix} {i}", source=source, minutes=i * 2) for i in range(size)]


def stored():
    return [len(rows(f"SELECT * FROM {table}")) for table in ("seen", "observations", "sources")]


def refused(response, status: int, code: str):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code


def test_a_device_sends_at_most_sixty_a_minute_counted_when_they_arrive(clock):
    own, auth = device()
    assert send(auth, *batch("a", 40, own)).status_code == 202
    clock.now += 10
    assert send(auth, *batch("b", 20, own)).status_code == 202
    before = stored()
    response = send(auth, *batch("c", 1, own))
    refused(response, 429, "too_many_observations")
    assert response.headers["Retry-After"] == "50" and stored() == before
    assert send(auth, *batch("a", 40, own)).json()["duplicates"] == 40  # un reinvio non conta
    other, other_auth = device()
    assert send(other_auth, *batch("d", 1, other)).status_code == 202  # ognuno per sé
    clock.now += 49
    refused(send(auth, *batch("c", 1, own)), 429, "too_many_observations")
    clock.now += 1
    assert send(auth, *batch("c", 40, own)).status_code == 202
    response = send(auth, *batch("e", 1, own))
    refused(response, 429, "too_many_observations")
    assert response.headers["Retry-After"] == "10"


def test_the_api_key_is_one_sender_with_a_higher_limit(clock):
    for part in range(6):
        assert send({}, *batch(f"p{part}", 100, f"fonte-{part}")).status_code == 202
    refused(send({}, *batch("oltre", 1, "un-altra-fonte")), 429, "too_many_observations")


def test_a_device_has_at_most_sixteen_sources(clock):
    own, auth = device()
    named = [obs(f"s{i}", f"frase {i}", source=f"{own}:{i}") for i in range(15)]
    assert send(auth, obs("s-own", "mia", source=own), *named).status_code == 202
    before = stored()
    refused(send(auth, obs("x", "nuova", source=f"{own}:in-piu"), obs("y", "vecchia", source=f"{own}:1")),
            409, "too_many_sources")
    assert stored() == before
    assert send(auth, obs("y", "vecchia", source=f"{own}:1", minutes=5)).status_code == 202
    other, other_auth = device()
    assert send(other_auth, obs("z", "altro", source=f"{other}:0")).status_code == 202
    assert send({}, obs("api", "altro ancora", source="una-fonte-dell-api")).status_code == 202


def test_the_queue_of_the_filter_has_a_ceiling(clock, monkeypatch):
    monkeypatch.setattr(limits, "MAX_WAITING", 5)
    assert send({}, *batch("a", 4, "studio")).status_code == 202
    before = stored()
    refused(send({}, *batch("b", 2, "studio")), 503, "queue_full")
    assert stored() == before
    assert send({}, *batch("c", 1, "cucina-1")).status_code == 202
    drain(T0)
    assert send({}, *batch("b", 2, "studio")).status_code == 202


def test_many_requests_at_once_do_not_pass_the_limits(clock, monkeypatch):
    monkeypatch.setattr(limits, "MAX_WAITING", 5)
    receive = pipeline._receive

    def slow(*args):  # fra il controllo e la scrittura passa del tempo: le altre richieste non ci si infilano
        time.sleep(0.02)
        return receive(*args)

    monkeypatch.setattr(pipeline, "_receive", slow)
    refusals = []

    def one(i):
        try:
            ingest(obs(f"c{i}", f"frase {i}", source=f"fonte-{i}"))
        except limits.Refused as e:
            refusals.append(e.code)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert refusals == ["queue_full"] * 15 and len(rows("SELECT * FROM observations")) == 5


# --- Di chi è un id --------------------------------------------------------------------------------------------

def test_an_id_belongs_to_its_source(env):
    local = env[0]
    local.gate_answer = lambda prompt: {"categories": [] if "niente di che" in prompt.split("ATTUALE:")[1] else ["task"]}
    assert ingest(obs("evt-1", "devo comprare il pane", source="a"))["queued"] == 1
    assert ingest(obs("evt-1", "devo comprare il latte", source="b"))["queued"] == 1
    assert ingest(obs("evt-1", "niente di che", source="c"))["queued"] == 1
    assert ingest(obs("evt-1", "devo comprare il pane", source="a"))["duplicates"] == 1
    drain(T0)
    kept = rows("SELECT source_id, state, episode_id FROM observations ORDER BY source_id")
    assert [(r["source_id"], r["state"]) for r in kept] == [("a", "passed"), ("b", "passed")]  # «c» scartata da sola
    assert kept[0]["episode_id"] != kept[1]["episode_id"]


def test_a_batch_may_carry_the_same_id_for_two_sources_and_counts_each_once(clock, monkeypatch):
    monkeypatch.setattr(limits, "API_PER_MINUTE", 2)
    result = ingest(obs("evt-1", "uno", source="a"), obs("evt-1", "due", source="b"), obs("evt-1", "uno", source="a"))
    assert (result["queued"], result["duplicates"]) == (2, 1)


# --- Dove va il testo ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://localhost:8080/v1", "http://127.0.0.1:8080/v1", "http://127.1/v1", "http://[::1]:8080/v1",
    "http://10.1.2.3/v1", "http://172.16.0.9/v1", "http://192.168.7.7:8080/v1", "http://169.254.1.1/v1",
    "http://[fe80::1]/v1", "http://[fd00::5]/v1", "http://100.64.0.1/v1", "http://100.127.255.254/v1",
    "http://modelli:8080/v1", "http://server.local/v1", "http://server.lan/v1", "http://host.docker.internal:11434",
    "http://nas.home.arpa/v1", "http://Server.LAN./v1",
])
def test_an_address_of_the_house_is_local(url):
    assert model.local_address(url)


@pytest.mark.parametrize("url", [
    "https://models.example.com/v1", "https://api.example.com", "http://8.8.8.8/v1", "http://100.128.0.1/v1",
    "http://[2606:4700::1111]/v1", "http://134744072/v1", "http://lan.example.com/v1", "http://example.local.com/v1",
    "http://localhost@models.example.com/v1", "modelli.example.com:8080", "", "http:///v1",
])
def test_any_other_address_is_not(url):
    assert not model.local_address(url)


def test_an_openai_compatible_server_on_a_public_name_never_receives_the_words(env, caplog):
    local, _, calls = env
    local.base_url = "https://models.example.com/v1"
    ingest(obs("a", "frase zafferano"))
    with caplog.at_level(logging.DEBUG):
        drain(T0)
        pipeline.episodes.close_all("test")
        drain(T0 + timedelta(hours=1))
    assert calls == []
    assert states() == {"a": "passed"} and [r["state"] for r in rows("SELECT * FROM episodes")] == ["closed"]
    assert store.last_error()["error"] == "NoLocalModel"
    assert "metti nel provider quell'indirizzo o un nome locale" in caplog.text and "zafferano" not in caplog.text
