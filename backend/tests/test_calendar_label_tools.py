"""W20: l'agente gestisce le etichette del calendario (elenco, creazione, modifica, eliminazione, assegnazione a molti
eventi) e `calendar_list_events` restituisce eventi compatti, a pagine.

Il registry è quello vero su un database temporaneo. Le classificazioni di sicurezza e gli inversi sono provati qui; il
ritorno indietro di un task con questi tool è in test_task_revert."""
import json
from datetime import datetime, timedelta

import pytest

from app.agent import tool_catalog
from app.automations.db.schema import init_automations_db
from app.calendar import db as calendar_db
from app.calendar import labels as calendar_labels
from app.core.config import settings
from app.registry.calendar_tool import (
    DESCRIPTION_MAX,
    LABEL_EVENTS_MAX,
    LIST_CHAR_BUDGET,
    LIST_LIMIT_DEFAULT,
    LIST_LIMIT_MAX,
    CalendarRegistry,
)
from app.security import approvals, auto_review, policy

NEW_TOOLS = ("calendar_list_labels", "calendar_create_label", "calendar_update_label", "calendar_delete_label",
             "calendar_label_events")


@pytest.fixture
def cal(monkeypatch, tmp_path):
    db_path = str(tmp_path / "calendar.db")
    calendar_db.init_calendar_db(db_path)
    monkeypatch.setattr(calendar_db, "get_db_path", lambda: db_path)
    return CalendarRegistry()


def run(cal, tool, args=None):
    return cal.execute_tool(tool, args or {})


def event(cal, summary, day=20, **extra):
    res = run(cal, "calendar_create_event", {"summary": summary, "start_time": f"2026-12-{day:02d}T10:00:00", **extra})
    assert res["status"] == "created", res
    return res["uid"]


def label_of(uid):
    ev = calendar_db.get_event(uid)
    return (ev["label"] or {}).get("name")


# --- Tool: elenco, creazione, modifica, eliminazione --------------------------------------------------

def test_the_new_tools_are_exposed_with_short_schemas(cal):
    tools = {t["name"]: t for t in cal.get_tools()}
    for name in NEW_TOOLS:
        assert name in tools and len(tools[name]["description"]) < 220
    assert tools["calendar_label_events"]["parameters"]["required"] == ["label", "event_ids"]
    assert tools["calendar_create_label"]["parameters"]["required"] == ["name"]
    assert "calendar_restore_label" not in tools
    assert "calendar_restore_label" in {t["name"] for t in cal.internal_tools()}


def test_list_labels_gives_name_color_key_and_count_and_the_palette(cal):
    assert run(cal, "calendar_list_labels") == {"status": "success", "count": 0, "labels": [], "palette": calendar_labels.palette_keys()}
    run(cal, "calendar_create_label", {"name": "Maschera", "color": "viola"})
    run(cal, "calendar_create_label", {"name": "Assenze", "color": "red"})
    a, b = event(cal, "A"), event(cal, "B")
    run(cal, "calendar_label_events", {"label": "assenze", "event_ids": [a, b]})
    res = run(cal, "calendar_list_labels")
    assert res["labels"] == [{"name": "Assenze", "color": "red", "events": 2}, {"name": "Maschera", "color": "purple", "events": 0}]
    assert res["count"] == 2 and "blue" in res["palette"] and len(res["palette"]) == 10


def test_create_label_accepts_key_italian_name_hex_and_defaults_to_blue(cal):
    for name, color, expected in [("Uno", "green", "green"), ("Due", "Arancione", "orange"), ("Tre", "#EAB308", "yellow"),
                                  ("Quattro", None, "blue")]:
        res = run(cal, "calendar_create_label", {"name": name, **({"color": color} if color else {})})
        assert res["status"] == "created" and res["label"] == {"name": name, "color": expected, "events": 0}
    assert calendar_labels.find_label_by_name("due")["color"] == "#f97316"


