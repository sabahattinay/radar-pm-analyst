"""Flask app: JSON API under /api, package report pages and the static web UI."""
import json
import os
import re
import secrets as pysecrets
import time

from flask import Flask, Response, abort, jsonify, request, send_from_directory

import logging
import threading

from . import APP_ID, APP_NAME, BASE_DIR, VERSION, calendars, codetrace, config, followups, jira, local_items, notes, notify, reminders, report, store, sync, tasks

WEB_DIR = os.path.join(BASE_DIR, "web")
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # pasted images / big pages
state = {}  # launcher puts the native window here

# Per-run secret: every /api call (reads too) must carry it, so other programs or users on the same
# machine cannot read Jira content through the local server. It is injected into index.html only.
API_KEY = pysecrets.token_urlsafe(32)
OPEN_PATHS = {"/api/health", "/api/focus"}  # launcher: single-instance check / bring window forward

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")


class BadRequest(Exception):
    pass


@app.errorhandler(tasks.DuplicateKey)
def _duplicate(e):
    return jsonify(error=str(e), task_id=e.task_id, key=e.key), 409


@app.errorhandler(BadRequest)
@app.errorhandler(ValueError)
@app.errorhandler(jira.JiraError)
@app.errorhandler(calendars.CalendarError)
def _bad(e):
    return jsonify(error=str(e)), 400


@app.before_request
def _guard():
    """Only this machine may talk to the API; writes need the custom header (blocks cross-site forms)."""
    host = (request.host or "").split(":")[0]
    if host not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-PF") != "1":
        abort(403)
    path = request.path
    if path.startswith("/api/") and path not in OPEN_PATHS:
        if not pysecrets.compare_digest(request.headers.get("X-PF-Key", ""), API_KEY):
            abort(403)
    elif path.startswith(("/report/", "/export/", "/notes-img/")):  # no custom header possible: key in the URL
        if not pysecrets.compare_digest(request.args.get("k", ""), API_KEY):
            abort(403)


@app.after_request
def _headers(resp):
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def body():
    return request.get_json(silent=True) or {}


def keys_from(data):
    keys = data.get("keys") or []
    if isinstance(keys, str):
        keys = [keys]
    out = []
    for k in keys:
        k = str(k).strip().upper()
        if not KEY_RE.match(k):
            raise BadRequest(f"Invalid Jira key: {k}")
        out.append(k)
    return out


def check_key(key):
    key = key.upper()
    if not KEY_RE.match(key):
        raise BadRequest(f"Invalid Jira key: {key}")
    return key


# ---------------------------------------------------------------- app

@app.get("/api/health")
def health():
    return jsonify(app=APP_ID, version=VERSION)


@app.post("/api/focus")
def focus():
    win = state.get("window")
    data = request.get_json(silent=True) or {}
    view = data.get("view")
    if win:
        try:
            win.restore()
            win.show()
            if data.get("raise"):  # pomodoro time is up: Windows lets only the active app take the foreground,
                win.on_top = True  # so the window is put on top for a moment instead
                win.on_top = False
            if view in ("notes", "tasks", "issues", "packages", "calendar", "followups", "settings"):
                win.evaluate_js(f"window.pfGo && window.pfGo('{view}')")
        except Exception:
            pass
    return jsonify(ok=bool(win))


@app.post("/api/heartbeat")
def heartbeat():
    state["last_heartbeat"] = time.time()
    return jsonify(ok=True)


# writes of the AI agent bridge (separate process): the window polls this and refreshes the touched screens
@app.get("/api/external")
def external():
    return jsonify(areas=store.external_changes())


@app.get("/api/state")
def get_state():
    return jsonify(version=VERSION, config=config.public(), tags=store.list_tags(),
                   packages=store.list_packages(), sprints=store.sprints(), sync=sync.status(),
                   colors=store.TAG_COLORS, envs=store.ENVS, tasks_open=tasks.open_count(),
                   projects=tasks.list_projects(include_archived=False),
                   changes_new=store.changes_since(config.load().get("changes_seen", "")), reminders=reminders.counts(),
                   local=local_items.options(), followups=_fu_counts())


# ---------------------------------------------------------------- settings / Jira

@app.post("/api/settings")
def save_settings():
    data = body()
    if "token" in data:
        config.set_token(data["token"])  # '' keeps, None removes

    def fn(cfg):
        j = data.get("jira") or {}
        if "base_url" in j:
            url = (j["base_url"] or "").strip().rstrip("/")
            if url and not re.match(r"^https?://", url):
                raise BadRequest("The Jira address must start with http:// or https://.")
            cfg["jira"]["base_url"] = url
        if "auth" in j:
            if j["auth"] not in jira.AUTH_TYPES:
                raise BadRequest("Unknown Jira connection type.")
            cfg["jira"]["auth"] = j["auth"]
        if "email" in j:
            email = (j["email"] or "").strip()
            if email and (len(email) > 200 or not re.match(r"^[^@\s]+@[^@\s]+$", email)):
                raise BadRequest("Enter a valid e-mail address for Jira Cloud.")
            cfg["jira"]["email"] = email
        if "first_sync_days" in j:
            try:
                cfg["jira"]["first_sync_days"] = max(0, int(j["first_sync_days"]))
            except (TypeError, ValueError):
                raise BadRequest("The number of days must be a whole number.")
        if data.get("theme") in ("dark", "light"):  # older pages: the sun/moon button
            cfg["appearance"]["mode"] = data["theme"]
        if "appearance" in data:
            try:
                cfg["appearance"].update(config.check_appearance(data["appearance"]))
            except ValueError as e:
                raise BadRequest(str(e))
        if cfg["appearance"]["mode"] in ("dark", "light"):
            cfg["theme"] = cfg["appearance"]["mode"]
        if "views" in data:
            views = data["views"]
            ok = isinstance(views, list) and len(views) <= 100 and all(
                isinstance(v, dict) and isinstance(v.get("name"), str) and 0 < len(v["name"].strip()) <= 80
                and isinstance(v.get("filter"), dict) for v in views)
            if not ok or len(json.dumps(views)) > 50_000:
                raise BadRequest("Invalid view list.")
            cfg["views"] = [{"name": v["name"].strip(), "filter": v["filter"]} for v in views]
        if "hide_rules" in data:
            cfg["hide_rules"] = _check_rules(data["hide_rules"])
        if "hidden_types" in data:
            ht = data["hidden_types"]
            if not isinstance(ht, list) or not all(isinstance(x, str) for x in ht):
                raise BadRequest("Hidden types must be a list.")
            cfg["hidden_types"] = sorted(set(x.strip() for x in ht if x.strip()))
        if "pomodoro" in data:
            cfg["pomodoro"].update(config.check_pomodoro(data["pomodoro"]))
        if "task_project_rules" in data:
            cfg["task_project_rules"] = config.check_project_rules(data["task_project_rules"])
        if "task_goal" in data:
            try:
                cfg["task_goal"].update(config.check_task_goal(data["task_goal"]))
            except ValueError as e:
                raise BadRequest(str(e))
        if "code_repos" in data:
            cfg["code_repos"] = codetrace.check_repos(data["code_repos"])
        if "code_days" in data:
            cfg["code_days"] = codetrace.check_days(data["code_days"])
    cfg = config.update(fn)
    if "hide_rules" in data:  # issues a new rule hides leave the cache now, not only at the next sync
        store.prune_hidden((), cfg["hide_rules"])
    return jsonify(config=config.public())


