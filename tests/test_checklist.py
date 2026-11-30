"""Release checklist of a package (automatic rows + security scan and own rows) and the package's project."""
import unittest

from tests import helpers

from preflight import report, store, tasks
from preflight.server import API_KEY, app


class Checklist(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        store.upsert_issues([{"key": "DEMO-1", "summary": "LOGIN", "status": "Ready for Deployment", "status_cat": "indeterminate"},
                             {"key": "DEMO-2", "summary": "Yük", "status": "In Test", "status_cat": "indeterminate"}])
        self.pid = store.create_package("5 December Release")
        store.add_to_package(self.pid, ["DEMO-1", "DEMO-2"])
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def call(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body or {}, headers=self.h, base_url="http://127.0.0.1:5180")

    def rows(self):
        c = store.get_package(self.pid)["checklist"]
        return c, {str(x["id"]) if x["kind"] == "auto" else x.get("code") or x["title"]: x for x in c["items"]}

    def test_automatic_rows(self):
        c, by = self.rows()
        self.assertNotIn("jira", by)  # the checklist does not follow Jira statuses (removed in 0.38.1)
        self.assertEqual(by["tests"]["state"], "done")  # no test cases = nothing failing
        store.add_test("DEMO-2", title="Bildirim gelir", result="fail")
        store.add_test("DEMO-1", title="Rapor açılır")
        _, by = self.rows()
        self.assertEqual(by["tests"]["state"], "open")
        self.assertIn("DEMO-2", by["tests"]["detail"])
        self.assertIn("1 not run", by["tests"]["detail"])
        self.assertEqual((by["conf"]["state"], by["db"]["state"], by["impact"]["state"]), ("open", "open", "open"))
        store.set_release(self.pid, {"conf_none": 1, "db_none": 1, "impact": "Tablet"})
        _, by = self.rows()
        self.assertEqual((by["conf"]["state"], by["db"]["state"], by["impact"]["state"]), ("done", "done", "done"))

    def test_scan_and_own_rows(self):
        c, by = self.rows()
        self.assertEqual(by["scan"]["state"], "open")  # every package has the security scan row
        scan = by["scan"]["id"]
        self.assertEqual(self.call("patch", f"/api/checks/{scan}", {"state": "done", "note": "Alex, 30.11"}).status_code, 200)
        self.assertEqual(self.call("delete", f"/api/checks/{scan}").status_code, 400)  # built-in: mark it not needed instead
        self.assertEqual(self.call("patch", f"/api/checks/{scan}", {"state": "maybe"}).status_code, 400)
        r = self.call("post", f"/api/packages/{self.pid}/checks", {"title": "Deployment steps sent to ops"}).get_json()
        own = [x for x in r["packages"][0]["checklist"]["items"] if x["title"] == "Deployment steps sent to ops"][0]
        self.call("patch", f"/api/checks/{own['id']}", {"state": "na"})
        store.set_release(self.pid, {"conf_none": 1, "db_none": 1, "impact": "Tablet"})
        store.upsert_issues([{"key": "DEMO-2", "summary": "Yük", "status": "Done", "status_cat": "done"}])
        c, by = self.rows()
        self.assertTrue(c["ready"], c)
        self.assertEqual(by["scan"]["note"], "Alex, 30.11")
        html = report.package_html(self.pid)
        self.assertIn("Release checklist", html)
        self.assertIn("Security scan findings checked by the developer", html)
        self.assertIn("Alex, 30.11", html)
        self.assertEqual(self.call("delete", f"/api/checks/{own['id']}").status_code, 200)
        self.assertEqual(self.call("post", f"/api/packages/{self.pid}/checks", {"title": " "}).status_code, 400)
        store.delete_package(self.pid)
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM package_checks").fetchone()[0], 0)

    def test_older_packages_get_the_scan_row(self):
        with store.connect() as con:
            con.execute("DELETE FROM package_checks")
        store._ready.clear()  # next open adds the missing built-in row
        _, by = self.rows()
        self.assertIn("scan", by)
        store._ready.clear()
        self.assertEqual(len([x for x in self.rows()[0]["items"] if x.get("code") == "scan"]), 1)

    def test_project(self):
        demo = tasks.create_project("DEMO")
        app = tasks.create_project("DEMO-APP")
        r = self.call("post", "/api/packages", {"name": "APP Sprint 3", "project_id": str(app)}).get_json()
        p = [x for x in r["packages"] if x["id"] == r["id"]][0]
        self.assertEqual((p["project_id"], p["project_name"]), (app, "DEMO-APP"))
        self.assertIsNone(store.get_package(self.pid)["project_id"])
        self.call("patch", f"/api/packages/{self.pid}", {"project_id": str(demo)})
        self.assertEqual(store.get_package(self.pid)["project_name"], "DEMO")
        self.call("patch", f"/api/packages/{self.pid}", {"name": "Renamed"})  # leaving it out keeps the project
        self.assertEqual(store.get_package(self.pid)["project_id"], demo)
        self.call("patch", f"/api/packages/{self.pid}", {"project_id": ""})
        self.assertIsNone(store.get_package(self.pid)["project_id"])
        self.assertEqual(self.call("patch", f"/api/packages/{self.pid}", {"project_id": "999"}).status_code, 400)
        self.assertIn("projects", self.call("get", "/api/state").get_json())
        tasks.delete_project(app)  # the package stays, without a project name
        self.assertIsNone(store.get_package(r["id"])["project_name"])


if __name__ == "__main__":
    unittest.main()