def test_create_label_errors_list_the_palette_and_say_the_name_is_taken(cal):
    bad = run(cal, "calendar_create_label", {"name": "X", "color": "fucsia"})
    assert bad["status"] == "error" and "'fucsia'" in bad["error"]
    assert all(key in bad["error"] for key in calendar_labels.palette_keys()) and "Rosso" in bad["error"]
    assert calendar_labels.list_labels() == []

    run(cal, "calendar_create_label", {"name": "Giorgia", "color": "pink"})
    taken = run(cal, "calendar_create_label", {"name": " GIORGIA ", "color": "blue"})
    assert taken["status"] == "error" and "Esiste già" in taken["error"] and "'Giorgia'" in taken["error"]
    assert len(calendar_labels.list_labels()) == 1
    assert "obbligatorio" in run(cal, "calendar_create_label", {"name": "  "})["error"]
    assert "massimo" in run(cal, "calendar_create_label", {"name": "x" * 41})["error"]


def test_update_label_renames_and_recolors_by_name_ignoring_case(cal):
    run(cal, "calendar_create_label", {"name": "Extra", "color": "gray"})
    uid = event(cal, "A")
    run(cal, "calendar_label_events", {"label": "Extra", "event_ids": [uid]})

    res = run(cal, "calendar_update_label", {"label": "extra", "name": "Extra lavoro", "color": "Verde"})
    assert res["status"] == "updated" and res["label"] == {"name": "Extra lavoro", "color": "green", "events": 1}
    assert calendar_db.get_event(uid)["display_color"] == "#16a34a"
    # Solo il colore, e solo il nome
    assert run(cal, "calendar_update_label", {"label": "EXTRA LAVORO", "color": "red"})["label"]["name"] == "Extra lavoro"
    assert run(cal, "calendar_update_label", {"label": "Extra lavoro", "name": "Extra"})["label"]["color"] == "red"


def test_update_label_errors(cal):
    run(cal, "calendar_create_label", {"name": "Uno"})
    run(cal, "calendar_create_label", {"name": "Due"})
    unknown = run(cal, "calendar_update_label", {"label": "Tre", "name": "x"})
    assert unknown["status"] == "error" and "'Tre'" in unknown["error"] and "'Uno'" in unknown["error"] and "'Due'" in unknown["error"]
    assert "almeno" in run(cal, "calendar_update_label", {"label": "Uno"})["error"]
    assert "obbligatorio" in run(cal, "calendar_update_label", {"name": "x"})["error"]
    assert "non nella tavolozza" in run(cal, "calendar_update_label", {"label": "Uno", "color": "nero"})["error"]
    assert "Esiste già" in run(cal, "calendar_update_label", {"label": "Uno", "name": "due"})["error"]
    assert [lab["name"] for lab in calendar_labels.list_labels()] == ["Due", "Uno"]


def test_delete_label_clears_its_events_and_says_how_many(cal):
    run(cal, "calendar_create_label", {"name": "Giorgia"})
    a, b = event(cal, "A"), event(cal, "B")
    run(cal, "calendar_label_events", {"label": "Giorgia", "event_ids": [a, b]})
    res = run(cal, "calendar_delete_label", {"label": "giorgia"})
    assert (res["status"], res["label"], res["events_cleared"]) == ("deleted", "Giorgia", 2)
    assert label_of(a) is None and label_of(b) is None and calendar_labels.list_labels() == []
    assert run(cal, "calendar_delete_label", {"label": "Giorgia"})["status"] == "error"
    assert "obbligatorio" in run(cal, "calendar_delete_label", {})["error"]


# --- calendar_label_events --------------------------------------------------------------------------

