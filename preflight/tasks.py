"""Tasks: projects, Kanban columns, task cards (optionally linked to one Jira key) and focus (pomodoro) sessions.

This is the analyst's own data: Jira sync never touches these tables, and nothing here is ever written to Jira.
Tables live in the same SQLite database; `init()` is called by store when the database is opened.
"""
import json
import re
from datetime import datetime, timedelta

from . import recur, store
from .store import connect, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, color TEXT DEFAULT 'blue',
    position INTEGER DEFAULT 0, archived INTEGER DEFAULT 0, created TEXT
);
CREATE TABLE IF NOT EXISTS board_columns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, position INTEGER DEFAULT 0, is_done INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, project_id INTEGER, column_id INTEGER, position INTEGER DEFAULT 0,
    issue_key TEXT, note TEXT DEFAULT '', checklist TEXT DEFAULT '[]', estimate_min INTEGER,
    created TEXT, updated TEXT, done_at TEXT, archived INTEGER DEFAULT 0, external_id TEXT
);
CREATE TABLE IF NOT EXISTS task_tags (
    task_id INTEGER, tag_id INTEGER, PRIMARY KEY (task_id, tag_id)
);
CREATE TABLE IF NOT EXISTS focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,                 -- NULL = focus without a task
    kind TEXT DEFAULT 'focus',       -- focus | short_break | long_break
    started TEXT, ended TEXT,        -- ended NULL = still running (or paused)
    planned_min INTEGER, actual_sec INTEGER DEFAULT 0, completed INTEGER DEFAULT 0,
    paused_at TEXT, paused_sec INTEGER DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_issue ON tasks(issue_key) WHERE issue_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_external ON tasks(external_id) WHERE external_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_tasks_column ON tasks(column_id, position);
