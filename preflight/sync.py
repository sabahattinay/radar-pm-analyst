"""Pull issues from the configured Jira boards into the local cache (background thread, one at a time).

First sync of a board takes issues updated in the last `first_sync_days`; later syncs only take what
changed since the previous sync (minus a day of overlap). 'Full' re-reads the whole window again.
"""
import logging
import threading
import time
from datetime import datetime, timedelta

from . import config, jira, store

log = logging.getLogger("sync")
jira.on_call = lambda *a: store.record_call(*a)  # every Jira request is counted in the usage table

_lock = threading.Lock()
_state = {"running": False, "message": "", "error": "", "finished": "", "counts": {}, "seq": 0}


def status():
    return dict(_state)


def _set(**kw):
    _state.update(kw)


def client(cfg=None, purpose="Other"):
    cfg = cfg or config.load()
    j = cfg["jira"]
    return jira.Jira(j["base_url"], config.token(cfg), purpose, auth=j.get("auth") or "server", email=j.get("email") or "")


_current = {}  # the client of the running sync (its request / byte counters)


def _human_bytes(n):
    if n < 1024 * 1024:
        return "%d KB" % max(1, round(n / 1024)) if n else "0 KB"
    return "%.1f MB" % (n / 1048576)


def _run_recorded(full, board_ids):
    """Run a sync and record how many requests it took (also when it fails)."""
    started, t0 = store.now(), time.monotonic()
    _current.clear()
    error = ""
    try:
        _sync(full, board_ids)
    except Exception as e:
        error = str(e)
        raise
    finally:
        api = _current.get("api")
        calls, nbytes = (api.calls, api.bytes) if api else (0, 0)
        seconds = round(time.monotonic() - t0, 1)
        run = {"started": started, "seconds": seconds, "calls": calls, "bytes": nbytes,
               "items": _current.get("items", 0), "full": bool(_current.get("full")), "error": error}
        try:
            store.add_sync_run(started, seconds, calls, nbytes, run["items"], run["full"], error)
        except Exception:
            log.exception("could not record sync run")
        _set(last_run=run)
        if not error and _state.get("message", "").startswith("Done"):
            _set(message=_state["message"] + f" · {calls} requests · {_human_bytes(nbytes)} · {seconds:g} s")


def _jql_since(board, days, full):
    last = board.get("last_sync")
    if last and not full:
        since = datetime.strptime(last, "%Y-%m-%d %H:%M:%S") - timedelta(days=1)
        return 'updated >= "%s"' % since.strftime("%Y/%m/%d %H:%M")
    if days and int(days) > 0:
        return "updated >= -%dd" % int(days)
    return None


def run(full=False, board_ids=None):
    """Start a sync in the background. Returns False if one is already running."""
    if not _lock.acquire(blocking=False):
        return False
    _set(running=True, message="Starting…", error="", counts={}, seq=_state["seq"] + 1)

    def work():
        try:
            _run_recorded(full, board_ids)
        except jira.JiraError as e:
            _set(error=str(e))
        except Exception as e:  # keep the app alive; show the reason
            log.exception("sync failed")
            _set(error=f"Unexpected error: {e}")
        finally:
            _set(running=False, finished=store.now())
            _lock.release()

    threading.Thread(target=work, daemon=True, name="sync").start()
    return True


def run_now(full=False, board_ids=None):
    """Synchronous variant (tests)."""
    with _lock:
        _run_recorded(full, board_ids)


def _slim(items, cfg):
    """Hidden issue types are kept as rows (packages may hold them) but without their description."""
    hidden = set(cfg.get("hidden_types") or [])
    for it in items:
        if it.get("type") in hidden:
            it["description"] = ""
    return items


def _hidden_clause(cfg):
    hidden = sorted(cfg.get("hidden_types") or [])
    return "issuetype not in (%s)" % ", ".join(jira.quote(t) for t in hidden) if hidden else None


def _rules(cfg):
    return [r for r in cfg.get("hide_rules") or [] if r.get("field") in store.HIDE_FIELDS and (r.get("value") or "").strip()]


def _rule_ids(cfg):
    return sorted({f"{r['field']}={r['value'].strip()}" for r in _rules(cfg)})