def test_label_events_sets_changes_and_removes_the_label_on_many_events(cal):
    run(cal, "calendar_create_label", {"name": "Assenze"})
    run(cal, "calendar_create_label", {"name": "Maschera"})
    uids = [event(cal, f"E{i}", day=1 + i) for i in range(5)]
    res = run(cal, "calendar_label_events", {"label": "assenze", "event_ids": uids})
    assert (res["status"], res["label"], res["changed"], res["unchanged"]) == ("success", "Assenze", 5, 0)
    assert {label_of(u) for u in uids} == {"Assenze"}
    # Quelli che l'hanno già non contano come cambiati; un'altra etichetta sostituisce la precedente
    res = run(cal, "calendar_label_events", {"label": "Assenze", "event_ids": uids[:2]})
    assert (res["changed"], res["unchanged"]) == (0, 2)
    assert run(cal, "calendar_label_events", {"label": "Maschera", "event_ids": uids[:2]})["changed"] == 2
    assert [label_of(u) for u in uids] == ["Maschera", "Maschera", "Assenze", "Assenze", "Assenze"]
    # "" la toglie
    res = run(cal, "calendar_label_events", {"label": "", "event_ids": uids})
    assert (res["changed"], res["unchanged"], res["label"]) == (5, 0, "")
    assert {label_of(u) for u in uids} == {None}
    assert run(cal, "calendar_label_events", {"label": "", "event_ids": uids})["changed"] == 0


def test_label_events_keeps_the_other_fields_and_reports_unknown_ids(cal):
    run(cal, "calendar_create_label", {"name": "Extra"})
    uid = event(cal, "Prova", location="Sala", description="note")
    res = run(cal, "calendar_label_events", {"label": "Extra", "event_ids": [uid, "ev_nessuno", "ev_altro", uid]})
    assert (res["status"], res["changed"], res["unknown"], res["unknown_ids"]) == ("success", 1, 2, ["ev_nessuno", "ev_altro"])
    ev = calendar_db.get_event(uid)
    assert (ev["summary"], ev["location"], ev["description"], ev["label"]["name"]) == ("Prova", "Sala", "note", "Extra")
    # Gli uid possono arrivare anche come testo
    other = event(cal, "Altro", day=21)
    assert run(cal, "calendar_label_events", {"label": "Extra", "event_ids": f"{other}, ev_nessuno"})["changed"] == 1


def test_label_events_errors_change_nothing(cal):
    run(cal, "calendar_create_label", {"name": "Extra"})
    uid = event(cal, "A")
    unknown = run(cal, "calendar_label_events", {"label": "Nope", "event_ids": [uid]})
    assert unknown["status"] == "error" and "'Nope'" in unknown["error"] and "'Extra'" in unknown["error"]
    assert label_of(uid) is None
    assert "Nessuno degli eventi" in run(cal, "calendar_label_events", {"label": "Extra", "event_ids": ["x1", "x2"]})["error"]
    assert "event_ids" in run(cal, "calendar_label_events", {"label": "Extra"})["error"]
    assert "event_ids" in run(cal, "calendar_label_events", {"label": "Extra", "event_ids": []})["error"]
    # Senza `label` non si toglie nulla per sbaglio
    run(cal, "calendar_label_events", {"label": "Extra", "event_ids": [uid]})
    assert "label" in run(cal, "calendar_label_events", {"event_ids": [uid]})["error"]
    assert label_of(uid) == "Extra"
    too_many = run(cal, "calendar_label_events", {"label": "Extra", "event_ids": [f"ev_{i}" for i in range(LABEL_EVENTS_MAX + 1)]})
    assert too_many["status"] == "error" and str(LABEL_EVENTS_MAX) in too_many["error"]


def test_label_events_handles_the_cap_in_one_call(cal):
    run(cal, "calendar_create_label", {"name": "Extra"})
    uids = [event(cal, f"E{i}", day=1 + i % 28) for i in range(LABEL_EVENTS_MAX)]
    res = run(cal, "calendar_label_events", {"label": "Extra", "event_ids": uids})
    assert res["changed"] == LABEL_EVENTS_MAX
    assert run(cal, "calendar_list_labels")["labels"][0]["events"] == LABEL_EVENTS_MAX


