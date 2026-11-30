import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests import helpers
from tests.helpers import FakeJira, install_fake, raw_issue

from preflight import config, jira, store, sync, tasks
from preflight.server import API_KEY, app

BASE = "http://127.0.0.1:5180"


class Clock:
    """Replaces tasks.now so focus sessions can be timed without waiting."""

    def __init__(self):
        self.t = datetime(2026, 11, 29, 9, 0, 0)

    def __call__(self):
        return self.t.strftime(tasks.TIME_FMT)

    def add(self, seconds):
        self.t += timedelta(seconds=seconds)


class TaskTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        cols = tasks.list_columns()
        self.todo, self.doing, self.done = (c["id"] for c in cols)

    def order(self, cid):
        return [t["title"] for t in tasks.list_tasks() if t["column_id"] == cid]

    def test_default_columns(self):
        cols = tasks.list_columns()
        self.assertEqual([(c["name"], c["is_done"]) for c in cols], [("To do", 0), ("In progress", 0), ("Done", 1)])

    def test_move_keeps_order_in_both_columns(self):
        ids = {n: tasks.create_task(n) for n in "ABCD"}  # first open column, appended in order
        self.assertEqual(self.order(self.todo), list("ABCD"))
        tasks.move_task(ids["D"], self.todo, 0)          # inside the column
        self.assertEqual(self.order(self.todo), list("DABC"))
        tasks.move_task(ids["A"], self.doing, 0)         # to another column
        tasks.move_task(ids["B"], self.doing, 0)
        tasks.move_task(ids["C"], self.doing, 1)
        self.assertEqual(self.order(self.todo), ["D"])
        self.assertEqual(self.order(self.doing), ["B", "C", "A"])
        tasks.move_task(ids["A"], self.doing, 99)        # past the end = last
        self.assertEqual(self.order(self.doing), ["B", "C", "A"])
        positions = [t["position"] for t in tasks.list_tasks() if t["column_id"] == self.doing]
        self.assertEqual(positions, [0, 1, 2])            # no gaps after moves
        tasks.create_task("E", column_id=self.doing, position=1)
        self.assertEqual(self.order(self.doing), ["B", "E", "C", "A"])

    def test_done_column_stamps_and_clears_done_at(self):
        tid = tasks.create_task("rapor")
        self.assertIsNone(tasks.get_task(tid)["done_at"])
        self.assertEqual(tasks.open_count(), 1)
        tasks.move_task(tid, self.done)
        self.assertTrue(tasks.get_task(tid)["done_at"])
        self.assertEqual(tasks.open_count(), 0)
        tasks.move_task(tid, self.doing)
        self.assertIsNone(tasks.get_task(tid)["done_at"])

    def test_one_card_per_jira_key(self):
        tid = tasks.create_task("Kargo dış hat", issue_key="app-32")
        self.assertEqual(tasks.get_task(tid)["issue_key"], "APP-32")
        with self.assertRaises(tasks.DuplicateKey) as cm:
            tasks.create_task("ikinci kart", issue_key="APP-32")
        self.assertEqual(cm.exception.task_id, tid)
        other = tasks.create_task("başka")
        with self.assertRaises(tasks.DuplicateKey):
            tasks.update_task(other, issue_key="APP-32")
        tasks.update_task(tid, issue_key=None)          # unlinking frees the key
        tasks.update_task(other, issue_key="APP-32")
        self.assertEqual(tasks.task_for_key("APP-32"), other)
        with self.assertRaises(ValueError):
            tasks.create_task("x", issue_key="DEMO 12")

    def test_deleting_project_leaves_tasks_without_project(self):
        pid = tasks.create_project("DEMO-APP", "teal")
        keep = tasks.create_project("Backend")
        a = tasks.create_task("bildirim", project_id=pid)
        b = tasks.create_task("kuyruk", project_id=keep)
        with self.assertRaises(ValueError):
            tasks.create_project("demo-app")             # same name, other case
        self.assertEqual(tasks.delete_project(pid), 1)
        self.assertIsNone(tasks.get_task(a)["project_id"])
        self.assertEqual(tasks.get_task(b)["project_id"], keep)
        self.assertEqual([p["name"] for p in tasks.list_projects()], ["Backend"])

    def test_tags_checklist_and_archive(self):
        t1 = store.create_tag("acil", "red")
        tid = tasks.create_task("test", tags=[t1, 999], checklist=[{"text": "senaryo", "done": True}, {"text": " "},
                                                                   {"text": "log"}])
        t = tasks.get_task(tid)
        self.assertEqual(t["tags"], [t1])                 # unknown tag ignored
        self.assertEqual(t["checklist"], [{"text": "senaryo", "done": True}, {"text": "log", "done": False}])
        store.delete_tag(t1)
        self.assertEqual(tasks.get_task(tid)["tags"], [])
        tasks.update_task(tid, archived=True)
        self.assertEqual(tasks.list_tasks(), [])
        self.assertEqual([x["id"] for x in tasks.list_tasks(archived=True)], [tid])

    def test_column_delete_rules(self):
        tasks.create_task("dolu", column_id=self.doing)
        with self.assertRaises(ValueError):
            tasks.delete_column(self.doing)
        extra = tasks.create_column("Bekliyor")
        tasks.delete_column(extra)
        tasks.order_columns([self.done, self.doing, self.todo])
        self.assertEqual([c["name"] for c in tasks.list_columns()], ["Done", "In progress", "To do"])

    def test_external_id_prevents_double_import(self):
        tasks.create_task("aktarılan", external_id="sp-abc")
        with self.assertRaises(ValueError):
            tasks.create_task("aktarılan", external_id="sp-abc")

    def test_sync_does_not_touch_tasks(self):
        fake = install_fake(FakeJira(boards={11: {"name": "DEMO Board", "project": "DEMO", "issues": [
            raw_issue("DEMO-1", "İş 1"), raw_issue("DEMO-2", "Dev görevi", itype="Development Task")]}}))
        config.update(lambda c: c.update(boards=[{"id": 11, "name": "DEMO Board", "project": "DEMO"}]))
        pid = tasks.create_project("DEMO")
        tid = tasks.create_task("İş 1 analizi", project_id=pid, issue_key="DEMO-1", column_id=self.doing)
        dev = tasks.create_task("dev takibi", issue_key="DEMO-2")
        store.upsert_issues([jira.normalize(raw_issue("DEMO-2", "Dev görevi", itype="Development Task"))])
        snap = ("jira_summary", "jira_status", "jira_cat")  # the card's copy of the issue state follows Jira
        mine = lambda: [{k: v for k, v in t.items() if k not in snap} for t in tasks.list_tasks()]
        before = (mine(), tasks.list_projects(), tasks.list_columns())
        sync.run_now(full=True)
        sync.run_now(full=True)
        self.assertTrue(fake.calls)
        self.assertEqual((mine(), tasks.list_projects(), tasks.list_columns()), before)
        self.assertEqual(tasks.get_task(tid)["jira_status"], "In Progress")
        self.assertEqual(tasks.get_task(tid)["issue_key"], "DEMO-1")
        # a hidden-type issue that is on the board stays in the cache (card keeps its last known status)
        self.assertTrue(store.issue_exists("DEMO-2"))
        self.assertEqual(tasks.get_task(dev)["issue_key"], "DEMO-2")


class FocusTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.clock = Clock()
        p = mock.patch.object(tasks, "now", self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.tid = tasks.create_task("APP-32 analizi")

    def test_pause_resume_and_finish(self):
        s = tasks.start_session(self.tid, "focus", 25)
        self.assertEqual((s["state"], s["remaining_sec"], s["task_title"]), ("running", 1500, "APP-32 analizi"))
        self.clock.add(600)
        tasks.pause_session()
        self.clock.add(300)                              # paused: does not count
        s = tasks.current_session()
        self.assertEqual((s["state"], s["elapsed_sec"]), ("paused", 600))
        tasks.resume_session()
        self.clock.add(900)
        s = tasks.finish_session()
        self.assertEqual((s["actual_sec"], s["completed"], s["paused_sec"]), (1500, 1, 300))
        self.assertIsNone(tasks.current_session())
        t = tasks.get_task(self.tid)
        self.assertEqual((t["focus_sec"], t["focus_count"], len(t["sessions"])), (1500, 1, 1))

    def test_early_finish_is_half_and_new_start_closes_running(self):
        tasks.start_session(self.tid, "focus", 25)
        self.clock.add(120)
        s = tasks.start_session(None, "short_break", 5)  # second start closes the first as partial
        self.assertIsNone(s["task_id"])
        first = tasks.get_task(self.tid)["sessions"][0]
        self.assertEqual((first["actual_sec"], first["completed"]), (120, 0))
        self.clock.add(60)
        self.assertEqual(tasks.finish_session()["completed"], 0)
        with self.assertRaises(ValueError):
            tasks.start_session(self.tid, "nap", 5)
        with self.assertRaises(ValueError):
            tasks.start_session(self.tid, "focus", 0)

    def test_abandoned_session_capped_at_planned(self):
        tasks.start_session(self.tid, "focus", 25)
        self.clock.add(5 * 3600)                         # app was closed for hours
        s = tasks.close_abandoned()
        self.assertEqual((s["actual_sec"], s["completed"]), (1500, 0))
        self.assertIsNone(tasks.close_abandoned())

    def test_deleting_task_removes_its_sessions(self):
        tasks.start_session(self.tid, "focus", 1)
        self.clock.add(60)
        tasks.finish_session()
        tasks.delete_task(self.tid)
        self.assertEqual(tasks.stats()["sessions"], 0)


class TasksApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def req(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body, headers=self.h, base_url=BASE)

    def test_board_flow(self):
        b = self.req("get", "/api/tasks/board").get_json()
        self.assertEqual(len(b["columns"]), 3)
        self.assertEqual((b["tasks"], b["projects"], b["open_count"]), ([], [], 0))
        pid = self.req("post", "/api/projects", {"name": "DEMO-APP", "color": "teal"}).get_json()["id"]
        r = self.req("post", "/api/tasks", {"title": "Login timeout alert", "project_id": pid, "issue_key": "APP-32"}).get_json()
        tid = r["task"]["id"]
        self.assertEqual((r["task"]["project_id"], r["open_count"]), (pid, 1))
        dup = self.req("post", "/api/tasks", {"title": "tekrar", "issue_key": "APP-32"})
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["task_id"], tid)
        done = b["columns"][2]["id"]
        r = self.req("post", f"/api/tasks/{tid}/move", {"column_id": done, "position": 0}).get_json()
        self.assertTrue(r["task"]["done_at"])
        self.assertEqual(r["open_count"], 0)
        r = self.req("patch", f"/api/tasks/{tid}", {"note": "Kargoya DOMESTIC gidiyor", "estimate_min": "90"}).get_json()
        self.assertEqual((r["task"]["note"], r["task"]["estimate_min"]), ("Kargoya DOMESTIC gidiyor", 90))
        self.assertEqual(self.req("patch", f"/api/tasks/{tid}", {"title": " "}).status_code, 400)
        self.assertEqual(self.req("get", f"/api/tasks?ids={tid}").get_json()["tasks"][0]["id"], tid)
        self.assertEqual(self.req("delete", f"/api/projects/{pid}").get_json()["moved"], 1)
        self.assertEqual(self.req("delete", f"/api/tasks/{tid}").get_json()["open_count"], 0)
        self.assertEqual(self.req("get", f"/api/tasks/{tid}").status_code, 404)

    def test_pomodoro_uses_settings(self):
        self.req("post", "/api/settings", {"pomodoro": {"focus_min": 50, "short_min": 10, "sound": 0}})
        st = self.req("get", "/api/pomodoro").get_json()
        self.assertEqual((st["settings"]["focus_min"], st["settings"]["long_min"], st["settings"]["sound"]), (50, 15, False))
        self.assertIsNone(st["session"])
        s = self.req("post", "/api/pomodoro/start", {}).get_json()["session"]
        self.assertEqual((s["kind"], s["planned_min"], s["task_id"]), ("focus", 50, None))
        self.assertEqual(self.req("post", "/api/pomodoro/pause").get_json()["session"]["state"], "paused")
        self.assertEqual(self.req("post", "/api/pomodoro/resume").get_json()["session"]["state"], "running")
        r = self.req("post", "/api/pomodoro/finish", {"completed": False}).get_json()
        self.assertEqual((r["session"], r["ended"]["state"], r["today"]["count"]), (None, "ended", 0))
        self.assertEqual(self.req("post", "/api/pomodoro/pause").status_code, 400)
        b = self.req("post", "/api/pomodoro/start", {"kind": "break", "task_id": 5}).get_json()["session"]
        self.assertEqual((b["kind"], b["planned_min"], b["task_id"]), ("short_break", 10, None))
        bad = self.req("post", "/api/settings", {"pomodoro": {"focus_min": 500}})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(config.load()["pomodoro"]["focus_min"], 50)

    def test_needs_key_and_header(self):
        self.assertEqual(self.c.get("/api/tasks/board", base_url=BASE).status_code, 403)
        self.assertEqual(self.c.post("/api/tasks", json={"title": "x"}, headers={"X-PF-Key": API_KEY},
                                     base_url=BASE).status_code, 403)