def _check_rules(rules):
    if not isinstance(rules, list) or len(rules) > 100:
        raise BadRequest("Invalid hide rules.")
    out, seen = [], set()
    for r in rules:
        if not isinstance(r, dict) or r.get("field") not in store.HIDE_FIELDS or not isinstance(r.get("value"), str):
            raise BadRequest("Invalid hide rule.")
        v = r["value"].strip()
        if not v or len(v) > 200 or '"' in v or "\\" in v:
            raise BadRequest("A hide rule needs a value (no quotes).")
        if (r["field"], v.lower()) not in seen:
            seen.add((r["field"], v.lower()))
            out.append({"field": r["field"], "value": v})
    return out


@app.post("/api/hidden")
def hidden_issues():
    """Hide issues from Radar one by one ({"hide": [{"key", "summary"}]}) or take them back ({"unhide": [keys]}).
    Hidden issues leave the cache now and are dropped from every sync; unhidden ones are read again at the next."""
    data = body()
    hide, unhide = data.get("hide") or [], data.get("unhide") or []
    if not isinstance(hide, list) or not isinstance(unhide, list) or len(hide) + len(unhide) > 1000:
        raise BadRequest("Invalid request.")
    items = []
    for h in hide:
        if not isinstance(h, dict):
            raise BadRequest("Invalid request.")
        k = check_key(str(h.get("key") or ""))
        if local_items.is_local(k):
            raise BadRequest(f"{k} is one of your own items; delete it instead.")
        items.append({"key": k, "summary": str(h.get("summary") or "")[:300], "at": store.now()[:16]})
    back = [check_key(str(k)) for k in unhide]

    def fn(cfg):
        cur = {h["key"]: h for h in cfg.get("hidden_keys") or [] if h.get("key")}
        refetch = set(cfg.get("refetch_keys") or [])
        for k in back:
            if cur.pop(k, None):
                refetch.add(k)
        for h in items:
            cur.setdefault(h["key"], h)
            refetch.discard(h["key"])
        if len(cur) > 5000:
            raise BadRequest("At most 5,000 hidden issues.")
        cfg["hidden_keys"] = sorted(cur.values(), key=lambda h: (h.get("at") or "", h["key"]), reverse=True)
        cfg["refetch_keys"] = sorted(refetch)
    config.update(fn)
    keys = [h["key"] for h in items]
    kept = store.hidden_with_data(keys)
    removed = store.prune_hidden(keys, ())
    return jsonify(config=config.public(), removed=removed, kept=kept)


@app.post("/api/jira/test")
def jira_test():
    me = _remember_me(sync.client(purpose="Settings").myself())
    return jsonify(ok=True, name=me["display"], user=me["name"])


def _remember_me(me):
    """The Jira user behind the token (for Issues › "Reported by me"); kept in config so it is read only once."""
    # Server/DC answers with a user name; Cloud has no user names (accountId + e-mail instead)
    user = me.get("name") or me.get("emailAddress") or me.get("accountId") or ""
    out = {"name": user, "display": me.get("displayName") or user}
    config.update(lambda c: c["jira"].update(me=out))
    return out


@app.get("/api/jira/me")
def jira_me():
    me = config.load()["jira"].get("me") or {}
    if not me.get("display"):
        me = _remember_me(sync.client(purpose="Reported by me").myself())  # one request, the first time only
    return jsonify(me=me)


@app.post("/api/boards")
def add_board():
    data = body()
    bid = jira.board_id_from(str(data.get("link", "")))
    if not bid:
        raise BadRequest("Could not read a number from the board link. Paste the address of the board page (…rapidView=123).")
    if any(b["id"] == bid for b in config.load()["boards"]):
        raise BadRequest("This board is already added.")
    api = sync.client(purpose="Settings")
    info = api.board(bid)
    flt = api.board_filter(bid)

    def fn(cfg):
        cfg["boards"].append({"id": bid, "name": info["name"], "project": info["project"],
                              "type": info["type"], "filter_name": flt["name"], "filter_jql": flt["jql"],
                              "last_sync": ""})
    cfg = config.update(fn)
    return jsonify(config=config.public(cfg), board=info)


@app.delete("/api/boards/<int:bid>")
def remove_board(bid):
    def fn(cfg):
        cfg["boards"] = [b for b in cfg["boards"] if b["id"] != bid]
    cfg = config.update(fn)
    store.forget_source(f"board:{bid}")
    return jsonify(config=config.public(cfg))


@app.post("/api/jql")
def add_jql():
    d = body()
    jql = (d.get("jql") or "").strip()
    name = (d.get("name") or "").strip() or jql[:40]
    if not jql:
        raise BadRequest("JQL cannot be empty.")
    total = sync.client(purpose="Settings").count(jira.with_window(jql, None))  # Jira validates the query
    sid = "q" + str(int(time.time() * 1000))

    def fn(cfg):
        cfg.setdefault("jql_sources", []).append({"id": sid, "name": name, "jql": jql, "last_sync": ""})
    cfg = config.update(fn)
    return jsonify(config=config.public(cfg), total=total)


@app.post("/api/jql/test")
def test_jql():
    jql = (body().get("jql") or "").strip()
    if not jql:
        raise BadRequest("JQL cannot be empty.")
    return jsonify(total=sync.client(purpose="Settings").count(jira.with_window(jql, None)))


@app.delete("/api/jql/<sid>")
def remove_jql(sid):
    def fn(cfg):
        cfg["jql_sources"] = [s for s in cfg.get("jql_sources") or [] if s["id"] != sid]
    cfg = config.update(fn)
    store.forget_source(f"jql:{sid}")
    return jsonify(config=config.public(cfg))


