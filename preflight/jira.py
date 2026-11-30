"""Read-only client for Jira.

Two connection types:
- "server": Jira Server / Data Center with a personal access token (Bearer).
- "cloud":  Jira Cloud (*.atlassian.net) with the account e-mail and an API token (Basic).

Both use REST API v2 (plain-text descriptions and comments) and the Agile 1.0 board API. The only path
that differs is JQL search: Cloud removed /rest/api/2/search and offers /rest/api/2/search/jql, which
pages with nextPageToken and gives no total.

Only GET requests are made: the app never writes to Jira.
"""
import base64
import html
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

ISSUE_FIELDS = ["summary", "issuetype", "status", "priority", "assignee", "reporter", "created", "updated",
                "resolution", "labels", "fixVersions", "sprint", "closedSprints", "parent", "project",
                "description", "subtasks"]

PAGE = 100
CLOUD_COUNT_PAGES = 5    # Cloud has no total: counting a JQL reads ids, at most this many pages
CLOUD_ID_PAGE = 5000     # ids per page when counting on Cloud (Jira may return fewer)
AUTH_TYPES = ("server", "cloud")


class JiraError(Exception):
    pass


# Called after every Jira request: on_call(purpose, kind, status, nbytes, ms). Set by the sync layer
# (it writes the usage table); None in plain unit use.
on_call = None


def kind_of(path):
    """What a request was for, in words the analyst understands."""
    if path.startswith("/rest/agile/1.0/board/"):
        tail = path.split("/")[6:] if len(path.split("/")) > 6 else []
        if not tail:
            return "Board info"
        return {"issue": "Issue list (board)", "sprint": "Sprint list",
                "configuration": "Board filter"}.get(tail[0], "Board")
    if path.startswith("/rest/api/2/filter/"):
        return "Board filter"
    if path in ("/rest/api/2/search", "/rest/api/2/search/jql"):
        return "Search (JQL)"
    if path.startswith("/rest/api/2/issue/"):
        return "Issue details"
    if path == "/rest/api/2/field":
        return "Field list"
    if path == "/rest/api/2/myself":
        return "Connection test"
    return "Other"


def _http(method, url, headers, timeout=30):
    """Single HTTP call; replaced in tests. Returns (status, body_text)."""
    req = urllib.request.Request(url, method=method, headers=headers)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def board_id_from(text):
    """Accept a board link (…rapidView=123, …/boards/123) or a bare number."""
    text = (text or "").strip()
    if text.isdigit():
        return int(text)
    for pattern in (r"rapidView=(\d+)", r"/boards?/(\d+)"):
        m = re.search(pattern, text)
        if m:
            return int(m.group(1))
    return None


def is_cloud_url(url):
    """True for a Jira Cloud site address (https://<site>.atlassian.net)."""
    host = urllib.parse.urlparse((url or "").strip()).hostname or ""
    return host.endswith(".atlassian.net")


