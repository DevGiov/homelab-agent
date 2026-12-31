"""Che cosa c'è nel risultato di uno strumento, senza modello: un elenco di voci con una chiave stabile, o uno stato.

Le chiavi vengono da `source` e `id` (Scout), dal solo `id` (Horizon), da un indirizzo; altrimenti da un'impronta della voce
senza i numeri e le date, che cambiano. Una fonte che non ha risposto è un errore, non un elenco vuoto."""
import hashlib
import html
import json
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

LIST, STATE, EMPTY = "list", "state", "empty"
MAX_ITEMS = 5000  # oltre, il controllo fallisce: tagliare farebbe sembrare nuovo ciò che scorre
ITEM_CHARS = 1500  # quanto di una voce si dà al modello
VALUE_CHARS = 300

_LIST_KEYS = ("results", "items", "alerts", "events", "earthquakes", "features", "articles", "entries", "data")
_ID_KEYS = ("id", "ref", "doi", "uid", "guid")
_URL_KEYS = ("url", "link", "href", "booking_url")
_TITLE_KEYS = ("title", "name", "headline", "text", "summary", "description")
_DATE_KEYS = ("published", "published_at", "posted_at", "created_at", "date", "time")
# Come una risposta di Scout si riconosce anche quando non ha risultati: le liste vuote non le scrive
_SEARCH_KEYS = ("total_per_source", "errors_per_source")
# Cambiano a ogni lettura senza che sia cambiato niente
_READ_STAMPS = frozenset({"fetched_at", "checked_at", "updated_at", "generated_at", "retrieved_at", "timestamp", "latency_ms",
                          "elapsed_ms"})
_VOLATILE = _READ_STAMPS | {"search", "notes", "note", "data_label"}
_SOURCES_OPEN, _SOURCES_CLOSE = "<!-- SOURCES:", " -->"
_READ_AT = re.compile(r"(^|_)(updated|modified|checked|fetched|scraped|indexed|seen|last)(_|$)")
_FEED = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?(?:<!--.*?-->\s*|<\?[^>]*\?>\s*)*<(?:rss|feed|rdf:RDF)[\s>]", re.DOTALL | re.IGNORECASE)
_ENTRY = re.compile(r"<(item|entry)(?:\s[^>]*)?>(.*?)</\1\s*>", re.DOTALL | re.IGNORECASE)
_LINK = re.compile(r"<link\b([^>]*)>", re.IGNORECASE)
_ATTRIBUTE = re.compile(r"""\b(href|rel)\s*=\s*["']([^"']*)["']""", re.IGNORECASE)
_CURRENCY = {"€": "EUR", "euro": "EUR", "$": "USD", "dollari": "USD", "£": "GBP", "sterline": "GBP"}
_MEASURE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*[^\d]{0,12}$")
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
        """Per il modello: prima il titolo e i numeri, poi i testi dal più corto, con i lunghi accorciati."""
        def rank(pair: Tuple[str, Any]) -> Tuple[int, int]:
            key, value = pair
            return (0, 0) if key in _TITLE_KEYS[:4] else (1, 0) if parse_number(value) is not None else (2, len(str(value)))

        lines, left = [], ITEM_CHARS
        for key, value in sorted(self.data.items(), key=rank):
            shown = value if isinstance(value, str) else _dump(value)
            line = f"{key[:60]}: {shown[:VALUE_CHARS]}{'…' if len(shown) > VALUE_CHARS else ''}"
            if len(line) <= left:
                lines.append(line)
                left -= len(line) + 1
        return "\n".join(lines)

    @property
    def fingerprint(self) -> str:
        return _digest({k: v for k, v in self.data.items() if not _changes_alone(k)})

    @property
    def currency(self) -> str:
        return currency_code(self.data.get("currency"))


@dataclass(frozen=True)
class Reading:
    shape: str = EMPTY
    items: Tuple[Item, ...] = ()
    state: Optional[Mapping[str, Any]] = None
    error: str = ""
    detail: str = ""  # una fonte che non ha risposto, un avvertimento della fonte
    unofficial: bool = False
    # Le fonti di una ricerca di Scout: chi ha risposto, e chi no con il motivo
    answered: Tuple[str, ...] = ()
    silent: Mapping[str, str] = field(default_factory=dict)

    @property
    def state_text(self) -> str:
        content = (self.state or {}).get("content")
        return content if isinstance(content, str) and len(self.state or {}) == 1 else _dump(self.state)

    @property
    def state_print(self) -> str:
        return _digest(self.state)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_dump(value).encode("utf-8")).hexdigest()[:32]