class BoardScreenTests(unittest.TestCase):
    """What the Görevler screen (4.2) relies on."""

    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        self.todo, self.doing, self.done = (c["id"] for c in tasks.list_columns())

    def order(self, cid):
        return [t["title"] for t in tasks.list_tasks() if t["column_id"] == cid]

    def test_drop_next_to_a_card_ignores_hidden_cards(self):
        ids = {n: tasks.create_task(n, column_id=self.doing) for n in "ABCDE"}
        x = tasks.create_task("X")
        # the screen hides B and C (filter): dropping X "before D" must land right before D, not at index 1
        tasks.move_task(x, self.doing, position=1, before_id=ids["D"])
        self.assertEqual(self.order(self.doing), list("ABCXDE"))
        tasks.move_task(x, self.doing, after_id=ids["A"])
        self.assertEqual(self.order(self.doing), list("AXBCDE"))
        tasks.move_task(x, self.doing, before_id=999)      # unknown neighbour: falls back to the end
        self.assertEqual(self.order(self.doing), list("ABCDEX"))

    def test_old_done_cards_leave_the_board(self):
        clock = Clock()
        with mock.patch.object(tasks, "now", clock):
            old = tasks.create_task("eski", column_id=self.done)
            clock.add(10 * 86400)
            recent = tasks.create_task("yeni", column_id=self.done)
            hidden = tasks.create_task("gizli")
            tasks.update_task(hidden, archived=True)
            clock.add(5 * 86400)                            # 'eski' done 15 days ago, 'yeni' 5 days ago
            board = [t["id"] for t in tasks.list_tasks()]
            archive = [t["id"] for t in tasks.list_tasks(archived=True)]
        self.assertIn(recent, board)
        self.assertNotIn(old, board)
        self.assertEqual(sorted(archive), sorted([old, hidden]))
        self.assertEqual(tasks.open_count(), 0)

    def test_note_page_link(self):
        from preflight import notes
        tid = tasks.create_task("Kargo akışı", issue_key="DEMO-7160")
        pid = tasks.create_note_page(tid)
        t = tasks.get_task(tid)
        self.assertEqual((t["note_page_id"], t["note_page"]["title"]), (pid, "Kargo akışı"))
        self.assertIn("DEMO-7160", notes.get_page(pid)["html"])  # linked to the issue once its project is known
        with self.assertRaises(ValueError):
            tasks.update_task(tid, note_page_id=99999)
        notes.delete_page(pid)                                         # deleting the page unlinks the card
        t = tasks.get_task(tid)
        self.assertEqual((t["note_page_id"], t["note_page"]), (None, None))

    def test_state_carries_open_count_and_move_api_takes_neighbours(self):
        c = app.test_client()
        h = {"X-PF-Key": API_KEY, "X-PF": "1"}
        a, b = tasks.create_task("a"), tasks.create_task("b")
        self.assertEqual(c.get("/api/state", headers=h, base_url=BASE).get_json()["tasks_open"], 2)
        r = c.post(f"/api/tasks/{b}/move", json={"column_id": self.todo, "before_id": a}, headers=h, base_url=BASE)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.order(self.todo), ["b", "a"])
        r = c.post(f"/api/tasks/{a}/note-page", json={}, headers=h, base_url=BASE).get_json()
        self.assertEqual(r["task"]["note_page_id"], r["page_id"])