def _rule_clause(cfg):
    """Hide rules as JQL, so Jira does not send those issues at all. 'not in' never matches an empty field,
    hence the 'is EMPTY OR' for resolution and labels."""
    by = {}
    for r in _rules(cfg):
        by.setdefault(r["field"], set()).add(r["value"].strip())
    vals = lambda f: ", ".join(jira.quote(v) for v in sorted(by[f]))  # noqa: E731
    parts = []
    if by.get("status"):
        parts.append("status not in (%s)" % vals("status"))
    if by.get("resolution"):
        parts.append("(resolution is EMPTY OR resolution not in (%s))" % vals("resolution"))
    if by.get("label"):
        parts.append("(labels is EMPTY OR labels not in (%s))" % vals("label"))
    return jira.and_jql(*parts)


def _hidden_keys(cfg):
    return {h.get("key") for h in cfg.get("hidden_keys") or [] if h.get("key")}


def _keep(items, cfg):
    """Drop hidden issues from what Jira returned. Single keys are filtered here and not in the JQL: one moved
    or deleted key inside 'key not in (...)' would make Jira reject the whole query and stop the sync."""
    keys, rules = _hidden_keys(cfg), _rules(cfg)
    if not keys and not rules:
        return items
    return [it for it in items if not store.hide_hit(it, keys, rules)]


def _refetch(api, cfg, keys):
    """Issues taken off the hidden list: read them again (an unchanged issue would not come with the
    incremental sync). A key Jira rejects (moved / deleted) is skipped."""
    got = []
    for n in range(0, len(keys), 50):
        chunk = keys[n:n + 50]
        try:
            raw, _t = api.search("key in (%s)" % ", ".join(chunk))
        except jira.JiraError:
            raw = []
            for k in chunk:
                try:
                    raw.append(api.issue(k))
                except jira.JiraError:
                    pass
        items = []
        for r in raw:
            project = (r.get("key") or "").split("-")[0]
            items.append(jira.normalize(r, _board_for(cfg, project)))
        items = _keep(_slim(items, cfg), cfg)
        store.upsert_issues(items, source="manual")
        got += [it["key"] for it in items]
    return got


SUBTASK_FIELDS = "parent,summary,status,issuetype"


def _child_scan(api, board, window):
    """Sub-tasks changed since the last sync (hidden types are not synced as rows): refresh the
    status copy kept under their parents."""
    raw = api.board_issues(board["id"], jira.and_jql("issuetype in subTaskIssueTypes()", window), fields=SUBTASK_FIELDS)
    kids = []
    for r in raw:
        k = jira.subtask(r)
        k["parent"] = ((r.get("fields") or {}).get("parent") or {}).get("key") or ""
        kids.append(k)
    return store.patch_subtasks(kids)


def _refresh_kept(api, cfg, hidden):
    """Hidden-type issues that sit in packages / have notes are still kept current (one search per 50)."""
    keys = store.kept_keys_of_types(hidden)
    for n in range(0, len(keys), 50):
        chunk = keys[n:n + 50]
        raw, _t = api.search("key in (%s)" % ", ".join(chunk))
        items = []
        for r in raw:
            project = (r.get("key") or "").split("-")[0]
            items.append(jira.normalize(r, _board_for(cfg, project)))
        store.upsert_issues(_keep(_slim(items, cfg), cfg))
    return len(keys)


def _board_for(cfg, project):
    for b in cfg["boards"]:
        if b.get("project") and b.get("project") == project:
            return b
    return None


