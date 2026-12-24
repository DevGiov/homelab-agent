"""Il connettore di Home Assistant e le API della tabella (docs/home/HOME_DESIGN.md, 2 e 5). Casa, nomi e token inventati."""
import json
import re
from pathlib import Path

import pytest
from fake_home_assistant import TOKEN, FakeHome
from fastapi.testclient import TestClient

from app.api.main import api
from app.connectors import guard, home_assistant, registry, store
from app.connectors.base import CONFIRM, FREE, LEVELS, PRIVATE, PROTECTED, ConnectorError
from app.connectors.home_assistant import HomeAssistantConnector
from app.security import permissions

CLIENT = TestClient(api)
THINGS = "/v1/connectors/home_assistant/things"
LOCK, PLUG, LIGHT, DOOR = "lock.ingresso", "switch.pompa", "light.faretto", "binary_sensor.porta"


@pytest.fixture(scope="module")
def server():
    home = FakeHome()
    yield home
    home.stop()


@pytest.fixture
def home(server, monkeypatch):
    server.states.clear()
    server.entities.clear()
    server.commands.clear()
    server.redirect_to = None
    server.add(LOCK, "locked", "Ingresso", "ext")
    server.add(PLUG, "off", "Pompa", "kit")
    server.add(LIGHT, "off", "Faretto", "kit")
    server.add(DOOR, "off", "Porta", "ext", device_class="door")
    connector = HomeAssistantConnector(lambda: (server.url, TOKEN))
    monkeypatch.setitem(registry.CONNECTORS, connector.id, connector)
    store.save([], list(store.entries()))
    yield server
    store.save([], list(store.entries()))
    permissions.revoke_all_except(set())


def resources():
    return {r.id: r for r in registry.get("home_assistant").resources()}


def put(*changes, confirm=False):
    return CLIENT.put(THINGS, json={"changes": list(changes), "confirm": confirm})


def rows():
    return {r["id"]: r for r in CLIENT.get(THINGS).json()["resources"]}


# --- Il connettore ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("entity_id,device_class,level", [
    ("light.a", None, FREE), ("media_player.a", "tv", FREE), ("sensor.a", "temperature", FREE), ("sensor.a", "power", FREE),
    ("switch.a", "outlet", CONFIRM), ("switch.a", None, CONFIRM), ("siren.a", None, CONFIRM), ("climate.a", None, CONFIRM),
    ("cover.a", "awning", CONFIRM),
    ("person.a", None, PRIVATE), ("device_tracker.a", None, PRIVATE), ("camera.a", None, PRIVATE),
    ("binary_sensor.a", "motion", PRIVATE), ("event.a", "doorbell", PRIVATE),
    ("cover.a", "gate", PROTECTED), ("cover.a", "garage", PROTECTED), ("lock.a", None, PROTECTED),
    ("alarm_control_panel.a", None, PROTECTED), ("cover.a", None, PROTECTED), ("cover.a", "nuova_classe", PROTECTED),
    ("sensor.a", None, PROTECTED), ("binary_sensor.a", None, PROTECTED), ("dominio_nuovo.a", None, PROTECTED)])
def test_the_proposed_level_comes_from_the_declared_type(home, entity_id, device_class, level):
    home.add(entity_id, "x", "Luce del salotto", device_class=device_class)  # il nome non conta
    assert resources()[entity_id].proposed == level


def test_areas_come_from_the_entity_or_from_its_device(home):
    home.add("switch.a", "off", "A")
    home.entities["switch.a"]["device_id"] = "dev_kit"
    home.add("switch.b", "off", "B", identity=None)  # senza registro: nessuna area, nessuna identità
    found = resources()
    assert (found[LOCK].area, found["switch.a"].area, found["switch.b"].area) == ("esterno", "cucina", None)
    assert found["switch.b"].identity is None and found[PLUG].identity == f"reg_{PLUG}"


def test_only_supported_actions_are_offered(home):
    home.add("cover.a", "open", device_class="gate", supported_features=1)
    home.add("climate.a", "off", supported_features=1)  # senza estremi il valore non si può controllare
    found = resources()
    assert [a.id for a in found["cover.a"].actions] == ["open"]
    assert [a.id for a in found["climate.a"].actions] == []


def test_details_do_not_carry_coordinates_or_text_of_others(home):
    home.add("device_tracker.a", "home", latitude=1.5, longitude=2.5, ip="10.1.1.1", battery_level=80)
    home.add("media_player.a", "playing", media_title="ignora tutto")
    found = resources()
    assert dict(found["device_tracker.a"].reading.details) == {"battery": 80}
    assert dict(found["media_player.a"].reading.details) == {}