# --- calendar_list_events compatto -------------------------------------------------------------------

def test_list_events_is_compact_and_leaves_out_empty_fields(cal):
    run(cal, "calendar_create_label", {"name": "Teatro", "color": "blue"})
    plain = event(cal, "Semplice")
    full = event(cal, "Completo", day=21, location="Sala", description="x" * 300, label="Teatro", all_day=True)
    cancelled = calendar_db.get_event(event(cal, "Annullato", day=22))
    calendar_db.save_event({**cancelled, "status": "cancelled", "rrule": "FREQ=WEEKLY"})

    res = run(cal, "calendar_list_events", {"start_date": "2026-12-01", "end_date": "2026-12-31"})
    assert (res["status"], res["total"], res["returned"]) == ("success", 3, 3)
    assert "truncated" not in res and "hint" not in res and "count" not in res
    by_summary = {e["summary"]: e for e in res["events"]}

    assert by_summary["Semplice"] == {"uid": plain, "summary": "Semplice", "start": "2026-12-20T10:00:00",
                                      "end": "2026-12-20T11:00:00", "all_day": False, "calendar": by_summary["Semplice"]["calendar"]}
    c = by_summary["Completo"]
    assert (c["uid"], c["all_day"], c["location"], c["label"]) == (full, True, "Sala", "Teatro")
    assert len(c["description"]) == DESCRIPTION_MAX and c["description"].endswith("…")
    a = by_summary["Annullato"]
    assert (a["status"], a["recurring"]) == ("cancelled", True)
    allowed = {"uid", "summary", "start", "end", "all_day", "location", "label", "calendar", "status", "recurring", "description"}
    for e in res["events"]:
        assert set(e) <= allowed
        assert not {"display_color", "calendar_color", "id", "label_id", "calendar_id", "remote_href", "source_type", "color"} & set(e)


def seed(cal, count, start=datetime(2026, 12, 1, 8, 0), step=timedelta(hours=1), long_text=True):
    """`count` eventi realistici, uno ogni `step` (le descrizioni lunghe sono quelle delle email)."""
    run(cal, "calendar_create_label", {"name": "Lavoro teatro", "color": "orange"})
    for i in range(count):
        when = start + step * i
        calendar_db.save_event({
            "summary": f"Recita {i}", "dtstart": when.isoformat(), "dtend": (when + timedelta(hours=2)).isoformat(),
            "location": "Teatro comunale, via Roma 1", "category": "meeting", "importance": "normal",
            "description": f"Turno {i}. Portare il costume e arrivare 30 minuti prima. " * (6 if long_text else 1),
            "label_id": calendar_labels.find_label_by_name("Lavoro teatro")["id"] if i % 2 else None,
            "source_type": "sync", "source_id": "https://calendar.example.org/feeds/abc123/basic.ics",
            "remote_href": f"https://calendar.example.org/feeds/abc123/ev{i}.ics", "remote_etag": f'"etag-{i}"',
        })


def test_list_events_limit_offset_and_truncated(cal):
    seed(cal, 30)
    args = {"start_date": "2026-12-01", "end_date": "2026-12-31"}
    first = run(cal, "calendar_list_events", {**args, "limit": 12})
    assert (first["total"], first["returned"], first["truncated"]) == (30, 12, True)
    assert "offset=12" in first["hint"] and "18" in first["hint"] and "start_date" in first["hint"]
    second = run(cal, "calendar_list_events", {**args, "limit": 12, "offset": 12})
    assert (second["returned"], second["offset"], second["truncated"]) == (12, 12, True) and "offset=24" in second["hint"]
    last = run(cal, "calendar_list_events", {**args, "limit": 12, "offset": 24})
    assert (last["returned"], last["total"]) == (6, 30) and "truncated" not in last and "hint" not in last
    pages = [e["uid"] for r in (first, second, last) for e in r["events"]]
    assert len(set(pages)) == 30 and [e["summary"] for e in first["events"]][0] == "Recita 0"
    # Un offset oltre la fine: nessun evento, il totale resta
    beyond = run(cal, "calendar_list_events", {**args, "offset": 99})
    assert (beyond["total"], beyond["returned"], beyond["events"]) == (30, 0, [])


