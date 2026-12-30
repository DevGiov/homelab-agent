"""Le ore che legge il modello sono locali con lo scarto scritto, e la ricerca nelle conversazioni non trova il messaggio a
cui sta rispondendo. Fuso inventato per i test: Europe/Rome."""
import time
from datetime import datetime
from unittest.mock import patch

import pytest
from imap_server import FakeImap, add_mailbox, drop_mailboxes, message

from app.agent import agent_prompts
from app.agent.nodes import retrieve_memory
from app.agent.stream_session import StreamSession, current_session_var
from app.calendar import sync as calendar_sync
from app.core.local_time import local_date, local_iso, localized
from app.evals.suites import memory_sandbox
from app.memory import facts, hybrid_search, thread_store
from app.registry import calendar_tool, notes_tool
from app.registry.automations_tool import AutomationRegistry
from app.registry.base import current_thread_var
from app.registry.email_tool import EmailRegistry
from app.registry.memory import MemoryRegistry
from app.registry.projects_tool import ProjectsRegistry


@pytest.fixture(autouse=True)
def rome(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def sandbox():
    with memory_sandbox():
        yield


def _sql(sql, *params):
    conn = thread_store._get_conn()
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def test_a_saved_instant_is_shown_local_with_its_offset():
    # Come lo scrive SQLite (UTC senza fuso), ISO con il fuso, e l'estratto al minuto della ricerca
    assert local_iso("2026-12-28 17:39:05") == "2026-12-28T18:39+01:00"
    assert local_iso("2026-07-01T10:00:00+00:00") == "2026-07-01T12:00+02:00"
    assert local_iso("2026-12-28 17:39") == "2026-12-28T18:39+01:00"
    assert local_iso("2026-12-28") == "2026-12-28" and local_iso("ieri") == "ieri" and local_iso(None) is None
    assert local_date("2026-12-28 23:30:00") == "2026-12-29" and local_date(None) == ""
    assert localized({"a": [{"created_at": "2026-12-28 17:39:00", "text": "2026-12-28 17:39:00"}]}) == {
        "a": [{"created_at": "2026-12-28T18:39+01:00", "text": "2026-12-28 17:39:00"}]}


def test_the_time_of_the_turn_carries_the_same_offset():
    assert agent_prompts.current_time(datetime(2026, 12, 28, 18, 39)) == "Monday 28 December 2026, 18:39 (UTC+01:00)"


def test_the_message_of_the_turn_is_not_found_and_the_others_are_in_local_time(sandbox):
    thread_store.save_user_message("t1", "Il certificato di Orione scade presto", user_msg_id="old")
    thread_store.save_user_message("t2", "Orione va riavviato", user_msg_id="other")
    thread_store.save_user_message("t1", "Cosa ti avevo detto di Orione?", user_msg_id="now")
    _sql("UPDATE thread_messages SET created_at = '2026-12-28 17:39:00'")
    session = current_session_var.set(StreamSession("t1", task="Cosa ti avevo detto di Orione?"))
    token = current_thread_var.set("t1")
    try:
        found = MemoryRegistry().execute_tool("search_conversations", {"query": "Orione"})["results"]
    finally:
        current_thread_var.reset(token)
        current_session_var.reset(session)
    assert sorted(r["message_id"] for r in found) == ["old", "other"]
    assert {r["date"] for r in found} == {"2026-12-28T18:39+01:00"}
    # Fuori da un turno non si esclude niente
    assert len(MemoryRegistry().execute_tool("search_conversations", {"query": "Orione"})["results"]) == 3


def test_a_background_task_does_not_find_the_message_that_asked_for_it(sandbox):
    from app.tasks import manager
    from app.tasks import store as task_store

    thread_store.save_user_message("t1", "Cerca tutto su Orione", user_msg_id="asked")
    thread_store.save_user_message("t1", "Intanto: Orione è spento?", user_msg_id="later")
    task = {"task_id": "tsk_x", "thread_id": "t1", "request": "Cerca tutto su Orione"}
    token = current_thread_var.set(f"{manager.KEY_PREFIX}tsk_x")
    try:
        with patch.object(task_store, "get", return_value=task):
            found = MemoryRegistry().execute_tool("search_conversations", {"query": "Orione"})["results"]
    finally:
        current_thread_var.reset(token)
    assert [r["message_id"] for r in found] == ["later"]


def test_facts_and_episodes_are_dated_in_local_time(sandbox):
    facts.add_fact("Il NAS fa i backup di notte.", created_at="2026-12-28 23:30:00")
    result = MemoryRegistry().execute_tool("recall_memory", {"query": "Il NAS fa i backup di notte."})["results"]
    assert result[0]["created_at"] == "2026-12-29T00:30+01:00"
    fact = {"content": "x", "created_at": "2026-12-28 23:30:00"}
    assert "- [2026-12-29] x" in retrieve_memory._facts_block("h", [fact])
    episode = {"content": "e", "created_at": "2026-12-28T23:30:00+00:00", "sensitivity": "internal"}
    policy = retrieve_memory.get_mode_policy("act").memory
    with patch("app.memory.episodes.similar_episodes", return_value=[episode]):
        assert "- [2026-12-29] e" in retrieve_memory._past_executions("fai", policy)[0]


def test_the_consolidation_reads_local_dates():
    from app.agent import memory_consolidation

    lines = memory_consolidation._numbered([{"role": "user", "content": "ciao", "created_at": "2026-12-28 23:30:00"}])
    assert lines == "[1] 2026-12-29 User: ciao"


def test_the_notes_are_dated_in_local_time():
    note = {"id": "n1", "text": "t", "created_at": "2026-12-28T23:30:00+00:00", "label": "internal", "untrusted": False}
    with patch.object(notes_tool.store, "search", return_value=([note], 1)), \
            patch.object(notes_tool.service, "visible", return_value=True):
        assert notes_tool.NotesRegistry().execute_tool("note_list", {})["notes"][0]["date"] == "2026-12-29"


def test_project_times_are_local():
    listing = {"projects": [{"slug": "a", "updated_at": "2026-12-01T10:00:00+00:00"}], "available": True, "reason": None}
    with patch("app.projects.service.list_projects", return_value=listing):
        listed = ProjectsRegistry().execute_tool("project_list", {})
    assert listed["projects"][0]["updated_at"] == "2026-12-01T11:00+01:00"


def test_calendar_results_are_local():
    event = {"uid": "u", "summary": "s", "dtstart": "2026-12-28T17:00:00Z", "dtend": "2026-12-28T19:00:00",
             "created_at": "2026-12-28T17:00:00+00:00"}
    shown = calendar_tool.compact_event(event)
    assert (shown["start"], shown["end"]) == ("2026-12-28T18:00:00", "2026-12-28T19:00:00")
    with patch("app.calendar.db.get_event", return_value=event):
        got = calendar_tool.CalendarRegistry().execute_tool("calendar_get_event", {"event_id": "u"})["event"]
    assert (got["dtstart"], got["created_at"]) == ("2026-12-28T18:00:00", "2026-12-28T18:00+01:00")


def test_the_calendars_are_local_too():
    calendar = {"id": "c", "name": "n", "created_at": "2026-12-28T17:00:00+00:00"}
    with patch("app.calendar.db.list_calendars", return_value=[calendar]):
        listed = calendar_tool.CalendarRegistry().execute_tool("calendar_list_calendars", {})
    assert listed["calendars"][0]["created_at"] == "2026-12-28T18:00+01:00"


def test_a_feed_in_utc_or_in_another_zone_is_saved_in_local_time():
    ics = "\n".join(["BEGIN:VCALENDAR", "BEGIN:VEVENT", "SUMMARY:a", "DTSTART:20261228T170000Z",
                     "DTEND;TZID=America/New_York:20261228T120000", "END:VEVENT", "BEGIN:VEVENT", "SUMMARY:b",
                     "DTSTART:20261228T170000", "DTEND;VALUE=DATE:20261229", "END:VEVENT", "END:VCALENDAR"])
    first, second = calendar_sync.parse_ical_text(ics)
    assert (first["dtstart"], first["dtend"]) == ("2026-12-28T18:00:00", "2026-12-28T18:00:00")
    assert (second["dtstart"], second["dtend"]) == ("2026-12-28T17:00:00", "2026-12-29")


def test_the_date_of_an_email_is_local():
    server = FakeImap()
    drop_mailboxes()
    try:
        add_mailbox("email_a", server)
        server.add(1, message("una", date="Mon, 28 Dec 2026 17:39:00 +0000"))
        listed = EmailRegistry().execute_tool("email_fetch_unread", {})["emails"][0]
        read = EmailRegistry().execute_tool("email_read", {"id": "1"})
    finally:
        drop_mailboxes()
        server.close()
    assert listed["date"] == read["date"] == "2026-12-28T18:39+01:00"


def test_search_messages_alone_keeps_utc_for_its_other_callers(sandbox):
    thread_store.save_user_message("t1", "Orione", user_msg_id="u1")
    _sql("UPDATE thread_messages SET created_at = '2026-12-28 17:39:00'")
    assert hybrid_search.search_messages("Orione")[0]["date"] == "2026-12-28 17:39"


def test_automation_times_are_local():
    stamped = {"items": [{"id": "a", "last_run_at": "2026-12-28T17:00:00+00:00"}]}
    registry = AutomationRegistry()
    for tool, method in (("list_automations", "_list_automations"), ("get_automation_details", "_get_details")):
        with patch.object(registry, method, return_value=stamped):
            shown = registry.execute_tool(tool, {"automation_id": "a"})
        assert shown["items"][0]["last_run_at"] == "2026-12-28T18:00+01:00"


@pytest.mark.parametrize("hour, minute, night", [(0, 0, True), (3, 46, True), (4, 59, True), (5, 0, False), (23, 59, False)])
def test_only_at_night_the_time_says_which_day_tomorrow_is(hour, minute, night):
    told = agent_prompts.current_time(datetime(2026, 12, 25, hour, minute))
    assert told.startswith("Friday 25 December 2026, ")
    assert ("«domani»" in told and "about to begin, Friday 25 December 2026" in told) is night
    # Senza «domani» nella richiesta la nota non deve finire nella risposta («Riferimento temporale: oggi è…»)
    assert ("this note does not apply" in told) is night
    assert len(told.splitlines()) == (2 if night else 1)