@app.post("/api/sync")
def start_sync():
    data = body()
    if not sync.run(full=bool(data.get("full"))):
        raise BadRequest("A sync is already running.")
    return jsonify(sync=sync.status())


@app.get("/api/sync")
def sync_status():
    return jsonify(sync=sync.status())


# ---------------------------------------------------------------- issues

@app.get("/api/issues")
def issues():
    raw = request.args.get("keys")
    if raw is None:
        return jsonify(issues=store.list_issues())
    keys = [k for k in (x.strip().upper() for x in raw.split(",")) if k]
    if len(keys) > 500 or not all(KEY_RE.match(k) for k in keys):
        raise BadRequest("Invalid key list.")
    return jsonify(issues=store.list_issues(keys))


@app.get("/api/issues/<key>")
def issue(key):
    key = check_key(key)
    item = store.get_issue(key)
    item["note_pages"] = notes.pages_for_key(key)
    item["followups"] = followups.for_key(key)
    return jsonify(issue=item)


@app.post("/api/issues/<key>/details")
def issue_details(key):
    """Read comments/attachments from Jira now; on failure answer with the cached copy and a warning."""
    key = check_key(key)
    if local_items.is_local(key):  # the analyst's own item: nothing to read from Jira
        return jsonify(issue=store.get_issue(key), warning="")
    warning = ""
    try:
        sync.fetch_details(key)
    except jira.JiraError as e:
        warning = str(e)
    return jsonify(issue=store.get_issue(key), warning=warning)


@app.get("/api/search")
def search():
    words = (request.args.get("q") or "").split()
    return jsonify(keys=store.search_descriptions(words[:8]))


@app.get("/api/usage")
def usage():
    return jsonify(usage=store.usage_summary())


@app.get("/api/storage")
def storage():
    st = store.storage_stats()
    st["notes"] = notes.stats()
    st["tasks"] = tasks.stats()
    return jsonify(storage=st)


# ---------------------------------------------------------------- notes

def _int(v, what):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise BadRequest(f"Invalid {what}.")


@app.get("/api/notes/tree")
def notes_tree():
    notes.ensure_default()
    return jsonify(tree=notes.tree())


@app.post("/api/notes/notebooks")
def notes_new_notebook():
    nid = notes.create_notebook(body().get("name"))
    return jsonify(id=nid, tree=notes.tree())


@app.patch("/api/notes/notebooks/<int:nid>")
def notes_rename_notebook(nid):
    d = body()
    if "name" in d:
        notes.rename_notebook(nid, d.get("name"))
    if "color" in d:
        notes.set_notebook_color(nid, d.get("color"))
    return jsonify(tree=notes.tree())


@app.post("/api/notes/order")
def notes_order():
    d = body()
    nb = d.get("notebook_id")
    notes.reorder(d.get("kind"), d.get("ids"), _int(nb, "notebook") if nb is not None else None)
    return jsonify(tree=notes.tree())


@app.delete("/api/notes/notebooks/<int:nid>")
def notes_delete_notebook(nid):
    n = notes.delete_notebook(nid)
    return jsonify(deleted=n, tree=notes.tree())


@app.post("/api/notes/sections")
def notes_new_section():
    d = body()
    sid = notes.create_section(_int(d.get("notebook_id"), "notebook"), d.get("name"))
    return jsonify(id=sid, tree=notes.tree())


@app.patch("/api/notes/sections/<int:sid>")
def notes_rename_section(sid):
    notes.rename_section(sid, body().get("name"))
    return jsonify(tree=notes.tree())


@app.delete("/api/notes/sections/<int:sid>")
def notes_delete_section(sid):
    n = notes.delete_section(sid)
    return jsonify(deleted=n, tree=notes.tree())


@app.post("/api/notes/pages")
def notes_new_page():
    d = body()
    pid = notes.create_page(_int(d.get("section_id"), "section"), d.get("title", ""))
    if d.get("html"):  # a page started from a template (sanitized like any save)
        notes.save_page(pid, d.get("title", ""), d.get("html"))
    if d.get("icon"):
        notes.set_page_look(pid, icon=d.get("icon"))
    return jsonify(id=pid, page=notes.get_page(pid))


@app.get("/api/notes/pages/<int:pid>/tasks")
def notes_page_sent(pid):
    return jsonify(sent=notes.sent_items(pid))


@app.post("/api/notes/pages/<int:pid>/tasks")
def notes_page_to_tasks(pid):
    items = body().get("items")
    if not isinstance(items, list) or len(items) > 200:
        raise BadRequest("Invalid list.")
    made = notes.send_to_tasks(pid, items)
    return jsonify(created=len(made), sent=notes.sent_items(pid), open_count=tasks.open_count())


@app.get("/api/notes/pages/<int:pid>")
def notes_page(pid):
    page = notes.get_page(pid)
    if not page:
        abort(404)
    return jsonify(page=page)


@app.put("/api/notes/pages/<int:pid>")
def notes_save_page(pid):
    d = body()
    page = notes.save_page(pid, d.get("title"), d.get("html"))
    return jsonify(page={k: page[k] for k in ("id", "title", "updated", "keys")})


@app.patch("/api/notes/pages/<int:pid>")
def notes_move_page(pid):
    d = body()
    if "section_id" in d:
        notes.move_page(pid, _int(d.get("section_id"), "section"))
    if "icon" in d or "pinned" in d:
        notes.set_page_look(pid, icon=d.get("icon"), pinned=d.get("pinned"))
    return jsonify(ok=True)


@app.delete("/api/notes/pages/<int:pid>")
def notes_delete_page(pid):
    notes.delete_page(pid)
    return jsonify(ok=True)


# ---------------------------------------------------------------- note windows (one page in its own small window)
POPOUT_MAX = 3  # each window is another WebView2 page (~30-50 MB): keep it to a few


@app.post("/api/notes/popout")
def notes_popout():
    pid = _int(body().get("page_id"), "page")
    page = notes.get_page(pid)
    if not page:
        abort(404)
    opener = state.get("open_window")  # set by the launcher when the native window runs
    if not opener:  # Edge app window / browser / tests: the page opens it with window.open
        return jsonify(mode="browser", url=f"/?note={pid}")
    wins = state.setdefault("popouts", {})
    win = wins.get(pid)
    if win:
        try:
            win.restore()
            win.show()
        except Exception:
            pass
        return jsonify(mode="window", existing=True)
    if len(wins) >= POPOUT_MAX:
        raise ValueError(f"Up to {POPOUT_MAX} note windows can be open at once. Close one first.")
    win = opener(f"{request.host_url}?note={pid}&native=1", page["title"] or "Note")
    wins[pid] = win
    try:
        win.events.closed += lambda: wins.pop(pid, None)
    except Exception:
        pass
    return jsonify(mode="window", existing=False)