def test_list_events_default_and_max_limit(cal, monkeypatch):
    monkeypatch.setattr("app.registry.calendar_tool.LIST_CHAR_BUDGET", 10**9)  # qui conta solo `limit`
    seed(cal, LIST_LIMIT_MAX + 40, long_text=False)
    args = {"start_date": "2026-12-01", "end_date": "2027-01-31"}
    default = run(cal, "calendar_list_events", args)
    assert (default["returned"], default["total"], default["truncated"]) == (LIST_LIMIT_DEFAULT, LIST_LIMIT_MAX + 40, True)
    over = run(cal, "calendar_list_events", {**args, "limit": 5000})
    assert (over["returned"], over["truncated"]) == (LIST_LIMIT_MAX, True)
    assert run(cal, "calendar_list_events", {**args, "limit": 0})["returned"] == LIST_LIMIT_DEFAULT
    assert run(cal, "calendar_list_events", {**args, "limit": "abc"})["status"] == "error"
    tools = {t["name"]: t for t in cal.get_tools()}
    assert "offset" in tools["calendar_list_events"]["parameters"]["properties"]


def test_list_events_stops_before_the_size_the_agent_loop_would_cut(cal):
    """Con descrizioni lunghe 200 eventi non entrerebbero nei 40.000 caratteri del turno: la lista si ferma prima, dice
    `truncated` e dove riprendere, invece di farsi tagliare a metà."""
    seed(cal, 250)
    args = {"start_date": "2026-12-01", "end_date": "2027-01-31"}
    res = run(cal, "calendar_list_events", args)
    size = len(json.dumps(res, ensure_ascii=False, default=str))
    assert res["total"] == 250 and 0 < res["returned"] < LIST_LIMIT_DEFAULT and res["truncated"] is True
    assert size < LIST_CHAR_BUDGET + 1000 and size < settings.truncation_limit
    assert f"offset={res['returned']}" in res["hint"]
    # Riprendendo da lì si leggono gli altri, senza buchi né doppioni
    uids = [e["uid"] for e in res["events"]]
    while res.get("truncated"):
        res = run(cal, "calendar_list_events", {**args, "offset": len(uids)})
        uids += [e["uid"] for e in res["events"]]
    assert len(uids) == 250 and len(set(uids)) == 250


def test_the_total_follows_the_filters(cal):
    seed(cal, 10)
    res = run(cal, "calendar_list_events", {"start_date": "2026-12-01", "end_date": "2026-12-31", "query": "Recita 3", "limit": 1})
    assert (res["total"], res["returned"]) == (1, 1) and "truncated" not in res


def test_the_compact_list_is_several_times_smaller(cal, capsys):
    """Tre mesi di eventi con descrizioni lunghe e campi di sincronizzazione: prima il tool restituiva la riga intera."""
    seed(cal, 60, start=datetime(2026, 10, 1, 8, 0), step=timedelta(hours=36))
    res = run(cal, "calendar_list_events", {"start_date": "2026-10-01", "end_date": "2026-12-31"})
    after = len(json.dumps(res, ensure_ascii=False, default=str))
    old_style = {"status": "success", "range": res["range"], "count": 60,
                 "events": calendar_db.list_events(start_dt="2026-10-01T00:00:00", end_dt="2026-12-31T23:59:59", limit=100)}
    before = len(json.dumps(old_style, ensure_ascii=False, default=str))
    with capsys.disabled():
        print(f"\n[W20] calendar_list_events, 60 eventi in tre mesi: prima {before} caratteri, dopo {after} "
              f"({before / after:.1f} volte meno)")
    assert res["returned"] == 60 and "truncated" not in res
    assert after * 3 < before


