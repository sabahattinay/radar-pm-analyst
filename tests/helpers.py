"""Test helpers: isolated PREFLIGHT_HOME and a fake Jira behind jira._http."""
import atexit
import base64
import json
import os
import shutil
import tempfile
import urllib.parse

if os.environ.get("PREFLIGHT_KEEP_HOME") == "1":  # tools/demo_server.py chooses its own home
    _home = os.environ["PREFLIGHT_HOME"]
else:
    _root = os.environ.get("PREFLIGHT_TEST_TMP") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".test-tmp")
    os.makedirs(_root, exist_ok=True)
    _home = tempfile.mkdtemp(prefix="home-", dir=_root)
    os.environ["PREFLIGHT_HOME"] = _home
    atexit.register(shutil.rmtree, _root, True)

import preflight  # noqa: E402
from preflight import config, jira, store  # noqa: E402


def reset():
    """Fresh database and config for each test."""
    for name in ("preflight.db", "config.json", "config.json.bak", "external-changes.json"):
        path = os.path.join(_home, name)
        if os.path.exists(path):
            os.remove(path)
    store._ready.clear()


def raw_issue(key, summary="Özet", status="In Progress", cat="indeterminate", sprint=None, closed=(), updated="2026-11-27T10:00:00.000+0300", itype="Story"):
    return {"key": key, "fields": {
        "summary": summary, "issuetype": {"name": itype},
        "status": {"name": status, "statusCategory": {"key": cat}},
        "priority": {"name": "Medium"}, "assignee": {"displayName": "Ali Kaya"},
        "reporter": {"displayName": "John Smith"}, "created": "2026-11-01T09:00:00.000+0300",
        "updated": updated, "resolution": None, "labels": ["partner"], "fixVersions": [{"name": "3.42"}],
        "sprint": sprint, "closedSprints": list(closed), "project": {"key": key.split("-")[0]},
    }}


class FakeJira:
    """Routes GET calls by path; records every call.

    auth="server": Jira Server/DC (Bearer PAT, /rest/api/2/search with startAt/total).
    auth="cloud":  Jira Cloud (Basic e-mail:API token, /rest/api/2/search is gone (410), /rest/api/2/search/jql
                   pages with nextPageToken and has no total, /myself has accountId instead of name).
    """

    def __init__(self, boards=None, sprints=None, token="secret", auth="server", email="analyst@example.com"):
        self.boards = boards or {}       # id -> {"name":..., "project":..., "issues":[raw...]}
        self.sprints = sprints or {}     # id -> [sprint dicts]
        self.token = token
        self.auth = auth
        self.email = email
        self.base_url = "https://acme.atlassian.net" if auth == "cloud" else "https://jira.example.com"
        self.calls = []
        self.single = {}                 # key -> raw issue for /rest/api/2/issue/<key>
        self.search_issues = []          # what /rest/api/2/search returns for any valid jql
        self.filters = {}                # board id -> {"id": "...", "name": ..., "jql": ...}

    def __call__(self, method, url, headers, timeout=30):
        assert method == "GET", "Preflight must never write to Jira"
        parsed = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        path = parsed.path
        self.calls.append((path, q))
        assert url.startswith(self.base_url + "/"), url
        if headers.get("Authorization") != self.expected_auth():
            return 401, json.dumps({"errorMessages": ["unauthorized"]})
        if path == "/rest/api/2/myself":
            if self.auth == "cloud":
                return 200, json.dumps({"accountId": "5b10ac8d82e05b22cc7d4ef5", "emailAddress": self.email,
                                        "displayName": "Jane Doe"})
            return 200, json.dumps({"name": "jane.doe", "displayName": "Jane Doe"})
        if path == "/rest/api/2/field":
            return 200, json.dumps([{"id": "customfield_10104", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}])
        if path.startswith("/rest/api/2/issue/"):
            key = urllib.parse.unquote(path.rsplit("/", 1)[1])
            if key in self.single:
                return 200, json.dumps(self.single[key])
            return 404, json.dumps({"errorMessages": ["Issue Does Not Exist"]})
        if path in ("/rest/api/2/search", "/rest/api/2/search/jql"):
            if (path == "/rest/api/2/search") == (self.auth == "cloud"):
                return 410 if self.auth == "cloud" else 404, json.dumps({"errorMessages": ["Not available on this Jira"]})
            if "INVALID" in q.get("jql", ""):
                return 400, json.dumps({"errorMessages": ["Error in the JQL Query: 'INVALID' is not valid"]})
            pool = self.search_issues
            for needle, issues in getattr(self, "search_routes", []):
                if needle in q.get("jql", ""):
                    pool = issues
                    break
            if self.auth == "cloud":
                start = int(q.get("nextPageToken") or 0)
                size = min(int(q.get("maxResults", 50)), getattr(self, "cloud_page_cap", 100))
                page = pool[start:start + size]
                if q.get("fields") == "id":
                    page = [{"id": str(i)} for i in range(start, start + len(page))]
                out = {"issues": page, "isLast": start + size >= len(pool)}
                if not out["isLast"]:
                    out["nextPageToken"] = str(start + size)
                return 200, json.dumps(out)
            start, size = int(q.get("startAt", 0)), int(q.get("maxResults", 50))
            page = pool[start:start + size] if size else []
            return 200, json.dumps({"startAt": start, "maxResults": size, "total": len(pool), "issues": page})
        if path.startswith("/rest/api/2/filter/"):
            fid = path.rsplit("/", 1)[1]
            for f in self.filters.values():
                if f["id"] == fid:
                    return 200, json.dumps({"id": fid, "name": f["name"], "jql": f["jql"]})
            return 403, json.dumps({"errorMessages": ["not shared"]})
        parts = path.split("/")
        if path.startswith("/rest/agile/1.0/board/"):
            bid = int(parts[5])
            board = self.boards.get(bid)
            if not board:
                return 404, "{}"
            if len(parts) == 6:
                return 200, json.dumps({"id": bid, "name": board["name"], "type": board.get("type", "scrum"),
                                        "location": {"projectKey": board["project"]}})
            if parts[6] == "configuration":
                f = self.filters.get(bid)
                return 200, json.dumps({"id": bid, "filter": {"id": f["id"]} if f else {"id": "999"}})
            if parts[6] == "sprint":
                if board.get("type") == "kanban":
                    return 400, json.dumps({"errorMessages": ["The board does not support sprints"]})
                return 200, json.dumps({"isLast": True, "values": self.sprints.get(bid, [])})
            if parts[6] == "issue":
                start, size = int(q.get("startAt", 0)), int(q.get("maxResults", 50))
                issues = board["issues"]
                page = issues[start:start + size]
                return 200, json.dumps({"startAt": start, "maxResults": size, "total": len(issues), "issues": page})
        return 404, "{}"

    def expected_auth(self):
        if self.auth == "cloud":
            return "Basic " + base64.b64encode(f"{self.email}:{self.token}".encode()).decode()
        return "Bearer " + self.token


def install_fake(fake):
    """Point the app at the fake Jira: address, connection type, e-mail and token as a user would enter them."""
    jira._http = fake

    def fn(cfg):
        cfg["jira"]["base_url"] = fake.base_url
        cfg["jira"]["auth"] = fake.auth
        cfg["jira"]["email"] = fake.email if fake.auth == "cloud" else ""
    config.update(fn)
    config.set_token(fake.token)
    return fake
