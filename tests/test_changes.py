"""What changed since the last sync: changes recorded when a sync overwrites issues (no extra Jira request)."""
import unittest

from tests import helpers

from preflight import config, store
from preflight.server import API_KEY, app


def item(key, status="Analysis", assignee="Alex", updated="2026-11-29T10:00", subtasks=None, sprint="Sprint 8", **kw):
    d = {"key": key, "summary": kw.pop("summary", "Login timeout alert"), "type": kw.pop("type", "Story"), "status": status,
         "status_cat": "indeterminate", "assignee": assignee, "updated": updated, "sprint": sprint,
         "subtasks": subtasks or []}
    d.update(kw)
    return d


def dev(status):
    return [{"key": "DEMO-11", "type": "Development Task", "status": status}]


class Changes(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}
        # first sync of the board: everything is new, but that is not news
        store.upsert_issues([item("DEMO-1", subtasks=dev("Development")), item("DEMO-2")], source="board:1")

    def call(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body or {}, headers=self.h, base_url="http://127.0.0.1:5180")

    def fields(self):
        return sorted((c["issue_key"], c["field"], c["old"], c["new"]) for c in store.list_changes())

    def test_first_sync_records_nothing(self):
        self.assertEqual(store.list_changes(), [])

    def test_status_assignee_new_and_subtask(self):
        store.upsert_issues([item("DEMO-1", status="Ready For Test", updated="2026-11-30T09:00", subtasks=dev("Ready For Test")),
                             item("DEMO-2", assignee="Ali", updated="2026-11-30T09:05"),
                             item("DEMO-3", status="To Do", updated="2026-11-30T09:10")], source="board:1")
        self.assertEqual(self.fields(), [
            ("DEMO-1", "status", "Analysis", "Ready For Test"),
            ("DEMO-1", "subtask", "Development", "Ready For Test"),
            ("DEMO-2", "assignee", "Alex", "Ali"),
            ("DEMO-3", "new", "", "To Do"),
        ])
        sub = [c for c in store.list_changes() if c["field"] == "subtask"][0]
        self.assertEqual((sub["sub_key"], sub["sub_type"]), ("DEMO-11", "Development Task"))
        self.assertEqual(sub["summary"], "Login timeout alert")

    def test_same_issue_through_another_source_is_not_news(self):
        # a JQL source reading the same issue with a different sprint text and an unchanged 'updated'
        store.upsert_issues([item("DEMO-1", sprint="", subtasks=dev("Development"))], source="jql:7")
        self.assertEqual(store.list_changes(), [])
        # first sync of that JQL source: its issues are not "new" either
        store.upsert_issues([item("DEMO-9")], source="jql:8")
        self.assertEqual(store.list_changes(), [])

    def test_other_update_and_subtask_scan(self):
        store.upsert_issues([item("DEMO-2", updated="2026-11-30T11:00")], source="board:1")  # e.g. a comment
        store.patch_subtasks([{"parent": "DEMO-1", "key": "DEMO-11", "type": "Development Task", "status": "Ready For QA Deployment"}])
        self.assertEqual(self.fields(), [("DEMO-1", "subtask", "Development", "Ready For QA Deployment"),
                                         ("DEMO-2", "updated", "", "")])

    def test_seen_counter_and_packages(self):
        pid = store.create_package("5 December Release")
        store.add_to_package(pid, ["DEMO-1"])
        store.upsert_issues([item("DEMO-1", status="Test", updated="2026-11-30T09:00", subtasks=dev("Development")),
                             item("DEMO-2", status="Test", updated="2026-11-30T09:00")], source="board:1")
        self.assertEqual(self.call("get", "/api/state").get_json()["changes_new"], 2)  # issues, not rows
        r = self.call("get", "/api/changes?days=7").get_json()
        self.assertEqual({c["issue_key"]: c["packages"] for c in r["changes"]}, {"DEMO-1": [pid], "DEMO-2": []})
        self.assertEqual(self.call("post", "/api/changes/seen").status_code, 200)
        self.assertEqual(self.call("get", "/api/state").get_json()["changes_new"], 0)
        self.assertTrue(config.load()["changes_seen"])
        self.assertEqual(self.call("get", "/api/changes?days=abc").status_code, 200)

    def test_old_changes_are_pruned(self):
        with store.connect() as con:
            con.execute("INSERT INTO issue_changes (issue_key, at, field) VALUES ('DEMO-1', '2020-01-01 10:00:00', 'status')")
        store.upsert_issues([item("DEMO-2")], source="board:1")
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM issue_changes").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