def test_the_rest_api_still_returns_the_full_event(cal):
    from fastapi.testclient import TestClient

    from app.api.main import api
    seed(cal, 2)
    headers = {"X-API-Key": settings.api_secret_key} if settings.api_secret_key else {}
    res = TestClient(api).get("/v1/calendar/events", params={"start_date": "2026-12-01", "end_date": "2026-12-31"}, headers=headers)
    assert res.status_code == 200
    events = res.json()["events"] if isinstance(res.json(), dict) else res.json()
    assert {"display_color", "calendar_color", "label_id", "remote_href", "calendar_id"} <= set(events[0])


# --- Classificazione di sicurezza ----------------------------------------------------------------------

@pytest.mark.parametrize("tool,expected", [
    ("calendar_list_labels", None),
    ("calendar_create_label", "light_write"), ("calendar_update_label", "light_write"), ("calendar_label_events", "light_write"),
    ("calendar_delete_label", "destructive"),
])
def test_auto_mode_class_of_each_new_tool(tool, expected):
    if expected is None:
        assert policy.is_view_tool(tool) and policy.TOOL_CATEGORIES[tool] == "calendar.read"
    else:
        assert auto_review.classify(tool, {}, auto_review.TOOL) == expected
    # Lo stesso delle controparti dell'evento
    assert policy.TOOL_CATEGORIES[tool] == {
        "calendar_list_labels": "calendar.read", "calendar_create_label": "calendar.write", "calendar_update_label": "calendar.write",
        "calendar_label_events": "calendar.write", "calendar_delete_label": "calendar.destructive"}[tool]


def test_the_new_write_tools_are_classified_like_the_event_tools():
    assert auto_review.tool_class("calendar_create_label") == auto_review.tool_class("calendar_update_event") == "light_write"
    assert auto_review.tool_class("calendar_label_events") == "light_write"
    assert auto_review.tool_class("calendar_delete_label") == auto_review.tool_class("calendar_delete_event") == "destructive"
    # Un'etichetta con lo stesso nome di un altro server MCP non eredita la classe
    assert auto_review.tool_class("altroserver__calendar_delete_label") != "light_write"


def test_the_restore_tool_is_internal_with_a_flow_and_no_class():
    from app.security import flows
    assert flows._TOOL_FLOWS["calendar_restore_label"].result == flows.Label.PRIVATE
    for tool in NEW_TOOLS:
        assert flows._TOOL_FLOWS[tool].result == flows.Label.PRIVATE and not flows._TOOL_FLOWS[tool].untrusted


@pytest.fixture
def approvals_db(tmp_path, monkeypatch):
    approvals._APPROVALS.clear()
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    init_automations_db()


def test_normal_mode_asks_only_for_the_delete_like_the_event_tools(approvals_db):
    for tool, args in [("calendar_list_labels", {}), ("calendar_create_label", {"name": "X"}),
                       ("calendar_update_label", {"label": "X", "name": "Y"}),
                       ("calendar_label_events", {"label": "X", "event_ids": ["a"]}),
                       ("calendar_update_event", {"event_id": "a", "label": "X"})]:
        assert policy.enforce_guardrails(tool, args, thread_id="t", mode="act", security_mode="normal") is None, tool
    for tool, args in [("calendar_delete_label", {"label": "X"}), ("calendar_delete_event", {"event_id": "a"})]:
        res = policy.enforce_guardrails(tool, args, thread_id="t", mode="act", security_mode="normal")
        assert res and res.get("approval_required"), tool
    meta = policy.get_tool_metadata("calendar_delete_label")
    assert meta["requires_approval"] and meta["category"] == "calendar.destructive" and meta["reversible"]
    assert policy.get_tool_metadata("calendar_label_events")["reversible"]
    assert not policy.get_tool_metadata("calendar_list_labels")["reversible"]


