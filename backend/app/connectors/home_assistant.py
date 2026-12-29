"""Il connettore di Home Assistant (docs/home/HOME_DESIGN.md, 2 e 4).

Stati e comandi passano dall'API REST. Aree, dispositivi e identità delle entità no: per un utente non amministratore,
com'è quello del token, li dà solo l'API WebSocket (`config/*_registry/list`). Indirizzo e token stanno nell'integrazione
`home_assistant`.

Le tabelle dicono, per tipo dichiarato dal servizio (il dominio dell'entità e la sua `device_class`), come si chiama, che
livello si propone e quali azioni ha. Un tipo che non c'è si propone «Protetto» e non ha azioni. Nessun nome viene letto
per capire che cos'è una cosa.
"""
import ipaddress
import json
import math
import re
import socket
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple, Union
from urllib.parse import quote, urlsplit

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect as ws_connect

from app.connectors.base import (
    CONFIRM,
    FREE,
    PRIVATE,
    PROTECTED,
    Action,
    ChoiceValue,
    ConnectorError,
    History,
    NumberValue,
    OutcomeUnknown,
    Reading,
    Resource,
    ThingError,
    clean_name,
)
from app.connectors.history import Period, summarize

CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 5.0
# Un comando risponde quando il servizio ha finito: una serratura o una radio lenta possono metterci di più
ACT_TIMEOUT = 10.0
# Mesi di statistiche, o giorni di cronologia di un sensore che cambia di continuo
HISTORY_TIMEOUT = 20.0
MAX_WS_MESSAGE = 32 * 1024 * 1024  # il registro delle entità di un impianto grande arriva in un solo messaggio

_ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_REGISTRIES = ("area", "device", "entity")

UNREACHABLE = "Home Assistant non risponde: può essere spento o irraggiungibile."
UNAUTHORIZED = "Home Assistant rifiuta l'accesso: il token dell'integrazione non è valido o non basta."
UNEXPECTED = "Home Assistant ha dato una risposta che non capisco."


# --- Tipi: nome e livello proposto ----------------------------------------------------------------------

@dataclass(frozen=True)
class _Kind:
    label: str
    level: str


_DOMAINS: Dict[str, _Kind] = {
    "light": _Kind("luce", FREE), "media_player": _Kind("TV o musica", FREE), "weather": _Kind("meteo", FREE),
    "sun": _Kind("sole", FREE),
    "switch": _Kind("presa o relè", CONFIRM), "siren": _Kind("sirena", CONFIRM), "climate": _Kind("climatizzatore", CONFIRM),
    "fan": _Kind("ventilatore", CONFIRM), "humidifier": _Kind("umidificatore", CONFIRM),
    "water_heater": _Kind("scaldabagno", CONFIRM), "vacuum": _Kind("robot aspirapolvere", CONFIRM),
    "person": _Kind("persona", PRIVATE), "device_tracker": _Kind("posizione", PRIVATE), "zone": _Kind("zona", PRIVATE),
    "camera": _Kind("telecamera", PRIVATE),
    "lock": _Kind("serratura", PROTECTED), "alarm_control_panel": _Kind("allarme", PROTECTED),
    "valve": _Kind("valvola", PROTECTED), "cover": _Kind("apertura", PROTECTED),
    # Il livello vero di un gruppo o di una scena è almeno quello di ciò che contiene (`service.effective_level`)
    "group": _Kind("gruppo", FREE), "scene": _Kind("scena", FREE),
    "script": _Kind("script", PROTECTED), "automation": _Kind("automazione", PROTECTED),
}
_CLASSES: Dict[Tuple[str, str], _Kind] = {
    ("cover", "gate"): _Kind("cancello", PROTECTED), ("cover", "garage"): _Kind("porta del garage", PROTECTED),
    ("cover", "door"): _Kind("porta", PROTECTED), ("cover", "window"): _Kind("finestra", PROTECTED),
    **{("cover", c): _Kind(label, CONFIRM) for c, label in (
        ("blind", "veneziana"), ("curtain", "tenda"), ("shade", "tenda"), ("shutter", "tapparella"),
        ("awning", "tenda da sole"), ("damper", "serranda dell'aria"))},
    # Dicono se c'è qualcuno, o se la casa è aperta
    **{("binary_sensor", c): _Kind(label, PRIVATE) for c, label in (
        ("motion", "movimento"), ("occupancy", "presenza"), ("presence", "presenza"), ("moving", "movimento"),
        ("sound", "rumore"), ("vibration", "vibrazione"), ("door", "porta aperta"), ("garage_door", "garage aperto"),
        ("window", "finestra aperta"), ("opening", "apertura"), ("lock", "serratura aperta"))},
    ("event", "doorbell"): _Kind("campanello", PRIVATE), ("event", "motion"): _Kind("movimento", PRIVATE),
    **{("binary_sensor", c): _Kind("sensore", FREE) for c in (
        "battery", "battery_charging", "carbon_monoxide", "cold", "connectivity", "gas", "heat", "light", "moisture",
        "plug", "power", "problem", "running", "safety", "smoke", "tamper", "update")},
    **{("sensor", c): _Kind("misura", FREE) for c in (
        "apparent_power", "aqi", "atmospheric_pressure", "battery", "carbon_dioxide", "carbon_monoxide", "current",
        "energy", "energy_storage", "frequency", "gas", "humidity", "illuminance", "irradiance", "moisture", "monetary",
        "pm1", "pm10", "pm25", "power", "power_factor", "precipitation", "precipitation_intensity", "pressure",
        "reactive_power", "signal_strength", "sound_pressure", "temperature", "volatile_organic_compounds", "voltage",
        "volume", "volume_flow_rate", "water", "weight", "wind_speed")},
}


