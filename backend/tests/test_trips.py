"""Il viaggio della scheda nella chat (docs/maps/TRIP_CARD_CONTRACT.md): si legge da Horizon, passano solo i suoi campi.
Horizon qui è un server finto su localhost, con paesi e indirizzi inventati."""
import copy
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.core.config import Settings, settings
from app.trips import horizon
from app.users import store

TRIP_ID = "0123456789abcdef"
TRIP_PATH = f"/api/v1/trips/{TRIP_ID}"
STYLE = "https://tiles.example.org/styles/chiara"
MARK = "Borgoparolaunica"

PLACE = {"id": "osm:N1", "name": MARK, "detail": "Via delle Prove, Borgofinto", "lon": 11.1234, "lat": 45.4321, "kind": "town"}
STOPS = [
    {"place": PLACE, "minutes": 0, "unsure": "", "leave": "2027-03-20T09:30+01:00"},
    {"place": {**PLACE, "id": "osm:N2", "name": "Valcerta", "detail": "Piazza Inventata 2", "lon": 11.5, "lat": 45.6},
     "minutes": 20, "unsure": "ce n'è un altro con lo stesso nome", "seconds": 3900, "meters": 84000,
     "line": [[11.1234, 45.4321], [11.5, 45.6]], "arrive": "2027-03-20T10:35+01:00"},
]
ANSWER = {
    "id": TRIP_ID, "title": f"{MARK} → Valcerta", "updated_at": "2027-03-01T10:00:00",
    "asked": {"start": "segreto", "options": {"mode": "bike", "avoid_tolls": True}},
    "stops": STOPS, "seconds": 3900, "stopped_seconds": 0, "meters": 84000, "reordered": False, "late": False,
    "attribution": "© OpenStreetMap contributors", "internal": "non deve passare",
}


def reply(status=200, body=None, headers=None, delay=0.0, drip=False):
    return {"status": status, "body": body, "headers": headers or {}, "delay": delay, "drip": drip}


class FakeHorizon:
    def __init__(self):
        self.requests = []
        self.routes = {}
        self.stop = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fake.requests.append(self.path)
                answer = fake.routes.get(self.path, reply(404, {"detail": "Questo viaggio non c'è."}))
                if fake.stop.wait(answer["delay"]):
                    return
                body = answer["body"]
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                try:
                    self.send_response(answer["status"])
                    for name, value in answer["headers"].items():
                        self.send_header(name, value)
                    self.end_headers()
                    if answer["drip"]:
                        # Un byte ogni tanto: ogni lettura riesce, il totale non finisce mai
                        for byte in data:
                            if fake.stop.wait(0.05):
                                return
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                    else:
                        self.wfile.write(data)
                except OSError:
                    pass  # chi chiedeva ha chiuso

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake(monkeypatch):
    server = FakeHorizon()
    server.routes[TRIP_PATH] = reply(body=ANSWER)
    server.routes["/api/v1/settings"] = reply(body={"signed_in": False, "map_style": STYLE, "area_name": "Italia"})
    monkeypatch.setattr(settings, "horizon_url", server.url + "/")
    horizon.forget_style()
    yield server
    server.close()
    horizon.forget_style()


@pytest.fixture
def client():
    return TestClient(api)


def get(client, trip_id=TRIP_ID, **kwargs):
    return client.get(f"/v1/trips/{trip_id}", **kwargs)


def refused(res, status, code):
    assert (res.status_code, res.json()["detail"]["code"]) == (status, code), res.text


def test_only_the_fields_of_the_card_pass(fake, client):
    res = get(client)
    assert res.status_code == 200
    assert res.json() == {
        "id": TRIP_ID, "title": f"{MARK} → Valcerta", "seconds": 3900, "stopped_seconds": 0, "meters": 84000,
        "reordered": False, "late": False, "attribution": "© OpenStreetMap contributors", "mode": "bike", "map_style": STYLE,
        "stops": [
            {"name": MARK, "detail": "Via delle Prove, Borgofinto", "lon": 11.1234, "lat": 45.4321, "minutes": 0, "unsure": "",
             "leave": "2027-03-20T09:30+01:00"},
            {"name": "Valcerta", "detail": "Piazza Inventata 2", "lon": 11.5, "lat": 45.6, "minutes": 20,
             "unsure": "ce n'è un altro con lo stesso nome", "seconds": 3900, "meters": 84000,
             "line": [[11.1234, 45.4321], [11.5, 45.6]], "arrive": "2027-03-20T10:35+01:00"},
        ],
    }
    assert fake.requests == [TRIP_PATH, "/api/v1/settings"]


