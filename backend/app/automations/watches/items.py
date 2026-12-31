"""Che cosa c'è nel risultato di uno strumento, senza modello: un elenco di voci con una chiave stabile, o uno stato.

Le chiavi vengono da `source` e `id` (Scout), dalla lista `ids` accanto a una lista di righe (Horizon), da un indirizzo;
altrimenti da un'impronta della voce senza i suoi numeri, che cambiano. Una fonte che non ha risposto è un errore, non un
elenco vuoto."""
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

LIST, STATE, EMPTY = "list", "state", "empty"
MAX_ITEMS = 100
ITEM_CHARS = 1500  # quanto di una voce si conserva e si dà al modello
STATE_CHARS = 8000

_LIST_KEYS = ("results", "items", "alerts", "events", "earthquakes", "features", "articles", "entries", "data")
_ID_KEYS = ("id", "ref", "doi", "uid", "guid")
_URL_KEYS = ("url", "link", "href", "booking_url")
_TITLE_KEYS = ("title", "name", "headline", "line", "summary", "description")
_DATE_KEYS = ("published", "published_at", "posted_at", "created_at", "date", "time")
# Come una risposta di Scout si riconosce anche quando non ha risultati: le liste vuote non le scrive
_SEARCH_KEYS = ("total_per_source", "errors_per_source")
# Cambiano a ogni lettura senza che sia cambiato niente
_VOLATILE = frozenset({"search", "notes", "note", "fetched_at", "checked_at", "updated_at", "generated_at", "retrieved_at",
                       "timestamp", "latency_ms", "elapsed_ms", "data_label"})
_SOURCES = re.compile(r"<!-- SOURCES:(\[.*\]) -->", re.DOTALL)
_ALERT = re.compile(r"^allerta:(.+):(\d)$")
_LEADING_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?")
_NUMBER = re.compile(r"^[^\d\s+-]{0,4}\s*([+-]?\d[\d.,]*)\s*[^\d]{0,6}$")


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    url: str = ""
    source: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)
    at: Optional[datetime] = None

    @property
    def text(self) -> str:
        return _dump(self.data)[:ITEM_CHARS]

    @property
    def fingerprint(self) -> str:
        return _digest(self.data)


@dataclass(frozen=True)
class Reading:
    shape: str = EMPTY
    items: Tuple[Item, ...] = ()
    state: Optional[Mapping[str, Any]] = None
    error: str = ""
    detail: str = ""  # una fonte che non ha risposto, un avvertimento della fonte
    unofficial: bool = False

    @property
    def state_text(self) -> str:
        return _dump(self.state)[:STATE_CHARS]

    @property
    def state_print(self) -> str:
        return _digest(self.state)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_dump(value).encode("utf-8")).hexdigest()[:32]


# --- Numeri e date ----------------------------------------------------------------------------------

def parse_number(value: Any) -> Optional[float]:
    """Il numero di un campo, anche scritto con la valuta («1.299,00 €»). None se non lo è, o se non si sa come leggerlo:
    «1.299» può essere mille o uno."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    match = _NUMBER.match(value.strip()) if isinstance(value, str) and len(value) <= 40 else None
    if not match:
        return None
    text = match.group(1)
    dot, comma = text.rfind("."), text.rfind(",")
    if dot >= 0 and comma >= 0:
        thousands, decimal = (",", ".") if dot > comma else (".", ",")
        text = text.replace(thousands, "").replace(decimal, ".")
    elif dot >= 0 or comma >= 0:
        separator = "." if dot >= 0 else ","
        if text.count(separator) > 1:
            text = text.replace(separator, "")
        elif len(text) - text.rfind(separator) == 4:
            return None
        else:
            text = text.replace(separator, ".")
    try:
        return float(text)
    except ValueError:
        return None


def number_of(data: Optional[Mapping[str, Any]], name: str) -> Optional[float]:
    """Il campo `name`, anche dentro altri («sensore.valore»)."""
    value: Any = data
    for part in name.split("."):
        value = value.get(part) if isinstance(value, Mapping) else None
    return parse_number(value)


def numeric_fields(reading: Reading) -> List[str]:
    """I campi che contengono un numero, per dirli a chi ne ha nominato uno che non c'è."""
    found: Dict[str, None] = {}

    def walk(data: Mapping[str, Any], prefix: str) -> None:
        for key, value in data.items():
            if isinstance(value, Mapping) and not prefix:
                walk(value, f"{key}.")
            elif key not in _ID_KEYS and parse_number(value) is not None:
                found[f"{prefix}{key}"] = None

    for data in [i.data for i in reading.items] + ([reading.state] if reading.state else []):
        walk(data, "")
    return list(found)[:20]


def _date(value: Any) -> Optional[datetime]:
    match = _LEADING_DATE.match(value) if isinstance(value, str) else None
    if not match:
        return None
    try:
        return datetime.fromisoformat(f"{match.group(1)}T{match.group(2) or '00:00'}").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def alert_level(key: str) -> Optional[Tuple[str, int]]:
    """(zona e giorno, livello) della chiave di un'allerta di Horizon: il livello è nell'id."""
    match = _ALERT.match(key)
    return (match.group(1), int(match.group(2))) if match else None


# --- Voci -------------------------------------------------------------------------------------------

def _first(data: Mapping[str, Any], keys: Sequence[str]) -> str:
    return next((str(data[k]) for k in keys if isinstance(data.get(k), (str, int)) and str(data[k]).strip()), "")