class Jira:
    def __init__(self, base_url, token, purpose="Other", auth="server", email=""):
        self.base = (base_url or "").rstrip("/")
        self.token = token or ""
        self.purpose = purpose
        self.auth = auth if auth in AUTH_TYPES else "server"
        self.email = (email or "").strip()
        self.calls = 0     # requests made through this client
        self.bytes = 0     # response bytes received
        if not self.base:
            raise JiraError("No Jira address set. Enter it on the Settings screen.")
        if self.cloud and not self.email:
            raise JiraError("No e-mail entered for Jira Cloud. Enter it on the Settings screen.")
        if not self.token:
            what = "API token" if self.cloud else "token"
            raise JiraError(f"No Jira {what} entered. Enter it on the Settings screen.")

    @property
    def cloud(self):
        return self.auth == "cloud"

    def _auth_header(self):
        if self.cloud:
            pair = (self.email + ":" + self.token).encode("utf-8")
            return "Basic " + base64.b64encode(pair).decode("ascii")
        return "Bearer " + self.token

    def get(self, path, params=None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        headers = {"Authorization": self._auth_header(), "Accept": "application/json"}
        started = time.monotonic()
        try:
            status, body = _http("GET", url, headers)
        except (urllib.error.URLError, OSError) as e:
            self._count(path, 0, 0, started)
            raise JiraError(f"Could not reach Jira: {getattr(e, 'reason', e)}")
        self._count(path, status, len((body or "").encode("utf-8")), started)
        if status == 401:
            if self.cloud:
                raise JiraError("The e-mail or API token is wrong, or the token has expired (401).")
            raise JiraError("The Jira token is invalid or has expired (401).")
        if status == 403:
            raise JiraError("You have no Jira permission for this (403).")
        if status == 404:
            raise JiraError("Not found in Jira (404).")
        if status == 429:
            raise JiraError("Jira is limiting requests right now (429). Try again in a minute.")
        if status >= 400:
            raise JiraError(f"Jira returned an error ({status}): {_message(body)}")
        try:
            return json.loads(body) if body else {}
        except ValueError:
            raise JiraError("Unexpected response from Jira (it may be a sign-in page).")

    def _count(self, path, status, nbytes, started):
        self.calls += 1
        self.bytes += nbytes
        if on_call:
            try:
                on_call(self.purpose, kind_of(path), status, nbytes, int((time.monotonic() - started) * 1000))
            except Exception:  # counting must never break a sync
                pass

    # ---- calls

    def myself(self):
        return self.get("/rest/api/2/myself")

    def board(self, board_id):
        b = self.get(f"/rest/agile/1.0/board/{board_id}")
        project = (b.get("location") or {}).get("projectKey") or ""
        return {"id": b.get("id"), "name": b.get("name") or str(board_id), "type": b.get("type") or "",
                "project": project}

    def board_sprints(self, board_id):
        """All sprints of a scrum board; kanban boards have none (Jira answers 400)."""
        out, start = [], 0
        while True:
            try:
                data = self.get(f"/rest/agile/1.0/board/{board_id}/sprint", {"startAt": start, "maxResults": 50})
            except JiraError as e:
                if "(400)" in str(e):
                    return []
                raise
            out.extend(data.get("values") or [])
            if data.get("isLast", True) or not data.get("values"):
                return out
            start += len(data["values"])

    def board_issues(self, board_id, jql=None, progress=None, fields=None):
        """Every issue on the board matching jql (all pages)."""
        out, start = [], 0
        while True:
            data = self.get(f"/rest/agile/1.0/board/{board_id}/issue",
                            {"jql": jql or None, "fields": fields or ",".join(ISSUE_FIELDS),
                             "startAt": start, "maxResults": PAGE})
            issues = data.get("issues") or []
            out.extend(issues)
            total = data.get("total") or len(out)
            if progress:
                progress(len(out), total)
            if not issues or len(out) >= total:
                return out
            start += len(issues)

    def board_filter(self, board_id):
        """JQL of the saved filter behind a board ('' when it cannot be read, e.g. not shared)."""
        try:
            conf = self.get(f"/rest/agile/1.0/board/{board_id}/configuration")
            fid = (conf.get("filter") or {}).get("id")
            if not fid:
                return {"name": "", "jql": ""}
            f = self.get(f"/rest/api/2/filter/{fid}")
            return {"name": f.get("name") or "", "jql": f.get("jql") or ""}
        except JiraError:
            return {"name": "", "jql": ""}

    def search(self, jql, extra_fields=(), progress=None, limit=None, fields=None):
        """Every issue matching jql through the core search API (all pages). Returns (issues, total)."""
        fields = fields or ",".join(ISSUE_FIELDS + [f for f in extra_fields if f])
        if self.cloud:
            return self._search_cloud(jql, fields, progress, limit)
        out, start = [], 0
        while True:
            data = self.get("/rest/api/2/search", {"jql": jql, "fields": fields, "startAt": start,
                                                   "maxResults": PAGE if limit is None else limit})
            issues = data.get("issues") or []
            out.extend(issues)
            total = data.get("total") or 0
            if progress:
                progress(len(out), total)
            if limit is not None or not issues or len(out) >= total:
                return out, total
            start += len(issues)

    def _search_cloud(self, jql, fields, progress=None, limit=None):
        """Cloud search (/rest/api/2/search/jql): token paging, no total; total = issues read."""
        out, token = [], None
        while True:
            data = self.get("/rest/api/2/search/jql", {"jql": jql, "fields": fields, "nextPageToken": token,
                                                       "maxResults": PAGE if limit is None else max(1, limit)})
            issues = data.get("issues") or []
            out.extend(issues)
            token = data.get("nextPageToken")
            last = data.get("isLast", not token) or not token or not issues
            if progress:
                progress(len(out), len(out) if last else f"{len(out)}+")
            if limit is not None:
                return out[:limit], len(out[:limit])
            if last:
                return out, len(out)

    def count(self, jql):
        """Validate jql and return how many issues match.

        Server/DC answers with a total (no issue data transferred). Cloud has no total: ids are read
        page by page, at most CLOUD_COUNT_PAGES pages; beyond that the number is a lower bound."""
        if not self.cloud:
            return self.search(jql, limit=0)[1]
        n, token = 0, None
        for _ in range(CLOUD_COUNT_PAGES):
            data = self.get("/rest/api/2/search/jql", {"jql": jql, "fields": "id", "nextPageToken": token,
                                                       "maxResults": CLOUD_ID_PAGE})
            n += len(data.get("issues") or [])
            token = data.get("nextPageToken")
            if data.get("isLast", not token) or not token:
                break
        return n

    def issue(self, key, extra_fields=()):
        fields = ISSUE_FIELDS + [f for f in extra_fields if f]
        return self.get(f"/rest/api/2/issue/{urllib.parse.quote(key)}", {"fields": ",".join(fields)})

    def sprint_field_id(self):
        """Custom field id of 'Sprint' (used when reading single issues through the core API)."""
        for f in self.get("/rest/api/2/field") or []:
            schema = f.get("schema") or {}
            if schema.get("custom") == "com.pyxis.greenhopper.jira:gh-sprint":
                return f.get("id")
        return None


_ORDER_BY = re.compile(r"\s+ORDER\s+BY\s+.*$", re.IGNORECASE | re.DOTALL)


def with_window(jql, window):
    """'(user jql) AND <window>' with any ORDER BY dropped (it is not allowed inside parentheses)."""
    base = _ORDER_BY.sub("", (jql or "").strip())
    if not window:
        return base
    return f"({base}) AND {window}" if base else window


def _message(body):
    try:
        data = json.loads(body)
        msgs = data.get("errorMessages") or list((data.get("errors") or {}).values())
        if msgs:
            return "; ".join(str(m) for m in msgs)[:300]
    except ValueError:
        pass
    return (body or "")[:200]


def _name(person):
    return (person or {}).get("displayName") or ""


_SPRINT_TEXT = re.compile(r"name=([^,\]]+)")


def _sprint_names(value):
    """Sprint values come as dicts (agile API) or legacy strings ('...[id=1,name=Sprint 8,...]')."""
    out = []
    for v in value or []:
        if isinstance(v, dict) and v.get("name"):
            out.append(v["name"])
        elif isinstance(v, str):
            m = _SPRINT_TEXT.search(v)
            if m:
                out.append(m.group(1))
    return out


def normalize(raw, board=None, sprint_field=None):
    """Jira issue JSON -> flat dict for store.upsert_issues."""
    f = raw.get("fields") or {}
    current = f.get("sprint")
    closed = f.get("closedSprints") or []
    names = _sprint_names(closed)
    if current:
        names += _sprint_names([current])
    if sprint_field and f.get(sprint_field):
        for n in _sprint_names(f.get(sprint_field)):
            if n not in names:
                names.append(n)
    seen, ordered = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            ordered.append(n)
    status = f.get("status") or {}
    key = raw.get("key") or ""
    return {
        "key": key,
        "project": (f.get("project") or {}).get("key") or key.split("-")[0],
        "board_id": (board or {}).get("id"),
        "board": (board or {}).get("name"),
        "summary": clean_summary(f.get("summary")),
        "type": (f.get("issuetype") or {}).get("name") or "",
        "status": status.get("name") or "",
        "status_cat": (status.get("statusCategory") or {}).get("key") or "",
        "priority": (f.get("priority") or {}).get("name") or "",
        "assignee": _name(f.get("assignee")),
        "reporter": _name(f.get("reporter")),
        "sprint": (current or {}).get("name") if isinstance(current, dict) else (ordered[-1] if ordered else ""),
        "sprints": ordered,
        "created": f.get("created") or "",
        "updated": f.get("updated") or "",
        "resolution": (f.get("resolution") or {}).get("name") or "",
        "jira_labels": f.get("labels") or [],
        "fix_versions": [v.get("name") for v in f.get("fixVersions") or [] if v.get("name")],
        "parent": (f.get("parent") or {}).get("key") or "",
        "description": f.get("description") or "",
        "subtasks": [subtask(x) for x in f.get("subtasks") or [] if x.get("key")],
    }


def clean_summary(text):
    """Some summaries arrive with HTML entities typed in (LOAD&amp;TRIM); show the plain text. The UI
    escapes everything again when it renders, so this cannot inject markup."""
    return html.unescape(text or "")


def subtask(raw):
    """A sub-task as listed under its parent (or read through search): key, type, status, summary."""
    f = raw.get("fields") or {}
    st = f.get("status") or {}
    out = {"key": raw.get("key") or "", "summary": clean_summary(f.get("summary")),
           "type": (f.get("issuetype") or {}).get("name") or "", "status": st.get("name") or "",
           "status_cat": (st.get("statusCategory") or {}).get("key") or ""}
    if "assignee" in f:
        out["assignee"] = _name(f.get("assignee"))
    return out


def quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def and_jql(*parts):
    """Join JQL clauses with AND, skipping empty ones."""
    parts = [p for p in parts if p]
    return " AND ".join(parts) if parts else None


def details(raw):
    """Comments and attachments of a /rest/api/2/issue response."""
    f = raw.get("fields") or {}
    c = f.get("comment") or {}
    comments = [{"id": x.get("id"), "author": _name(x.get("author")), "body": x.get("body") or "",
                 "created": x.get("created") or "", "updated": x.get("updated") or ""}
                for x in c.get("comments") or [] if x.get("id")]
    attachments = [{"id": a.get("id"), "filename": a.get("filename") or "", "size": a.get("size") or 0,
                    "mime": a.get("mimeType") or "", "author": _name(a.get("author")),
                    "created": a.get("created") or "", "url": a.get("content") or ""}
                   for a in f.get("attachment") or [] if a.get("id")]
    return {"comments": comments, "attachments": attachments,
            "comment_total": c.get("total", len(comments)), "description": f.get("description") or ""}
