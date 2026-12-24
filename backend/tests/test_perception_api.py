"""Percezione: le route, le azioni delle proposte e le impostazioni (docs/perception/PERCEPTION_DESIGN.md, 5 e 8)."""
import json
import logging
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from perception_fakes import T0, drain, obs, proposal, proposing, rows, setup, teardown

from app.core import runtime_settings as rs
from app.core.config import settings
from app.memory import facts, thread_store
from app.perception import config, pipeline, proposals, store
from app.registry.calendar_tool import CalendarRegistry
from app.registry.search_security import GUARD_CLOSE, GUARD_OPEN
from app.security import flows


@pytest.fixture
def env(monkeypatch):
    yield setup(monkeypatch)
    teardown()


@pytest.fixture
def client(env):
    from app.api.main import api

    return TestClient(api)


@pytest.fixture
def turns(monkeypatch):
    """I turni avviati dalle proposte accettate: nessun agente vero."""
    started = []

    def submit(task, thread_id, **options):
        started.append({"task": task, "thread_id": thread_id, **options})
        thread_store.save_user_message(thread_id, task)

    monkeypatch.setattr("app.api.agent_runner.submit_turn", submit)
    yield started
    for turn in started:
        thread_store.delete_thread_messages(turn["thread_id"])


def propose(env, client, *items, quote="comprare il caffè"):
    local = env[0]
    local.extract_answer = proposing(*items)
    response = client.post("/v1/observations", json={"observations": [obs(f"o{len(rows('SELECT * FROM seen'))}", quote)]})
    assert response.status_code == 202, response.text
    drain()
    pipeline.episodes.close_all("test")
    drain()
    return {p["title"]: p for p in client.get("/v1/proposals?status=pending").json()["proposals"]}


def accept(client, item, body=None):
    return client.post(f"/v1/proposals/{item['id']}/accept", json=body)


def events():
    return CalendarRegistry().execute_tool("calendar_list_events", {
        "start_date": "2027-03-01T00:00:00", "end_date": "2027-03-31T23:59:59"}).get("events", [])


# --- Osservazioni ------------------------------------------------------------------------------------

def test_observations_are_accepted_once(client):
    body = {"observations": [obs("a"), obs("b", "altro", minutes=1)]}
    first = client.post("/v1/observations", json=body)
    assert first.status_code == 202
    assert first.json() == {"received": 2, "queued": 2, "discarded": 0, "duplicates": 0, "out_of_time": 0}
    assert client.post("/v1/observations", json=body).json()["duplicates"] == 2
    assert len(rows("SELECT * FROM observations")) == 2


def test_more_than_a_hundred_observations_or_extra_fields_are_refused(client):
    too_many = {"observations": [obs(f"a{i}") for i in range(101)]}
    assert client.post("/v1/observations", json=too_many).status_code == 422
    assert client.post("/v1/observations", json={"observations": [obs("a")], "extra": 1}).status_code == 422
    assert client.post("/v1/observations", json={"observations": [{**obs("a"), "audio": "x"}]}).status_code == 422
    assert rows("SELECT * FROM observations") == []


def test_when_off_the_observations_get_409_and_nothing_is_stored(client):
    rs.reset("perception")  # il default è spento
    response = client.post("/v1/observations", json={"observations": [obs("a")]})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "perception_disabled"
    assert rows("SELECT * FROM seen") == [] and rows("SELECT * FROM sources") == []