@app.post("/api/notes/popout/<int:pid>/top")
def notes_popout_top(pid):
    win = state.get("popouts", {}).get(pid)
    if not win:
        return jsonify(ok=False)
    win.on_top = bool(body().get("on"))
    return jsonify(ok=True, on=win.on_top)


@app.get("/api/find")
def global_search():
    """Ctrl+K from any screen: note pages (full text) and task cards. Issues are searched in the page (already loaded).
    scope: all (8 of each) | notes (20 pages) | tasks (20 cards)."""
    q = request.args.get("q", "").strip()[:200]
    scope = request.args.get("scope") or "all"
    if len(q) < 2 or scope not in ("all", "notes", "tasks"):
        return jsonify(pages=[], tasks=[])
    n = 8 if scope == "all" else 20
    return jsonify(pages=notes.search(q, limit=n) if scope != "tasks" else [],
                   tasks=tasks.search_tasks(q, limit=n) if scope != "notes" else [])


@app.get("/api/notes/search")
def notes_search():
    return jsonify(results=notes.search(request.args.get("q", "")))


@app.post("/api/notes/images")
def notes_image():
    data = request.get_data(cache=False)
    return jsonify(image=notes.save_image(data))


@app.get("/notes-img/<name>")
def notes_image_file(name):
    path = notes.image_file(name)
    if not path:
        abort(404)
    resp = send_from_directory(os.path.dirname(path), os.path.basename(path))
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"  # file names never change
    return resp


@app.post("/api/storage/clear")
def storage_clear():
    store.clear_cache()
    return jsonify(storage=store.storage_stats())


@app.post("/api/issues/fetch")
def fetch_issue():
    keys = keys_from(body())
    if not keys:
        raise BadRequest("Enter a Jira key (e.g. DEMO-7160).")
    own = [k for k in keys if local_items.is_local(k)]
    if own:
        raise BadRequest(f"{own[0]} is one of your own items; it is not in Jira.")
    done = [sync.fetch_issue(k)["key"] for k in keys]
    return jsonify(keys=done)


# ---------------------------------------------------------------- local items (the analyst's own bugs / tasks)

@app.post("/api/local")
def local_create():
    key = local_items.create(body())
    return jsonify(key=key, issue=store.get_issue(key))


@app.patch("/api/local/<key>")
def local_update(key):
    key = check_key(key)
    local_items.update(key, body())
    return jsonify(issue=store.get_issue(key))


@app.delete("/api/local/<key>")
def local_delete(key):
    key = check_key(key)
    local_items.delete(key)
    return jsonify(ok=True, open_count=tasks.open_count())


@app.put("/api/issues/<key>/effort")
def put_effort(key):
    d = body()
    store.set_effort(check_key(key), d.get("state", "unknown"), d.get("days"), d.get("doc", ""), d.get("note", ""))
    return jsonify(issue=store.get_issue(key.upper()))


@app.post("/api/effort/bulk")
def bulk_effort():
    d = body()
    for k in keys_from(d):
        cur = store.get_issue(k)["effort"]
        store.set_effort(k, d.get("state", "unknown"), cur.get("days"), cur.get("doc", ""), cur.get("note", ""))
    return jsonify(ok=True)


@app.post("/api/issues/<key>/notes")
def add_note(key):
    store.add_note(check_key(key), body().get("text"))
    return jsonify(issue=store.get_issue(key.upper()))


@app.patch("/api/notes/<int:nid>")
def edit_note(nid):
    store.update_note(nid, body().get("text"))
    return jsonify(ok=True)


@app.delete("/api/notes/<int:nid>")
def del_note(nid):
    store.delete_note(nid)
    return jsonify(ok=True)


@app.post("/api/issues/<key>/tests")
def add_test(key):
    store.add_test(check_key(key), **body())
    return jsonify(issue=store.get_issue(key.upper()))


@app.patch("/api/tests/<int:tid>")
def edit_test(tid):
    store.update_test(tid, **body())
    return jsonify(ok=True)


@app.delete("/api/tests/<int:tid>")
def del_test(tid):
    store.delete_test(tid)
    return jsonify(ok=True)


# ---------------------------------------------------------------- tags

@app.post("/api/tags")
def new_tag():
    d = body()
    tid = store.create_tag(d.get("name"), d.get("color", "blue"))
    return jsonify(id=tid, tags=store.list_tags())


@app.patch("/api/tags/<int:tid>")
def edit_tag(tid):
    d = body()
    store.update_tag(tid, d.get("name"), d.get("color"))
    return jsonify(tags=store.list_tags())


@app.delete("/api/tags/<int:tid>")
def del_tag(tid):
    store.delete_tag(tid)
    return jsonify(tags=store.list_tags())


@app.post("/api/tags/<int:tid>/issues")
def tag_issues(tid):
    d = body()
    store.set_tag(keys_from(d), tid, d.get("on", True) is not False)
    return jsonify(ok=True)


# ---------------------------------------------------------------- what changed since the last sync

@app.get("/api/changes")
def changes():
    try:
        days = max(1, min(int(request.args.get("days", 14)), store.CHANGES_KEEP_DAYS))
    except ValueError:
        days = 14
    return jsonify(changes=store.list_changes(days), seen=config.load().get("changes_seen", ""))


@app.post("/api/changes/seen")
def changes_seen():
    """Everything up to the newest change counts as seen (the menu counter goes back to 0)."""
    stamp = store.last_change_at()
    config.update(lambda c: c.update(changes_seen=stamp))
    return jsonify(seen=stamp)


# ---------------------------------------------------------------- packages

@app.post("/api/packages")
def new_package():
    d = body()
    pid = store.create_package(d.get("name"), d.get("description", ""), d.get("target_date", ""), d.get("stage") or "planning",
                               d.get("project_id"), d.get("kind") or "release")
    if d.get("keys"):
        store.add_to_package(pid, keys_from(d))
    return jsonify(id=pid, packages=store.list_packages())


@app.get("/api/packages/<int:pid>")
def package(pid):
    p = store.get_package(pid)
    if not p:
        abort(404)
    return jsonify(package=p)


@app.patch("/api/packages/<int:pid>")
def edit_package(pid):
    d = body()
    extra = {"project_id": d["project_id"]} if "project_id" in d else {}
    store.update_package(pid, name=d.get("name"), description=d.get("description"),
                         target_date=d.get("target_date"), status=d.get("status"), stage=d.get("stage"),
                         kind=d.get("kind"), **extra)
    return jsonify(packages=store.list_packages())


