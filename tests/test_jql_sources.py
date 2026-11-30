import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, store, sync
from preflight.server import API_KEY, app

EXCL = ' AND issuetype not in ("Development Task", "Security Task", "Test Task", "UAT Task")'


def fake():
    f = FakeJira(
        boards={11: {"name": "DEMO", "project": "DEMO", "issues": [
            raw_issue("DEMO-1", "Board'daki iş", sprint={"id": 8, "name": "DEMO Sprint 8", "state": "active"})]}},
        sprints={11: [{"id": 8, "name": "DEMO Sprint 8", "state": "active"}]},
    )
    f.filters[11] = {"id": "4401", "name": "DEMO board filtresi", "jql": "project = DEMO AND issuetype in (Story, Task) ORDER BY Rank"}
    bug = raw_issue("DEMO-2", "Sprinte eklenmemiş bug", status="Monitoring", itype="Defect")
    bug["fields"]["customfield_10104"] = None
    on_board_too = raw_issue("DEMO-1", "Board'daki iş")
    on_board_too["fields"]["customfield_10104"] = [{"id": 8, "name": "DEMO Sprint 8"}]
    f.search_issues = [on_board_too, bug, raw_issue("APP-9", "APP bug", itype="Defect")]
    return f


class JqlHelpers(unittest.TestCase):
    def test_with_window_drops_order_by(self):
        self.assertEqual(jira.with_window("project = DEMO ORDER BY Rank ASC", "updated >= -30d"),
                         "(project = DEMO) AND updated >= -30d")
        self.assertEqual(jira.with_window("project in (DEMO, APP)", None), "project in (DEMO, APP)")


class JqlSyncTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(fake())
        self.c = app.test_client()

    def post(self, url, body=None, method="post"):
        return getattr(self.c, method)(url, json=body or {}, headers={"X-PF": "1", "X-PF-Key": API_KEY}, base_url="http://127.0.0.1:5180")

    def test_board_filter_is_shown(self):
        r = self.post("/api/boards", {"link": "11"}).get_json()
        b = r["config"]["boards"][0]
        self.assertIn("issuetype in (Story, Task)", b["filter_jql"])
        self.assertEqual(b["filter_name"], "DEMO board filtresi")

    def test_unshared_filter_does_not_break_board_add(self):
        del self.fake.filters[11]
        r = self.post("/api/boards", {"link": "11"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["config"]["boards"][0]["filter_jql"], "")

    def test_jql_validation(self):
        self.assertEqual(self.post("/api/jql/test", {"jql": "project in (DEMO, APP)"}).get_json()["total"], 3)
        r = self.post("/api/jql", {"name": "Bozuk", "jql": "INVALID ="})
        self.assertEqual(r.status_code, 400)
        self.assertIn("JQL", r.get_json()["error"])
        self.assertEqual(config.load()["jql_sources"], [])

    def test_off_board_issues_and_sources(self):
        self.post("/api/boards", {"link": "11"})
        sid = None
        r = self.post("/api/jql", {"name": "Tüm DEMO/APP", "jql": "project in (DEMO, APP) ORDER BY created"})
        self.assertEqual(r.get_json()["total"], 3)
        sid = r.get_json()["config"]["jql_sources"][0]["id"]
        sync.run_now()
        by = {i["key"]: i for i in store.list_issues()}
        self.assertEqual(set(by), {"DEMO-1", "DEMO-2", "APP-9"})
        # DEMO-1 is on the board: the JQL pass must not wipe its board
        self.assertEqual(by["DEMO-1"]["board"], "DEMO")
        self.assertEqual(set(by["DEMO-1"]["sources"]), {"board:11", f"jql:{sid}"})
        # DEMO-2 only came through JQL; mapped to the DEMO board by project for filtering
        self.assertEqual(by["DEMO-2"]["sources"], [f"jql:{sid}"])
        self.assertEqual(by["DEMO-2"]["board"], "DEMO")
        self.assertEqual(by["DEMO-2"]["sprints"], [])
        self.assertIsNone(by["APP-9"]["board"])
        search = [q for p, q in self.fake.calls if p == "/rest/api/2/search" and q.get("maxResults") != "0"][-1]
        self.assertEqual(search["jql"], "(project in (DEMO, APP)) AND updated >= -180d" + EXCL)
        self.assertIn("customfield_10104", search["fields"])

    def test_removing_sources(self):
        self.post("/api/boards", {"link": "11"})
        sid = self.post("/api/jql", {"name": "Q", "jql": "project = DEMO"}).get_json()["config"]["jql_sources"][0]["id"]
        sync.run_now()
        self.post(f"/api/jql/{sid}", method="delete")
        self.assertFalse(store.has_source(f"jql:{sid}"))
        self.assertEqual(store.get_issue("DEMO-1")["sources"], ["board:11"])
        self.post("/api/boards/11", method="delete")
        self.assertEqual(store.get_issue("DEMO-1")["sources"], [])

    def test_jql_only_sync_and_incremental(self):
        self.post("/api/jql", {"name": "Q", "jql": "project = DEMO"})
        sync.run_now()  # no boards: JQL alone is enough
        sync.run_now()
        last = [q for p, q in self.fake.calls if p == "/rest/api/2/search"][-1]
        self.assertTrue(last["jql"].startswith('(project = DEMO) AND updated >= "'))

    def test_old_data_without_sources_is_read_in_full(self):
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO", "last_sync": "2026-11-27 10:00:00"}]))
        sync.run_now()
        q = [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue"][0]
        self.assertEqual(q["jql"], "updated >= -180d" + EXCL)


if __name__ == "__main__":
    unittest.main()
