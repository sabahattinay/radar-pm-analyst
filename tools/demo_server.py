"""Run the UI against a fake Jira with sample data (development only; real data is never touched).

    .venv\\Scripts\\python tools\\demo_server.py   ->  http://127.0.0.1:5077
    --port=5078 --home=.demo-home-2   a second copy next to one that is already running (own data)

Sample projects: DEMO (a web shop) and APP (its mobile app). Everything here is made up.
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
ARGS = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
PORT = int(ARGS.get("port", 5077))
os.environ["PREFLIGHT_HOME"] = os.path.join(ROOT, ARGS.get("home", ".demo-home"))
os.environ["PREFLIGHT_KEEP_HOME"] = "1"

from tests.helpers import FakeJira, install_fake, raw_issue  # noqa: E402
from preflight.server import app  # noqa: E402

SUMMARIES = [
    "Payment provider integration", "Update the returns screen", "Order confirmation e-mail is not sent for gift cards",
    "Push notifications stay in retry", "High response time on the product search", "Currency conversion service",
    "Finish button disappears on the delivery screen", "Loyalty points API for the mobile app", "Send order status to the warehouse",
    "Permission for the reports tab", "Delivery slot configuration dropdown", "Coupon start button state",
    "Log incoming stock messages", "Store opening hours limits", "Close the order when no address is entered",
]
STATUSES = [("To Do", "new"), ("In Progress", "indeterminate"), ("Ready to Test", "indeterminate"), ("UAT", "indeterminate"), ("Done", "done")]
TYPES = ["Story", "Task", "Defect", "Story", "Task"]
PEOPLE = ["Ali Kaya", "Maria Garcia", "Chen Wei", "Alex Brown", "Zeynep Şahin"]


def sample():
    rnd = random.Random(7)
    web, mobile = [], []
    for n in range(7150, 7210):
        st = rnd.choice(STATUSES)
        sp = rnd.choice([{"id": 8, "name": "DEMO Sprint 8", "state": "active"}, None, {"id": 9, "name": "DEMO Sprint 9", "state": "future"}])
        closed = [{"id": 7, "name": "DEMO Sprint 7"}] if rnd.random() < .4 else []
        r = raw_issue(f"DEMO-{n}", rnd.choice(SUMMARIES), st[0], st[1], sp, closed,
                      f"2026-11-{rnd.randint(10, 28):02d}T{rnd.randint(8, 18):02d}:00:00.000+0300", rnd.choice(TYPES))
        r["fields"]["assignee"] = {"displayName": rnd.choice(PEOPLE)}
        r["fields"]["created"] = r["fields"]["updated"]
        web.append(r)
    for n in range(240, 262):
        st = rnd.choice(STATUSES)
        r = raw_issue(f"APP-{n}", "App: " + rnd.choice(SUMMARIES), st[0], st[1], None, [],
                      f"2026-11-{rnd.randint(10, 28):02d}T10:00:00.000+0300", rnd.choice(TYPES))
        mobile.append(r)

    def st(key, itype, status, cat, summary):
        return {"key": key, "fields": {"summary": summary, "issuetype": {"name": itype},
                                       "status": {"name": status, "statusCategory": {"key": cat}}}}
    web[0]["fields"]["status"] = {"name": "Analysis", "statusCategory": {"key": "indeterminate"}}
    web[0]["fields"]["issuetype"] = {"name": "Story"}
    web[0]["fields"]["subtasks"] = [
        st("DEMO-8001", "Analysis Task", "Analysis", "indeterminate", "Login timeout alert - Analysis Task"),
        st("DEMO-8002", "Development Task", "Ready for QA Deployment", "indeterminate", "Login timeout alert - Development Task"),
        st("DEMO-8003", "Test Task", "To Do", "new", "Login timeout alert - Test Task")]
    for r in web[1:6]:
        r["fields"]["subtasks"] = [st("DEMO-81" + r["key"][-2:], "Development Task", "Done", "done", "Dev"),
                                   st("DEMO-82" + r["key"][-2:], "Test Task", "In Test", "indeterminate", "Test")]
    off_board = [raw_issue(f"DEMO-{n}", "Bug not in a sprint: " + rnd.choice(SUMMARIES), "Monitoring", "indeterminate",
                           None, [], "2026-11-26T10:00:00.000+0300", "Defect") for n in range(7300, 7306)]
    f = FakeJira(
        boards={1201: {"name": "DEMO", "project": "DEMO", "issues": web},
                1305: {"name": "APP", "project": "APP", "type": "kanban", "issues": mobile}},
        sprints={1201: [{"id": 9, "name": "DEMO Sprint 9", "state": "future"},
                        {"id": 8, "name": "DEMO Sprint 8", "state": "active", "startDate": "2026-11-17"},
                        {"id": 7, "name": "DEMO Sprint 7", "state": "closed", "startDate": "2026-11-03"}]},
    )
    f.filters[1201] = {"id": "77001", "name": "DEMO board", "jql": "project = DEMO AND issuetype in (Story, Task, Defect) AND status != Monitoring ORDER BY Rank"}
    f.search_issues = web[:5] + off_board
    desc = ("h3. Goal\nThe receipt shows the *order number*; the message to the warehouse fills the _DOMESTIC_ field correctly.\n\n"
            "h3. Acceptance criteria\n# Orders shipped abroad send INTERNATIONAL\n# Local orders send DOMESTIC\n"
            "** Sub-item: marketplace orders are in scope too\n\n||Field||Value||\n|shippingType|{{DOMESTIC}}|\n\n"
            "Details: [Analysis document|https://jira.example.com/browse/DEMO-7090] !screen.png|thumbnail!\n"
            "{code:java}\nif (order.isDomestic()) { send(\"DOMESTIC\"); }\n{code}\n<script>alert('x')</script>")
    for r in web[:12]:
        r["fields"]["description"] = desc
    for r in web[12:20]:
        r["fields"]["issuetype"] = {"name": "UAT Task"}
    for r in web[20:26]:
        r["fields"]["issuetype"] = {"name": "Development Task"}
    first = dict(web[0])
    first["fields"] = dict(web[0]["fields"])
    first["fields"]["comment"] = {"total": 3, "comments": [
        {"id": "1", "author": {"displayName": "Maria Garcia"}, "body": "Analysis added, could you check it on the *TEST* environment?", "created": "2026-11-25T10:12:00.000+0300"},
        {"id": "2", "author": {"displayName": "Ali Kaya"}, "body": "Development went in under DEMO-7090.\n* backend done\n* mobile pending", "created": "2026-11-26T14:40:00.000+0300"},
        {"id": "3", "author": {"displayName": "Jane Doe"}, "body": "Tried on TEST, local orders are fine; [~maria.garcia] will check orders shipped abroad.", "created": "2026-11-27T09:05:00.000+0300"}]}
    first["fields"]["attachment"] = [
        {"id": "900", "filename": "screen.png", "size": 184320, "mimeType": "image/png", "author": {"displayName": "Maria Garcia"},
         "created": "2026-11-25T10:10:00.000+0300", "content": "https://jira.example.com/secure/attachment/900/screen.png"},
        {"id": "901", "filename": "DEMO-analysis.docx", "size": 1048576 * 2, "mimeType": "application/msword", "author": {"displayName": "Maria Garcia"},
         "created": "2026-11-25T10:11:00.000+0300", "content": "https://jira.example.com/secure/attachment/901/DEMO-analysis.docx"}]
    f.single[first["key"]] = first
    who = {"DEMO-8001": "MARIA GARCIA", "DEMO-8002": "JANE DOE", "DEMO-8003": "CHEN WEI"}
    f.search_routes = [("parent = " + first["key"], [
        {"key": s["key"], "fields": dict(s["fields"], assignee={"displayName": who[s["key"]]})} for s in first["fields"]["subtasks"]])]
    return f


def seed_tasks():
    """First demo start: boards synced once and a Kanban board with 55+ cards (drag-drop test)."""
    from preflight import config, store, sync, tasks
    if not config.load()["boards"]:
        config.update(lambda c: c.update(boards=[{"id": 1201, "name": "DEMO", "project": "DEMO"},
                                                 {"id": 1305, "name": "APP", "project": "APP"}]))
        sync.run_now()
    if tasks.stats()["tasks"]:
        return
    rnd = random.Random(11)
    names = ["Backend", "DEMO", "DEMO-APP", "DEMO-Mobile", "Release", "Partner", "personal"]
    pids = [tasks.create_project(n, store.TAG_COLORS[i % len(store.TAG_COLORS)]) for i, n in enumerate(names)]
    todo, doing, done = (c["id"] for c in tasks.list_columns())
    own = ["Update test cases", "Queue report", "Prepare release notes", "Meeting with the mobile team",
           "Checkout flow document", "Compare the bug sheet with Jira", "Branch differences", "Effort document",
           "Collect log queries", "Role list", "Sprint 9 analyses", "Check the sales report"]
    keys = [f"DEMO-{n}" for n in range(7150, 7190)] + [f"APP-{n}" for n in range(240, 250)]
    rnd.shuffle(keys)
    for n in range(58):
        col = (todo, todo, doing, done)[n % 4]
        key = keys.pop() if n % 3 == 0 and keys else None
        title = (store.get_issue(key) or {}).get("summary") if key else None
        tid = tasks.create_task(title or f"{rnd.choice(own)} ({n + 1})", project_id=rnd.choice(pids + [None]),
                                column_id=col, issue_key=key,
                                checklist=[{"text": f"Step {i + 1}", "done": rnd.random() < .5} for i in range(rnd.randint(0, 4))],
                                note="Sample note" if n % 5 == 0 else "")
        if n % 6 == 1:
            tasks.start_session(tid, "focus", 25)
            tasks.finish_session(True)
    with store.connect() as con:  # two cards done long ago: they belong to the archive
        con.execute("UPDATE tasks SET done_at='2026-10-01 10:00:00' WHERE id IN "
                    "(SELECT id FROM tasks WHERE column_id=? ORDER BY id LIMIT 2)", (done,))
        con.execute("UPDATE focus_sessions SET actual_sec=1500 WHERE completed=1")


def seed_focus():
    """Focus records spread over the last two weeks (Tasks > Summary); added once, also to older demo homes."""
    from datetime import datetime, timedelta
    from preflight import store, tasks
    today = datetime.now().strftime("%Y-%m-%d")
    with store.connect() as con:
        if con.execute("SELECT 1 FROM focus_sessions WHERE started < ?", (today,)).fetchone():
            return
        ids = [r[0] for r in con.execute("SELECT id FROM tasks ORDER BY id")]
    rnd = random.Random(7)
    picks = rnd.sample(ids, min(14, len(ids)))
    for back in range(1, 15):
        day = datetime.now() - timedelta(days=back)
        if day.weekday() >= 5 and rnd.random() < .8:
            continue
        at = day.replace(hour=9, minute=0, second=0)
        for _ in range(rnd.randint(2, 8)):
            tasks.add_session(rnd.choice(picks), at.strftime("%Y-%m-%d %H:%M"), rnd.choice((25, 25, 25, 50, 15)))
            at += timedelta(minutes=rnd.choice((35, 40, 60, 75)))


def seed_todo():
    """Due dates, priorities, repeats, Inbox thoughts and past ticks (Inbox / Today / Upcoming); added once."""
    from datetime import date, timedelta
    from preflight import store, tasks
    with store.connect() as con:
        if con.execute("SELECT 1 FROM tasks WHERE due_date IS NOT NULL OR recur IS NOT NULL").fetchone():
            return
        ids = [r[0] for r in con.execute("SELECT t.id FROM tasks t JOIN board_columns c ON c.id=t.column_id "
                                         "WHERE c.is_done=0 AND t.archived=0 ORDER BY t.id")]
    rnd = random.Random(5)
    today = date.today()
    for n, tid in enumerate(ids[:24]):
        due = today + timedelta(days=(-2, -1, 0, 0, 0, 1, 2, 3, 4, 6)[n % 10])
        tasks.update_task(tid, due_date=due.isoformat(), priority=(1, 2, 3, 4, 4)[n % 5],
                          due_time="14:00" if n % 7 == 2 else None)
    tasks.create_task("Check the release package", recur_rule="weekly:0", priority=2)
    tasks.create_task("Look at the error logs", recur_rule="weekdays")
    tasks.create_task("Compare the bug sheet with Jira", recur_rule="weekly:4", priority=3)
    for title in ("Ask Alex about the checkout flow", "Idea for push notification test data", "Note the branch differences"):
        tasks.create_task(title)  # Inbox: no project, no date
    rep = tasks.create_task("Daily stand-up note", recur_rule="days:1")
    with store.connect() as con:  # ticks on earlier days: the streak and the summary have something to show
        for back in range(1, 9):
            d = today - timedelta(days=back)
            if d.weekday() >= 5:
                continue
            for k in range(rnd.randint(3, 7)):
                con.execute("INSERT INTO task_completions (task_id, title, done_at, due_date, recurring) VALUES (?,?,?,?,1)",
                            (rep, "Daily stand-up note", f"{d.isoformat()} {9 + k:02d}:30:00", d.isoformat()))


DEMO_OUTLOOK = "https://outlook.office365.com/owa/calendar/demo@example.com/demo/calendar.ics"
DEMO_GOOGLE = "https://calendar.google.com/calendar/ical/demo/private-demo/basic.ics"


def demo_feeds():
    """Sample ICS feeds around this week (Outlook with Teams links and a VTIMEZONE; Google in UTC)."""
    from datetime import date, timedelta
    mon = date.today() - timedelta(days=date.today().weekday())

    def d(n):
        return (mon + timedelta(days=n)).strftime("%Y%m%d")
    teams = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_demo%40thread.v2/0"
    join = ["LOCATION:Microsoft Teams Meeting", "X-MICROSOFT-SKYPETEAMSMEETINGURL:" + teams]

    def ev(uid, title, day, start, end, *extra):
        return ["BEGIN:VEVENT", "UID:" + uid, "SUMMARY:" + title,
                f"DTSTART;TZID=Turkey Standard Time:{d(day)}T{start}00", f"DTEND;TZID=Turkey Standard Time:{d(day)}T{end}00",
                *extra, "END:VEVENT"]
    outlook = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:Microsoft Exchange Server 2010", "X-WR-CALNAME:Calendar",
               "BEGIN:VTIMEZONE", "TZID:Turkey Standard Time", "BEGIN:STANDARD", "DTSTART:16010101T000000",
               "TZOFFSETFROM:+0300", "TZOFFSETTO:+0300", "END:STANDARD", "END:VTIMEZONE",
               *ev("daily", "DEMO Daily", -14, "0930", "0945", "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", *join,
                   r"DESCRIPTION:Agenda: DEMO-7150\, APP-240 status\n______________________\nJoin: " + teams,
                   "ORGANIZER;CN=Alex Brown:mailto:demo@example.com"),
               *ev("refine", "Sprint 9 refinement", 1, "1400", "1530", *join, "DESCRIPTION:DEMO-7151 and DEMO-7152 analyses"),
               *ev("pay", "Payment integration meeting", 2, "1100", "1200", *join, "X-MICROSOFT-CDO-BUSYSTATUS:TENTATIVE"),
               *ev("mobile", "Mobile team sync", 2, "1130", "1215", *join),
               *ev("queue", "Queue review", 3, "1000", "1100", "LOCATION:Meeting room 3"),
               *ev("review", "Sprint review", 4, "1500", "1600", *join),
               *ev("lunch", "Lunch", 0, "1230", "1330", "X-MICROSOFT-CDO-BUSYSTATUS:FREE", "RRULE:FREQ=DAILY;COUNT=40"),
               "BEGIN:VEVENT", "UID:release", "SUMMARY:Release 3.42 (PROD)", f"DTSTART;VALUE=DATE:{d(3)}",
               f"DTEND;VALUE=DATE:{d(4)}", "END:VEVENT", "END:VCALENDAR"]
    google = ["BEGIN:VCALENDAR", "VERSION:2.0", "X-WR-CALNAME:Personal",
              "BEGIN:VEVENT", "UID:gym", "SUMMARY:Gym", f"DTSTART:{d(0)}T160000Z", f"DTEND:{d(0)}T170000Z",
              "RRULE:FREQ=WEEKLY;BYDAY=MO,WE", "END:VEVENT",
              "BEGIN:VEVENT", "UID:doc", "SUMMARY:Dentist", f"DTSTART:{d(1)}T150000Z", f"DTEND:{d(1)}T160000Z", "END:VEVENT",
              "BEGIN:VEVENT", "UID:trip", "SUMMARY:Weekend trip", f"DTSTART;VALUE=DATE:{d(5)}", f"DTEND;VALUE=DATE:{d(7)}",
              "END:VEVENT", "END:VCALENDAR"]
    return {DEMO_OUTLOOK: "\r\n".join(outlook), DEMO_GOOGLE: "\n".join(google)}


def seed_calendars():
    """Fake ICS links behind calendars._http; two calendars on the first start."""
    from preflight import calendars, config

    def fake(url, timeout=30):
        feeds = demo_feeds()
        return (200, feeds[url].encode()) if url in feeds else (404, b"")
    calendars._http = fake
    if not config.load().get("calendars"):
        calendars.add({"name": "Outlook", "url": DEMO_OUTLOOK, "color": "blue"})
        calendars.add({"name": "Google", "url": DEMO_GOOGLE, "color": "green"})


if __name__ == "__main__":
    install_fake(sample())
    seed_calendars()
    seed_tasks()
    seed_focus()
    seed_todo()
    app.run(port=PORT, debug=False)