def test_the_breaks_pass(fake, client):
    """Le soste trovate da Horizon, con l'orario, e dove non ne ha trovate."""
    rest = {**STOPS[1], "minutes": 15, "unsure": "", "rest": True, "hours": "aperto", "leave": "2027-03-20T10:50+01:00"}
    body = {**ANSWER, "stops": [STOPS[0], rest, STOPS[1]], "break_notes": ["Non ho trovato dove fermarsi."]}
    fake.routes[TRIP_PATH] = reply(body=body)
    trip = get(client).json()
    assert trip["break_notes"] == ["Non ho trovato dove fermarsi."]
    assert [(s.get("rest"), s.get("hours")) for s in trip["stops"]] == [(None, None), (True, "aperto"), (None, None)]


def test_horizon_is_off_by_default():
    assert Settings.model_fields["horizon_url"].default == ""


@pytest.mark.parametrize("value", ["", "   "])
def test_without_an_address_nothing_is_asked(fake, client, monkeypatch, value):
    monkeypatch.setattr(settings, "horizon_url", value)
    refused(get(client), 404, "not_configured")
    assert fake.requests == []


@pytest.mark.parametrize("trip_id", ["0123456789ABCDEF", "0123456789abcde", "0123456789abcdef0", "0123456789abcdeg",
                                     "..%2F..%2Fsettings", "0123456789abcdef%0A", "0123456789abcdef%3Fx%3D1"])
def test_an_id_that_is_not_an_id_never_reaches_horizon(fake, client, trip_id):
    res = get(client, trip_id)
    # Una barra cambia il percorso: non è più questa route (404)
    assert res.status_code == (404 if "%2F" in trip_id else 422), res.text
    assert fake.requests == []


def test_the_same_access_as_the_other_routes(fake, client, monkeypatch, tmp_path):
    monkeypatch.setattr(type(settings), "users_db_path", property(lambda self: str(tmp_path / "users.db")))
    monkeypatch.setattr(settings, "allow_insecure", False)
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    store.init_db()
    assert get(client).status_code == 401
    assert fake.requests == []
    assert get(client, headers={"X-API-Key": "chiave-di-prova"}).status_code == 200


def test_a_redirect_is_not_followed(fake, client):
    fake.routes["/altrove"] = reply(body=ANSWER)
    fake.routes[TRIP_PATH] = reply(302, headers={"Location": f"{fake.url}/altrove"})
    refused(get(client), 502, "unavailable")
    assert fake.requests == [TRIP_PATH]


def test_an_answer_over_three_megabytes_is_refused(fake, client):
    assert horizon.MAX_BYTES == 3 * 1024 * 1024
    data = json.dumps(ANSWER).encode()
    # Gli spazi dopo il JSON non lo cambiano: conta solo quanto pesa la risposta
    fake.routes[TRIP_PATH] = reply(body=data + b" " * (horizon.MAX_BYTES - len(data)))
    assert get(client).status_code == 200
    fake.routes[TRIP_PATH] = reply(body=data + b" " * (horizon.MAX_BYTES - len(data) + 1))
    refused(get(client), 502, "unavailable")


@pytest.mark.parametrize("answer", [reply(body=ANSWER, delay=5), reply(body=ANSWER, drip=True)], ids=["silent", "dripping"])
def test_the_whole_reading_has_a_time_limit(fake, client, monkeypatch, answer):
    assert horizon.TIMEOUT_SECONDS == 10
    monkeypatch.setattr(horizon, "TIMEOUT_SECONDS", 0.4)
    fake.routes[TRIP_PATH] = answer
    start = time.monotonic()
    refused(get(client), 502, "unavailable")
    assert time.monotonic() - start < 3


