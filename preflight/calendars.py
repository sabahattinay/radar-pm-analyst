"""Calendars: read-only ICS feeds shown on the Calendar screen.

Outlook / Teams: Outlook on the web > Settings > Calendar > Shared calendars > Publish a calendar > ICS link.
Google: the calendar's settings > "Secret address in iCal format".

The link is a secret (anyone holding it can read the calendar), so it is stored DPAPI-encrypted like the Jira token
and never returned to the UI. Only GET requests are made; nothing is written to Outlook or Google.

Feeds are fetched only when the Calendar screen asks for it (opened, every 15 minutes while it is open, Refresh):
nothing runs in the background while the screen is not used. Repeating meetings are expanded into a window around
today and kept in SQLite, so the screen reads only the week it shows. No extra library: the ICS reader, repeat rules
and time zones (VTIMEZONE blocks in the feed) are handled here, because this PC has no time zone database.
"""
import calendar as _cal
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone

from . import config, secrets, store

COLORS = store.TAG_COLORS
MAX_CALENDARS = 10
STALE_SEC = 15 * 60          # a feed older than this is fetched again when the screen asks
MAX_BYTES = 20 * 1024 * 1024
PAST_DAYS = 62               # expanded window around today
FUTURE_DAYS = 200
DESC_MAX = 4000
MAX_EVENTS = 20000           # per calendar, after expansion

SCHEMA = """
CREATE TABLE IF NOT EXISTS cal_events (
    cal_id TEXT, uid TEXT,
    qs TEXT, qe TEXT,                 -- UTC ISO, for range queries (all-day: local midnight in UTC)
    start TEXT, "end" TEXT, all_day INTEGER DEFAULT 0,   -- timed: UTC ISO "...Z"; all-day: dates, end exclusive
    title TEXT, location TEXT DEFAULT '', organizer TEXT DEFAULT '', description TEXT DEFAULT '',
    busy TEXT DEFAULT 'busy', join_url TEXT DEFAULT '', recurring INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_cal_events_qs ON cal_events(qs);
CREATE INDEX IF NOT EXISTS ix_cal_events_cal ON cal_events(cal_id);
"""


def init(con):
    con.executescript(SCHEMA)


class CalendarError(Exception):
    pass


# ---------------------------------------------------------------- HTTP (replaced in tests and the demo)