CREATE INDEX IF NOT EXISTS ix_focus_task ON focus_sessions(task_id);
CREATE INDEX IF NOT EXISTS ix_focus_started ON focus_sessions(started);
CREATE TABLE IF NOT EXISTS task_completions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER, title TEXT,     -- the title is kept: the record stays when the card is deleted
    done_at TEXT,                    -- when it was ticked
    due_date TEXT,                   -- the due date it was ticked for (a repeating card moves on)
    recurring INTEGER DEFAULT 0,
    checklist TEXT                   -- repeating card: its checklist before it was reset (for Undo)
);
CREATE INDEX IF NOT EXISTS ix_completions_done ON task_completions(done_at);
"""

DEFAULT_COLUMNS = (("To do", 0), ("In progress", 0), ("Done", 1))
FOCUS_KINDS = ("focus", "short_break", "long_break")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
TITLE_MAX = 500
NOTE_MAX = 100_000
CHECKLIST_MAX = 200
TIME_FMT = "%Y-%m-%d %H:%M:%S"
DONE_VISIBLE_DAYS = 14  # cards done earlier leave the board and are found under "Archive"


def _done_cutoff():
    return (_parse(now()) - timedelta(days=DONE_VISIBLE_DAYS)).strftime(TIME_FMT)


class DuplicateKey(ValueError):
    """A Jira key can have only one card; carries the id of the card that already has it."""

    def __init__(self, key, task_id):
        super().__init__(f"{key} is already on the board on a card.")
        self.key, self.task_id = key, task_id


def init(con):
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
    if "note_page_id" not in cols:  # added in 0.14.0: the card's own Notlar page
        con.execute("ALTER TABLE tasks ADD COLUMN note_page_id INTEGER")
    fcols = {r[1] for r in con.execute("PRAGMA table_info(focus_sessions)")}
    if "source" not in fcols:  # added in 0.16.0: NULL = the counter, 'manual' = added / corrected by hand
        con.execute("ALTER TABLE focus_sessions ADD COLUMN source TEXT")
    if "jira_status" not in cols:  # added in 0.15.0: last known state of the issue (filled once from the cache)
        for col in ("jira_summary", "jira_status", "jira_cat"):
            con.execute(f"ALTER TABLE tasks ADD COLUMN {col} TEXT")
        con.execute("UPDATE tasks SET (jira_summary, jira_status, jira_cat) = "
                    "(SELECT summary, status, status_cat FROM issues WHERE key=tasks.issue_key) "
                    "WHERE issue_key IS NOT NULL AND EXISTS (SELECT 1 FROM issues WHERE key=tasks.issue_key)")
    if "due_date" not in cols:  # added in 0.20.0: Todoist-like due date, time, priority and repeat
        con.execute("ALTER TABLE tasks ADD COLUMN due_date TEXT")
        con.execute("ALTER TABLE tasks ADD COLUMN due_time TEXT")
        con.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 4")
        con.execute("ALTER TABLE tasks ADD COLUMN recur TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS ix_tasks_due ON tasks(due_date)")
    if not con.execute("SELECT 1 FROM board_columns LIMIT 1").fetchone():
        for pos, (name, done) in enumerate(DEFAULT_COLUMNS):
            con.execute("INSERT INTO board_columns (name, position, is_done) VALUES (?,?,?)", (name, pos, done))


def _name(value, what, limit=80):
    value = str(value or "").strip()
    if not value:
        raise ValueError(f"{what} cannot be empty.")
    return value[:limit]


def _color(value):
    return value if value in store.TAG_COLORS else "blue"


# ---------------------------------------------------------------- projects

def list_projects(include_archived=True):
    with connect() as con:
        where = "" if include_archived else " WHERE archived=0"
        return store._rows(con.execute(f"SELECT * FROM projects{where} ORDER BY archived, position, id"))


def create_project(name, color="blue"):
    name = _name(name, "Project name")
    with connect() as con:
        if con.execute("SELECT 1 FROM projects WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            raise ValueError(f"Project '{name}' already exists.")
        pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM projects").fetchone()[0]
        return con.execute("INSERT INTO projects (name, color, position, created) VALUES (?,?,?,?)",
                           (name, _color(color), pos, now())).lastrowid


def update_project(pid, name=None, color=None, archived=None):
    with connect() as con:
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("Project not found.")
        if name is not None:
            name = _name(name, "Project name")
            if con.execute("SELECT 1 FROM projects WHERE name=? COLLATE NOCASE AND id!=?", (name, pid)).fetchone():
                raise ValueError(f"Project '{name}' already exists.")
            con.execute("UPDATE projects SET name=? WHERE id=?", (name, pid))
        if color is not None:
            con.execute("UPDATE projects SET color=? WHERE id=?", (_color(color), pid))
        if archived is not None:
            con.execute("UPDATE projects SET archived=? WHERE id=?", (1 if archived else 0, pid))


def order_projects(ids):
    with connect() as con:
        for pos, pid in enumerate(ids):
            con.execute("UPDATE projects SET position=? WHERE id=?", (pos, int(pid)))


def delete_project(pid):
    """Tasks of the project are kept and become 'projesiz'. Returns how many tasks were affected."""
    with connect() as con:
        n = con.execute("UPDATE tasks SET project_id=NULL WHERE project_id=?", (pid,)).rowcount
        con.execute("DELETE FROM projects WHERE id=?", (pid,))
        return n


# ---------------------------------------------------------------- columns

def list_columns():
    with connect() as con:
        return store._rows(con.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM tasks t WHERE t.column_id=c.id AND t.archived=0) AS count "
            "FROM board_columns c ORDER BY position, id"))


def create_column(name, is_done=False):
    name = _name(name, "Column name", 60)
    with connect() as con:
        pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM board_columns").fetchone()[0]
        return con.execute("INSERT INTO board_columns (name, position, is_done) VALUES (?,?,?)",
                           (name, pos, 1 if is_done else 0)).lastrowid


def update_column(cid, name=None, is_done=None):
    with connect() as con:
        if not con.execute("SELECT 1 FROM board_columns WHERE id=?", (cid,)).fetchone():
            raise ValueError("Column not found.")
        if name is not None:
            con.execute("UPDATE board_columns SET name=? WHERE id=?", (_name(name, "Column name", 60), cid))
        if is_done is not None:
            con.execute("UPDATE board_columns SET is_done=? WHERE id=?", (1 if is_done else 0, cid))
            # cards already in the column follow the new meaning
            if is_done:
                con.execute("UPDATE tasks SET done_at=COALESCE(done_at, ?) WHERE column_id=?", (now(), cid))
            else:
                con.execute("UPDATE tasks SET done_at=NULL WHERE column_id=?", (cid,))


def order_columns(ids):
    with connect() as con:
        for pos, cid in enumerate(ids):
            con.execute("UPDATE board_columns SET position=? WHERE id=?", (pos, int(cid)))


def delete_column(cid):
    """Only an empty column can go (archived cards count too: move them first), and one column always stays."""
    with connect() as con:
        if not con.execute("SELECT 1 FROM board_columns WHERE id=?", (cid,)).fetchone():
            raise ValueError("Column not found.")
        n = con.execute("SELECT COUNT(*) FROM tasks WHERE column_id=?", (cid,)).fetchone()[0]
        if n:
            raise ValueError(f"The column has {n} card(s); move them to another column first.")
        if con.execute("SELECT COUNT(*) FROM board_columns").fetchone()[0] <= 1:
            raise ValueError("The board must keep at least one column.")
        con.execute("DELETE FROM board_columns WHERE id=?", (cid,))


def _column(con, cid):
    row = con.execute("SELECT * FROM board_columns WHERE id=?", (cid,)).fetchone()
    if not row:
        raise ValueError("Column not found.")
    return row


def _first_column(con):
    return con.execute("SELECT * FROM board_columns ORDER BY is_done, position, id LIMIT 1").fetchone()


# ---------------------------------------------------------------- tasks

def _key(value):
    if value in (None, ""):
        return None
    value = str(value).strip().upper()
    if not KEY_RE.match(value):
        raise ValueError(f"Invalid Jira key: {value}")
    return value


def _checklist(value):
    if value is None:
        return "[]"
    if not isinstance(value, list) or len(value) > CHECKLIST_MAX:
        raise ValueError("Invalid checklist.")
    items = []
    for it in value:
        if not isinstance(it, dict):
            raise ValueError("Invalid checklist.")
        text = str(it.get("text") or "").strip()[:TITLE_MAX]
        if text:
            items.append({"text": text, "done": bool(it.get("done"))})
    return json.dumps(items, ensure_ascii=False)


def _estimate(value):
    if value in (None, ""):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError("The estimate must be a whole number of minutes.")
    if value < 0:
        raise ValueError("The estimate cannot be negative.")
    return value


def _today():
    return datetime.strptime(now()[:10], "%Y-%m-%d").date()


def _due_date(value):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ValueError("The due date must be in YYYY-MM-DD format.")


def _due_time(value):
    if value in (None, ""):
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(value).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("The time must be in HH:MM format.")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _priority(value):
    if value in (None, ""):
        return 4
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError("Priority must be 1 to 4.")
    if not 1 <= value <= 4:
        raise ValueError("Priority must be 1 to 4.")
    return value


def _schedule(due_date, due_time, rule):
    """Consistent due fields: a time needs a day (today), a repeat needs a first day (its first date from today)."""
    if rule and not due_date:
        due_date = recur.first_on_or_after(rule, _today()).isoformat()
    if due_time and not due_date:
        due_date = _today().isoformat()
    return due_date, due_time


def _project(con, pid):
    if pid in (None, ""):
        return None
    pid = int(pid)
    if not con.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise ValueError("Project not found.")
    return pid


def _check_key_free(con, key, task_id=None):
    if not key:
        return
    row = con.execute("SELECT id FROM tasks WHERE issue_key=?", (key,)).fetchone()
    if row and row[0] != task_id:
        raise DuplicateKey(key, row[0])


def _set_tags(con, task_id, tag_ids):
    con.execute("DELETE FROM task_tags WHERE task_id=?", (task_id,))
    for tid in tag_ids or []:
        con.execute("INSERT OR IGNORE INTO task_tags (task_id, tag_id) SELECT ?, id FROM tags WHERE id=?", (task_id, int(tid)))


def _compact(con, cid, exclude=None):
    """Renumber a column 0..n-1 (archived cards keep their place at the end)."""
    ids = [r[0] for r in con.execute("SELECT id FROM tasks WHERE column_id=? AND id IS NOT ? "
                                     "ORDER BY archived, position, id", (cid, exclude))]
    for pos, tid in enumerate(ids):
        con.execute("UPDATE tasks SET position=? WHERE id=?", (pos, tid))
    return ids


def _snapshot(con, task_id, key):
    """Remember the issue's summary and status on the card: it stays even if the issue leaves the cache."""
    if not key:
        con.execute("UPDATE tasks SET jira_summary=NULL, jira_status=NULL, jira_cat=NULL WHERE id=?", (task_id,))
        return
    row = con.execute("SELECT summary, status, status_cat FROM issues WHERE key=?", (key,)).fetchone()
    if row:
        con.execute("UPDATE tasks SET jira_summary=?, jira_status=?, jira_cat=? WHERE id=?", (*row, task_id))


