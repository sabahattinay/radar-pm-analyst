"""Calendar screen (0.35.0): ICS reader, repeat rules, time zones, secret link handling, API."""
import json
import unittest
from datetime import date, datetime
from unittest import mock

from tests import helpers

from preflight import calendars, config
from preflight.server import API_KEY, app

TODAY = date(2026, 11, 30)  # a Monday

OUTLOOK = """BEGIN:VCALENDAR\r
METHOD:PUBLISH\r
PRODID:Microsoft Exchange Server 2010\r
VERSION:2.0\r
X-WR-CALNAME:Calendar\r
BEGIN:VTIMEZONE\r
TZID:Turkey Standard Time\r
BEGIN:STANDARD\r
DTSTART:16010101T000000\r
TZOFFSETFROM:+0300\r
TZOFFSETTO:+0300\r
END:STANDARD\r
BEGIN:DAYLIGHT\r
DTSTART:16010101T000000\r
TZOFFSETFROM:+0300\r
TZOFFSETTO:+0300\r
END:DAYLIGHT\r
END:VTIMEZONE\r
BEGIN:VTIMEZONE\r
TZID:W. Europe Standard Time\r
BEGIN:STANDARD\r
DTSTART:16010101T030000\r
TZOFFSETFROM:+0200\r
TZOFFSETTO:+0100\r
RRULE:FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=10\r
END:STANDARD\r
BEGIN:DAYLIGHT\r
DTSTART:16010101T020000\r
TZOFFSETFROM:+0100\r
TZOFFSETTO:+0200\r
RRULE:FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=3\r
END:DAYLIGHT\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:daily-standup\r
SUMMARY;LANGUAGE=tr-TR:DEMO Daily\r
DTSTART;TZID=Turkey Standard Time:20261102T093000\r
DTEND;TZID=Turkey Standard Time:20261102T094500\r
RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE,FR;WKST=MO\r
EXDATE;TZID=Turkey Standard Time:20261202T093000\r
LOCATION:Microsoft Teams Meeting\r
DESCRIPTION:Gündem: DEMO-7150 ve APP-240\\n________________________________________________________________________________\\nMicrosoft Teams meeting\\nJoin: https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%7d\\n\r
ORGANIZER;CN="Doe, Jane":mailto:someone@example.com\r
X-MICROSOFT-CDO-BUSYSTATUS:BUSY\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:daily-standup\r
RECURRENCE-ID;TZID=Turkey Standard Time:20261204T093000\r
SUMMARY:DEMO Daily (moved)\r
DTSTART;TZID=Turkey Standard Time:20261204T110000\r
DTEND;TZID=Turkey Standard Time:20261204T111500\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:daily-standup\r
RECURRENCE-ID;TZID=Turkey Standard Time:20261207T093000\r
SUMMARY:DEMO Daily\r
STATUS:CANCELLED\r
DTSTART;TZID=Turkey Standard Time:20261207T093000\r
DTEND;TZID=Turkey Standard Time:20261207T094500\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:review\r
SUMMARY:Sprint review\r
DTSTART;TZID=Turkey Standard Time:20260908T140000\r
DTEND;TZID=Turkey Standard Time:20260908T150000\r
RRULE:FREQ=MONTHLY;BYDAY=TU;BYSETPOS=2\r
X-MICROSOFT-CDO-BUSYSTATUS:TENTATIVE\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:vendor\r
SUMMARY:Amsterdam vendor call\r
DTSTART;TZID=W. Europe Standard Time:20261201T100000\r
DTEND;TZID=W. Europe Standard Time:20261201T110000\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:vendor-summer\r
SUMMARY:Amsterdam summer call\r
DTSTART;TZID=W. Europe Standard Time:20260701T100000\r
DTEND;TZID=W. Europe Standard Time:20260701T110000\r
RRULE:FREQ=YEARLY;COUNT=2\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:leave\r
SUMMARY:Annual leave\r
DTSTART;VALUE=DATE:20261210\r
DTEND;VALUE=DATE:20261212\r
X-MICROSOFT-CDO-BUSYSTATUS:OOF\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:gone\r
SUMMARY:Cancelled thing\r
STATUS:CANCELLED\r
DTSTART;TZID=Turkey Standard Time:20261201T120000\r
DTEND;TZID=Turkey Standard Time:20261201T130000\r
END:VEVENT\r
END:VCALENDAR\r
"""

