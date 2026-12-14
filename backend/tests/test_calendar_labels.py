"""Etichette degli eventi del calendario: API, colore mostrato, migrazione dello schema e uso da parte dell'agente."""

import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import api
from app.calendar import db as calendar_db
from app.calendar import labels as calendar_labels
from app.core.config import settings
from app.registry.calendar_tool import CalendarRegistry


class LabelTestCase(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_labels.db")
        calendar_db.init_calendar_db(self.db_path)
        self.orig_db_path = calendar_db.get_db_path
        calendar_db.get_db_path = lambda: self.db_path

    def tearDown(self):
        calendar_db.get_db_path = self.orig_db_path
        shutil.rmtree(self.test_dir, ignore_errors=True)


class TestLabelApi(LabelTestCase):
    def setUp(self):
        super().setUp()
        self.client = TestClient(api)
        self.headers = {"X-API-Key": settings.api_secret_key} if settings.api_secret_key else {}

    def _create(self, name, color="#f97316"):
        return self.client.post("/v1/calendar/labels", json={"name": name, "color": color}, headers=self.headers)

    def _event(self, summary="Turno", **extra):
        res = self.client.post(
            "/v1/calendar/events",
            json={"summary": summary, "dtstart": "2026-12-20T20:00:00", "duration": "2h", **extra},
            headers=self.headers,
        )
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["event"]

    def test_crud(self):
        res = self._create("Lavoro teatro")
        self.assertEqual(res.status_code, 201)
        label = res.json()
        self.assertEqual((label["name"], label["color"]), ("Lavoro teatro", "#f97316"))

        listed = self.client.get("/v1/calendar/labels", headers=self.headers).json()
        self.assertEqual([lab["name"] for lab in listed["labels"]], ["Lavoro teatro"])
        self.assertEqual(len(listed["palette"]), 10)

        res = self.client.put(f"/v1/calendar/labels/{label['id']}", json={"name": "Teatro", "color": "blue"}, headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual((res.json()["name"], res.json()["color"]), ("Teatro", "#3b82f6"))

        res = self.client.delete(f"/v1/calendar/labels/{label['id']}", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.get("/v1/calendar/labels", headers=self.headers).json()["labels"], [])
        self.assertEqual(self.client.delete(f"/v1/calendar/labels/{label['id']}", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.put("/v1/calendar/labels/nope", json={"name": "x"}, headers=self.headers).status_code, 404)

    def test_name_is_unique_ignoring_case_and_bounded(self):
        self.assertEqual(self._create("Lavoro").status_code, 201)
        self.assertEqual(self._create("  LAVORO ").status_code, 422)
        self.assertEqual(self._create("lavoro", "#3b82f6").status_code, 422)
        other = self._create("Palestra").json()
        # Rinominare in un nome già usato è rifiutato; mantenere il proprio (anche cambiando le maiuscole) no
        self.assertEqual(self.client.put(f"/v1/calendar/labels/{other['id']}", json={"name": "lavoro"}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.put(f"/v1/calendar/labels/{other['id']}", json={"name": "PALESTRA"}, headers=self.headers).status_code, 200)
        self.assertEqual(self._create("").status_code, 422)
        self.assertEqual(self._create("   ").status_code, 422)
        self.assertEqual(self._create("x" * 41).status_code, 422)
        self.assertEqual(self._create("x" * 40).status_code, 201)

    def test_color_must_be_in_the_palette(self):
        self.assertEqual(self._create("Strano", "#123456").status_code, 422)
        self.assertEqual(self._create("Strano", "rosso").status_code, 201)  # per nome italiano
        self.assertEqual(self._create("Maiuscolo", "#3B82F6").status_code, 201)
        self.assertEqual(self.client.get("/v1/calendar/labels", headers=self.headers).json()["labels"][0]["color"].startswith("#"), True)

    def test_delete_clears_the_label_from_its_events(self):
        label = self._create("Lavoro teatro").json()
        other = self._create("Altro", "#16a34a").json()
        ev = self._event(label_id=label["id"])
        keep = self._event("Cena", label_id=other["id"])
        self.assertEqual(ev["label"]["name"], "Lavoro teatro")

        self.client.delete(f"/v1/calendar/labels/{label['id']}", headers=self.headers)
        got = self.client.get(f"/v1/calendar/events/{ev['id']}", headers=self.headers).json()
        self.assertIsNone(got["label"])
        self.assertIsNone(got["label_id"])
        self.assertEqual(got["display_color"], got["calendar_color"])  # l'evento resta, col colore del calendario
        self.assertEqual(self.client.get(f"/v1/calendar/events/{keep['id']}", headers=self.headers).json()["label"]["name"], "Altro")
        # Anche nella colonna: la lettura scarterebbe comunque un id morto, ma non deve restare scritto
        conn = sqlite3.connect(self.db_path)
        try:
            stored = dict(conn.execute("SELECT uid, label_id FROM calendar_events;").fetchall())
        finally:
            conn.close()
        self.assertIsNone(stored[ev["id"]])
        self.assertEqual(stored[keep["id"]], other["id"])

    def test_event_label_set_change_and_clear(self):
        a = self._create("A", "#dc2626").json()
        b = self._create("B", "#16a34a").json()
        ev = self._event()
        self.assertIsNone(ev["label"])

        put = lambda body: self.client.put(f"/v1/calendar/events/{ev['id']}", json=body, headers=self.headers)  # noqa: E731
        self.assertEqual(put({"label_id": a["id"]}).json()["event"]["label"], {"id": a["id"], "name": "A", "color": "#dc2626"})
        # Un altro campo non tocca l'etichetta
        self.assertEqual(put({"location": "Teatro"}).json()["event"]["label"]["id"], a["id"])
        self.assertEqual(put({"label_id": b["id"]}).json()["event"]["label"]["id"], b["id"])
        # null esplicito la toglie
        cleared = put({"label_id": None}).json()["event"]
        self.assertIsNone(cleared["label"])
        self.assertEqual(put({"label_id": "lbl_missing"}).status_code, 404)
        self.assertEqual(self.client.post("/v1/calendar/events", json={"summary": "X", "dtstart": "2026-12-21T10:00:00", "label_id": "lbl_missing"}, headers=self.headers).status_code, 404)

    def test_events_can_be_filtered_by_label_and_list_counts_them(self):
        a = self._create("A").json()
        self._event("Uno", label_id=a["id"])
        self._event("Due")
        res = self.client.get("/v1/calendar/events", params={"label_id": a["id"]}, headers=self.headers).json()
        self.assertEqual([e["summary"] for e in res], ["Uno"])
        self.assertEqual(self.client.get("/v1/calendar/labels", headers=self.headers).json()["labels"][0]["event_count"], 1)


class TestDisplayColor(LabelTestCase):
    def test_label_color_wins_then_calendar_color(self):
        cal = calendar_db.create_calendar({"name": "Lavoro", "color": "#10b981"}, db_path=self.db_path)
        label = calendar_labels.create_label("Turno", "#a855f7", db_path=self.db_path)
        plain = calendar_db.save_event({"summary": "Senza", "dtstart": "2026-12-20T09:00:00", "calendar_id": cal["id"]}, db_path=self.db_path)
        tagged = calendar_db.save_event(
            {"summary": "Con", "dtstart": "2026-12-20T10:00:00", "calendar_id": cal["id"], "label_id": label["id"]}, db_path=self.db_path
        )
        self.assertIsNone(plain["label"])
        self.assertEqual(plain["display_color"], "#10b981")
        self.assertEqual(tagged["label"], {"id": label["id"], "name": "Turno", "color": "#a855f7"})
        self.assertEqual(tagged["display_color"], "#a855f7")
        self.assertEqual(tagged["calendar_color"], "#10b981")

        # Lo stesso nelle liste e nei conflitti
        by_summary = {e["summary"]: e for e in calendar_db.list_events(db_path=self.db_path)}
        self.assertEqual(by_summary["Con"]["display_color"], "#a855f7")
        self.assertEqual(by_summary["Senza"]["display_color"], "#10b981")
        conflicts = calendar_db.check_conflict("2026-12-20T10:00:00", "2026-12-20T10:30:00", db_path=self.db_path)
        self.assertEqual(conflicts[0]["display_color"], "#a855f7")

        # Cambiare il colore dell'etichetta cambia quello degli eventi, senza toccarli
        calendar_labels.update_label(label["id"], color="#dc2626", db_path=self.db_path)
        self.assertEqual(calendar_db.get_event(tagged["uid"], db_path=self.db_path)["display_color"], "#dc2626")

    def test_an_unknown_label_id_is_dropped_on_save(self):
        ev = calendar_db.save_event({"summary": "X", "dtstart": "2026-12-20T09:00:00", "label_id": "lbl_ghost"}, db_path=self.db_path)
        self.assertIsNone(ev["label"])
        self.assertIsNone(ev["label_id"])

    def test_a_resync_keeps_the_label(self):
        label = calendar_labels.create_label("Turno", db_path=self.db_path)
        ev = calendar_db.save_event({"summary": "Feed", "dtstart": "2026-12-20T09:00:00", "label_id": label["id"]}, db_path=self.db_path)
        # Il sync aggiorna i campi del feed, che non conoscono l'etichetta
        merged = {**calendar_db.get_event(ev["uid"], db_path=self.db_path), "summary": "Feed (rinominato)", "category": "sync"}
        merged.pop("label_id")
        merged.pop("label")
        again = calendar_db.save_event(merged, db_path=self.db_path)
        self.assertEqual(again["label"]["id"], label["id"])


class TestSchemaMigration(unittest.TestCase):
    def test_a_database_created_before_labels_gets_the_column(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "old.db")
            calendar_db.init_calendar_db(path)
            conn = sqlite3.connect(path)
            conn.execute("DROP INDEX idx_cal_events_label;")
            conn.execute("ALTER TABLE calendar_events DROP COLUMN label_id;")
            conn.execute("DROP TABLE calendar_labels;")
            conn.execute(
                "INSERT INTO calendar_events (uid, calendar_id, summary, dtstart, dtend, created_at, updated_at) "
                "VALUES ('old', 'cal_default_personal', 'Vecchio', '2026-12-01T10:00:00', '2026-12-01T11:00:00', 'x', 'x');"
            )
            conn.commit()
            conn.close()

            calendar_db.init_calendar_db(path)
            ev = calendar_db.get_event("old", db_path=path)
            self.assertEqual(ev["summary"], "Vecchio")
            self.assertIsNone(ev["label"])
            label = calendar_labels.create_label("Nuova", db_path=path)
            self.assertEqual(calendar_db.save_event({**ev, "label_id": label["id"]}, db_path=path)["label"]["name"], "Nuova")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestPalette(unittest.TestCase):
    def test_palette_has_ten_distinct_named_colors_mapped_to_google(self):
        self.assertEqual(len(calendar_labels.PALETTE), 10)
        for field in ("key", "name", "color", "google_color_id"):
            self.assertEqual(len({e[field] for e in calendar_labels.PALETTE}), 10, field)
        for entry in calendar_labels.PALETTE:
            self.assertRegex(entry["color"], r"^#[0-9a-f]{6}$")
            self.assertIn(entry["google_color_id"], range(1, 12))

    def test_frontend_palette_is_the_same(self):
        source = Path(__file__).resolve().parents[2] / "frontend" / "src" / "utils" / "calendarLabels.ts"
        if not source.exists():
            self.skipTest("frontend non presente")
        text = source.read_text()
        triples = re.findall(r"key: '([a-z]+)', name: '([^']+)', color: '(#[0-9a-f]{6})'", text)
        self.assertEqual(triples, [(e["key"], e["name"], e["color"]) for e in calendar_labels.PALETTE])


class TestLabelTool(LabelTestCase):
    def setUp(self):
        super().setUp()
        self.registry = CalendarRegistry()
        calendar_labels.create_label("Lavoro teatro", "#f97316", db_path=self.db_path)
        calendar_labels.create_label("Palestra", "#16a34a", db_path=self.db_path)

    def run_tool(self, name, args):
        return self.registry.execute_tool(name, args)

    def test_list_calendars_includes_labels(self):
        res = self.run_tool("calendar_list_calendars", {})
        self.assertEqual({lab["name"]: lab["color"] for lab in res["labels"]}, {"Lavoro teatro": "#f97316", "Palestra": "#16a34a"})

    def test_create_event_with_label_by_name_ignoring_case(self):
        res = self.run_tool("calendar_create_event", {"summary": "Turno", "start_time": "2026-12-20T20:00:00", "label": "lavoro TEATRO"})
        self.assertEqual(res["status"], "created")
        self.assertEqual(res["event"]["label"]["name"], "Lavoro teatro")
        self.assertEqual(res["event"]["display_color"], "#f97316")

    def test_unknown_label_is_an_error_that_lists_the_existing_ones_and_creates_nothing(self):
        res = self.run_tool("calendar_create_event", {"summary": "Turno", "start_time": "2026-12-20T20:00:00", "label": "Cinema"})
        self.assertEqual(res["status"], "error")
        self.assertIn("'Cinema'", res["error"])
        self.assertIn("'Lavoro teatro'", res["error"])
        self.assertIn("'Palestra'", res["error"])
        self.assertEqual(calendar_db.list_events(db_path=self.db_path), [])

    def test_batch_reports_the_bad_label_per_item(self):
        res = self.run_tool("calendar_create_event", {"events": [
            {"summary": "A", "start_time": "2026-12-20T10:00:00", "label": "Palestra"},
            {"summary": "B", "start_time": "2026-12-20T12:00:00", "label": "Nope"},
        ]})
        self.assertEqual(res["created_count"], 1)
        self.assertEqual([r["status"] for r in res["results"]], ["created", "error"])

    def test_update_sets_changes_and_clears_the_label(self):
        uid = self.run_tool("calendar_create_event", {"summary": "Turno", "start_time": "2026-12-20T20:00:00"})["uid"]
        res = self.run_tool("calendar_update_event", {"event_id": uid, "label": "Palestra"})
        self.assertEqual(res["status"], "updated")
        self.assertEqual(res["label"], "Palestra")
        self.assertEqual(calendar_db.get_event(uid, db_path=self.db_path)["display_color"], "#16a34a")

        # Un altro campo lascia l'etichetta
        self.run_tool("calendar_update_event", {"event_id": uid, "location": "Sala"})
        self.assertEqual(calendar_db.get_event(uid, db_path=self.db_path)["label"]["name"], "Palestra")

        bad = self.run_tool("calendar_update_event", {"event_id": uid, "label": "Nope"})
        self.assertEqual(bad["status"], "error")
        self.assertEqual(calendar_db.get_event(uid, db_path=self.db_path)["label"]["name"], "Palestra")

        self.run_tool("calendar_update_event", {"event_id": uid, "label": ""})
        self.assertIsNone(calendar_db.get_event(uid, db_path=self.db_path)["label"])

    def test_no_labels_at_all_says_so(self):
        for lab in calendar_labels.list_labels(self.db_path):
            calendar_labels.delete_label(lab["id"], self.db_path)
        res = self.run_tool("calendar_create_event", {"summary": "T", "start_time": "2026-12-20T20:00:00", "label": "Qualsiasi"})
        self.assertIn("Non esiste alcuna etichetta", res["error"])

    def test_tool_schemas_stay_short_and_have_the_label_param(self):
        tools = {t["name"]: t for t in self.registry.get_tools()}
        for name in ("calendar_create_event", "calendar_update_event"):
            self.assertIn("label", tools[name]["parameters"]["properties"])
            self.assertLess(len(tools[name]["parameters"]["properties"]["label"]["description"]), 160)


if __name__ == "__main__":
    unittest.main()