@app.delete("/api/packages/<int:pid>")
def del_package(pid):
    store.delete_package(pid)
    return jsonify(packages=store.list_packages())


@app.post("/api/packages/<int:pid>/items")
def add_items(pid):
    n = store.add_to_package(pid, keys_from(body()))
    return jsonify(added=n, packages=store.list_packages())


@app.post("/api/packages/<int:pid>/local")
def add_local_item(pid):
    """An item that is not in Jira (a LOCAL-n item of the analyst's own), created straight into the package."""
    if not store.get_package(pid):
        raise BadRequest("Package not found.")
    key = local_items.create(body())
    store.add_to_package(pid, [key])
    return jsonify(key=key, packages=store.list_packages())


@app.put("/api/packages/<int:pid>/release")
def put_release(pid):
    """The package's dependency report: config, DB script + rollback, impact analysis (one block per package)."""
    release = store.set_release(pid, body())
    return jsonify(release=release, packages=store.list_packages())


@app.post("/api/packages/<int:pid>/checks")
def add_check(pid):
    """A checklist row of the analyst's own (the built-in security scan row and the automatic rows always exist)."""
    store.add_check(pid, body().get("title"))
    return jsonify(packages=store.list_packages())


@app.patch("/api/checks/<int:cid>")
def edit_check(cid):
    d = body()
    store.update_check(cid, state=d.get("state"), note=d.get("note"), title=d.get("title"))
    return jsonify(packages=store.list_packages())


@app.delete("/api/checks/<int:cid>")
def del_check(cid):
    store.delete_check(cid)
    return jsonify(packages=store.list_packages())


@app.post("/api/packages/<int:pid>/items/remove")
def remove_items(pid):
    store.remove_from_package(pid, keys_from(body()))
    return jsonify(packages=store.list_packages())


# ---------------------------------------------------------------- code trace + code check notes (0.60.0)

@app.get("/api/code/trace")
def code_trace():
    """Where an issue is in the code (local git clones, read-only) and its code check notes in packages."""
    keys = [check_key(k) for k in (request.args.get("keys") or "").split(",") if k.strip()][:50]
    if not keys:
        raise BadRequest("Give at least one issue key.")
    out = codetrace.trace(keys)
    if len(keys) == 1:
        out["checks"] = codetrace.checks_for_key(keys[0])
        out["links"] = codetrace.links_for_key(keys[0])
        out["line"] = codetrace.lines_for(keys).get(keys[0])
    out["fetch"] = codetrace.fetch_state()
    return jsonify(out)


@app.get("/api/code/package/<int:pid>")
def code_package(pid):
    p = store.get_package(pid)
    if not p:
        abort(404)
    out = codetrace.summary(p["keys"])
    out["checks"] = codetrace.checks_for_package(pid)
    out["status"] = codetrace.package_status(pid, p["keys"])
    out["fetch"] = codetrace.fetch_state()
    return jsonify(out)


@app.put("/api/code/package/<int:pid>/target")
def code_target(pid):
    """The release (or branch) the package goes into, per repo; '' clears it."""
    d = body()
    return jsonify(targets=codetrace.set_target(pid, str(d.get("repo") or ""), d.get("ref")))


@app.get("/api/code/refs")
def code_refs():
    return jsonify(codetrace.refs_of(request.args.get("repo") or ""))


@app.get("/api/code/compare")
def code_compare():
    """What one branch holds that another does not, per issue (develop vs master, develop vs a release ...)."""
    a = request.args
    out = codetrace.compare(a.get("repo") or "", a.get("base") or "", a.get("target") or "")
    by_key = {i["key"]: i for i in store.list_issues()} if (out["not_moved"] or out["partly"] or out["moved"] or out["base_only"]) else {}
    for g in out["not_moved"] + out["partly"] + out["moved"] + out["base_only"]:
        i = by_key.get(g["key"])
        if i:
            g["summary"], g["status"], g["packages"] = i.get("summary"), i.get("status"), i.get("packages") or []
    codetrace.attach_lines(out["not_moved"] + out["partly"] + out["moved"] + out["base_only"])
    return jsonify(out)


@app.post("/api/code/suggest/dismiss")
def code_suggest_dismiss():
    """Drop the AI's guess of the issue of a keyless commit."""
    d = body()
    codetrace.dismiss_suggestion(str(d.get("repo") or ""), d.get("sha"))
    return jsonify(ok=True)


@app.put("/api/code/lines")
def code_lines():
    """One-line summaries per issue, written by the analyst (the AI writes them through the bridge)."""
    return jsonify(codetrace.save_lines((body() or {}).get("items"), by="analyst"))


@app.post("/api/code/link")
def code_link():
    """Tie a commit without an issue key to an issue (kept in Radar only)."""
    d = body()
    return jsonify(link=codetrace.link_commit(str(d.get("repo") or ""), d.get("sha"), check_key(str(d.get("key") or ""))))


@app.post("/api/code/unlink")
def code_unlink():
    d = body()
    codetrace.unlink_commit(str(d.get("repo") or ""), str(d.get("sha") or ""), check_key(str(d.get("key") or "")))
    return jsonify(ok=True)


@app.put("/api/code/package/<int:pid>/<key>")
def code_check_save(pid, key):
    d = body()
    check = codetrace.save_check(pid, check_key(key), verdict=d.get("verdict"), note=d.get("note"))
    return jsonify(check=check)


@app.delete("/api/code/package/<int:pid>/<key>")
def code_check_delete(pid, key):
    codetrace.delete_check(pid, check_key(key))
    return jsonify(ok=True)


@app.post("/api/code/fetch")
def code_fetch():
    """`git fetch origin` in the configured repos (only when the analyst asks; runs in the background)."""
    started = codetrace.fetch_all()
    return jsonify(started=started, fetch=codetrace.fetch_state())


@app.get("/api/code/fetch")
def code_fetch_state():
    return jsonify(fetch=codetrace.fetch_state())


@app.get("/report/package/<int:pid>")
def package_report(pid):
    page = report.package_html(pid, include_notes=request.args.get("notes") == "1")
    if page is None:
        abort(404)
    return Response(page, mimetype="text/html")


@app.get("/export/package/<int:pid>.pdf")
def package_pdf(pid):
    """The package report as a PDF file (Edge prints the HTML report headless; ?notes=1 includes your notes)."""
    data = report.package_pdf(pid, include_notes=request.args.get("notes") == "1")
    if data is None:
        abort(404)
    name = f"radar-package-{pid}{'-notes' if request.args.get('notes') == '1' else ''}.pdf"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


