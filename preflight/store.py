"""SQLite storage: Jira issues (cache) plus the analyst's own data (packages, labels, notes, effort, tests).

Jira data is only a cache that sync overwrites; everything else belongs to the analyst and is never
touched by sync. Each call opens its own connection, so the module is safe to use from any thread.
"""
import html
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

from . import DB_FILE, USER_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    key TEXT PRIMARY KEY,
    project TEXT, board_id INTEGER, board TEXT,
    summary TEXT, type TEXT, status TEXT, status_cat TEXT, priority TEXT,
    assignee TEXT, reporter TEXT, sprint TEXT, sprints TEXT DEFAULT '[]',
    created TEXT, updated TEXT, resolution TEXT,
    jira_labels TEXT DEFAULT '[]', fix_versions TEXT DEFAULT '[]', parent TEXT,
    synced_at TEXT
);
CREATE TABLE IF NOT EXISTS sprints (
    id INTEGER PRIMARY KEY, board_id INTEGER, name TEXT, state TEXT, start TEXT, end TEXT
);
CREATE TABLE IF NOT EXISTS packages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, description TEXT DEFAULT '', target_date TEXT DEFAULT '',
    status TEXT DEFAULT 'open', created TEXT
);
CREATE TABLE IF NOT EXISTS package_items (
    package_id INTEGER, issue_key TEXT, added TEXT,
    PRIMARY KEY (package_id, issue_key)
);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, color TEXT DEFAULT 'blue'
);
CREATE TABLE IF NOT EXISTS issue_tags (
    issue_key TEXT, tag_id INTEGER, PRIMARY KEY (issue_key, tag_id)
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, issue_key TEXT, text TEXT, created TEXT, edited TEXT
);
CREATE TABLE IF NOT EXISTS effort (
    issue_key TEXT PRIMARY KEY,
    state TEXT DEFAULT 'unknown',   -- unknown | given | missing | partial | na
    days REAL, doc TEXT DEFAULT '', note TEXT DEFAULT '', updated TEXT
);
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, issue_key TEXT,
    title TEXT, steps TEXT DEFAULT '', expected TEXT DEFAULT '',
    env TEXT DEFAULT 'TEST', result TEXT DEFAULT 'todo',   -- todo | pass | fail | blocked
    bug_url TEXT DEFAULT '', note TEXT DEFAULT '', position INTEGER DEFAULT 0,
    created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS issue_sources (
    issue_key TEXT, source TEXT,   -- 'board:<id>' or 'jql:<id>'
    PRIMARY KEY (issue_key, source)
);
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY, issue_key TEXT, author TEXT, body TEXT, created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY, issue_key TEXT, filename TEXT, size INTEGER, mime TEXT,
    author TEXT, created TEXT, url TEXT
);
CREATE TABLE IF NOT EXISTS issue_details (
    issue_key TEXT PRIMARY KEY, fetched TEXT, comment_total INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jira_usage (
    day TEXT, purpose TEXT, kind TEXT, calls INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0, errors INTEGER DEFAULT 0,
    PRIMARY KEY (day, purpose, kind)
);
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, seconds REAL, calls INTEGER, bytes INTEGER,
    items INTEGER, full INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS package_release (
    package_id INTEGER PRIMARY KEY,                             -- dependency report: one block per package
    conf TEXT DEFAULT '', conf_none INTEGER DEFAULT 0,          -- configuration changes to hand over
    db_script TEXT DEFAULT '', rollback TEXT DEFAULT '', db_none INTEGER DEFAULT 0,
    impact TEXT DEFAULT '', updated TEXT                        -- impact analysis
);
CREATE TABLE IF NOT EXISTS package_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, package_id INTEGER,   -- the analyst's own release checklist rows
    code TEXT DEFAULT '', title TEXT,                           -- code: a built-in row ('scan'); '' = added by hand
    state TEXT DEFAULT 'open', note TEXT DEFAULT '',            -- open | done | na
    position INTEGER DEFAULT 0, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_checks_pkg ON package_checks(package_id);
CREATE TABLE IF NOT EXISTS issue_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, issue_key TEXT, at TEXT,   -- what a sync saw change in Jira
    field TEXT,             -- status | assignee | priority | sprint | summary | new | updated | subtask
    old TEXT DEFAULT '', new TEXT DEFAULT '', sub_key TEXT DEFAULT '', sub_type TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_changes_at ON issue_changes(at);
CREATE INDEX IF NOT EXISTS ix_changes_issue ON issue_changes(issue_key);
CREATE INDEX IF NOT EXISTS ix_comments_issue ON comments(issue_key);
CREATE INDEX IF NOT EXISTS ix_attach_issue ON attachments(issue_key);
CREATE INDEX IF NOT EXISTS ix_notes_issue ON notes(issue_key);
CREATE INDEX IF NOT EXISTS ix_tests_issue ON tests(issue_key);
CREATE INDEX IF NOT EXISTS ix_items_issue ON package_items(issue_key);
"""

EFFORT_STATES = ("unknown", "given", "missing", "partial", "na")
TEST_RESULTS = ("todo", "pass", "fail", "blocked")
ENVS = ("DEV", "TEST", "PREPROD", "PROD")
# where a package stands on its way to production (the analyst sets it; Jira knows nothing about packages)
PKG_STAGES = ("planning", "test", "preprod", "deploying", "live", "rolled_back")
# release = a release package (stage, checklist, dependency report); list = a light tracking list (e.g. the work
# you took on lately): the same issues table, effort and tests, plus the day each issue was added
PKG_KINDS = ("release", "list")
RELEASE_TEXT = ("conf", "db_script", "rollback", "impact")
CHECK_STATES = ("open", "done", "na")
# built-in hand-ticked rows every package gets (the automatic rows are computed, see checklist())
CHECK_DEFAULTS = (("scan", "Security scan findings checked by the developer"),)
RELEASE_MAX = 200_000  # per field; DB scripts can be long, but one paste must not bloat the database
TAG_COLORS = ("blue", "green", "orange", "red", "purple", "teal", "gray")

_init_lock = threading.Lock()
_ready = set()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect():
    """Connection that commits on success, rolls back on error and is always closed."""
    con = _open()
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def _open():
    path = DB_FILE
    if path not in _ready:
        with _init_lock:
            if path not in _ready:
                os.makedirs(USER_DIR, exist_ok=True)
                con = sqlite3.connect(path)
                con.executescript(SCHEMA)
                _migrate(con)
                from . import local_items  # the analyst's own bugs / tasks (LOCAL-n) live in the issues table
                local_items.init(con)
                from . import notes  # notebooks / pages / search index live in the same database
                notes.init(con)
                from . import tasks  # projects / Kanban columns / task cards / focus sessions
                tasks.init(con)
                from . import calendars  # events of the followed ICS calendars (a cache, refetched)
                calendars.init(con)
                from . import reminders  # "remind me at ..." (optionally on a task card or an issue)
                reminders.init(con)
                from . import followups  # what the analyst waits on from others (0.54.0)
                followups.init(con)
                from . import codetrace  # code check notes per package issue (0.60.0)
                codetrace.init(con)
                con.commit()
                con.close()
                _ready.add(path)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def _migrate(con):
    """Columns added after the first release (databases created by older versions)."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(issues)")}
    if "description" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN description TEXT DEFAULT ''")
    if "subtasks" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN subtasks TEXT DEFAULT '[]'")
    pcols = {r[1] for r in con.execute("PRAGMA table_info(packages)")}
    if "stage" not in pcols:  # 0.34.0: packages created before have no stage ("not set")
        con.execute("ALTER TABLE packages ADD COLUMN stage TEXT DEFAULT ''")
    if "stage_updated" not in pcols:
        con.execute("ALTER TABLE packages ADD COLUMN stage_updated TEXT DEFAULT ''")
    if "project_id" not in pcols:  # 0.37.0: a package may belong to one of the analyst's projects (Tasks)
        con.execute("ALTER TABLE packages ADD COLUMN project_id INTEGER")
    if "kind" not in pcols:  # 0.47.0: tracking lists next to release packages
        con.execute("ALTER TABLE packages ADD COLUMN kind TEXT DEFAULT 'release'")
    _add_default_checks(con)
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_info'").fetchone():
        _move_release_to_packages(con)


