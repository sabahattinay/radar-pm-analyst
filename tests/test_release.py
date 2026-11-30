"""Package stage, the package's dependency report (config / DB script + rollback / impact; one block per package)
and items not in Jira."""
import os
import sqlite3
import unittest

from tests import helpers

from preflight import DB_FILE, report, store
from preflight.server import API_KEY, app


class ReleaseInfo(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        store.upsert_issues([{"key": "DEMO-1", "summary": "Login timeout alert", "status": "Test", "status_cat": "indeterminate"},
                             {"key": "DEMO-2", "summary": "Yük raporu", "status": "Done", "status_cat": "done"}])
        self.pid = store.create_package("5 December Release")
        store.add_to_package(self.pid, ["DEMO-1", "DEMO-2"])
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def call(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body or {}, headers=self.h, base_url="http://127.0.0.1:5180")

    def test_summary_rules(self):
        s = store.release_summary
        self.assertEqual(s(None)["state"], "empty")
        self.assertEqual(s({"conf_none": 1})["state"], "partial")
        half = s({"conf": "x", "db_script": "UPDATE t SET a=1;", "impact": "order list"})
        self.assertEqual(half["db"], "half")  # a DB script without rollback is not done
        self.assertEqual(half["state"], "partial")
        full = s({"conf_none": 1, "db_none": 1, "impact": "only the report"})
        self.assertEqual(full["state"], "complete")
        self.assertEqual(s({"conf": "a", "db_script": "x", "rollback": "y", "impact": "z"})["state"], "complete")

    def test_save_merge_and_clear(self):
        url = f"/api/packages/{self.pid}/release"
        r = self.call("put", url, {"conf": "app.login.timeout=30", "db_script": "INSERT ...;"}).get_json()
        self.assertEqual(r["release"]["summary"]["db"], "half")
        self.assertEqual(r["packages"][0]["deps"]["state"], "partial")  # the list carries the summary
        r = self.call("put", url, {"rollback": "DELETE ...;"}).get_json()["release"]
        self.assertEqual(r["conf"], "app.login.timeout=30")  # fields left out keep their value
        self.assertEqual(r["summary"]["db"], "yes")
        self.assertEqual(store.get_package(self.pid)["release"]["rollback"], "DELETE ...;")
        self.call("put", url, {"impact": "Mobile order list"})
        self.assertEqual(store.get_package(self.pid)["deps"]["state"], "complete")
        # issues carry no dependency info of their own any more
        self.assertNotIn("deps", store.list_issues()[0])
        self.assertNotIn("release", store.get_issue("DEMO-1"))
        # another package has its own block
        other = store.create_package("Partner Sprint 2")
        store.add_to_package(other, ["DEMO-1"])
        self.assertEqual(store.get_package(other)["deps"]["state"], "empty")
        # emptying every field removes the row
        self.call("put", url, {"conf": "", "db_script": "", "rollback": "", "impact": ""})
        self.assertEqual(store.get_package(self.pid)["deps"]["state"], "empty")
        self.assertEqual(self.call("put", "/api/packages/999/release", {"conf": "x"}).status_code, 400)

    def test_delete_package_takes_its_block(self):
        store.set_release(self.pid, {"conf": "x"})
        store.delete_package(self.pid)
        pid = store.create_package("New")  # even if the id came back, no old block shows up
        self.assertEqual(store.get_package(pid)["release"]["conf"], "")
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM package_release").fetchone()[0], 0)

    def test_too_long_is_refused(self):
        r = self.call("put", f"/api/packages/{self.pid}/release", {"db_script": "x" * (store.RELEASE_MAX + 1)})
        self.assertEqual(r.status_code, 400)

    def test_package_stage(self):
        p = store.get_package(self.pid)
        self.assertEqual(p["stage"], "planning")
        self.assertTrue(p["stage_updated"])
        self.assertEqual(self.call("patch", f"/api/packages/{self.pid}", {"stage": "deploying"}).status_code, 200)
        self.assertEqual(store.get_package(self.pid)["stage"], "deploying")
        self.assertEqual(self.call("patch", f"/api/packages/{self.pid}", {"stage": "somewhere"}).status_code, 400)
        self.assertEqual(store.get_package(self.pid)["status"], "open")  # stage does not close the package

    def test_local_item_and_report(self):
        r = self.call("post", f"/api/packages/{self.pid}/local", {"summary": "Parametre değişikliği", "type": "Task"}).get_json()
        key = r["key"]
        self.assertTrue(key.startswith("LOCAL-"))
        self.assertIn(key, store.get_package(self.pid)["keys"])
        self.call("put", f"/api/packages/{self.pid}/release", {"conf": "param X = 5", "db_none": True, "impact": "none"})
        self.assertEqual(self.call("post", "/api/packages/999/local", {"summary": "x"}).status_code, 400)
        html = report.package_html(self.pid)
        self.assertIn("Dependency report", html)
        self.assertIn("param X = 5", html)
        self.assertIn("Complete", html)
        self.assertIn("(not in Jira)", html)
        self.assertNotIn(f"/browse/{key}", html)
        self.assertIn("Planning", html)
        csv = report.package_csv(self.pid)
        self.assertNotIn("Impact analysis", csv.splitlines()[0])  # not a column per issue any more
        self.assertIn("Dependency report;Status;Content", csv)
        self.assertIn("Configuration;Given;param X = 5", csv)
        self.assertIn("DB script;None;", csv)
        # deleting the item leaves the package's block alone
        self.assertEqual(self.call("delete", f"/api/local/{key}").status_code, 200)
        self.assertNotIn(key, store.get_package(self.pid)["keys"])
        self.assertEqual(store.get_package(self.pid)["release"]["conf"], "param X = 5")

    def test_report_marks_missing_rollback(self):
        store.set_release(self.pid, {"db_script": "=CMD()", "conf_none": 1})
        html = report.package_html(self.pid)
        self.assertIn("Missing", html)
        csv = report.package_csv(self.pid)
        self.assertIn("'=CMD()", csv)  # a formula-looking script is not run by Excel


class MoveFromIssues(unittest.TestCase):
    """0.36.0: per-issue dependency info of an older database moves into the packages (or into a note)."""

    def test_old_database_is_moved(self):
        helpers.reset()
        store.list_packages()  # a database of today, then the 0.34 table is put back as an older version had it
        store._ready.clear()
        con = sqlite3.connect(DB_FILE)
        con.executescript("""
            CREATE TABLE release_info (issue_key TEXT PRIMARY KEY, conf TEXT DEFAULT '', conf_none INTEGER DEFAULT 0,
                db_script TEXT DEFAULT '', rollback TEXT DEFAULT '', db_none INTEGER DEFAULT 0, impact TEXT DEFAULT '', updated TEXT);
            INSERT INTO issues (key, summary) VALUES ('DEMO-1', 'Login timeout alert'), ('DEMO-2', 'Yük raporu'), ('DEMO-3', 'Tek başına');
            INSERT INTO packages (name) VALUES ('5 December Release'), ('Both no-change');
            INSERT INTO package_items VALUES (1, 'DEMO-1', '1'), (1, 'DEMO-2', '2'), (2, 'DEMO-2', '1');
            INSERT INTO release_info VALUES ('DEMO-1', 'app.login.timeout=30', 0, 'INSERT 1;', 'DELETE 1;', 0, 'Tablet', '');
            INSERT INTO release_info VALUES ('DEMO-2', '', 1, '', '', 1, 'Report screen', '');
            INSERT INTO release_info VALUES ('DEMO-3', 'x=1', 0, '', '', 1, '', '');
        """)
        con.commit()
        con.close()
        p1 = store.get_package(1)["release"]
        self.assertEqual(p1["conf"], "[DEMO-1] Login timeout alert\napp.login.timeout=30")
        self.assertEqual(p1["conf_none"], 0)
        self.assertEqual(p1["db_script"], "[DEMO-1] Login timeout alert\nINSERT 1;")
        self.assertEqual(p1["impact"], "[DEMO-1] Login timeout alert\nTablet\n\n[DEMO-2] Yük raporu\nReport screen")
        p2 = store.get_package(2)["release"]
        self.assertEqual((p2["conf_none"], p2["db_none"], p2["summary"]["state"]), (1, 1, "complete"))
        # DEMO-3 is in no package: its info becomes a note on the issue
        notes = store.get_issue("DEMO-3")["notes_list"]
        self.assertEqual(len(notes), 1)
        self.assertIn("Configuration:\nx=1", notes[0]["text"])
        self.assertIn("No DB change", notes[0]["text"])
        self.assertEqual(store.get_issue("DEMO-1")["notes_list"], [])
        with store.connect() as con:
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("release_info", names)
        self.assertIn("release_info_old", names)  # kept as a safety copy
        store._ready.clear()  # opening again does not move anything twice
        self.assertEqual(len(store.get_issue("DEMO-3")["notes_list"]), 1)
        self.assertTrue(os.path.exists(DB_FILE))


if __name__ == "__main__":
    unittest.main()
