"""Follow-ups: things the analyst is waiting on from someone (a developer, a tester, the business), each one
optionally linked to one or more Jira issues. Not a board: an item is open, asked (waiting), done or dropped.

The analyst's own data (Jira sync never touches it, nothing goes to Jira).
  status   open    written down, not asked yet
           waiting asked (sent_at); nudged_at = asked again
           done    finished (done_at); dropped = no longer needed
  keys     JSON list of issue keys (Jira or LOCAL-n); several follow-ups may point at the same issue
  priority high | medium | low | '' (not set);  system: free text (DEMO, Backend, Web, Mobile, CRM ...)
  decision the analyst's own decision / meeting outcome (kept out of the message sent to others)
"""
import json
import re
from datetime import date

from .store import connect, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, detail TEXT DEFAULT '',
    person TEXT DEFAULT '',            -- who it is waiting on
    kind TEXT DEFAULT 'feedback',      -- feedback | bug | question | decision
    status TEXT DEFAULT 'open',        -- open | waiting | done | dropped
    keys TEXT DEFAULT '[]',            -- linked issues
    source TEXT DEFAULT '',            -- where it came from (a document, a meeting)
    due_date TEXT DEFAULT '',          -- optional "needed by" (YYYY-MM-DD)
    sent_at TEXT, nudged_at TEXT, done_at TEXT,
    position INTEGER DEFAULT 0, created TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_followups_status ON followups(status);