def _changes_alone(key: str) -> bool:
    """Un campo che dice quando la voce è stata letta o aggiornata, non che cosa è."""
    return key in _READ_STAMPS or bool(_READ_AT.search(key.lower()))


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
        elif len(text) - text.rfind(separator) == 4 and text.lstrip("+-").split(separator)[0] != "0":
            return None
        else:
            text = text.replace(separator, ".")
    try:
        return float(text)
    except ValueError:
        return None


def parse_measure(value: Any) -> Optional[float]:
    """Una misura scritta da un programma («21.375 °C»): il punto è sempre il decimale."""
    match = _MEASURE.match(value.strip()) if isinstance(value, str) and len(value) <= 40 else None
    return float(match.group(1)) if match else parse_number(value)


def currency_code(value: Any) -> str:
    """`EUR` anche da «€» o «euro»; vuoto se non si riconosce."""
    text = str(value or "").strip()
    return _CURRENCY.get(text.lower()) or (text.upper() if re.fullmatch(r"[A-Za-z]{3}", text) else "")


def number_of(data: Optional[Mapping[str, Any]], name: str, *, measure: bool = False) -> Optional[float]:
    """Il campo `name`, anche dentro altri («sensore.valore»). `measure`: lo scrive la casa, non una persona."""
    value: Any = data
    for part in name.split("."):
        value = value.get(part) if isinstance(value, Mapping) else None
    return parse_measure(value) if measure else parse_number(value)


def is_price(name: str) -> bool:
    """Il campo di un importo: solo lì una valuta diversa cambia il confronto."""
    return bool(re.search(r"price|cost|fare|amount|prezzo", name.lower()))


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


def _credited(items: List[Item], result: Mapping[str, Any]) -> List[Item]:
    """Una fonte sola per tutta la risposta: si dice nei messaggi, ma non entra nelle chiavi."""
    credit = result.get("source")
    name = credit.get("name") if isinstance(credit, Mapping) else credit
    if not isinstance(name, str):
        return items
    # «INGV (https://…), CC BY 4.0, …»: nel messaggio basta chi è
    name = re.split(r"\s*\(https?://", name)[0]
    return [replace(i, source=i.source or name[:60]) for i in items]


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
        key = f"{source}:{own}" if source else own
    elif url:
        key = f"url:{url}"
    else:
        words = {k: v for k, v in data.items() if isinstance(v, str) and parse_number(v) is None and k not in _DATE_KEYS
                 and not _changes_alone(k)}
        key = f"voce:{_digest(words or data)}"
    title = _first(raw, _TITLE_KEYS)
    if not title and raw.get("origin") and raw.get("destination"):
        title = " ".join(str(raw[k]) for k in ("carrier", "origin", "destination", "depart_at") if raw.get(k))
    at = next((d for d in (_date(raw.get(k)) for k in (*_DATE_KEYS, "text")) if d), None)
    return Item(key[:500], (title or _dump(data))[:300], url[:1000], source[:60], data, at)


def _unique(items: Sequence[Item]) -> Tuple[Item, ...]:
    return tuple({i.key: i for i in reversed(items)}.values())[::-1]


def _alerts(result: Mapping[str, Any]) -> Optional[Reading]:
    """Le allerte di Horizon. Livello 0 è «nessuna allerta»; un livello non trasmesso non è né l'uno né l'altro; un bollettino
    scaduto non dice niente di oggi."""
    rows = result.get("alerts")
    if not isinstance(rows, list) or not all(isinstance(r, Mapping) for r in rows):
        return None
    if result.get("stale"):
        return Reading(error=_warning(result) or "il bollettino non è più valido")
    if not any("level" in r for r in rows):
        return None
    levels = [parse_number(r.get("level")) for r in rows]
    items = [_item(r) for r, level in zip(rows, levels, strict=True) if level]
    detail = "il livello di un'allerta non è stato trasmesso" if None in levels else _warning(result)
    if None in levels and not items:
        return Reading(error=detail)
    return Reading(LIST if items else EMPTY, _unique(_credited(items, result)), detail=detail)


def _tag_text(entry: str, *names: str) -> str:
    for name in names:
        match = re.search(rf"<{name}(?:\s[^>]*)?>(.*?)</{name}\s*>", entry, re.DOTALL | re.IGNORECASE)
        if match:
            text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda m: html.escape(m.group(1)), match.group(1), flags=re.DOTALL)
            return " ".join(re.sub(r"<[^>]*>", " ", html.unescape(re.sub(r"<[^>]*>", " ", text))).split())
    return ""