def _sync(full, board_ids):
    cfg = config.load()
    boards = [b for b in cfg["boards"] if not board_ids or b["id"] in board_ids]
    sources = [] if board_ids else list(cfg.get("jql_sources") or [])
    if not boards and not sources:
        raise jira.JiraError("No followed board or JQL. Add one on the Settings screen.")
    api = client(cfg, "Sync")
    _current["api"] = api
    days = cfg["jira"].get("first_sync_days") or 0
    counts = {}
    # descriptions arrived in v0.4: data synced before has none, so read everything once
    full = full or not cfg.get("descriptions_synced")
    hidden = set(cfg.get("hidden_types") or [])
    # a type that was hidden at the last sync and is visible now was never fetched: read it once
    if set(cfg.get("hidden_synced") or []) - hidden:
        full = True
    if "subtasks_synced" not in cfg:  # sub-task lists arrived in v0.6
        full = True
    # a hide rule removed since the last sync: the issues it kept out were never fetched, read everything once
    if set(cfg.get("hide_synced") or []) - set(_rule_ids(cfg)):
        full = True
    exclude = jira.and_jql(_hidden_clause(cfg), _rule_clause(cfg))

    for b in boards:
        started = store.now()
        name = b.get("name") or str(b["id"])
        _set(message=f"{name}: reading sprints…")
        store.upsert_sprints(b["id"], api.board_sprints(b["id"]))
        # the saved filter behind a board rarely changes: read it at most once a day (2 requests)
        today = store.now()[:10]
        flt = {} if b.get("filter_checked") == today else api.board_filter(b["id"])

        def progress(done, total, name=name):
            _set(message=f"{name}: {done}/{total} issues")

        # a board never recorded as a source (new, or data from before sources existed) is read in full
        full_b = full or not store.has_source(f"board:{b['id']}")
        window = _jql_since(b, days, full_b)
        raw = api.board_issues(b["id"], jira.and_jql(window, exclude), progress)
        items = _keep(_slim([jira.normalize(r, b) for r in raw], cfg), cfg)
        store.upsert_issues(items, source=f"board:{b['id']}")
        if not full_b:
            _child_scan(api, b, window)
        counts[name] = len(items)
        _set(counts=dict(counts))

        def mark(c, bid=b["id"], stamp=started, flt=flt):
            for x in c["boards"]:
                if x["id"] == bid:
                    x["last_sync"] = stamp
                    if flt:
                        x["filter_checked"] = stamp[:10]
                    if flt.get("jql"):
                        x["filter_jql"], x["filter_name"] = flt["jql"], flt["name"]
        config.update(mark)

    if sources:
        sprint_field = None
        try:
            sprint_field = api.sprint_field_id()
        except jira.JiraError:
            pass
        for s in sources:
            started = store.now()
            name = s.get("name") or "JQL"

            def progress(done, total, name=name):
                _set(message=f"{name}: {done}/{total} issues")

            full_s = full or not store.has_source(f"jql:{s['id']}")
            raw, _total = api.search(jira.with_window(s["jql"], jira.and_jql(_jql_since(s, days, full_s), exclude)), [sprint_field], progress)
            items = []
            for r in raw:
                project = (r.get("key") or "").split("-")[0]
                items.append(jira.normalize(r, _board_for(cfg, project), sprint_field))
            items = _keep(_slim(items, cfg), cfg)
            store.upsert_issues(items, source=f"jql:{s['id']}")
            counts[name] = len(items)
            _set(counts=dict(counts))

            def mark(c, sid=s["id"], stamp=started):
                for x in c.get("jql_sources") or []:
                    if x["id"] == sid:
                        x["last_sync"] = stamp
            config.update(mark)

    if hidden:
        _refresh_kept(api, cfg, hidden)
        store.prune_types(hidden)
    again = [k for k in cfg.get("refetch_keys") or [] if k not in _hidden_keys(cfg)]
    if again:
        _set(message=f"Reading {len(again)} unhidden issue{'s' if len(again) != 1 else ''}…")
        _refetch(api, cfg, again)
    store.prune_hidden(_hidden_keys(cfg), _rules(cfg))
    rules_done = _rule_ids(cfg)

    def finish(c):
        c.update(descriptions_synced=True, subtasks_synced=True, hidden_synced=sorted(hidden), hide_synced=rules_done)
        c["refetch_keys"] = [k for k in c.get("refetch_keys") or [] if k not in again]  # unhidden meanwhile: next time
    config.update(finish)
    total = sum(counts.values())
    _current["items"] = total
    _current["full"] = full
    _set(message="Done: " + ", ".join(f"{k} {v}" for k, v in counts.items()) + f" ({total} issues updated in total)")


def fetch_issue(key):
    """Pull a single issue (e.g. one that is not on a tracked board)."""
    cfg = config.load()
    if key in _hidden_keys(cfg):
        raise jira.JiraError(f"{key} is hidden in Radar. Unhide it under Settings › Hidden issues first.")
    api = client(cfg, "Add by key")
    sprint_field = None
    try:
        sprint_field = api.sprint_field_id()
    except jira.JiraError:
        pass
    raw = api.issue(key, [sprint_field])
    project = raw.get("key", key).split("-")[0]
    item = jira.normalize(raw, _board_for(cfg, project), sprint_field)
    store.upsert_issues([item], source="manual")
    return item


def fetch_details(key):
    """Comments + attachments (+ fresh description) of one issue, read when its panel opens."""
    api = client(purpose="Issue opened")
    raw = api.get(f"/rest/api/2/issue/{key}", {"fields": "comment,attachment,description"})
    d = jira.details(raw)
    store.save_details(key, d["comments"], d["attachments"], d["comment_total"], d["description"])
    if store.get_issue(key).get("subtasks"):
        # sub-tasks with their assignees (the list under the parent has no assignee)
        subs, _t = api.search("parent = %s ORDER BY created ASC" % key, fields="summary,status,issuetype,assignee")
        store.set_subtasks(key, [jira.subtask(r) for r in subs])
    return d