"""
NEW_COLUMNS = (("priority", "TEXT DEFAULT ''"), ("system", "TEXT DEFAULT ''"), ("decision", "TEXT DEFAULT ''"))  # 0.56.0

KINDS = ("feedback", "bug", "question", "decision")
PRIORITIES = ("high", "medium", "low")
STATUSES = ("open", "waiting", "done", "dropped")
ACTIVE = ("open", "waiting")
ACTIONS = ("asked", "nudge", "done", "drop", "reopen")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
TITLE_MAX = 300
DETAIL_MAX = 20000
PERSON_MAX = 80
DONE_KEEP_DAYS = 60  # finished follow-ups are listed this long (they are kept in the database)


def init(con):
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(followups)")}
    for name, decl in NEW_COLUMNS:
        if name not in cols:
            con.execute(f"ALTER TABLE followups ADD COLUMN {name} {decl}")


def _title(value):
    t = " ".join(str(value or "").split())
    if not t:
        raise ValueError("A follow-up needs a title.")
    if len(t) > TITLE_MAX:
        raise ValueError(f"Title is too long (at most {TITLE_MAX} characters).")
    return t


def _keys(value):
    if value in (None, ""):
        return []
    if isinstance(value, str):
        value = re.split(r"[\s,;]+", value)
    out = []
    for k in value:
        k = str(k or "").strip().upper()
        if not k:
            continue
        if not KEY_RE.match(k):
            raise ValueError(f"Invalid issue key: {k}")
        if k not in out:
            out.append(k)
    return out[:20]


def _due(value):
    s = str(value or "").strip()[:10]
    if not s:
        return ""
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise ValueError("Give the date as YYYY-MM-DD.") from None


def _clean(fields):
    out = {}
    if "title" in fields:
        out["title"] = _title(fields["title"])
    if "detail" in fields:
        d = str(fields["detail"] or "").replace("\r\n", "\n").strip("\n")
        if len(d) > DETAIL_MAX:
            raise ValueError(f"Detail is too long (at most {DETAIL_MAX} characters).")
        out["detail"] = d
    if "person" in fields:
        out["person"] = " ".join(str(fields["person"] or "").split())[:PERSON_MAX]
    if "kind" in fields:
        k = str(fields["kind"] or "feedback").lower()
        if k not in KINDS:
            raise ValueError("Kind must be one of: " + ", ".join(KINDS) + ".")
        out["kind"] = k
    if "status" in fields:
        s = str(fields["status"] or "open").lower()
        if s not in STATUSES:
            raise ValueError("Status must be one of: " + ", ".join(STATUSES) + ".")
        out["status"] = s
    if "keys" in fields:
        out["keys"] = json.dumps(_keys(fields["keys"]))
    if "source" in fields:
        out["source"] = " ".join(str(fields["source"] or "").split())[:200]
    if "due_date" in fields:
        out["due_date"] = _due(fields["due_date"])
    if "priority" in fields:
        p = str(fields["priority"] or "").lower()
        if p and p not in PRIORITIES:
            raise ValueError("Priority must be one of: " + ", ".join(PRIORITIES) + " (or empty).")
        out["priority"] = p
    if "system" in fields:
        out["system"] = " ".join(str(fields["system"] or "").split())[:60]
    if "decision" in fields:
        d = str(fields["decision"] or "").replace("\r\n", "\n").strip()
        if len(d) > DETAIL_MAX:
            raise ValueError(f"Decision is too long (at most {DETAIL_MAX} characters).")
        out["decision"] = d
    return out


def _view(con, r, issues=None):
    f = dict(r)
    f["keys"] = json.loads(f.get("keys") or "[]")
    if issues is None:
        issues = _issue_info(con, f["keys"])
    f["issues"] = [issues.get(k, {"key": k}) for k in f["keys"]]
    return f


def _issue_info(con, keys):
    keys = list(dict.fromkeys(keys))
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    rows = con.execute(f"SELECT key, summary, status, status_cat FROM issues WHERE key IN ({marks})", keys)
    return {r[0]: {"key": r[0], "summary": r[1] or "", "status": r[2] or "", "status_cat": r[3] or ""} for r in rows}


def _stamp_status(f, old_status, new_status, at):
    """Dates that follow a status change (asked / done)."""
    if new_status == old_status:
        return
    if new_status == "waiting" and not f.get("sent_at"):
        f["sent_at"] = at
    if new_status in ("done", "dropped"):
        f["done_at"] = at
    elif old_status in ("done", "dropped"):
        f["done_at"] = None


# ---------------------------------------------------------------- reading

def list_followups(status="active", key=None, person=None, include_old=False):
    """status: active (open + waiting) | open | waiting | done (done + dropped) | all."""
    where, args = [], []
    if status == "active":
        where.append("status IN ('open','waiting')")
    elif status == "done":
        where.append("status IN ('done','dropped')")
    elif status in STATUSES:
        where.append("status=?")
        args.append(status)
    elif status not in ("all", None, ""):
        raise ValueError("Unknown status filter.")
    if status in ("done", "all") and not include_old:
        where.append("(status IN ('open','waiting') OR done_at >= date('now','localtime',?))")
        args.append(f"-{DONE_KEEP_DAYS} days")
    if person:
        where.append("lower(person)=lower(?)")
        args.append(str(person).strip())
    if key:
        where.append("EXISTS (SELECT 1 FROM json_each(followups.keys) WHERE value=?)")
        args.append(str(key).strip().upper())
    sql = "SELECT * FROM followups" + (" WHERE " + " AND ".join(where) if where else "")
    sql += (" ORDER BY CASE status WHEN 'waiting' THEN 0 WHEN 'open' THEN 1 ELSE 2 END,"
            " CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 3 ELSE 2 END, position, id")
    with connect() as con:
        rows = con.execute(sql, args).fetchall()
        allkeys = [k for r in rows for k in json.loads(r["keys"] or "[]")]
        info = _issue_info(con, allkeys)
        return [_view(con, r, info) for r in rows]


def get(fid):
    with connect() as con:
        r = con.execute("SELECT * FROM followups WHERE id=?", (int(fid),)).fetchone()
        return _view(con, r) if r else None


def for_key(key):
    """Active follow-ups of one issue, for the issue / task panels."""
    return list_followups("active", key=key)


def counts():
    with connect() as con:
        r = con.execute("SELECT SUM(status='open'), SUM(status='waiting') FROM followups").fetchone()
    return {"open": r[0] or 0, "waiting": r[1] or 0, "active": (r[0] or 0) + (r[1] or 0)}


def systems():
    """Systems used so far (for the picker), most used first."""
    with connect() as con:
        return [r[0] for r in con.execute("SELECT system FROM followups WHERE system!='' GROUP BY lower(system) "
                                          "ORDER BY COUNT(*) DESC, system")]


def groups():
    """Group (source) names in use, the ones with active items first, for the group picker."""
    with connect() as con:
        return [r[0] for r in con.execute("SELECT source FROM followups WHERE source!='' GROUP BY source "
                                          "ORDER BY SUM(status IN ('open','waiting')) DESC, MAX(id) DESC")]


def people():
    """Everyone a follow-up was ever addressed to (most used first), for the person picker."""
    with connect() as con:
        return [r[0] for r in con.execute("SELECT person FROM followups WHERE person!='' GROUP BY lower(person) "
                                          "ORDER BY SUM(status IN ('open','waiting')) DESC, COUNT(*) DESC, person")]


def open_ids_by_key():
    """{issue key: [ids of its active follow-ups]}, for the package page (ids, so one follow-up linked to two
    issues of a package is counted once)."""
    out = {}
    with connect() as con:
        for k, fid in con.execute("SELECT j.value, f.id FROM followups f, json_each(f.keys) j "
                                  "WHERE f.status IN ('open','waiting') ORDER BY f.id"):
            out.setdefault(k, []).append(fid)
    return out


# ---------------------------------------------------------------- writing

def create(fields):
    f = _clean(fields)
    if "title" not in f:
        raise ValueError("A follow-up needs a title.")
    f.setdefault("status", "open")
    f.setdefault("kind", "feedback")
    at = now()
    _stamp_status(f, "open", f["status"], at)
    if fields.get("sent_at") and f["status"] != "open":
        f["sent_at"] = str(fields["sent_at"])[:19]
    with connect() as con:
        f["position"] = (con.execute("SELECT COALESCE(MAX(position), 0) FROM followups").fetchone()[0] or 0) + 1
        f["created"] = f["updated"] = at
        cols = ", ".join(f)
        cur = con.execute(f"INSERT INTO followups ({cols}) VALUES ({','.join('?' * len(f))})", list(f.values()))
        fid = cur.lastrowid
    return get(fid)


def update(fid, fields):
    f = _clean(fields)
    with connect() as con:
        r = con.execute("SELECT status, sent_at FROM followups WHERE id=?", (int(fid),)).fetchone()
        if not r:
            raise ValueError("Follow-up not found.")
        if not f:
            return get(fid)
        at = now()
        if "status" in f:
            cur = {"sent_at": r["sent_at"]}
            _stamp_status(cur, r["status"], f["status"], at)
            f.update(cur)
        f["updated"] = at
        con.execute(f"UPDATE followups SET {', '.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), int(fid)])
    return get(fid)


def act(fid, action):
    """asked: waiting from now | nudge: asked again | done | drop | reopen (back to open or waiting)."""
    if action not in ACTIONS:
        raise ValueError("Unknown action.")
    with connect() as con:
        r = con.execute("SELECT status, sent_at FROM followups WHERE id=?", (int(fid),)).fetchone()
        if not r:
            raise ValueError("Follow-up not found.")
        at = now()
        if action == "asked":
            con.execute("UPDATE followups SET status='waiting', sent_at=?, nudged_at=NULL, done_at=NULL, updated=? WHERE id=?",
                        (at, at, int(fid)))
        elif action == "nudge":
            con.execute("UPDATE followups SET status='waiting', sent_at=COALESCE(sent_at, ?), nudged_at=?, done_at=NULL, "
                        "updated=? WHERE id=?", (at, at, at, int(fid)))
        elif action in ("done", "drop"):
            con.execute("UPDATE followups SET status=?, done_at=?, updated=? WHERE id=?",
                        ("done" if action == "done" else "dropped", at, at, int(fid)))
        else:
            con.execute("UPDATE followups SET status=?, done_at=NULL, updated=? WHERE id=?",
                        ("waiting" if r["sent_at"] else "open", at, int(fid)))
    return get(fid)


def rename_group(old, new):
    """Renames a group: every follow-up whose source is `old` gets `new` (empty = no group). Returns how many."""
    old = " ".join(str(old or "").split())
    new = " ".join(str(new or "").split())[:200]
    if not old:
        raise ValueError("Which group?")
    with connect() as con:
        return con.execute("UPDATE followups SET source=?, updated=? WHERE source=?", (new, now(), old)).rowcount


def delete(fid):
    with connect() as con:
        con.execute("DELETE FROM followups WHERE id=?", (int(fid),))


def reorder(ids):
    with connect() as con:
        for n, fid in enumerate(ids):
            con.execute("UPDATE followups SET position=? WHERE id=?", (n + 1, int(fid)))


# ---------------------------------------------------------------- the message for one person

def message(person=None, ids=None, source=None):
    """Plain text of the active follow-ups (of one person / one source, or the given ids), grouped by issue, ready
    to paste into Teams or a mail. The analyst's decision note is left out (it is internal)."""
    items = [f for f in list_followups("active", person=person or None)
             if (ids is None or f["id"] in {int(i) for i in ids}) and (not source or f.get("source") == source)]
    today = date.today().strftime("%d.%m.%Y")
    head = (f"{person} – open items" if person else f"{source} – open items" if source else "Open items") + f" ({today})"
    groups, order = {}, []
    for f in items:
        g = f["keys"][0] if f["keys"] else ""
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(f)
    order.sort(key=lambda g: g == "")  # stable: issues in list order, "no issue" last
    lines, n = [head, ""], 0
    for g in order:
        if g:
            info = next((i for i in groups[g][0]["issues"] if i["key"] == g), {})
            lines.append(f"{g}" + (f" – {info['summary']}" if info.get("summary") else ""))
        elif len(order) > 1:
            lines.append("Other")
        for f in groups[g]:
            n += 1
            extra = [k for k in f["keys"] if k != g]
            pr = {"high": " [High]", "low": " [Low]"}.get(f.get("priority") or "", "")
            lines.append(f"{n}. {f['title']}" + (f" ({', '.join(extra)})" if extra else "") + pr)
            for line in (f["detail"] or "").splitlines():
                lines.append(("   " + line) if line.strip() else "")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n", len(items)