class TakeIssueTests(unittest.TestCase):
    """4.3: Maddeler > "Board'a al (yapıyorum)"."""

    def setUp(self):
        helpers.reset()
        install_fake(FakeJira())
        self.todo, self.doing, self.done = (c["id"] for c in tasks.list_columns())
        store.upsert_issues([jira.normalize(raw_issue("APP-32", "Login timeout alert")),
                             jira.normalize(raw_issue("DEMO-7", "Gantt filtresi", status="Analysis")),
                             jira.normalize(raw_issue("RIV-1", "Backend kuyruğu"))])
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}

    def req(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body, headers=self.h, base_url=BASE)

    def test_take_lands_in_doing_with_guessed_project(self):
        config.update(lambda c: c.update(task_project_rules=[{"prefix": "APP", "project": "DEMO-APP"},
                                                             {"prefix": "DEMO", "project": "DEMO"}]))
        tasks.create_task("eski", column_id=self.doing)
        r = self.req("post", "/api/tasks/take", {"keys": ["APP-32", "demo-7", "RIV-1", "APP-32"]}).get_json()
        self.assertEqual(len(r["created"]), 3)
        self.assertEqual(r["open_count"], 4)
        cards = {t["issue_key"]: t for t in r["tasks"]}
        self.assertEqual({t["column_id"] for t in cards.values()}, {self.doing})
        names = {p["id"]: p["name"] for p in tasks.list_projects()}
        self.assertEqual(names[cards["APP-32"]["project_id"]], "DEMO-APP")   # created by the rule
        self.assertEqual(names[cards["DEMO-7"]["project_id"]], "DEMO")
        self.assertIsNone(cards["RIV-1"]["project_id"])                        # no rule
        self.assertEqual(cards["APP-32"]["title"], "Login timeout alert")           # Jira summary by default
        self.assertEqual(cards["DEMO-7"]["jira_status"], "Analysis")
        order = [t["title"] for t in tasks.list_tasks() if t["column_id"] == self.doing]
        self.assertEqual(order[-1], "eski")                                     # taken cards go on top
        tasks.take_issues(["DEMO-8"])                                           # existing project is reused
        self.assertEqual(sum(1 for p in tasks.list_projects() if p["name"].upper() == "DEMO"), 1)

    def test_second_take_brings_the_card_forward(self):
        first = tasks.take_issues(["APP-32"])["created"][0]
        r = tasks.take_issues(["APP-32"])
        self.assertEqual((r["created"], r["existing"]), ([], [first]))
        self.assertEqual(len([t for t in tasks.list_tasks() if t["issue_key"] == "APP-32"]), 1)
        # archived card comes back to "In progress" instead of a second card
        tasks.move_task(first, self.done)
        tasks.update_task(first, archived=True)
        r = tasks.take_issues(["APP-32"])
        self.assertEqual(r["restored"], [first])
        t = tasks.get_task(first)
        self.assertEqual((t["archived"], t["column_id"], t["done_at"]), (0, self.doing, None))

    def test_rules_from_settings(self):
        r = self.req("post", "/api/settings", {"task_project_rules": [{"prefix": "app", "project": "APP işleri"},
                                                                       {"prefix": "", "project": ""}]})
        self.assertEqual(r.get_json()["config"]["task_project_rules"], [{"prefix": "APP", "project": "APP işleri"}])
        tid = tasks.take_issues(["APP-32"])["created"][0]
        self.assertEqual(tasks.list_projects()[0]["name"], "APP işleri")
        self.assertEqual(tasks.get_task(tid)["project_id"], tasks.list_projects()[0]["id"])
        tid = tasks.take_issues(["DEMO-7"])["created"][0]                     # DEMO rule was removed
        self.assertIsNone(tasks.get_task(tid)["project_id"])
        bad = self.req("post", "/api/settings", {"task_project_rules": [{"prefix": "APP", "project": ""}]})
        self.assertEqual(bad.status_code, 400)
        bad = self.req("post", "/api/settings", {"task_project_rules": [{"prefix": "APP", "project": "a"},
                                                                         {"prefix": "app", "project": "b"}]})
        self.assertEqual(bad.status_code, 400)

    def test_card_follows_jira_summary_unless_renamed(self):
        a = tasks.take_issues(["APP-32"])["created"][0]
        b = tasks.take_issues(["DEMO-7"])["created"][0]
        tasks.update_task(b, title="Benim başlığım")
        store.upsert_issues([jira.normalize(raw_issue("APP-32", "Login timeout alert (v2)", status="Done", cat="done")),
                             jira.normalize(raw_issue("DEMO-7", "Gantt filtresi yeni", status="Test"))])
        ta, tb = tasks.get_task(a), tasks.get_task(b)
        self.assertEqual((ta["title"], ta["jira_status"], ta["jira_cat"]), ("Login timeout alert (v2)", "Done", "done"))
        self.assertEqual(ta["column_id"], self.doing)                           # closed in Jira: card does not move
        self.assertEqual((tb["title"], tb["jira_summary"], tb["jira_status"]),
                         ("Benim başlığım", "Gantt filtresi yeni", "Test"))

    def test_card_keeps_last_known_state_when_issue_leaves_cache(self):
        tid = tasks.take_issues(["DEMO-7"])["created"][0]
        with store.connect() as con:
            con.execute("DELETE FROM issues WHERE key='DEMO-7'")
        t = tasks.get_task(tid)
        self.assertEqual((t["issue_key"], t["jira_summary"], t["jira_status"]), ("DEMO-7", "Gantt filtresi", "Analysis"))
        # a key that was never in Preflight still gets a card titled with the key
        tid = tasks.take_issues(["APP-999"])["created"][0]
        self.assertEqual((tasks.get_task(tid)["title"], tasks.get_task(tid)["jira_status"]), ("APP-999", None))

    def test_issue_list_carries_board_mark(self):
        tid = tasks.take_issues(["APP-32"])["created"][0]
        tasks.take_issues(["DEMO-7"])
        tasks.move_task(tasks.task_for_key("DEMO-7"), self.done)
        marks = {i["key"]: i["task"] for i in store.list_issues()}
        self.assertEqual(marks["APP-32"], {"id": tid, "state": "open"})
        self.assertEqual(marks["DEMO-7"]["state"], "done")
        self.assertIsNone(marks["RIV-1"])
        self.assertEqual(store.get_issue("APP-32")["task"]["id"], tid)
        tasks.update_task(tid, archived=True)
        self.assertEqual(store.list_issues(["APP-32"])[0]["task"]["state"], "archived")

    def test_older_database_gets_last_known_state_once(self):
        tid = tasks.create_task("Login timeout alert", issue_key="APP-32")
        with store.connect() as con:  # a 0.14 database had no snapshot columns
            for col in ("jira_summary", "jira_status", "jira_cat"):
                con.execute(f"ALTER TABLE tasks DROP COLUMN {col}")
        store._ready.clear()
        t = tasks.get_task(tid)
        self.assertEqual((t["jira_summary"], t["jira_status"]), ("Login timeout alert", "In Progress"))

    def test_take_validates_keys(self):
        self.assertEqual(self.req("post", "/api/tasks/take", {"keys": []}).status_code, 400)
        self.assertEqual(self.req("post", "/api/tasks/take", {"keys": ["drop table"]}).status_code, 400)
        self.assertEqual(self.req("post", "/api/tasks/take", {"keys": ["APP-32"]}).status_code, 200)
        self.assertNotEqual(self.c.post("/api/tasks/take", json={"keys": ["APP-1"]}, base_url=BASE).status_code, 200)