def follow_issues(con, items):
    """Called by store.upsert_issues (sync): cards linked to these issues get the new summary / status.
    A card whose title is still the old Jira summary follows the new summary; a title the user wrote stays."""
    for it in items:
        summary = (it.get("summary") or "").strip()[:TITLE_MAX]
        con.execute("UPDATE tasks SET title = CASE WHEN ? != '' AND title = jira_summary THEN ? ELSE title END, "
                    "jira_summary = CASE WHEN ? != '' THEN ? ELSE jira_summary END, jira_status=?, jira_cat=? "
                    "WHERE issue_key=?", (summary, summary, summary, summary, it.get("status"), it.get("status_cat"),
                                          it.get("key")))


def _rules():
    from . import config
    return config.load().get("task_project_rules") or []


def guess_project(con, key):
    """Project for an issue taken onto the board, from the Ayarlar rules (APP -> DEMO-APP, DEMO -> DEMO).
    The project is created when it does not exist yet. None when no rule matches."""
    prefix = (key or "").split("-")[0].upper()
    for rule in _rules():
        if str(rule.get("prefix") or "").upper() == prefix and str(rule.get("project") or "").strip():
            name = str(rule["project"]).strip()[:80]
            row = con.execute("SELECT id FROM projects WHERE name=? COLLATE NOCASE ORDER BY archived, id",
                              (name,)).fetchone()
            if row:
                return row[0]
            pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM projects").fetchone()[0]
            color = store.TAG_COLORS[pos % len(store.TAG_COLORS)]
            return con.execute("INSERT INTO projects (name, color, position, created) VALUES (?,?,?,?)",
                               (name, color, pos, now())).lastrowid
    return None


def _doing_column(con):
    """Where taken issues land: the open column named "In progress..." (or the older "Devam..."), else the second open column, else the first."""
    cols = con.execute("SELECT * FROM board_columns WHERE is_done=0 ORDER BY position, id").fetchall()
    if not cols:
        return _first_column(con)
    for c in cols:
        if c["name"].strip().lower().startswith(("in progress", "devam")):
            return c
    return cols[1] if len(cols) > 1 else cols[0]


def take_issues(keys):
    """Issues > "Put on board": one card per issue in the "In progress" column (on top). An issue that already has a
    card gets no second one; an archived (or long done) card comes back to the board instead.
    Returns {"created": [ids], "existing": [ids], "restored": [ids]}."""
    out = {"created": [], "existing": [], "restored": []}
    seen = set()
    for raw in keys:
        key = _key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        with connect() as con:
            row = con.execute("SELECT id, column_id, archived, done_at FROM tasks WHERE issue_key=?", (key,)).fetchone()
            if row:
                old_done = row["done_at"] and row["done_at"] < _done_cutoff()
                if not row["archived"] and not old_done:
                    out["existing"].append(row["id"])
                    continue
                col = _doing_column(con)
                con.execute("UPDATE tasks SET archived=0, done_at=?, updated=? WHERE id=?",
                            (now() if col["is_done"] else None, now(), row["id"]))
                _place(con, row["id"], col["id"], 0)
                if row["column_id"] not in (None, col["id"]):
                    _compact(con, row["column_id"])
                out["restored"].append(row["id"])
                continue
            issue = con.execute("SELECT summary FROM issues WHERE key=?", (key,)).fetchone()
            title = issue[0] if issue and (issue[0] or "").strip() else key
            pid = guess_project(con, key)
            col = _doing_column(con)
        out["created"].append(create_task(title, project_id=pid, column_id=col["id"], position=0, issue_key=key))
    return out


def key_states(keys=None):
    """{issue key: {"id", "state"}} for issues that have a card; state = open | done | archived (Maddeler mark)."""
    cutoff = _done_cutoff()
    with connect() as con:
        out = {}
        for r in con.execute("SELECT t.id, t.issue_key, t.archived, t.done_at, c.is_done FROM tasks t "
                             "LEFT JOIN board_columns c ON c.id=t.column_id WHERE t.issue_key IS NOT NULL"):
            if keys is not None and r["issue_key"] not in keys:
                continue
            if r["archived"] or (r["done_at"] and r["done_at"] < cutoff):
                state = "archived"
            else:
                state = "done" if r["is_done"] else "open"
            out[r["issue_key"]] = {"id": r["id"], "state": state}
        return out


def create_task(title, project_id=None, column_id=None, position=None, issue_key=None, note="", checklist=None,
                estimate_min=None, tags=None, external_id=None, created=None, done_at=None, archived=False,
                due_date=None, due_time=None, priority=None, recur_rule=None):
    """New card; by default at the end of the first open column. position = index in the column (0 = top)."""
    title = _name(title, "Task title", TITLE_MAX)
    key = _key(issue_key)
    rule = recur.check(recur_rule)
    due, tm = _schedule(_due_date(due_date), _due_time(due_time), rule)
    prio = _priority(priority)
    stamp = now()
    with connect() as con:
        _check_key_free(con, key)
        if external_id and con.execute("SELECT 1 FROM tasks WHERE external_id=?", (str(external_id),)).fetchone():
            raise ValueError("This task has already been imported.")
        col = _column(con, int(column_id)) if column_id not in (None, "") else _first_column(con)
        pid = _project(con, project_id)
        if col["is_done"] and not done_at:
            done_at = stamp
        if not col["is_done"]:
            done_at = None
        tid = con.execute(
            "INSERT INTO tasks (title, project_id, column_id, position, issue_key, note, checklist, estimate_min, "
            "created, updated, done_at, archived, external_id, due_date, due_time, priority, recur) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (title, pid, col["id"], 1 << 30, key, str(note or "")[:NOTE_MAX], _checklist(checklist),
             _estimate(estimate_min), created or stamp, stamp, done_at, 1 if archived else 0,
             str(external_id) if external_id else None, due, tm, prio, rule)).lastrowid
        _set_tags(con, tid, tags)
        _snapshot(con, tid, key)
        _place(con, tid, col["id"], position)
        return tid


