"""Reminders (0.48.0): create, go off once, snooze, done, repeat, link to a task / issue, API, notification text."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests import helpers

from preflight import reminders, server, store, tasks
from preflight.server import API_KEY, app

T0 = datetime(2026, 12, 2, 10, 0)  # a Wednesday


def at(minutes=0, days=0):
    return (T0 + timedelta(minutes=minutes, days=days)).strftime(reminders.AT_FMT)


class ReminderTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        p = mock.patch.object(reminders, "_now", lambda: T0)
        p.start()
        self.addCleanup(p.stop)

    def test_goes_off_once_and_waits(self):
        r = reminders.create("Ask the developer about the LOGIN fix", at(30))
        self.assertEqual(r["state"], "pending")
        self.assertFalse(r["alert"])
        self.assertEqual(reminders.fire_due(T0 + timedelta(minutes=29)), [])
        due = reminders.fire_due(T0 + timedelta(minutes=30))
        self.assertEqual([x["id"] for x in due], [r["id"]])
        self.assertEqual(reminders.fire_due(T0 + timedelta(minutes=45)), [])  # not twice
        self.assertEqual(reminders.counts()["waiting"], 1)
        reminders.done(r["id"])
        self.assertEqual(reminders.get(r["id"])["state"], "done")
        self.assertEqual(reminders.counts(), {"waiting": 0, "next": None})

    def test_past_time_and_empty_text_are_refused(self):
        with self.assertRaises(ValueError):
            reminders.create("Too late", at(-5))
        with self.assertRaises(ValueError):
            reminders.create("   ", at(5))
        with self.assertRaises(ValueError):
            reminders.create("No time", "")
        with self.assertRaises(ValueError):
            reminders.create("Bad key", at(5), issue_key="not a key")

    def test_snooze_brings_it_back(self):
        r = reminders.create("Check the test DB", at(5))
        reminders.fire_due(T0 + timedelta(minutes=5))
        s = reminders.snooze(r["id"], 10)
        self.assertEqual(s["remind_at"], at(10))
        self.assertFalse(s["alert"])
        self.assertEqual(reminders.fire_due(T0 + timedelta(minutes=9)), [])
        self.assertEqual(len(reminders.fire_due(T0 + timedelta(minutes=10))), 1)
        with self.assertRaises(ValueError):
            reminders.snooze(r["id"], 0)

    def test_new_time_reopens_a_done_reminder(self):
        r = reminders.create("Release note", at(5))
        reminders.fire_due(T0 + timedelta(minutes=5))
        reminders.done(r["id"])
        u = reminders.update(r["id"], remind_at=at(60), title="Release note v2")
        self.assertEqual((u["state"], u["title"], u["remind_at"]), ("pending", "Release note v2", at(60)))
        self.assertEqual(len(reminders.fire_due(T0 + timedelta(minutes=60))), 1)

    def test_repeat_moves_on_and_does_not_pile_up(self):
        r = reminders.create("Stand-up notes", at(-60), rule="days:1")  # 09:00 today has passed -> tomorrow 09:00
        self.assertEqual(r["remind_at"], "2026-12-03 09:00")
        # Radar was closed for three days: it goes off once, then the next time is after now
        later = datetime(2026, 12, 6, 12, 0)
        due = reminders.fire_due(later)
        self.assertEqual(len(due), 1)
        self.assertEqual(reminders.get(r["id"])["remind_at"], "2026-12-07 09:00")
        self.assertEqual(reminders.fire_due(later + timedelta(minutes=5)), [])
        # done only stops it waiting; the series stays
        reminders.done(r["id"])
        self.assertEqual(reminders.get(r["id"])["state"], "pending")
        self.assertEqual(len(reminders.fire_due(datetime(2026, 12, 7, 9, 0))), 1)

    def test_snoozing_a_repeat_makes_a_copy(self):
        r = reminders.create("Weekly report", at(5), rule="weekly:2")
        reminders.fire_due(T0 + timedelta(minutes=5))
        s = reminders.snooze(r["id"], 15)
        self.assertNotEqual(s["id"], r["id"])
        self.assertIsNone(s["recur"])
        self.assertEqual(reminders.get(r["id"])["remind_at"], "2026-12-09 10:05")  # the series went on

    def test_task_and_issue_links(self):
        tid = tasks.create_task("Write APP-12 test cases", issue_key="APP-12")
        r = reminders.create("", at(15), task_id=tid)
        self.assertEqual((r["title"], r["task_id"], r["issue_key"]), ("Write APP-12 test cases", tid, "APP-12"))
        self.assertEqual([x["id"] for x in reminders.for_task(tid)], [r["id"]])
        k = reminders.create("", at(20), issue_key="demo-7")
        self.assertEqual((k["title"], k["issue_key"]), ("DEMO-7", "DEMO-7"))
        with self.assertRaises(ValueError):
            reminders.create("", at(20), task_id=99999)
        tasks.delete_task(tid)  # the card goes, the reminder stays without the link
        self.assertIsNone(reminders.get(r["id"])["task_id"])

    def test_list_order_and_cleanup(self):
        a = reminders.create("later", at(120))
        b = reminders.create("sooner", at(30))
        c = reminders.create("waiting", at(5))
        reminders.fire_due(T0 + timedelta(minutes=5))
        d = reminders.create("old done", at(10))
        reminders.done(d["id"])
        self.assertEqual([x["id"] for x in reminders.list_reminders()], [c["id"], b["id"], a["id"], d["id"]])
        with store.connect() as con:  # done more than 30 days ago: removed when the list is read
            con.execute("UPDATE reminders SET done_at='2026-10-01 10:00:00' WHERE id=?", (d["id"],))
        self.assertNotIn(d["id"], [x["id"] for x in reminders.list_reminders()])

    def test_toast_text(self):
        one = [{"title": "Call the Kargo team", "note": "", "remind_at": "2026-12-02 10:30"}]
        self.assertEqual(server._toast_text(one), ("Call the Kargo team", "Reminder · 10:30"))
        many = [{"title": f"R{n}", "note": "", "remind_at": at()} for n in range(5)]
        self.assertEqual(server._toast_text(many), ("5 reminders", "R0 · R1 · R2 …"))


class ReminderApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def test_flow(self):
        soon = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        r = self.c.post("/api/reminders", json={"title": "Prepare UAT", "remind_at": soon}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        rid = r.get_json()["reminder"]["id"]
        self.assertEqual(r.get_json()["next"], soon.replace("T", " "))
        r = self.c.get("/api/reminders", headers=self.h).get_json()
        self.assertEqual([x["title"] for x in r["reminders"]], ["Prepare UAT"])
        r = self.c.post(f"/api/reminders/{rid}/snooze", json={"minutes": 30}, headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.post(f"/api/reminders/{rid}/done", json={}, headers=self.h).get_json()["reminder"]["state"], "done")
        self.assertEqual(self.c.post(f"/api/reminders/{rid}/explode", json={}, headers=self.h).status_code, 404)
        bad = self.c.post("/api/reminders", json={"title": "x", "remind_at": "2020-01-01T10:00"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.c.delete(f"/api/reminders/{rid}", headers=self.h).status_code, 200)
        self.assertEqual(self.c.patch(f"/api/reminders/{rid}", json={"title": "y"}, headers=self.h).status_code, 404)
        self.assertIn("reminders", self.c.get("/api/state", headers=self.h).get_json())

    def test_watch_fires_and_tells_the_page(self):
        reminders.create("Now", (datetime.now() + timedelta(minutes=1)).strftime(reminders.AT_FMT))
        win = mock.Mock()
        stop = mock.Mock()
        stop.wait.side_effect = [False, True]
        later = datetime.now() + timedelta(minutes=2)
        with mock.patch.object(reminders, "_now", lambda: later.replace(second=0, microsecond=0)), \
                mock.patch.object(server.notify, "toast") as toast:
            server.reminder_watch({"window": win}, stop, every=0)
        toast.assert_called_once()
        self.assertEqual(toast.call_args[0][0], "Now")
        win.evaluate_js.assert_called_once_with("window.pfReminders && window.pfReminders()")


if __name__ == "__main__":
    unittest.main()