GOOGLE = """BEGIN:VCALENDAR
PRODID:-//Google Inc//Google Calendar 70.9054//EN
VERSION:2.0
X-WR-CALNAME:Kişisel
X-WR-TIMEZONE:Europe/Istanbul
BEGIN:VEVENT
DTSTART:20261201T170000Z
DTEND:20261201T180000Z
UID:gym@google.com
SUMMARY:Spor\\, akşam
RRULE:FREQ=DAILY;UNTIL=20261203T170000Z
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Europe/Istanbul:20261205T200000
DURATION:PT2H
UID:dinner@google.com
SUMMARY:Akşam yemeği
LOCATION:https://meet.google.com/abc-defg-hij
TRANSP:TRANSPARENT
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260315
DTEND;VALUE=DATE:20260316
UID:bday@google.com
SUMMARY:Doğum günü
RRULE:FREQ=YEARLY
END:VEVENT
END:VCALENDAR
"""


def by_title(rows, title):
    return [r for r in rows if r["title"] == title]


class ReaderTests(unittest.TestCase):
    def test_outlook_feed(self):
        rows, name = calendars.events_from(OUTLOOK, today=TODAY)
        self.assertEqual(name, "Calendar")
        daily = by_title(rows, "DEMO Daily")
        starts = [r["start"] for r in daily]
        self.assertIn("2026-11-30T06:30:00Z", starts)        # 09:30 Istanbul = 06:30 UTC
        self.assertNotIn("2026-12-02T06:30:00Z", starts)     # EXDATE
        self.assertNotIn("2026-12-04T06:30:00Z", starts)     # moved: replaced by the override
        self.assertNotIn("2026-12-07T06:30:00Z", starts)     # cancelled occurrence
        self.assertIn("2026-12-09T06:30:00Z", starts)
        first = next(r for r in daily if r["start"] == "2026-11-30T06:30:00Z")
        self.assertEqual(first["end"], "2026-11-30T06:45:00Z")
        self.assertTrue(first["join_url"].startswith("https://teams.microsoft.com/l/meetup-join/"))
        self.assertEqual(first["organizer"], "Doe, Jane")
        self.assertNotIn("_____", first["description"])
        self.assertIn("DEMO-7150", first["description"])
        self.assertEqual(first["recurring"], 1)
        moved = by_title(rows, "DEMO Daily (moved)")
        self.assertEqual([r["start"] for r in moved], ["2026-12-04T08:00:00Z"])
        # second Tuesday of each month, tentative
        review = [r["start"] for r in by_title(rows, "Sprint review")]
        self.assertIn("2026-12-08T11:00:00Z", review)
        self.assertIn("2027-01-12T11:00:00Z", review)
        self.assertEqual(by_title(rows, "Sprint review")[0]["busy"], "tentative")
        # W. Europe: winter +01:00, summer +02:00
        self.assertEqual(by_title(rows, "Amsterdam vendor call")[0]["start"], "2026-12-01T09:00:00Z")
        leave = by_title(rows, "Annual leave")[0]
        self.assertEqual((leave["all_day"], leave["start"], leave["end"], leave["busy"]), (1, "2026-12-10", "2026-12-12", "oof"))
        self.assertFalse(by_title(rows, "Cancelled thing"))

    def test_dst_rule(self):
        root = calendars.parse(OUTLOOK)
        vtz = [c for c in root["children"][0]["children"] if c["name"] == "VTIMEZONE"][1]
        tz = calendars._VTZ(vtz)
        self.assertEqual(tz.to_utc(datetime(2026, 7, 1, 10)), datetime(2026, 7, 1, 8))
        self.assertEqual(tz.to_utc(datetime(2026, 12, 1, 10)), datetime(2026, 12, 1, 9))
        self.assertEqual(tz.to_utc(datetime(2026, 3, 29, 3)), datetime(2026, 3, 29, 1))   # after the switch
        self.assertEqual(tz.to_utc(datetime(2026, 3, 28, 12)), datetime(2026, 3, 28, 11))

    def test_google_feed(self):
        rows, name = calendars.events_from(GOOGLE, today=TODAY)
        self.assertEqual(name, "Kişisel")
        gym = [r["start"] for r in by_title(rows, "Spor, akşam")]
        self.assertEqual(gym, ["2026-12-01T17:00:00Z", "2026-12-02T17:00:00Z", "2026-12-03T17:00:00Z"])
        dinner = by_title(rows, "Akşam yemeği")[0]
        self.assertEqual((dinner["start"], dinner["end"]), ("2026-12-05T17:00:00Z", "2026-12-05T19:00:00Z"))
        self.assertEqual(dinner["busy"], "free")
        self.assertEqual(dinner["join_url"], "https://meet.google.com/abc-defg-hij")
        bday = [r["start"] for r in by_title(rows, "Doğum günü")]
        self.assertEqual(bday, ["2027-03-15"])  # only the one inside the window

    def test_rules(self):
        r = calendars._rrule("FREQ=MONTHLY;BYDAY=-1FR;COUNT=3")
        got = list(calendars._expand(datetime(2026, 1, 30, 9), r, datetime(2026, 1, 1), datetime(2027, 1, 1)))
        self.assertEqual(got, [datetime(2026, 1, 30, 9), datetime(2026, 2, 27, 9), datetime(2026, 3, 27, 9)])
        r = calendars._rrule("FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH")
        got = list(calendars._expand(datetime(2026, 11, 3, 10), r, datetime(2026, 11, 1), datetime(2026, 11, 30)))
        self.assertEqual([d.day for d in got], [3, 5, 17, 19])
        r = calendars._rrule("FREQ=MONTHLY;BYMONTHDAY=31")
        got = list(calendars._expand(datetime(2026, 1, 31, 8), r, datetime(2026, 1, 1), datetime(2026, 6, 1)))
        self.assertEqual([d.month for d in got], [1, 3, 5])  # months without a 31st are skipped
        r = calendars._rrule("FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR")
        got = list(calendars._expand(date(2026, 11, 27), r, datetime(2026, 11, 27), datetime(2026, 12, 3)))
        self.assertEqual(got, [date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)])

    def test_bad_input_does_not_break(self):
        rows, _ = calendars.events_from("BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:garbage\nSUMMARY:x\nEND:VEVENT\n"
                                        "BEGIN:VEVENT\nSUMMARY:no start\nEND:VEVENT\nEND:VCALENDAR", today=TODAY)
        self.assertEqual(rows, [])

    def test_check_url(self):
        self.assertEqual(calendars.check_url(" webcal://example.com/a/calendar.ics "), "https://example.com/a/calendar.ics")
        for bad in ("http://example.com/x.ics", "outlook.office365.com/x.ics", "https://example.com/owa/calendar/x/calendar.html", ""):
            with self.assertRaises(ValueError, msg=bad):
                calendars.check_url(bad)