def _place(con, tid, cid, position, before_id=None, after_id=None):
    """Put the card into the column. before_id / after_id (a neighbour card the user dropped it next to) win over
    the index: the screen may hide cards (filters, old done cards), so its index is not the column's index."""
    ids = _compact(con, cid, exclude=tid)
    active = [i for i in ids if not con.execute("SELECT archived FROM tasks WHERE id=?", (i,)).fetchone()[0]]
    if before_id not in (None, "") and int(before_id) in active:
        pos = active.index(int(before_id))
    elif after_id not in (None, "") and int(after_id) in active:
        pos = active.index(int(after_id)) + 1
    else:
        pos = len(active) if position in (None, "") else max(0, min(int(position), len(active)))
    order = active[:pos] + [tid] + active[pos:] + [i for i in ids if i not in active]
    for p, i in enumerate(order):
        con.execute("UPDATE tasks SET position=?, column_id=? WHERE id=?", (p, cid, i))


TASK_FIELDS = ("title", "project_id", "issue_key", "note", "checklist", "estimate_min", "tags", "archived",
               "note_page_id", "due_date", "due_time", "priority", "recur")


def _page(con, pid):
    if pid in (None, ""):
        return None
    pid = int(pid)
    if not con.execute("SELECT 1 FROM pages WHERE id=?", (pid,)).fetchone():
        raise ValueError("Note page not found.")
    return pid