@app.get("/export/package/<int:pid>.csv")
def package_export(pid):
    data = report.package_csv(pid)
    if data is None:
        abort(404)
    name = f"radar-package-{pid}.csv"
    return Response(data, mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


# ---------------------------------------------------------------- tasks / Kanban (never written to Jira)

def _task_reply(tid, **extra):
    """Only the changed card goes back (the screen refreshes that one card), with today's ticks and streak."""
    return jsonify(task=tasks.get_task(tid), open_count=tasks.open_count(), done=tasks.done_stats(), **extra)


@app.get("/api/tasks/board")
def tasks_board():
    return jsonify(open_count=tasks.open_count(), **tasks.board())


@app.get("/api/tasks")
def tasks_list():
    raw = request.args.get("ids")
    if raw is not None:
        ids = [x for x in raw.split(",") if x.strip()]
        if len(ids) > 500 or not all(x.strip().isdigit() for x in ids):
            raise BadRequest("Invalid task list.")
        return jsonify(tasks=tasks.list_tasks(ids=ids))
    return jsonify(tasks=tasks.list_tasks(archived=request.args.get("archived") == "1"))


@app.post("/api/tasks")
def tasks_create():
    d = body()
    fields = {k: d[k] for k in ("project_id", "column_id", "position", "issue_key", "note", "checklist",
                                "estimate_min", "tags", "due_date", "due_time", "priority") if k in d}
    if "recur" in d:
        fields["recur_rule"] = d["recur"]
    return _task_reply(tasks.create_task(d.get("title"), **fields))


@app.post("/api/tasks/take")
def tasks_take():
    """Issues > "Put on board (I'm on it)": cards for these issues (never a second card for a key)."""
    keys = body().get("keys") or []
    if not isinstance(keys, list) or not keys or len(keys) > 300:
        raise BadRequest("Invalid issue list.")
    keys = [str(k).strip().upper() for k in keys]
    if not all(KEY_RE.match(k) for k in keys):
        raise BadRequest("Invalid Jira key.")
    r = tasks.take_issues(keys)
    ids = r["created"] + r["restored"] + r["existing"]
    cards = tasks.list_tasks(ids=ids)
    names = {c["id"]: c["name"] for c in tasks.list_columns()}
    landed = [names.get(t["column_id"]) for t in cards if t["id"] in r["created"] + r["restored"]]
    return jsonify(open_count=tasks.open_count(), tasks=cards, column=landed[0] if landed else None, **r)


@app.get("/api/tasks/<int:tid>")
def tasks_get(tid):
    t = tasks.get_task(tid)
    if not t:
        abort(404)
    key = t.get("issue_key")  # a card linked to an issue shows that issue's test cases (0.52.0)
    t["tests"] = store.tests_for([key]).get(key, []) if key else []
    t["followups"] = followups.for_key(key) if key else []
    return jsonify(task=t)


@app.patch("/api/tasks/<int:tid>")
def tasks_update(tid):
    d = body()
    tasks.update_task(tid, **{k: d[k] for k in tasks.TASK_FIELDS if k in d})
    return _task_reply(tid)


@app.post("/api/tasks/<int:tid>/move")
def tasks_move(tid):
    d = body()
    r = tasks.move_task(tid, _int(d.get("column_id"), "column"), d.get("position"), d.get("before_id"), d.get("after_id"))
    return _task_reply(tid, **(r or {}))


@app.post("/api/tasks/<int:tid>/complete")
def tasks_complete(tid):
    """The tick in the lists: a repeating card moves to its next date, any other card goes to Done."""
    r = tasks.complete_task(tid)
    return _task_reply(tid, **(r or {}))


@app.post("/api/tasks/<int:tid>/skip")
def tasks_skip(tid):
    nxt = tasks.skip_occurrence(tid)
    return _task_reply(tid, recurred=nxt)


@app.post("/api/completions/<int:cid>/undo")
def completion_undo(cid):
    tid = tasks.undo_completion(cid)
    if tid is None:
        return jsonify(task=None, open_count=tasks.open_count(), done=tasks.done_stats())
    return _task_reply(tid)


@app.get("/api/tasks/done")
def tasks_done():
    """Ticks between two days (the Today list's "Completed" part) and today's count / streak."""
    day = tasks._today().isoformat()
    r = tasks.completions(request.args.get("from") or day, request.args.get("to") or day)
    return jsonify(done=tasks.done_stats(), **r)


@app.post("/api/tasks/<int:tid>/note-page")
def tasks_note_page(tid):
    pid = tasks.create_note_page(tid)
    return jsonify(page_id=pid, task=tasks.get_task(tid))


@app.delete("/api/tasks/<int:tid>")
def tasks_delete(tid):
    tasks.delete_task(tid)
    pomo_changed()  # the card's running session goes with it
    return jsonify(ok=True, open_count=tasks.open_count())


@app.get("/api/projects")
def projects_list():
    return jsonify(projects=tasks.list_projects())


@app.post("/api/projects")
def projects_create():
    d = body()
    pid = tasks.create_project(d.get("name"), d.get("color", "blue"))
    return jsonify(id=pid, projects=tasks.list_projects())


@app.patch("/api/projects/<int:pid>")
def projects_update(pid):
    d = body()
    tasks.update_project(pid, d.get("name"), d.get("color"), d.get("archived"))
    return jsonify(projects=tasks.list_projects())


@app.post("/api/projects/order")
def projects_order():
    tasks.order_projects([_int(x, "project") for x in body().get("ids") or []])
    return jsonify(projects=tasks.list_projects())


@app.delete("/api/projects/<int:pid>")
def projects_delete(pid):
    n = tasks.delete_project(pid)
    return jsonify(moved=n, projects=tasks.list_projects())


@app.post("/api/columns")
def columns_create():
    d = body()
    cid = tasks.create_column(d.get("name"), bool(d.get("is_done")))
    return jsonify(id=cid, columns=tasks.list_columns())


@app.patch("/api/columns/<int:cid>")
def columns_update(cid):
    d = body()
    tasks.update_column(cid, d.get("name"), d.get("is_done"))
    return jsonify(columns=tasks.list_columns())


@app.post("/api/columns/order")
def columns_order():
    tasks.order_columns([_int(x, "column") for x in body().get("ids") or []])
    return jsonify(columns=tasks.list_columns())


@app.delete("/api/columns/<int:cid>")
def columns_delete(cid):
    tasks.delete_column(cid)
    return jsonify(columns=tasks.list_columns())


# pomodoro: the clock is kept here (start + pauses), so switching screens or reloading does not disturb it.
# (/api/focus is the launcher's "bring window forward" call, hence the different prefix.)

def pomo_state(**extra):
    """Everything the counter needs in one answer: running session, settings, today's count, the next break."""
    p = config.load()["pomodoro"]
    pomo_changed()
    return jsonify(session=tasks.current_session(), settings=p, today=tasks.today_summary(),
                   next=tasks.next_break(p["long_every"]), **extra)


@app.get("/api/pomodoro")
def pomodoro_current():
    return pomo_state()


@app.post("/api/pomodoro/start")
def pomodoro_start():
    d = body()
    kind = d.get("kind", "focus")
    if kind == "break":  # the break the round calls for (short, or long after every N focuses)
        kind = tasks.next_break(config.load()["pomodoro"]["long_every"])["kind"]
    planned = d.get("planned_min")
    if planned in (None, ""):
        p = config.load()["pomodoro"]
        planned = {"focus": p["focus_min"], "short_break": p["short_min"], "long_break": p["long_min"]}.get(kind, 25)
    ended = tasks.current_session()  # a running one is closed as partial by the new start
    tasks.start_session(d.get("task_id") if kind == "focus" else None, kind, planned)
    return pomo_state(ended=ended and dict(ended, state="ended"))


@app.post("/api/pomodoro/pause")
def pomodoro_pause():
    tasks.pause_session()
    return pomo_state()


@app.post("/api/pomodoro/resume")
def pomodoro_resume():
    tasks.resume_session()
    return pomo_state()


@app.post("/api/pomodoro/finish")
def pomodoro_finish():
    d = body()
    completed = d.get("completed")
    ended = tasks.finish_session(None if completed is None else bool(completed), auto=bool(d.get("auto")))
    if ended and ended["state"] != "ended":  # auto finish before the time was up: still running
        ended = None
    return pomo_state(ended=ended)


@app.post("/api/pomodoro/switch")
def pomodoro_switch():
    tasks.switch_session(body().get("task_id"))
    return pomo_state()


@app.get("/api/pomodoro/summary")
def pomodoro_summary():
    """Finished focus per day and task between ?from= and ?to= (YYYY-MM-DD, inclusive)."""
    return jsonify(**tasks.focus_summary(request.args.get("from"), request.args.get("to")))


@app.get("/export/focus.csv")
def focus_export():
    a, b = request.args.get("from"), request.args.get("to")
    data = report.focus_csv(a, b)
    s, e = tasks._date_range(a, b)[2:]
    name = f"radar-focus-{s:%Y-%m-%d}_{e:%Y-%m-%d}.csv"
    return Response(data, mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})


