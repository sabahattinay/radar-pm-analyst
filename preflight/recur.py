"""Repeating tasks: rule strings and the next due date.

Rules are short canonical strings (the quick-add box turns "every mon" / "her pazartesi" into them):
  days:N          every N days (N = 1: every day), counted from the due date
  weekdays        Monday to Friday
  weekly:0,2      every week on these weekdays (0 = Monday ... 6 = Sunday)
  weeks:N         every N weeks on the due date's weekday
  monthly:D       every month on day D (a short month uses its last day)
  yearly:MM-DD    every year on that day
"""
import calendar
import re
from datetime import date, timedelta

_RULE = re.compile(r"^(days:\d{1,3}|weekdays|weekly:[0-6](,[0-6]){0,6}|weeks:\d{1,2}|monthly:\d{1,2}|yearly:\d{2}-\d{2})$")


def check(rule):
    """Canonical rule, or None for "no repeat". Raises ValueError for anything else."""
    if rule in (None, ""):
        return None
    rule = str(rule).strip().lower()
    if not _RULE.match(rule):
        raise ValueError("Invalid repeat rule.")
    kind, _, arg = rule.partition(":")
    if kind == "days" and not 1 <= int(arg) <= 365:
        raise ValueError("Repeat every 1 to 365 days.")
    if kind == "weeks" and not 1 <= int(arg) <= 52:
        raise ValueError("Repeat every 1 to 52 weeks.")
    if kind == "monthly" and not 1 <= int(arg) <= 31:
        raise ValueError("The day of the month must be 1 to 31.")
    if kind == "weekly":
        arg = ",".join(str(d) for d in sorted({int(x) for x in arg.split(",")}))
        rule = "weekly:" + arg
    if kind == "yearly":
        m, d = (int(x) for x in arg.split("-"))
        if not 1 <= m <= 12 or not 1 <= d <= calendar.monthrange(2024, m)[1]:
            raise ValueError("Invalid day of the year.")
    return rule


def _month_day(y, m, d):
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def matches(rule, d, anchor=None):
    """Is d a day of the series? (days:N / weeks:N need the anchor: the series' current due date)"""
    kind, _, arg = rule.partition(":")
    if kind == "weekdays":
        return d.weekday() < 5
    if kind == "weekly":
        return d.weekday() in {int(x) for x in arg.split(",")}
    if kind == "monthly":
        return d == _month_day(d.year, d.month, int(arg))
    if kind == "yearly":
        m, day = (int(x) for x in arg.split("-"))
        return d == _month_day(d.year, m, day)
    if anchor is None:
        return True
    step = int(arg) * (7 if kind == "weeks" else 1)
    return (d - anchor).days % step == 0


def next_after(rule, d):
    """First day of the series strictly after d (d is the current due date for days:N / weeks:N)."""
    kind, _, arg = rule.partition(":")
    if kind == "days":
        return d + timedelta(days=int(arg))
    if kind == "weeks":
        return d + timedelta(weeks=int(arg))
    if kind == "monthly":
        day = int(arg)
        cand = _month_day(d.year, d.month, day)
        if cand > d:
            return cand
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        return _month_day(y, m, day)
    if kind == "yearly":
        m, day = (int(x) for x in arg.split("-"))
        cand = _month_day(d.year, m, day)
        return cand if cand > d else _month_day(d.year + 1, m, day)
    x = d + timedelta(days=1)
    for _ in range(8):
        if matches(rule, x):
            return x
        x += timedelta(days=1)
    raise ValueError("Invalid repeat rule.")


def first_on_or_after(rule, d):
    """The first due date of a new series starting on d (today counts)."""
    kind = rule.partition(":")[0]
    if kind in ("days", "weeks") or matches(rule, d):
        return d
    return next_after(rule, d)


def next_due(rule, due, today):
    """Due date after finishing (or skipping) the one due on `due`. A long-overdue task does not pile up:
    when the next date would still be today or earlier, it moves to the first date after today."""
    base = due or today
    nxt = next_after(rule, base)
    if nxt <= today:
        nxt = next_after(rule, today) if kind_of(rule) not in ("days", "weeks") else _catch_up(rule, base, today)
    return nxt


def kind_of(rule):
    return rule.partition(":")[0]


def _catch_up(rule, base, today):
    """days:N / weeks:N keep their rhythm from the first due date: the first step after today."""
    step = int(rule.partition(":")[2]) * (7 if kind_of(rule) == "weeks" else 1)
    n = (today - base).days // step + 1
    return base + timedelta(days=n * step)