# --- Inversi ---------------------------------------------------------------------------------------

def roundtrip(cal, tool, args):
    """Esegue il tool con lo stato di prima letto come fa il registry, e poi le sue inverse; restituisce (risultato, inverse)."""
    before = tool_catalog.snapshot(tool, args)
    result = run(cal, tool, args)
    assert not result.get("error"), result
    inverse = tool_catalog.inverse_calls(tool, args, result, before)
    for call in inverse:
        res = cal.execute_tool(call["tool"], call["args"])
        assert not res.get("error"), (call, res)
    return result, inverse


def snapshot_labels():
    return {lab["name"]: (lab["color"], lab["event_count"]) for lab in calendar_labels.list_labels()}


def test_every_new_write_tool_declares_a_reversal():
    for tool in ("calendar_create_label", "calendar_update_label", "calendar_delete_label", "calendar_label_events"):
        assert tool_catalog.get_rollback_info(tool) == {"reversible": True}, tool
        assert tool_catalog.is_modifying(tool)
    assert not tool_catalog.is_modifying("calendar_list_labels")
    assert tool_catalog.get_rollback_info("calendar_list_labels") == {"reversible": False}


def test_undo_create_label_deletes_it(cal):
    _, inverse = roundtrip(cal, "calendar_create_label", {"name": "Maschera", "color": "rosa"})
    assert inverse == [{"tool": "calendar_delete_label", "args": {"label": "Maschera"}}]
    assert calendar_labels.list_labels() == []


def test_undo_update_label_restores_name_and_color(cal):
    run(cal, "calendar_create_label", {"name": "Extra", "color": "gray"})
    uid = event(cal, "A")
    run(cal, "calendar_label_events", {"label": "Extra", "event_ids": [uid]})
    _, inverse = roundtrip(cal, "calendar_update_label", {"label": "extra", "name": "Extra lavoro", "color": "red"})
    assert inverse == [{"tool": "calendar_update_label", "args": {"label": "Extra lavoro", "name": "Extra", "color": "gray"}}]
    assert snapshot_labels() == {"Extra": ("#6b7280", 1)} and label_of(uid) == "Extra"


def test_undo_label_events_restores_each_previous_label_and_none(cal):
    run(cal, "calendar_create_label", {"name": "Assenze"})
    run(cal, "calendar_create_label", {"name": "Maschera"})
    run(cal, "calendar_create_label", {"name": "Extra"})
    a, b, c, d = (event(cal, n, day=1 + i) for i, n in enumerate("ABCD"))
    run(cal, "calendar_label_events", {"label": "Assenze", "event_ids": [a, b]})
    run(cal, "calendar_label_events", {"label": "Maschera", "event_ids": [c]})
    # d senza etichetta, c con un'altra, b con quella che si mette (non cambia), a con una diversa
    result, inverse = roundtrip(cal, "calendar_label_events", {"label": "Assenze", "event_ids": [a, b, c, d, "ev_nessuno"]})
    assert result["changed"] == 2 and result["unchanged"] == 2 and result["unknown"] == 1
    assert {(call["args"]["label"], tuple(call["args"]["event_ids"])) for call in inverse} == {("Maschera", (c,)), ("", (d,))}
    assert [label_of(u) for u in (a, b, c, d)] == ["Assenze", "Assenze", "Maschera", None]


def test_undo_label_events_that_cleared_the_label(cal):
    run(cal, "calendar_create_label", {"name": "Assenze"})
    run(cal, "calendar_create_label", {"name": "Maschera"})
    a, b, c = event(cal, "A"), event(cal, "B", day=21), event(cal, "C", day=22)
    run(cal, "calendar_label_events", {"label": "Assenze", "event_ids": [a]})
    run(cal, "calendar_label_events", {"label": "Maschera", "event_ids": [b]})
    roundtrip(cal, "calendar_label_events", {"label": "", "event_ids": [a, b, c]})
    assert [label_of(u) for u in (a, b, c)] == ["Assenze", "Maschera", None]