def _http(url, timeout=30):
    """Single GET. Returns (status, body_bytes)."""
    req = urllib.request.Request(url, headers={"Accept": "text/calendar, */*;q=0.5", "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            return r.status, r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, b""


def check_url(url):
    url = (url or "").strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if len(url) > 2000 or not re.match(r"^https://[^\s/?#]+/\S+$", url, re.I):
        raise ValueError("Paste the calendar's ICS link (it starts with https:// or webcal://).")
    path = urllib.parse.urlparse(url).path.lower()
    if path.endswith((".html", ".htm")):
        raise ValueError("This is the HTML link. Use the ICS link (it ends with .ics).")
    return url


def _download(url):
    try:
        status, data = _http(url)
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        raise CalendarError(f"Could not reach the calendar ({reason}).")
    if status in (401, 403, 404, 410):
        raise CalendarError("The calendar link no longer works (it may have been reset or unpublished). "
                            "Paste the new ICS link.")
    if status != 200:
        raise CalendarError(f"The calendar server answered {status}.")
    if len(data) > MAX_BYTES:
        raise CalendarError("The calendar file is too large (over 20 MB).")
    text = data.decode("utf-8", "replace").lstrip("﻿")
    if "BEGIN:VCALENDAR" not in text[:4000].upper():
        raise CalendarError("This link did not return a calendar (ICS) file. Use the ICS link, not the HTML one.")
    return text


# ---------------------------------------------------------------- ICS reader

def _unfold(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n[ \t]", "", text).split("\n")


_PARAM = re.compile(r'(?:[^;"]|"[^"]*")+')


def _prop(line):
    """'NAME;P=V;Q="a:b":value' -> (NAME, {P: V, Q: a:b}, value); None for a broken line."""
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            break
    else:
        return None
    parts = _PARAM.findall(line[:i])
    if not parts:
        return None
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.strip().upper()] = v.strip().strip('"')
    return parts[0].strip().upper(), params, line[i + 1:]


def parse(text):
    """Component tree: {"name", "props": [(name, params, value)], "children": [...]}."""
    root = {"name": "ROOT", "props": [], "children": []}
    stack = [root]
    for line in _unfold(text):
        if not line.strip():
            continue
        p = _prop(line)
        if not p:
            continue
        name, _, value = p
        if name == "BEGIN":
            comp = {"name": value.strip().upper(), "props": [], "children": []}
            stack[-1]["children"].append(comp)
            stack.append(comp)
        elif name == "END":
            if len(stack) > 1:
                stack.pop()
        else:
            stack[-1]["props"].append(p)
    return root


def _first(comp, name):
    for p in comp["props"]:
        if p[0] == name:
            return p
    return None


def _all(comp, name):
    return [p for p in comp["props"] if p[0] == name]


def _text(v):
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v or "").strip()


_DT = re.compile(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$")


def _parse_dt(value, params=None):
    """(date or naive datetime, tz key). tz key: "UTC", a TZID, or None (floating = this PC's time)."""
    m = _DT.match((value or "").strip())
    if not m:
        raise ValueError("bad date")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if m.group(4) is None or (params or {}).get("VALUE", "").upper() == "DATE":
        return date(y, mo, d), None
    dt = datetime(y, mo, d, int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
    if m.group(7):
        return dt, "UTC"
    return dt, (params or {}).get("TZID") or None


_DUR = re.compile(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def _duration(v):
    m = _DUR.match((v or "").strip())
    if not m:
        return None
    w, d, h, mi, s = (int(x or 0) for x in m.groups()[1:])
    td = timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)
    return -td if m.group(1) == "-" else td


def _offset(v):
    m = re.match(r"([+-])(\d{2})(\d{2})", (v or "").strip())
    if not m:
        return timedelta(0)
    td = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return -td if m.group(1) == "-" else td


# ---------------------------------------------------------------- time zones

class _Fixed:
    def __init__(self, off):
        self.off = off

    def to_utc(self, dt):
        return dt - self.off


class _Local:
    """This PC's own time zone (Windows knows its rules, Python asks it)."""

    def to_utc(self, dt):
        try:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return dt


class _Zone:
    def __init__(self, zi):
        self.zi = zi

    def to_utc(self, dt):
        return dt.replace(tzinfo=self.zi).astimezone(timezone.utc).replace(tzinfo=None)


class _VTZ:
    """A VTIMEZONE block: STANDARD / DAYLIGHT observances with their yearly rules."""

    def __init__(self, comp):
        self.obs = []
        for ch in comp["children"]:
            if ch["name"] not in ("STANDARD", "DAYLIGHT"):
                continue
            try:
                p = _first(ch, "DTSTART")
                start = _parse_dt(p[2], p[1])[0] if p else datetime(1970, 1, 1)
                if not isinstance(start, datetime):
                    start = datetime.combine(start, datetime.min.time())
                frm = _offset((_first(ch, "TZOFFSETFROM") or (0, 0, ""))[2])
                to = _offset((_first(ch, "TZOFFSETTO") or (0, 0, ""))[2])
                rr = _first(ch, "RRULE")
                rule = _rrule(rr[2]) if rr else None
                rdates = []
                for rp in _all(ch, "RDATE"):
                    for v in rp[2].split(","):
                        d = _parse_dt(v, rp[1])[0]
                        rdates.append(d if isinstance(d, datetime) else datetime.combine(d, datetime.min.time()))
                self.obs.append((start, frm, to, rule, rdates))
            except (ValueError, TypeError):
                continue
        self._years = {}

    def _transitions(self, year):
        if year not in self._years:
            lo, hi = datetime(year - 1, 1, 1), datetime(year + 1, 1, 1)
            out = []
            for start, frm, to, rule, rdates in self.obs:
                if rule and rule["freq"]:
                    out.extend((t, frm, to) for t in _expand(start, rule, lo, hi))
                    if start < lo:
                        out.append((start, frm, to))  # keeps an offset for years before the rule's window
                else:
                    out.extend((t, frm, to) for t in [start] + rdates if t < hi)
            out.sort(key=lambda x: x[0])
            self._years[year] = out
        return self._years[year]

    def offset(self, local):
        best = None
        for onset, frm, to in self._transitions(local.year):
            if onset <= local:
                best = to
            elif best is None:
                best = frm
                break
        return best if best is not None else timedelta(0)

    def to_utc(self, dt):
        return dt - self.offset(dt) if self.obs else _Local().to_utc(dt)


FIXED_ZONES = {"utc": 0, "etc/utc": 0, "z": 0, "europe/istanbul": 180, "asia/istanbul": 180, "turkey": 180,
               "turkey standard time": 180, "arabic standard time": 180, "arab standard time": 180,
               "russian standard time": 180, "europe/moscow": 180}


def _resolve_tz(key, tzs):
    if key is None:
        return _Local()
    if key == "UTC":
        return _Fixed(timedelta(0))
    if key in tzs:
        return tzs[key]
    low = key.strip().strip("/").lower()
    if low in FIXED_ZONES:
        return _Fixed(timedelta(minutes=FIXED_ZONES[low]))
    m = re.search(r"(?:UTC|GMT)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?", key, re.I)
    if m:
        off = timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0))
        return _Fixed(-off if m.group(1) == "-" else off)
    try:
        from zoneinfo import ZoneInfo
        return _Zone(ZoneInfo(key))
    except Exception:
        return _Local()  # unknown zone: assume this PC's own


# ---------------------------------------------------------------- repeat rules (RRULE)

WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _ints(v):
    out = []
    for x in (v or "").split(","):
        x = x.strip()
        if re.fullmatch(r"[+-]?\d+", x):
            out.append(int(x))
    return out


def _rrule(v):
    r = {}
    for part in (v or "").split(";"):
        k, _, val = part.partition("=")
        r[k.strip().upper()] = val.strip()
    byday = []
    for x in (r.get("BYDAY") or "").split(","):
        m = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", x.strip().upper())
        if m:
            byday.append((int(m.group(1)) if m.group(1) else None, WEEKDAYS[m.group(2)]))
    try:
        interval = max(1, int(r.get("INTERVAL") or 1))
    except ValueError:
        interval = 1
    try:
        count = int(r["COUNT"]) if r.get("COUNT") else None
    except ValueError:
        count = None
    freq = (r.get("FREQ") or "").upper()
    return {"freq": freq if freq in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") else "",
            "interval": interval, "count": count, "until": r.get("UNTIL") or "",
            "byday": byday, "bymonthday": [d for d in _ints(r.get("BYMONTHDAY")) if d and -31 <= d <= 31],
            "bymonth": [m for m in _ints(r.get("BYMONTH")) if 1 <= m <= 12],
            "bysetpos": [p for p in _ints(r.get("BYSETPOS")) if p],
            "wkst": WEEKDAYS.get((r.get("WKST") or "MO").upper(), 0)}


def _month_days(y, m, rule, default_day):
    last = _cal.monthrange(y, m)[1]
    days = None
    if rule["bymonthday"]:
        days = {d if d > 0 else last + 1 + d for d in rule["bymonthday"]}
    if rule["byday"]:
        hit = set()
        for n, wd in rule["byday"]:
            same = [d for d in range(1, last + 1) if date(y, m, d).weekday() == wd]
            if n is None:
                hit.update(same)
            elif -len(same) <= (n - 1 if n > 0 else n) < len(same):
                hit.add(same[n - 1 if n > 0 else n])
        days = hit if days is None else days & hit
    if days is None:
        days = {default_day}
    return [date(y, m, d) for d in sorted(days) if 1 <= d <= last]


def _period(freq, sd, k, rule):
    """(first day of the k-th period, candidate dates in it, sorted)."""
    bymonth = rule["bymonth"]
    if freq == "DAILY":
        d = sd + timedelta(days=k)
        ok = ((not bymonth or d.month in bymonth)
              and (not rule["bymonthday"] or d.day in {x if x > 0 else _cal.monthrange(d.year, d.month)[1] + 1 + x
                                                      for x in rule["bymonthday"]})
              and (not rule["byday"] or d.weekday() in {wd for _, wd in rule["byday"]}))
        return d, [d] if ok else []
    if freq == "WEEKLY":
        ws = sd - timedelta(days=(sd.weekday() - rule["wkst"]) % 7) + timedelta(weeks=k)
        wds = sorted({wd for _, wd in rule["byday"]}) if rule["byday"] else [sd.weekday()]
        out = sorted(ws + timedelta(days=(wd - rule["wkst"]) % 7) for wd in wds)
        return ws, [d for d in out if not bymonth or d.month in bymonth]
    if freq == "MONTHLY":
        months = sd.year * 12 + sd.month - 1 + k
        y, m = divmod(months, 12)
        m += 1
        if y > 9998:
            return date(9999, 1, 1), []
        if bymonth and m not in bymonth:
            return date(y, m, 1), []
        return date(y, m, 1), _month_days(y, m, rule, sd.day)
    y = sd.year + k  # YEARLY
    if y > 9998:
        return date(9999, 1, 1), []
    out = []
    for m in (bymonth or [sd.month]):
        if rule["bymonthday"] or rule["byday"]:
            out.extend(_month_days(y, m, rule, sd.day))
        elif sd.day <= _cal.monthrange(y, m)[1]:
            out.append(date(y, m, sd.day))
    return date(y, 1, 1), sorted(out)


def _expand(start, rule, win_from, win_to, until=None):
    """Occurrence starts of a repeating item (same type as start, in its own clock) inside [win_from, win_to)."""
    timed = isinstance(start, datetime)
    sd = start.date() if timed else start
    if not timed:
        win_from, win_to = _as_date(win_from), _as_date(win_to)
        until = _as_date(until) if until is not None else None
    n = 0
    for k in range(0, 200000):
        pstart, cands = _period(rule["freq"], sd, k * rule["interval"], rule)
        if rule["bysetpos"] and cands:
            cands = sorted({cands[p - 1 if p > 0 else p] for p in rule["bysetpos"]
                            if -len(cands) <= (p - 1 if p > 0 else p) < len(cands)})
        for d in cands:
            occ = datetime.combine(d, start.time()) if timed else d
            if occ < start:
                continue
            if until is not None and occ > until:
                return
            n += 1
            if rule["count"] and n > rule["count"]:
                return
            if occ >= win_to:
                return
            if occ >= win_from:
                yield occ
        if (datetime.combine(pstart, datetime.min.time()) if timed else pstart) >= win_to:
            return


def _as_date(v):
    return v.date() if isinstance(v, datetime) else v


# ---------------------------------------------------------------- events

TEAMS_RE = re.compile(r"https://teams\.microsoft\.com/(?:l/meetup-join|meet)/[^\s<>\"')\]]+", re.I)
MEET_RE = re.compile(r"https://meet\.google\.com/[a-z0-9-]+", re.I)
ZOOM_RE = re.compile(r"https://[a-z0-9.-]*zoom\.us/[jw]/[^\s<>\"')\]]+", re.I)


def _join_url(*texts):
    blob = "\n".join(t for t in texts if t)
    for rx in (TEAMS_RE, MEET_RE, ZOOM_RE):
        m = rx.search(blob)
        if m:
            return m.group(0).rstrip(".,;>")
    return ""


def _clean_desc(text):
    """Teams / Outlook invites carry long separator lines and boilerplate; keep the readable part, cut to a limit."""
    lines = [ln.rstrip() for ln in text.split("\n")]
    lines = [ln for ln in lines if not re.fullmatch(r"\s*[_\-=*~.]{8,}\s*", ln)]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out if len(out) <= DESC_MAX else out[:DESC_MAX].rstrip() + " …"


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_key(value, tzkey, tzs):
    if isinstance(value, datetime):
        return _resolve_tz(tzkey, tzs).to_utc(value)
    return value


def _today():
    return date.today()


def events_from(text, today=None):
    """Expanded occurrences in the window around today: list of row dicts (see SCHEMA). Also the feed's own name."""
    today = today or _today()
    win_from = datetime.combine(today - timedelta(days=PAST_DAYS), datetime.min.time())
    win_to = datetime.combine(today + timedelta(days=FUTURE_DAYS), datetime.min.time())
    root = parse(text)
    cal = next((c for c in root["children"] if c["name"] == "VCALENDAR"), root)
    tzs = {}
    for c in cal["children"]:
        if c["name"] == "VTIMEZONE":
            tid = _first(c, "TZID")
            if tid:
                tzs[tid[2].strip()] = _VTZ(c)
    name_p = _first(cal, "X-WR-CALNAME")
    feed_name = _text(name_p[2]) if name_p else ""

    masters, overrides = [], {}
    for c in cal["children"]:
        if c["name"] != "VEVENT" or not _first(c, "DTSTART"):
            continue
        rid = _first(c, "RECURRENCE-ID")
        uid = _text((_first(c, "UID") or (0, 0, ""))[2]) or uuid.uuid4().hex
        if rid:
            try:
                key = _utc_key(*_parse_dt(rid[2], rid[1]), tzs)
            except ValueError:
                continue
            overrides.setdefault(uid, {})[key] = c
        else:
            masters.append((uid, c))
    rows, seen = [], set()
    local = _Local()

    def emit(uid, comp, occ, dur, tzobj, recurring, end_utc_fixed=None):
        if len(rows) >= MAX_EVENTS:
            return
        status = ((_first(comp, "STATUS") or (0, 0, ""))[2]).strip().upper()
        if status == "CANCELLED":
            return
        if isinstance(occ, datetime):
            s = tzobj.to_utc(occ)
            e = end_utc_fixed(s) if end_utc_fixed else tzobj.to_utc(occ + dur)
            row = {"start": _iso(s), "end": _iso(max(e, s)), "all_day": 0, "qs": _iso(s), "qe": _iso(max(e, s))}
        else:
            last = occ + max(dur, timedelta(days=1))
            row = {"start": occ.isoformat(), "end": last.isoformat(), "all_day": 1,
                   "qs": _iso(local.to_utc(datetime.combine(occ, datetime.min.time()))),
                   "qe": _iso(local.to_utc(datetime.combine(last, datetime.min.time())))}
        if (uid, row["start"]) in seen:
            return
        seen.add((uid, row["start"]))
        g = lambda n: _text((_first(comp, n) or (0, 0, ""))[2])
        org = _first(comp, "ORGANIZER")
        organizer = ""
        if org:
            organizer = org[1].get("CN") or re.sub(r"^mailto:", "", org[2].strip(), flags=re.I)
        busy = (g("X-MICROSOFT-CDO-BUSYSTATUS") or "").upper()
        if not busy:
            busy = "FREE" if g("TRANSP").upper() == "TRANSPARENT" else "BUSY"
        if status == "TENTATIVE":
            busy = "TENTATIVE"
        desc = g("DESCRIPTION")
        loc = g("LOCATION")
        row.update(uid=uid, title=(g("SUMMARY") or "(No title)")[:300], location=loc[:300],
                   organizer=organizer[:200], description=_clean_desc(desc),
                   busy={"FREE": "free", "TENTATIVE": "tentative", "OOF": "oof",
                         "WORKINGELSEWHERE": "elsewhere"}.get(busy, "busy"),
                   join_url=_join_url(g("X-MICROSOFT-SKYPETEAMSMEETINGURL"), g("X-GOOGLE-CONFERENCE"), loc, desc,
                                      g("URL"))[:1000],
                   recurring=1 if recurring else 0)
        rows.append(row)

    def timing(comp):
        p = _first(comp, "DTSTART")
        start, tzkey = _parse_dt(p[2], p[1])
        tzobj = _resolve_tz(tzkey, tzs)
        endp, durp = _first(comp, "DTEND"), _first(comp, "DURATION")
        fixed = None
        if endp:
            end, etz = _parse_dt(endp[2], endp[1])
            if isinstance(start, datetime) and not isinstance(end, datetime):
                end = datetime.combine(end, datetime.min.time())
            if not isinstance(start, datetime) and isinstance(end, datetime):
                end = end.date()
            dur = end - start
            if isinstance(start, datetime) and etz != tzkey:  # end in another zone: keep the real length
                real = _resolve_tz(etz, tzs).to_utc(end) - tzobj.to_utc(start)
                fixed = lambda s, real=real: s + real
        elif durp and _duration(durp[2]) is not None:
            dur = _duration(durp[2])
        else:
            dur = timedelta(days=1) if not isinstance(start, datetime) else timedelta(0)
        if dur < timedelta(0):
            dur = timedelta(0)
        return start, tzkey, tzobj, dur, fixed

    for uid, comp in masters:
        try:
            start, tzkey, tzobj, dur, fixed = timing(comp)
        except (ValueError, TypeError, OverflowError):
            continue
        own = overrides.pop(uid, {})
        rr = _first(comp, "RRULE")
        rule = _rrule(rr[2]) if rr else None
        if not rule or not rule["freq"]:
            if start in own or _utc_key(start, tzkey, tzs) in own:
                continue
            last = start + dur
            if (last if isinstance(start, datetime) else datetime.combine(last, datetime.min.time())) >= win_from \
                    and (start if isinstance(start, datetime) else datetime.combine(start, datetime.min.time())) < win_to:
                emit(uid, comp, start, dur, tzobj, False, fixed)
            occs = []
        else:
            until = None
            if rule["until"]:
                try:
                    u, utz = _parse_dt(rule["until"])
                    if isinstance(start, datetime):
                        if not isinstance(u, datetime):
                            u = datetime.combine(u, datetime.max.time().replace(microsecond=0))
                        elif utz == "UTC":  # UNTIL in UTC, occurrences in the event's clock
                            u = u + (u - tzobj.to_utc(u))
                    until = u
                except ValueError:
                    until = None
            look_from = win_from - (dur if isinstance(start, datetime) else timedelta(days=max(dur.days, 1)))
            occs = list(_expand(start, rule, look_from, win_to, until))
        for rp in _all(comp, "RDATE"):
            for v in rp[2].split(","):
                try:
                    d = _parse_dt(v, rp[1])[0]
                except ValueError:
                    continue
                if isinstance(start, datetime) and isinstance(d, datetime):
                    occs.append(d)
        if occs:
            exk, exd = set(), set()
            for xp in _all(comp, "EXDATE"):
                for v in xp[2].split(","):
                    try:
                        val, xtz = _parse_dt(v, xp[1])
                    except ValueError:
                        continue
                    if isinstance(val, datetime):
                        exk.add(_resolve_tz(xtz, tzs).to_utc(val))
                    else:
                        exd.add(val)
            for occ in sorted(set(occs)):
                key = tzobj.to_utc(occ) if isinstance(occ, datetime) else occ
                day = occ.date() if isinstance(occ, datetime) else occ
                if key in exk or day in exd or key in own or (not isinstance(occ, datetime) and occ in own):
                    continue
                emit(uid, comp, occ, dur, tzobj, True, fixed)
        for ocomp in own.values():
            _emit_single(ocomp, uid, timing, emit, win_from, win_to, True)
    for uid, own in overrides.items():  # changed occurrences whose series is not in the feed
        for ocomp in own.values():
            _emit_single(ocomp, uid, timing, emit, win_from, win_to, True)
    rows.sort(key=lambda r: r["qs"])
    return rows, feed_name


def _emit_single(comp, uid, timing, emit, win_from, win_to, recurring):
    try:
        start, _, tzobj, dur, fixed = timing(comp)
    except (ValueError, TypeError, OverflowError):
        return
    s = start if isinstance(start, datetime) else datetime.combine(start, datetime.min.time())
    if s + dur >= win_from and s < win_to:
        emit(uid, comp, start, dur, tzobj, recurring, fixed)


# ---------------------------------------------------------------- calendars in config + their events

_sync_lock = threading.Lock()
_status = {"running": False}


def _cals(cfg=None):
    return list((cfg or config.load()).get("calendars") or [])


def public(cals):
    """Calendars as the UI may see them: the secret link is dropped (only its host is shown)."""
    out = []
    for c in cals:
        c = dict(c)
        c.pop("url", None)
        out.append(c)
    return out


def _check_meta(data, partial=False):
    out = {}
    if "name" in data or not partial:
        name = str(data.get("name") or "").strip()[:60]
        if not name and not partial:
            raise ValueError("Give the calendar a name (e.g. Outlook or Google).")
        if name:
            out["name"] = name
    if "color" in data:
        if data["color"] not in COLORS:
            raise ValueError("Invalid colour.")
        out["color"] = data["color"]
    if "hidden" in data:
        out["hidden"] = bool(data["hidden"])
    return out


def _save_events(cal_id, rows):
    with store.connect() as con:
        con.execute("DELETE FROM cal_events WHERE cal_id=?", (cal_id,))
        con.executemany(
            'INSERT INTO cal_events (cal_id, uid, qs, qe, start, "end", all_day, title, location, organizer, '
            "description, busy, join_url, recurring) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(cal_id, r["uid"], r["qs"], r["qe"], r["start"], r["end"], r["all_day"], r["title"], r["location"],
              r["organizer"], r["description"], r["busy"], r["join_url"], r["recurring"]) for r in rows])


