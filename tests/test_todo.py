"""Todoist-like layer (0.20.0): due date / time / priority / repeat, ticks, streak, quick-add parser."""
import json
import os
import shutil
import subprocess
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from tests import helpers
from tests.helpers import FakeJira, install_fake

from preflight import config, recur, report, tasks
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Clock:
    def __init__(self, t=datetime(2026, 11, 30, 9, 0, 0)):  # a Monday
        self.t = t

    def __call__(self):
        return self.t.strftime(tasks.TIME_FMT)

    def days(self, n):
        self.t += timedelta(days=n)


class RecurRuleTests(unittest.TestCase):
    def test_check(self):
        self.assertEqual(recur.check("weekly:3,0,3"), "weekly:0,3")
        self.assertIsNone(recur.check(""))
        for bad in ("days:0", "weeks:99", "monthly:32", "yearly:02-30", "every day", "weekly:7"):
            with self.assertRaises(ValueError, msg=bad):
                recur.check(bad)

    def test_next_after(self):
        d = date(2026, 11, 27)  # Friday
        self.assertEqual(recur.next_after("weekdays", d), date(2026, 11, 30))
        self.assertEqual(recur.next_after("weekly:2", d), date(2026, 12, 2))
        self.assertEqual(recur.next_after("weeks:2", d), date(2026, 12, 11))
        self.assertEqual(recur.next_after("days:3", d), date(2026, 11, 30))
        self.assertEqual(recur.next_after("monthly:31", date(2027, 1, 31)), date(2027, 2, 28))  # short month
        self.assertEqual(recur.next_after("monthly:31", date(2027, 2, 28)), date(2027, 3, 31))
        self.assertEqual(recur.next_after("yearly:02-29", date(2027, 3, 1)), date(2028, 2, 29))

    def test_first_and_overdue(self):
        mon = date(2026, 11, 30)
        self.assertEqual(recur.first_on_or_after("weekly:0", mon), mon)  # today counts
        self.assertEqual(recur.first_on_or_after("weekly:4", mon), date(2026, 12, 4))
        # an overdue repeating task does not pile up: the next date is after today
        self.assertEqual(recur.next_due("days:1", date(2026, 11, 20), mon), date(2026, 12, 1))
        self.assertEqual(recur.next_due("weekly:0", date(2026, 11, 16), mon), date(2026, 12, 7))
        self.assertEqual(recur.next_due("days:3", date(2026, 11, 20), mon), date(2026, 12, 2))  # keeps its rhythm
        self.assertEqual(recur.next_due("weekly:0", mon, mon), date(2026, 12, 7))
        self.assertEqual(recur.next_due("weekly:0", None, mon), date(2026, 12, 7))


class DueTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        self.clock = Clock()
        p = mock.patch.object(tasks, "now", self.clock)
        p.start()
        self.addCleanup(p.stop)

    def test_fields_and_rules(self):
        tid = tasks.create_task("Release kontrol", due_time="9:05", priority=1)
        t = tasks.get_task(tid)
        self.assertEqual((t["due_date"], t["due_time"], t["priority"]), ("2026-11-30", "09:05", 1))  # time -> today
        self.assertEqual(tasks.get_task(tasks.create_task("Plain"))["priority"], 4)
        tasks.update_task(tid, due_date=None)
        t = tasks.get_task(tid)
        self.assertEqual((t["due_date"], t["due_time"]), (None, None))  # no day, no time
        r = tasks.get_task(tasks.create_task("Haftalık", recur_rule="weekly:4"))
        self.assertEqual((r["due_date"], r["recur"]), ("2026-12-04", "weekly:4"))  # first Friday
        tasks.update_task(r["id"], due_date=None)
        self.assertIsNone(tasks.get_task(r["id"])["recur"])  # "No date" stops the repeat
        for bad in ({"due_date": "30.11.2026"}, {"due_time": "25:00"}, {"priority": 0}, {"recur": "sometimes"}):
            with self.assertRaises(ValueError, msg=bad):
                tasks.update_task(tid, **bad)

    def test_tick_untick_records(self):
        tid = tasks.create_task("İş", due_date="2026-11-30")
        r = tasks.complete_task(tid)
        self.assertIsNone(r["recurred"])
        done_col = [c for c in tasks.list_columns() if c["is_done"]][0]
        self.assertEqual(tasks.get_task(tid)["column_id"], done_col["id"])
        self.assertEqual(tasks.done_stats({"daily": 5})["today"], 1)
        rows = tasks.completions("2026-11-30", "2026-11-30")["rows"]
        self.assertEqual((rows[0]["task_id"], rows[0]["title"], rows[0]["due_date"]), (tid, "İş", "2026-11-30"))
        tasks.undo_completion(r["completion_id"])  # leaves Done, record goes
        self.assertFalse(tasks.get_task(tid)["done_at"])
        self.assertEqual(tasks.done_stats({"daily": 5})["today"], 0)
        # dragging into Done and back out does the same
        tasks.move_task(tid, done_col["id"])
        self.assertEqual(tasks.done_stats({"daily": 5})["today"], 1)
        tasks.move_task(tid, tasks.list_columns()[0]["id"])
        self.assertEqual(tasks.done_stats({"daily": 5})["today"], 0)
        # a deleted card keeps its record for the day's count
        tasks.complete_task(tid)
        tasks.delete_task(tid)
        self.assertEqual(tasks.done_stats({"daily": 5})["today"], 1)

    def test_repeating_tick_skip_undo(self):
        tid = tasks.create_task("Release paketi", recur_rule="weekly:0", checklist=[{"text": "a", "done": True}])
        col = tasks.get_task(tid)["column_id"]
        self.assertEqual(tasks.get_task(tid)["due_date"], "2026-11-30")
        r = tasks.complete_task(tid)
        t = tasks.get_task(tid)
        self.assertEqual((r["recurred"], t["due_date"], t["column_id"], t["done_at"]), ("2026-12-07", "2026-12-07", col, None))
        self.assertFalse(t["checklist"][0]["done"])  # checklist starts over
        self.assertEqual(tasks.done_stats({"daily": 1})["today"], 1)
        tasks.undo_completion(r["completion_id"])
        t = tasks.get_task(tid)
        self.assertEqual((t["due_date"], t["checklist"][0]["done"]), ("2026-11-30", True))
        self.assertEqual(tasks.done_stats({"daily": 1})["today"], 0)
        # dropping on the Done column completes it instead of moving it
        done_col = [c for c in tasks.list_columns() if c["is_done"]][0]
        r = tasks.move_task(tid, done_col["id"])
        self.assertEqual((r["recurred"], tasks.get_task(tid)["column_id"]), ("2026-12-07", col))
        self.assertEqual(tasks.skip_occurrence(tid), "2026-12-14")
        self.assertEqual(tasks.done_stats({"daily": 1})["today"], 1)  # skipping is not a tick
        with self.assertRaises(ValueError):
            tasks.skip_occurrence(tasks.create_task("Tek seferlik"))

    def test_streak(self):
        goal = {"daily": 2, "days_off": [5, 6]}
        tid = tasks.create_task("Her gün", recur_rule="days:1")
        self.clock.t = datetime(2026, 11, 25, 10, 0)  # Wednesday
        for _ in range(3):  # Wed, Thu, Fri: 2 ticks each
            tasks.complete_task(tid); tasks.complete_task(tid)
            self.clock.days(1)
        # Sat, Sun off; Monday morning: the streak runs up to Friday
        self.clock.t = datetime(2026, 11, 30, 9, 0)
        s = tasks.done_stats(goal)
        self.assertEqual((s["today"], s["streak"]), (0, 3))
        tasks.complete_task(tid)
        self.assertEqual(tasks.done_stats(goal)["streak"], 3)
        tasks.complete_task(tid)
        self.assertEqual(tasks.done_stats(goal)["streak"], 4)  # today joins once it reaches the goal
        self.assertEqual(tasks.done_stats({"daily": 2, "days_off": []})["streak"], 1)  # weekend breaks it
        self.assertEqual(tasks.done_stats({"daily": 0})["streak"], 0)

    def test_summary_and_csv_count_ticks(self):
        a = tasks.create_task("Odaklı")
        tasks.add_session(a, "2026-11-30 08:00", 25)
        tasks.complete_task(a)
        b = tasks.create_task("=Odaksız")
        tasks.complete_task(b)
        s = tasks.focus_summary("2026-11-30", "2026-11-30")
        self.assertEqual(sorted(r["task_id"] for r in s["done"]), sorted([a, b]))
        self.assertIn(b, [t["id"] for t in s["tasks"]])
        lines = report.focus_csv("2026-11-30", "2026-11-30").lstrip("﻿").splitlines()
        self.assertTrue(lines[0].endswith(";Completed"))
        self.assertEqual(len(lines), 3)
        self.assertTrue(any(l.startswith("30.11.2026;;'=Odaksız;;0;0,00;0;1") for l in lines))
        self.assertTrue(any(";25;0,42;1;1" in l for l in lines))


class TodoApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def req(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body, headers=self.h, base_url=BASE)

    def test_flow(self):
        r = self.req("post", "/api/tasks", {"title": "Düşünce", "priority": 2, "recur": "days:1"}).get_json()
        tid = r["task"]["id"]
        self.assertEqual((r["task"]["priority"], r["task"]["recur"], r["task"]["project_id"]), (2, "days:1", None))
        self.assertEqual(r["done"]["today"], 0)
        c = self.req("post", f"/api/tasks/{tid}/complete").get_json()
        self.assertTrue(c["recurred"])
        self.assertEqual(c["done"]["today"], 1)
        d = self.req("get", "/api/tasks/done").get_json()
        self.assertEqual((len(d["rows"]), d["done"]["today"]), (1, 1))
        u = self.req("post", f"/api/completions/{c['completion_id']}/undo").get_json()
        self.assertEqual(u["done"]["today"], 0)
        self.assertEqual(self.req("post", f"/api/tasks/{tid}/skip").status_code, 200)
        self.assertEqual(self.req("patch", f"/api/tasks/{tid}", {"recur": "nope"}).status_code, 400)
        self.assertEqual(self.req("post", "/api/settings", {"task_goal": {"daily": 99}}).status_code, 400)
        r = self.req("post", "/api/settings", {"task_goal": {"daily": 3, "days_off": [6], "sound": False}}).get_json()
        self.assertEqual(r["config"]["task_goal"], {"daily": 3, "days_off": [6], "sound": False})

    def test_old_database_gets_the_columns(self):
        import sqlite3
        from preflight import DB_FILE
        tasks.create_task("Eski")
        con = sqlite3.connect(DB_FILE)
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        con.close()
        self.assertTrue({"due_date", "due_time", "priority", "recur"} <= cols)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class QuickAddParserTests(unittest.TestCase):
    """The quick-add parser runs in the page; tests/quickadd_cases.js checks it with node."""

    def test_cases(self):
        r = subprocess.run(["node", os.path.join(ROOT, "tests", "quickadd_cases.js")], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