def _feed_date(text: str) -> Optional[datetime]:
    try:
        at = parsedate_to_datetime(text)
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return _date(text)


def _feed(content: str) -> Reading:
    """Le voci di un feed RSS o Atom. Con espressioni regolari e non con un parser XML: di un file scritto da altri servono
    quattro campi, non le sue entità."""
    items = []
    for _, entry in _ENTRY.findall(content):
        url = _tag_text(entry, "link")
        for attributes in _LINK.findall(entry):
            found = {k.lower(): v for k, v in _ATTRIBUTE.findall(attributes)}
            if found.get("href") and found.get("rel", "alternate").lower() == "alternate":
                url = url or html.unescape(found["href"])
        data = {"id": _tag_text(entry, "guid", "id"), "title": _tag_text(entry, "title"), "url": url,
                "published": _tag_text(entry, "pubDate", "published", "updated", "dc:date"),
                "summary": _tag_text(entry, "description", "summary")}
        item = _item({k: v for k, v in data.items() if v})
        items.append(replace(item, at=_feed_date(data["published"])))
    return Reading(LIST if items else EMPTY, _unique(items))


def _web_pages(text: str) -> Optional[List[Item]]:
    """Le pagine di una ricerca web, dal segno che il registry mette in fondo: uno uguale nel testo di una pagina viene prima.
    None se non si legge."""
    start = text.rfind(_SOURCES_OPEN)
    if start < 0:
        return []
    try:
        pages = json.loads(text[start + len(_SOURCES_OPEN):].rstrip().removesuffix(_SOURCES_CLOSE.strip()))
    except ValueError:
        return None
    return [_item(p) for p in pages if isinstance(p, Mapping)] if isinstance(pages, list) else None


def _found(result: Mapping[str, Any]) -> Optional[List[Item]]:
    """Le voci di un elenco; None se il risultato non è un elenco."""
    keys = [k for k in _LIST_KEYS if isinstance(result.get(k), list)]
    keys = keys or [k for k, v in result.items() if isinstance(v, list) and v and all(
        isinstance(x, Mapping) and (_first(x, _ID_KEYS) or _first(x, _URL_KEYS)) for x in v)][:1]
    for key in keys:
        if all(isinstance(x, Mapping) for x in result[key]):
            return _credited([_item(x) for x in result[key]], result)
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
    if isinstance(content, str) and _FEED.match(content[:5000]):
        return _limited(_feed(content))
    if isinstance(content, str):
        if result.get("note") or not content.strip():
            return Reading(error="la risposta non ha un testo leggibile")
        return Reading(STATE, state={"content": " ".join(content.split())})
    if result.get("degraded"):
        return Reading(error="i motori di ricerca non hanno risposto")
    if isinstance(result.get("result"), str) and isinstance(result.get("query"), str):  # web_search
        pages = _web_pages(result["result"])
        return Reading(error="l'elenco delle pagine trovate non si legge") if pages is None else Reading(
            LIST if pages else EMPTY, _unique(pages))
    if (alerts := _alerts(result)) is not None:
        return alerts
    found, detail = _found(result), _warning(result)
    if found is None:
        state = {k: v for k, v in result.items() if k not in _VOLATILE}
        return Reading(STATE, state=state, detail=detail) if state else Reading(error="risposta vuota")
    searched = any(k in result for k in _SEARCH_KEYS) or not set(result) - {"warnings", "next"}
    totals, errors = result.get("total_per_source"), result.get("errors_per_source")
    silent = {str(k)[:60]: str(v.get("detail") if isinstance(v, Mapping) else v)[:200] for k, v in errors.items()} if isinstance(
        errors, Mapping) else {}
    answered = tuple(str(k)[:60] for k in totals if str(k)[:60] not in silent) if isinstance(totals, Mapping) else ()
    if not found and searched and not answered:
        return Reading(error=detail or "nessuna fonte ha risposto", silent=silent, unofficial=True)
    # Una risposta di Scout senza risultati non dice che tipo di fonti ha interrogato: si tratta come non ufficiale
    access = {str(i.data.get("access")) for i in found if i.data.get("access")}
    unofficial = bool(access - {"official"}) or (searched and not access)
    return _limited(Reading(LIST if found else EMPTY, _unique(found), detail=detail, unofficial=unofficial, answered=answered,
                            silent=silent))


def _limited(reading: Reading) -> Reading:
    return reading if len(reading.items) <= MAX_ITEMS else Reading(error="la risposta ha troppe voci per seguirle tutte")
