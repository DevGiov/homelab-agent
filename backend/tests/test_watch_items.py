from datetime import datetime, timezone

import pytest

from app.automations.watches.items import (
    EMPTY,
    LIST,
    MAX_ITEMS,
    STATE,
    alert_level,
    number_of,
    numeric_fields,
    parse_number,
    read,
)


@pytest.mark.parametrize("raw,expected", [
    (0, 0.0),
    (42, 42.0),
    (-3, -3.0),
    (3.5, 3.5),
    (True, None),
    (False, None),
    (None, None),
    (float("nan"), None),
    (float("inf"), None),
    (float("-inf"), None),
    ("200", 200.0),
    ("1.299,00 €", 1299.0),
    ("1,299.00", 1299.0),
    ("€ 45,5", 45.5),
    ("12,5 °C", 12.5),
    ("-3", -3.0),
    ("1.299", None),
    ("1.299.000", 1299000.0),
    ("12:30", None),
    ("2026-12-31", None),
    ("nessun numero", None),
    ("1" * 41, None),
])
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


def test_number_of_and_numeric_fields():
    assert number_of({"sensore": {"valore": "12,5 °C"}}, "sensore.valore") == 12.5
    assert number_of({"sensore": {"valore": 1}}, "sensore.manca") is None
    assert number_of(None, "sensore.valore") is None
    lista = read({"results": [{"id": "1", "title": "A", "price": "19,90 €", "nota": "ciao"}]})
    stato = read({"url": "https://example.org", "data": {"sensore": {"valore": 21.5}, "etichetta": "ok"}})
    assert numeric_fields(lista) == ["price"]
    assert numeric_fields(stato) == ["sensore.valore"]


@pytest.mark.parametrize("access,expected_unofficial", [
    ("unofficial", True),
    ("official", False),
])
def test_read_scout_results(access, expected_unofficial):
    r = read({
        "results": [{"source": "vinted", "access": access, "id": "1", "title": "Bici", "url": "https://ex.org/1", "price": 50}],
        "total_per_source": {"vinted": 1},
    })
    assert r.shape == LIST
    assert r.unofficial is expected_unofficial
    assert r.items[0].key == "vinted:1"


def test_read_scout_empty_and_errors():
    vuoto = read({"total_per_source": {"vinted": 0}})
    assert vuoto.shape == EMPTY
    assert vuoto.unofficial is True
    assert not vuoto.error

    solo_err = read({"errors_per_source": {"vinted": {"state": "error", "detail": "x"}}})
    assert solo_err.error and "vinted" in solo_err.error

    misto = read({
        "results": [{"source": "ebay", "access": "official", "id": "2", "title": "T"}],
        "total_per_source": {"ebay": 1},
        "errors_per_source": {"vinted": {"state": "error", "detail": "down"}},
    })
    assert misto.shape == LIST
    assert "vinted" in misto.detail

    avviso = read({"warnings": ["nessuna fonte attiva"]})
    assert avviso.error and "nessuna fonte attiva" in avviso.error


def test_read_horizon_alerts_and_earthquakes():
    allerte = read({
        "place": "X",
        "alerts": ["Allerta arancione", "Nessuna allerta"],
        "ids": ["allerta:Lucc-01:2026-12-31:2", "allerta:Lucc-01:2027-01-01:0"],
        "notes": ["n1"],
        "source": "Y",
    })
    assert allerte.shape == LIST
    assert len(allerte.items) == 1
    assert allerte.items[0].key == "allerta:Lucc-01:2026-12-31:2"
    assert allerte.items[0].data["level"] == 2

    vuoto = read({"alerts": [], "ids": []})
    assert vuoto.shape == EMPTY
    assert not vuoto.error

    q1 = read({
        "search": "a",
        "earthquakes": ["2026-12-31 10:00 · magnitudo 3,1 · Lucca"],
        "ids": ["ingv:123"],
        "notes": ["x"],
    })
    q2 = read({
        "search": "b",
        "earthquakes": ["2026-12-31 10:00 · magnitudo 3,1 · Lucca"],
        "ids": ["ingv:123"],
        "notes": ["y"],
    })
    assert q1.items[0].key == "ingv:123"
    assert q1.items[0].at == datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    assert [i.key for i in q1.items] == [i.key for i in q2.items]
    assert [i.fingerprint for i in q1.items] == [i.fingerprint for i in q2.items]


def test_read_web_search():
    ok = read({"query": "q", "result": 'testo <!-- SOURCES:[{"title":"a","url":"https://example.org/a"}] -->'})
    assert ok.shape == LIST
    assert ok.items[0].key == "url:https://example.org/a"
    assert read({"query": "q", "result": "solo testo senza fonti"}).shape == EMPTY
    assert read({"query": "q", "result": "testo <!-- SOURCES:[{rotto -->"}).shape == EMPTY


def test_read_http_get():
    s1 = read({"status": 200, "url": "https://example.org", "content": "testo   con\n\tspazi"})
    s2 = read({"status": 200, "url": "https://example.org", "content": "testo con spazi"})
    assert s1.shape == STATE
    assert s1.state_print == s2.state_print
    assert read({"status": 200, "url": "https://example.org", "content": "testo", "note": "troncato"}).error
    assert read({"status": 200, "url": "https://example.org", "data": [{"id": "1", "title": "A"}]}).shape == LIST
    assert read({"content": '{"results": [{"id": "1", "title": "A"}]}'}).shape == LIST


def test_items_without_id_or_url_keys_and_edge_cases():
    p1 = read({"results": [{"title": "ThinkPad T480", "price": 200, "note": "ok"}]})
    p2 = read({"results": [{"title": "ThinkPad T480", "price": 180, "note": "ok"}]})
    p3 = read({"results": [{"title": "ThinkPad T480", "price": 200, "note": "rotto"}]})
    assert p1.items[0].key == p2.items[0].key
    assert p1.items[0].key != p3.items[0].key

    geo = read({"features": [{"id": "f1", "geometry": {"type": "Point"}, "properties": {"title": "P", "val": 1}}]})
    assert geo.shape == LIST
    assert geo.items[0].key == ":f1"
    assert "geometry" not in geo.items[0].data

    dups = read({"items": [{"id": "1", "title": "A"}, {"id": "1", "title": "B"}, {"id": "2", "title": "C"}]})
    assert [i.key for i in dups.items] == [":1", ":2"]
    assert dups.items[0].title == "A"

    many = read({"items": [{"id": str(n), "title": f"T{n}"} for n in range(MAX_ITEMS + 20)]})
    assert len(many.items) == MAX_ITEMS

    assert read({"withheld": True}).error
    assert read({"error": "boom"}).error


@pytest.mark.parametrize("key,expected", [
    ("allerta:Lucc-01:2026-12-31:2", ("Lucc-01:2026-12-31", 2)),
    ("allerta:Lucc-01:2027-01-01:0", ("Lucc-01:2027-01-01", 0)),
    ("ingv:123", None),
    ("allerta:Lucc-01:x", None),
])
def test_alert_level(key, expected):
    assert alert_level(key) == expected