def _web(url: str) -> str:
    try:
        parts = urlsplit(url)
        return url if parts.scheme in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def _item(raw: Mapping[str, Any], source: str = "") -> Item:
    if isinstance(raw.get("properties"), Mapping):  # GeoJSON
        raw = {**raw["properties"], **({"id": raw["id"]} if raw.get("id") else {})}
    data = {k: v for k, v in raw.items() if k not in ("image", "geometry")}
    source = str(raw["source"]) if isinstance(raw.get("source"), str) else source
    own, url = _first(raw, _ID_KEYS), _web(_first(raw, _URL_KEYS))
    if own:
        key = f"{source}:{own}"
    elif url:
        key = f"url:{url}"
    else:
        words = {k: v for k, v in data.items() if isinstance(v, str) and parse_number(v) is None}
        key = f"voce:{_digest(words or data)}"
    title = _first(raw, _TITLE_KEYS)
    if not title and raw.get("origin") and raw.get("destination"):
        title = " ".join(str(raw[k]) for k in ("carrier", "origin", "destination", "depart_at") if raw.get(k))
    at = next((d for d in (_date(raw.get(k)) for k in _DATE_KEYS) if d), None)
    return Item(key[:500], (title or _dump(data))[:300], url[:1000], source[:60], data, at)


def _unique(items: Sequence[Item]) -> Tuple[Item, ...]:
    return tuple({i.key: i for i in reversed(items)}.values())[::-1][:MAX_ITEMS]


def _lines(result: Mapping[str, Any]) -> Optional[List[Item]]:
    """Le righe con i loro `ids`, nello stesso ordine; None se non c'è una lista di righe lunga quanto `ids`. Un'allerta di
    livello 0 dice che non c'è un'allerta."""
    ids = result.get("ids")
    if not isinstance(ids, list):
        return None
    lines = next((v for k, v in result.items() if k not in ("ids", "notes") and isinstance(v, list) and len(v) == len(ids)
                  and all(isinstance(x, str) for x in v)), None)
    if lines is None:
        return None
    source = result.get("source") if isinstance(result.get("source"), str) else ""
    out = []
    for own, line in zip(ids, lines, strict=True):
        alert = alert_level(str(own))
        if alert and alert[1] == 0:
            continue
        data = {"line": line, **({"level": alert[1]} if alert else {})}
        out.append(Item(str(own)[:500], line[:300], "", source[:60], data, _date(line)))
    return out


def _found(result: Mapping[str, Any]) -> Optional[List[Item]]:
    """Le voci di un elenco; None se il risultato non è un elenco."""
    if isinstance(result.get("result"), str) and isinstance(result.get("query"), str):  # web_search
        match = _SOURCES.search(result["result"])
        try:
            pages = json.loads(match.group(1)) if match else []
        except ValueError:
            pages = []
        return [_item(p) for p in pages if isinstance(p, Mapping)]
    lines = _lines(result)
    if lines is not None:
        return lines
    keys = [k for k in _LIST_KEYS if isinstance(result.get(k), list)]
    keys = keys or [k for k, v in result.items() if isinstance(v, list) and v and all(
        isinstance(x, Mapping) and (_first(x, _ID_KEYS) or _first(x, _URL_KEYS)) for x in v)][:1]
    for key in keys:
        if all(isinstance(x, Mapping) for x in result[key]):
            return [_item(x) for x in result[key]]
    return [] if any(k in result for k in _SEARCH_KEYS) or not set(result) - {"warnings", "next"} else None


def _warning(result: Mapping[str, Any]) -> str:
    errors = result.get("errors_per_source")
    if isinstance(errors, Mapping) and errors:
        name, why = next(iter(errors.items()))
        return f"{name}: {why.get('detail') if isinstance(why, Mapping) else why}"[:300]
    for key in ("warnings", "notes"):
        if isinstance(result.get(key), list) and result[key]:
            return str(result[key][0])[:300]
    return ""


def read(result: Any) -> Reading:
    """Il risultato di uno strumento, com'è arrivato dal registry."""
    if isinstance(result, list):
        result = {"items": result}
    if not isinstance(result, Mapping):
        return Reading(error="risposta in una forma sconosciuta")
    if result.get("error"):
        return Reading(error=str(result["error"])[:300])
    if result.get("withheld"):  # una cosa di casa privata, con un modello che non può leggerla
        return Reading(error="il dato è privato e questo modello non lo può leggere")
    if "data" in result and "url" in result and isinstance(result["data"], (dict, list)):  # http_get di un JSON
        return read(result["data"])
    content = result.get("content")
    if isinstance(content, str) and content.lstrip()[:1] in ("{", "["):
        try:
            return read(json.loads(content))
        except ValueError:
            pass
    if isinstance(content, str):
        if result.get("note") or not content.strip():
            return Reading(error="la risposta non ha un testo leggibile")
        return Reading(STATE, state={"content": " ".join(content.split())})
    if result.get("degraded"):
        return Reading(error="i motori di ricerca non hanno risposto")
    found, detail = _found(result), _warning(result)
    if found is None:
        state = {k: v for k, v in result.items() if k not in _VOLATILE}
        return Reading(STATE, state=state, detail=detail) if state else Reading(error="risposta vuota")
    searched = any(k in result for k in _SEARCH_KEYS) or not set(result) - {"warnings", "next"}
    if not found and searched and not result.get("total_per_source"):
        return Reading(error=detail or "nessuna fonte ha risposto")
    # Una risposta di Scout senza risultati non dice che tipo di fonti ha interrogato: si tratta come non ufficiale
    access = {str(i.data.get("access")) for i in found if i.data.get("access")}
    unofficial = bool(access - {"official"}) or (searched and not access)
    return Reading(LIST if found else EMPTY, _unique(found), detail=detail, unofficial=unofficial)
