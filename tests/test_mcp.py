import io
import json
import os
import subprocess
import sys
import unittest

from tests import helpers

from preflight import mcp, notes, store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def rpc(self, *msgs):
        inp = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in msgs))
        out = io.BytesIO()
        mcp.serve(inp, out)
        return [json.loads(x) for x in out.getvalue().splitlines()]

    def test_handshake_and_list(self):
        res = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                       {"jsonrpc": "2.0", "method": "notifications/initialized"},
                       {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                       {"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual(len(res), 3)  # the notification gets no answer
        self.assertEqual(res[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", res[0]["result"]["capabilities"])
        names = {t["name"] for t in res[1]["result"]["tools"]}
        self.assertIn("notes_search", names)
        self.assertIn("package_set_dependencies", names)
        self.assertFalse(any("delete" in n for n in names))
        self.assertEqual(res[2]["error"]["code"], -32601)

    def test_unknown_protocol_gets_newest_known(self):
        res = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}})
        self.assertEqual(res[0]["result"]["protocolVersion"], mcp.PROTOCOLS[0])

    def test_readonly_hides_writes(self):
        mcp.READONLY = True
        try:
            names = {t["name"] for t in mcp.tool_list()}
            self.assertIn("package_read", names)
            self.assertNotIn("notes_create_page", names)
            self.assertIn("Unknown tool", err("notes_create_page", title="x", notebook="A"))
        finally:
            mcp.READONLY = False

    def test_stdout_is_clean_as_a_process(self):
        """Started like the agents start it: only JSON-RPC lines on stdout."""
        env = dict(os.environ, PREFLIGHT_HOME=os.environ["PREFLIGHT_HOME"])
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "notes_tree", "arguments": {}}}]
        p = subprocess.run([sys.executable, "-m", "preflight.mcp"], cwd=ROOT, env=env, capture_output=True, timeout=60,
                           input=b"".join(json.dumps(m).encode() + b"\n" for m in msgs))
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 2, p.stderr.decode(errors="replace"))
        tree = json.loads(json.loads(lines[1])["result"]["content"][0]["text"])
        self.assertEqual(tree[0]["notebook"], "My notes")


class NotesToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_create_by_name_search_read_append(self):
        self.assertIn("not found", err("notes_create_page", title="Toplantı", notebook="İşler", section="Kasım"))
        page = call("notes_create_page", title="Toplantı 5 Aralık", notebook="İşler", section="Kasım", create_missing=True,
                    text="Katılımcılar: Ali, Ayşe\n\n- ABC-12 test edilecek\n[ ] rollback yaz\n[x] config hazır")
        self.assertEqual((page["notebook"], page["section"]), ("İşler", "Kasım"))
        html = notes.get_page(page["id"])["html"]
        self.assertIn("<ul><li>ABC-12 test edilecek</li></ul>", html)
        self.assertIn('<ul class="check"><li data-checked="0">rollback yaz</li><li data-checked="1">config hazır</li></ul>', html)
        # second page lands in the same (existing) section, name matched case-insensitively
        p2 = call("notes_create_page", title="İkinci", notebook="İşler", section="kasım")
        self.assertEqual(p2["section_id"], page["section_id"])

        hits = call("notes_search", query="toplanti")  # accent-insensitive
        self.assertEqual([h["id"] for h in hits], [page["id"]])
        self.assertIn("snippet", hits[0])

        call("notes_update_page", page_id=page["id"], html="<p>Ek <script>x()</script>not</p>")
        got = call("notes_read_page", page_id=page["id"])
        self.assertIn("Katılımcılar", got["text"])
        self.assertIn("Ek not", got["text"])
        self.assertNotIn("script", call("notes_read_page", page_id=page["id"], format="html")["html"])

        call("notes_update_page", page_id=page["id"], mode="replace", text="Yeni içerik", title="Yeni başlık")
        got = call("notes_read_page", page_id=page["id"])
        self.assertEqual((got["title"], got["text"]), ("Yeni başlık", "Yeni içerik"))

    def test_jira_key_links_and_issue_pages(self):
        with store.connect() as con:
            con.execute("INSERT INTO issues (key, project, summary, status) VALUES ('ABC-7', 'ABC', 'Kart', 'Open')")
        nb = call("notes_create_notebook", name="Test")["notebook_id"]
        sid = call("notes_create_section", notebook_id=nb, name="Bulgular")["section_id"]
        page = call("notes_create_page", title="Bulgu", section_id=sid, text="ABC-7 ekranda görünmüyor")
        self.assertEqual(page["keys"], ["ABC-7"])
        self.assertEqual([p["id"] for p in call("notes_pages_for_issue", key="abc-7")], [page["id"]])
        self.assertEqual(call("issue_read", key="ABC-7")["note_pages"][0]["id"], page["id"])

    def test_move_and_rename(self):
        a = call("notes_create_page", title="A", notebook="Eski", create_missing=True)
        b = call("notes_create_page", title="B", notebook="Eski")
        moved = call("notes_move_page", page_ids=[a["id"], b["id"]], notebook="Arşiv", section="2026", create_missing=True)
        self.assertEqual((moved["notebook"], moved["section"]), ("Arşiv", "2026"))
        for p in (a, b):
            got = call("notes_read_page", page_id=p["id"])
            self.assertEqual((got["notebook"], got["section"]), ("Arşiv", "2026"))
        self.assertEqual(call("notes_search", query="A")[0]["notebook"], "Arşiv")  # search shows the new place

        sec = moved["section_id"]
        call("notes_move_section", section_id=sec, notebook="Eski")
        self.assertEqual(call("notes_read_page", page_id=a["id"])["notebook"], "Eski")  # pages went with the section
        eski = next(n for n in call("notes_tree") if n["notebook"] == "Eski")
        self.assertEqual([s["section"] for s in eski["sections"]], ["General", "2026"])

        call("notes_rename", kind="section", id=sec, name="Bitenler")
        call("notes_rename", kind="notebook", id=eski["id"], name="İş")
        got = call("notes_read_page", page_id=b["id"])
        self.assertEqual((got["notebook"], got["section"]), ("İş", "Bitenler"))

        self.assertIn("Page 999 not found", err("notes_move_page", page_id=999, section_id=sec))
        self.assertIn("Give section_id", err("notes_move_page", page_id=a["id"]))
        self.assertIn("not found", err("notes_move_page", page_id=a["id"], notebook="Yok"))
        self.assertIn("Section not found", err("notes_move_section", section_id=999, notebook_id=eski["id"]))
        self.assertIn("kind must be", err("notes_rename", kind="page", id=a["id"], name="x"))
        self.assertIn("cannot be empty", err("notes_rename", kind="section", id=sec, name=" "))

    def test_bad_input(self):
        self.assertIn("Page not found", err("notes_read_page", page_id=999))
        self.assertIn("Invalid page_id", err("notes_read_page", page_id="x"))
        self.assertIn("query is required", err("notes_search", query=" "))
        self.assertIn("Unknown tool", err("notes_delete_page", page_id=1))


class CodeAndRulesTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_code_fence_keeps_indentation(self):
        text = "Bildirimi yeniden dene:\n```sql\nUPDATE x\n    SET a = 1\n\n  WHERE id < 5;\n```\nSonra kontrol et."
        page = call("notes_create_page", title="Script", notebook="Scripts", create_missing=True, text=text)
        html = notes.get_page(page["id"])["html"]
        self.assertIn("<pre><code>UPDATE x\n    SET a = 1\n\n  WHERE id &lt; 5;</code></pre>", html)
        self.assertTrue(html.startswith("<p>Bildirimi yeniden dene:</p>"))
        self.assertTrue(html.endswith("<p>Sonra kontrol et.</p>"))
        self.assertIn("<pre><code>a\n  b</code></pre>", mcp.text_to_html("```\na\n  b"))  # unclosed fence

    def test_rules_page_goes_into_instructions(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        self.assertNotIn("AI rules\")", mcp.handle(init)["result"]["instructions"])
        call("notes_create_page", title="AI Kuralları", notebook="Ayarlar", create_missing=True,
             text="- Toplantı notları Toplantılar defterine\n- Script'te şifre olmasın")
        ins = mcp.handle(init)["result"]["instructions"]
        self.assertIn("Toplantı notları Toplantılar defterine", ins)
        self.assertIn("Script'te şifre olmasın", ins)


class TaskToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_task_flow_with_log(self):
        t = call("task_create", title="Rollback yaz", project="Aralık", create_missing=True, issue_key="abc-9",
                 checklist=["DB script", "[x] config"], due_date="2026-12-01", priority=1)
        self.assertEqual((t["project"], t["column"], t["issue_key"], t["priority"]), ("Aralık", "To do", "ABC-9", 1))
        self.assertEqual([i["done"] for i in t["checklist"]], [False, True])
        self.assertIn("not found", err("task_create", title="x", project="Yok"))

        lst = call("tasks_list", due="overdue")
        self.assertEqual([x["id"] for x in lst["tasks"]], [t["id"]])
        self.assertEqual([c["name"] for c in lst["columns"]], ["To do", "In progress", "Done"])
        self.assertEqual(call("tasks_list", project="Inbox")["tasks"], [])
        self.assertEqual(call("tasks_search", query="rollback")[0]["id"], t["id"])

        m = call("task_move", task_id=t["id"], column="in progress")
        self.assertEqual(m["column"], "In progress")
        self.assertIn("Columns: To do, In progress, Done", err("task_move", task_id=t["id"], column="Review"))

        u = call("task_update", task_id=t["id"], append_note="Ali ile konuşuldu", check_items=["db script"])
        self.assertEqual(u["note"], "Ali ile konuşuldu")
        self.assertTrue(all(i["done"] for i in u["checklist"]))

        d = call("task_complete", task_id=t["id"], log="Rollback script yazıldı, test DB'de denendi")
        self.assertTrue(d["done"])
        self.assertEqual(d["column"], "Done")
        self.assertIn("Done: Rollback script yazıldı", call("task_read", task_id=t["id"])["note"])
        call("work_log", text="ABC-9 için etki analizi paylaşıldı")

        log = call("work_log_read")
        self.assertEqual(len(log["log"]), 1)
        day = log["log"][0]
        self.assertIn("Rollback script yazıldı", day["text"])
        self.assertIn(f"task #{t['id']}: Rollback yaz · ABC-9", day["text"])
        self.assertIn("etki analizi", day["text"])
        self.assertEqual([x["task_id"] for x in log["tasks_done"]], [t["id"]])
        page = notes.get_page(day["page_id"])
        self.assertEqual((page["notebook"], page["section"], page["title"]), ("Work log", store.now()[:7], store.now()[:10]))

    def test_repeating_task_and_done_column_by_word(self):
        t = call("task_create", title="Stand-up notu", repeat="weekdays")
        self.assertEqual(t["repeat"], "weekdays")
        m = call("task_move", task_id=t["id"], column="done")
        self.assertIn("repeating task", m["note_for_you"])
        self.assertFalse(m["done"])  # stays open, next date
        self.assertIn("Invalid repeat rule", err("task_create", title="x", repeat="every day"))
        self.assertIn("Task not found", err("task_complete", task_id=999))
        self.assertIn("Nothing to change", err("task_update", task_id=t["id"]))


class TestCaseToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_add_list_update_via_task(self):
        t = call("task_create", title="Kapı ekranı", issue_key="ABC-3")
        r = call("test_add", task_id=t["id"], cases=[
            {"title": "Kenar durum", "steps": "1. Aç\n2. Kaydet", "expected": "Kaydedilir"},
            {"title": "Yetkisiz kullanıcı", "env": "preprod"}])
        self.assertEqual((r["key"], r["added"]), ("ABC-3", 2))
        lst = call("tests_list", key="abc-3")["ABC-3"]
        self.assertEqual([(x["title"], x["env"], x["result"]) for x in lst],
                         [("Kenar durum", "TEST", "todo"), ("Yetkisiz kullanıcı", "PREPROD", "todo")])
        u = call("test_update", test_id=lst[1]["id"], result="fail", bug_url="https://jira.example.com/browse/ABC-9", note="503")
        self.assertEqual((u["result"], u["issue_key"]), ("fail", "ABC-3"))
        self.assertEqual(call("issue_read", key="ABC-3")["tests"][1]["result"], "fail")

        pid = call("package_create", name="P", keys=["ABC-3", "ABC-4"])["id"]
        by_key = call("tests_list", package_id=pid)
        self.assertEqual((len(by_key["ABC-3"]), by_key["ABC-4"]), (2, []))

    def test_task_api_returns_card_tests(self):
        """The Tasks screen's card panel gets the linked issue's test cases with the card."""
        from preflight.server import API_KEY, app
        t = call("task_create", title="Kartlı", issue_key="ABC-5")
        call("test_add", key="ABC-5", cases=[{"title": "Birinci"}])
        bare = call("task_create", title="Anahtarsız")
        c, h = app.test_client(), {"X-PF-Key": API_KEY}
        got = c.get(f"/api/tasks/{t['id']}", headers=h).get_json()["task"]
        self.assertEqual([x["title"] for x in got["tests"]], ["Birinci"])
        self.assertEqual(c.get(f"/api/tasks/{bare['id']}", headers=h).get_json()["task"]["tests"], [])

    def test_errors(self):
        t = call("task_create", title="Anahtarsız")
        self.assertIn("no Jira key", err("test_add", task_id=t["id"], cases=[{"title": "x"}]))
        self.assertIn("needs a title", err("test_add", key="ABC-1", cases=[{"title": "ok"}, {"steps": "x"}]))
        self.assertEqual(store.tests_for(["ABC-1"]), {})  # nothing written when one case is bad
        self.assertIn("env must be", err("test_add", key="ABC-1", cases=[{"title": "x", "env": "UAT"}]))
        self.assertIn("Invalid test result", err("test_update", test_id=call("test_add", key="ABC-1", cases=[{"title": "x"}])["test_ids"][0], result="ok"))
        self.assertIn("Test case not found", err("test_update", test_id=999, result="pass"))


class BugToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_bug_from_failed_test_with_card(self):
        tid = call("test_add", key="ABC-3", cases=[{"title": "Kayıt", "env": "PREPROD", "note": "ilk deneme"}])["test_ids"][0]
        r = call("bug_create", summary="Kaydet 500 dönüyor", system="Mobile", priority="High", from_test_id=tid, board=True)
        key = r["key"]
        self.assertTrue(key.startswith("LOCAL-"))
        self.assertEqual((r["bug"]["links"], r["bug"]["env"], r["bug"]["status"]), (["ABC-3"], "PREPROD", "Open"))
        t = call("tests_list", key="ABC-3")["ABC-3"][0]
        self.assertEqual((t["result"], t["note"]), ("fail", f"ilk deneme\nBug: {key}"))
        card = call("task_read", task_id=r["task_id"])
        self.assertEqual((card["project"], card["issue_key"], card["priority"]), ("Bugs", key, 2))
        self.assertEqual(call("bug_read", key=key)["failed_tests_pointing_here"][0]["test_id"], tid)

        u = call("bug_update", key=key, status="In Dev", comment="Ali'ye atandı", append_description="Log: 503")
        self.assertEqual((u["status"], u["comments"][0]["text"], u["description"]), ("In Dev", "Ali'ye atandı", "Log: 503"))
        self.assertEqual([b["key"] for b in call("bugs_list")["local_bugs"]], [key])
        call("bug_update", key=key, status="Closed")
        self.assertEqual(call("bugs_list")["local_bugs"], [])
        self.assertEqual(call("bugs_list", include_closed=True)["local_bugs"][0]["status"], "Closed")
        self.assertEqual(call("task_read", task_id=r["task_id"])["title"], "Kaydet 500 dönüyor")

    def test_bug_errors_and_jira_bugs(self):
        with store.connect() as con:
            con.execute("INSERT INTO issues (key, project, summary, type, status, status_cat, local) VALUES ('ABC-8','ABC','Defect x','Defect','Open','new',0)")
        self.assertEqual([b["key"] for b in call("bugs_list", include_jira=True)["jira_bugs"]], ["ABC-8"])
        self.assertIn("read-only", err("bug_update", key="ABC-8", status="Closed"))
        self.assertIn("summary cannot be empty", err("bug_create", summary=" "))
        self.assertIn("Test case not found", err("bug_create", summary="x", from_test_id=999))
        key = call("bug_create", summary="x")["key"]
        self.assertIn("Invalid status", err("bug_update", key=key, status="Done"))
        self.assertIn("Nothing to change", err("bug_update", key=key))


class PackageToolTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        with store.connect() as con:
            con.execute("INSERT INTO issues (key, project, summary, type, status) VALUES ('ABC-1', 'ABC', 'Sıralama', 'Story', 'Test')")
            con.execute("INSERT INTO tests (issue_key, title, result) VALUES ('ABC-1', 'Kenar durum', 'fail')")
            con.execute("INSERT INTO effort (issue_key, state, days) VALUES ('ABC-1', 'given', 2)")

    def test_package_flow(self):
        p = call("package_create", name="Aralık release", target_date="2026-12-20", keys="ABC-1, XYZ-5")
        pid = p["id"]
        items = {i["key"]: i for i in p["issues"]}  # same "added" second: order between them is not fixed
        self.assertEqual(set(items), {"ABC-1", "XYZ-5"})
        first = items["ABC-1"]
        self.assertEqual((first["status"], first["effort"]["state"], first["tests"]), ("Test", "given", {"fail": 1}))
        self.assertEqual(items["XYZ-5"]["summary"], "(not fetched from Jira yet)")

        self.assertEqual([x["id"] for x in call("packages_list")], [pid])
        call("package_update", package_id=pid, stage="test", status="closed")
        self.assertEqual(call("packages_list"), [])
        self.assertEqual(call("packages_list", include_closed=True)[0]["stage"], "test")

        dep = call("package_set_dependencies", package_id=pid, db_script="UPDATE x;", conf_none=True)
        self.assertEqual(dep["summary"]["db"], "half")  # rollback still missing
        dep = call("package_set_dependencies", package_id=pid, rollback="UPDATE y;", impact="Ekran etkisi")
        self.assertEqual(dep["summary"]["state"], "complete")
        self.assertEqual(dep["db_script"], "UPDATE x;")  # left out = kept

        cid = call("package_add_check", package_id=pid, title="Prod config kontrolü")["check_id"]
        call("package_update_check", check_id=cid, state="done", note="Ali baktı")
        rows = {r["id"]: r for r in call("package_read", package_id=pid)["checklist"]["items"]}
        self.assertEqual((rows[cid]["state"], rows[cid]["note"]), ("done", "Ali baktı"))

        self.assertEqual(call("package_add_items", package_id=pid, keys=["ABC-1", "ABC-2"])["added"], 1)
        call("package_remove_items", package_id=pid, keys=["XYZ-5"])
        self.assertEqual(sorted(store.get_package(pid)["keys"]), ["ABC-1", "ABC-2"])

    def test_package_errors(self):
        self.assertIn("Invalid Jira key", err("package_create", name="x", keys=["bad key"]))
        self.assertIn("cannot be empty", err("package_create", name=" "))
        self.assertIn("Package not found", err("package_read", package_id=42))
        self.assertIn("Package not found", err("package_add_items", package_id=42, keys=["ABC-1"]))
        pid = call("package_create", name="x")["id"]
        self.assertIn("Invalid package stage", err("package_update", package_id=pid, stage="done"))

    def test_issue_read(self):
        with store.connect() as con:
            con.execute("INSERT INTO notes (issue_key, text, created) VALUES ('ABC-1', 'Karşı ekip bekleniyor', '2026-12-01 10:00:00')")
        i = call("issue_read", key="ABC-1")
        self.assertEqual(i["summary"], "Sıralama")
        self.assertEqual(i["issue_notes"][0]["text"], "Karşı ekip bekleniyor")
        self.assertEqual(i["tests"][0]["result"], "fail")


class ExternalChangeTests(unittest.TestCase):
    """Writes of the bridge are stamped per area so the open Radar window refreshes those screens."""
    def setUp(self):
        helpers.reset()

    def test_writes_stamp_their_areas_reads_do_not(self):
        self.assertEqual(store.external_changes(), {})
        call("notes_tree")
        self.assertEqual(store.external_changes(), {})
        call("notes_create_page", title="AI notu", notebook="AI", section="Genel", create_missing=True, text="x")
        first = store.external_changes()
        self.assertEqual(list(first), ["notes"])
        call("work_log", text="did a thing")
        self.assertGreater(store.external_changes()["notes"], first["notes"])  # always moves, even within one tick
        call("task_create", title="Kart")
        call("followup_create", title="Ali'den dönüş")
        call("package_create", name="Paket")
        self.assertEqual(sorted(store.external_changes()), ["followups", "issues", "notes", "tasks"])

    def test_failed_write_and_broken_file(self):
        err("notes_create_page", title="x", notebook="Yok", section="Yok")
        self.assertEqual(store.external_changes(), {})
        with open(store._external_file(), "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(store.external_changes(), {})
        call("task_create", title="Kart")
        self.assertEqual(list(store.external_changes()), ["tasks"])


if __name__ == "__main__":
    unittest.main()
