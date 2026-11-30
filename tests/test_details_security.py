import os
import sqlite3
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

import preflight
from preflight import config, jira, store, sync
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"
EXCL = ' AND issuetype not in ("Development Task", "Security Task", "Test Task", "UAT Task")'


def fake():
    big = raw_issue("DEMO-1", "Açıklamalı iş")
    big["fields"]["description"] = "h3. Kabul kriterleri\n* Tablette görünür\n" + "x" * 70_000
    hidden = raw_issue("DEMO-2", "UAT görevi", itype="UAT Task")
    hidden["fields"]["description"] = "gizli tipin uzun açıklaması"
    other = raw_issue("DEMO-3", "Kargo talebi")
    other["fields"]["description"] = "Kargo entegrasyonu için DOMESTIC alanı"
    f = FakeJira(boards={11: {"name": "DEMO", "project": "DEMO", "issues": [big, hidden, other]}}, sprints={11: []})
    detail = raw_issue("DEMO-1")
    detail["fields"]["description"] = "güncel açıklama"
    detail["fields"]["comment"] = {"total": 2, "comments": [
        {"id": "10", "author": {"displayName": "John Smith"}, "body": "<script>alert(1)</script> ilk", "created": "2026-11-20T10:00:00.000+0300"},
        {"id": "11", "author": {"displayName": "Ali Kaya"}, "body": "y" * 30_000, "created": "2026-11-21T10:00:00.000+0300"},
    ]}
    detail["fields"]["attachment"] = [{"id": "500", "filename": "ekran.png", "size": 2048, "mimeType": "image/png",
                                       "author": {"displayName": "John Smith"}, "created": "2026-11-20T10:00:00.000+0300",
                                       "content": "https://jira.example.com/secure/attachment/500/ekran.png"}]
    f.single["DEMO-1"] = detail
    return f


class SecurityTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(fake())
        self.c = app.test_client()

    def test_reads_need_the_key(self):
        self.assertEqual(self.c.get("/api/issues", base_url=BASE).status_code, 403)
        self.assertEqual(self.c.get("/api/issues", headers={"X-PF-Key": "wrong"}, base_url=BASE).status_code, 403)
        self.assertEqual(self.c.get("/api/issues", headers={"X-PF-Key": API_KEY}, base_url=BASE).status_code, 200)
        self.assertEqual(self.c.get("/api/health", base_url=BASE).status_code, 200)  # launcher probe stays open

    def test_report_needs_key_in_url(self):
        pid = store.create_package("P")
        self.assertEqual(self.c.get(f"/report/package/{pid}", base_url=BASE).status_code, 403)
        self.assertEqual(self.c.get(f"/report/package/{pid}?k={API_KEY}", base_url=BASE).status_code, 200)

    def test_index_carries_key_and_csp(self):
        r = self.c.get("/", base_url=BASE)
        self.assertIn(API_KEY, r.get_data(as_text=True))
        self.assertNotIn("__PF_KEY__", r.get_data(as_text=True))
        csp = r.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-eval", csp)


class DetailTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(fake())
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO"}]))
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def test_description_synced_cut_and_hidden_types_slim(self):
        sync.run_now()
        i1 = store.get_issue("DEMO-1")
        self.assertTrue(i1["description"].startswith("h3. Kabul kriterleri"))
        self.assertLess(len(i1["description"]), store.DESC_MAX + 200)
        self.assertIn("text shortened", i1["description"])
        # UAT Task is hidden by default: not stored at all (it is not in a package and has no notes)
        self.assertTrue(store.get_issue("DEMO-2")["missing"])
        listed = {i["key"]: i for i in store.list_issues()}
        self.assertNotIn("description", listed["DEMO-1"])  # the list stays light
        self.assertEqual(listed["DEMO-1"]["parent"], "")  # parent stays in the list: the Board shows main issues only

    def test_description_search(self):
        sync.run_now()
        r = self.c.get("/api/search?q=domestic", headers=self.h, base_url=BASE).get_json()
        self.assertEqual(r["keys"], ["DEMO-3"])

    def test_details_fetch_and_fallback(self):
        sync.run_now()
        r = self.c.post("/api/issues/DEMO-1/details", json={}, headers=self.h, base_url=BASE).get_json()
        i = r["issue"]
        self.assertEqual(r["warning"], "")
        self.assertEqual(i["description"], "güncel açıklama")
        self.assertEqual([c["author"] for c in i["comments"]], ["John Smith", "Ali Kaya"])
        self.assertLess(len(i["comments"][1]["body"]), store.COMMENT_MAX + 200)
        self.assertEqual(i["attachments"][0]["filename"], "ekran.png")
        self.assertEqual(i["comment_total"], 2)
        # Jira unreachable: cached copy comes back with a warning
        config.set_token("expired")
        r = self.c.post("/api/issues/DEMO-1/details", json={}, headers=self.h, base_url=BASE).get_json()
        self.assertIn("401", r["warning"])
        self.assertEqual(len(r["issue"]["comments"]), 2)

    def test_storage_stats_and_clear(self):
        sync.run_now()
        sync.fetch_details("DEMO-1")
        st = store.storage_stats()
        self.assertEqual(st["comments"], 2)
        self.assertGreater(st["db_bytes"], 0)
        store.clear_cache()
        st = store.storage_stats()
        self.assertEqual((st["comments"], st["attachments"], st["detail_issues"]), (0, 0, 0))
        self.assertTrue(store.get_issue("DEMO-1")["description"])  # descriptions are not cache

    def test_hidden_types_setting(self):
        r = self.c.post("/api/settings", json={"hidden_types": ["Sub-task", " Test Task ", "Sub-task"]}, headers=self.h, base_url=BASE)
        self.assertEqual(r.get_json()["config"]["hidden_types"], ["Sub-task", "Test Task"])
        self.assertEqual(self.c.post("/api/settings", json={"hidden_types": "x"}, headers=self.h, base_url=BASE).status_code, 400)

    def test_saved_views(self):
        view = {"name": " Sprint 8 açık bug'lar ", "filter": {"q": "", "board": "all", "cat": "all", "m": {"type": ["Defect"], "resolution": ["__none__"]}}}
        r = self.c.post("/api/settings", json={"views": [view]}, headers=self.h, base_url=BASE).get_json()
        self.assertEqual(r["config"]["views"][0]["name"], "Sprint 8 açık bug'lar")
        self.assertEqual(r["config"]["views"][0]["filter"]["m"]["type"], ["Defect"])
        bad = self.c.post("/api/settings", json={"views": [{"name": "", "filter": {}}]}, headers=self.h, base_url=BASE)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(len(config.load()["views"]), 1)

    def test_first_sync_after_upgrade_is_full(self):
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO", "last_sync": "2026-11-27 10:00:00"}]))
        store.upsert_issues([jira.normalize(raw_issue("DEMO-1"))], source="board:11")
        sync.run_now()
        main = lambda: [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue" and q.get("fields") != sync.SUBTASK_FIELDS]  # noqa: E731
        self.assertEqual(main()[0]["jql"], "updated >= -180d" + EXCL)
        sync.run_now()
        self.assertTrue(main()[-1]["jql"].startswith('updated >= "'))


class MigrationTests(unittest.TestCase):
    def test_old_database_gets_description_column(self):
        helpers.reset()
        con = sqlite3.connect(preflight.DB_FILE)
        con.execute("CREATE TABLE issues (key TEXT PRIMARY KEY, project TEXT, board_id INTEGER, board TEXT, summary TEXT, "
                    "type TEXT, status TEXT, status_cat TEXT, priority TEXT, assignee TEXT, reporter TEXT, sprint TEXT, "
                    "sprints TEXT DEFAULT '[]', created TEXT, updated TEXT, resolution TEXT, jira_labels TEXT DEFAULT '[]', "
                    "fix_versions TEXT DEFAULT '[]', parent TEXT, synced_at TEXT)")
        con.execute("INSERT INTO issues (key, summary) VALUES ('DEMO-5', 'eski')")
        con.commit()
        con.close()
        self.assertEqual(store.get_issue("DEMO-5")["summary"], "eski")
        store.upsert_issues([jira.normalize(raw_issue("DEMO-5", "yeni"))])
        self.assertEqual(store.get_issue("DEMO-5")["summary"], "yeni")
        self.assertTrue(os.path.exists(preflight.DB_FILE))


if __name__ == "__main__":
    unittest.main()