def test_horizon_off(client, monkeypatch):
    server = FakeHorizon()
    server.close()
    monkeypatch.setattr(settings, "horizon_url", server.url)
    refused(get(client), 502, "unavailable")


def test_an_address_that_is_not_one(client, monkeypatch):
    monkeypatch.setattr(settings, "horizon_url", "non è un indirizzo")
    refused(get(client), 502, "unavailable")


def test_a_trip_horizon_does_not_have(fake, client):
    fake.routes.pop(TRIP_PATH)
    refused(get(client), 404, "not_found")


def broken(**changes):
    answer = copy.deepcopy(ANSWER)
    answer.update(changes)
    return answer


@pytest.mark.parametrize("answer", [
    reply(500, {"detail": "rotto"}),
    reply(401, {"detail": "password"}),
    reply(body=b"<html>"),
    reply(body=[]),
    reply(body=b"[" * 100_000),
    reply(body=broken(stops=[])),
    reply(body=broken(title=None)),
    reply(body=broken(seconds=float("nan"))),
    reply(body=broken(stops=[{**STOPS[0], "place": {**PLACE, "lat": 91}}])),
    reply(body=broken(stops=[STOPS[0], {**STOPS[1], "line": [[11.0, float("nan")]]}])),
], ids=["500", "401", "html", "list", "too-deep", "no-stops", "no-title", "nan", "latitude", "nan-line"])
def test_an_answer_that_does_not_hold(fake, client, answer):
    fake.routes[TRIP_PATH] = answer
    refused(get(client), 502, "unavailable")


@pytest.mark.parametrize("answer", [
    reply(404, {}), reply(500, {}), reply(body={}), reply(body={"map_style": "file:///etc/hosts"}), reply(body={"map_style": ""}),
], ids=["404", "500", "missing", "not-http", "empty"])
def test_settings_that_do_not_hold_are_not_a_deleted_trip(fake, client, answer):
    fake.routes["/api/v1/settings"] = answer
    refused(get(client), 502, "unavailable")
    # L'errore non si tiene in memoria
    fake.routes["/api/v1/settings"] = reply(body={"map_style": STYLE})
    assert get(client).json()["map_style"] == STYLE


def test_the_map_style_is_kept_for_an_hour_and_the_trip_never(fake, client, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(horizon, "_now", lambda: clock[0])
    assert get(client).status_code == 200
    fake.routes[TRIP_PATH] = reply(body=broken(title="Cambiato"))
    clock[0] += 3599
    assert get(client).json()["title"] == "Cambiato"
    assert fake.requests.count("/api/v1/settings") == 1
    assert fake.requests.count(TRIP_PATH) == 2
    clock[0] += 2
    assert get(client).status_code == 200
    assert fake.requests.count("/api/v1/settings") == 2


def test_the_style_of_another_horizon_is_not_reused(fake, client, monkeypatch):
    assert get(client).status_code == 200
    other = FakeHorizon()
    try:
        other.routes[TRIP_PATH] = reply(body=ANSWER)
        other.routes["/api/v1/settings"] = reply(body={"map_style": f"{STYLE}-altra"})
        monkeypatch.setattr(settings, "horizon_url", other.url)
        assert get(client).json()["map_style"] == f"{STYLE}-altra"
    finally:
        other.close()


@pytest.mark.parametrize("answer", [reply(body=ANSWER), reply(body=broken(seconds=MARK)), reply(body=f"{MARK} <".encode()),
                                    reply(500, {"detail": MARK})], ids=["read", "invalid", "not-json", "500"])
def test_the_trip_is_never_written_in_the_logs(fake, client, caplog, answer):
    fake.routes[TRIP_PATH] = answer
    caplog.set_level(logging.DEBUG)
    get(client)
    # Il client dei test registra le sue richieste: conta ciò che scrive il server
    written = "\n".join(r.getMessage() + str(r.exc_info or "") for r in caplog.records if "//testserver/" not in r.getMessage())
    assert MARK not in written
    assert "Valcerta" not in written and "45.4321" not in written
    assert TRIP_ID not in written