@app.post("/api/pomodoro/sessions")
def pomodoro_add():
    d = body()
    s = tasks.add_session(_int(d.get("task_id"), "task"), d.get("started"), d.get("minutes"))
    return jsonify(session=s)


@app.patch("/api/pomodoro/sessions/<int:sid>")
def pomodoro_update(sid):
    d = body()
    return jsonify(session=tasks.update_session(sid, d.get("started"), d.get("minutes")))


@app.delete("/api/pomodoro/sessions/<int:sid>")
def pomodoro_delete(sid):
    tasks.delete_session(sid)
    return jsonify(ok=True)


# Window title + time-up wake-up. The window title ("18:42 · Focus — APP-32") is set from here because the native
# window does not follow the page title, and a hidden page's timers may be slowed down by the browser: when the
# time is up the page is woken up directly. The session is read again only after a change (or every 30 s).
KIND_NAMES = {"focus": "Focus", "short_break": "Short break", "long_break": "Long break"}
_pomo = {"dirty": True, "session": None, "at": 0.0}


def pomo_changed():
    _pomo["dirty"] = True


def pomodoro_title(s):
    if not s or s.get("state") not in ("running", "paused"):
        return APP_NAME
    m, sec = divmod(max(0, int(s.get("remaining_sec") or 0)), 60)
    text = f"{m:02d}:{sec:02d} · {KIND_NAMES.get(s.get('kind'), 'Focus')}"
    if s.get("kind") == "focus" and s.get("task_id"):
        label = s.get("issue_key") or (s.get("task_title") or "")[:40]
        if label:
            text += " — " + label
    return ("⏸ " if s["state"] == "paused" else "") + text


def pomodoro_watch(win_state, stop):
    last_title, woken = None, None
    while not stop.wait(1):
        try:
            mono = time.monotonic()
            if _pomo["dirty"] or mono - _pomo["at"] > 30:
                _pomo.update(dirty=False, session=tasks.current_session(), at=mono)
            s = dict(_pomo["session"] or {})
            if s.get("state") == "running":
                s["remaining_sec"] = (s.get("remaining_sec") or 0) - int(mono - _pomo["at"])
            win = win_state.get("window")
            title = pomodoro_title(s)
            if win and title != last_title:
                win.set_title(title)
                last_title = title
            if s.get("state") == "running" and s["remaining_sec"] <= 0 and woken != s.get("id"):
                woken = s.get("id")
                if win:
                    win.evaluate_js("window.pfPomoTick && window.pfPomoTick()")
        except Exception:
            logging.getLogger("pomodoro").warning("watch failed", exc_info=True)
            stop.wait(10)


def start_pomodoro_watch():
    stop = threading.Event()
    threading.Thread(target=pomodoro_watch, args=(state, stop), daemon=True, name="pomodoro").start()
    return stop


# ---------------------------------------------------------------- reminders

def _reminder(rid):
    r = reminders.get(rid)
    if not r:
        abort(404)
    return r


@app.get("/api/reminders")
def reminders_list():
    return jsonify(reminders=reminders.list_reminders(), **reminders.counts())


@app.post("/api/reminders")
def reminders_create():
    d = body()
    r = reminders.create(d.get("title"), d.get("remind_at"), task_id=d.get("task_id"), issue_key=d.get("issue_key"),
                         note=d.get("note"), rule=d.get("recur"))
    return jsonify(reminder=r, **reminders.counts())


@app.patch("/api/reminders/<int:rid>")
def reminders_update(rid):
    _reminder(rid)
    d = body()
    r = reminders.update(rid, **{k: d[k] for k in ("title", "note", "remind_at", "recur") if k in d})
    return jsonify(reminder=r, **reminders.counts())