def _kind(domain: str, device_class: Optional[str]) -> Tuple[str, _Kind]:
    declared = _CLASSES.get((domain, device_class or ""))
    if declared:
        return f"{domain}.{device_class}", declared
    return domain, _DOMAINS.get(domain) or _Kind(f"tipo non riconosciuto ({domain})", PROTECTED)


# --- Azioni ---------------------------------------------------------------------------------------------

ValueOf = Callable[[Mapping[str, Any]], Union[NumberValue, ChoiceValue, None]]


@dataclass(frozen=True)
class _Op:
    """Un'azione e il servizio che la fa. `feature`: il bit di `supported_features` che la dichiara. `value`: il valore
    che vuole, dagli attributi dell'entità (se non lo dicono, l'azione non si offre), mandato nel campo `field`."""
    action: Action
    service: str
    feature: int = 0
    field: str = ""
    value: Optional[ValueOf] = None


def _on_off(domain: str, on: int = 0, off: int = 0) -> Tuple[_Op, ...]:
    return (_Op(Action("turn_on", "Accendi", expected=("on",)), f"{domain}.turn_on", on),
            _Op(Action("turn_off", "Spegni", expected=("off",)), f"{domain}.turn_off", off))


def _temperature(attrs: Mapping[str, Any]) -> Optional[NumberValue]:
    low, high = attrs.get("min_temp"), attrs.get("max_temp")
    return NumberValue(low, high, "°") if _is_number(low) and _is_number(high) else None


def _hvac_modes(attrs: Mapping[str, Any]) -> Optional[ChoiceValue]:
    modes = attrs.get("hvac_modes")
    return ChoiceValue(tuple(str(m) for m in modes)) if isinstance(modes, list) and modes else None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _why_unreachable(base: str) -> str:
    """Una connessione rifiutata non dice se è spento Home Assistant o sbagliato il nome: il server può usare un DNS diverso
    da quello del browser con cui l'indirizzo è stato provato. L'indirizzo non si ripete: il messaggio lo legge il modello."""
    host = urlsplit(base).hostname or ""
    try:
        found = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError, ValueError):
        return "Il server non trova il nome di Home Assistant scritto nelle integrazioni: scrivi il suo indirizzo IP."
    if host != "localhost" and not host.startswith(("127.", "[", ":")) and all(a.is_loopback for a in found):
        return "Per il server il nome di Home Assistant scritto nelle integrazioni porta al server stesso: scrivi il suo indirizzo IP."
    return UNREACHABLE