def _add_default_checks(con, pid=None):
    """Every package has the built-in checklist rows (cheap and idempotent: only missing rows are added)."""
    for n, (code, title) in enumerate(CHECK_DEFAULTS):
        where, args = ("WHERE id=?", [pid]) if pid else ("", [])
        con.execute(f"INSERT INTO package_checks (package_id, code, title, position, updated) "
                    f"SELECT id, ?, ?, ?, '' FROM packages {where + (' AND' if where else 'WHERE')} "
                    f"id NOT IN (SELECT package_id FROM package_checks WHERE code=?)", [code, title, n, *args, code])


def _move_release_to_packages(con):
    """0.36.0: dependency info belongs to the package, not to the issue (one block per package).

    The old per-issue info is copied into every package that holds the issue, each text under a "[KEY] summary"
    line; info of an issue that is in no package becomes a note on the issue. The old table stays, renamed to
    release_info_old, as a safety copy."""
    cols = ("issue_key", "conf", "conf_none", "db_script", "rollback", "db_none", "impact")
    rows = {r[0]: dict(zip(cols, r)) for r in con.execute(f"SELECT {', '.join(cols)} FROM release_info")}
    if rows:
        summaries = {}
        for k in rows:
            s = con.execute("SELECT summary FROM issues WHERE key=?", (k,)).fetchone()
            summaries[k] = (s[0] if s else "") or ""
        title = lambda k: f"[{k}] {summaries[k]}".strip()  # noqa: E731
        txt = lambda k, f: (rows.get(k, {}).get(f) or "").strip()  # noqa: E731
        members, placed = {}, set()
        for pid, key in con.execute("SELECT package_id, issue_key FROM package_items ORDER BY added, issue_key"):
            members.setdefault(pid, []).append(key)
        stamp = now()
        for pid, keys in members.items():
            with_info = [k for k in keys if k in rows]
            if not with_info:
                continue
            placed.update(with_info)
            block = {f: "\n\n".join(f"{title(k)}\n{txt(k, f)}" for k in with_info if txt(k, f)) for f in RELEASE_TEXT}
            # "no change" holds for the package only when every issue in it said so and nobody gave a text
            block["conf_none"] = int(not block["conf"] and all(rows.get(k, {}).get("conf_none") for k in keys))
            block["db_none"] = int(not block["db_script"] and not block["rollback"]
                                   and all(rows.get(k, {}).get("db_none") for k in keys))
            con.execute("INSERT OR IGNORE INTO package_release (package_id, conf, conf_none, db_script, rollback, "
                        "db_none, impact, updated) VALUES (:p, :conf, :conf_none, :db_script, :rollback, :db_none, "
                        ":impact, :u)", dict(block, p=pid, u=stamp))
        labels = (("conf", "Configuration"), ("db_script", "DB script"), ("rollback", "Rollback script"),
                  ("impact", "Impact analysis"))
        for k, r in rows.items():
            if k in placed:
                continue
            parts = [f"{label}:\n{txt(k, f)}" for f, label in labels if txt(k, f)]
            if r.get("conf_none") and not txt(k, "conf"):
                parts.append("No config change")
            if r.get("db_none") and not txt(k, "db_script") and not txt(k, "rollback"):
                parts.append("No DB change")
            if parts:
                con.execute("INSERT INTO notes (issue_key, text, created) VALUES (?,?,?)",
                            (k, "Dependency info (moved here: dependency info is now kept per package)\n\n"
                             + "\n\n".join(parts), stamp))
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_info_old'").fetchone():
        con.execute("DROP TABLE release_info")
    else:
        con.execute("ALTER TABLE release_info RENAME TO release_info_old")


# Size limits: Jira text is cut, not refused, so one huge ticket cannot bloat the database.
DESC_MAX = 60_000
COMMENT_MAX = 20_000
COMMENTS_KEEP = 200  # newest comments kept per issue


def _cut(text, limit):
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n\n[… Radar: text shortened, the full text is in Jira]"


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------- issues (Jira cache)

ISSUE_FIELDS = ("key", "project", "board_id", "board", "summary", "type", "status", "status_cat",
                "priority", "assignee", "reporter", "sprint", "sprints", "created", "updated",
                "resolution", "jira_labels", "fix_versions", "parent", "description", "subtasks")


KEEP_IF_EMPTY = ("board_id", "board")  # a JQL source must not wipe the board an issue came from

# "What changed since the last sync": fields compared when a sync overwrites an issue (no extra Jira request)
CHANGE_FIELDS = ("status", "assignee", "priority", "sprint", "summary")
CHANGES_KEEP_DAYS = 90


def _sub_status(subtasks):
    """{sub-task key: (type, status)} from the JSON copy kept under the parent."""
    try:
        subs = json.loads(subtasks or "[]") if isinstance(subtasks, str) else (subtasks or [])
    except ValueError:
        return {}
    return {s.get("key"): (s.get("type") or "", s.get("status") or "") for s in subs if s.get("key")}


def _issue_changes(old, row, new_ok):
    """Differences between the stored issue (old, or None) and what Jira returned now (row)."""
    if old is None:
        return [("new", "", row.get("status") or "", "", "")] if new_ok else []
    # field changes count only when Jira itself says the issue changed: the same issue read through a board and
    # through a JQL source can carry slightly different values (the sprint, say), which is not news
    touched = bool(old["updated"] and row.get("updated") and old["updated"] != row.get("updated"))
    out = [(f, old[f] or "", row.get(f) or "", "", "") for f in CHANGE_FIELDS
           if touched and (old[f] or "") != (row.get(f) or "")]
    before, after = _sub_status(old["subtasks"]), _sub_status(row.get("subtasks"))
    for k, (typ, st) in after.items():  # only sub-tasks known on both sides: lists from other sources may be partial
        if k in before and before[k][1] and st and before[k][1] != st:
            out.append(("subtask", before[k][1], st, k, typ))
    if not out and touched:
        out.append(("updated", "", "", "", ""))  # something else changed in Jira (a comment, the description …)
    return out