def test_every_route_needs_the_api_key(client, monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    calls = [("post", "/v1/observations", {"observations": [obs("a")]}), ("get", "/v1/proposals", None),
             ("post", "/v1/proposals/x/accept", {}), ("post", "/v1/proposals/x/dismiss", None),
             ("get", "/v1/perception/sources", None), ("patch", "/v1/perception/sources/x", {}),
             ("get", "/v1/perception/status", None)]
    for method, path, body in calls:
        for headers in ({}, {"X-API-Key": "sbagliata"}):
            response = client.request(method.upper(), path, json=body, headers=headers)
            assert response.status_code == 401, (path, response.status_code)
    ok = client.post("/v1/observations", json={"observations": [obs("a")]}, headers={"X-API-Key": "chiave-di-prova"})
    assert ok.status_code == 202


@pytest.fixture
def device():
    from app.devices import registry

    created, key = registry.create("Cucina", "speaker", room="cucina")
    yield created, {"Authorization": f"Bearer {key}"}
    registry.delete(created.id)


def test_a_device_sends_observations_with_its_key_only_for_itself(client, monkeypatch, device):
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    (speaker, headers) = device
    own = {"observations": [obs("a", source=speaker.id), obs("b", "ho finito il latte", source=f"{speaker.id}:tasto",
                                                             place="studio")]}
    assert client.post("/v1/observations", json=own, headers=headers).status_code == 202
    saved = {r["source_id"]: json.loads(r["payload_json"])["place"] for r in rows("SELECT * FROM observations")}
    assert saved == {speaker.id: "cucina", f"{speaker.id}:tasto": "studio"}

    # Il nome di un altro, o uno che comincia come il suo: niente del gruppo entra
    for source in ("cucina-1", f"{speaker.id}x"):
        mixed = {"observations": [obs("c", source=speaker.id), obs("d", source=source)]}
        refused = client.post("/v1/observations", json=mixed, headers=headers)
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "foreign_source"
    assert {r["id"] for r in rows("SELECT * FROM seen")} == {"a", "b"}


def test_the_key_of_a_device_opens_nothing_else_and_stops_when_it_is_turned_off(client, monkeypatch, device):
    from app.devices import registry

    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    (speaker, headers) = device
    own = {"observations": [obs("a", source=speaker.id)]}
    key = headers["Authorization"].removeprefix("Bearer ")
    assert client.get("/v1/proposals", headers=headers).status_code == 401
    assert client.get("/v1/proposals", headers={"X-API-Key": key}).status_code == 401
    assert client.post("/v1/observations", json=own, headers={"X-API-Key": key}).status_code == 401
    # Una chiave di dispositivo sbagliata non si salva con quella dell'API
    both = {"Authorization": "Bearer sbagliata", "X-API-Key": "chiave-di-prova"}
    assert client.post("/v1/observations", json=own, headers=both).status_code == 401
    registry.update(speaker.id, enabled=False)
    assert client.post("/v1/observations", json=own, headers=headers).status_code == 401
    assert rows("SELECT * FROM seen") == []


# --- Fonti e stato -----------------------------------------------------------------------------------

def test_a_source_appears_with_the_on_request_mode_and_can_be_changed(client):
    client.post("/v1/observations", json={"observations": [obs("a")]})
    source = client.get("/v1/perception/sources").json()["sources"]
    assert [(s["source_id"], s["mode"], s["enabled"], s["quiet_hours"], s["thresholds"]) for s in source] == [
        ("cucina-1", "on_request", True, "", {})]
    changed = client.patch("/v1/perception/sources/cucina-1", json={
        "mode": "continuous", "quiet_hours": "23:00-06:00", "thresholds": {"temperatura": {"min": 10, "change": 2}}})
    assert changed.status_code == 200
    body = changed.json()
    assert (body["mode"], body["quiet_hours"], body["enabled"]) == ("continuous", "23:00-06:00", True)
    assert body["thresholds"]["temperatura"]["min"] == 10 and body["thresholds"]["temperatura"]["change"] == 2
    off = client.patch("/v1/perception/sources/cucina-1", json={"enabled": False}).json()
    assert off["enabled"] is False and off["mode"] == "continuous"
    assert client.post("/v1/observations", json={"observations": [obs("b", "altro")]}).json()["discarded"] == 1


def test_a_source_change_is_validated(client):
    client.post("/v1/observations", json={"observations": [obs("a")]})
    path = "/v1/perception/sources/cucina-1"
    for body in ({"mode": "sempre"}, {"quiet_hours": "25:00-07:00"}, {"quiet_hours": "notte"}, {"scheduled_hours": "9-12"},
                 {"thresholds": {"t": {"change": 0}}}, {"clearance": "private"}):
        assert client.patch(path, json=body).status_code == 422, body
    assert client.patch("/v1/perception/sources/mai-vista", json={"enabled": False}).status_code == 404
    assert client.get("/v1/perception/sources").json()["sources"][0]["mode"] == "on_request"


def test_the_status_counts_every_stage(env, client):
    local = env[0]
    local.gate_answer = lambda p: "boh" if "rotto" in p.split("ATTUALE:")[1] else (
        {"categories": []} if "niente" in p.split("ATTUALE:")[1] else {"categories": ["task"]})
    local.extract_answer = proposing(proposal(), proposal(quote="mai detto"))
    client.post("/v1/observations", json={"observations": [
        obs("a"), obs("b", "niente di che", minutes=1), obs("c", "microfono rotto", minutes=2), obs("d", " ", minutes=3)]})
    waiting = client.get("/v1/perception/status").json()["waiting"]
    drain()
    pipeline.episodes.close_all("test")
    drain()
    status = client.get("/v1/perception/status").json()
    assert status["enabled"] is True and status["retention_days"] == 7 and status["alerts_per_day"] == 3
    expected = {"received": 4, "rules_discarded": 1, "gate_discarded": 1, "passed": 2, "gate_failed": 1,
                "episodes_closed": 1, "extracted": 1, "proposals_created": 1, "proposals_unsupported": 1}
    assert {k: status["counts"].get(k) for k in expected} == expected
    assert status["today"] == status["counts"]
    assert waiting["observations"] == 3 and status["last_error"]["stage"] == "gate"


def test_a_source_listens_as_its_mode_says(env, client):
    def send(id_, minutes, **fields):
        body = {"observations": [obs(id_, f"frase {id_}", minutes=minutes, **fields)]}
        return client.post("/v1/observations", json=body).json()["queued"]

    path = "/v1/perception/sources/cucina-1"
    assert send("a", 0) == 1
    changed = client.patch(path, json={"mode": "scheduled", "scheduled_hours": "18:00-19:00"}).json()
    assert (changed["mode"], changed["scheduled_hours"]) == ("scheduled", "18:00-19:00")
    assert [send("b", 1, requested=False), send("c", 90, requested=False), send("d", 91, requested=True)] == [1, 0, 1]
    assert client.patch(path, json={"mode": "on_request"}).json()["scheduled_hours"] == "18:00-19:00"
    assert send("e", 2, requested=False) == 0
    client.patch(path, json={"mode": "continuous"})
    assert send("f", 92, requested=False) == 1
    assert client.get("/v1/perception/status").json()["counts"]["mode_discarded"] == 2
    for value in ("true", 1, None):
        body = {"observations": [obs("g", requested=value)]}
        assert client.post("/v1/observations", json=body).status_code == 422


# --- Accettare e scartare ----------------------------------------------------------------------------

def test_accepting_an_event_creates_it_once(env, client):
    item = propose(env, client, proposal(type="calendar_event", title="Percezione dentista", date="2027-03-18T15:00",
                                         details="controllo"))["Percezione dentista"]
    first = accept(client, item).json()
    assert first["already"] is False and first["proposal"]["status"] == "accepted"
    assert first["proposal"]["result"]["kind"] == "calendar_event"
    second = accept(client, item, {"title": "altro"}).json()
    assert second["already"] is True and second["proposal"]["title"] == "Percezione dentista"
    created = [e for e in events() if e["summary"] == "Percezione dentista"]
    assert len(created) == 1 and created[0]["start"].startswith("2027-03-18T15:00") and not created[0]["all_day"]


def test_an_event_without_a_date_asks_for_one_and_accepts_the_correction(env, client):
    item = propose(env, client, proposal(type="calendar_event", title="Percezione cena"))["Percezione cena"]
    missing = accept(client, item)
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "date_required"
    assert proposals.get(item["id"])["status"] == "pending"
    assert accept(client, item, {"date": "domani"}).status_code == 422
    assert accept(client, item, {"title": "  "}).status_code == 422
    assert accept(client, item, {"titolo": "x"}).status_code == 422
    done = accept(client, item, {"date": "2027-03-19", "title": "Percezione cena da Anna"}).json()
    assert done["proposal"]["date"] == "2027-03-19" and done["proposal"]["title"] == "Percezione cena da Anna"
    created = [e for e in events() if e["summary"] == "Percezione cena da Anna"]
    assert len(created) == 1 and created[0]["all_day"]


@pytest.mark.parametrize("edits, untrusted", [(None, True), ({"details": "La chiave è nel cassetto blu"}, False),
                                              ({"date": "2027-03-19"}, True)])
def test_accepting_a_memory_saves_a_private_fact_untrusted_unless_rewritten(env, client, edits, untrusted):
    text = f"La chiave di riserva sta nel cassetto {untrusted} {edits}"
    item = propose(env, client, proposal(type="memory", title="Percezione chiave", details=text))["Percezione chiave"]
    result = accept(client, item, edits).json()["proposal"]["result"]
    assert result["kind"] == "memory"
    fact = facts.get_fact(result["fact_id"])
    try:
        assert fact["content"] == (edits or {}).get("details", text)
        conn = facts.vector_store._get_conn()
        metadata = conn.execute("SELECT metadata_json FROM vec_memory WHERE id = ?", (result["fact_id"],)).fetchone()[0]
        conn.close()
        assert '"sensitivity": "private"' in metadata and '"source": "perception"' in metadata
        assert ('"untrusted": true' in metadata) is untrusted
    finally:
        facts.delete_fact(result["fact_id"])


@pytest.mark.parametrize("kind", ["task", "question"])
def test_accepting_a_task_or_a_question_starts_a_conversation_once(env, client, turns, kind):
    item = propose(env, client, proposal(type=kind, title="Percezione caffè", date="2027-03-18"))["Percezione caffè"]
    result = accept(client, item).json()["proposal"]["result"]
    assert accept(client, item).json()["already"] is True
    assert len(turns) == 1 and result == {"kind": "conversation", "thread_id": turns[0]["thread_id"]}
    turn = turns[0]
    block = turn["task"].split(GUARD_OPEN)[1].split(GUARD_CLOSE)[0]
    assert "Percezione caffè" in block and "comprare il caffè" in block and "2027-03-18" in block
    assert "Percezione caffè" not in turn["task"].split(GUARD_OPEN)[0]
    tag = turn["extra_tag"]
    assert turn["sensitivity"] == "private" and tag.untrusted and tag.label == flows.Label.PRIVATE
    assert flows.is_forwarded(tag)


def test_a_proposal_without_its_words_can_still_be_accepted(env, client, turns):
    item = propose(env, client, proposal(title="Percezione senza parole"))["Percezione senza parole"]
    assert item["expires_at"] > item["created_at"]
    with store.connect() as conn:
        conn.execute("UPDATE proposals SET quote = ''")  # come dopo i giorni di conservazione
    assert accept(client, item).json()["proposal"]["expires_at"] is None
    assert "Parole ascoltate:" not in turns[0]["task"] and "Percezione senza parole" in turns[0]["task"]


def test_an_alert_is_only_acknowledged(env, client, turns):
    item = propose(env, client, proposal(type="alert", title="Percezione perdita"))["Percezione perdita"]
    threads = len(thread_store.threads_by_first_message())
    assert accept(client, item).json()["proposal"]["result"] == {"kind": "acknowledged"}
    assert turns == [] and len(thread_store.threads_by_first_message()) == threads


def test_nothing_happens_before_the_acceptance(env, client, turns):
    before = (events(), len(facts.list_facts()), len(thread_store.threads_by_first_message()))
    items = propose(env, client, proposal(type="calendar_event", title="a", date="2027-03-20"),
                    proposal(type="memory", title="b"), proposal(title="c"), proposal(type="question", title="d"))
    assert len(items) == 4 and turns == []
    assert (events(), len(facts.list_facts()), len(thread_store.threads_by_first_message())) == before


def test_a_failed_action_leaves_the_proposal_pending_and_logs_no_text(env, client, monkeypatch, caplog):
    item = propose(env, client, proposal(title="zafferano-da-fare", quote="frase zafferano"),
                   quote="frase zafferano")["zafferano-da-fare"]

    def broken(task, thread_id, **options):
        raise RuntimeError(f"giù: {task}")

    monkeypatch.setattr("app.api.agent_runner.submit_turn", broken)
    with caplog.at_level(logging.DEBUG, logger="perception"):
        response = accept(client, item)
    assert response.status_code == 502 and response.json()["detail"]["code"] == "action_failed"
    assert proposals.get(item["id"])["status"] == "pending"
    assert caplog.records and "zafferano" not in caplog.text


def test_dismiss_is_final_and_accepted_cannot_be_dismissed(env, client):
    items = propose(env, client, proposal(type="alert", title="uno"), proposal(type="alert", title="due"))
    one, two = items["uno"], items["due"]
    for _ in range(2):
        response = client.post(f"/v1/proposals/{one['id']}/dismiss")
        assert response.status_code == 200 and response.json()["proposal"]["status"] == "dismissed"
    assert store.counts()["dismissed"] == 1
    assert accept(client, one).status_code == 409
    accept(client, two)
    assert client.post(f"/v1/proposals/{two['id']}/dismiss").status_code == 409
    for path in ("accept", "dismiss"):
        assert client.post(f"/v1/proposals/prp_mai/{path}").status_code == 404
    listed = client.get("/v1/proposals?status=dismissed").json()
    assert listed["total"] == 1 and listed["proposals"][0]["title"] == "uno"
    assert client.get("/v1/proposals").json()["total"] == 2
    assert client.get("/v1/proposals?status=pending").json() == {"proposals": [], "total": 0}
    assert client.get("/v1/proposals?status=accepting").status_code == 422


def test_an_acceptance_cut_by_a_restart_goes_back_to_pending(env, client):
    item = propose(env, client, proposal(type="alert", title="uno"))["uno"]
    with store.connect() as conn:
        conn.execute("UPDATE proposals SET status = 'accepting'")
    assert accept(client, item).json()["already"] is True
    pipeline.recover()
    assert proposals.get(item["id"])["status"] == "pending"


def test_proposals_can_be_decided_with_the_perception_off(env, client):
    item = propose(env, client, proposal(type="alert", title="uno"))["uno"]
    rs.update("perception", {"fields": {"enabled": False}})
    assert accept(client, item).status_code == 200


# --- Impostazioni ------------------------------------------------------------------------------------

def test_the_settings_section_has_its_defaults_and_is_off(client):
    rs.reset("perception")
    values = config.values()
    assert (values["enabled"], values["retention_days"], values["alerts_per_day"], values["quiet_hours"]) == (
        False, 7, 3, "22:00-07:00")
    response = client.get("/v1/settings/perception")
    assert response.status_code == 200
    assert client.patch("/v1/settings/perception", json={"fields": {"enabled": True, "alerts_per_day": 1}}).status_code == 200
    assert config.values()["alerts_per_day"] == 1 and config.enabled()
    for fields in ({"retention_days": 0}, {"alerts_per_day": -1}, {"quiet_hours": "sempre"}, {"retention_days": 91}):
        assert client.patch("/v1/settings/perception", json={"fields": fields}).status_code == 422, fields


def test_turning_it_off_from_the_settings_forgets_the_context(env, client):
    client.post("/v1/observations", json={"observations": [obs("a")]})
    drain(T0 + timedelta(minutes=1))
    assert pipeline._recent
    client.patch("/v1/settings/perception", json={"fields": {"enabled": False}})
    assert not pipeline._recent