@app.post("/api/reminders/<int:rid>/<action>")
def reminders_action(rid, action):
    _reminder(rid)
    if action == "done":
        r = reminders.done(rid)
    elif action == "snooze":
        r = reminders.snooze(rid, body().get("minutes", 10))
    else:
        abort(404)
    return jsonify(reminder=r, **reminders.counts())


@app.delete("/api/reminders/<int:rid>")
def reminders_delete(rid):
    reminders.delete(rid)
    return jsonify(ok=True, **reminders.counts())


# ---------------------------------------------------------------- follow-ups (what the analyst waits on from others)

def _fu_counts():
    """Totals for the menu badge + open follow-ups per issue key (package page, lists)."""
    return {**followups.counts(), "by_key": followups.open_ids_by_key()}


def _fu_reply(f=None):
    return jsonify(followup=f, counts=_fu_counts(), people=followups.people(), systems=followups.systems(),
                   groups=followups.groups())


@app.get("/api/followups")
def followups_list():
    a = request.args
    return jsonify(followups=followups.list_followups(a.get("status") or "active", key=a.get("key") or None,
                                                      person=a.get("person") or None),
                   counts=_fu_counts(), people=followups.people(), systems=followups.systems(),
                   groups=followups.groups())


@app.post("/api/followups/rename-group")
def followups_rename_group():
    d = body()
    n = followups.rename_group(d.get("old"), d.get("new"))
    return jsonify(changed=n, groups=followups.groups())


@app.post("/api/followups")
def followups_create():
    return _fu_reply(followups.create(body()))


@app.patch("/api/followups/<int:fid>")
def followups_update(fid):
    return _fu_reply(followups.update(fid, body()))


@app.post("/api/followups/<int:fid>/<action>")
def followups_act(fid, action):
    return _fu_reply(followups.act(fid, action))


@app.delete("/api/followups/<int:fid>")
def followups_delete(fid):
    followups.delete(fid)
    return _fu_reply()


@app.post("/api/followups/order")
def followups_order():
    followups.reorder([int(i) for i in body().get("ids") or []])
    return jsonify(ok=True)


@app.post("/api/followups/message")
def followups_message():
    d = body()
    text, n = followups.message(d.get("person") or None, d.get("ids"), d.get("source") or None)
    return jsonify(text=text, count=n)


def _toast_text(due):
    if len(due) == 1:
        r = due[0]
        return r["title"], (r["note"] or "").strip() or f"Reminder · {r['remind_at'][11:16]}"
    return f"{len(due)} reminders", " · ".join(r["title"] for r in due[:3]) + (" …" if len(due) > 3 else "")


def reminder_watch(win_state, stop, every=15):
    """Every few seconds: reminders whose time has come go off (Windows notification + the page is told)."""
    lg = logging.getLogger("reminders")
    while not stop.wait(every):
        try:
            due = reminders.fire_due()
            if not due:
                continue
            lg.info("reminders due: %s", [r["id"] for r in due])
            notify.toast(*_toast_text(due), attribution=APP_NAME)
            win = win_state.get("window")
            if win:
                win.evaluate_js("window.pfReminders && window.pfReminders()")
        except Exception:
            lg.warning("watch failed", exc_info=True)
            stop.wait(60)


def start_reminder_watch():
    stop = threading.Event()
    threading.Thread(target=reminder_watch, args=(state, stop), daemon=True, name="reminders").start()
    return stop


# ---------------------------------------------------------------- calendars (read-only ICS feeds)

@app.get("/api/calendar/events")
def calendar_events():
    """Events between ?from= and ?to= (UTC ISO); also starts a fetch of feeds older than 15 minutes, unless
    ?cached=1 (the meeting-ended reminder reads only what is already here: the feeds are fetched only for the screen)."""
    started = False if request.args.get("cached") == "1" else calendars.refresh(force=request.args.get("refresh") == "1")
    evs = calendars.events(request.args.get("from"), request.args.get("to"))
    pages = notes.meeting_pages([notes.event_key(e["cal_id"], e["uid"], e["start"]) for e in evs])
    for e in evs:
        e["note_page"] = pages.get(notes.event_key(e["cal_id"], e["uid"], e["start"]))
    return jsonify(events=evs, fetching=started or calendars.status()["running"], **calendars.status())


def _key_prefixes():
    cfg = config.load()
    pre = {"DEMO", "APP"} | {str(r.get("prefix") or "").upper() for r in cfg.get("task_project_rules") or []}
    pre |= {str(b.get("project") or "").upper() for b in cfg.get("boards") or []}
    return {p for p in pre if p}


@app.post("/api/meetings/note")
def meeting_note():
    """Open (or make) the note page of a calendar meeting."""
    d = body()
    ev = calendars.event(str(d.get("cal_id") or ""), str(d.get("uid") or ""), str(d.get("start") or ""))
    if not ev:
        raise BadRequest("This meeting is no longer in the calendar. Refresh the calendar and try again.")
    pid, created = notes.meeting_note(ev, _key_prefixes())
    return jsonify(page_id=pid, created=created)


@app.get("/api/calendar/status")
def calendar_status():
    return jsonify(**calendars.status())


@app.post("/api/calendars")
def calendar_add():
    cid = calendars.add(body())
    return jsonify(id=cid, **calendars.status())


@app.patch("/api/calendars/<cid>")
def calendar_update(cid):
    try:
        calendars.update(cid, body())
    except KeyError:
        abort(404)
    return jsonify(**calendars.status())


@app.delete("/api/calendars/<cid>")
def calendar_remove(cid):
    calendars.remove(cid)
    return jsonify(**calendars.status())


# ---------------------------------------------------------------- static

@app.get("/")
def index():
    with open(os.path.join(WEB_DIR, "index.html"), encoding="utf-8") as f:
        page = f.read().replace("__PF_KEY__", API_KEY)
    # paint the saved look on the first frame (no dark flash when the light theme is chosen)
    a = config.load()["appearance"]
    theme = a["mode"] if a["mode"] != "system" else "dark"
    attrs = (f'data-theme="{theme}" data-mode="{a["mode"]}" data-style="{a["style"]}" data-tone-light="{a["light_tone"]}" '
             f'data-tone-dark="{a["dark_tone"]}" data-accent="{a["accent"]}" data-density="{a["density"]}" '
             f'data-scale="{a["scale"]}" data-nav="{a["sidebar"]}"')
    page = page.replace('data-theme="dark"', attrs, 1)
    return Response(page, mimetype="text/html", headers={"Cache-Control": "no-store"})


@app.get("/assets/<path:name>")
def assets(name):
    resp = send_from_directory(os.path.join(WEB_DIR, "assets"), name)
    resp.headers["Cache-Control"] = "no-cache"
    return resp