def _save_changes(con, key, changes, stamp):
    for field, o, n, sk, st in changes:
        con.execute("INSERT INTO issue_changes (issue_key, at, field, old, new, sub_key, sub_type) VALUES (?,?,?,?,?,?,?)",
                    (key, stamp, field, o, n, sk, st))


def upsert_issues(items, source=None):
    """items: dicts with ISSUE_FIELDS (lists for sprints/jira_labels/fix_versions).

    source ('board:<id>' / 'jql:<id>') is remembered per issue, so the UI can tell which issues are
    only known through a JQL source (i.e. not on any tracked board).
    """
    stamp = now()
    with connect() as con:
        from . import local_items
        mine = local_items.local_keys(con)
        if mine:  # the analyst's own items are never overwritten by Jira data (a Jira project named LOCAL, say)
            items = [it for it in items if it.get("key") not in mine]
        # a new issue is news only when the board / JQL was synced before (not the whole first sync of a board)
        new_ok = bool(source and source.split(":")[0] in ("board", "jql")
                      and con.execute("SELECT 1 FROM issue_sources WHERE source=? LIMIT 1", (source,)).fetchone())
        for it in items:
            old = con.execute("SELECT status, assignee, priority, sprint, summary, updated, subtasks FROM issues WHERE key=?",
                              (it.get("key"),)).fetchone()
            row = {f: it.get(f) for f in ISSUE_FIELDS}
            for f in ("sprints", "jira_labels", "fix_versions", "subtasks"):
                row[f] = json.dumps(row[f] or [], ensure_ascii=False)
            row["description"] = _cut(row["description"], DESC_MAX)
            row["synced_at"] = stamp
            cols = ", ".join(row)
            marks = ", ".join(":" + c for c in row)
            updates = ", ".join(
                (f"{c}=COALESCE(excluded.{c}, issues.{c})" if c in KEEP_IF_EMPTY else f"{c}=excluded.{c}")
                for c in row if c != "key")
            con.execute(f"INSERT INTO issues ({cols}) VALUES ({marks}) "
                        f"ON CONFLICT(key) DO UPDATE SET {updates}", row)
            _save_changes(con, row["key"], _issue_changes(old, row, new_ok), stamp)
            if source:
                con.execute("INSERT OR IGNORE INTO issue_sources (issue_key, source) VALUES (?, ?)", (row["key"], source))
        cut = (datetime.now() - timedelta(days=CHANGES_KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        con.execute("DELETE FROM issue_changes WHERE at < ?", (cut,))
        from . import tasks
        tasks.follow_issues(con, items)  # cards linked to these issues keep the last known summary / status
    return len(items)


def list_changes(days=14):
    """Changes seen by syncs in the last days, newest first, with the issue's summary, type and packages."""
    since = (datetime.now() - timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as con:
        rows = _rows(con.execute(
            "SELECT c.*, i.summary, i.type, i.status AS now_status, i.status_cat FROM issue_changes c "
            "LEFT JOIN issues i ON i.key = c.issue_key WHERE c.at >= ? ORDER BY c.at DESC, c.id DESC LIMIT 3000", (since,)))
        pk = {}
        for k, pid in con.execute("SELECT issue_key, package_id FROM package_items"):
            pk.setdefault(k, []).append(pid)
        for r in rows:
            r["packages"] = pk.get(r["issue_key"], [])
        return rows


# ---------------------------------------------------------------- writes from outside the app
# The MCP agent bridge (python -m preflight.mcp) is a separate process; after each write it stamps the touched
# areas in a tiny file next to the database, and the open window polls it (one stat every few seconds).
EXTERNAL_AREAS = ("notes", "tasks", "issues", "followups")


def _external_file():
    return os.path.join(os.path.dirname(DB_FILE), "external-changes.json")


def external_changes():
    """{area: stamp} of the last outside write per area ({} when there was none)."""
    try:
        with open(_external_file(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {a: data[a] for a in EXTERNAL_AREAS if isinstance(data.get(a), int)}


def mark_external(areas):
    areas = [a for a in areas if a in EXTERNAL_AREAS]
    if not areas:
        return
    data = external_changes()
    stamp = time.time_ns()
    for a in areas:
        data[a] = max(stamp, data.get(a, 0) + 1)
    path = _external_file()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def changes_since(stamp):
    with connect() as con:
        return con.execute("SELECT COUNT(DISTINCT issue_key) FROM issue_changes WHERE at > ?", (stamp or "",)).fetchone()[0]


def last_change_at():
    with connect() as con:
        return con.execute("SELECT MAX(at) FROM issue_changes").fetchone()[0] or ""


def has_source(source):
    with connect() as con:
        return con.execute("SELECT 1 FROM issue_sources WHERE source=? LIMIT 1", (source,)).fetchone() is not None


def forget_source(source):
    """A board / JQL source was removed from tracking."""
    with connect() as con:
        con.execute("DELETE FROM issue_sources WHERE source=?", (source,))


def upsert_sprints(board_id, sprints):
    with connect() as con:
        for s in sprints:
            con.execute("INSERT INTO sprints (id, board_id, name, state, start, end) VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, state=excluded.state, "
                        "start=excluded.start, end=excluded.end",
                        (s["id"], board_id, s.get("name"), s.get("state"), s.get("startDate"), s.get("endDate")))


def sprints():
    with connect() as con:
        return _rows(con.execute("SELECT * FROM sprints ORDER BY board_id, COALESCE(start, '9999') DESC, id DESC"))


def _decode(issue):
    for f in ("sprints", "jira_labels", "fix_versions", "subtasks", "links"):
        try:
            issue[f] = json.loads(issue.get(f) or "[]")
        except ValueError:
            issue[f] = []
    # rows saved before v0.8 may still hold HTML entities typed into Jira summaries (LOAD&amp;TRIM)
    if issue.get("summary") and "&" in issue["summary"]:
        issue["summary"] = html.unescape(issue["summary"])
    for st in issue["subtasks"]:
        if isinstance(st, dict) and "&" in (st.get("summary") or ""):
            st["summary"] = html.unescape(st["summary"])
    return issue


LIST_SKIP = ("description",)  # not needed by the list screen (the panel reads the full issue); parent tells sub-tasks apart


def _slim_subtasks(subs):
    """The list only needs type and status of sub-tasks (for the real-status column)."""
    return [{k: s.get(k) for k in ("key", "type", "status", "status_cat")} for s in subs if isinstance(s, dict)]


def list_issues(keys=None):
    """Issues with the analyst's data folded in (tags, packages, effort, test and note counts).

    keys: only these issues (used to refresh a few rows after an edit instead of the whole list)."""
    keys = list(keys) if keys is not None else None
    with connect() as con:
        from .local_items import LOCAL_COLS
        cols = ", ".join([c for c in ISSUE_FIELDS if c not in LIST_SKIP] + list(LOCAL_COLS))
        where, args = "", []
        if keys is not None:
            if not keys:
                return []
            where = " WHERE key IN (%s)" % ",".join("?" * len(keys))
            args = keys
        issues = [_decode(r) for r in _rows(con.execute(f"SELECT {cols} FROM issues{where}", args))]
        for i in issues:
            i["subtasks"] = _slim_subtasks(i["subtasks"])
        tags, pkgs, eff, tests, notes, srcs = {}, {}, {}, {}, {}, {}
        for r in con.execute("SELECT issue_key, source FROM issue_sources"):
            srcs.setdefault(r[0], []).append(r[1])
        for r in con.execute("SELECT issue_key, tag_id FROM issue_tags"):
            tags.setdefault(r[0], []).append(r[1])
        for r in con.execute("SELECT issue_key, package_id FROM package_items"):
            pkgs.setdefault(r[0], []).append(r[1])
        for r in con.execute("SELECT * FROM effort"):
            eff[r["issue_key"]] = dict(r)
        for r in con.execute("SELECT issue_key, result, COUNT(*) n FROM tests GROUP BY issue_key, result"):
            tests.setdefault(r[0], {})[r[1]] = r[2]
        for r in con.execute("SELECT issue_key, COUNT(*) FROM notes GROUP BY issue_key"):
            notes[r[0]] = r[1]
        from . import tasks
        cards = tasks.key_states()
        known = {i["key"] for i in issues}
        # issues the analyst touched but that are no longer in the cache still show (as placeholders)
        orphan_keys = (set(tags) | set(pkgs) | set(eff) | set(tests) | set(notes)) - known
        if keys is not None:
            orphan_keys &= set(keys)
        for k in sorted(orphan_keys):
            issues.append(_decode({"key": k, "summary": "(not fetched from Jira yet)", "sprints": "[]",
                                   "jira_labels": "[]", "fix_versions": "[]", "missing": True}))
        for i in issues:
            k = i["key"]
            i["tags"] = tags.get(k, [])
            i["packages"] = pkgs.get(k, [])
            e = eff.get(k)
            i["effort"] = {"state": e["state"], "days": e["days"], "doc": e["doc"]} if e else {"state": "unknown"}
            i["tests"] = tests.get(k, {})
            i["notes"] = notes.get(k, 0)
            i["sources"] = srcs.get(k, [])
            i["task"] = cards.get(k)
        return issues


def get_issue(key):
    with connect() as con:
        row = con.execute("SELECT * FROM issues WHERE key=?", (key,)).fetchone()
        issue = _decode(dict(row)) if row else {"key": key, "missing": True, "summary": "(not fetched from Jira yet)",
                                                 "sprints": [], "jira_labels": [], "fix_versions": [],
                                                 "subtasks": [], "description": ""}
        issue["sources"] = [r[0] for r in con.execute("SELECT source FROM issue_sources WHERE issue_key=?", (key,))]
        from . import tasks
        issue["task"] = tasks.key_states({key}).get(key)
        issue["focus"] = tasks.focus_for_key(con, key)
        issue["tags"] = [r[0] for r in con.execute("SELECT tag_id FROM issue_tags WHERE issue_key=?", (key,))]
        issue["packages"] = [r[0] for r in con.execute("SELECT package_id FROM package_items WHERE issue_key=?", (key,))]
        e = con.execute("SELECT * FROM effort WHERE issue_key=?", (key,)).fetchone()
        issue["effort"] = dict(e) if e else {"issue_key": key, "state": "unknown", "days": None, "doc": "", "note": ""}
        issue["comments"] = _rows(con.execute("SELECT * FROM comments WHERE issue_key=? ORDER BY created, id", (key,)))
        issue["attachments"] = _rows(con.execute("SELECT * FROM attachments WHERE issue_key=? ORDER BY created, id", (key,)))
        d = con.execute("SELECT * FROM issue_details WHERE issue_key=?", (key,)).fetchone()
        issue["details_fetched"] = d["fetched"] if d else ""
        issue["comment_total"] = d["comment_total"] if d else 0
        issue["notes_list"] = _rows(con.execute("SELECT * FROM notes WHERE issue_key=? ORDER BY created DESC, id DESC", (key,)))
        issue["tests_list"] = _rows(con.execute("SELECT * FROM tests WHERE issue_key=? ORDER BY position, id", (key,)))
        return issue


def issue_exists(key):
    with connect() as con:
        return con.execute("SELECT 1 FROM issues WHERE key=?", (key,)).fetchone() is not None


# ---------------------------------------------------------------- tags

def list_tags():
    with connect() as con:
        return _rows(con.execute("SELECT t.*, (SELECT COUNT(*) FROM issue_tags it WHERE it.tag_id=t.id) AS count "
                                 "FROM tags t ORDER BY name COLLATE NOCASE"))


def create_tag(name, color="blue"):
    name = (name or "").strip()
    if not name:
        raise ValueError("Tag name cannot be empty.")
    color = color if color in TAG_COLORS else "blue"
    with connect() as con:
        try:
            cur = con.execute("INSERT INTO tags (name, color) VALUES (?, ?)", (name, color))
        except sqlite3.IntegrityError:
            raise ValueError(f"Tag '{name}' already exists.")
        return cur.lastrowid


def update_tag(tag_id, name=None, color=None):
    with connect() as con:
        if name is not None:
            name = name.strip()
            if not name:
                raise ValueError("Tag name cannot be empty.")
            try:
                con.execute("UPDATE tags SET name=? WHERE id=?", (name, tag_id))
            except sqlite3.IntegrityError:
                raise ValueError(f"Tag '{name}' already exists.")
        if color is not None and color in TAG_COLORS:
            con.execute("UPDATE tags SET color=? WHERE id=?", (color, tag_id))


def delete_tag(tag_id):
    with connect() as con:
        con.execute("DELETE FROM issue_tags WHERE tag_id=?", (tag_id,))
        con.execute("DELETE FROM task_tags WHERE tag_id=?", (tag_id,))
        con.execute("DELETE FROM tags WHERE id=?", (tag_id,))


def set_tag(keys, tag_id, on=True):
    with connect() as con:
        for k in keys:
            if on:
                con.execute("INSERT OR IGNORE INTO issue_tags (issue_key, tag_id) VALUES (?, ?)", (k, tag_id))
            else:
                con.execute("DELETE FROM issue_tags WHERE issue_key=? AND tag_id=?", (k, tag_id))


# ---------------------------------------------------------------- packages

def list_packages():
    with connect() as con:
        pkgs = _rows(con.execute("SELECT p.*, pr.name AS project_name, pr.color AS project_color FROM packages p "
                                 "LEFT JOIN projects pr ON pr.id = p.project_id "
                                 "ORDER BY p.status, COALESCE(NULLIF(p.target_date,''),'9999'), p.id DESC"))
        added = {}
        for pid, key, stamp in con.execute("SELECT i.package_id, i.issue_key, i.added FROM package_items i "
                                           "JOIN packages p ON p.id = i.package_id WHERE p.kind='list'"):
            added.setdefault(pid, {})[key] = stamp
        for p in pkgs:
            p.update(package_stats(con, p["id"]))
            if p.get("kind") == "list":  # tracking lists show when each issue was added
                p["added"] = added.get(p["id"], {})
        return pkgs


def package_stats(con, pid):
    keys = [r[0] for r in con.execute("SELECT issue_key FROM package_items WHERE package_id=?", (pid,))]
    stats = {"items": len(keys), "effort": {s: 0 for s in EFFORT_STATES}, "days": 0.0,
             "tests": {r: 0 for r in TEST_RESULTS}, "done": 0,
             "deps": release_summary(con.execute("SELECT * FROM package_release WHERE package_id=?", (pid,)).fetchone())}
    stats["checklist"] = checklist(con, pid, keys, stats["deps"])
    if not keys:
        return stats
    marks = ",".join("?" * len(keys))
    eff = {r["issue_key"]: r for r in con.execute(f"SELECT * FROM effort WHERE issue_key IN ({marks})", keys)}
    for k in keys:
        e = eff.get(k)
        state = e["state"] if e else "unknown"
        stats["effort"][state] = stats["effort"].get(state, 0) + 1
        if e and e["days"]:
            stats["days"] += float(e["days"])
    for r in con.execute(f"SELECT result, COUNT(*) FROM tests WHERE issue_key IN ({marks}) GROUP BY result", keys):
        stats["tests"][r[0]] = r[1]
    stats["done"] = con.execute(f"SELECT COUNT(*) FROM issues WHERE status_cat='done' AND key IN ({marks})", keys).fetchone()[0]
    stats["days"] = round(stats["days"], 2)
    return stats


def get_package(pid):
    with connect() as con:
        row = con.execute("SELECT p.*, pr.name AS project_name, pr.color AS project_color FROM packages p "
                          "LEFT JOIN projects pr ON pr.id = p.project_id WHERE p.id=?", (pid,)).fetchone()
        if not row:
            return None
        p = dict(row)
        p.update(package_stats(con, pid))
        rows = con.execute("SELECT issue_key, added FROM package_items WHERE package_id=? ORDER BY added", (pid,)).fetchall()
        p["keys"] = [r[0] for r in rows]
        p["added"] = {r[0]: r[1] for r in rows}
        p["release"] = _release_row(con, pid)
        return p


def _project_id(con, value):
    """'' / None / 0 = no project; otherwise the id of an existing project (Tasks)."""
    if value in (None, "", 0, "0"):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError("Invalid project.")
    if not con.execute("SELECT 1 FROM projects WHERE id=?", (value,)).fetchone():
        raise ValueError("Project not found.")
    return value


def create_package(name, description="", target_date="", stage="planning", project_id=None, kind="release"):
    name = (name or "").strip()
    if not name:
        raise ValueError("Package name cannot be empty.")
    kind = kind or "release"
    if kind not in PKG_KINDS:
        raise ValueError("Invalid package kind.")
    stage = stage or "planning"
    if stage not in PKG_STAGES:
        raise ValueError("Invalid package stage.")
    with connect() as con:
        stamp = now()
        pid = con.execute("INSERT INTO packages (name, description, target_date, created, stage, stage_updated, project_id, kind) "
                          "VALUES (?,?,?,?,?,?,?,?)", (name, description or "", target_date or "", stamp, stage, stamp,
                                                       _project_id(con, project_id), kind)).lastrowid
        _add_default_checks(con, pid)
        return pid


def update_package(pid, **fields):
    allowed = {k: v for k, v in fields.items()
               if k in ("name", "description", "target_date", "status", "stage", "kind") and v is not None}
    if "kind" in allowed and allowed["kind"] not in PKG_KINDS:
        raise ValueError("Invalid package kind.")
    if "name" in allowed and not str(allowed["name"]).strip():
        raise ValueError("Package name cannot be empty.")
    if "status" in allowed and allowed["status"] not in ("open", "closed"):
        raise ValueError("Invalid package status.")
    if "stage" in allowed:
        if allowed["stage"] not in PKG_STAGES:
            raise ValueError("Invalid package stage.")
        allowed["stage_updated"] = now()
    with connect() as con:
        if "project_id" in fields:  # present = set it ('' / None clears)
            allowed["project_id"] = _project_id(con, fields["project_id"])
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        con.execute(f"UPDATE packages SET {sets} WHERE id=?", (*allowed.values(), pid))


def delete_package(pid):
    with connect() as con:
        con.execute("DELETE FROM package_items WHERE package_id=?", (pid,))
        con.execute("DELETE FROM package_release WHERE package_id=?", (pid,))
        con.execute("DELETE FROM package_checks WHERE package_id=?", (pid,))
        con.execute("DELETE FROM code_checks WHERE package_id=?", (pid,))
        con.execute("DELETE FROM code_targets WHERE package_id=?", (pid,))
        con.execute("DELETE FROM packages WHERE id=?", (pid,))


def add_to_package(pid, keys):
    stamp = now()
    with connect() as con:
        if not con.execute("SELECT 1 FROM packages WHERE id=?", (pid,)).fetchone():
            raise ValueError("Package not found.")
        added = 0
        for k in keys:
            cur = con.execute("INSERT OR IGNORE INTO package_items (package_id, issue_key, added) VALUES (?,?,?)", (pid, k, stamp))
            added += cur.rowcount
        return added


def remove_from_package(pid, keys):
    with connect() as con:
        for k in keys:
            con.execute("DELETE FROM package_items WHERE package_id=? AND issue_key=?", (pid, k))


# ---------------------------------------------------------------- release dependencies (dependency report, per package)

def release_summary(row):
    """What the dependency report knows about one package: each part is 'yes' (filled), 'none' (marked as not needed)
    or '' (still open). It is complete when config, DB (script + rollback) and impact analysis are all settled."""
    if row is None:
        return {"conf": "", "db": "", "impact": "", "state": "empty"}
    r = dict(row)
    conf = "yes" if (r.get("conf") or "").strip() else ("none" if r.get("conf_none") else "")
    has_db, has_rb = bool((r.get("db_script") or "").strip()), bool((r.get("rollback") or "").strip())
    if has_db and has_rb:
        db = "yes"
    elif has_db or has_rb:
        db = "half"  # a DB script without its rollback (or the other way round) is not done
    else:
        db = "none" if r.get("db_none") else ""
    impact = "yes" if (r.get("impact") or "").strip() else ""
    settled = sum(1 for v in (conf, db, impact) if v in ("yes", "none"))
    touched = settled or db == "half"
    state = "complete" if settled == 3 else ("partial" if touched else "empty")
    return {"conf": conf, "db": db, "impact": impact, "state": state}


def _release_row(con, pid):
    r = con.execute("SELECT * FROM package_release WHERE package_id=?", (pid,)).fetchone()
    out = dict(r) if r else {"package_id": pid, "conf": "", "conf_none": 0, "db_script": "", "rollback": "",
                             "db_none": 0, "impact": "", "updated": ""}
    out.update(summary=release_summary(r))
    return out


def get_release(pid):
    with connect() as con:
        return _release_row(con, pid)


def set_release(pid, fields):
    """Save the given parts of a package's dependency info (fields left out keep their value)."""
    fields = fields or {}
    row = {}
    for f in RELEASE_TEXT:
        if f in fields:
            v = str(fields.get(f) or "")
            if len(v) > RELEASE_MAX:
                raise ValueError(f"The text is too long (at most {RELEASE_MAX:,} characters per field).")
            row[f] = v
    for f in ("conf_none", "db_none"):
        if f in fields:
            row[f] = 1 if fields.get(f) else 0
    with connect() as con:
        if not con.execute("SELECT 1 FROM packages WHERE id=?", (pid,)).fetchone():
            raise ValueError("Package not found.")
        cur = _release_row(con, pid)
        merged = {f: row.get(f, cur.get(f)) for f in (*RELEASE_TEXT, "conf_none", "db_none")}
        empty = not any((merged[f] or "").strip() for f in RELEASE_TEXT) and not merged["conf_none"] and not merged["db_none"]
        if empty:  # nothing left: no row
            con.execute("DELETE FROM package_release WHERE package_id=?", (pid,))
        else:
            con.execute("INSERT INTO package_release (package_id, conf, conf_none, db_script, rollback, db_none, impact, updated) "
                        "VALUES (:p, :conf, :conf_none, :db_script, :rollback, :db_none, :impact, :u) "
                        "ON CONFLICT(package_id) DO UPDATE SET conf=:conf, conf_none=:conf_none, db_script=:db_script, "
                        "rollback=:rollback, db_none=:db_none, impact=:impact, updated=:u",
                        dict(merged, p=pid, u=now()))
        return _release_row(con, pid)


# ---------------------------------------------------------------- release checklist (per package)

def checklist(con, pid, keys, deps):
    """The package's release checklist: automatic rows from what Radar already knows (test results,
    dependency report) and the analyst's hand-ticked rows (security scan check and own rows). 'ready' = nothing open."""
    rows = []

    def auto(code, title, ok, detail=""):
        rows.append({"id": code, "kind": "auto", "title": title, "state": "done" if ok else "open", "detail": detail})

    def short(ks):
        return ", ".join(ks[:6]) + (f" +{len(ks) - 6}" if len(ks) > 6 else "")

    # no "issues ready in Jira" row: the user does not want the checklist to follow Jira statuses (0.38.1)
    if keys:
        marks = ",".join("?" * len(keys))
        bad, todo = [], 0
        for k, result, n in con.execute(f"SELECT issue_key, result, COUNT(*) FROM tests WHERE issue_key IN ({marks}) "
                                        f"GROUP BY issue_key, result", keys):
            if result in ("fail", "blocked") and k not in bad:
                bad.append(k)
            if result == "todo":
                todo += n
        parts = ([f"failed / blocked: {short(bad)}"] if bad else []) + ([f"{todo} not run"] if todo else [])
        auto("tests", "Test cases passed (none failed, blocked or not run)", not parts, " · ".join(parts))
    word = {"yes": "given", "none": "marked as none", "half": "rollback missing", "": "missing"}
    auto("conf", "Configuration changes given (or marked as none)", deps["conf"] in ("yes", "none"), word[deps["conf"]])
    auto("db", "DB script and rollback given (or marked as none)", deps["db"] in ("yes", "none"), word[deps["db"]])
    auto("impact", "Impact analysis written", deps["impact"] == "yes", word[deps["impact"]])
    for r in con.execute("SELECT * FROM package_checks WHERE package_id=? ORDER BY position, id", (pid,)):
        rows.append({"id": r["id"], "kind": "manual", "code": r["code"], "title": r["title"], "state": r["state"],
                     "note": r["note"], "updated": r["updated"]})
    left = [r for r in rows if r["state"] == "open"]
    return {"items": rows, "open": len(left), "total": len(rows), "ready": not left}


def add_check(pid, title):
    title = (title or "").strip()
    if not title:
        raise ValueError("The checklist item cannot be empty.")
    if len(title) > 300:
        raise ValueError("The checklist item is too long (at most 300 characters).")
    with connect() as con:
        if not con.execute("SELECT 1 FROM packages WHERE id=?", (pid,)).fetchone():
            raise ValueError("Package not found.")
        pos = con.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM package_checks WHERE package_id=?", (pid,)).fetchone()[0]
        return con.execute("INSERT INTO package_checks (package_id, title, position, updated) VALUES (?,?,?,?)",
                           (pid, title, pos, now())).lastrowid


def update_check(cid, state=None, note=None, title=None):
    row = {}
    if state is not None:
        if state not in CHECK_STATES:
            raise ValueError("Invalid checklist state.")
        row["state"] = state
    if note is not None:
        row["note"] = str(note)[:2000]
    with connect() as con:
        r = con.execute("SELECT code FROM package_checks WHERE id=?", (cid,)).fetchone()
        if not r:
            raise ValueError("Checklist item not found.")
        if title is not None:
            if r["code"]:
                raise ValueError("A built-in checklist item cannot be renamed.")
            title = str(title).strip()
            if not title:
                raise ValueError("The checklist item cannot be empty.")
            row["title"] = title[:300]
        if not row:
            return
        row["updated"] = now()
        con.execute(f"UPDATE package_checks SET {', '.join(k + '=?' for k in row)} WHERE id=?", (*row.values(), cid))


def delete_check(cid):
    with connect() as con:
        r = con.execute("SELECT code FROM package_checks WHERE id=?", (cid,)).fetchone()
        if not r:
            raise ValueError("Checklist item not found.")
        if r["code"]:
            raise ValueError("A built-in checklist item cannot be deleted; mark it as not needed instead.")
        con.execute("DELETE FROM package_checks WHERE id=?", (cid,))


# ---------------------------------------------------------------- effort

def set_effort(key, state="unknown", days=None, doc="", note=""):
    if state not in EFFORT_STATES:
        raise ValueError("Invalid effort status.")
    if days in ("", None):
        days = None
    else:
        try:
            days = float(str(days).replace(",", "."))
        except ValueError:
            raise ValueError("Effort (man-days) must be a number.")
        if days < 0:
            raise ValueError("Effort cannot be negative.")
    with connect() as con:
        con.execute("INSERT INTO effort (issue_key, state, days, doc, note, updated) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(issue_key) DO UPDATE SET state=excluded.state, days=excluded.days, "
                    "doc=excluded.doc, note=excluded.note, updated=excluded.updated",
                    (key, state, days, doc or "", note or "", now()))


# ---------------------------------------------------------------- notes

def add_note(key, text):
    text = (text or "").strip()
    if not text:
        raise ValueError("The note cannot be empty.")
    with connect() as con:
        return con.execute("INSERT INTO notes (issue_key, text, created) VALUES (?,?,?)", (key, text, now())).lastrowid


def update_note(note_id, text):
    text = (text or "").strip()
    if not text:
        raise ValueError("The note cannot be empty.")
    with connect() as con:
        con.execute("UPDATE notes SET text=?, edited=? WHERE id=?", (text, now(), note_id))


def delete_note(note_id):
    with connect() as con:
        con.execute("DELETE FROM notes WHERE id=?", (note_id,))


# ---------------------------------------------------------------- tests

TEST_FIELDS = ("title", "steps", "expected", "env", "result", "bug_url", "note")


def _check_test(fields):
    if "title" in fields and not str(fields["title"] or "").strip():
        raise ValueError("Test case title cannot be empty.")
    if "result" in fields and fields["result"] not in TEST_RESULTS:
        raise ValueError("Invalid test result.")
    if "env" in fields and fields["env"] not in ENVS:
        raise ValueError("Invalid environment.")


def add_test(key, **fields):
    data = {f: fields.get(f) for f in TEST_FIELDS if fields.get(f) is not None}
    data.setdefault("title", "")
    _check_test(data)
    stamp = now()
    with connect() as con:
        pos = con.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM tests WHERE issue_key=?", (key,)).fetchone()[0]
        cols = ["issue_key", "position", "created", "updated", *data]
        vals = [key, pos, stamp, stamp, *data.values()]
        return con.execute(f"INSERT INTO tests ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals).lastrowid


def update_test(test_id, **fields):
    data = {f: fields[f] for f in TEST_FIELDS if f in fields and fields[f] is not None}
    _check_test(data)
    if not data:
        return
    data["updated"] = now()
    with connect() as con:
        con.execute(f"UPDATE tests SET {', '.join(k + '=?' for k in data)} WHERE id=?", (*data.values(), test_id))


def delete_test(test_id):
    with connect() as con:
        con.execute("DELETE FROM tests WHERE id=?", (test_id,))


def tests_for(keys):
    if not keys:
        return {}
    with connect() as con:
        out = {}
        marks = ",".join("?" * len(keys))
        for r in con.execute(f"SELECT * FROM tests WHERE issue_key IN ({marks}) ORDER BY position, id", list(keys)):
            out.setdefault(r["issue_key"], []).append(dict(r))
        return out


def notes_for(keys):
    if not keys:
        return {}
    with connect() as con:
        out = {}
        marks = ",".join("?" * len(keys))
        for r in con.execute(f"SELECT * FROM notes WHERE issue_key IN ({marks}) ORDER BY created DESC, id DESC", list(keys)):
            out.setdefault(r["issue_key"], []).append(dict(r))
        return out


def effort_notes_for(keys):
    """{key: effort note} for the issues that have one (the issue list leaves the note out to stay small)."""
    if not keys:
        return {}
    with connect() as con:
        marks = ",".join("?" * len(keys))
        return {r["issue_key"]: r["note"] for r in con.execute(
            f"SELECT issue_key, note FROM effort WHERE issue_key IN ({marks}) AND TRIM(COALESCE(note, '')) != ''",
            list(keys))}


# ---------------------------------------------------------------- comments / attachments (cache)

def save_details(key, comments, attachments, comment_total=None, description=None):
    """Replace the cached comments/attachments of one issue (newest COMMENTS_KEEP comments)."""
    comments = sorted(comments, key=lambda c: (c.get("created") or "", str(c.get("id"))))[-COMMENTS_KEEP:]
    with connect() as con:
        con.execute("DELETE FROM comments WHERE issue_key=?", (key,))
        con.execute("DELETE FROM attachments WHERE issue_key=?", (key,))
        for c in comments:
            con.execute("INSERT OR REPLACE INTO comments (id, issue_key, author, body, created, updated) VALUES (?,?,?,?,?,?)",
                        (str(c["id"]), key, c.get("author", ""), _cut(c.get("body"), COMMENT_MAX), c.get("created", ""), c.get("updated", "")))
        for a in attachments:
            con.execute("INSERT OR REPLACE INTO attachments (id, issue_key, filename, size, mime, author, created, url) VALUES (?,?,?,?,?,?,?,?)",
                        (str(a["id"]), key, a.get("filename", ""), a.get("size") or 0, a.get("mime", ""), a.get("author", ""), a.get("created", ""), a.get("url", "")))
        con.execute("INSERT INTO issue_details (issue_key, fetched, comment_total) VALUES (?,?,?) "
                    "ON CONFLICT(issue_key) DO UPDATE SET fetched=excluded.fetched, comment_total=excluded.comment_total",
                    (key, now(), comment_total if comment_total is not None else len(comments)))
        if description is not None:
            con.execute("UPDATE issues SET description=? WHERE key=?", (_cut(description, DESC_MAX), key))


def search_descriptions(words):
    """Keys whose description contains every word (case-insensitive for ASCII; Turkish letters as typed)."""
    words = [w for w in (words or []) if len(w) >= 2]
    if not words:
        return []
    where = " AND ".join("LOWER(description) LIKE ?" for _ in words)
    with connect() as con:
        return [r[0] for r in con.execute(f"SELECT key FROM issues WHERE {where}", [f"%{w.lower()}%" for w in words])]


def storage_stats():
    with connect() as con:
        q = lambda sql: con.execute(sql).fetchone()[0] or 0  # noqa: E731
        stats = {
            "issues": q("SELECT COUNT(*) FROM issues"),
            "description_bytes": q("SELECT SUM(LENGTH(description)) FROM issues"),
            "comments": q("SELECT COUNT(*) FROM comments"),
            "comment_bytes": q("SELECT SUM(LENGTH(body)) FROM comments"),
            "attachments": q("SELECT COUNT(*) FROM attachments"),
            "detail_issues": q("SELECT COUNT(*) FROM issue_details"),
        }
    try:
        stats["db_bytes"] = os.path.getsize(DB_FILE) + (os.path.getsize(DB_FILE + "-wal") if os.path.exists(DB_FILE + "-wal") else 0)
    except OSError:
        stats["db_bytes"] = 0
    return stats


def clear_cache():
    """Drop cached comments/attachment lists (they are re-read when an issue is opened) and compact."""
    with connect() as con:
        con.execute("DELETE FROM comments")
        con.execute("DELETE FROM attachments")
        con.execute("DELETE FROM issue_details")
    con = _open()
    try:
        con.execute("VACUUM")
    finally:
        con.close()


# ---------------------------------------------------------------- sub-tasks / hidden types

def set_subtasks(parent, subtasks):
    """Replace the sub-task list of one issue (e.g. enriched with assignees when its panel opens)."""
    with connect() as con:
        con.execute("UPDATE issues SET subtasks=? WHERE key=?", (json.dumps(subtasks, ensure_ascii=False), parent))


def patch_subtasks(children):
    """children: sub-task dicts with 'parent'. Updates the copy kept under each parent (status changes of
    a sub-task do not mark its parent as updated in Jira, so incremental syncs would miss them)."""
    by_parent = {}
    for c in children:
        if c.get("parent"):
            by_parent.setdefault(c["parent"], []).append(c)
    if not by_parent:
        return 0
    changed = 0
    with connect() as con:
        for parent, kids in by_parent.items():
            row = con.execute("SELECT subtasks FROM issues WHERE key=?", (parent,)).fetchone()
            if not row:
                continue
            try:
                cur = json.loads(row[0] or "[]")
            except ValueError:
                cur = []
            index = {s.get("key"): s for s in cur}
            stamp = now()
            for k in kids:
                entry = {x: v for x, v in k.items() if x != "parent"}
                if k["key"] in index:
                    was = index[k["key"]].get("status") or ""
                    if was and k.get("status") and was != k["status"]:
                        _save_changes(con, parent, [("subtask", was, k["status"], k["key"], k.get("type") or "")], stamp)
                    index[k["key"]].update(entry)
                else:
                    cur.append(entry)
            con.execute("UPDATE issues SET subtasks=? WHERE key=?", (json.dumps(cur, ensure_ascii=False), parent))
            changed += 1
    return changed


_ANALYST_DATA = ("EXISTS (SELECT 1 FROM package_items x WHERE x.issue_key=issues.key) OR "
                 "EXISTS (SELECT 1 FROM issue_tags x WHERE x.issue_key=issues.key) OR "
                 "EXISTS (SELECT 1 FROM notes x WHERE x.issue_key=issues.key) OR "
                 "EXISTS (SELECT 1 FROM tests x WHERE x.issue_key=issues.key) OR "
                 "EXISTS (SELECT 1 FROM tasks x WHERE x.issue_key=issues.key) OR "
                 "EXISTS (SELECT 1 FROM effort x WHERE x.issue_key=issues.key AND x.state != 'unknown')")


def kept_keys_of_types(types):
    """Issues of hidden types that still carry the analyst's own data (they stay and are refreshed)."""
    types = list(types or [])
    if not types:
        return []
    marks = ",".join("?" * len(types))
    with connect() as con:
        return [r[0] for r in con.execute(f"SELECT key FROM issues WHERE type IN ({marks}) AND local=0 AND ({_ANALYST_DATA})", types)]


def _drop_cached(con, key):
    """Remove what Jira gave for one issue (the analyst's own data is not touched)."""
    for sql in ("DELETE FROM issues WHERE key=?", "DELETE FROM issue_sources WHERE issue_key=?",
                "DELETE FROM comments WHERE issue_key=?", "DELETE FROM attachments WHERE issue_key=?",
                "DELETE FROM issue_details WHERE issue_key=?"):
        con.execute(sql, (key,))


def prune_types(types):
    """Drop cached issues of hidden types that hold no analyst data (frees space)."""
    types = list(types or [])
    if not types:
        return 0
    marks = ",".join("?" * len(types))
    with connect() as con:
        keys = [r[0] for r in con.execute(f"SELECT key FROM issues WHERE type IN ({marks}) AND local=0 AND NOT ({_ANALYST_DATA})", types)]
        for k in keys:
            _drop_cached(con, k)
        return len(keys)


# ---------------------------------------------------------------- hidden issues and hide rules (config: hidden_keys, hide_rules)

HIDE_FIELDS = ("status", "resolution", "label")


def hide_hit(issue, keys, rules):
    """Whether an issue (a normalized Jira item or a cached row) is hidden by key or by one of the rules."""
    if issue.get("key") in keys:
        return True
    for r in rules:
        f, v = r.get("field"), (r.get("value") or "").strip().lower()
        if not v:
            continue
        if f == "status" and (issue.get("status") or "").strip().lower() == v:
            return True
        if f == "resolution" and (issue.get("resolution") or "").strip().lower() == v:
            return True
        if f == "label":
            labels = issue.get("jira_labels") or []
            if isinstance(labels, str):
                try:
                    labels = json.loads(labels)
                except ValueError:
                    labels = []
            if v in (str(x).strip().lower() for x in labels):
                return True
    return False


def prune_hidden(keys=(), rules=()):
    """Drop cached issues that are now hidden, unless they hold analyst data (package, tag, note, test, effort,
    board card): those rows stay (packages still show them) but leave the lists and are no longer refreshed.
    Returns the keys removed."""
    keys, rules = set(keys or ()), list(rules or ())
    if not keys and not rules:
        return []
    with connect() as con:
        rows = _rows(con.execute(f"SELECT key, status, resolution, jira_labels FROM issues WHERE local=0 AND NOT ({_ANALYST_DATA})"))
        gone = [r["key"] for r in rows if hide_hit(r, keys, rules)]
        for k in gone:
            _drop_cached(con, k)
            con.execute("DELETE FROM issue_changes WHERE issue_key=?", (k,))
        return gone


def hidden_with_data(keys):
    """Which of these keys carry analyst data (they stay in the database when hidden)."""
    keys = list(keys or [])
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    with connect() as con:
        return [r[0] for r in con.execute(f"SELECT key FROM issues WHERE key IN ({marks}) AND ({_ANALYST_DATA})", keys)]


# ---------------------------------------------------------------- Jira usage (request counter)

USAGE_DAYS = 90
RUNS_KEEP = 50


def record_call(purpose, kind, status, nbytes, ms=0):
    day = datetime.now().strftime("%Y-%m-%d")
    err = 1 if (not status or status >= 400) else 0
    with connect() as con:
        con.execute("INSERT INTO jira_usage (day, purpose, kind, calls, bytes, errors) VALUES (?,?,?,1,?,?) "
                    "ON CONFLICT(day, purpose, kind) DO UPDATE SET calls=calls+1, bytes=bytes+excluded.bytes, "
                    "errors=errors+excluded.errors", (day, purpose, kind, nbytes or 0, err))


def add_sync_run(started, seconds, calls, nbytes, items, full, error=""):
    with connect() as con:
        con.execute("INSERT INTO sync_runs (started, seconds, calls, bytes, items, full, error) VALUES (?,?,?,?,?,?,?)",
                    (started, seconds, calls, nbytes, items, 1 if full else 0, error or ""))
        con.execute("DELETE FROM sync_runs WHERE id NOT IN (SELECT id FROM sync_runs ORDER BY id DESC LIMIT ?)", (RUNS_KEEP,))
        cutoff = (datetime.now() - timedelta(days=USAGE_DAYS)).strftime("%Y-%m-%d")
        con.execute("DELETE FROM jira_usage WHERE day < ?", (cutoff,))


def usage_summary(days=14):
    today = datetime.now().strftime("%Y-%m-%d")
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with connect() as con:
        daily = _rows(con.execute("SELECT day, SUM(calls) calls, SUM(bytes) bytes, SUM(errors) errors FROM jira_usage "
                                  "WHERE day >= ? GROUP BY day ORDER BY day DESC", (since,)))
        by_purpose = _rows(con.execute("SELECT purpose, SUM(calls) calls, SUM(bytes) bytes FROM jira_usage WHERE day=? "
                                       "GROUP BY purpose ORDER BY calls DESC", (today,)))
        by_kind = _rows(con.execute("SELECT kind, SUM(calls) calls, SUM(bytes) bytes FROM jira_usage WHERE day=? "
                                    "GROUP BY kind ORDER BY calls DESC", (today,)))
        runs = _rows(con.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 15"))
        total = con.execute("SELECT COALESCE(SUM(calls),0), COALESCE(SUM(bytes),0) FROM jira_usage WHERE day=?", (today,)).fetchone()
    return {"today": {"calls": total[0], "bytes": total[1], "by_purpose": by_purpose, "by_kind": by_kind},
            "daily": daily, "runs": runs}
