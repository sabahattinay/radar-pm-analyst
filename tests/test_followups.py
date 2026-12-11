import json
import unittest

from tests import helpers

from preflight import followups, mcp, store


def call(_tool, **args):
    r = mcp.call_tool(_tool, args)
    text = r["content"][0]["text"]
    if r.get("isError"):
        raise AssertionError(text)
    return json.loads(text)


def err(_tool, **args):
    r = mcp.call_tool(_tool, args)
    assert r.get("isError"), r
    return r["content"][0]["text"]


class FollowupStoreTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        with store.connect() as con:
            con.execute("INSERT INTO issues (key, project, summary, type, status, status_cat, local) "
                        "VALUES ('ABC-7','ABC','Trend report','Story','In Test','indeterminate',0)")

    def test_life_of_a_followup(self):
        f = followups.create({"title": "  Excel   export missing ", "person": "Ali", "keys": "abc-7, ABC-9", "kind": "bug"})
        self.assertEqual((f["title"], f["status"], f["keys"]), ("Excel export missing", "open", ["ABC-7", "ABC-9"]))
        self.assertEqual(f["issues"][0]["summary"], "Trend report")
        self.assertEqual(f["issues"][1], {"key": "ABC-9"})  # not stored: only the key
        self.assertEqual(followups.counts(), {"open": 1, "waiting": 0, "active": 1})

        f = followups.act(f["id"], "asked")
        self.assertEqual(f["status"], "waiting")
        self.assertTrue(f["sent_at"])
        sent = f["sent_at"]
        f = followups.act(f["id"], "nudge")
        self.assertEqual((f["sent_at"], bool(f["nudged_at"])), (sent, True))
        f = followups.act(f["id"], "done")
        self.assertEqual(f["status"], "done")
        self.assertEqual(followups.list_followups("active"), [])
        self.assertEqual([x["id"] for x in followups.list_followups("done")], [f["id"]])
        f = followups.act(f["id"], "reopen")
        self.assertEqual((f["status"], f["done_at"]), ("waiting", None))  # it had been asked

    def test_filters_and_key_lookup(self):
        a = followups.create({"title": "A", "person": "Ali", "keys": ["ABC-7"]})
        b = followups.create({"title": "B", "person": "ali", "keys": ["ABC-8"], "status": "waiting"})
        followups.create({"title": "C", "person": "Veli"})
        self.assertEqual([x["title"] for x in followups.list_followups("active", person="ALI")], ["B", "A"])  # waiting first
        self.assertEqual([x["id"] for x in followups.for_key("ABC-7")], [a["id"]])
        self.assertEqual([x["id"] for x in followups.list_followups("waiting")], [b["id"]])
        self.assertEqual(followups.people()[0].lower(), "ali")
        self.assertEqual(followups.open_ids_by_key(), {"ABC-7": [a["id"]], "ABC-8": [b["id"]]})

    def test_validation(self):
        for bad, msg in (({"title": " "}, "needs a title"), ({"title": "x", "keys": ["nope"]}, "Invalid issue key"),
                         ({"title": "x", "kind": "idea"}, "Kind must be"), ({"title": "x", "due_date": "12.12.2026"}, "YYYY-MM-DD")):
            with self.assertRaises(ValueError) as c:
                followups.create(bad)
            self.assertIn(msg, str(c.exception))
        with self.assertRaises(ValueError):
            followups.act(999, "done")

    def test_priority_system_decision(self):
        low = followups.create({"title": "Low one", "priority": "low", "source": "Doc A"})
        high = followups.create({"title": "High one", "priority": "HIGH", "system": " Backend ", "decision": "Send it", "source": "Doc A"})
        followups.create({"title": "Plain", "source": "Doc B"})
        self.assertEqual([f["title"] for f in followups.list_followups("active")], ["High one", "Plain", "Low one"])
        self.assertEqual((high["priority"], high["system"], high["decision"]), ("high", "Backend", "Send it"))
        self.assertEqual(followups.systems(), ["Backend"])
        text, n = followups.message(source="Doc A")
        self.assertEqual(n, 2)
        self.assertIn("Doc A – open items", text)
        self.assertIn("1. High one [High]", text)
        self.assertNotIn("Send it", text)  # the decision note stays private
        d = followups.create({"title": "Not a bug", "status": "dropped", "decision": "No"})
        self.assertTrue(d["done_at"])
        with self.assertRaises(ValueError):
            followups.update(low["id"], {"priority": "urgent"})

    def test_groups_and_rename(self):
        followups.create({"title": "A", "source": "APP doc"})
        followups.create({"title": "B", "source": "APP doc", "status": "dropped"})
        followups.create({"title": "C", "source": "Feedback"})
        followups.create({"title": "D"})
        self.assertEqual(set(followups.groups()), {"APP doc", "Feedback"})
        self.assertEqual(followups.rename_group("APP doc", "  APP   v2 "), 2)
        self.assertEqual({f["source"] for f in followups.list_followups("all", include_old=True)}, {"APP v2", "Feedback", ""})
        with self.assertRaises(ValueError):
            followups.rename_group("", "x")

    def test_message_groups_by_issue(self):
        followups.create({"title": "Dates differ", "person": "Ali", "keys": ["ABC-7"], "detail": "Begin 30.11\nEnd 03.12"})
        followups.create({"title": "Tabs twice", "person": "Ali"})
        followups.create({"title": "Other person", "person": "Veli", "keys": ["ABC-7"]})
        text, n = followups.message("Ali")
        self.assertEqual(n, 2)
        self.assertIn("Ali – open items", text)
        self.assertIn("ABC-7 – Trend report\n1. Dates differ\n   Begin 30.11\n   End 03.12", text)
        self.assertIn("Other\n2. Tabs twice", text)
        self.assertNotIn("Other person", text)


class FollowupApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        from preflight.server import API_KEY, app
        self.c, self.h = app.test_client(), {"X-PF-Key": API_KEY, "X-PF": "1"}

    def test_api_round_trip(self):
        r = self.c.post("/api/followups", json={"title": "Check counts", "person": "Ali", "keys": ["ABC-1"]}, headers=self.h).get_json()
        fid = r["followup"]["id"]
        self.assertEqual((r["counts"]["active"], r["people"]), (1, ["Ali"]))
        r = self.c.patch(f"/api/followups/{fid}", json={"detail": "x"}, headers=self.h).get_json()
        self.assertEqual(r["followup"]["detail"], "x")
        r = self.c.post(f"/api/followups/{fid}/asked", headers=self.h).get_json()
        self.assertEqual(r["followup"]["status"], "waiting")
        self.assertEqual(self.c.get("/api/issues/ABC-1", headers=self.h).get_json()["issue"]["followups"][0]["id"], fid)
        st = self.c.get("/api/state", headers=self.h).get_json()["followups"]
        self.assertEqual((st["waiting"], st["by_key"]), (1, {"ABC-1": [fid]}))  # the package page counts per issue
        self.assertIn("Check counts", self.c.post("/api/followups/message", json={"person": "Ali"}, headers=self.h).get_json()["text"])
        self.assertEqual(self.c.post(f"/api/followups/{fid}/fly", headers=self.h).status_code, 400)
        r = self.c.post("/api/followups/rename-group", json={"old": "", "new": "x"}, headers=self.h)
        self.assertEqual(r.status_code, 400)
        self.c.patch(f"/api/followups/{fid}", json={"source": "Doc"}, headers=self.h)
        r = self.c.post("/api/followups/rename-group", json={"old": "Doc", "new": "APP v2"}, headers=self.h).get_json()
        self.assertEqual((r["changed"], r["groups"]), (1, ["APP v2"]))
        self.c.delete(f"/api/followups/{fid}", headers=self.h)
        self.assertEqual(self.c.get("/api/followups?status=all", headers=self.h).get_json()["followups"], [])

    def test_task_card_gets_followups(self):
        from preflight import tasks
        tid = tasks.create_task("Card", issue_key="ABC-2")
        followups.create({"title": "Ask", "keys": ["ABC-2"]})
        got = self.c.get(f"/api/tasks/{tid}", headers=self.h).get_json()["task"]
        self.assertEqual([f["title"] for f in got["followups"]], ["Ask"])


class FollowupToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_tools(self):
        r = call("followup_create", items=[{"title": "Rename parameter", "person": "Ali", "source": "Feedback 04.12"},
                                           {"title": "Excel export", "person": "Ali", "keys": ["ABC-7"], "kind": "feedback"}])
        self.assertEqual([f["title"] for f in r["created"]], ["Rename parameter", "Excel export"])
        fid = r["created"][1]["id"]
        u = call("followup_update", id=fid, action="asked", append_detail="One sheet per slide")
        self.assertEqual((u["status"], u["detail"]), ("waiting", "One sheet per slide"))
        self.assertEqual(len(call("followups_list", person="Ali")["followups"]), 2)
        self.assertEqual([f["id"] for f in call("followups_list", key="ABC-7")["followups"]], [fid])
        call("followup_update", id=fid, action="done")
        self.assertEqual(call("followups_list", status="done")["followups"][0]["status"], "done")

    def test_tool_errors_write_nothing(self):
        self.assertIn("Item 2", err("followup_create", items=[{"title": "ok"}, {"title": "bad", "keys": ["x"]}]))
        self.assertEqual(followups.counts()["active"], 0)
        self.assertIn("not found", err("followup_update", id=99, action="done"))
        fid = call("followup_create", title="x")["created"][0]["id"]
        self.assertIn("Nothing to change", err("followup_update", id=fid))
        self.assertIn("Unknown action", err("followup_update", id=fid, action="fly"))


if __name__ == "__main__":
    unittest.main()
