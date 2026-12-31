from datetime import datetime, timezone

import pytest

from app.automations.watches import items
from app.automations.watches.items import (
    EMPTY,
    LIST,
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


def _alert(level, zone="Lucc-01", day="2026-12-31"):
    return {"id": f"allerta:{zone}:{day}:{level}", "level": level, "text": f"Zona {zone}: livello {level}"}


def test_the_alerts_of_horizon():
    found = read({"alerts": [_alert(2), _alert(0, day="2027-01-01")], "bulletin": "b", "notes": [], "source": "Protezione civile"})
    [item] = found.items
    assert (found.shape, item.key, item.source, item.data["level"]) == (LIST, "allerta:Lucc-01:2026-12-31:2", "Protezione civile", 2)
    for calm in ({"alerts": []}, {"alerts": [_alert(0)], "notes": ["Per domani non è ancora uscito."]}):
        assert (read(calm).shape, read(calm).error) == (EMPTY, "")
    assert "non è ancora uscito" in read({"alerts": [_alert(0)], "notes": ["Per domani non è ancora uscito."]}).detail


def test_a_stale_bulletin_and_a_missing_level_are_not_no_alert():
    assert read({"alerts": [], "stale": True, "notes": ["non vale più"]}).error == "non vale più"
    assert read({"alerts": [_alert(3)], "stale": True}).error
    assert "non è stato trasmesso" in read({"alerts": [_alert(None), _alert(0)]}).error
    mixed = read({"alerts": [_alert(None), _alert(2, "B")]})
    assert [i.key for i in mixed.items] == ["allerta:B:2026-12-31:2"] and "non è stato trasmesso" in mixed.detail


def test_the_earthquakes_of_horizon():
    quake = {"id": "ingv:123", "magnitude": 3.4, "text": "2026-12-31 10:00 · Lucca · profondità 8 km"}
    one = read({"search": "ultime 24 ore", "earthquakes": [quake], "found": 1, "notes": ["a"],
                "source": "INGV, ISIDe (DOI 10.1/x) (https://terremoti.example/), CC BY 4.0"})
    assert one.items[0].source == "INGV, ISIDe (DOI 10.1/x)"
    two = read({"search": "altro", "earthquakes": [quake], "found": 9, "notes": ["b"], "source": "INGV"})
    [item] = one.items
    assert (item.key, item.fingerprint) == (two.items[0].key, two.items[0].fingerprint) and item.key == "ingv:123"
    assert number_of(item.data, "magnitude") == 3.4 and item.at == datetime(2026, 12, 31, 10, tzinfo=timezone.utc)
    assert item.title.startswith("2026-12-31 10:00")
    assert (read({"earthquakes": [], "notes": ["Nessuno"]}).shape, read({"earthquakes": []}).error) == (EMPTY, "")


def test_a_small_decimal_is_a_number_and_a_house_measure_has_no_thousands():
    assert [parse_number(t) for t in ("0.345", "0,125", "-0.125", "1.299", "21.375")] == [0.345, 0.125, -0.125, None, None]
    assert [number_of({"state": t}, "state", measure=True) for t in ("21.375 °C", "0.345", "231.125", "1.299 kWh", "spento")] == [
        21.375, 0.345, 231.125, 1.299, None]


def test_dates_do_not_make_a_new_thing():
    def key(**more):
        return read({"items": [{"name": "A", "note": "x", **more}]}).items[0]

    same = [key(), key(updated_at="1"), key(last_seen="2"), key(published="2027-01-01"), key(price=3)]
    assert len({i.key for i in same}) == 1 and len({i.fingerprint for i in same[:3]}) == 1
    assert key(note="y").key != key().key and key(depart_at="2027-01-01").key != key().key


def test_every_item_is_kept_and_too_many_are_an_error():
    def rows(count):
        return {"items": [{"id": n, "name": "x"} for n in range(count)]}

    assert len(read(rows(150)).items) == 150
    assert "troppe voci" in read(rows(items.MAX_ITEMS + 1)).error


def test_the_model_reads_title_and_numbers_first():
    text = read({"results": [{"id": "1", "description": "x " * 3000, "price": 100, "title": "TITOLO"}],
                 "total_per_source": {"a": 1}}).items[0].text
    assert text.startswith("title: TITOLO\nid: 1\nprice: 100\n") and "…" in text and len(text) <= items.ITEM_CHARS


def test_the_last_marker_of_a_web_search_counts():
    def search(text):
        return read({"query": "q", "result": text})

    real = '<!-- SOURCES:[{"title": "t", "url": "https://a.example.org/"}] -->'
    assert search(f"pagina con <!-- SOURCES:[] --> dentro\n\n{real}").items[0].url == "https://a.example.org/"
    assert search("testo <!-- SOURCES:[ rotto").error and search(real.replace("}]", "")).error


def test_who_answered_and_who_did_not():
    found = read({"results": [{"source": "vinted", "id": 1}], "total_per_source": {"vinted": 1, "ebay": 0},
                  "errors_per_source": {"subito": {"state": "error", "detail": "tempo scaduto"}}})
    assert (found.answered, found.silent) == (("vinted", "ebay"), {"subito": "tempo scaduto"})
    both = read({"results": [{"source": "vinted", "id": 1}], "total_per_source": {"vinted": 1, "subito": 0},
                 "errors_per_source": {"subito": {"detail": "a metà"}}})
    assert both.answered == ("vinted",), "chi ha dato un errore non ha risposto"
    nobody = read({"errors_per_source": {"subito": {"detail": "x"}}})
    assert nobody.error and nobody.silent == {"subito": "x"} and not nobody.answered


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Canale</title><lastBuildDate>Mon, 11 Jan 2027 10:00:00 GMT</lastBuildDate>
<item><title><![CDATA[Uno & <b>due</b>]]></title><link>https://example.org/1</link><guid isPermaLink="false">g1</guid>
<pubDate>Sun, 10 Jan 2027 08:00:00 +0100</pubDate><description>&lt;p&gt;Testo&lt;/p&gt;</description></item>
<item><title>Senza guid</title><link>https://example.org/2</link></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><title>F</title><updated>2027-01-11T10:00:00Z</updated>
<entry><id>tag:1</id><title type="html">Voce</title><link rel="self" href="https://example.org/api"/>
<link href='https://example.org/v?a=1&amp;b=2'/><published>2027-01-09T10:00:00Z</published></entry></feed>"""


def test_a_feed_is_a_list_of_its_entries():
    def feed(text):
        return read({"status": 200, "url": "https://example.org/feed", "content": text})

    first, second = feed(RSS).items
    assert (first.key, first.title, first.url, first.data["summary"]) == ("g1", "Uno & due", "https://example.org/1", "Testo")
    assert first.at == datetime(2027, 1, 10, 7, tzinfo=timezone.utc) and second.key == "url:https://example.org/2"
    [entry] = feed(ATOM).items
    assert (entry.key, entry.url, entry.at) == ("tag:1", "https://example.org/v?a=1&b=2", datetime(2027, 1, 9, 10, tzinfo=timezone.utc))
    assert feed("<rss><channel></channel></rss>").shape == EMPTY
    assert feed("una pagina che parla di <item> e <rss>").shape == STATE


def test_a_currency_is_known_by_code_or_sign():
    assert [items.currency_code(c) for c in ("eur", "€", "euro", "$", "GBP", "", None, "boh?")] == [
        "EUR", "EUR", "EUR", "USD", "GBP", "", "", ""]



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
    assert geo.items[0].key == "f1"
    assert "geometry" not in geo.items[0].data

    dups = read({"items": [{"id": "1", "title": "A"}, {"id": "1", "title": "B"}, {"id": "2", "title": "C"}]})
    assert [i.key for i in dups.items] == ["1", "2"]
    assert dups.items[0].title == "A"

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