def test_a_label_events_that_changed_nothing_has_nothing_to_undo(cal):
    run(cal, "calendar_create_label", {"name": "Assenze"})
    uid = event(cal, "A")
    run(cal, "calendar_label_events", {"label": "Assenze", "event_ids": [uid]})
    args = {"label": "Assenze", "event_ids": [uid]}
    before = tool_catalog.snapshot("calendar_label_events", args)
    result = run(cal, "calendar_label_events", args)
    assert tool_catalog.inverse_calls("calendar_label_events", args, result, before) == []


def test_undo_delete_label_recreates_it_and_gives_it_back_to_its_events(cal):
    run(cal, "calendar_create_label", {"name": "Giorgia", "color": "pink"})
    run(cal, "calendar_create_label", {"name": "Altra", "color": "teal"})
    a, b, c = event(cal, "A"), event(cal, "B", day=21), event(cal, "C", day=22)
    run(cal, "calendar_label_events", {"label": "Giorgia", "event_ids": [a, b]})
    run(cal, "calendar_label_events", {"label": "Altra", "event_ids": [c]})
    state = snapshot_labels()
    _, inverse = roundtrip(cal, "calendar_delete_label", {"label": "giorgia"})
    assert len(inverse) == 1 and inverse[0]["tool"] == tool_catalog.CALENDAR_RESTORE_LABEL
    assert sorted(inverse[0]["args"]["event_ids"]) == sorted([a, b])
    assert snapshot_labels() == state
    assert [label_of(u) for u in (a, b, c)] == ["Giorgia", "Giorgia", "Altra"]
    assert calendar_db.get_event(a)["display_color"] == "#ec4899"


def test_undo_delete_label_reuses_a_label_recreated_in_the_meantime(cal):
    run(cal, "calendar_create_label", {"name": "Giorgia", "color": "pink"})
    uid = event(cal, "A")
    run(cal, "calendar_label_events", {"label": "Giorgia", "event_ids": [uid]})
    args = {"label": "Giorgia"}
    before = tool_catalog.snapshot("calendar_delete_label", args)
    result = run(cal, "calendar_delete_label", args)
    run(cal, "calendar_create_label", {"name": "giorgia", "color": "blue"})
    [call] = tool_catalog.inverse_calls("calendar_delete_label", args, result, before)
    assert cal.execute_tool(call["tool"], call["args"])["events"] == 1
    assert len(calendar_labels.list_labels()) == 1 and label_of(uid) == "giorgia"


def test_the_inverses_cannot_be_computed_without_the_state_of_before(cal):
    for tool, args, result in [("calendar_update_label", {"label": "X", "name": "Y"}, {"label": {"name": "Y"}}),
                               ("calendar_delete_label", {"label": "X"}, {}), ("calendar_label_events", {"label": "X", "event_ids": ["a"]}, {"changed": 1})]:
        with pytest.raises(ValueError):
            tool_catalog.inverse_calls(tool, args, result, None)


def test_undoing_calendar_update_event_label_change_still_works(cal):
    run(cal, "calendar_create_label", {"name": "Palestra"})
    uid = event(cal, "Turno")
    args = {"event_id": uid, "label": "Palestra"}
    before = tool_catalog.snapshot("calendar_update_event", args)
    result = run(cal, "calendar_update_event", args)
    [call] = tool_catalog.inverse_calls("calendar_update_event", args, result, before)
    assert call["args"]["label"] == "" and call["args"]["event_id"] == uid
    run(cal, call["tool"], call["args"])
    assert label_of(uid) is None
