import json
import os
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import jira, launcher, store
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"


class PartialListTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        items = []
        for n in range(1, 51):
            r = raw_issue(f"DEMO-{n}", f"İş {n}")
            r["fields"]["assignee"] = {"displayName": "JANE DOE (Operations Solutions Group (Ground Solutions) - Consultant)"}
            r["fields"]["subtasks"] = [{"key": f"DEMO-{n}00", "fields": {"summary": "uzun alt görev özeti " * 5,
                                                                         "issuetype": {"name": "Development Task"},
                                                                         "status": {"name": "Ready For Test", "statusCategory": {"key": "indeterminate"}}}}]
            items.append(jira.normalize(r))
        store.upsert_issues(items)
        self.c = app.test_client()
        self.h = {"X-PF-Key": API_KEY}

    def test_subset_of_keys(self):
        store.add_note("DEMO-3", "not")
        store.add_note("APP-9", "henüz çekilmedi")  # placeholder issue
        r = self.c.get("/api/issues?keys=DEMO-3,APP-9", headers=self.h, base_url=BASE).get_json()["issues"]
        by = {i["key"]: i for i in r}
        self.assertEqual(set(by), {"DEMO-3", "APP-9"})
        self.assertEqual(by["DEMO-3"]["notes"], 1)
        self.assertTrue(by["APP-9"]["missing"])
        self.assertEqual(self.c.get("/api/issues?keys=", headers=self.h, base_url=BASE).get_json()["issues"], [])

    def test_bad_keys_rejected(self):
        self.assertEqual(self.c.get("/api/issues?keys=DEMO-1,drop table", headers=self.h, base_url=BASE).status_code, 400)

    def test_list_is_light(self):
        full = self.c.get("/api/issues", headers=self.h, base_url=BASE).get_json()["issues"]
        one = full[0]
        self.assertEqual(set(one["subtasks"][0]), {"key", "type", "status", "status_cat"})  # no summary/assignee
        self.assertNotIn("description", one)
        self.assertIn("parent", one)  # a short key; the Board uses it to leave sub-tasks out
        # the panel still gets everything
        self.assertIn("uzun alt görev", store.get_issue(one["key"])["subtasks"][0]["summary"])
        one_size = len(json.dumps(self.c.get("/api/issues?keys=DEMO-1", headers=self.h, base_url=BASE).get_json()))
        all_size = len(json.dumps(full))
        self.assertLess(one_size * 20, all_size)  # refreshing one row costs a small fraction of the list


class WebviewArgsTests(unittest.TestCase):
    def test_gpu_disabled_by_default_and_overridable(self):
        os.environ.pop("PREFLIGHT_WEBVIEW_ARGS", None)
        self.assertIn("--disable-gpu", launcher._webview_args())
        self.assertIn("--in-process-gpu", launcher._webview_args())
        os.environ["PREFLIGHT_WEBVIEW_ARGS"] = ""
        try:
            self.assertEqual(launcher._webview_args(), "")
        finally:
            os.environ.pop("PREFLIGHT_WEBVIEW_ARGS", None)


if __name__ == "__main__":
    unittest.main()
