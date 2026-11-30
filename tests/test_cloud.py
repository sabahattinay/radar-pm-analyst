"""Connection types: Jira Server / Data Center (PAT, Bearer) and Jira Cloud (e-mail + API token, Basic).

The fake Jira imitates what differs on Cloud: Basic auth, /rest/api/2/search answers 410 (removed),
/rest/api/2/search/jql pages with nextPageToken and gives no total, /myself has no user name.
"""
import base64
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, store, sync
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"


def fake(auth):
    f = FakeJira(auth=auth, boards={11: {"name": "DEMO", "project": "DEMO", "issues": [
        raw_issue("DEMO-1", "Checkout summary", sprint={"id": 8, "name": "DEMO Sprint 8", "state": "active"})]}},
        sprints={11: [{"id": 8, "name": "DEMO Sprint 8", "state": "active"}]})
    f.search_issues = [raw_issue(f"APP-{n}", f"Bug {n}", itype="Bug") for n in range(1, 251)]
    return f


class Api:
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()

    def post(self, url, body=None):
        return self.c.post(url, json=body or {}, headers={"X-PF": "1", "X-PF-Key": API_KEY}, base_url=BASE)


class Defaults(Api, unittest.TestCase):
    def test_no_address_means_no_request(self):
        config.update(lambda c: c["jira"].update(base_url=""))
        config.set_token("secret")
        r = self.post("/api/jira/test")
        self.assertEqual(r.status_code, 400)
        self.assertIn("No Jira address", r.get_json()["error"])

    def test_cloud_needs_email(self):
        with self.assertRaises(jira.JiraError) as e:
            jira.Jira("https://acme.atlassian.net", "tok", auth="cloud")
        self.assertIn("e-mail", str(e.exception))

    def test_cloud_url_and_board_links(self):
        self.assertTrue(jira.is_cloud_url("https://acme.atlassian.net/"))
        self.assertFalse(jira.is_cloud_url("https://jira.example.com"))
        self.assertFalse(jira.is_cloud_url("https://atlassian.net.evil.example"))
        self.assertEqual(jira.board_id_from("https://acme.atlassian.net/jira/software/projects/APP/boards/12"), 12)
        self.assertEqual(jira.board_id_from("https://acme.atlassian.net/jira/software/c/projects/APP/boards/7/backlog"), 7)


class SettingsApi(Api, unittest.TestCase):
    def test_connection_type_and_email_are_saved_token_is_not_returned(self):
        r = self.post("/api/settings", {"jira": {"base_url": "https://acme.atlassian.net/", "auth": "cloud",
                                                 "email": " analyst@example.com "}, "token": "api-token"})
        j = r.get_json()["config"]["jira"]
        self.assertEqual((j["base_url"], j["auth"], j["email"], j["token_set"]),
                         ("https://acme.atlassian.net", "cloud", "analyst@example.com", True))
        self.assertNotIn("token", j)
        self.assertNotIn("api-token", r.get_data(as_text=True))

    def test_bad_values_are_refused(self):
        self.assertEqual(self.post("/api/settings", {"jira": {"auth": "oauth"}}).status_code, 400)
        self.assertEqual(self.post("/api/settings", {"jira": {"email": "not an e-mail"}}).status_code, 400)
        self.assertEqual(config.load()["jira"]["auth"], "server")


class BothModes:
    AUTH = None

    def setUp(self):
        super().setUp()
        self.fake = install_fake(fake(self.AUTH))

    def paths(self):
        return [p for p, _q in self.fake.calls]

    def test_connection_test(self):
        r = self.post("/api/jira/test").get_json()
        self.assertEqual(r["name"], "Jane Doe")
        self.assertEqual(r["user"], "analyst@example.com" if self.AUTH == "cloud" else "jane.doe")

    def test_board_and_jql_sync(self):
        self.post("/api/boards", {"link": "11"})
        self.assertEqual(self.post("/api/jql", {"name": "Bugs", "jql": "project = APP AND issuetype = Bug"}).status_code, 200)
        sync.run_now()
        self.assertEqual(store.get_issue("DEMO-1")["sprint"], "DEMO Sprint 8")   # agile board API, same on both
        self.assertIsNotNone(store.get_issue("APP-250"))                           # every search page was read
        self.assertIsNotNone(store.get_issue("APP-1"))

    def test_jql_count_and_invalid_jql(self):
        self.assertEqual(self.post("/api/jql/test", {"jql": "project = APP"}).get_json()["total"], 250)
        r = self.post("/api/jql/test", {"jql": "INVALID ="})
        self.assertEqual(r.status_code, 400)
        self.assertIn("JQL", r.get_json()["error"])

    def test_wrong_token(self):
        config.set_token("wrong")
        r = self.post("/api/jira/test")
        self.assertEqual(r.status_code, 400)
        self.assertIn("(401)", r.get_json()["error"])


class ServerMode(BothModes, Api, unittest.TestCase):
    AUTH = "server"

    def test_bearer_and_classic_search(self):
        self.post("/api/jql/test", {"jql": "project = APP"})
        self.assertIn("/rest/api/2/search", self.paths())
        self.assertNotIn("/rest/api/2/search/jql", self.paths())
        self.assertEqual(self.fake.expected_auth(), "Bearer secret")


class CloudMode(BothModes, Api, unittest.TestCase):
    AUTH = "cloud"

    def test_basic_auth_header(self):
        want = "Basic " + base64.b64encode(b"analyst@example.com:secret").decode()
        self.assertEqual(jira.Jira("https://acme.atlassian.net", "secret", auth="cloud",
                                   email="analyst@example.com")._auth_header(), want)

    def test_never_uses_the_removed_search(self):
        self.post("/api/jql", {"name": "Bugs", "jql": "project = APP"})
        sync.run_now()
        self.assertNotIn("/rest/api/2/search", self.paths())
        jql_calls = [q for p, q in self.fake.calls if p == "/rest/api/2/search/jql"]
        self.assertTrue(any(q.get("nextPageToken") for q in jql_calls))   # token paging, not startAt
        self.assertFalse(any("startAt" in q for q in jql_calls))

    def test_count_is_a_lower_bound_after_the_page_limit(self):
        self.fake.cloud_page_cap = 40      # Jira returns fewer ids per page than asked
        n = sync.client(purpose="Settings").count("project = APP")
        self.assertEqual(n, 40 * jira.CLOUD_COUNT_PAGES)
        self.assertEqual(sum(1 for p in self.paths() if p == "/rest/api/2/search/jql"), jira.CLOUD_COUNT_PAGES)

    def test_issue_details_and_subtasks(self):
        first = raw_issue("APP-1", "Bug 1")
        first["fields"]["comment"] = {"total": 1, "comments": [
            {"id": "1", "author": {"displayName": "Ali Kaya"}, "body": "Checked on TEST", "created": "2026-11-25T10:12:00.000+0000"}]}
        self.fake.single["APP-1"] = first
        store.upsert_issues([jira.normalize(first)])
        r = self.post("/api/issues/APP-1/details").get_json()
        self.assertEqual([c["author"] for c in r["issue"]["comments"]], ["Ali Kaya"])
        self.assertIn("/rest/api/2/issue/APP-1", self.paths())


if __name__ == "__main__":
    unittest.main()