def _number(state: Any) -> Optional[float]:
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _utc(instant: datetime) -> str:
    return instant.astimezone(timezone.utc).isoformat()


def _instant(value: Any) -> datetime:
    """Un istante di Home Assistant: millisecondi dall'epoca (statistiche) o testo ISO con il fuso."""
    if _is_number(value):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).astimezone()
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone()


_SET_TEMPERATURE = Action("set_temperature", "Imposta la temperatura", confirmed_by="temperature")
_OPS: Dict[str, Tuple[_Op, ...]] = {
    "light": _on_off("light"), "media_player": _on_off("media_player", 128, 256), "switch": _on_off("switch"),
    "siren": _on_off("siren", 1, 2), "fan": _on_off("fan"), "humidifier": _on_off("humidifier"),
    "climate": (
        # Acceso non è uno stato: dopo l'accensione lo stato è la modalità
        _Op(Action("turn_on", "Accendi"), "climate.turn_on", 256),
        _Op(Action("turn_off", "Spegni", expected=("off",)), "climate.turn_off", 128),
        _Op(_SET_TEMPERATURE, "climate.set_temperature", 1, "temperature", _temperature),
        _Op(Action("set_mode", "Imposta la modalità", confirmed_by="mode"), "climate.set_hvac_mode", 0, "hvac_mode",
            _hvac_modes)),
    "water_heater": (_Op(_SET_TEMPERATURE, "water_heater.set_temperature", 1, "temperature", _temperature),),
    "vacuum": (
        _Op(Action("start", "Avvia", expected=("cleaning",)), "vacuum.start", 8192),
        _Op(Action("return_home", "Rimanda alla base", expected=("returning", "docked")), "vacuum.return_to_base", 16)),
    "cover": (
        _Op(Action("open", "Apri", expected=("open", "opening")), "cover.open_cover", 1),
        _Op(Action("close", "Chiudi", expected=("closed", "closing")), "cover.close_cover", 2),
        _Op(Action("stop", "Ferma"), "cover.stop_cover", 8),
        _Op(Action("set_position", "Imposta l'apertura", expected=("opening", "closing"), confirmed_by="position"),
            "cover.set_cover_position", 4, "position", lambda attrs: NumberValue(0, 100, "%"))),
    "valve": (
        _Op(Action("open", "Apri", expected=("open", "opening")), "valve.open_valve", 1),
        _Op(Action("close", "Chiudi", expected=("closed", "closing")), "valve.close_valve", 2)),
    "lock": (
        _Op(Action("lock", "Chiudi a chiave", expected=("locked", "locking")), "lock.lock"),
        _Op(Action("unlock", "Sblocca", expected=("unlocked", "unlocking", "open", "opening")), "lock.unlock"),
        _Op(Action("open", "Apri", expected=("open", "opening", "unlocked")), "lock.open", 1)),
    "alarm_control_panel": (
        _Op(Action("arm_away", "Inserisci (fuori casa)", expected=("armed_away", "arming")),
            "alarm_control_panel.alarm_arm_away", 2),
        _Op(Action("arm_home", "Inserisci (in casa)", expected=("armed_home", "arming")),
            "alarm_control_panel.alarm_arm_home", 1),
        _Op(Action("arm_night", "Inserisci (notte)", expected=("armed_night", "arming")),
            "alarm_control_panel.alarm_arm_night", 4),
        _Op(Action("disarm", "Disinserisci", expected=("disarmed",)), "alarm_control_panel.alarm_disarm")),
    "group": _on_off("homeassistant"),
    "scene": (_Op(Action("activate", "Attiva"), "scene.turn_on"),),
    "script": (_Op(Action("run", "Esegui"), "script.turn_on"),),
}


