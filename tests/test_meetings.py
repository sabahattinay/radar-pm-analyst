"""Meeting notes from calendar events, checklist lines sent to Tasks, project on packages."""
import unittest
from unittest import mock

from tests import helpers

from preflight import config, notes, store, tasks
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"
EV = {"cal_id": "c1", "uid": "abc@x", "start": "2026-12-01T07:00:00Z"}


class MeetingNoteTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        config.update(lambda c: c.update(calendars=[{"id": "c1", "name": "Work", "color": "blue", "hidden": False}],
                                         boards=[{"id": 11, "name": "DEMO", "project": "DEMO"}]))
        with store.connect() as con:
            con.execute('INSERT INTO cal_events (cal_id, uid, qs, qe, start, "end", all_day, title, organizer, description) '
                        "VALUES (?,?,?,?,?,?,0,?,?,?)",
                        ("c1", "abc@x", "2026-12-01T07:00:00Z", "2026-12-01T08:00:00Z", "2026-12-01T07:00:00Z",
                         "2026-12-01T08:00:00Z", "CRM sync", "John Smith",
                         "Gündem: DEMO-7160 ve APP-245 durumu, ABC-1 değil <script>x</script>\nJoin Microsoft Teams Meeting"))
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def post(self, path, data):
        return self.c.post(path, json=data, headers=self.h, base_url=BASE)

    def test_note_page_made_once_in_meetings(self):
        r = self.post("/api/meetings/note", EV).get_json()
        self.assertTrue(r["created"])
        page = notes.get_page(r["page_id"])
        self.assertEqual(page["notebook"], "Meetings")
        self.assertEqual(page["section"], "December 2026")
        self.assertTrue(page["title"].startswith("CRM sync · 01.12.2026"))
        self.assertIn("DEMO-7160, APP-245", page["html"])
        self.assertNotIn("ABC-1", page["html"])      # only followed projects' keys
        self.assertNotIn("script", page["html"])     # the description itself is not copied
        self.assertIn("Organizer:", page["html"])
        self.assertIn('data-checked="0"', page["html"])
        again = self.post("/api/meetings/note", EV).get_json()
        self.assertEqual((again["page_id"], again["created"]), (r["page_id"], False))
        # a second meeting goes to the same notebook and month
        with store.connect() as con:
            con.execute('INSERT INTO cal_events (cal_id, uid, qs, qe, start, "end", all_day, title) VALUES (?,?,?,?,?,?,0,?)',
                        ("c1", "def@x", "2026-12-02T07:00:00Z", "2026-12-02T08:00:00Z", "2026-12-02T07:00:00Z", "2026-12-02T08:00:00Z", "Daily"))
        r2 = self.post("/api/meetings/note", {"cal_id": "c1", "uid": "def@x", "start": "2026-12-02T07:00:00Z"}).get_json()
        self.assertEqual(notes.get_page(r2["page_id"])["section_id"], page["section_id"])

    def test_unknown_meeting(self):
        self.assertEqual(self.post("/api/meetings/note", {"cal_id": "c1", "uid": "nope", "start": "x"}).status_code, 400)

    def test_events_carry_note_page_and_cached_skips_fetch(self):
        pid = self.post("/api/meetings/note", EV).get_json()["page_id"]
        q = "/api/calendar/events?from=2026-11-30T00:00:00Z&to=2026-12-03T00:00:00Z"
        with mock.patch("preflight.calendars.refresh", return_value=False) as ref:
            evs = self.c.get(q + "&cached=1", headers=self.h, base_url=BASE).get_json()["events"]
            ref.assert_not_called()
            self.c.get(q, headers=self.h, base_url=BASE)
            ref.assert_called_once()
        self.assertEqual(evs[0]["note_page"], pid)
        self.assertEqual(evs[0]["uid"], "abc@x")

    def test_checklist_lines_to_tasks_once(self):
        pid = self.post("/api/meetings/note", EV).get_json()["page_id"]
        items = ["Deniz — test ortamı  config", "DEMO-7160 için regresyon", ""]
        r = self.post(f"/api/notes/pages/{pid}/tasks", {"items": items}).get_json()
        self.assertEqual(r["created"], 2)
        self.assertEqual(r["sent"], ["Deniz — test ortamı config", "DEMO-7160 için regresyon"])
        made = [t for t in tasks.list_tasks() if t.get("note_page_id") == pid]
        self.assertEqual(len(made), 2)
        self.assertEqual(sorted(t["issue_key"] or "" for t in made), ["", "DEMO-7160"])
        again = self.post(f"/api/notes/pages/{pid}/tasks", {"items": items}).get_json()
        self.assertEqual(again["created"], 0)
        # the issue already has a card: the next line with its key still becomes a task, without the link
        r3 = self.post(f"/api/notes/pages/{pid}/tasks", {"items": ["DEMO-7160 ikinci iş"]}).get_json()
        self.assertEqual(r3["created"], 1)
        self.assertEqual(self.post(f"/api/notes/pages/{pid}/tasks", {"items": "x"}).status_code, 400)


class PackageProjectTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def test_project_set_and_cleared(self):
        proj = self.c.post("/api/projects", json={"name": "CRM"}, headers=self.h, base_url=BASE).get_json()["id"]
        pid = store.create_package("CRM Release 27 Kasım")
        self.c.patch(f"/api/packages/{pid}", json={"project_id": str(proj)}, headers=self.h, base_url=BASE)
        p = next(x for x in store.list_packages() if x["id"] == pid)
        self.assertEqual((p["project_id"], p["project_name"]), (proj, "CRM"))
        self.c.patch(f"/api/packages/{pid}", json={"project_id": ""}, headers=self.h, base_url=BASE)
        self.assertFalse(next(x for x in store.list_packages() if x["id"] == pid)["project_id"])


if __name__ == "__main__":
    unittest.main()