class PomodoroTests(unittest.TestCase):
    """4.4: counter rounds, switching task, time-up, manual corrections, window title."""

    def setUp(self):
        helpers.reset()
        self.clock = Clock()
        p = mock.patch.object(tasks, "now", self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.a = tasks.create_task("APP-32 analizi", issue_key="APP-32")
        self.b = tasks.create_task("Test notu")

    def focus(self, tid=None, minutes=1, completed=True):
        tasks.start_session(tid, "focus", minutes)
        self.clock.add(minutes * 60 if completed else 30)
        return tasks.finish_session()

    def test_full_round_with_one_minute_sessions(self):
        # focus -> short break -> focus -> ... -> long break after the 4th focus, then a new round
        for n in range(1, 5):
            self.assertEqual(self.focus(self.a)["completed"], 1)
            nb = tasks.next_break(4)
            self.assertEqual((nb["kind"], nb["done"]), ("long_break" if n == 4 else "short_break", n))
            tasks.start_session(None, nb["kind"], 1)
            self.clock.add(60)
            tasks.finish_session(auto=True)
        self.assertEqual(tasks.next_break(4), {"kind": "short_break", "done": 0, "every": 4})
        self.assertEqual(tasks.today_summary(), {"count": 4, "focus_sec": 240})
        self.focus(self.a, completed=False)  # a half focus does not count for the round or the goal
        self.assertEqual((tasks.next_break(4)["done"], tasks.today_summary()["count"]), (0, 4))
        self.clock.add(86400)                # a new day starts a new round and a new count
        self.assertEqual((tasks.today_summary()["count"], tasks.next_break(4)["done"]), (0, 0))

    def test_auto_finish_only_when_time_is_up_and_never_longer(self):
        tasks.start_session(self.a, "focus", 25)
        self.clock.add(1490)
        self.assertEqual(tasks.finish_session(auto=True)["state"], "running")  # screen was 10 s early
        self.clock.add(7)                    # within the 5 s slack
        s = tasks.finish_session(auto=True)
        self.assertEqual((s["state"], s["completed"], s["actual_sec"]), ("ended", 1, 1497))
        tasks.start_session(self.a, "focus", 25)
        self.clock.add(1500 + 600)           # page was asleep: woke up 10 min late
        s = tasks.finish_session(auto=True)
        self.assertEqual((s["completed"], s["actual_sec"]), (1, 1500))

    def test_pause_resume_time(self):
        tasks.start_session(self.a, "focus", 25)
        self.clock.add(300)
        tasks.pause_session()
        self.clock.add(1200)
        self.assertEqual(tasks.current_session()["remaining_sec"], 1200)
        tasks.resume_session()
        self.clock.add(100)
        self.assertEqual(tasks.current_session()["remaining_sec"], 1100)

    def test_switch_moves_early_and_splits_later(self):
        tasks.start_session(self.a, "focus", 25)
        self.clock.add(60)
        s = tasks.switch_session(self.b)     # first 2 minutes: a wrong start, the whole session moves
        self.assertEqual((s["task_id"], s["elapsed_sec"], len(tasks.get_task(self.a)["sessions"])), (self.b, 60, 0))
        self.clock.add(540)                  # 10 min in
        tasks.pause_session()
        s = tasks.switch_session(self.a)     # time so far stays with b, remaining 15 min go on with a
        self.assertEqual((s["task_id"], s["planned_min"], s["state"]), (self.a, 15, "paused"))
        old = tasks.get_task(self.b)["sessions"][0]
        self.assertEqual((old["actual_sec"], old["completed"]), (600, 0))
        s = tasks.switch_session(None)       # moving to "focus without a task"
        self.assertIsNone(s["task_id"])
        tasks.finish_session()
        with self.assertRaises(ValueError):
            tasks.switch_session(self.a)     # nothing running
        tasks.start_session(None, "short_break", 5)
        with self.assertRaises(ValueError):
            tasks.switch_session(self.a)     # a break has no task

    def test_manual_add_update_delete(self):
        s = tasks.add_session(self.a, "2026-11-28 14:00", 40)
        self.assertEqual((s["ended"], s["actual_sec"], s["completed"], s["source"]),
                         ("2026-11-28 14:40:00", 2400, 1, "manual"))
        t = tasks.get_task(self.a)
        self.assertEqual((t["focus_sec"], t["focus_count"]), (2400, 1))
        s = tasks.update_session(s["id"], minutes=25)
        self.assertEqual((s["started"], s["ended"], s["actual_sec"]), ("2026-11-28 14:00:00", "2026-11-28 14:25:00", 1500))
        s = tasks.update_session(s["id"], started="2026-11-28 09:10")
        self.assertEqual((s["started"], s["actual_sec"]), ("2026-11-28 09:10:00", 1500))
        for bad in (("2026-11-30 10:00", 25), ("dün", 25), ("2026-11-28 10:00", 0), ("2026-11-28 10:00", 601)):
            with self.assertRaises(ValueError):
                tasks.add_session(self.a, *bad)
        with self.assertRaises(ValueError):
            tasks.add_session(9999, "2026-11-28 10:00", 25)
        manual = tasks.add_session(self.a, "2026-11-29 08:00", 25)  # today: counts for the goal, not the round
        self.assertEqual((tasks.today_summary()["count"], tasks.next_break(4)["done"]), (1, 0))
        running = tasks.start_session(self.a, "focus", 25)
        with self.assertRaises(ValueError):
            tasks.update_session(running["id"], minutes=10)
        with self.assertRaises(ValueError):
            tasks.delete_session(running["id"])
        tasks.delete_session(manual["id"])
        self.assertEqual(len(tasks.get_task(self.a)["sessions"]), 2)

    def test_older_database_gets_source_column(self):
        with store.connect() as con:
            con.execute("ALTER TABLE focus_sessions DROP COLUMN source")
        store._ready.clear()
        self.assertEqual(tasks.add_session(self.a, "2026-11-28 14:00", 5)["source"], "manual")

    def test_app_closed_mid_focus_keeps_time_so_far(self):
        tasks.start_session(self.a, "focus", 25)
        self.clock.add(420)
        s = tasks.close_abandoned()          # launcher calls this when the window closes
        self.assertEqual((s["actual_sec"], s["completed"]), (420, 0))
        self.assertIsNone(tasks.current_session())

    def test_window_title(self):
        from preflight.server import pomodoro_title
        self.assertEqual(pomodoro_title(None), "Radar")
        s = tasks.start_session(self.a, "focus", 25)
        self.clock.add(378)
        s = tasks.current_session()
        self.assertEqual(pomodoro_title(s), "18:42 · Focus — APP-32")
        tasks.pause_session()
        self.assertEqual(pomodoro_title(tasks.current_session()), "⏸ 18:42 · Focus — APP-32")
        s = tasks.start_session(self.b, "focus", 90)
        self.assertEqual(pomodoro_title(s), "90:00 · Focus — Test notu")
        self.assertEqual(pomodoro_title(tasks.start_session(None, "long_break", 15)), "15:00 · Long break")


class PomodoroApiTests(unittest.TestCase):
    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}
        self.tid = tasks.create_task("Login timeout alert", issue_key="APP-32")

    def req(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body, headers=self.h, base_url=BASE)

    def test_switch_and_manual_endpoints(self):
        self.req("post", "/api/pomodoro/start", {})
        r = self.req("post", "/api/pomodoro/switch", {"task_id": self.tid}).get_json()
        self.assertEqual((r["session"]["task_id"], r["session"]["issue_key"]), (self.tid, "APP-32"))
        self.assertEqual(self.req("post", "/api/pomodoro/switch", {"task_id": 999}).status_code, 400)
        self.req("post", "/api/pomodoro/finish", {})
        s = self.req("post", "/api/pomodoro/sessions", {"task_id": self.tid, "started": "2026-11-01 10:00", "minutes": 30}).get_json()["session"]
        self.assertEqual(s["actual_sec"], 1800)
        r = self.req("patch", f"/api/pomodoro/sessions/{s['id']}", {"minutes": 45}).get_json()
        self.assertEqual(r["session"]["actual_sec"], 2700)
        self.assertEqual(self.req("post", "/api/pomodoro/sessions", {"task_id": self.tid, "started": "x", "minutes": 5}).status_code, 400)
        self.assertEqual(self.req("delete", f"/api/pomodoro/sessions/{s['id']}").status_code, 200)

    def test_auto_finish_too_early_keeps_running(self):
        self.req("post", "/api/pomodoro/start", {"task_id": self.tid})
        r = self.req("post", "/api/pomodoro/finish", {"auto": True}).get_json()
        self.assertEqual((r["ended"], r["session"]["state"]), (None, "running"))

    def test_raise_without_window_is_harmless(self):
        self.assertEqual(self.req("post", "/api/focus", {"raise": True}).get_json(), {"ok": False})