class ApiTests(unittest.TestCase):
    URL = "https://outlook.office365.com/owa/calendar/abc@example.com/secret123/calendar.ics"

    def setUp(self):
        helpers.reset()
        self.c = app.test_client()
        self.h = {"X-PF-Key": API_KEY, "X-PF": "1"}
        self.feeds = {self.URL: (200, OUTLOOK.encode()), "https://calendar.google.com/x/basic.ics": (200, GOOGLE.encode())}
        p = mock.patch.object(calendars, "_http", side_effect=lambda url, timeout=30: self.feeds.get(url, (404, b"")))
        p.start()
        self.addCleanup(p.stop)
        d = mock.patch.object(calendars, "_today", return_value=TODAY)
        d.start()
        self.addCleanup(d.stop)

    def test_add_list_and_secret(self):
        r = self.c.post("/api/calendars", json={"name": "Outlook", "url": self.URL, "color": "blue"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        cal = r.get_json()["calendars"][0]
        self.assertEqual((cal["name"], cal["host"]), ("Outlook", "outlook.office365.com"))
        self.assertNotIn("url", cal)
        self.assertGreater(cal["count"], 10)
        state = self.c.get("/api/state", headers=self.h).get_data(as_text=True)
        self.assertNotIn("secret123", state)
        raw = json.dumps(config.load())
        if calendars.secrets._available():
            self.assertNotIn("secret123", raw)  # DPAPI-encrypted on disk
        ev = self.c.get("/api/calendar/events?from=2026-11-30&to=2026-12-07", headers=self.h).get_json()
        titles = [e["title"] for e in ev["events"]]
        self.assertIn("DEMO Daily", titles)
        self.assertIn("DEMO Daily (moved)", titles)
        self.assertNotIn("Annual leave", titles)
        self.assertFalse(ev["fetching"])  # just fetched: not stale

    def test_wrong_link_not_saved(self):
        r = self.c.post("/api/calendars", json={"name": "X", "url": "https://outlook.office365.com/owa/calendar/x/calendar.ics"}, headers=self.h)
        self.assertEqual(r.status_code, 400)
        self.assertIn("no longer works", r.get_json()["error"])
        self.feeds["https://example.com/page.ics"] = (200, b"<html>login</html>")
        r = self.c.post("/api/calendars", json={"name": "X", "url": "https://example.com/page.ics"}, headers=self.h)
        self.assertIn("did not return a calendar", r.get_json()["error"])
        self.assertEqual(config.load()["calendars"], [])

    def test_hide_rename_remove_and_refresh_error(self):
        cid = self.c.post("/api/calendars", json={"name": "Outlook", "url": self.URL}, headers=self.h).get_json()["id"]
        g = self.c.post("/api/calendars", json={"name": "Google", "url": "https://calendar.google.com/x/basic.ics", "color": "green"},
                        headers=self.h).get_json()["id"]
        r = self.c.patch(f"/api/calendars/{cid}", json={"hidden": True, "name": "Work"}, headers=self.h).get_json()
        self.assertEqual([(c["name"], c["hidden"]) for c in r["calendars"]], [("Work", True), ("Google", False)])
        ev = self.c.get("/api/calendar/events?from=2026-11-30&to=2026-12-07", headers=self.h).get_json()["events"]
        self.assertEqual({e["cal_id"] for e in ev}, {g})
        self.feeds.pop("https://calendar.google.com/x/basic.ics")  # the link was reset in Google
        calendars.sync_now(force=True)
        gcal = next(c for c in calendars.status()["calendars"] if c["id"] == g)
        self.assertIn("no longer works", gcal["last_error"])
        ev = self.c.get("/api/calendar/events?from=2026-11-30&to=2026-12-07", headers=self.h).get_json()["events"]
        self.assertTrue(ev)  # old events stay until a fetch works again
        self.c.delete(f"/api/calendars/{g}", headers=self.h)
        self.c.patch(f"/api/calendars/{cid}", json={"hidden": False}, headers=self.h)
        ev = self.c.get("/api/calendar/events?from=2026-11-30&to=2026-12-07", headers=self.h).get_json()["events"]
        self.assertEqual({e["cal_id"] for e in ev}, {cid})
        self.assertEqual(self.c.patch("/api/calendars/nope", json={"name": "x"}, headers=self.h).status_code, 404)


if __name__ == "__main__":
    unittest.main()