def _actions(domain: str, attrs: Mapping[str, Any]) -> Tuple[Action, ...]:
    features = attrs.get("supported_features")
    actions = []
    for op in _OPS.get(domain, ()):
        if op.feature and isinstance(features, int) and not features & op.feature:
            continue
        if op.value is None:
            actions.append(op.action)
            continue
        value = op.value(attrs)
        if value is not None:
            a = op.action
            actions.append(Action(a.id, a.label, value, a.expected, a.confirmed_by))
    return tuple(actions)


# --- Stato ------------------------------------------------------------------------------------------------

# Attributo del servizio -> dettaglio. Solo questi: gli altri possono contenere coordinate, indirizzi, titoli scritti da altri
_DETAILS = {"unit_of_measurement": "unit", "current_temperature": "current_temperature", "temperature": "temperature",
            "current_humidity": "current_humidity", "hvac_action": "activity", "current_position": "position",
            "battery_level": "battery"}


def _reading(domain: str, raw: Mapping[str, Any]) -> Reading:
    attrs = raw.get("attributes") or {}
    state = clean_name(raw.get("state"), "unknown")
    details = {name: value if _is_number(value) else clean_name(value, "")
               for key, name in _DETAILS.items() if (value := attrs.get(key)) is not None}
    if domain == "climate":
        details["mode"] = state
    return Reading(state, details, state != "unavailable")


def _resource(raw: Mapping[str, Any], entity: Mapping[str, Any], devices: Mapping[str, Any],
              areas: Mapping[str, str]) -> Resource:
    entity_id = raw["entity_id"]
    domain = entity_id.split(".", 1)[0]
    attrs = raw.get("attributes") or {}
    kind, described = _kind(domain, attrs.get("device_class"))
    area_id = entity.get("area_id") or (devices.get(entity.get("device_id")) or {}).get("area_id")
    listed = attrs.get("entity_id")
    members = tuple(str(m) for m in listed) if isinstance(listed, (list, tuple)) and listed else None
    return Resource(
        id=entity_id, name=clean_name(attrs.get("friendly_name"), entity_id), kind=kind, kind_label=described.label,
        proposed=described.level, reading=_reading(domain, raw), area=areas.get(area_id),
        actions=_actions(domain, attrs), identity=entity.get("id"), members=members,
        # Uno script o un'automazione non dice cosa tocca; una scena di un altro servizio, o un gruppo vuoto, nemmeno
        opaque=domain in ("script", "automation") or (domain in ("scene", "group") and members is None))


# --- Il connettore ------------------------------------------------------------------------------------------

def _credentials() -> Optional[Tuple[str, str]]:
    from app.integrations.manager import get_integration_manager

    saved = get_integration_manager().get_active_credentials("home_assistant") or {}
    url, token = str(saved.get("base_url") or "").strip().rstrip("/"), str(saved.get("access_token") or "").strip()
    return (url, token) if url.startswith(("http://", "https://")) and token else None


def _socket(base: str) -> socket.socket:
    url = httpx.URL(base)
    return socket.create_connection((url.host, url.port or (443 if url.scheme == "https" else 80)), CONNECT_TIMEOUT)