class SummaryTests(unittest.TestCase):
    """4.5: work summary per day / task, CSV export, focus spent on an issue."""

    def setUp(self):
        helpers.reset()
        self.clock = Clock()
        p = mock.patch.object(tasks, "now", self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.c = app.test_client()
        self.h = {"X-PF": "1", "X-PF-Key": API_KEY}
        pid = tasks.create_project("DEMO-APP")
        self.a = tasks.create_task("Login timeout alert", issue_key="APP-32", project_id=pid)
        self.b = tasks.create_task("=Toplantı notu")
        tasks.add_session(self.a, "2026-11-23 09:00", 25)
        tasks.add_session(self.a, "2026-11-23 14:00", 30)
        tasks.add_session(self.b, "2026-11-25 10:00", 50)
        tasks.start_session(None, "focus", 25)          # task-less focus, finished half way
        self.clock.add(600)
        tasks.finish_session()
        tasks.start_session(None, "short_break", 5)     # breaks never count
        self.clock.add(300)
        tasks.finish_session()
        tasks.start_session(self.a, "focus", 25)        # still running: not in the summary yet

    def test_rows_per_day_and_task(self):
        s = tasks.focus_summary("2026-11-29", "2026-11-23")   # reversed range is swapped
        self.assertEqual((s["from"], s["to"]), ("2026-11-23", "2026-11-29"))
        rows = [(r["day"], r["task_id"], r["sec"], r["count"], r["sessions"]) for r in s["rows"]]
        self.assertEqual(rows, [("2026-11-23", self.a, 3300, 2, 2), ("2026-11-25", self.b, 3000, 1, 1),
                                ("2026-11-29", None, 600, 0, 1)])
        self.assertEqual({t["id"]: t["issue_key"] for t in s["tasks"]}, {self.a: "APP-32", self.b: None})
        self.assertEqual(tasks.focus_summary("2026-11-24", "2026-11-24")["rows"], [])
        self.assertEqual(len(tasks.focus_summary("2026-11-25", "2026-11-25")["rows"]), 1)  # inclusive day

    def test_bad_ranges(self):
        with self.assertRaises(ValueError):
            tasks.focus_summary("29.11.2026", "2026-11-30")
        with self.assertRaises(ValueError):
            tasks.focus_summary("2025-01-01", "2026-11-30")
        r = self.c.get("/api/pomodoro/summary?from=x&to=2026-11-30", headers=self.h, base_url=BASE)
        self.assertEqual(r.status_code, 400)
        r = self.c.get("/api/pomodoro/summary?from=2026-11-23&to=2026-11-29", headers=self.h, base_url=BASE)
        self.assertEqual(len(r.get_json()["rows"]), 3)

    def test_csv_export(self):
        url = "/export/focus.csv?from=2026-11-23&to=2026-11-29"
        self.assertEqual(self.c.get(url, base_url=BASE).status_code, 403)       # key in the URL is required
        r = self.c.get(url + "&k=" + API_KEY, base_url=BASE)
        self.assertEqual(r.status_code, 200)
        self.assertIn("radar-focus-2026-11-23_2026-11-29.csv", r.headers["Content-Disposition"])
        lines = r.get_data(as_text=True).splitlines()
        self.assertTrue(lines[0].startswith("﻿Day;Project;Task;Jira key;Duration (min)"))
        self.assertEqual(lines[1], "23.11.2026;DEMO-APP;Login timeout alert;APP-32;55;0,92;2;0")   # last: tasks ticked (0.20.0)
        self.assertEqual(lines[2], "25.11.2026;;'=Toplantı notu;;50;0,83;1;0")   # never read as a formula
        self.assertEqual(lines[3], "29.11.2026;;Focus without a task;;10;0,17;0;0")

    def test_focus_on_issue_detail(self):
        f = store.get_issue("APP-32")["focus"]
        self.assertEqual((f["sec"], f["count"], f["sessions"], f["days"]), (3300, 2, 2, 1))
        self.assertEqual((f["first"], f["last"]), ("2026-11-23 09:00:00", "2026-11-23 14:00:00"))
        self.assertIsNone(store.get_issue("APP-99")["focus"])


if __name__ == "__main__":
    unittest.main()