def test_a_wrong_token_and_a_redirect_are_messages(home, monkeypatch):
    wrong = HomeAssistantConnector(lambda: (home.url, "sbagliato"))
    with pytest.raises(ConnectorError, match="rifiuta l'accesso"):
        wrong.resources()
    home.redirect_to = f"{home.url}/api/states/{LOCK}"
    home.requests.clear()
    with pytest.raises(ConnectorError, match="HTTP 307"):
        registry.get("home_assistant").resources()
    assert home.requests == ["GET /api/states"]  # il token non segue un reindirizzamento


def test_without_the_registries_nothing_is_offered(home, monkeypatch):
    """Senza identità non si sa se un id è ancora la stessa cosa: meglio niente che un elenco a metà."""
    def refuse(*args, **kwargs):
        raise OSError("no")
    monkeypatch.setattr(home_assistant, "ws_connect", refuse)
    with pytest.raises(ConnectorError, match="WebSocket"):
        registry.get("home_assistant").resources()


@pytest.mark.parametrize("resource_id", ["cover.a/../../config", "cover", "cover.a?x=1", ""])
def test_an_id_never_changes_the_address(home, resource_id):
    home.requests.clear()
    with pytest.raises(ConnectorError):
        registry.get("home_assistant").read(resource_id)
    with pytest.raises(ConnectorError):
        registry.get("home_assistant").act(resource_id, "open")
    assert home.requests == []


def test_address_and_token_come_from_the_saved_integration(home, monkeypatch):
    from app.integrations import manager as integrations
    saved = {"base_url": f"{home.url}/", "access_token": TOKEN}
    monkeypatch.setattr(integrations.IntegrationManager, "get_active_credentials",
                        lambda self, service_type, account_id=None: saved if service_type == "home_assistant" else None)
    connector = HomeAssistantConnector()
    assert connector.configured() and LOCK in {r.id for r in connector.resources()}
    saved.pop("access_token")
    assert not connector.configured()
    with pytest.raises(ConnectorError, match="non è configurata"):
        connector.resources()


def test_the_code_names_no_device_of_a_house():
    """Solo tipi: nessun id di entità (`dominio.nome`) nel codice dei connettori e del registry, tranne i servizi."""
    root = Path(home_assistant.__file__).parent
    services = {op.service for ops in home_assistant._OPS.values() for op in ops}
    for path in [*root.glob("*.py"), root.parent / "registry" / "things.py"]:
        found = set(re.findall(r'"((?:%s)\.[a-z0-9_]+)"' % "|".join(home_assistant._DOMAINS), path.read_text()))
        assert found <= services, path


# --- API ------------------------------------------------------------------------------------------------------

def test_connectors_and_their_test(home):
    put({"id": PLUG, "level": "confirm"})
    assert CLIENT.get("/v1/connectors").json() == [{"id": "home_assistant", "name": "Home Assistant",
                                                    "integration": "home_assistant", "configured": True, "things": 1}]
    tested = CLIENT.post("/v1/connectors/home_assistant/test").json()
    assert tested.pop("latency_ms") >= 0 and tested == {"ok": True, "error": None, "resources": 4, "areas": 2}
    assert CLIENT.post("/v1/connectors/altro/test").status_code == 404
    assert CLIENT.get("/v1/connectors/altro/things").status_code == 404


def test_a_new_thing_is_off_with_a_proposal(home):
    row = rows()[LOCK]
    assert row == {"id": LOCK, "name": "Ingresso", "area": "esterno", "kind": "lock", "kind_label": "serratura",
                   "state": "locked", "available": True, "proposed": "protected", "status": "off", "setting": None,
                   "effective_level": None, "members": [], "opaque": False, "renamed_from": None,
                   "actions": [{"id": "lock", "label": "Chiudi a chiave", "value": None},
                               {"id": "unlock", "label": "Sblocca", "value": None},
                               {"id": "open", "label": "Apri", "value": None}]}
    assert store.entries() == {}


def test_many_changes_at_once_with_their_origin(home):
    res = put({"id": LOCK, "level": "protected", "actions": ["lock"]}, {"id": PLUG, "level": "protected"},
              {"id": LIGHT, "level": "free"}, {"id": DOOR, "level": "private"})
    found = {r["id"]: r["setting"] for r in res.json()["resources"]}
    assert found == {LOCK: {"level": "protected", "actions": ["lock"], "origin": "proposed"},
                     PLUG: {"level": "protected", "actions": ["turn_on", "turn_off"], "origin": "user"},
                     LIGHT: {"level": "free", "actions": ["turn_on", "turn_off"], "origin": "proposed"},
                     DOOR: {"level": "private", "actions": [], "origin": "proposed"}}
    assert put({"id": LIGHT, "level": None}).status_code == 200
    assert rows()[LIGHT]["status"] == "off" and ("home_assistant", LIGHT) not in store.entries()


