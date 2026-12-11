"""Reminders: "remind me at ..." with an optional link to a task card or a Jira key, and an optional repeat.

The analyst's own data (Jira sync never touches it, nothing goes to Jira). A watcher thread in the server calls
`fire_due()` every few seconds while Radar is open; reminders that came due while it was closed fire at the next start.

Life of a reminder:
  remind_at   the next time it goes off (local time, "YYYY-MM-DD HH:MM")
  fired_at    when it last went off; it fires when remind_at <= now and it has not fired since remind_at
  alert = 1   it went off and waits for the analyst (Done / Snooze); shown with a badge in the app
  state       'pending' (will go off / waiting) or 'done'
A repeating reminder moves remind_at to its next time when it goes off, so a missed Done does not stop the series.
"""
import re
from datetime import datetime, timedelta

from . import recur, store
from .store import connect, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, note TEXT DEFAULT '',
    remind_at TEXT NOT NULL,          -- next time it goes off, local "YYYY-MM-DD HH:MM"
    recur TEXT,                       -- repeat rule (recur.py), NULL = once
    task_id INTEGER, issue_key TEXT,  -- optional link (a deleted card leaves the reminder, without the link)
    state TEXT DEFAULT 'pending',     -- pending | done
    alert INTEGER DEFAULT 0,          -- went off, waiting for Done / Snooze
    fired_at TEXT, done_at TEXT, created TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_reminders_due ON reminders(state, remind_at);
