"""Local items: bugs and tasks the analyst records in Radar itself (keys LOCAL-1, LOCAL-2 ...).

They live in the issues table with local=1, so every analyst feature (tags, packages, effort, test cases, notes,
the Tasks board) works on them unchanged. Jira sync never overwrites or deletes them, and nothing about them is
ever sent to Jira. A local item may point at related Jira issues ("linked Jira issues"); that is only a reference.
"""
import json
import re
from datetime import datetime

from . import store
from .store import connect

PREFIX = "LOCAL"
KEY_RE = re.compile(r"^LOCAL-\d+$")
JIRA_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")

TYPES = ("Bug", "Task")
# status -> Jira-like status category (the list's To do / In progress / Done chips use the category)
STATUSES = {"Open": "new", "In Dev": "indeterminate", "In Test": "indeterminate", "Closed": "done", "Rejected": "done"}
PRIORITIES = ("Highest", "High", "Medium", "Low")
SYSTEMS = ("Web", "Mobile", "Backend", "Database", "Integration", "Other")  # suggestions; any short text is accepted
SUMMARY_MAX = 500
SYSTEM_MAX = 40
LINKS_MAX = 20

LOCAL_COLS = ("local", "system", "env", "links")


def init(con):
    """Columns and the number counter (added in 0.24.0; older databases get them on first open)."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(issues)")}
    if "local" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN local INTEGER DEFAULT 0")
    if "system" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN system TEXT DEFAULT ''")
    if "env" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN env TEXT DEFAULT ''")
    if "links" not in cols:
        con.execute("ALTER TABLE issues ADD COLUMN links TEXT DEFAULT '[]'")
    con.execute("CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER)")


def options():
    """Choices for the UI (sent with /api/state)."""
    return {"types": list(TYPES), "statuses": list(STATUSES), "priorities": list(PRIORITIES),
            "systems": list(SYSTEMS), "envs": list(store.ENVS)}


def is_local(key):
    return bool(KEY_RE.match(str(key or "").upper()))


def _stamp():
    # same shape as Jira's dates (YYYY-MM-DDTHH:MM:SS), so sorting by created / updated mixes both correctly
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _links(value, own_key=None):
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r"[\s,;]+", value)
    if not isinstance(value, list):
        raise ValueError("Linked Jira issues must be a list of keys.")
    out = []
    for v in value:
        k = str(v or "").strip().upper()
        if not k:
            continue
        if not JIRA_KEY_RE.match(k):
            raise ValueError(f"Invalid Jira key: {k}")
        if k == own_key:
            raise ValueError("An item cannot be linked to itself.")
        if k not in out:
            out.append(k)
    if len(out) > LINKS_MAX:
        raise ValueError(f"At most {LINKS_MAX} linked issues.")
    return out


def _clean(fields, own_key=None, creating=False):
    """Validated column values from the UI (only known fields)."""
    row = {}
    if "summary" in fields or creating:
        s = str(fields.get("summary") or "").strip()
        if not s:
            raise ValueError("The summary cannot be empty.")
        row["summary"] = s[:SUMMARY_MAX]
    if "type" in fields or creating:
        t = fields.get("type") or TYPES[0]
        if t not in TYPES:
            raise ValueError("Invalid type.")
        row["type"] = t
    if "status" in fields or creating:
        st = fields.get("status") or "Open"
        if st not in STATUSES:
            raise ValueError("Invalid status.")
        row["status"] = st
        row["status_cat"] = STATUSES[st]
        row["resolution"] = st if STATUSES[st] == "done" else None
    if "priority" in fields or creating:
        p = fields.get("priority") or "Medium"
        if p not in PRIORITIES:
            raise ValueError("Invalid priority.")
        row["priority"] = p
    if "system" in fields:
        row["system"] = str(fields.get("system") or "").strip()[:SYSTEM_MAX]
    if "env" in fields:
        e = fields.get("env") or ""
        if e and e not in store.ENVS:
            raise ValueError("Invalid environment.")
        row["env"] = e
    if "description" in fields:
        row["description"] = store._cut(str(fields.get("description") or ""), store.DESC_MAX)
    if "links" in fields:
        row["links"] = json.dumps(_links(fields.get("links"), own_key))
    return row


def _next_key(con):
    con.execute("INSERT INTO counters (name, value) VALUES ('local', 1) "
                "ON CONFLICT(name) DO UPDATE SET value = value + 1")
    n = con.execute("SELECT value FROM counters WHERE name='local'").fetchone()[0]
    # never reuse a number that is still in use (e.g. counter lost with an old backup)
    top = 0
    for (k,) in con.execute("SELECT key FROM issues WHERE local=1"):
        try:
            top = max(top, int(k.split("-")[1]))
        except (IndexError, ValueError):
            pass
    if n <= top:
        n = top + 1
        con.execute("UPDATE counters SET value=? WHERE name='local'", (n,))
    return f"{PREFIX}-{n}"


def create(fields):
    """New local item; returns its key."""
    row = _clean(fields or {}, creating=True)
    row.setdefault("system", str((fields or {}).get("system") or "").strip()[:SYSTEM_MAX])
    row.setdefault("env", "")
    row.setdefault("description", "")
    row.setdefault("links", "[]")
    stamp = _stamp()
    with connect() as con:
        key = _next_key(con)
        row["links"] = json.dumps(_links(json.loads(row["links"]), key))
        row.update(key=key, project=PREFIX, local=1, created=stamp, updated=stamp, synced_at=None,
                   reporter="", assignee="", sprints="[]", jira_labels="[]", fix_versions="[]", subtasks="[]")
        cols = ", ".join(row)
        con.execute(f"INSERT INTO issues ({cols}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
    return key


def update(key, fields):
    key = str(key or "").upper()
    with connect() as con:
        if not con.execute("SELECT 1 FROM issues WHERE key=? AND local=1", (key,)).fetchone():
            raise ValueError("Local item not found.")
        row = _clean(fields or {}, own_key=key)
        if not row:
            return
        row["updated"] = _stamp()
        con.execute(f"UPDATE issues SET {', '.join(c + '=?' for c in row)} WHERE key=?", (*row.values(), key))
        if "summary" in row or "status" in row:
            from . import tasks  # a card on the Tasks board shows the item's summary / status like a Jira issue's
            it = con.execute("SELECT key, summary, status, status_cat FROM issues WHERE key=?", (key,)).fetchone()
            tasks.follow_issues(con, [dict(it)])


def delete(key):
    """Delete a local item and the analyst data on it (tags, packages, effort, test cases, notes).
    A card on the Tasks board stays, as a task of its own (no longer linked)."""
    key = str(key or "").upper()
    with connect() as con:
        if not con.execute("SELECT 1 FROM issues WHERE key=? AND local=1", (key,)).fetchone():
            raise ValueError("Local item not found.")
        for table in ("issue_tags", "package_items", "effort", "tests", "notes", "issue_sources"):
            con.execute(f"DELETE FROM {table} WHERE issue_key=?", (key,))
        con.execute("UPDATE tasks SET issue_key=NULL WHERE issue_key=?", (key,))
        con.execute("DELETE FROM issues WHERE key=? AND local=1", (key,))


def local_keys(con):
    return {r[0] for r in con.execute("SELECT key FROM issues WHERE local=1")}