def _fetch(url):
    text = _download(url)
    rows, feed_name = events_from(text)
    return rows, feed_name


def _mark(cal_id, **fields):
    def fn(cfg):
        for c in cfg.get("calendars") or []:
            if c["id"] == cal_id:
                c.update(fields)
    config.update(fn)


def add(data):
    cals = _cals()
    if len(cals) >= MAX_CALENDARS:
        raise ValueError(f"At most {MAX_CALENDARS} calendars.")
    meta = _check_meta(data)
    url = check_url(data.get("url"))
    rows, _ = _fetch(url)  # test the link first: a wrong link is not saved
    cal = {"id": uuid.uuid4().hex[:10], "name": meta["name"], "color": meta.get("color") or COLORS[len(cals) % len(COLORS)],
           "hidden": False, "url": secrets.encrypt(url), "host": urllib.parse.urlparse(url).hostname or "",
           "last_sync": store.now(), "last_error": "", "count": len(rows)}
    _save_events(cal["id"], rows)
    config.update(lambda cfg: cfg.setdefault("calendars", []).append(cal))
    return cal["id"]


def update(cal_id, data):
    meta = _check_meta(data, partial=True)
    if not any(c["id"] == cal_id for c in _cals()):
        raise KeyError(cal_id)
    if data.get("url"):
        url = check_url(data["url"])
        rows, _ = _fetch(url)
        _save_events(cal_id, rows)
        meta.update(url=secrets.encrypt(url), host=urllib.parse.urlparse(url).hostname or "",
                    last_sync=store.now(), last_error="", count=len(rows))
    _mark(cal_id, **meta)


