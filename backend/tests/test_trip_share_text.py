"""Un viaggio in parole (docs/maps/TRIP_CARD_CONTRACT.md, 7): il messaggio, il link di Google Maps e l'evento del calendario. Senza
rete né Telegram; le route e gli strumenti sono in test_trip_share.py."""
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

import pytest

from app.calendar import db as calendar_db
from app.calendar.labels import create_label
from app.channels.base import Action
from app.core.config import settings
from app.trips import horizon, share

TRIP_ID = "0123456789abcdef"
OTHER_TRIP_ID = "fedcba9876543210"
PUBLIC_URL = "https://mappe.example.org"


def stop(name, **changes):
    data = {"name": name, "lon": 11.1234, "lat": 45.4321}
    data.update(changes)
    return horizon.TripStop(**data)


def trip(**changes):
    stops = [
        stop("Borgofinto", lat=45.4321, lon=11.1234, leave="2027-03-20T09:30+01:00"),
        stop("Valcerta", lat=45.6, lon=11.5, seconds=3900, meters=84000, arrive="2027-03-20T10:35+01:00"),
    ]
    data = {
        "id": TRIP_ID, "title": "Borgofinto → Valcerta", "seconds": 3900, "stopped_seconds": 0, "meters": 84000,
        "reordered": False, "late": False, "attribution": "", "mode": "car", "map_style": "", "stops": stops,
    }
    data.update(changes)
    return horizon.Trip(**data)


@pytest.fixture(autouse=True)
def rome_tz(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture(autouse=True)
def horizon_urls(monkeypatch):
    monkeypatch.setattr(settings, "horizon_public_url", PUBLIC_URL)
    monkeypatch.setattr(settings, "horizon_url", "")


@pytest.fixture
def cal_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "calendar.db")
    monkeypatch.setattr(calendar_db, "get_db_path", lambda: db_path)
    calendar_db.init_calendar_db(db_path)
    return db_path


def test_phone_message_formats_header_stops_and_total():
    stops = [
        stop("Borgofinto", lat=45.4321, lon=11.1234, leave="2027-03-20T09:30+01:00"),
        stop("Casale", lat=45.48, lon=11.25, minutes=20, arrive="2027-03-20T09:45+01:00", leave="2027-03-20T10:05+01:00"),
        stop("Area Finta", lat=45.52, lon=11.35, minutes=15, rest=True, hours="aperto 07–22",
             arrive="2027-03-20T10:15+01:00", leave="2027-03-20T10:30+01:00"),
        stop("Bivio Casale", lat=45.55, lon=11.4, arrive="2027-03-20T10:32+01:00", leave="2027-03-20T10:32+01:00"),
        stop("Valcerta", lat=45.6, lon=11.5, arrive="2027-03-20T10:35+01:00"),
    ]
    text, _ = share.phone_message(trip(stops=stops, stopped_seconds=2100))
    assert text == "\n".join([
        "Borgofinto → Valcerta",
        "Partenza sabato 20 marzo, 09:30 · arrivo 10:35",
        "84 km in auto, 1 h 5 min (1 h 40 min con le soste)",
        "",
        "• 09:30 Borgofinto (partenza)",
        "• 09:45–10:05 Casale (sosta di 20 min)",
        "• 10:15–10:30 Area Finta (pausa di 15 min, aperto 07–22)",
        "• 10:32 Bivio Casale",
        "• 10:35 Valcerta (arrivo)",
        "",
        "Tempi senza il traffico.",
    ])


def test_phone_message_crossing_midnight_shows_next_day():
    stops = [
        stop("Borgofinto", leave="2027-03-20T23:30+01:00"),
        stop("Area Finta", minutes=15, rest=True, arrive="2027-03-21T00:15+01:00", leave="2027-03-21T00:30+01:00"),
        stop("Valcerta", arrive="2027-03-21T01:15+01:00"),
    ]
    text, _ = share.phone_message(trip(stops=stops, seconds=5400, stopped_seconds=900))
    assert text == "\n".join([
        "Borgofinto → Valcerta",
        "Partenza sabato 20 marzo, 23:30 · arrivo domenica 21 marzo, 01:15",
        "84 km in auto, 1 h 30 min (1 h 45 min con le soste)",
        "",
        "• 23:30 Borgofinto (partenza)",
        "• domenica 21 marzo, 00:15–00:30 Area Finta (pausa di 15 min)",
        "• domenica 21 marzo, 01:15 Valcerta (arrivo)",
        "",
        "Tempi senza il traffico.",
    ])


