import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, store, sync


def sub(key, itype, status, cat, summary="alt", parent=None, assignee=None):
    f = {"summary": summary, "issuetype": {"name": itype}, "status": {"name": status, "statusCategory": {"key": cat}}}
    if parent:
        f["parent"] = {"key": parent}
    if assignee is not None:
        f["assignee"] = {"displayName": assignee}
    return {"key": key, "fields": f}


def story():
    s = raw_issue("APP-152", "Login timeout alert", status="Analysis", cat="indeterminate")
    s["fields"]["subtasks"] = [
        sub("APP-153", "Analysis Task", "Analysis", "indeterminate"),
        sub("APP-154", "Development Task", "Ready for QA Deployment", "indeterminate"),
        sub("APP-155", "Test Task", "To Do", "new"),
    ]
    return s


class SubtaskTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        old_dev = raw_issue("APP-90", "Eski dev task", itype="Development Task")
        old_dev["fields"]["parent"] = {"key": "APP-89"}
        self.fake = install_fake(FakeJira(boards={11: {"name": "DEMO", "project": "DEMO", "issues": [story()]}}, sprints={11: []}))
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO", "project": "DEMO"}]))

    def main_calls(self):
        return [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue" and q.get("fields") != sync.SUBTASK_FIELDS]

    def child_calls(self):
        return [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue" and q.get("fields") == sync.SUBTASK_FIELDS]

    def test_normalize_keeps_subtask_status(self):
        n = jira.normalize(story())
        self.assertEqual([(s["key"], s["type"], s["status"]) for s in n["subtasks"]],
                         [("APP-153", "Analysis Task", "Analysis"), ("APP-154", "Development Task", "Ready for QA Deployment"),
                          ("APP-155", "Test Task", "To Do")])
        self.assertNotIn("assignee", n["subtasks"][0])

    def test_hidden_types_are_not_requested_and_old_rows_pruned(self):
        # rows of hidden types from an older version: one plain, one the analyst put in a package
        store.upsert_issues([jira.normalize(raw_issue("APP-90", itype="Development Task")),
                             jira.normalize(raw_issue("APP-91", itype="Test Task"))])
        pid = store.create_package("P")
        store.add_to_package(pid, ["APP-91"])
        refreshed = raw_issue("APP-91", "Test task (güncel)", status="Done", cat="done", itype="Test Task")
        self.fake.search_routes = [("key in (APP-91)", [refreshed])]
        sync.run_now()
        self.assertIn('issuetype not in ("Development Task", "Security Task", "Test Task", "UAT Task")', self.main_calls()[0]["jql"])
        self.assertTrue(store.get_issue("APP-90")["missing"])          # pruned
        kept = store.get_issue("APP-91")
        self.assertEqual((kept["status"], kept["summary"]), ("Done", "Test task (güncel)"))  # kept and refreshed
        self.assertEqual(config.load()["hidden_synced"], ["Development Task", "Security Task", "Test Task", "UAT Task"])

    def test_incremental_sync_catches_subtask_changes(self):
        sync.run_now()
        self.assertEqual(self.child_calls(), [])  # full read: parents bring their sub-task lists
        # the dev task moves on; Jira does not mark the parent as updated, so the board query misses it
        moved = sub("APP-154", "Development Task", "Ready For Test", "indeterminate", parent="APP-152")
        self.fake.boards[11]["issues"] = [moved]
        sync.run_now()
        child = self.child_calls()[-1]
        self.assertTrue(child["jql"].startswith('issuetype in subTaskIssueTypes() AND updated >= "'))
        subs = {s["key"]: s["status"] for s in store.get_issue("APP-152")["subtasks"]}
        self.assertEqual(subs["APP-154"], "Ready For Test")
        self.assertEqual(subs["APP-155"], "To Do")

    def test_unhiding_a_type_reads_everything_once(self):
        sync.run_now()
        config.update(lambda c: c.update(hidden_types=["Security Task", "Test Task", "UAT Task"]))
        sync.run_now()
        last = self.main_calls()[-1]["jql"]
        self.assertTrue(last.startswith("updated >= -180d"))
        self.assertNotIn("Development Task", last)

    def test_panel_reads_subtasks_with_assignees(self):
        sync.run_now()
        self.fake.single["APP-152"] = story()
        self.fake.search_routes = [("parent = APP-152", [
            sub("APP-153", "Analysis Task", "Analysis", "indeterminate", assignee="JOHN SMITH"),
            sub("APP-154", "Development Task", "Ready for QA Deployment", "indeterminate", assignee="JANE DOE"),
            sub("APP-155", "Test Task", "To Do", "new", assignee=""),
        ])]
        sync.fetch_details("APP-152")
        subs = store.get_issue("APP-152")["subtasks"]
        self.assertEqual([s.get("assignee") for s in subs], ["JOHN SMITH", "JANE DOE", ""])
        q = [q for p, q in self.fake.calls if p == "/rest/api/2/search"][-1]
        self.assertEqual(q["fields"], "summary,status,issuetype,assignee")

    def test_html_entities_in_summaries(self):
        r = raw_issue("DEMO-6929", "Trip info verilerinin LOAD&amp;TRIM SHEET sekmesine aktarılması")
        r["fields"]["subtasks"] = [sub("DEMO-7000", "Development Task", "Done", "done", summary="A &amp; B")]
        n = jira.normalize(r)
        self.assertEqual(n["summary"], "Trip info verilerinin LOAD&TRIM SHEET sekmesine aktarılması")
        self.assertEqual(n["subtasks"][0]["summary"], "A & B")
        # rows stored by older versions are cleaned when read
        con = store._open()
        con.execute("INSERT INTO issues (key, summary, subtasks) VALUES ('DEMO-1', 'X &amp; Y', '[]')")
        con.commit()
        con.close()
        self.assertEqual(store.get_issue("DEMO-1")["summary"], "X & Y")
        self.assertEqual([i["summary"] for i in store.list_issues() if i["key"] == "DEMO-1"], ["X & Y"])

    def test_no_extra_request_without_subtasks(self):
        self.fake.boards[11]["issues"] = [raw_issue("DEMO-1")]
        sync.run_now()
        self.fake.single["DEMO-1"] = raw_issue("DEMO-1")
        sync.fetch_details("DEMO-1")
        self.assertFalse([p for p, q in self.fake.calls if p == "/rest/api/2/search"])


if __name__ == "__main__":
    unittest.main()
