import os
import unittest

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import jira, notes, store
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64


class SanitizerTests(unittest.TestCase):
    def test_dangerous_content_removed(self):
        html, text, imgs = notes.sanitize(
            '<p style="color:red" onclick="steal()">Merhaba <b>dünya</b></p><script>alert(1)</script>'
            '<iframe src="https://x"></iframe><img src="https://evil/x.png"><img src="data:image/png;base64,AAA">'
            '<a href="javascript:alert(1)">kötü</a><a href="https://jira.example.com/browse/DEMO-1">iyi</a>'
            '<style>body{display:none}</style><svg><script>x</script></svg>')
        self.assertNotIn("script", html)
        self.assertNotIn("style", html)
        self.assertNotIn("onclick", html)
        self.assertNotIn("iframe", html)
        self.assertNotIn("evil", html)
        self.assertNotIn("data:", html)
        self.assertNotIn("javascript", html)
        self.assertIn('<a href="https://jira.example.com/browse/DEMO-1" target="_blank" rel="noopener noreferrer">iyi</a>', html)
        self.assertIn("Merhaba dünya", text)
        self.assertEqual(imgs, [])

    def test_allowed_structure_kept(self):
        img = "a" * 32
        html, _t, imgs = notes.sanitize(f'<h2>Başlık</h2><ul class="check x"><li data-checked="1">bitti</li><li data-checked="9">?</li></ul>'
                                        f'<table><tr><td colspan="2">a</td><td colspan="999">b</td></tr></table>'
                                        f'<img src="/notes-img/{img}.webp?k=SECRET" onerror="x()"><strong>k</strong><em>i</em>')
        self.assertIn('<ul class="check"><li data-checked="1">bitti</li><li>?</li></ul>', html)
        self.assertIn('<td colspan="2">a</td><td>b</td>', html)
        self.assertIn(f'<img src="/notes-img/{img}.webp" loading="lazy" alt="">', html)  # session key stripped
        self.assertNotIn("SECRET", html)
        self.assertIn("<b>k</b><i>i</i>", html)
        self.assertEqual(imgs, [img])

    def test_unclosed_and_entities(self):
        html, text, _i = notes.sanitize("<p>a &lt;b&gt; <b>kalın<i>x</p>")
        self.assertEqual(html, "<p>a &lt;b&gt; <b>kalın<i>x</i></b></p>")
        self.assertIn("a <b> kalınx", text)

    def test_callout_box_kept_with_known_kind_only(self):
        html, _t, _i = notes.sanitize('<div class="callout warn fold-hide" style="x">dikkat</div><div class="callout evil">a</div>'
                                      '<div class="other">b</div>')
        self.assertEqual(html, '<div class="callout warn">dikkat</div><div class="callout info">a</div><div>b</div>')

    def test_page_link_kept_with_numeric_id_only(self):
        html, _t, _i = notes.sanitize('<a class="pl x" data-page="12" href="javascript:alert(1)" onclick="y">Plan</a>'
                                      '<a data-page="abc" href="#">bad</a>')
        self.assertEqual(html, '<a class="pl" data-page="12" href="#">Plan</a><a>bad</a>')
        self.assertEqual(notes.page_refs('<a data-page="3">a</a><a data-page="3">b</a><a data-page="5">c</a>'), [3, 5])

    def test_keys_only_for_known_projects(self):
        self.assertEqual(notes.extract_keys("DEMO-7245, APP-152; UTF-8 ISO-8859 DEMO-7245", {"DEMO", "APP"}), ["DEMO-7245", "APP-152"])

    def test_fold(self):
        self.assertEqual(notes.fold("Dış Hat İSTANBUL Çağrı Öğün Şüphe"), "dis hat istanbul cagri ogun suphe")
        self.assertEqual(len(notes.fold("İıIi")), 4)


class NotesApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        for d in (notes.IMG_DIR, notes.BACKUP_DIR):
            if os.path.isdir(d):
                for f in os.listdir(d):
                    p = os.path.join(d, f)
                    if os.path.isfile(p):
                        os.remove(p)
        install_fake(FakeJira())
        store.upsert_issues([jira.normalize(raw_issue("DEMO-7245", "IDM işi")), jira.normalize(raw_issue("APP-152", "LOGIN"))])
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def req(self, method, url, body=None, **kw):
        return getattr(self.c, method)(url, json=body, headers=self.h, base_url=BASE, **kw)

    def first_section(self):
        tree = self.req("get", "/api/notes/tree").get_json()["tree"]
        return tree, tree["sections"][0]["id"]

    def test_default_notebook_and_page_flow(self):
        tree, sid = self.first_section()
        self.assertEqual([n["name"] for n in tree["notebooks"]], ["My notes"])
        pid = self.req("post", "/api/notes/pages", {"section_id": sid, "title": ""}).get_json()["id"]
        r = self.req("put", f"/api/notes/pages/{pid}", {"title": "Kargo toplantısı",
                                                         "html": "<p>Dış hat ödemesinde DEMO-7245 ve APP-152 konuşuldu</p>"}).get_json()["page"]
        self.assertEqual(r["keys"], ["APP-152", "DEMO-7245"])
        page = self.req("get", f"/api/notes/pages/{pid}").get_json()["page"]
        self.assertEqual((page["title"], page["notebook"], page["section"]), ("Kargo toplantısı", "My notes", "General"))
        # the issue panel lists the page
        issue = self.req("get", "/api/issues/DEMO-7245").get_json()["issue"]
        self.assertEqual([p["title"] for p in issue["note_pages"]], ["Kargo toplantısı"])
        # tree carries titles only
        t = self.req("get", "/api/notes/tree").get_json()["tree"]
        self.assertNotIn("html", t["pages"][0])
        self.assertEqual(page["words"], 7)

    def test_page_links_and_backlinks(self):
        _tree, sid = self.first_section()
        a = self.req("post", "/api/notes/pages", {"section_id": sid, "title": "Bug analizi"}).get_json()["id"]
        b = self.req("post", "/api/notes/pages", {"section_id": sid, "title": "Toplantı"}).get_json()["id"]
        link = f'<p>Bkz. <a class="pl" data-page="{a}" href="#">Bug analizi</a> ve kendisi <a data-page="{b}">x</a></p>'
        self.req("put", f"/api/notes/pages/{b}", {"html": link})
        back = self.req("get", f"/api/notes/pages/{a}").get_json()["page"]["backlinks"]
        self.assertEqual([(x["id"], x["title"]) for x in back], [(b, "Toplantı")])
        # a page linking to itself is not its own backlink
        self.assertEqual(self.req("get", f"/api/notes/pages/{b}").get_json()["page"]["backlinks"], [])
        # removing the link removes the backlink; deleting the linking page cleans up too
        self.req("put", f"/api/notes/pages/{b}", {"html": "<p>yok</p>"})
        self.assertEqual(self.req("get", f"/api/notes/pages/{a}").get_json()["page"]["backlinks"], [])
        self.req("put", f"/api/notes/pages/{b}", {"html": link})
        self.req("delete", f"/api/notes/pages/{b}")
        self.assertEqual(self.req("get", f"/api/notes/pages/{a}").get_json()["page"]["backlinks"], [])
        with store.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM page_refs").fetchone()[0], 0)

    def test_search_without_turkish_letters(self):
        _t, sid = self.first_section()
        pid = notes.create_page(sid, "Kargo toplantısı")
        notes.save_page(pid, None, "<p>Dış hat ödemesinde DOMESTIC gider</p>")
        other = notes.create_page(sid, "Başka")
        notes.save_page(other, None, "<p>alakasız</p>")
        for q in ("toplanti", "dis hat", "ÖDEME", "domes"):
            res = self.req("get", "/api/notes/search?q=" + q).get_json()["results"]
            self.assertEqual([r["id"] for r in res], [pid], q)
        res = self.req("get", "/api/notes/search?q=dis hat").get_json()["results"][0]
        marked = [p["t"] for p in res["snippet"]["parts"] if p.get("m")]
        self.assertEqual(marked, ["Dış", "hat"])  # original letters are shown
        notes.save_page(pid, None, "<p>yeni metin</p>")  # index follows edits
        self.assertEqual(self.req("get", "/api/notes/search?q=domestic").get_json()["results"], [])

    def test_search_ranking_and_query_rules(self):
        _t, sid = self.first_section()
        body = notes.create_page(sid, "Haftalık özet")
        notes.save_page(body, None, "<p>Kargo tarafında gate change sonrası mesaj gitmiyor</p>")
        title = notes.create_page(sid, "Kargo gate change akışı")
        notes.save_page(title, None, "<p>ayrıntılar</p>")
        nb = notes.create_notebook("Work log")
        log_sec = notes.create_section(nb, "2026-12")
        log = notes.create_page(log_sec, "Kargo gate change")
        notes.save_page(log, None, "<p>Kargo gate change bakıldı</p>")
        # title match first, the agent's work log after the analyst's own notes
        self.assertEqual([r["id"] for r in notes.search("kargo gate")], [title, body, log])
        # two letters: whole words only ("ga" does not find "gate")
        self.assertEqual(notes.search("ga"), [])
        # "exact phrase"
        self.assertEqual({r["id"] for r in notes.search('"change sonrası"')}, {body})
        self.assertEqual(notes.search('"sonrası change"'), [])
        # Jira keys in notes are found as written
        k = notes.create_page(sid, "Kontrol")
        notes.save_page(k, None, "<p>DEMO-7245 develop'ta var</p>")
        self.assertEqual([r["id"] for r in notes.search("DEMO-7245")], [k])
        self.assertEqual(notes.search("DEMO-7246"), [])
        # scope of Ctrl+K
        r = self.req("get", "/api/find?q=gate&scope=notes").get_json()
        self.assertEqual((len(r["pages"]), r["tasks"]), (3, []))
        self.assertEqual(self.req("get", "/api/find?q=gate&scope=tasks").get_json()["pages"], [])
        self.assertEqual(self.req("get", "/api/find?q=gate&scope=bad").get_json(), {"pages": [], "tasks": []})

    def test_images_upload_serve_and_cleanup(self):
        _t, sid = self.first_section()
        r = self.c.post("/api/notes/images", data=WEBP, headers=dict(self.h, **{"Content-Type": "image/webp"}), base_url=BASE)
        img = r.get_json()["image"]
        self.assertTrue(img["url"].endswith(".webp"))
        self.assertEqual(self.c.get(img["url"], base_url=BASE).status_code, 403)  # key required
        self.assertEqual(self.c.get(img["url"] + "?k=" + API_KEY, base_url=BASE).status_code, 200)
        bad = self.c.post("/api/notes/images", data=b"GIF89a....", headers=self.h, base_url=BASE)
        self.assertEqual(bad.status_code, 400)
        pid = notes.create_page(sid, "resimli")
        notes.save_page(pid, None, f'<p>x</p><img src="{img["url"]}?k={API_KEY}">')
        path = os.path.join(notes.IMG_DIR, img["url"].rsplit("/", 1)[1])
        self.assertTrue(os.path.exists(path))
        self.assertEqual(notes.stats()["images"], 1)
        notes.delete_page(pid)
        self.assertFalse(os.path.exists(path))  # the page's images go with it
        self.assertEqual(notes.stats()["images"], 0)

    def test_notebook_section_delete_and_move(self):
        nb = self.req("post", "/api/notes/notebooks", {"name": "Toplantılar"}).get_json()
        tree = nb["tree"]
        sec2 = [s for s in tree["sections"] if s["notebook_id"] == nb["id"]][0]["id"]
        sec_new = self.req("post", "/api/notes/sections", {"notebook_id": nb["id"], "name": "Sprint 8"}).get_json()["id"]
        pid = notes.create_page(sec2, "taşınacak")
        self.req("patch", f"/api/notes/pages/{pid}", {"section_id": sec_new})
        self.assertEqual(notes.get_page(pid)["section"], "Sprint 8")
        self.assertEqual(self.req("patch", f"/api/notes/notebooks/{nb['id']}", {"name": ""}).status_code, 400)
        r = self.req("delete", f"/api/notes/notebooks/{nb['id']}").get_json()
        self.assertEqual(r["deleted"], 1)
        self.assertIsNone(notes.get_page(pid))
        self.assertEqual(notes.search("taşınacak"), [])

    def test_colour_icon_pin_order_and_template(self):
        tree, sid = self.first_section()
        nb1 = tree["notebooks"][0]["id"]
        nb2 = self.req("post", "/api/notes/notebooks", {"name": "APP"}).get_json()["id"]
        t = self.req("patch", f"/api/notes/notebooks/{nb2}", {"color": "teal"}).get_json()["tree"]
        self.assertEqual({n["id"]: n["color"] for n in t["notebooks"]}, {nb1: "", nb2: "teal"})
        self.assertEqual(self.req("patch", f"/api/notes/notebooks/{nb2}", {"color": "neon"}).status_code, 400)
        # notebook order, then a section dragged into the other notebook
        t = self.req("post", "/api/notes/order", {"kind": "notebooks", "ids": [nb2, nb1]}).get_json()["tree"]
        self.assertEqual([n["id"] for n in t["notebooks"]], [nb2, nb1])
        sec2 = [s["id"] for s in t["sections"] if s["notebook_id"] == nb2][0]
        t = self.req("post", "/api/notes/order", {"kind": "sections", "notebook_id": nb2, "ids": [sid, sec2]}).get_json()["tree"]
        self.assertEqual([s["id"] for s in t["sections"] if s["notebook_id"] == nb2], [sid, sec2])
        self.assertEqual([s["id"] for s in t["sections"] if s["notebook_id"] == nb1], [])
        # a page from a template: html is sanitized, icon kept; icon / pin do not change "updated"
        r = self.req("post", "/api/notes/pages", {"section_id": sid, "title": "Test notu", "icon": "🧪",
                                                  "html": '<h2>Case</h2><div class="callout info">TEST</div><script>x</script>'}).get_json()
        pid = r["id"]
        self.assertEqual(r["page"]["icon"], "🧪")
        self.assertIn('<div class="callout info">TEST</div>', r["page"]["html"])
        self.assertNotIn("script", r["page"]["html"])
        before = notes.get_page(pid)["updated"]
        self.req("patch", f"/api/notes/pages/{pid}", {"pinned": True, "icon": "🐞"})
        page = [p for p in self.req("get", "/api/notes/tree").get_json()["tree"]["pages"] if p["id"] == pid][0]
        self.assertEqual((page["pinned"], page["icon"], page["updated"]), (1, "🐞", before))
        self.assertEqual(self.req("patch", f"/api/notes/pages/{pid}", {"icon": "<b>x</b>"}).status_code, 400)

    def test_popout_window_limit_and_focus(self):
        from preflight import server
        _t, sid = self.first_section()
        pids = [notes.create_page(sid, f"p{i}") for i in range(4)]
        server.state.pop("open_window", None)
        r = self.req("post", "/api/notes/popout", {"page_id": pids[0]}).get_json()
        self.assertEqual(r, {"mode": "browser", "url": f"/?note={pids[0]}"})  # no native window: the page opens it

        class Events:
            def __init__(self):
                self.closed = self

            def __iadd__(self, fn):
                self.fn = fn
                return self

        class Win:
            def __init__(self, url, title):
                self.url, self.title, self.events, self.shown, self.on_top = url, title, Events(), 0, False

            def restore(self):
                pass

            def show(self):
                self.shown += 1
        made = []
        server.state["open_window"] = lambda url, title: made.append(Win(url, title)) or made[-1]
        server.state["popouts"] = {}
        try:
            for pid in pids[:3]:
                self.assertEqual(self.req("post", "/api/notes/popout", {"page_id": pid}).get_json()["existing"], False)
            self.assertTrue(made[0].url.endswith(f"/?note={pids[0]}&native=1"))
            self.assertEqual(made[0].title, "p0")
            again = self.req("post", "/api/notes/popout", {"page_id": pids[0]}).get_json()
            self.assertEqual((again["existing"], len(made), made[0].shown), (True, 3, 1))  # brought forward, not reopened
            self.assertEqual(self.req("post", "/api/notes/popout", {"page_id": pids[3]}).status_code, 400)  # limit 3
            made[1].events.fn()  # user closes one window
            self.assertEqual(self.req("post", "/api/notes/popout", {"page_id": pids[3]}).get_json()["existing"], False)
            top = self.req("post", f"/api/notes/popout/{pids[3]}/top", {"on": True}).get_json()
            self.assertEqual((top["ok"], made[3].on_top), (True, True))
            self.assertEqual(self.req("post", "/api/notes/popout", {"page_id": 99999}).status_code, 404)
        finally:
            server.state.pop("open_window", None)
            server.state.pop("popouts", None)

    def test_global_search_pages_and_tasks(self):
        from preflight import tasks
        _t, sid = self.first_section()
        pid = notes.create_page(sid, "Kargo toplantısı")
        notes.save_page(pid, None, "<p>Dış hat ödemesinde DOMESTIC gider</p>")
        tid = tasks.create_task("Ödeme tipi kontrolü", issue_key="DEMO-7245")
        tasks.create_task("Başka iş")
        r = self.req("get", "/api/find?q=odeme").get_json()
        self.assertEqual([p["id"] for p in r["pages"]], [pid])
        self.assertEqual([t["id"] for t in r["tasks"]], [tid])
        self.assertEqual([t["id"] for t in self.req("get", "/api/find?q=demo-7245").get_json()["tasks"]], [tid])
        self.assertEqual(self.req("get", "/api/find?q=u").get_json(), {"pages": [], "tasks": []})
        self.assertEqual(self.c.get("/api/find?q=odeme", base_url=BASE).status_code, 403)

    def test_backup_once_a_day(self):
        _t, sid = self.first_section()
        pid = notes.create_page(sid, "yedek")
        notes.save_page(pid, None, "<p>x</p>")  # first save of the day makes the backup
        files = [f for f in os.listdir(notes.BACKUP_DIR) if f.endswith(".db")]
        self.assertEqual(len(files), 1)
        self.assertIsNone(notes.backup_daily())  # second call the same day does nothing
        self.assertIsNotNone(notes.backup_daily(force=True))

    def test_notes_api_needs_key(self):
        self.assertEqual(self.c.get("/api/notes/tree", base_url=BASE).status_code, 403)

    def test_storage_includes_notes(self):
        st = self.req("get", "/api/storage").get_json()["storage"]
        self.assertIn("notes", st)
        self.assertEqual(st["notes"]["pages"], 0)


if __name__ == "__main__":
    unittest.main()