class HomeAssistantConnector:
    id = "home_assistant"
    name = "Home Assistant"
    integration = "home_assistant"

    def __init__(self, credentials: Callable[[], Optional[Tuple[str, str]]] = _credentials):
        self._credentials = credentials

    def configured(self) -> bool:
        return self._credentials() is not None

    def owns_mcp_tool(self, tool_name: str) -> bool:
        # I nomi che dà l'integrazione «Model Context Protocol Server», anche con davanti quelli dei server che la inoltrano
        name = tool_name.rsplit("__", 1)[-1]
        return name == "GetLiveContext" or name.startswith("Hass")

    def resources(self) -> List[Resource]:
        states = self._get("/api/states")
        areas, devices, entities = self._registries()
        try:
            return [_resource(raw, entities.get(raw["entity_id"], {}), devices, areas) for raw in states
                    if _ENTITY_ID.match(raw["entity_id"])]
        except (KeyError, TypeError, AttributeError) as e:
            raise ConnectorError(UNEXPECTED) from e

    def read(self, resource_id: str) -> Reading:
        raw = self._get(f"/api/states/{self._checked(resource_id)}")
        if not isinstance(raw, dict):
            raise ConnectorError(UNEXPECTED)
        return _reading(resource_id.split(".", 1)[0], raw)

    def history(self, resource_id: str, span: Period) -> History:
        """Le statistiche di Home Assistant (API WebSocket del registratore); se non ce ne sono (un'entità senza
        `state_class`, un comando che non c'è) la cronologia degli stati, che dura pochi giorni."""
        raw = self._get(f"/api/states/{self._checked(resource_id)}")
        attrs = raw.get("attributes") or {} if isinstance(raw, dict) else {}
        unit = clean_name(attrs.get("unit_of_measurement"), "")
        state_class = attrs.get("state_class")
        counter = state_class in ("total", "total_increasing")
        try:
            rows = self._statistics(resource_id, span, counter)
        except ConnectorError:
            rows = ()
        if rows:
            return History(counter, rows, unit)
        return replace(summarize(self._samples(resource_id, span), span, state_class), unit=unit)

    def _statistics(self, resource_id: str, span: Period, counter: bool) -> Tuple[Tuple[datetime, Dict[str, float]], ...]:
        keys = ("change",) if counter else ("min", "mean", "max")
        with self._websocket(UNREACHABLE) as ws:
            ws.send(json.dumps({"id": 1, "type": "recorder/statistics_during_period", "statistic_ids": [resource_id],
                                "start_time": _utc(span.start), "end_time": _utc(span.end), "period": span.per,
                                "types": list(keys)}))
            answer = self._receive(ws, "result", HISTORY_TIMEOUT)
            rows = []
            # Un comando rifiutato non ha `result`: come un'entità senza statistiche
            for item in (answer.get("result") or {}).get(resource_id, []):
                values = {k: round(item[k], 3) for k in keys if _is_number(item.get(k))}
                if values:
                    rows.append((_instant(item["start"]), values))
        return tuple(rows)

    def _samples(self, resource_id: str, span: Period) -> List[Tuple[datetime, Optional[float]]]:
        """La cronologia degli stati come (da quando, valore); None dove lo stato non è un numero."""
        # `end_time`: senza, Home Assistant dà un giorno solo dall'inizio
        params = {"filter_entity_id": resource_id, "end_time": _utc(span.end), "minimal_response": "", "no_attributes": ""}
        try:
            found = self._request("GET", f"/api/history/period/{quote(_utc(span.start))}", params=params,
                                  timeout=HISTORY_TIMEOUT).json()
            samples, words = [], set()
            for item in (found[0] if found else []):
                value = _number(item.get("state"))
                if value is None:
                    words.add(item.get("state"))
                when = _instant(item.get("last_changed") or item.get("last_updated"))
                samples.append((max(when, span.start), value))
        except (KeyError, TypeError, AttributeError, ValueError, IndexError) as e:
            raise ConnectorError(UNEXPECTED) from e
        if words - {"unavailable", "unknown"} and all(value is None for _, value in samples):
            raise ThingError("Questa cosa non ha valori numerici: lo storico c'è solo per le misure e i contatori.")
        return samples

    def act(self, resource_id: str, action_id: str, value: Any = None) -> None:
        domain = self._checked(resource_id).split(".", 1)[0]
        op = next((o for o in _OPS.get(domain, ()) if o.action.id == action_id), None)
        if op is None:
            raise ConnectorError("Azione che Home Assistant non ha per questa cosa.")
        data = {"entity_id": resource_id, **({op.field: value} if op.field else {})}
        self._request("POST", f"/api/services/{op.service.replace('.', '/')}", json=data, timeout=ACT_TIMEOUT)

    # --- rete -------------------------------------------------------------------------------------------------

    @staticmethod
    def _checked(resource_id: str) -> str:
        if not _ENTITY_ID.match(resource_id):
            raise ConnectorError("Id di un'entità non valido.")
        return resource_id

    def _access(self) -> Tuple[str, str]:
        access = self._credentials()
        if access is None:
            raise ConnectorError("L'integrazione di Home Assistant non è configurata: mancano l'indirizzo o il token.")
        return access

    def _get(self, path: str) -> Any:
        try:
            return self._request("GET", path, timeout=READ_TIMEOUT).json()
        except ValueError as e:
            raise ConnectorError(UNEXPECTED) from e

    def _request(self, method: str, path: str, *, timeout: float, json: Any = None,
                 params: Optional[Mapping[str, str]] = None) -> httpx.Response:
        """Una richiesta, senza seguire i reindirizzamenti (il token andrebbe a un altro indirizzo) né i proxy
        dell'ambiente. Gli errori non portano il testo dell'eccezione, che contiene l'indirizzo."""
        base, token = self._access()
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT), trust_env=False) as client:
                response = client.request(method, f"{base}{path}", json=json, params=params,
                                          headers={"Authorization": f"Bearer {token}"})
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.InvalidURL, httpx.UnsupportedProtocol) as e:
            raise ConnectorError(_why_unreachable(base)) from e
        except httpx.HTTPError as e:
            if method == "POST":
                raise OutcomeUnknown("Il comando è partito, ma Home Assistant non ha confermato in tempo.") from e
            raise ConnectorError(UNREACHABLE) from e
        if response.status_code in (401, 403):
            raise ConnectorError(UNAUTHORIZED)
        if response.status_code == 404:
            raise ConnectorError("Home Assistant non conosce questa cosa o questa azione.")
        if method == "POST" and response.status_code >= 500:
            raise OutcomeUnknown("Home Assistant ha dato un errore mentre eseguiva il comando.")
        if response.status_code != 200:
            raise ConnectorError(f"Home Assistant ha rifiutato la richiesta (HTTP {response.status_code}).")
        return response

    @contextmanager
    def _websocket(self, failed: str) -> Iterator[Any]:
        """La connessione WebSocket già autenticata. `failed`: il messaggio se non riesce."""
        base, token = self._access()
        try:
            # Con un socket già aperto la libreria non segue reindirizzamenti: il token andrebbe a un altro indirizzo
            with ws_connect(f"ws{base[4:]}/api/websocket", sock=_socket(base), open_timeout=CONNECT_TIMEOUT,
                            close_timeout=1, max_size=MAX_WS_MESSAGE) as ws:
                self._receive(ws, "auth_required")
                ws.send(json.dumps({"type": "auth", "access_token": token}))
                self._receive(ws, "auth_ok")
                yield ws
        except (OSError, WebSocketException) as e:
            raise ConnectorError(failed) from e
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ConnectorError(UNEXPECTED) from e

    def _registries(self) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """(nome di ogni area, dispositivi per id, entità registrate per `entity_id`)."""
        with self._websocket("Home Assistant non dà l'elenco delle aree: la connessione WebSocket (`/api/websocket`) "
                             "non riesce.") as ws:
            found = {}
            for number, name in enumerate(_REGISTRIES, 1):
                ws.send(json.dumps({"id": number, "type": f"config/{name}_registry/list"}))
                answer = self._receive(ws, "result")
                if not answer.get("success"):
                    raise ConnectorError(UNAUTHORIZED)
                found[name] = answer["result"]
            return ({a["area_id"]: clean_name(a.get("name"), a["area_id"]) for a in found["area"]},
                    {d["id"]: d for d in found["device"]}, {e["entity_id"]: e for e in found["entity"]})

    @staticmethod
    def _receive(ws: Any, wanted: str, timeout: float = READ_TIMEOUT) -> Dict[str, Any]:
        message = json.loads(ws.recv(timeout=timeout))
        if message.get("type") == "auth_invalid":
            raise ConnectorError(UNAUTHORIZED)
        if message.get("type") != wanted:
            raise ConnectorError(UNEXPECTED)
        return message