def update_task(tid, **fields):
    with connect() as con:
        if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
            raise ValueError("Task not found.")
        sets = {}
        if "title" in fields:
            sets["title"] = _name(fields["title"], "Task title", TITLE_MAX)
        if "project_id" in fields:
            sets["project_id"] = _project(con, fields["project_id"])
        if "issue_key" in fields:
            key = _key(fields["issue_key"])
            _check_key_free(con, key, tid)
            sets["issue_key"] = key
        if "note" in fields:
            sets["note"] = str(fields["note"] or "")[:NOTE_MAX]
        if "checklist" in fields:
            sets["checklist"] = _checklist(fields["checklist"])
        if "estimate_min" in fields:
            sets["estimate_min"] = _estimate(fields["estimate_min"])
        if "archived" in fields:
            sets["archived"] = 1 if fields["archived"] else 0
        if "note_page_id" in fields:
            sets["note_page_id"] = _page(con, fields["note_page_id"])
        if "priority" in fields:
            sets["priority"] = _priority(fields["priority"])
        if {"due_date", "due_time", "recur"} & set(fields):
            cur = con.execute("SELECT due_date, due_time, recur FROM tasks WHERE id=?", (tid,)).fetchone()
            rule = recur.check(fields["recur"]) if "recur" in fields else cur["recur"]
            due = _due_date(fields["due_date"]) if "due_date" in fields else cur["due_date"]
            tm = _due_time(fields["due_time"]) if "due_time" in fields else cur["due_time"]
            if "due_date" in fields and not due and "due_time" not in fields:
                tm = None  # clearing the day clears its time
            if "due_date" in fields and not due and "recur" not in fields:
                rule = None  # "No date" on a repeating card stops the repeat
            sets["due_date"], sets["due_time"] = _schedule(due, tm, rule)
            sets["recur"] = rule
        sets["updated"] = now()
        con.execute(f"UPDATE tasks SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), tid))
        if "tags" in fields:
            _set_tags(con, tid, fields["tags"])
        if "issue_key" in fields:
            _snapshot(con, tid, sets["issue_key"])
        if "archived" in fields:
            cid = con.execute("SELECT column_id FROM tasks WHERE id=?", (tid,)).fetchone()[0]
            _compact(con, cid)


def move_task(tid, column_id, position=None, before_id=None, after_id=None):
    """Column + place in one call. Entering a done column stamps done_at (and a completion record), leaving it
    clears both. A repeating card dropped on a done column is completed instead: it stays where it was and its
    due date moves on. Returns {"completion_id", "recurred": next due date or None} when a card was completed."""
    with connect() as con:
        row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not row:
            raise ValueError("Task not found.")
        col = _column(con, int(column_id))
        old = row["column_id"]
        was_done = bool(row["done_at"])
        if col["is_done"] and not was_done and row["recur"]:
            return _complete_repeating(con, row)
        done_at = row["done_at"] if col["is_done"] else None
        if col["is_done"] and not done_at:
            done_at = now()
        con.execute("UPDATE tasks SET done_at=?, updated=? WHERE id=?", (done_at, now(), tid))
        _place(con, tid, col["id"], position, before_id, after_id)
        if old != col["id"] and old is not None:
            _compact(con, old)
        if col["is_done"] and not was_done:
            cid = con.execute("INSERT INTO task_completions (task_id, title, done_at, due_date) VALUES (?,?,?,?)",
                              (tid, row["title"], done_at, row["due_date"])).lastrowid
            return {"completion_id": cid, "recurred": None}
        if was_done and not col["is_done"]:
            con.execute("DELETE FROM task_completions WHERE task_id=? AND done_at=? AND recurring=0",
                        (tid, row["done_at"]))
        return None


def _complete_repeating(con, row):
    """Tick a repeating card: record it, move the due date to the next one, untick its checklist."""
    stamp = now()
    nxt = recur.next_due(row["recur"], _date(row["due_date"]), _today()).isoformat()
    cid = con.execute("INSERT INTO task_completions (task_id, title, done_at, due_date, recurring, checklist) "
                      "VALUES (?,?,?,?,1,?)", (row["id"], row["title"], stamp, row["due_date"], row["checklist"])).lastrowid
    try:
        items = json.loads(row["checklist"] or "[]")
    except ValueError:
        items = []
    for it in items:
        it["done"] = False
    con.execute("UPDATE tasks SET due_date=?, checklist=?, updated=? WHERE id=?",
                (nxt, json.dumps(items, ensure_ascii=False), stamp, row["id"]))
    return {"completion_id": cid, "recurred": nxt}


def _date(value):
    return datetime.strptime(value, "%Y-%m-%d").date() if value else None


def complete_task(tid):
    """The tick in the lists / on the card: a repeating card moves on, any other goes to the top of Done."""
    with connect() as con:
        row = con.execute("SELECT t.*, c.is_done FROM tasks t LEFT JOIN board_columns c ON c.id=t.column_id "
                          "WHERE t.id=?", (tid,)).fetchone()
        if not row:
            raise ValueError("Task not found.")
        if row["recur"]:
            return _complete_repeating(con, row)
        if row["is_done"]:
            return None
        done = con.execute("SELECT id FROM board_columns WHERE is_done=1 ORDER BY position, id LIMIT 1").fetchone()
        if not done:
            raise ValueError("The board has no Done column (make a column the Done column from the column menu).")
    return move_task(tid, done[0], 0)


def skip_occurrence(tid):
    """Repeating card: move on to the next date without counting it as done."""
    with connect() as con:
        row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not row or not row["recur"]:
            raise ValueError("The task does not repeat.")
        nxt = recur.next_due(row["recur"], _date(row["due_date"]), _today()).isoformat()
        con.execute("UPDATE tasks SET due_date=?, updated=? WHERE id=?", (nxt, now(), tid))
        return nxt


def undo_completion(cid):
    """Undo a tick: a repeating card gets its due date and checklist back; any other card leaves Done.
    Returns the task id (None when the card no longer exists)."""
    with connect() as con:
        c = con.execute("SELECT * FROM task_completions WHERE id=?", (cid,)).fetchone()
        if not c:
            raise ValueError("Nothing to undo.")
        row = con.execute("SELECT t.*, c.is_done FROM tasks t LEFT JOIN board_columns c ON c.id=t.column_id "
                          "WHERE t.id=?", (c["task_id"],)).fetchone()
        if c["recurring"] or not row:
            con.execute("DELETE FROM task_completions WHERE id=?", (cid,))
            if row:
                con.execute("UPDATE tasks SET due_date=?, checklist=COALESCE(?, checklist), updated=? WHERE id=?",
                            (c["due_date"], c["checklist"], now(), row["id"]))
            return row["id"] if row else None
        open_col = None if not row["is_done"] else _first_column(con)
    if open_col is not None and not open_col["is_done"]:
        move_task(row["id"], open_col["id"], 0)
    else:
        with connect() as con:
            con.execute("DELETE FROM task_completions WHERE id=?", (cid,))
    return row["id"]


def completions(start, end):
    """Ticks between two days (inclusive): id, task_id, title, done_at, due_date, recurring."""
    lo, hi, a, b = _date_range(start, end)
    with connect() as con:
        rows = store._rows(con.execute(
            "SELECT id, task_id, title, done_at, due_date, recurring FROM task_completions "
            "WHERE done_at >= ? AND done_at < ? ORDER BY done_at DESC, id DESC", (lo, hi)))
    return {"from": a.strftime("%Y-%m-%d"), "to": b.strftime("%Y-%m-%d"), "rows": rows}


def _goal():
    from . import config
    return config.load().get("task_goal") or {}


def done_stats(goal=None):
    """Today's ticks and the streak: days in a row that reached the daily goal (days off neither count nor
    break it; today joins the streak once it reaches the goal, until then the streak runs up to yesterday)."""
    g = goal if goal is not None else _goal()
    target = int(g.get("daily") or 0)
    off = {int(x) for x in g.get("days_off") or []}
    today = _today()
    start = (today - timedelta(days=SUMMARY_MAX_DAYS)).strftime(TIME_FMT)
    with connect() as con:
        per_day = {r[0]: r[1] for r in con.execute(
            "SELECT substr(done_at,1,10), COUNT(*) FROM task_completions WHERE done_at >= ? GROUP BY 1", (start,))}
    count = per_day.get(today.isoformat(), 0)
    streak = 0
    if target:
        d = today if count >= target else today - timedelta(days=1)
        for _ in range(SUMMARY_MAX_DAYS):
            n = per_day.get(d.isoformat(), 0)
            if n >= target:
                streak += 1
            elif d.weekday() not in off:
                break
            d -= timedelta(days=1)
    return {"today": count, "goal": target, "streak": streak}


def delete_task(tid):
    """The card, its tags and its focus history go (the focus time is gone too). Its completion records stay
    (with the title) so earlier days keep their count."""
    with connect() as con:
        row = con.execute("SELECT column_id FROM tasks WHERE id=?", (tid,)).fetchone()
        con.execute("DELETE FROM task_tags WHERE task_id=?", (tid,))
        con.execute("DELETE FROM focus_sessions WHERE task_id=?", (tid,))
        con.execute("DELETE FROM tasks WHERE id=?", (tid,))
        if row:
            _compact(con, row[0])


def _decorate(con, tasks):
    if not tasks:
        return tasks
    ids = [t["id"] for t in tasks]
    marks = ",".join("?" * len(ids))
    tags, focus = {}, {}
    for r in con.execute(f"SELECT task_id, tag_id FROM task_tags WHERE task_id IN ({marks})", ids):
        tags.setdefault(r[0], []).append(r[1])
    for r in con.execute(f"SELECT task_id, COALESCE(SUM(actual_sec),0), COUNT(*) FROM focus_sessions "
                         f"WHERE kind='focus' AND ended IS NOT NULL AND task_id IN ({marks}) GROUP BY task_id", ids):
        focus[r[0]] = (r[1], r[2])
    for t in tasks:
        try:
            t["checklist"] = json.loads(t.get("checklist") or "[]")
        except ValueError:
            t["checklist"] = []
        t["tags"] = tags.get(t["id"], [])
        t["focus_sec"], t["focus_count"] = focus.get(t["id"], (0, 0))
    return tasks


def list_tasks(archived=False, ids=None):
    """Board cards (archived=False) or the archive (archived=True); ids: only these cards (refresh after an edit)."""
    with connect() as con:
        if ids is not None:
            ids = [int(i) for i in ids]
            if not ids:
                return []
            rows = con.execute(f"SELECT * FROM tasks WHERE id IN ({','.join('?' * len(ids))})", ids)
        elif archived:  # archived by hand, or done more than DONE_VISIBLE_DAYS ago (newest first)
            rows = con.execute("SELECT * FROM tasks WHERE archived=1 OR (done_at IS NOT NULL AND done_at < ?) "
                               "ORDER BY COALESCE(done_at, updated) DESC, id DESC", (_done_cutoff(),))
        else:
            rows = con.execute("SELECT * FROM tasks WHERE archived=0 AND (done_at IS NULL OR done_at >= ?) "
                               "ORDER BY column_id, position, id", (_done_cutoff(),))
        return _decorate(con, store._rows(rows))


def search_tasks(q, limit=8):
    """Ctrl+K: cards whose title or Jira key contains every word (case and Turkish letters ignored); open cards first."""
    from .notes import fold
    terms = [t for t in fold(q).split() if t]
    if not terms:
        return []
    with connect() as con:
        rows = con.execute("SELECT id, title, issue_key, done_at, archived FROM tasks ORDER BY archived, done_at IS NOT NULL, updated DESC").fetchall()
    out = []
    for r in rows:
        hay = fold((r[1] or "") + " " + (r[2] or ""))
        if all(t in hay for t in terms):
            out.append({"id": r[0], "title": r[1], "issue_key": r[2], "done": bool(r[3]), "archived": bool(r[4])})
            if len(out) >= limit:
                break
    return out


def get_task(tid):
    with connect() as con:
        row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not row:
            return None
        task = _decorate(con, [dict(row)])[0]
        task["sessions"] = store._rows(con.execute(
            "SELECT * FROM focus_sessions WHERE task_id=? ORDER BY started DESC, id DESC", (tid,)))
        task["note_page"] = None
        if task.get("note_page_id"):
            p = con.execute("SELECT p.id, p.title, p.updated, s.name AS section, n.name AS notebook FROM pages p "
                            "LEFT JOIN sections s ON s.id=p.section_id LEFT JOIN notebooks n ON n.id=s.notebook_id "
                            "WHERE p.id=?", (task["note_page_id"],)).fetchone()
            task["note_page"] = dict(p) if p else None
        return task


def create_note_page(tid):
    """A new Notlar page for the card (first section of the first notebook), linked to it. The Jira key goes into
    the page, so the page also shows up under the issue's "Mentioned in note pages"."""
    from . import notes
    t = get_task(tid)
    if not t:
        raise ValueError("Task not found.")
    notes.ensure_default()
    with connect() as con:
        sec = con.execute("SELECT s.id FROM sections s JOIN notebooks n ON n.id=s.notebook_id "
                          "ORDER BY n.id, s.id LIMIT 1").fetchone()
    pid = notes.create_page(sec[0], t["title"])
    if t["issue_key"]:
        notes.save_page(pid, t["title"], f"<p>{t['issue_key']}</p><p><br></p>")
    update_task(tid, note_page_id=pid)
    return pid


def task_for_key(key):
    with connect() as con:
        row = con.execute("SELECT id FROM tasks WHERE issue_key=?", (key,)).fetchone()
        return row[0] if row else None


def board():
    """Everything the Tasks screen needs in one call (archived cards are fetched separately)."""
    return {"projects": list_projects(), "columns": list_columns(), "tasks": list_tasks()}


def open_count():
    with connect() as con:
        return con.execute("SELECT COUNT(*) FROM tasks t JOIN board_columns c ON c.id=t.column_id "
                           "WHERE t.archived=0 AND c.is_done=0").fetchone()[0]


# ---------------------------------------------------------------- focus sessions (pomodoro)

def _parse(stamp):
    return datetime.strptime(stamp, TIME_FMT)


def _elapsed(row, at):
    """Seconds of real work: from start to `at`, minus pauses (an open pause counts up to `at`)."""
    paused = row["paused_sec"] or 0
    if row["paused_at"]:
        paused += max(0, int((_parse(at) - _parse(row["paused_at"])).total_seconds()))
    return max(0, int((_parse(at) - _parse(row["started"])).total_seconds()) - paused)


def _running(con):
    return con.execute("SELECT * FROM focus_sessions WHERE ended IS NULL ORDER BY id DESC LIMIT 1").fetchone()


def _session_view(con, row, at=None):
    if not row:
        return None
    s = dict(row)
    if s["ended"] is None:
        s["elapsed_sec"] = _elapsed(row, at or now())
        s["state"] = "paused" if s["paused_at"] else "running"
    else:
        s["elapsed_sec"] = s["actual_sec"]
        s["state"] = "ended"
    s["remaining_sec"] = max(0, (s["planned_min"] or 0) * 60 - s["elapsed_sec"])
    if s["task_id"]:
        t = con.execute("SELECT title, issue_key FROM tasks WHERE id=?", (s["task_id"],)).fetchone()
        s["task_title"], s["issue_key"] = (t["title"], t["issue_key"]) if t else ("", None)
    return s


def _close(con, row, completed, at):
    con.execute("UPDATE focus_sessions SET ended=?, actual_sec=?, completed=?, paused_sec=paused_sec + ?, "
                "paused_at=NULL WHERE id=?",
                (at, _elapsed(row, at), 1 if completed else 0,
                 max(0, int((_parse(at) - _parse(row["paused_at"])).total_seconds())) if row["paused_at"] else 0,
                 row["id"]))


def current_session():
    with connect() as con:
        return _session_view(con, _running(con))


def start_session(task_id=None, kind="focus", planned_min=25):
    """Only one session runs at a time: a running one is closed first as not completed (partial)."""
    if kind not in FOCUS_KINDS:
        raise ValueError("Invalid session type.")
    try:
        planned_min = int(planned_min)
    except (TypeError, ValueError):
        raise ValueError("The duration must be a whole number of minutes.")
    if not 1 <= planned_min <= 180:
        raise ValueError("The duration must be between 1 and 180 minutes.")
    at = now()
    with connect() as con:
        if task_id not in (None, ""):
            task_id = int(task_id)
            if not con.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("Task not found.")
        else:
            task_id = None
        prev = _running(con)
        if prev:
            _close(con, prev, False, at)
        sid = con.execute("INSERT INTO focus_sessions (task_id, kind, started, planned_min) VALUES (?,?,?,?)",
                          (task_id, kind, at, planned_min)).lastrowid
        return _session_view(con, con.execute("SELECT * FROM focus_sessions WHERE id=?", (sid,)).fetchone(), at)


def pause_session():
    at = now()
    with connect() as con:
        row = _running(con)
        if not row:
            raise ValueError("No timer is running.")
        if not row["paused_at"]:
            con.execute("UPDATE focus_sessions SET paused_at=? WHERE id=?", (at, row["id"]))
        return _session_view(con, con.execute("SELECT * FROM focus_sessions WHERE id=?", (row["id"],)).fetchone(), at)


def resume_session():
    at = now()
    with connect() as con:
        row = _running(con)
        if not row:
            raise ValueError("No timer is running.")
        if row["paused_at"]:
            gap = max(0, int((_parse(at) - _parse(row["paused_at"])).total_seconds()))
            con.execute("UPDATE focus_sessions SET paused_at=NULL, paused_sec=paused_sec + ? WHERE id=?", (gap, row["id"]))
        return _session_view(con, con.execute("SELECT * FROM focus_sessions WHERE id=?", (row["id"],)).fetchone(), at)


TIME_UP_SLACK = 5  # seconds: the screen's clock may reach 00:00 a moment before the server's


def finish_session(completed=None, auto=False):
    """Ends the running session. completed=None: completed when the planned time was reached.
    auto=True is the counter reaching 00:00: the session ends only if its time is really up (otherwise it is
    returned still running so the screen can resync), it counts as completed and never longer than planned."""
    at = now()
    with connect() as con:
        row = _running(con)
        if not row:
            return None
        planned = (row["planned_min"] or 0) * 60
        if auto:
            if _elapsed(row, at) < planned - TIME_UP_SLACK:
                return _session_view(con, row, at)
            completed = True
        elif completed is None:
            completed = _elapsed(row, at) >= planned
        _close(con, row, completed, at)
        if auto:
            con.execute("UPDATE focus_sessions SET actual_sec=MIN(actual_sec, ?) WHERE id=?", (planned, row["id"]))
        return _session_view(con, con.execute("SELECT * FROM focus_sessions WHERE id=?", (row["id"],)).fetchone())


SWITCH_MOVE_SEC = 120  # switching within the first 2 minutes moves the whole session (a wrong start)


def switch_session(task_id):
    """The running focus goes on with another task. Time so far stays with the old task (partial); the remaining
    time continues as a new session on the new task (paused stays paused). In the first 2 minutes the session
    simply moves to the new task. task_id None = focus without a task."""
    at = now()
    with connect() as con:
        row = _running(con)
        if not row or row["kind"] != "focus":
            raise ValueError("No focus is running.")
        if task_id not in (None, ""):
            task_id = int(task_id)
            if not con.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("Task not found.")
        else:
            task_id = None
        elapsed = _elapsed(row, at)
        if elapsed < SWITCH_MOVE_SEC:
            con.execute("UPDATE focus_sessions SET task_id=? WHERE id=?", (task_id, row["id"]))
            sid = row["id"]
        else:
            remaining = max(60, (row["planned_min"] or 0) * 60 - elapsed)
            _close(con, row, False, at)
            sid = con.execute("INSERT INTO focus_sessions (task_id, kind, started, planned_min, paused_at) "
                              "VALUES (?,?,?,?,?)", (task_id, "focus", at, -(-remaining // 60),
                                                     at if row["paused_at"] else None)).lastrowid
        return _session_view(con, con.execute("SELECT * FROM focus_sessions WHERE id=?", (sid,)).fetchone(), at)


def _day_start():
    return now()[:10] + " 00:00:00"


def today_summary():
    """Today's focus for the counter: completed pomodoros (manual entries too) and focus seconds."""
    with connect() as con:
        r = con.execute("SELECT COALESCE(SUM(completed),0), COALESCE(SUM(actual_sec),0) FROM focus_sessions "
                        "WHERE kind='focus' AND ended IS NOT NULL AND started >= ?", (_day_start(),)).fetchone()
        return {"count": r[0], "focus_sec": r[1]}


SUMMARY_MAX_DAYS = 400


def _date_range(start, end):
    """Inclusive day range (YYYY-MM-DD) -> session start bounds [lo, hi) and the two dates."""
    try:
        a = datetime.strptime(str(start or "").strip()[:10], "%Y-%m-%d")
        b = datetime.strptime(str(end or "").strip()[:10], "%Y-%m-%d")
    except ValueError:
        raise ValueError("The date must be in YYYY-MM-DD format.")
    if b < a:
        a, b = b, a
    if (b - a).days >= SUMMARY_MAX_DAYS:
        raise ValueError(f"The date range can be at most {SUMMARY_MAX_DAYS} days.")
    return a.strftime(TIME_FMT), (b + timedelta(days=1)).strftime(TIME_FMT), a, b


def focus_summary(start, end):
    """Finished focus per day and task between two dates (inclusive; a session counts on the day it started).
    rows: day, task_id (None = focus without a task), sec, count (completed pomodoros), sessions.
    tasks: the cards in rows (title, key, project, tags). The screen adds up days / projects / tasks itself,
    so the board's filters apply to the summary too."""
    lo, hi, a, b = _date_range(start, end)
    with connect() as con:
        rows = store._rows(con.execute(
            "SELECT substr(started,1,10) AS day, task_id, COALESCE(SUM(actual_sec),0) AS sec, "
            "COALESCE(SUM(completed),0) AS count, COUNT(*) AS sessions FROM focus_sessions "
            "WHERE kind='focus' AND ended IS NOT NULL AND started >= ? AND started < ? "
            "GROUP BY day, task_id ORDER BY day, task_id", (lo, hi)))
        ids = sorted({r["task_id"] for r in rows if r["task_id"]})
        cards = {}
        if ids:
            marks = ",".join("?" * len(ids))
            for r in con.execute(f"SELECT id, title, issue_key, project_id, archived, done_at, jira_summary, jira_status, jira_cat "
                                 f"FROM tasks "
                                 f"WHERE id IN ({marks})", ids):
                cards[r["id"]] = dict(r, tags=[])
            for r in con.execute(f"SELECT task_id, tag_id FROM task_tags WHERE task_id IN ({marks})", ids):
                cards[r[0]]["tags"].append(r[1])
        done = store._rows(con.execute(
            "SELECT substr(done_at,1,10) AS day, task_id, MAX(title) AS title, COUNT(*) AS count FROM task_completions "
            "WHERE done_at >= ? AND done_at < ? GROUP BY day, task_id ORDER BY day, task_id", (lo, hi)))
        more = sorted({r["task_id"] for r in done if r["task_id"] and r["task_id"] not in cards})
        if more:
            marks = ",".join("?" * len(more))
            for r in con.execute(f"SELECT id, title, issue_key, project_id, archived, done_at, jira_summary, jira_status, "
                                 f"jira_cat FROM tasks WHERE id IN ({marks})", more):
                cards[r["id"]] = dict(r, tags=[])
            for r in con.execute(f"SELECT task_id, tag_id FROM task_tags WHERE task_id IN ({marks})", more):
                cards[r[0]]["tags"].append(r[1])
    return {"from": a.strftime("%Y-%m-%d"), "to": b.strftime("%Y-%m-%d"), "rows": rows, "done": done,
            "tasks": list(cards.values())}


def focus_for_key(con, key):
    """Focus spent on the issue's card (Maddeler detail panel); None when there is none."""
    r = con.execute("SELECT COALESCE(SUM(f.actual_sec),0), COALESCE(SUM(f.completed),0), COUNT(*), "
                    "COUNT(DISTINCT substr(f.started,1,10)), MIN(f.started), MAX(f.started) "
                    "FROM focus_sessions f JOIN tasks t ON t.id=f.task_id "
                    "WHERE t.issue_key=? AND f.kind='focus' AND f.ended IS NOT NULL", (key,)).fetchone()
    if not r[2]:
        return None
    return {"sec": r[0], "count": r[1], "sessions": r[2], "days": r[3], "first": r[4], "last": r[5]}


def next_break(long_every):
    """Which break follows a focus: long after every `long_every` completed counter focuses today (since the last
    long break). Returns the break kind and how many focuses of the current round are done."""
    day = _day_start()
    with connect() as con:
        last_long = con.execute("SELECT MAX(started) FROM focus_sessions WHERE kind='long_break' AND started >= ?",
                                (day,)).fetchone()[0] or day
        n = con.execute("SELECT COUNT(*) FROM focus_sessions WHERE kind='focus' AND completed=1 AND source IS NULL "
                        "AND started >= ? AND started > ?", (day, last_long)).fetchone()[0]
    return {"kind": "long_break" if n >= long_every else "short_break", "done": n, "every": long_every}


MANUAL_MAX_MIN = 600


def _manual_times(started, minutes):
    try:
        start = datetime.strptime(str(started).strip()[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError("The start must be a date and time (e.g. 2026-11-29 09:30).")
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        raise ValueError("The duration must be a whole number of minutes.")
    if not 1 <= minutes <= MANUAL_MAX_MIN:
        raise ValueError(f"The duration must be between 1 and {MANUAL_MAX_MIN} minutes.")
    end = start + timedelta(minutes=minutes)
    if end > _parse(now()) + timedelta(minutes=1):
        raise ValueError("A focus record cannot be in the future.")
    return start.strftime(TIME_FMT), end.strftime(TIME_FMT), minutes


def add_session(task_id, started, minutes):
    """A forgotten counter: a finished focus added by hand (counts as a completed pomodoro)."""
    start, end, minutes = _manual_times(started, minutes)
    with connect() as con:
        if not con.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
            raise ValueError("Task not found.")
        sid = con.execute("INSERT INTO focus_sessions (task_id, kind, started, ended, planned_min, actual_sec, "
                          "completed, source) VALUES (?,?,?,?,?,?,1,'manual')",
                          (task_id, "focus", start, end, minutes, minutes * 60)).lastrowid
        return dict(con.execute("SELECT * FROM focus_sessions WHERE id=?", (sid,)).fetchone())


def update_session(sid, started=None, minutes=None):
    """Corrects a finished session's start and / or length (the running one is changed with the counter)."""
    with connect() as con:
        row = con.execute("SELECT * FROM focus_sessions WHERE id=?", (sid,)).fetchone()
        if not row:
            raise ValueError("Focus record not found.")
        if row["ended"] is None:
            raise ValueError("A running timer cannot be edited; finish it first.")
        start, end, minutes = _manual_times(started or row["started"][:16],
                                            minutes if minutes not in (None, "") else max(1, round(row["actual_sec"] / 60)))
        con.execute("UPDATE focus_sessions SET started=?, ended=?, actual_sec=?, paused_sec=0, source='manual' "
                    "WHERE id=?", (start, end, minutes * 60, sid))
        return dict(con.execute("SELECT * FROM focus_sessions WHERE id=?", (sid,)).fetchone())


def close_abandoned():
    """At start-up: a session left open by a closed app is saved as partial with the time up to its last pause
    (or up to now when it was running). Returns the closed session or None."""
    with connect() as con:
        row = _running(con)
        if not row:
            return None
        at = row["paused_at"] or now()
        _close(con, row, False, at)
        # the app may have been closed long ago: never count more than the planned time
        con.execute("UPDATE focus_sessions SET actual_sec=MIN(actual_sec, planned_min * 60) WHERE id=?", (row["id"],))
        return dict(con.execute("SELECT * FROM focus_sessions WHERE id=?", (row["id"],)).fetchone())


def delete_session(sid):
    with connect() as con:
        if con.execute("SELECT 1 FROM focus_sessions WHERE id=? AND ended IS NULL", (sid,)).fetchone():
            raise ValueError("A running timer cannot be deleted; finish it first.")
        con.execute("DELETE FROM focus_sessions WHERE id=?", (sid,))


def stats():
    with connect() as con:
        q = lambda sql: con.execute(sql).fetchone()[0] or 0  # noqa: E731
        return {"projects": q("SELECT COUNT(*) FROM projects"), "tasks": q("SELECT COUNT(*) FROM tasks"),
                "sessions": q("SELECT COUNT(*) FROM focus_sessions")}