def test_phone_message_without_times_omits_departure_line():
    stops = [
        stop("Borgofinto"),
        stop("Casale", minutes=20),
        stop("Valcerta"),
    ]
    text, _ = share.phone_message(trip(stops=stops, mode="bike", meters=9500, seconds=1800))
    assert text == "\n".join([
        "Borgofinto → Valcerta",
        "9,5 km in bici, 30 min",
        "",
        "• Borgofinto (partenza)",
        "• Casale (sosta di 20 min)",
        "• Valcerta (arrivo)",
        "",
        "Tempi senza il traffico.",
    ])


def test_phone_message_includes_all_warnings():
    stops = [
        stop("Borgofinto", leave="2027-03-20T09:30+01:00"),
        stop("Casale", unsure="ce n'è un altro con lo stesso nome", minutes=10,
             arrive="2027-03-20T09:50+01:00", leave="2027-03-20T10:00+01:00"),
        stop("Valcerta", arrive="2027-03-20T10:35+01:00"),
    ]
    text, _ = share.phone_message(trip(stops=stops, late=True, break_notes=["Non ho trovato dove fermarsi."]))
    assert text == "\n".join([
        "Borgofinto → Valcerta",
        "Partenza sabato 20 marzo, 09:30 · arrivo 10:35",
        "84 km in auto, 1 h 5 min",
        "",
        "• 09:30 Borgofinto (partenza)",
        "• 09:50–10:00 Casale (sosta di 10 min)",
        "• 10:35 Valcerta (arrivo)",
        "",
        "Tempi senza il traffico.",
        "Partendo a quell'ora arrivi dopo l'orario che hai chiesto.",
        "Controlla che sia il posto giusto: Casale (ce n'è un altro con lo stesso nome).",
        "Non ho trovato dove fermarsi.",
    ])


@pytest.mark.parametrize("mode,travelmode", [("car", "driving"), ("bike", "bicycling"), ("foot", "walking"), ("drone", None)])
def test_maps_link_query_and_no_place_names(mode, travelmode):
    stops = [
        stop("Borgofinto", lat=45.4321, lon=11.1234, leave="2027-03-20T09:30+01:00"),
        stop("Valcerta", lat=45.6, lon=11.5, arrive="2027-03-20T10:35+01:00"),
    ]
    link, left_out = share.maps_link(trip(stops=stops, mode=mode))
    parsed = urlparse(link)
    query = parse_qs(parsed.query)
    assert (parsed.scheme, parsed.netloc, parsed.path) == ("https", "www.google.com", "/maps/dir/")
    expected = {"api": ["1"], "origin": ["45.432100,11.123400"], "destination": ["45.600000,11.500000"]}
    if travelmode is not None:
        expected["travelmode"] = [travelmode]
    assert query == expected
    assert "waypoints" not in query
    assert "Borgofinto" not in link and "Valcerta" not in link
    assert left_out == []


def test_maps_link_keeps_nine_waypoints_in_order():
    middle = [stop(f"Casale {i}", lat=45.0 + i * 0.01, lon=11.0 + i * 0.01) for i in range(9)]
    stops = [stop("Borgofinto", lat=44.9, lon=10.9), *middle, stop("Valcerta", lat=45.9, lon=11.9)]
    link, left_out = share.maps_link(trip(stops=stops))
    query = parse_qs(urlparse(link).query)
    assert query["waypoints"] == ["|".join(f"{s.lat:.6f},{s.lon:.6f}" for s in middle)]
    assert left_out == []


def test_maps_link_drops_rest_stops_first_then_last_stops():
    middle = [stop(f"Casale {i}", lat=45.0 + i * 0.01, lon=11.0 + i * 0.01) for i in range(11)]
    middle[2] = stop("Area Finta", lat=45.02, lon=11.02, rest=True)
    stops = [stop("Borgofinto", lat=44.9, lon=10.9), *middle, stop("Valcerta", lat=45.9, lon=11.9)]
    link, left_out = share.maps_link(trip(stops=stops))
    query = parse_qs(urlparse(link).query)
    expected_kept = [s for i, s in enumerate(middle) if i not in (2, 10)]
    assert query["waypoints"] == ["|".join(f"{s.lat:.6f},{s.lon:.6f}" for s in expected_kept)]
    assert left_out == ["Area Finta", "Casale 10"]
    text, _ = share.phone_message(trip(stops=stops))
    assert "In Google Maps non ci stanno più di 9 tappe: restano fuori Area Finta, Casale 10." in text.splitlines()