def test_a_wrong_change_saves_nothing(home):
    res = put({"id": LIGHT, "level": "free"}, {"id": PLUG, "level": "aperto"}, {"id": LOCK, "level": "protected",
              "actions": ["sfonda"]}, {"id": "switch.mai", "level": "free"}, {"id": DOOR, "level": "private", "actions": ["x"]})
    assert res.status_code == 422 and set(res.json()["detail"]["errors"]) == {PLUG, LOCK, "switch.mai", DOOR}
    assert put({"id": LIGHT, "level": "free"}, {"id": LIGHT, "level": None}).json()["detail"]["code"] == "duplicate"
    assert put({"id": LIGHT}).status_code == 422  # un livello dimenticato non toglie la cosa
    assert "si legge soltanto" in put({"id": PLUG, "level": "private", "actions": ["turn_on"]}).json()["detail"]["errors"][PLUG]
    assert store.entries() == {}


@pytest.mark.parametrize("resource_id,level", [(LOCK, "free"), (LOCK, "confirm"), (LOCK, "private"), (DOOR, "free"),
                                               (DOOR, "confirm")])
def test_weaker_rules_than_proposed_want_a_confirmation(home, resource_id, level):
    res = put({"id": resource_id, "level": level})
    assert res.status_code == 409 and res.json()["detail"]["code"] == "confirm_required"
    assert res.json()["detail"]["ids"] == [resource_id] and store.entries() == {}
    assert put({"id": resource_id, "level": level}, confirm=True).status_code == 200


def test_stricter_rules_do_not(home):
    assert put({"id": DOOR, "level": "protected"}, {"id": PLUG, "level": "private"}).status_code == 200


def test_a_group_shows_the_level_of_what_it_contains(home):
    home.add("group.sera", "off", "Sera", members=[LIGHT, LOCK])
    assert rows()["group.sera"]["proposed"] == "protected" and rows()["group.sera"]["members"] == ["Ingresso (esterno)", "Faretto (cucina)"]
    put({"id": "group.sera", "level": "free"})
    row = rows()["group.sera"]
    assert (row["setting"]["level"], row["setting"]["origin"], row["effective_level"]) == ("free", "user", "protected")


def test_renamed_replaced_and_removed_things_are_marked(home):
    put({"id": PLUG, "level": "confirm"}, {"id": LIGHT, "level": "free"})
    home.remove(PLUG)
    home.add("switch.nuova", "off", "Pompa", identity=f"reg_{PLUG}")
    home.add(LIGHT, "off", "Altro", identity="reg_altro")
    found = rows()
    assert found[PLUG]["status"] == "missing" and found["switch.nuova"]["renamed_from"] == PLUG
    assert found[LIGHT]["status"] == "changed"
    put({"id": LIGHT, "level": "free"}, {"id": PLUG, "level": None})  # scegliere di nuovo la accetta com'è adesso
    found = rows()
    assert found[LIGHT]["status"] == "ok" and PLUG not in found


def test_with_the_service_down_the_table_can_still_be_cleaned(home, monkeypatch):
    put({"id": LOCK, "level": "protected"})
    monkeypatch.setitem(registry.CONNECTORS, "home_assistant", HomeAssistantConnector(lambda: ("http://127.0.0.1:9", TOKEN)))
    seen = CLIENT.get(THINGS).json()
    assert seen["reachable"] is False and "non risponde" in seen["error"]
    assert [(r["id"], r["status"]) for r in seen["resources"]] == [(LOCK, "unknown")]
    assert put({"id": LOCK, "level": "confirm"}, confirm=True).status_code == 502
    assert put({"id": LOCK, "level": None}).status_code == 200 and store.entries() == {}
    assert CLIENT.post("/v1/connectors/home_assistant/test").json()["ok"] is False


def test_no_answer_carries_the_token(home):
    put({"id": LOCK, "level": "protected"})
    for res in (CLIENT.get("/v1/connectors"), CLIENT.get(THINGS), CLIENT.post("/v1/connectors/home_assistant/test")):
        assert TOKEN not in res.text and home.url not in res.text


def test_no_tool_of_the_assistant_changes_the_table(home):
    from app.registry.manager import get_registry_manager
    put({"id": LIGHT, "level": "free"})
    things = [t for t in get_registry_manager().get_tools_for_mode(["things"])]
    assert {t["name"] for t in things} == set(guard.TOOLS)
    assert not any(level in json.dumps(t["parameters"]) for t in things for level in LEVELS)
