"""Hidden issues (one by one) and hide rules: they leave the cache and every sync drops them."""
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, store, sync
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"


def board_issues():
    rejected = raw_issue("DEMO-4", "Reddedilen iş", status="Rejected", cat="done")
    labelled = raw_issue("DEMO-5", "Etiketli iş")
    labelled["fields"]["labels"] = ["eski-proje"]
    return [raw_issue("DEMO-1", "Ana iş"), raw_issue("DEMO-3", "İstenmeyen iş"), rejected, labelled]


class HiddenTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(FakeJira(boards={11: {"name": "DEMO", "project": "DEMO", "issues": board_issues()}}, sprints={11: []}))
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO"}]))
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}
        sync.run_now()

    def post(self, path, data):
        return self.c.post(path, json=data, headers=self.h, base_url=BASE)

    def board_jql(self):
        return [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue" and q.get("fields") != sync.SUBTASK_FIELDS][-1]["jql"]

    def test_hidden_issue_leaves_cache_and_stays_out(self):
        r = self.post("/api/hidden", {"hide": [{"key": "demo-3", "summary": "İstenmeyen iş"}]}).get_json()
        self.assertEqual(r["removed"], ["DEMO-3"])
        self.assertEqual([h["key"] for h in r["config"]["hidden_keys"]], ["DEMO-3"])
        self.assertTrue(store.get_issue("DEMO-3")["missing"])
        sync.run_now()  # Jira still sends it: it is dropped, and the key is not put into the JQL
        self.assertTrue(store.get_issue("DEMO-3")["missing"])
        self.assertNotIn("DEMO-3", self.board_jql())
        bad = self.post("/api/issues/fetch", {"keys": ["DEMO-3"]})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("hidden", bad.get_json()["error"])

    def test_issue_with_own_data_is_kept_but_not_refreshed(self):
        pid = store.create_package("5 Aralık")
        store.add_to_package(pid, ["DEMO-3"])
        r = self.post("/api/hidden", {"hide": [{"key": "DEMO-3"}]}).get_json()
        self.assertEqual((r["removed"], r["kept"]), ([], ["DEMO-3"]))
        self.fake.boards[11]["issues"][1]["fields"]["summary"] = "Jira'da değişti"
        sync.run_now()
        self.assertEqual(store.get_issue("DEMO-3")["summary"], "İstenmeyen iş")

    def test_unhide_reads_the_issue_again(self):
        self.post("/api/hidden", {"hide": [{"key": "DEMO-3"}]})
        self.fake.boards[11]["issues"] = [i for i in self.fake.boards[11]["issues"] if i["key"] != "DEMO-3"]  # unchanged: not in the window
        self.fake.search_routes = [("key in (DEMO-3)", [raw_issue("DEMO-3", "İstenmeyen iş")])]
        r = self.post("/api/hidden", {"unhide": ["DEMO-3"]}).get_json()
        self.assertEqual(r["config"]["hidden_keys"], [])
        self.assertEqual(r["config"]["refetch_keys"], ["DEMO-3"])
        sync.run_now()
        self.assertFalse(store.get_issue("DEMO-3").get("missing"))
        self.assertEqual(config.load()["refetch_keys"], [])

    def test_local_items_and_bad_keys_cannot_be_hidden(self):
        self.assertEqual(self.post("/api/hidden", {"hide": [{"key": "LOCAL-1"}]}).status_code, 400)
        self.assertEqual(self.post("/api/hidden", {"hide": [{"key": "not a key"}]}).status_code, 400)
        self.assertEqual(self.post("/api/hidden", {"hide": "DEMO-1"}).status_code, 400)

    def test_rules_go_to_jira_and_prune_the_cache(self):
        rules = [{"field": "status", "value": " Rejected "}, {"field": "label", "value": "eski-proje"},
                 {"field": "resolution", "value": "Won't Do"}, {"field": "status", "value": "rejected"}]
        r = self.post("/api/settings", {"hide_rules": rules}).get_json()
        self.assertEqual(r["config"]["hide_rules"], [{"field": "status", "value": "Rejected"}, {"field": "label", "value": "eski-proje"},
                                                     {"field": "resolution", "value": "Won't Do"}])
        self.assertTrue(store.get_issue("DEMO-4")["missing"])  # pruned when the rule is saved
        self.assertTrue(store.get_issue("DEMO-5")["missing"])
        self.assertFalse(store.get_issue("DEMO-1").get("missing"))
        sync.run_now()
        jql = self.board_jql()
        self.assertIn('status not in ("Rejected")', jql)
        self.assertIn('(labels is EMPTY OR labels not in ("eski-proje"))', jql)
        self.assertIn('(resolution is EMPTY OR resolution not in ("Won\'t Do"))', jql)
        self.assertTrue(store.get_issue("DEMO-4")["missing"])  # the fake ignores JQL: the local check drops it too

    def test_removing_a_rule_reads_everything_once(self):
        self.post("/api/settings", {"hide_rules": [{"field": "status", "value": "Rejected"}]})
        sync.run_now()
        self.assertTrue(self.board_jql().startswith('updated >= "'))  # incremental
        self.post("/api/settings", {"hide_rules": []})
        sync.run_now()
        self.assertTrue(self.board_jql().startswith("updated >= -180d"))  # full, without the rule
        self.assertNotIn("Rejected", self.board_jql())
        self.assertFalse(store.get_issue("DEMO-4").get("missing"))

    def test_bad_rules(self):
        for bad in ("x", [{"field": "summary", "value": "a"}], [{"field": "status", "value": ""}], [{"field": "status", "value": 'a"b'}]):
            self.assertEqual(self.post("/api/settings", {"hide_rules": bad}).status_code, 400, bad)


if __name__ == "__main__":
    unittest.main()