@pytest.mark.parametrize("count,warns", [(3, False), (4, True)])
def test_phone_message_browser_waypoints_warning(count, warns):
    middle = [stop(f"Casale {i}", lat=45.0 + i * 0.01, lon=11.0 + i * 0.01) for i in range(count)]
    stops = [stop("Borgofinto", lat=44.9, lon=10.9), *middle, stop("Valcerta", lat=45.9, lon=11.9)]
    text, _ = share.phone_message(trip(stops=stops))
    warning = "Google Maps va aperto nell'app: nel browser del telefono tiene solo 3 tappe."
    assert (warning in text.splitlines()) is warns


def test_phone_message_actions_include_maps_and_trip_page():
    t = trip()
    link, _ = share.maps_link(t)
    _, actions = share.phone_message(t)
    assert actions == [
        Action("link", "Apri in Google Maps", url=link),
        Action("link", "Apri il viaggio", url=f"{PUBLIC_URL}/t/{TRIP_ID}"),
    ]


@pytest.mark.parametrize("public_url,horizon_url", [("", ""), ("   ", "   "), ("file:///etc/hosts", ""), ("non è un url", "ftp://x")])
def test_phone_message_omits_trip_button_without_http_url(monkeypatch, public_url, horizon_url):
    monkeypatch.setattr(settings, "horizon_public_url", public_url)
    monkeypatch.setattr(settings, "horizon_url", horizon_url)
    t = trip()
    link, _ = share.maps_link(t)
    _, actions = share.phone_message(t)
    assert actions == [Action("link", "Apri in Google Maps", url=link)]


def test_phone_message_falls_back_to_horizon_url(monkeypatch):
    monkeypatch.setattr(settings, "horizon_public_url", "")
    monkeypatch.setattr(settings, "horizon_url", "https://interno.example.org/")
    _, actions = share.phone_message(trip())
    assert actions[1] == Action("link", "Apri il viaggio", url=f"https://interno.example.org/t/{TRIP_ID}")


def test_event_contains_title_location_description_and_naive_local_times():
    stops = [
        stop("Borgofinto", leave="2027-03-20T09:30+01:00"),
        stop("Casale", minutes=10, unsure="ce n'è un altro", arrive="2027-03-20T09:50+01:00", leave="2027-03-20T10:00+01:00"),
        stop("Valcerta", arrive="2027-03-20T10:35+01:00"),
    ]
    event = share._event(trip(stops=stops, late=True))
    assert event == {
        "summary": "Borgofinto → Valcerta",
        "location": "Valcerta",
        "dtstart": "2027-03-20T09:30:00",
        "dtend": "2027-03-20T10:35:00",
        "all_day": False,
        "status": "confirmed",
        "description": "\n".join([
            "• 09:30 Borgofinto (partenza)",
            "• 09:50–10:00 Casale (sosta di 10 min)",
            "• 10:35 Valcerta (arrivo)",
            "",
            "84 km in auto, 1 h 5 min.",
            "Tempi senza il traffico.",
            "Partendo a quell'ora arrivi dopo l'orario che hai chiesto.",
            "Controlla che sia il posto giusto: Casale (ce n'è un altro).",
            "",
            f"{PUBLIC_URL}/t/{TRIP_ID}",
        ]),
    }


@pytest.mark.parametrize("leave,arrive,dtstart,dtend", [
    ("2027-03-28T01:00+01:00", "2027-03-28T04:00+02:00", "2027-03-28T01:00:00", "2027-03-28T04:00:00"),
    ("2027-10-31T02:50+02:00", "2027-10-31T02:20+01:00", "2027-10-31T02:50:00", "2027-10-31T03:20:00"),
    ("2027-07-01T10:00+01:00", "2027-07-01T11:30+01:00", "2027-07-01T11:00:00", "2027-07-01T12:30:00"),
], ids=["spring-forward", "fall-back", "other-timezone"])
def test_event_handles_dst_and_timezone_conversion(leave, arrive, dtstart, dtend):
    stops = [stop("Borgofinto", leave=leave), stop("Valcerta", arrive=arrive)]
    event = share._event(trip(stops=stops))
    assert (event["dtstart"], event["dtend"]) == (dtstart, dtend)


