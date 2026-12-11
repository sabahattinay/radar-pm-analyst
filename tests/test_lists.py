"""Tracking lists: a light package kind (no stage / checklist / dependency report) that shows when each issue was added."""
import os
import unittest

from tests import helpers

from preflight import report, store
from preflight.server import API_KEY, app


class TrackingList(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        store.upsert_issues([{"key": "DEMO-1", "summary": "Cargo manifest", "status": "Backlog", "status_cat": "new"},
                             {"key": "DEMO-2", "summary": "NOTOC", "status": "Done", "status_cat": "done"}])
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def call(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body or {}, headers=self.h, base_url="http://127.0.0.1:5180")

    def test_create_add_and_added_dates(self):
        r = self.call("post", "/api/packages", {"name": "Work I took on", "kind": "list", "keys": ["DEMO-1"]}).get_json()
        p = [x for x in r["packages"] if x["id"] == r["id"]][0]
        self.assertEqual(p["kind"], "list")
        self.assertIn("DEMO-1", p["added"])  # the list carries the day each issue was added
        store.add_to_package(r["id"], ["DEMO-2"])
        full = store.get_package(r["id"])
        self.assertEqual(set(full["added"]), {"DEMO-1", "DEMO-2"})
        # release packages stay as they were (no added map in the list payload)
        rel = store.create_package("5 December Release")
        self.assertEqual([x for x in store.list_packages() if x["id"] == rel][0].get("kind"), "release")
        self.assertNotIn("added", [x for x in store.list_packages() if x["id"] == rel][0])

    def test_kind_is_checked_and_can_change(self):
        self.assertEqual(self.call("post", "/api/packages", {"name": "X", "kind": "sprint"}).status_code, 400)
        pid = store.create_package("Sprint new issues")
        self.assertEqual(self.call("patch", f"/api/packages/{pid}", {"kind": "list"}).status_code, 200)
        self.assertEqual(store.get_package(pid)["kind"], "list")
        self.assertEqual(self.call("patch", f"/api/packages/{pid}", {"kind": "other"}).status_code, 400)

    def test_report_and_csv_skip_release_parts(self):
        pid = store.create_package("Work I took on", kind="list")
        store.add_to_package(pid, ["DEMO-1", "DEMO-2"])
        html = report.package_html(pid)
        self.assertIn("Tracking list", html)
        self.assertIn("<th>Added</th>", html)
        self.assertNotIn("Release checklist", html)
        self.assertNotIn("Dependency report", html)
        csv = report.package_csv(pid)
        self.assertIn("Added to list", csv)
        self.assertNotIn("Dependency report", csv)
        # a release package still has them
        rel = store.create_package("Release")
        self.assertIn("Release checklist", report.package_html(rel))


class PackagePdf(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        store.upsert_issues([{"key": "DEMO-1", "summary": "Cargo manifest", "status": "Backlog", "status_cat": "new"}])
        self.pid = store.create_package("5 December Release")
        store.add_to_package(self.pid, ["DEMO-1"])
        self.c = app.test_client()

    def get(self, url):  # report and export links carry the key in the URL (they open in the browser)
        return self.c.get(url + ("&" if "?" in url else "?") + "k=" + API_KEY, base_url="http://127.0.0.1:5180")

    def test_no_edge_gives_a_clear_message(self):
        orig = report._edge_path
        report._edge_path = lambda: None
        try:
            r = self.get(f"/export/package/{self.pid}.pdf")
            self.assertEqual(r.status_code, 400)
            self.assertIn("Save as PDF", r.get_json()["error"])
        finally:
            report._edge_path = orig
        self.assertEqual(self.get("/export/package/9999.pdf").status_code, 404)

    # opt-in (RADAR_PDF_TEST=1): it starts a real headless Edge, which a restricted shell can block
    @unittest.skipUnless(report._edge_path() and os.environ.get("RADAR_PDF_TEST") == "1", "set RADAR_PDF_TEST=1 to print with Edge")
    def test_pdf_from_edge(self):
        r = self.get(f"/export/package/{self.pid}.pdf?notes=1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertTrue(r.data.startswith(b"%PDF"))
        self.assertIn("radar-package-", r.headers["Content-Disposition"])


if __name__ == "__main__":
    unittest.main()