CREATE INDEX IF NOT EXISTS ix_reminders_task ON reminders(task_id);
"""

AT_FMT = "%Y-%m-%d %H:%M"
_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
TITLE_MAX = 300
NOTE_MAX = 2000
DONE_KEEP_DAYS = 30  # done reminders are listed (and kept) this long


def init(con):
    con.executescript(SCHEMA)


def _now():
    return datetime.now().replace(second=0, microsecond=0)


def _at(value):
    """Accepts "YYYY-MM-DD HH:MM" or "YYYY-MM-DDTHH:MM[:SS]" (local time)."""
    s = str(value or "").strip().replace("T", " ")[:16]
    try:
        return datetime.strptime(s, AT_FMT)
    except ValueError:
        raise ValueError("Give the reminder a date and time.") from None


def _title(value):
    t = " ".join(str(value or "").split())
    if len(t) > TITLE_MAX:
        raise ValueError(f"Reminder text is too long (at most {TITLE_MAX} characters).")
    return t


def _key(value):
    if value in (None, ""):
        return None
    k = str(value).strip().upper()
    if not _KEY_RE.match(k):
        raise ValueError("Invalid issue key.")
    return k


def _next_time(rule, at, after):
    """The first time of the series strictly after `after` (same clock time as `at`)."""
    d = at.date()
    for _ in range(4000):  # ~10 years of daily steps at most
        d = recur.next_after(rule, d)
        cand = datetime.combine(d, at.time())
        if cand > after:
            return cand
    return None


def _link_title(con, task_id, issue_key):
    if task_id:
        r = con.execute("SELECT title, issue_key FROM tasks WHERE id=?", (task_id,)).fetchone()
        if r:
            return (f"{r[1]} {r[0]}" if r[1] and r[1] not in r[0] else r[0]), r[1]
        raise ValueError("That task no longer exists.")
    if issue_key:
        r = con.execute("SELECT summary FROM issues WHERE key=?", (issue_key,)).fetchone()
        return (f"{issue_key} {r[0]}" if r and r[0] else issue_key), issue_key
    return "", None


def create(title="", remind_at=None, task_id=None, issue_key=None, note="", rule=None):
    at = _at(remind_at)
    title, note, rule = _title(title), str(note or "")[:NOTE_MAX], recur.check(rule)
    task_id = int(task_id) if task_id not in (None, "") else None
    issue_key = _key(issue_key)
    stamp = now()
    with connect() as con:
        fallback, task_key = _link_title(con, task_id, issue_key)
        issue_key = issue_key or task_key
        if not title:
            title = fallback
        if not title:
            raise ValueError("What should Radar remind you of?")
        if at < _now() and not rule:
            raise ValueError("That time has already passed.")
        if at < _now():  # a repeat that starts in the past: its next time
            at = _next_time(rule, at, _now() - timedelta(minutes=1))
        rid = con.execute("INSERT INTO reminders (title, note, remind_at, recur, task_id, issue_key, created, updated) "
                          "VALUES (?,?,?,?,?,?,?,?)",
                          (title, note, at.strftime(AT_FMT), rule, task_id, issue_key, stamp, stamp)).lastrowid
    return get(rid)


def update(rid, **fields):
    with connect() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        if not row:
            raise LookupError("reminder")
        sets, args = [], []
        if "title" in fields:
            t = _title(fields["title"])
            if not t:
                raise ValueError("What should Radar remind you of?")
            sets.append("title=?"); args.append(t)
        if "note" in fields:
            sets.append("note=?"); args.append(str(fields["note"] or "")[:NOTE_MAX])
        if "recur" in fields:
            sets.append("recur=?"); args.append(recur.check(fields["recur"]))
        if "remind_at" in fields:
            at = _at(fields["remind_at"])
            if at < _now():
                raise ValueError("That time has already passed.")
            # a new time brings it back: pending, not waiting, goes off again
            sets += ["remind_at=?", "state='pending'", "alert=0", "done_at=NULL"]; args.append(at.strftime(AT_FMT))
        if not sets:
            return get(rid)
        sets.append("updated=?"); args.append(now())
        con.execute(f"UPDATE reminders SET {', '.join(sets)} WHERE id=?", (*args, rid))
    return get(rid)


def snooze(rid, minutes=10):
    minutes = int(minutes)
    if not 1 <= minutes <= 60 * 24 * 30:
        raise ValueError("Snooze for 1 minute to 30 days.")
    at = _now() + timedelta(minutes=minutes)
    new = None
    with connect() as con:
        row = con.execute("SELECT recur, remind_at FROM reminders WHERE id=?", (rid,)).fetchone()
        if not row:
            raise LookupError("reminder")
        if row[0]:  # repeating: the series stays; a snoozed copy of this time is made
            con.execute("UPDATE reminders SET alert=0, updated=? WHERE id=?", (now(), rid))
            r = con.execute("SELECT title, note, task_id, issue_key FROM reminders WHERE id=?", (rid,)).fetchone()
            new = con.execute("INSERT INTO reminders (title, note, remind_at, task_id, issue_key, created, updated) "
                              "VALUES (?,?,?,?,?,?,?)", (r[0], r[1], at.strftime(AT_FMT), r[2], r[3], now(), now())).lastrowid
        else:
            con.execute("UPDATE reminders SET remind_at=?, state='pending', alert=0, done_at=NULL, updated=? WHERE id=?",
                        (at.strftime(AT_FMT), now(), rid))
    return get(new or rid)


def done(rid):
    """Done / dismiss. A once-only reminder is finished; a repeating one only stops waiting (the series goes on)."""
    with connect() as con:
        row = con.execute("SELECT recur FROM reminders WHERE id=?", (rid,)).fetchone()
        if not row:
            raise LookupError("reminder")
        if row[0]:
            con.execute("UPDATE reminders SET alert=0, updated=? WHERE id=?", (now(), rid))
        else:
            con.execute("UPDATE reminders SET state='done', alert=0, done_at=?, updated=? WHERE id=?", (now(), now(), rid))
    return get(rid)


def delete(rid):
    with connect() as con:
        con.execute("DELETE FROM reminders WHERE id=?", (rid,))


def _decorate(con, rows):
    ids = sorted({r["task_id"] for r in rows if r["task_id"]})
    alive = set()
    if ids:
        alive = {r[0] for r in con.execute(f"SELECT id FROM tasks WHERE id IN ({','.join('?' * len(ids))})", ids)}
    for r in rows:
        if r["task_id"] and r["task_id"] not in alive:
            r["task_id"] = None  # the card was deleted: the reminder stays, without the link
        r["alert"] = bool(r["alert"])
    return rows


def get(rid):
    with connect() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        return _decorate(con, [dict(row)])[0] if row else None


def list_reminders():
    """Waiting first, then upcoming by time, then done ones of the last DONE_KEEP_DAYS days (newest first)."""
    cutoff = (datetime.now() - timedelta(days=DONE_KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as con:
        con.execute("DELETE FROM reminders WHERE state='done' AND done_at < ?", (cutoff,))
        rows = store._rows(con.execute(
            "SELECT * FROM reminders ORDER BY state='done', alert DESC, "
            "CASE WHEN state='done' THEN done_at END DESC, remind_at, id"))
        return _decorate(con, rows)


def counts():
    """For the menu badge: reminders waiting for the analyst, and the next upcoming time."""
    with connect() as con:
        waiting = con.execute("SELECT COUNT(*) FROM reminders WHERE state='pending' AND alert=1").fetchone()[0]
        nxt = con.execute("SELECT remind_at FROM reminders WHERE state='pending' AND (fired_at IS NULL OR fired_at < remind_at) "
                          "ORDER BY remind_at LIMIT 1").fetchone()
    return {"waiting": waiting, "next": nxt[0] if nxt else None}


def fire_due(at=None):
    """Reminders whose time has come (and that have not gone off for that time): mark them, return them.

    A repeating one moves on to its next time after now (days missed while Radar was closed fire once, not once
    per day)."""
    at = at or _now()
    stamp = at.strftime(AT_FMT)
    out = []
    with connect() as con:
        rows = store._rows(con.execute(
            "SELECT * FROM reminders WHERE state='pending' AND remind_at <= ? AND (fired_at IS NULL OR fired_at < remind_at) "
            "ORDER BY remind_at, id", (stamp,)))
        for r in rows:
            nxt = None
            if r["recur"]:
                try:
                    nxt = _next_time(r["recur"], _at(r["remind_at"]), at)
                except ValueError:
                    nxt = None
            if nxt:
                con.execute("UPDATE reminders SET fired_at=?, alert=1, remind_at=? WHERE id=?",
                            (stamp, nxt.strftime(AT_FMT), r["id"]))
            else:
                con.execute("UPDATE reminders SET fired_at=?, alert=1 WHERE id=?", (stamp, r["id"]))
            r["alert"] = True
            out.append(r)
    return out


def for_task(task_id):
    with connect() as con:
        rows = store._rows(con.execute("SELECT * FROM reminders WHERE task_id=? AND state='pending' ORDER BY remind_at",
                                       (int(task_id),)))
        return _decorate(con, rows)