@pytest.mark.parametrize("leave,arrive", [(None, "2027-03-20T10:35+01:00"), ("2027-03-20T09:30+01:00", None), (None, None)])
def test_to_calendar_without_departure_or_arrival_leaves_calendar_empty(cal_db, leave, arrive):
    stops = [stop("Borgofinto", leave=leave), stop("Valcerta", arrive=arrive)]
    with pytest.raises(share.NoDeparture):
        share.to_calendar(trip(stops=stops))
    assert calendar_db.list_events() == []


def test_event_with_invalid_timestamp_raises_unavailable():
    stops = [stop("Borgofinto", leave="non-una-data"), stop("Valcerta", arrive="2027-03-20T10:35+01:00")]
    with pytest.raises(horizon.Unavailable):
        share._event(trip(stops=stops))


def test_to_calendar_creates_then_updates_and_preserves_user_fields(cal_db):
    first = share.to_calendar(trip())
    assert first == {"status": "created", "uid": share.event_uid(TRIP_ID), "start": "2027-03-20T09:30:00"}

    label = create_label("Viaggi", color="blue", db_path=cal_db)
    second_cal = calendar_db.create_calendar({"name": "Spostamenti", "color": "#16a34a"})
    calendar_db.update_event(first["uid"], label_id=label["id"], reminder_minutes=30, calendar_id=second_cal["id"])

    updated_stops = [
        stop("Borgofinto", leave="2027-03-21T08:00+01:00"),
        stop("Casale", arrive="2027-03-21T09:15+01:00"),
    ]
    second = share.to_calendar(trip(title="Borgofinto → Casale", stops=updated_stops))
    assert second == {"status": "updated", "uid": first["uid"], "start": "2027-03-21T08:00:00"}

    events = calendar_db.list_events()
    assert len(events) == 1
    saved = events[0]
    assert saved["summary"] == "Borgofinto → Casale"
    assert saved["dtstart"] == "2027-03-21T08:00:00"
    assert saved["dtend"] == "2027-03-21T09:15:00"
    assert saved["label_id"] == label["id"]
    assert saved["reminder_minutes"] == 30
    assert saved["calendar_id"] == second_cal["id"]


def test_to_calendar_separates_trips_and_recreates_after_delete(cal_db):
    first = share.to_calendar(trip(id=TRIP_ID))
    other = share.to_calendar(trip(id=OTHER_TRIP_ID))
    assert first["uid"] != other["uid"]
    assert len(calendar_db.list_events()) == 2

    calendar_db.delete_event(first["uid"])
    recreated = share.to_calendar(trip(id=TRIP_ID))
    assert recreated["status"] == "created"
    assert recreated["uid"] == first["uid"]
    assert len(calendar_db.list_events()) == 2


def test_to_calendar_concurrent_calls_create_single_event(cal_db):
    t = trip()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: share.to_calendar(t), range(8)))
    assert [r["status"] for r in results].count("created") == 1
    assert [r["status"] for r in results].count("updated") == 7
    assert {r["uid"] for r in results} == {share.event_uid(TRIP_ID)}
    assert len(calendar_db.list_events()) == 1


def test_event_uid_is_stable_distinct_and_hides_trip_id():
    uid = share.event_uid(TRIP_ID)
    assert uid == share.event_uid(TRIP_ID)
    assert uid != share.event_uid(OTHER_TRIP_ID)
    assert TRIP_ID not in uid


def test_long_and_multiline_names_are_shortened_to_one_line():
    long_name = "Borgofinto " + "a" * 120
    multiline_name = "Casale\ndi\nValcerta"
    stops = [stop(long_name, leave="2027-03-20T09:30+01:00"), stop(multiline_name, arrive="2027-03-20T10:35+01:00")]
    text, _ = share.phone_message(trip(title=long_name, stops=stops))
    lines = text.splitlines()
    expected_long = ("Borgofinto " + "a" * 120)[:99].rstrip() + "…"
    assert len(expected_long) == 100
    assert lines[0] == expected_long
    assert f"• 09:30 {expected_long} (partenza)" in lines
    assert "• 10:35 Casale di Valcerta (arrivo)" in lines
