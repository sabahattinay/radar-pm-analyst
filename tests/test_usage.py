import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, store, sync
from preflight.server import API_KEY, app


def fake(n=250):
    return FakeJira(boards={11: {"name": "DEMO", "project": "DEMO", "issues": [raw_issue(f"DEMO-{i}") for i in range(1, n + 1)]}},
                    sprints={11: [{"id": 8, "name": "DEMO Sprint 8", "state": "active"}]})


class UsageTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(fake())
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO"}]))

    def test_every_request_of_a_sync_is_counted(self):
        sync.run_now()
        run = store.usage_summary()["runs"][0]
        self.assertEqual(run["calls"], len(self.fake.calls))  # nothing escapes the counter
        # 1 sprint list + 2 board filter + 3 pages (100+100+50)
        self.assertEqual(run["calls"], 6)
        self.assertTrue(run["full"])
        self.assertEqual(run["items"], 250)
        self.assertGreater(run["bytes"], 0)
        st = sync.status()
        self.assertIn("6 requests", st["message"])
        self.assertEqual(st["last_run"]["calls"], 6)

    def test_breakdown_by_purpose_and_kind(self):
        sync.run_now()
        self.fake.single["DEMO-1"] = raw_issue("DEMO-1")
        sync.fetch_details("DEMO-1")
        today = store.usage_summary()["today"]
        purposes = {x["purpose"]: x["calls"] for x in today["by_purpose"]}
        self.assertEqual(purposes, {"Sync": 6, "Issue opened": 1})
        kinds = {x["kind"]: x["calls"] for x in today["by_kind"]}
        self.assertEqual(kinds["Issue list (board)"], 3)
        self.assertEqual(kinds["Board filter"], 2)
        self.assertEqual(kinds["Issue details"], 1)
        self.assertEqual(today["calls"], 7)

    def test_incremental_sync_is_small(self):
        sync.run_now()
        self.fake.boards[11]["issues"] = [raw_issue("DEMO-1", "değişti")]
        sync.run_now()
        run = store.usage_summary()["runs"][0]
        # sprint list + 1 page + 1 changed sub-task scan (board filter was already read today)
        self.assertEqual((run["calls"], run["full"], run["items"]), (3, False, 1))

    def test_failed_sync_is_recorded_with_its_requests(self):
        config.set_token("expired")
        with self.assertRaises(jira.JiraError):
            sync.run_now()
        run = store.usage_summary()["runs"][0]
        self.assertEqual(run["calls"], 1)
        self.assertIn("401", run["error"])
        self.assertEqual(store.usage_summary()["daily"][0]["errors"], 1)

    def test_settings_requests_are_labelled(self):
        c = app.test_client()
        c.post("/api/jira/test", json={}, headers={"X-PF": "1", "X-PF-Key": API_KEY}, base_url="http://127.0.0.1:5180")
        r = c.get("/api/usage", headers={"X-PF-Key": API_KEY}, base_url="http://127.0.0.1:5180").get_json()["usage"]
        self.assertEqual(r["today"]["by_purpose"], [{"purpose": "Settings", "calls": 1, "bytes": r["today"]["bytes"]}])

    def test_kind_of(self):
        self.assertEqual(jira.kind_of("/rest/agile/1.0/board/5/issue"), "Issue list (board)")
        self.assertEqual(jira.kind_of("/rest/agile/1.0/board/5"), "Board info")
        self.assertEqual(jira.kind_of("/rest/api/2/search"), "Search (JQL)")
        self.assertEqual(jira.kind_of("/rest/api/2/issue/DEMO-1"), "Issue details")


if __name__ == "__main__":
    unittest.main()
