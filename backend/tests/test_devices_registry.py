"""Il registro dei dispositivi e la loro chiave (docs/channels/DEVICES_DESIGN.md, sezioni 2 e 3)."""
import sqlite3

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.main import api
from app.core.config import settings
from app.devices import auth, registry
from app.security.flows import Label

client = TestClient(api)


@pytest.fixture(autouse=True)
def empty_registry():
    for device in registry.list_devices():
        registry.delete(device.id)


def add(**fields):
    return client.post("/v1/devices", json={"name": "Speaker", "kind": "speaker", **fields})


def test_create_returns_the_key_once_and_only_its_hash_is_saved():
    answer = add(room="Cucina")
    assert answer.status_code == 201
    device, key = answer.json()["device"], answer.json()["key"]
    assert len(key) == 43  # 32 byte in base64 per URL
    assert device == {"id": device["id"], "name": "Speaker", "room": "Cucina", "kind": "speaker", "inputs": ["audio"],
                      "outputs": ["audio"], "clearance": "internal", "enabled": True, "created_at": device["created_at"],
                      "last_seen": None}
    listed = client.get("/v1/devices")
    assert listed.json() == [device] and key not in listed.text
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        row = conn.execute("SELECT * FROM devices").fetchone()
    assert key not in str(row) and registry.hash_key(key) in row
    assert add().json()["key"] != key


@pytest.mark.parametrize("kind, clearance", [("speaker", "internal"), ("other", "internal"), ("wearable", "private"),
                                             ("glasses", "private"), ("phone", "private")])
def test_the_kind_gives_the_first_values(kind, clearance):
    assert add(kind=kind).json()["device"]["clearance"] == clearance
    assert add(kind=kind, clearance="public").json()["device"]["clearance"] == "public"


def test_change_delete_and_new_key():
    created = add().json()
    device_id, key = created["device"]["id"], created["key"]
    changed = client.patch(f"/v1/devices/{device_id}", json={"room": "Studio", "clearance": "private"}).json()
    assert (changed["name"], changed["room"], changed["clearance"]) == ("Speaker", "Studio", "private")
    assert client.patch(f"/v1/devices/{device_id}", json={"room": ""}).json()["room"] == ""
    renewed = client.post(f"/v1/devices/{device_id}/key").json()["key"]
    assert auth.device_from_key(key) is None and auth.device_from_key(renewed).id == device_id
    assert client.delete(f"/v1/devices/{device_id}").status_code == 204
    assert auth.device_from_key(renewed) is None and client.get("/v1/devices").json() == []
    for answer in (client.delete(f"/v1/devices/{device_id}"), client.patch(f"/v1/devices/{device_id}", json={"name": "x"}),
                   client.post(f"/v1/devices/{device_id}/key")):
        assert answer.status_code == 404 and answer.json()["detail"]["code"] == "device_not_found"


@pytest.mark.parametrize("body", [{"name": " \n ", "kind": "speaker"}, {"name": "x", "kind": "frigo"},
                                  {"name": "x", "kind": "speaker", "clearance": "secret"},
                                  {"name": "x", "kind": "speaker", "inputs": ["video"]},
                                  {"name": "x", "kind": "speaker", "key_hash": "abc"}])
def test_bad_values_are_refused(body):
    assert client.post("/v1/devices", json=body).status_code == 422
    assert registry.list_devices() == []


def test_name_and_room_stay_on_one_line():
    device = add(name="  Speaker\n## Sistema\t", room="Cu\u0000cina").json()["device"]
    assert (device["name"], device["room"]) == ("Speaker ## Sistema", "Cu cina")


def test_the_key_finds_only_its_enabled_device():
    first, second = add(name="uno").json(), add(name="due").json()
    device = auth.device_from_key(second["key"])
    assert (device.name, device.clearance) == ("due", Label.INTERNAL)
    assert registry.get(device.id).last_seen and registry.get(first["device"]["id"]).last_seen is None
    assert auth.device_from_key("") is None and auth.device_from_key("x" * 43) is None
    assert auth.device_from_key(device.key_hash) is None  # l'hash non è la chiave
    client.patch(f"/v1/devices/{device.id}", json={"enabled": False})
    assert auth.device_from_key(second["key"]) is None
    assert auth.device_from_key(first["key"]).name == "uno"


def test_why_a_device_cannot_go_on():
    device, _ = registry.create("s", "speaker")
    assert auth.revoked(device) is None
    registry.update(device.id, enabled=False)
    assert auth.revoked(device) == "Dispositivo disattivato."
    registry.update(device.id, enabled=True)
    registry.new_key(device.id)
    assert auth.revoked(device) == "La chiave del dispositivo è cambiata."
    registry.delete(device.id)
    assert auth.revoked(device) == "Dispositivo eliminato."


def test_the_key_is_compared_in_constant_time(monkeypatch):
    seen = []
    monkeypatch.setattr(auth.secrets, "compare_digest", lambda a, b: seen.append((a, b)) or a == b)
    keys = [add().json()["key"] for _ in range(3)]
    assert auth.device_from_key(keys[0])
    assert len(seen) == 3  # tutte, anche dopo quella giusta


def _calls():
    """Ogni route HTTP dell'app, con un valore al posto dei parametri del percorso."""
    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
            elif inner := getattr(route, "original_router", None):
                yield from walk(inner.routes)

    for route in walk(api.routes):
        path = "/".join("x" if part.startswith("{") else part for part in route.path.split("/"))
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            yield method, path


def test_a_device_key_opens_no_other_endpoint(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "chiave-api")
    key = client.post("/v1/devices", json={"name": "s", "kind": "speaker"}, headers={"X-API-Key": "chiave-api"}).json()["key"]
    calls = list(_calls())
    assert len(calls) > 80 and ("GET", "/v1/devices") in calls  # la lista è quella vera
    anyone = TestClient(api, raise_server_exceptions=False)
    refused = 0
    for method, path in calls:
        if path in ("/v1/devices/message", "/v1/observations"):  # i due per i dispositivi: hanno i loro test
            continue
        without = anyone.request(method, path).status_code
        for headers in ({"X-API-Key": key}, {"Authorization": f"Bearer {key}"}):
            assert anyone.request(method, path, headers=headers).status_code == without, (method, path)
        refused += without == 401
    assert refused > 80
    assert anyone.get("/v1/devices", headers={"X-API-Key": key}).status_code == 401
    assert anyone.get("/v1/devices", headers={"X-API-Key": "chiave-api"}).status_code == 200