def remove(cal_id):
    config.update(lambda cfg: cfg.update(calendars=[c for c in cfg.get("calendars") or [] if c["id"] != cal_id]))
    with store.connect() as con:
        con.execute("DELETE FROM cal_events WHERE cal_id=?", (cal_id,))


def _stale(c, now):
    try:
        last = time.mktime(time.strptime(c.get("last_sync") or "", "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return True
    return now - last >= STALE_SEC


def sync_now(force=False):
    """Fetch every calendar that is older than 15 minutes (all of them with force). One run at a time."""
    if not _sync_lock.acquire(blocking=False):
        return
    try:
        _status["running"] = True
        now = time.time()
        for c in _cals():
            if not force and not _stale(c, now):
                continue
            try:
                rows, _ = _fetch(secrets.decrypt(c.get("url") or ""))
                _save_events(c["id"], rows)
                _mark(c["id"], last_sync=store.now(), last_error="", count=len(rows))
            except CalendarError as e:
                _mark(c["id"], last_sync=store.now(), last_error=str(e))
            except Exception as e:  # a broken feed must not stop the others
                _mark(c["id"], last_sync=store.now(), last_error=f"Could not read the calendar ({type(e).__name__}).")
    finally:
        _status["running"] = False
        _sync_lock.release()


def refresh(force=False):
    """Start a background fetch when needed; returns at once."""
    now = time.time()
    if _status["running"] or not any(force or _stale(c, now) for c in _cals()):
        return False
    threading.Thread(target=sync_now, args=(force,), daemon=True, name="calendars").start()
    return True


def status():
    return {"running": _status["running"], "calendars": public(_cals())}


def _utc_param(v, what):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2})(?::\d{2})?(?:\.\d+)?Z?)?", (v or "").strip())
    if not m:
        raise ValueError(f"Invalid {what} date.")
    return m.group(1) + "T" + (m.group(2) or "00:00") + ":00Z"


def events(frm, to):
    """Events of the visible calendars overlapping [frm, to) (UTC ISO or dates)."""
    a, b = _utc_param(frm, "start"), _utc_param(to, "end")
    cals = {c["id"]: c for c in _cals() if not c.get("hidden")}
    if not cals:
        return []
    marks = ",".join("?" * len(cals))
    with store.connect() as con:
        rows = con.execute(
            f'SELECT rowid AS id, cal_id, uid, start, "end", all_day, title, location, organizer, description, busy, '
            f"join_url, recurring FROM cal_events WHERE qs < ? AND qe >= ? AND cal_id IN ({marks}) "
            f"ORDER BY qs LIMIT 5000", (b, a, *cals)).fetchall()
    return [dict(r) for r in rows]


def event(cal_id, uid, start):
    """One cached occurrence (for its meeting note), or None."""
    with store.connect() as con:
        row = con.execute('SELECT cal_id, uid, start, "end", all_day, title, organizer, description FROM cal_events '
                          "WHERE cal_id=? AND uid=? AND start=? LIMIT 1", (cal_id, uid, start)).fetchone()
    return dict(row) if row else None
