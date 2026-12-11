import json
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, report, store, sync
from preflight.server import API_KEY, app


def fake_two_boards():
    return FakeJira(
        boards={
            11: {"name": "DEMO Board", "project": "DEMO", "issues": [
                raw_issue(f"DEMO-{n}", f"İş {n}", sprint={"id": 8, "name": "DEMO Sprint 8", "state": "active"},
                          closed=[{"id": 7, "name": "DEMO Sprint 7"}]) for n in range(1, 251)]},
            22: {"name": "APP Board", "project": "APP", "type": "kanban", "issues": [
                raw_issue("APP-5", "Bildirim", status="Done", cat="done", itype="Defect")]},
        },
        sprints={11: [{"id": 8, "name": "DEMO Sprint 8", "state": "active", "startDate": "2026-11-17"},
                      {"id": 7, "name": "DEMO Sprint 7", "state": "closed", "startDate": "2026-11-03"}]},
    )


class JiraParsing(unittest.TestCase):
    def test_board_id_from_links(self):
        self.assertEqual(jira.board_id_from("https://jira.example.com/secure/RapidBoard.jspa?rapidView=1234&projectKey=DEMO"), 1234)
        self.assertEqual(jira.board_id_from("https://jira.example.com/jira/software/projects/APP/boards/77"), 77)
        self.assertEqual(jira.board_id_from(" 42 "), 42)
        self.assertIsNone(jira.board_id_from("https://jira.example.com/browse/DEMO-1"))

    def test_normalize_sprints_and_fields(self):
        r = raw_issue("DEMO-1", sprint={"id": 8, "name": "Sprint 8"}, closed=[{"id": 6, "name": "Sprint 6"}, {"id": 7, "name": "Sprint 7"}])
        n = jira.normalize(r, {"id": 11, "name": "DEMO Board"})
        self.assertEqual(n["sprint"], "Sprint 8")
        self.assertEqual(n["sprints"], ["Sprint 6", "Sprint 7", "Sprint 8"])
        self.assertEqual(n["assignee"], "Ali Kaya")
        self.assertEqual(n["status_cat"], "indeterminate")
        self.assertEqual(n["fix_versions"], ["3.42"])

    def test_normalize_legacy_sprint_strings(self):
        r = raw_issue("DEMO-2")
        r["fields"]["customfield_10104"] = ["com.atlassian.greenhopper.service.sprint.Sprint@1[id=9,rapidViewId=11,state=CLOSED,name=DEMO Sprint 5,startDate=...]"]
        n = jira.normalize(r, None, "customfield_10104")
        self.assertEqual(n["sprints"], ["DEMO Sprint 5"])
        self.assertEqual(n["sprint"], "DEMO Sprint 5")


class SyncTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(fake_two_boards())
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO Board", "project": "DEMO"},
                                                 {"id": 22, "name": "APP Board", "project": "APP"}]))

    def test_full_sync_paginates_and_handles_kanban(self):
        sync.run_now()
        issues = store.list_issues()
        self.assertEqual(len(issues), 251)
        pages = [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/11/issue"]
        self.assertEqual(len(pages), 3)  # 100 + 100 + 50
        self.assertEqual(pages[0]["jql"], 'updated >= -180d AND issuetype not in ("Development Task", "Security Task", "Test Task", "UAT Task")')
        self.assertEqual({s["name"] for s in store.sprints()}, {"DEMO Sprint 8", "DEMO Sprint 7"})
        app = next(i for i in issues if i["key"] == "APP-5")
        self.assertEqual(app["board"], "APP Board")
        self.assertEqual(app["status_cat"], "done")

    def test_incremental_sync_uses_last_sync(self):
        sync.run_now()
        sync.run_now()
        last = [q for p, q in self.fake.calls if p == "/rest/agile/1.0/board/22/issue" and q.get("fields") != sync.SUBTASK_FIELDS][-1]
        self.assertTrue(last["jql"].startswith('updated >= "'))

    def test_sync_keeps_analyst_data(self):
        sync.run_now()
        pid = store.create_package("5 Aralık Release")
        store.add_to_package(pid, ["DEMO-1"])
        store.set_effort("DEMO-1", "given", "2,5", "DEMO Sprint 8")
        store.add_note("DEMO-1", "Ali bunu 7090 altında atmış")
        sync.run_now(full=True)
        i = store.get_issue("DEMO-1")
        self.assertEqual(i["packages"], [pid])
        self.assertEqual(i["effort"]["days"], 2.5)
        self.assertEqual(len(i["notes_list"]), 1)

    def test_bad_token(self):
        config.set_token("wrong")
        with self.assertRaises(jira.JiraError) as cm:
            sync.run_now()
        self.assertIn("401", str(cm.exception))

    def test_fetch_single_issue_reads_sprint_field(self):
        r = raw_issue("DEMO-9000", "Board dışı iş")
        r["fields"]["customfield_10104"] = [{"id": 8, "name": "DEMO Sprint 8"}]
        self.fake.single["DEMO-9000"] = r
        item = sync.fetch_issue("DEMO-9000")
        self.assertEqual(item["sprints"], ["DEMO Sprint 8"])
        self.assertEqual(item["board"], "DEMO Board")
        call = [q for p, q in self.fake.calls if p == "/rest/api/2/issue/DEMO-9000"][0]
        self.assertIn("customfield_10104", call["fields"])


class StoreTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_package_stats(self):
        store.upsert_issues([jira.normalize(raw_issue("DEMO-1", cat="done")), jira.normalize(raw_issue("DEMO-2"))])
        pid = store.create_package("Paket")
        self.assertEqual(store.add_to_package(pid, ["DEMO-1", "DEMO-2", "DEMO-1"]), 2)
        store.set_effort("DEMO-1", "given", 3)
        store.set_effort("DEMO-2", "missing")
        store.add_test("DEMO-1", title="Tablette bitir", result="pass")
        store.add_test("DEMO-1", title="Web'de görünür", result="fail")
        p = store.get_package(pid)
        self.assertEqual(p["items"], 2)
        self.assertEqual(p["done"], 1)
        self.assertEqual(p["days"], 3.0)
        self.assertEqual(p["effort"]["missing"], 1)
        self.assertEqual(p["tests"]["pass"], 1)
        self.assertEqual(p["tests"]["fail"], 1)

    def test_orphans_show_up(self):
        store.add_note("APP-99", "henüz çekilmedi")
        keys = [i["key"] for i in store.list_issues()]
        self.assertIn("APP-99", keys)

    def test_validation(self):
        with self.assertRaises(ValueError):
            store.set_effort("DEMO-1", "given", "üç")
        with self.assertRaises(ValueError):
            store.add_test("DEMO-1", title="")
        store.create_tag("riskli")
        with self.assertRaises(ValueError):
            store.create_tag("riskli")

    def test_tags_and_delete(self):
        tid = store.create_tag("mobil bekliyor", "orange")
        store.set_tag(["DEMO-1", "DEMO-2"], tid)
        self.assertEqual(store.list_tags()[0]["count"], 2)
        store.set_tag(["DEMO-1"], tid, on=False)
        self.assertEqual(store.list_tags()[0]["count"], 1)
        store.delete_tag(tid)
        self.assertEqual(store.get_issue("DEMO-2")["tags"], [])


class ReportTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        store.upsert_issues([jira.normalize(raw_issue("DEMO-1", "<script>x</script> iş"))])
        self.pid = store.create_package("Release & 3.42")
        store.add_to_package(self.pid, ["DEMO-1"])
        store.add_test("DEMO-1", title="Adım", result="blocked", bug_url="DEMO-5")
        store.add_note("DEMO-1", "gizli iç not")

    def test_html_escapes_and_hides_notes_by_default(self):
        page = report.package_html(self.pid)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>x", page)
        self.assertIn("Release &amp; 3.42", page)
        self.assertNotIn("gizli iç not", page)
        self.assertIn("gizli iç not", report.package_html(self.pid, include_notes=True))

    def test_effort_note_and_document_in_report(self):
        store.set_effort("DEMO-1", "given", "2,5", doc="Sprint 5 <b>", note="yalnız BE; mobil ayrı")
        page = report.package_html(self.pid)
        self.assertIn("2.5 md", page)
        self.assertIn("Sprint 5 &lt;b&gt;", page)  # the effort document always shows, escaped
        self.assertNotIn("yalnız BE; mobil ayrı", page)  # the note is private like the issue notes
        self.assertIn("yalnız BE; mobil ayrı", report.package_html(self.pid, include_notes=True))

    def test_csv(self):
        data = report.package_csv(self.pid)
        self.assertTrue(data.startswith("﻿"))
        self.assertIn("DEMO-1;", data)


class ServerTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.fake = install_fake(fake_two_boards())
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def post(self, url, body=None, method="post"):
        return getattr(self.c, method)(url, json=body or {}, headers=self.h, base_url="http://127.0.0.1:5180")

    def get(self, url, key=True):
        return self.c.get(url, headers={"X-PF-Key": API_KEY} if key else {}, base_url="http://127.0.0.1:5180")

    def test_guard(self):
        self.assertEqual(self.c.post("/api/tags", json={"name": "x"}, base_url="http://127.0.0.1:5180").status_code, 403)
        self.assertEqual(self.c.get("/api/state", base_url="http://evil.example").status_code, 403)

    def test_token_never_returned(self):
        r = self.post("/api/settings", {"token": "secret"})
        self.assertTrue(r.get_json()["config"]["jira"]["token_set"])
        state = self.get("/api/state").get_json()
        self.assertNotIn("secret", json.dumps(state))
        self.assertNotIn("token", state["config"]["jira"])

    def test_board_flow_and_package_report(self):
        self.assertEqual(self.post("/api/jira/test").get_json()["name"], "Jane Doe")
        r = self.post("/api/boards", {"link": "https://jira.example.com/secure/RapidBoard.jspa?rapidView=11"})
        self.assertEqual(r.get_json()["board"]["name"], "DEMO Board")
        self.assertEqual(self.post("/api/boards", {"link": "11"}).status_code, 400)
        sync.run_now()
        self.assertEqual(len(self.get("/api/issues").get_json()["issues"]), 250)
        pid = self.post("/api/packages", {"name": "Sprint 8 paketi", "keys": ["DEMO-1", "DEMO-2"]}).get_json()["id"]
        self.post("/api/issues/DEMO-1/effort", {"state": "given", "days": "1,5"}, method="put")
        self.post("/api/issues/DEMO-1/tests", {"title": "Kontrol", "env": "PREPROD"})
        detail = self.get(f"/api/packages/{pid}").get_json()["package"]
        self.assertEqual(detail["days"], 1.5)
        self.assertEqual(detail["tests"]["todo"], 1)
        page = self.get(f"/report/package/{pid}?k={API_KEY}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Sprint 8 paketi", page.get_data(as_text=True))

    def test_bad_key_rejected(self):
        self.assertEqual(self.post("/api/packages/1/items", {"keys": ["drop table"]}).status_code, 400)


if __name__ == "__main__":
    unittest.main()


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def post(self, body):
        return self.c.post("/api/settings", json=body, headers=self.h, base_url="http://127.0.0.1:5180")

    def page(self):
        return self.c.get("/", base_url="http://127.0.0.1:5180").get_data(as_text=True)

    def test_defaults_and_first_frame(self):
        self.assertEqual(config.load()["appearance"]["mode"], "dark")
        self.assertIn('data-theme="dark" data-mode="dark"', self.page())

    def test_save_and_paint_on_first_frame(self):
        r = self.post({"appearance": {"mode": "light", "light_tone": "paper", "accent": "violet",
                                      "density": "compact", "scale": 125, "sidebar": "mini"}})
        self.assertEqual(r.status_code, 200)
        a = r.get_json()["config"]["appearance"]
        self.assertEqual((a["mode"], a["light_tone"], a["dark_tone"], a["scale"]), ("light", "paper", "charcoal", 125))
        page = self.page()
        for attr in ('data-theme="light"', 'data-style="soft"', 'data-tone-light="paper"', 'data-accent="violet"',
                     'data-density="compact"', 'data-scale="125"', 'data-nav="mini"'):
            self.assertIn(attr, page)
        self.assertEqual(config.load()["theme"], "light")  # older versions still read this

    def test_old_blue_default_becomes_peach_once(self):
        cfg = config.load()
        cfg["appearance"] = {"mode": "dark", "style": "soft", "accent": "blue"}
        config.save(cfg)  # 0.21.1 and earlier: blue was the default
        self.assertEqual(config.load()["appearance"]["accent"], "peach")
        self.assertEqual(self.post({"appearance": {"accent": "blue"}}).status_code, 200)
        self.assertEqual(config.load()["appearance"]["accent"], "blue")  # chosen again later: it stays blue
        cfg = config.load()
        cfg["appearance"] = {"accent": "teal"}
        config.save(cfg)
        self.assertEqual(config.load()["appearance"]["accent"], "teal")  # another colour the user picked stays

    def test_old_look_moves_to_the_todoist_style(self):
        cfg = config.load()
        cfg["appearance"] = {"mode": "light", "light_tone": "clean", "dark_tone": "graphite", "accent": "teal"}
        config.save(cfg)  # written by 0.19 / 0.20: no style yet
        a = config.load()["appearance"]
        self.assertEqual((a["style"], a["light_tone"], a["dark_tone"], a["accent"]), ("soft", "sand", "graphite", "teal"))
        self.assertEqual(self.post({"appearance": {"style": "classic"}}).status_code, 200)
        self.assertEqual(config.load()["appearance"]["style"], "classic")  # a chosen style stays
        self.assertEqual(self.post({"appearance": {"style": "fancy"}}).status_code, 400)
        self.assertEqual(self.post({"appearance": {"style": "calm"}}).status_code, 200)  # 0.45
        self.assertIn('data-style="calm"', self.page())  # first frame already in the chosen style

    def test_system_mode_starts_dark_until_the_page_decides(self):
        self.post({"appearance": {"mode": "system"}})
        self.assertIn('data-theme="dark" data-mode="system"', self.page())

    def test_bad_values_rejected(self):
        for bad in ({"accent": "pink"}, {"scale": 300}, {"mode": "sepia"}, {"scale": "x"}, {"sidebar": None}):
            self.assertEqual(self.post({"appearance": bad}).status_code, 400, bad)
        self.assertEqual(config.load()["appearance"]["accent"], "peach")

    def test_old_theme_button_and_old_config(self):
        self.post({"theme": "light"})
        self.assertEqual(config.load()["appearance"]["mode"], "light")
        cfg = config.load()
        del cfg["appearance"]
        cfg["theme"] = "light"
        config.save(cfg)  # a config.json written before 0.19.0
        self.assertEqual(config.load()["appearance"]["mode"], "light")
        cfg["appearance"] = {"accent": "<script>"}  # hand-edited nonsense falls back to the default
        config.save(cfg)
        self.assertEqual(config.load()["appearance"]["accent"], "peach")
