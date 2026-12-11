"""Radar notes + packages for AI agents (DeepSeek Harness, OpenCode, Claude Code ...) as an MCP server over stdio.

Run: <install>\\.venv\\Scripts\\python.exe -m preflight.mcp   (RADAR_MCP_READONLY=1 hides the write tools)

It is a separate process next to Radar, not part of the app: it calls the same store / notes functions the app's
API calls (same validation, HTML allow-list, search index, Jira key links, daily backup), so it works whether
Radar is open or not. SQLite handles the two processes (short transactions, 10 s busy timeout).
Never talks to Jira. No delete tools on purpose: deleting stays a click in Radar.
Standard library only (newline-delimited JSON-RPC 2.0, the MCP stdio transport).
"""
import json
import os
import re
import sys
import traceback
from html import escape

from . import APP_NAME, VERSION, codetrace, followups, local_items, notes, store, tasks

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
READONLY = os.environ.get("RADAR_MCP_READONLY", "") not in ("", "0", "false", "no")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
TEXT_MAX = 60_000  # characters of page text returned in one read (the model's context is the limit, not Radar)
RULES_TITLES = ("ai rules", "ai kuralları", "ai kurallari")  # a note page with this title is sent to the agent at start
RULES_MAX = 12_000
LOG_NOTEBOOK = "Work log"  # work_log / task_complete(log=...): Work log > YYYY-MM > YYYY-MM-DD

INSTRUCTIONS = f"""{APP_NAME} is the user's local analyst desk for Jira issues. These tools read and write
its Notes (notebook > section > page) and Packages (release packages / tracking lists of Jira issues), on this computer only.
- Find before you answer: notes_search (full text, accent-insensitive) or notes_tree, then notes_read_page. Cite page titles.
- Page content is HTML limited to: p br div b i u s h1 h2 h3 ul ol li blockquote pre code table thead tbody tr th td a hr span mark.
  Checklist: <ul class="check"><li data-checked="0">..</li></ul>. Callout: <div class="callout info|warn|bad|ok">..</div>.
  Anything else is removed. You may send plain `text` instead of `html` (blank line = paragraph, "- " = bullet, "[ ] " = checkbox).
- Jira keys written in a page (e.g. ABC-1234) become links automatically.
- Reorganise with notes_move_page (one or many pages), notes_move_section and notes_rename; check the result with notes_tree.
- Prefer mode="append" when adding to an existing page; "replace" overwrites the whole page.
- Tasks (Kanban board): tasks_list / task_read, then task_create, task_update, task_move (column by name), task_complete.
  When you finish or change something for the user, record it with work_log (or task_complete log=...): one short line
  of what was done and how; it goes to the "{LOG_NOTEBOOK}" notebook (one page per day) and is the user's memory.
- Test cases belong to an issue (Jira key or LOCAL-n); a task card with a Jira key shows them. From a test document:
  read it, then test_add with one case per scenario (title, steps, expected). Record results with test_update.
- Bugs: Radar's own bugs are local items (LOCAL-n, never sent to Jira). When a test fails, bug_create from_test_id=...
  (board=true for a card); follow it with bug_update status / comment. Jira Bugs / Defects can be read, not changed.
- Follow-ups: things the user waits on from others (feedback to a developer, an open question), linked to Jira keys.
  One follow-up per point; person = who it waits on. When the user says they sent it: followup_update action=asked.
- Code check (release packages): code_trace shows, per repo and branch, the commits whose message names the issue key
  (local git clones, read-only; a hint, not proof: umbrella keys and fixes under other messages exist). Read the code
  in the repo folder it gives, then code_check_write a verdict (present / partial / missing) and a COMPACT note
  (at most ~8 short lines): what changed, how it works in business terms (screen, record, which system gets what),
  where (service / screen), what to test. No code listings, no class names unless asked.
  code_compare (repo, base, target) lists per issue what is on develop but not on master / a release, and commits
  without a key; use it for "what is waiting on develop, what can move to master" summaries.
- One-line summaries (code_lines_write): for issues in code_compare, read each issue's commits in the repo folder
  (`git -C <path> show --stat <sha>`, then the diff of the files that matter; read-only) and write ONE line per issue,
  at most ~150 characters, in Turkish unless the AI rules say otherwise: what came with it in business terms (screen,
  record, which system gets what), e.g. "Mobil ekranda iade sekmesi yenilendi; Kargo'ya giden mesaja tip alanı
  eklendi". No class names, no file paths. If the commits do not tell enough, say so in the line ("belirsiz: yalnız
  pom.xml sürümü"). Skip issues whose line exists and is not line_stale, unless asked to redo. Send in batches.
- Fit check (always with the line): a key in a commit message is the developer's claim, not proof. For each issue call
  code_issue_detail (Jira summary + description, and EVERY commit under the key, not only the 10 newest), read the
  diffs, and set fit in code_lines_write: match (the change is what the issue asks), partial (part of it, or mixed
  with other work), mismatch (the change is clearly other work; put the issue it probably belongs to in fit_key when
  you can tell, e.g. from the branch name or another issue's text), unclear (cannot tell: no description, version bumps
  only). Say why in the line when it is not match ("uymuyor: commit'ler iade ekranı, madde fatura raporu").
- Keyless commits: when you can tell which issue one belongs to, record it with code_link_suggest (repo, sha, key);
  the user accepts it with one click. Only suggest with good reason (same files and subject as the issue's commits,
  the issue text names the change); do not guess.
- Scripts and code: put them in a code block (html <pre><code>..</code></pre>, or ``` fences in text) so indentation stays.
- Never store passwords, tokens or connection secrets in notes or tasks.
- Nothing is sent to Jira. There are no delete tools; ask the user to delete in {APP_NAME}.
- {APP_NAME}'s open window picks up your changes within a few seconds by itself.
- The user's standing rules live in a note page titled "AI rules"; when it exists its text is appended below. Follow it."""


# ---------------------------------------------------------------- helpers

class ToolError(Exception):
    pass


def _int(v, what):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ToolError(f"Invalid {what}.")


def _keys(v):
    if isinstance(v, str):
        v = re.split(r"[\s,;]+", v)
    out = []
    for k in v or []:
        k = str(k).strip().upper()
        if not k:
            continue
        if not KEY_RE.match(k):
            raise ToolError(f"Invalid Jira key: {k}")
        out.append(k)
    return out


def text_to_html(text):
    """Plain text -> page HTML: blank lines split paragraphs, '- ' / '* ' bullets, '[ ] ' / '[x] ' checkboxes, '# ' headings."""
    out, kind = [], None

    def close():
        nonlocal kind
        if kind:
            out.append("</ul>")
            kind = None

    para, code = [], None

    def flush():
        if para:
            out.append("<p>" + "<br>".join(escape(x) for x in para) + "</p>")
            para.clear()

    for raw in str(text or "").replace("\r\n", "\n").split("\n"):
        if code is not None:  # inside ``` ... ```: kept exactly (indentation, blank lines)
            if raw.strip().startswith("```"):
                out.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
                code = None
            else:
                code.append(raw.rstrip("\r"))
            continue
        if raw.strip().startswith("```"):
            flush()
            close()
            code = []
            continue
        line = raw.rstrip()
        m_chk = re.match(r"^\s*[-*]?\s*\[( |x|X)\]\s+(.*)$", line)
        m_bul = re.match(r"^\s*[-*•]\s+(.*)$", line)
        m_h = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m_chk:
            flush()
            if kind != "check":
                close()
                out.append('<ul class="check">')
                kind = "check"
            out.append(f'<li data-checked="{0 if m_chk.group(1) == " " else 1}">{escape(m_chk.group(2))}</li>')
        elif m_bul:
            flush()
            if kind != "ul":
                close()
                out.append("<ul>")
                kind = "ul"
            out.append(f"<li>{escape(m_bul.group(1))}</li>")
        elif m_h:
            flush()
            close()
            n = len(m_h.group(1))
            out.append(f"<h{n}>{escape(m_h.group(2))}</h{n}>")
        elif not line.strip():
            flush()
            close()
        else:
            close()
            para.append(line)
    if code is not None:  # unclosed fence: still a code block
        out.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
    flush()
    close()
    return "".join(out)


def _content(args):
    if args.get("html") not in (None, ""):
        return str(args["html"])
    if args.get("text") not in (None, ""):
        return text_to_html(args["text"])
    return None


def _page_text(pid):
    with store.connect() as con:
        r = con.execute("SELECT text FROM pages WHERE id=?", (pid,)).fetchone()
    return (r[0] or "") if r else ""


def _find_or_make(kind, name, parent=None, create=False):
    name = (name or "").strip()
    with store.connect() as con:
        if kind == "notebook":
            r = con.execute("SELECT id FROM notebooks WHERE name=? COLLATE NOCASE ORDER BY id LIMIT 1", (name,)).fetchone()
        else:
            r = con.execute("SELECT id FROM sections WHERE notebook_id=? AND name=? COLLATE NOCASE ORDER BY id LIMIT 1",
                            (parent, name)).fetchone()
    if r:
        return r[0]
    if not create:
        raise ToolError(f"{kind.capitalize()} '{name}' not found (set create_missing=true to create it).")
    return notes.create_notebook(name) if kind == "notebook" else notes.create_section(parent, name)


def _issue_brief(con, key):
    r = con.execute("SELECT key, summary, type, status, priority, assignee, fix_versions FROM issues WHERE key=?", (key,)).fetchone()
    out = {"key": key}
    if r:
        out.update(summary=r["summary"], type=r["type"], status=r["status"], priority=r["priority"], assignee=r["assignee"])
    else:
        out["summary"] = "(not fetched from Jira yet)"
    e = con.execute("SELECT state, days FROM effort WHERE issue_key=?", (key,)).fetchone()
    out["effort"] = {"state": e["state"], "days": e["days"]} if e else {"state": "unknown"}
    tests = {res: n for res, n in con.execute("SELECT result, COUNT(*) FROM tests WHERE issue_key=? GROUP BY result", (key,))}
    if tests:
        out["tests"] = tests
    n = con.execute("SELECT COUNT(*) FROM notes WHERE issue_key=?", (key,)).fetchone()[0]
    if n:
        out["issue_notes"] = n
    return out


# ---------------------------------------------------------------- read tools

def notes_tree(args):
    notes.ensure_default()
    t = notes.tree()
    secs = {}
    for s in t["sections"]:
        secs.setdefault(s["notebook_id"], []).append(s)
    pages = {}
    for p in t["pages"]:
        pages.setdefault(p["section_id"], []).append({"id": p["id"], "title": p["title"] or "(Untitled)", "updated": p["updated"]})
    with_pages = bool(args.get("include_pages", True))
    out = []
    for nb in t["notebooks"]:
        item = {"id": nb["id"], "notebook": nb["name"], "sections": []}
        for s in secs.get(nb["id"], []):
            sec = {"id": s["id"], "section": s["name"], "page_count": len(pages.get(s["id"], []))}
            if with_pages:
                sec["pages"] = pages.get(s["id"], [])
            item["sections"].append(sec)
        out.append(item)
    return out


def notes_search(args):
    q = str(args.get("query") or "").strip()
    if not q:
        raise ToolError("query is required.")
    res = notes.search(q, limit=max(1, min(_int(args.get("limit", 20), "limit"), 50)))
    for r in res:
        sn = r.pop("snippet", None) or {}
        r["snippet"] = ("..." if sn.get("pre") else "") + "".join(p["t"] for p in sn.get("parts", [])) + ("..." if sn.get("post") else "")
    return res


def notes_read_page(args):
    pid = _int(args.get("page_id"), "page_id")
    page = notes.get_page(pid)
    if not page:
        raise ToolError("Page not found.")
    out = {k: page.get(k) for k in ("id", "title", "notebook", "notebook_id", "section", "section_id", "created", "updated", "keys")}
    if args.get("format") == "html":
        out["html"] = page.get("html") or ""
    else:
        text = _page_text(pid)
        out["text"] = text[:TEXT_MAX]
        if len(text) > TEXT_MAX:
            out["truncated"] = True
    return out


def notes_pages_for_issue(args):
    key = _keys([args.get("key")])
    if not key:
        raise ToolError("key is required.")
    return notes.pages_for_key(key[0])


def packages_list(args):
    closed = bool(args.get("include_closed"))
    out = []
    for p in store.list_packages():
        if p.get("status") == "closed" and not closed:
            continue
        out.append({"id": p["id"], "name": p["name"], "kind": p.get("kind"), "status": p.get("status"), "stage": p.get("stage"),
                    "target_date": p.get("target_date"), "items": p.get("items"), "done": p.get("done"),
                    "dependency_report": (p.get("deps") or {}).get("state"),
                    "checklist_open": (p.get("checklist") or {}).get("open")})
    return out


def package_read(args):
    pid = _int(args.get("package_id"), "package_id")
    p = store.get_package(pid)
    if not p:
        raise ToolError("Package not found.")
    rel = p.get("release") or {}
    out = {k: p.get(k) for k in ("id", "name", "description", "kind", "status", "stage", "stage_updated", "target_date",
                                 "created", "project_name", "items", "done", "days", "effort", "tests")}
    out["dependency_report"] = {k: rel.get(k) for k in ("conf", "conf_none", "db_script", "rollback", "db_none", "impact", "updated")}
    out["dependency_report"]["summary"] = rel.get("summary")
    out["checklist"] = p.get("checklist")
    with store.connect() as con:
        out["issues"] = [dict(_issue_brief(con, k), added=p["added"].get(k)) for k in p.get("keys", [])]
    checks = codetrace.checks_for_package(pid)
    for i in out["issues"]:
        c = checks.get(i.get("key"))
        if c:
            i["code_check"] = {"verdict": c["verdict"], "note": c["note"], "checked": c["checked"], "by": c["by"]}
    return out


def issue_read(args):
    key = _keys([args.get("key")])
    if not key:
        raise ToolError("key is required.")
    i = store.get_issue(key[0])
    out = {k: i.get(k) for k in ("key", "summary", "type", "status", "priority", "assignee", "reporter", "sprint",
                                 "fix_versions", "jira_labels", "parent", "created", "updated", "description", "missing")}
    out["packages"] = i.get("packages")
    out["effort"] = i.get("effort")
    out["issue_notes"] = [{"text": n["text"], "created": n["created"]} for n in i.get("notes_list", [])]
    out["tests"] = [{k: t.get(k) for k in ("id", "title", "steps", "expected", "env", "result", "bug_url", "note")} for t in i.get("tests_list", [])]
    out["note_pages"] = notes.pages_for_key(key[0])
    if out.get("description") and len(out["description"]) > TEXT_MAX:
        out["description"] = out["description"][:TEXT_MAX] + " ..."
    return out


# ---------------------------------------------------------------- write tools

def _target_section(args):
    """section_id, or notebook (+ section, default 'General') by name; create_missing=true creates them."""
    if args.get("section_id") not in (None, ""):
        return _int(args.get("section_id"), "section_id")
    if not str(args.get("notebook") or "").strip():
        raise ToolError("Give section_id, or notebook (+ section).")
    create = bool(args.get("create_missing"))
    nb = _find_or_make("notebook", args.get("notebook"), create=create)
    return _find_or_make("section", args.get("section") or "General", parent=nb, create=create)


def _target_notebook(args):
    if args.get("notebook_id") not in (None, ""):
        return _int(args.get("notebook_id"), "notebook_id")
    if not str(args.get("notebook") or "").strip():
        raise ToolError("Give notebook_id or notebook.")
    return _find_or_make("notebook", args.get("notebook"), create=bool(args.get("create_missing")))


def notes_create_page(args):
    sid = _target_section(args)
    title = str(args.get("title") or "").strip()
    pid = notes.create_page(sid, title)
    html = _content(args)
    if html:
        notes.save_page(pid, title, html)
    if args.get("icon"):
        notes.set_page_look(pid, icon=args.get("icon"))
    return notes_read_page({"page_id": pid})


def notes_update_page(args):
    pid = _int(args.get("page_id"), "page_id")
    page = notes.get_page(pid)
    if not page:
        raise ToolError("Page not found.")
    html = _content(args)
    mode = args.get("mode") or "append"
    if mode not in ("append", "replace"):
        raise ToolError("mode must be append or replace.")
    if html is not None and mode == "append":
        html = (page.get("html") or "") + html
    title = args.get("title")
    if html is None and title is None:
        raise ToolError("Give a title, html or text.")
    notes.save_page(pid, title, html)
    return notes_read_page({"page_id": pid})


def notes_create_section(args):
    nb = _target_notebook(args)
    sid = notes.create_section(nb, args.get("name"))
    return {"notebook_id": nb, "section_id": sid}


def notes_create_notebook(args):
    nb = notes.create_notebook(args.get("name"))
    return {"notebook_id": nb, "note": "A 'General' section was created in it."}


def notes_move_page(args):
    pids = args.get("page_ids") if args.get("page_ids") not in (None, "", []) else [args.get("page_id")]
    if not isinstance(pids, list):
        pids = [pids]
    pids = [_int(p, "page id") for p in pids]
    for pid in pids:
        if not notes.get_page(pid):
            raise ToolError(f"Page {pid} not found.")
    sid = _target_section(args)
    for pid in pids:
        notes.move_page(pid, sid)
    with store.connect() as con:
        r = con.execute("SELECT s.name, n.name, n.id FROM sections s JOIN notebooks n ON n.id=s.notebook_id WHERE s.id=?", (sid,)).fetchone()
    return {"moved": pids, "section_id": sid, "section": r[0], "notebook": r[1], "notebook_id": r[2]}


def notes_move_section(args):
    sid = _int(args.get("section_id"), "section_id")
    with store.connect() as con:
        if not con.execute("SELECT 1 FROM sections WHERE id=?", (sid,)).fetchone():
            raise ToolError("Section not found.")
    nb = _target_notebook(args)
    with store.connect() as con:
        ids = [r[0] for r in con.execute("SELECT id FROM sections WHERE notebook_id=? AND id<>? ORDER BY position, id", (nb, sid))]
    notes.reorder("sections", ids + [sid], nb)  # goes to the end of the target notebook, pages move with it
    return {"section_id": sid, "notebook_id": nb}


def notes_rename(args):
    kind = args.get("kind")
    rid = _int(args.get("id"), "id")
    table = {"notebook": "notebooks", "section": "sections"}.get(kind)
    if not table:
        raise ToolError("kind must be notebook or section (rename a page with notes_update_page title).")
    with store.connect() as con:
        if not con.execute(f"SELECT 1 FROM {table} WHERE id=?", (rid,)).fetchone():
            raise ToolError(f"{kind.capitalize()} not found.")
    (notes.rename_notebook if kind == "notebook" else notes.rename_section)(rid, args.get("name"))
    return {"kind": kind, "id": rid, "name": str(args.get("name")).strip()[:120]}


# ---------------------------------------------------------------- tasks (Kanban) and the work log

def _column_id(con, value):
    """Column by id or name ('done' = the first Done column)."""
    if value in (None, ""):
        return None
    if isinstance(value, int) or str(value).isdigit():
        if con.execute("SELECT 1 FROM board_columns WHERE id=?", (int(value),)).fetchone():
            return int(value)
    name = str(value).strip()
    r = con.execute("SELECT id FROM board_columns WHERE name=? COLLATE NOCASE ORDER BY position, id LIMIT 1", (name,)).fetchone()
    if not r and name.lower() in ("done", "bitti", "tamam"):
        r = con.execute("SELECT id FROM board_columns WHERE is_done=1 ORDER BY position, id LIMIT 1").fetchone()
    if not r:
        cols = ", ".join(x[0] for x in con.execute("SELECT name FROM board_columns ORDER BY position, id"))
        raise ToolError(f"Column '{name}' not found. Columns: {cols}")
    return r[0]


def _project_id(args):
    """project_id, or project by name (create_missing=true creates it); '' / 'inbox' = no project."""
    if "project_id" in args:
        return args.get("project_id") or None
    if "project" not in args:
        return "keep"
    name = str(args.get("project") or "").strip()
    if not name or name.lower() == "inbox":
        return None
    with store.connect() as con:
        r = con.execute("SELECT id FROM projects WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if r:
        return r[0]
    if not args.get("create_missing"):
        raise ToolError(f"Project '{name}' not found (set create_missing=true to create it).")
    return tasks.create_project(name)


def _checklist_in(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = [x for x in value.split("\n") if x.strip()]
    out = []
    for it in value:
        if isinstance(it, dict):
            out.append({"text": it.get("text", ""), "done": bool(it.get("done"))})
        else:
            m = re.match(r"^\s*(?:[-*]\s*)?\[( |x|X)\]\s*(.*)$", str(it))
            out.append({"text": m.group(2), "done": m.group(1) != " "} if m else {"text": str(it), "done": False})
    return out


def _task_view(con, t, full=False):
    cols = {r[0]: (r[1], r[2]) for r in con.execute("SELECT id, name, is_done FROM board_columns")}
    projs = {r[0]: r[1] for r in con.execute("SELECT id, name FROM projects")}
    col = cols.get(t.get("column_id"), ("?", 0))
    items = t.get("checklist") or []
    v = {"id": t["id"], "title": t["title"], "column": col[0], "done": bool(t.get("done_at")),
         "project": projs.get(t.get("project_id")) or "Inbox", "issue_key": t.get("issue_key"),
         "due_date": t.get("due_date"), "due_time": t.get("due_time"), "priority": t.get("priority"),
         "repeat": t.get("recur") or None}
    if items:
        v["checklist"] = items if full else f"{sum(1 for i in items if i.get('done'))}/{len(items)}"
    if full:
        v.update(note=t.get("note") or "", created=t.get("created"), updated=t.get("updated"), done_at=t.get("done_at"),
                 estimate_min=t.get("estimate_min"), focus_min=round((t.get("focus_sec") or 0) / 60),
                 note_page=t.get("note_page"))
    elif t.get("note"):
        v["note"] = (t["note"][:160] + " ...") if len(t["note"]) > 160 else t["note"]
    return {k: x for k, x in v.items() if x not in (None, "", [])} if not full else v


def tasks_list(args):
    rows = tasks.list_tasks(archived=bool(args.get("archived")))
    with store.connect() as con:
        if args.get("project") not in (None, ""):
            name = str(args["project"]).strip()
            pid = None if name.lower() == "inbox" else _project_id({"project": name})
            rows = [t for t in rows if t.get("project_id") == pid]
        if args.get("column") not in (None, ""):
            cid = _column_id(con, args["column"])
            rows = [t for t in rows if t.get("column_id") == cid]
        if not args.get("include_done", True) and not args.get("archived"):
            rows = [t for t in rows if not t.get("done_at")]
        due = args.get("due")
        if due:
            today = store.now()[:10]
            from datetime import date, timedelta
            week = (date.fromisoformat(today) + timedelta(days=7)).isoformat()
            test = {"overdue": lambda d: d < today, "today": lambda d: d <= today, "week": lambda d: d <= week}.get(due)
            if not test:
                raise ToolError("due must be overdue, today or week.")
            rows = [t for t in rows if t.get("due_date") and not t.get("done_at") and test(t["due_date"])]
        out = {"tasks": [_task_view(con, t) for t in rows[:max(1, min(_int(args.get("limit", 200), "limit"), 500))]]}
        if args.get("with_board", True):
            out["columns"] = [{"id": c["id"], "name": c["name"], "is_done": bool(c["is_done"]), "count": c["count"]} for c in tasks.list_columns()]
            out["projects"] = [{"id": p["id"], "name": p["name"]} for p in tasks.list_projects(include_archived=False)]
        return out


def tasks_search(args):
    q = str(args.get("query") or "").strip()
    if not q:
        raise ToolError("query is required.")
    return tasks.search_tasks(q, limit=max(1, min(_int(args.get("limit", 20), "limit"), 50)))


def task_read(args):
    t = tasks.get_task(_int(args.get("task_id"), "task_id"))
    if not t:
        raise ToolError("Task not found.")
    with store.connect() as con:
        v = _task_view(con, t, full=True)
        v["done_history"] = store._rows(con.execute("SELECT done_at, due_date FROM task_completions WHERE task_id=? "
                                                    "ORDER BY done_at DESC LIMIT 20", (t["id"],)))
    return v


def task_create(args):
    pid = _project_id(args)
    with store.connect() as con:
        cid = _column_id(con, args.get("column"))
    tid = tasks.create_task(args.get("title"), project_id=None if pid == "keep" else pid, column_id=cid,
                            position=0 if args.get("top") else None, issue_key=args.get("issue_key"),
                            note=args.get("note") or "", checklist=_checklist_in(args.get("checklist")),
                            estimate_min=args.get("estimate_min"), due_date=args.get("due_date"), due_time=args.get("due_time"),
                            priority=args.get("priority"), recur_rule=args.get("repeat"))
    return task_read({"task_id": tid})


def task_update(args):
    tid = _int(args.get("task_id"), "task_id")
    cur = tasks.get_task(tid)
    if not cur:
        raise ToolError("Task not found.")
    f = {}
    for k in ("title", "issue_key", "estimate_min", "due_date", "due_time", "priority"):
        if k in args:
            f[k] = args[k]
    if "repeat" in args:
        f["recur"] = args["repeat"]
    if "note" in args:
        f["note"] = args["note"]
    if args.get("append_note"):
        base = f.get("note", cur.get("note") or "")
        f["note"] = (base.rstrip() + "\n\n" if base.strip() else "") + str(args["append_note"]).strip()
    if "checklist" in args:
        f["checklist"] = _checklist_in(args["checklist"])
    if args.get("check_items"):  # tick items by their text (or index)
        items = f.get("checklist", cur.get("checklist") or [])
        for want in args["check_items"]:
            for i, it in enumerate(items):
                if (isinstance(want, int) and want == i) or (str(want).strip().lower() == it["text"].strip().lower()):
                    it["done"] = True
        f["checklist"] = items
    pid = _project_id(args)
    if pid != "keep":
        f["project_id"] = pid
    if not f:
        raise ToolError("Nothing to change.")
    tasks.update_task(tid, **f)
    return task_read({"task_id": tid})


def task_move(args):
    tid = _int(args.get("task_id"), "task_id")
    with store.connect() as con:
        cid = _column_id(con, args.get("column"))
    if cid is None:
        raise ToolError("column is required.")
    res = tasks.move_task(tid, cid, position=0 if args.get("top") else args.get("position"))
    v = task_read({"task_id": tid})
    if res and res.get("recurred"):
        v["note_for_you"] = f"A repeating task was completed instead: it stays in place, next due {res['recurred']}."
    if args.get("log"):
        v["logged"] = _log_line(str(args["log"]), v)
    return v


def task_complete(args):
    tid = _int(args.get("task_id"), "task_id")
    if not tasks.get_task(tid):
        raise ToolError("Task not found.")
    res = tasks.complete_task(tid)
    v = task_read({"task_id": tid})
    if res and res.get("recurred"):
        v["note_for_you"] = f"Repeating task: ticked for today, next due {res['recurred']}."
    elif res is None:
        v["note_for_you"] = "It was already done."
    if args.get("log"):
        text = str(args["log"]).strip()
        tasks.update_task(tid, note=((v.get("note") or "").rstrip() + "\n\n" if (v.get("note") or "").strip() else "")
                          + f"[{store.now()[:16]}] Done: {text}")
        v["logged"] = _log_line(text, v)
    return v


def _log_page():
    day = store.now()[:10]
    nb = _find_or_make("notebook", LOG_NOTEBOOK, create=True)
    sid = _find_or_make("section", day[:7], parent=nb, create=True)
    with store.connect() as con:
        r = con.execute("SELECT id FROM pages WHERE section_id=? AND title=? ORDER BY id LIMIT 1", (sid, day)).fetchone()
    return r[0] if r else notes.create_page(sid, day)


def _log_line(text, task=None):
    text = " ".join(str(text or "").split())
    if not text:
        raise ToolError("text is required.")
    pid = _log_page()
    ref = ""
    if task:
        ref = f" <i>(task #{task['id']}: {escape(task['title'])}" + (f" · {escape(task['issue_key'])}" if task.get("issue_key") else "") + ")</i>"
    page = notes.get_page(pid)
    notes.save_page(pid, None, (page.get("html") or "") + f"<p><b>{store.now()[11:16]}</b> {escape(text)}{ref}</p>")
    return {"page_id": pid, "page": page["title"]}


def work_log(args):
    task = None
    if args.get("task_id") not in (None, ""):
        task = tasks.get_task(_int(args.get("task_id"), "task_id"))
        if not task:
            raise ToolError("Task not found.")
    text = str(args.get("text") or "")
    if args.get("issue_key") and str(args["issue_key"]).upper() not in text.upper():
        text = f"{str(args['issue_key']).upper()}: {text}"
    return _log_line(text, task)


def work_log_read(args):
    days = max(1, min(_int(args.get("days", 7), "days"), 92))
    from datetime import date, timedelta
    since = (date.fromisoformat(store.now()[:10]) - timedelta(days=days - 1)).isoformat()
    with store.connect() as con:
        rows = con.execute("SELECT p.id, p.title, p.text FROM pages p JOIN sections s ON s.id=p.section_id "
                           "JOIN notebooks n ON n.id=s.notebook_id WHERE n.name=? COLLATE NOCASE AND p.title>=? "
                           "AND p.title GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' "
                           "ORDER BY p.title DESC", (LOG_NOTEBOOK, since)).fetchall()
        done = store._rows(con.execute("SELECT task_id, title, done_at FROM task_completions WHERE done_at>=? "
                                       "ORDER BY done_at DESC", (since,)))
    return {"log": [{"day": r[1], "page_id": r[0], "text": (r[2] or "")[:TEXT_MAX]} for r in rows], "tasks_done": done}


# ---------------------------------------------------------------- test cases (per issue: Jira key or LOCAL-n)

TEST_OUT = ("id", "title", "steps", "expected", "env", "result", "bug_url", "note", "updated")


def _test_key(args):
    """The issue the test cases belong to: key, or the Jira key of task_id."""
    if args.get("task_id") not in (None, ""):
        t = tasks.get_task(_int(args.get("task_id"), "task_id"))
        if not t:
            raise ToolError("Task not found.")
        if not t.get("issue_key"):
            raise ToolError("This task card has no Jira key: link it to an issue first (task_update issue_key=...).")
        return t["issue_key"]
    key = _keys([args.get("key")])
    if not key:
        raise ToolError("Give key (Jira key) or task_id.")
    return key[0]


def tests_list(args):
    if args.get("package_id") not in (None, ""):
        p = store.get_package(_int(args.get("package_id"), "package_id"))
        if not p:
            raise ToolError("Package not found.")
        keys = p.get("keys", [])
    else:
        keys = [_test_key(args)]
    found = store.tests_for(keys)
    return {k: [{f: t.get(f) for f in TEST_OUT} for t in found.get(k, [])] for k in keys}


def test_add(args):
    key = _test_key(args)
    cases = args.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ToolError("cases must be a list of {title, steps, expected, env, note}.")
    if len(cases) > 200:
        raise ToolError("At most 200 test cases per call.")
    for c in cases:  # all checked before any is written
        if not isinstance(c, dict) or not str(c.get("title") or "").strip():
            raise ToolError("Every test case needs a title.")
        if c.get("env") not in (None, "") and str(c["env"]).upper() not in store.ENVS:
            raise ToolError(f"env must be one of {', '.join(store.ENVS)}.")
    ids = []
    for c in cases:
        ids.append(store.add_test(key, title=str(c["title"]).strip()[:500], steps=str(c.get("steps") or ""),
                                  expected=str(c.get("expected") or ""), env=str(c.get("env") or "TEST").upper(),
                                  note=str(c.get("note") or "")))
    return {"key": key, "added": len(ids), "test_ids": ids}


def test_update(args):
    tid = _int(args.get("test_id"), "test_id")
    with store.connect() as con:
        if not con.execute("SELECT 1 FROM tests WHERE id=?", (tid,)).fetchone():
            raise ToolError("Test case not found.")
    f = {k: args[k] for k in ("title", "steps", "expected", "result", "bug_url", "note") if k in args}
    if "env" in args:
        f["env"] = str(args["env"] or "").upper()
    if not f:
        raise ToolError("Nothing to change.")
    store.update_test(tid, **f)
    with store.connect() as con:
        r = con.execute("SELECT * FROM tests WHERE id=?", (tid,)).fetchone()
    return {k: r[k] for k in TEST_OUT + ("issue_key",)}


# ---------------------------------------------------------------- bugs (local items LOCAL-n of type Bug; Jira bugs read-only)

BUG_PROJECT = "Bugs"  # bug_create(board=true) puts the card in this Tasks project


def _bug_view(con, r, full=False):
    v = {"key": r["key"], "summary": r["summary"], "status": r["status"], "priority": r["priority"],
         "system": r["system"] if "system" in r.keys() else "", "env": r["env"] if "env" in r.keys() else "",
         "local": bool(r["local"]) if "local" in r.keys() else False, "updated": r["updated"]}
    try:
        v["links"] = json.loads(r["links"] or "[]") if "links" in r.keys() else []
    except ValueError:
        v["links"] = []
    if not v["local"]:
        v["type"] = r["type"]
    if full:
        v["description"] = (r["description"] or "")[:TEXT_MAX]
        v["created"] = r["created"]
    t = con.execute("SELECT id FROM tasks WHERE issue_key=?", (r["key"],)).fetchone()
    if t:
        v["task_id"] = t[0]
    return {k: x for k, x in v.items() if x not in (None, "", [])}


def bugs_list(args):
    closed = bool(args.get("include_closed"))
    with store.connect() as con:
        q = "SELECT * FROM issues WHERE local=1 AND type='Bug'" + ("" if closed else " AND status_cat!='done'")
        rows = con.execute(q + " ORDER BY updated DESC").fetchall()
        if args.get("system"):
            rows = [r for r in rows if (r["system"] or "").lower() == str(args["system"]).lower()]
        if args.get("status"):
            rows = [r for r in rows if r["status"] == args["status"]]
        out = {"local_bugs": [_bug_view(con, r) for r in rows]}
        if args.get("include_jira"):
            jq = ("SELECT * FROM issues WHERE local=0 AND type IN ('Bug','Defect')" + ("" if closed else " AND status_cat!='done'")
                  + " ORDER BY updated DESC LIMIT 200")
            out["jira_bugs"] = [_bug_view(con, r) for r in con.execute(jq)]
    return out


def bug_read(args):
    key = _keys([args.get("key")])
    if not key:
        raise ToolError("key is required.")
    with store.connect() as con:
        r = con.execute("SELECT * FROM issues WHERE key=?", (key[0],)).fetchone()
        if not r:
            raise ToolError("Bug not found in Radar.")
        v = _bug_view(con, r, full=True)
        v["comments"] = [{"text": n["text"], "created": n["created"]} for n in
                         con.execute("SELECT text, created FROM notes WHERE issue_key=? ORDER BY created, id", (key[0],))]
        v["tests"] = [{k: t[k] for k in ("id", "title", "result")} for t in
                      con.execute("SELECT id, title, result FROM tests WHERE issue_key=? ORDER BY position, id", (key[0],))]
        v["failed_tests_pointing_here"] = [{"test_id": t[0], "issue_key": t[1], "title": t[2]} for t in con.execute(
            "SELECT id, issue_key, title FROM tests WHERE note LIKE ? OR bug_url LIKE ?", (f"%{key[0]}%", f"%{key[0]}%"))]
    return v


def bug_create(args):
    fields = {k: args[k] for k in ("summary", "description", "priority", "system", "env", "status") if args.get(k) not in (None, "")}
    fields["type"] = "Bug"
    if args.get("links") not in (None, "", []):
        fields["links"] = args["links"]
    if "env" in fields:
        fields["env"] = str(fields["env"]).upper()
    test = None
    if args.get("from_test_id") not in (None, ""):
        with store.connect() as con:
            test = con.execute("SELECT * FROM tests WHERE id=?", (_int(args["from_test_id"], "from_test_id"),)).fetchone()
        if not test:
            raise ToolError("Test case not found.")
        links = local_items._links(fields.get("links"))
        if test["issue_key"] and not local_items.is_local(test["issue_key"]) and test["issue_key"] not in links:
            links.append(test["issue_key"])  # the bug points at the issue whose test failed
        fields["links"] = links
        if not fields.get("env") and test["env"]:
            fields["env"] = test["env"]
    key = local_items.create(fields)
    out = {"key": key}
    if test:
        note = (test["note"] or "").strip()
        store.update_test(test["id"], result="fail", note=(note + "\n" if note else "") + f"Bug: {key}")
        out["test"] = {"test_id": test["id"], "issue_key": test["issue_key"], "result": "fail"}
    if args.get("board"):
        pid = _project_id({"project": BUG_PROJECT, "create_missing": True})
        with store.connect() as con:
            cid = _column_id(con, args.get("column"))
        s = str(fields.get("summary") or "")
        out["task_id"] = tasks.create_task(s, project_id=pid, column_id=cid, issue_key=key,
                                           priority={"Highest": 1, "High": 2, "Medium": 3, "Low": 4}.get(fields.get("priority") or "Medium"))
    if args.get("package_id") not in (None, ""):
        store.add_to_package(_int(args["package_id"], "package_id"), [key])
        out["package_id"] = int(args["package_id"])
    out["bug"] = bug_read({"key": key})
    return out


def bug_update(args):
    key = _keys([args.get("key")])
    if not key:
        raise ToolError("key is required.")
    key = key[0]
    if not local_items.is_local(key):
        raise ToolError("Only Radar's own bugs (LOCAL-n) can be changed; Jira bugs are read-only here.")
    fields = {k: args[k] for k in ("summary", "description", "priority", "system", "env", "status", "links") if k in args}
    if "env" in fields and fields["env"]:
        fields["env"] = str(fields["env"]).upper()
    if args.get("append_description"):
        with store.connect() as con:
            r = con.execute("SELECT description FROM issues WHERE key=?", (key,)).fetchone()
        base = fields.get("description", (r[0] if r else "") or "")
        fields["description"] = (base.rstrip() + "\n\n" if base.strip() else "") + str(args["append_description"]).strip()
    if not fields and not args.get("comment"):
        raise ToolError("Nothing to change.")
    local_items.update(key, fields)
    if args.get("comment"):
        store.add_note(key, f"{args['comment']}".strip())
    return bug_read({"key": key})


# ---------------------------------------------------------------- follow-ups (what the user waits on from others)

FU_OUT = ("id", "title", "detail", "person", "kind", "status", "priority", "system", "decision", "keys", "source", "due_date",
          "sent_at", "nudged_at", "done_at", "created")


def _fu(f):
    return {k: f[k] for k in FU_OUT if f.get(k) not in (None, "", [])}


def followups_list(args):
    st = str(args.get("status") or "active")
    rows = followups.list_followups(st, key=(args.get("key") or None), person=(args.get("person") or None))
    return {"followups": [_fu(f) for f in rows], "counts": followups.counts(), "people": followups.people()}


def followup_create(args):
    items = args.get("items")
    if items is None:
        items = [{k: v for k, v in args.items() if k != "items"}]
    if not isinstance(items, list) or not items:
        raise ToolError("items must be a non-empty list.")
    for n, it in enumerate(items, 1):  # all or nothing: check every item before writing any
        try:
            followups._clean({**it, "title": it.get("title")})
        except ValueError as e:
            raise ToolError(f"Item {n}: {e}") from None
    made = [followups.create(it) for it in items]
    return {"created": [_fu(f) for f in made], "counts": followups.counts()}


def followup_update(args):
    fid = _int(args.get("id"), "id")
    if not followups.get(fid):
        raise ToolError("Follow-up not found.")
    fields = {k: args[k] for k in ("title", "detail", "person", "kind", "keys", "source", "due_date", "priority", "system", "decision") if k in args}
    if args.get("append_detail"):
        base = followups.get(fid)["detail"] or ""
        fields["detail"] = (base.rstrip() + "\n" if base.strip() else "") + str(args["append_detail"]).strip()
    if fields:
        followups.update(fid, fields)
    if args.get("action"):
        followups.act(fid, str(args["action"]))
    elif not fields:
        raise ToolError("Nothing to change.")
    return _fu(followups.get(fid))


def rules_text():
    """The user's 'AI rules' note page (plain text), or ''."""
    try:
        with store.connect() as con:
            marks = ",".join("?" * len(RULES_TITLES))
            r = con.execute(f"SELECT text FROM pages WHERE lower(trim(title)) IN ({marks}) ORDER BY updated DESC LIMIT 1",
                            RULES_TITLES).fetchone()
    except Exception:
        return ""
    return (r[0] or "").strip()[:RULES_MAX] if r else ""


def package_create(args):
    keys = _keys(args.get("keys"))  # checked first: a bad key must not leave an empty package behind
    pid = store.create_package(args.get("name"), args.get("description") or "", args.get("target_date") or "",
                               args.get("stage") or "planning", None, args.get("kind") or "release")
    if keys:
        store.add_to_package(pid, keys)
    return package_read({"package_id": pid})


def package_update(args):
    pid = _int(args.get("package_id"), "package_id")
    if not store.get_package(pid):
        raise ToolError("Package not found.")
    store.update_package(pid, name=args.get("name"), description=args.get("description"), target_date=args.get("target_date"),
                         status=args.get("status"), stage=args.get("stage"))
    return package_read({"package_id": pid})


def package_add_items(args):
    pid = _int(args.get("package_id"), "package_id")
    n = store.add_to_package(pid, _keys(args.get("keys")))
    return {"added": n, "note": "Issues not fetched yet show their Jira data after Radar's next sync or fetch."}


def package_remove_items(args):
    pid = _int(args.get("package_id"), "package_id")
    if not store.get_package(pid):
        raise ToolError("Package not found.")
    keys = _keys(args.get("keys"))
    store.remove_from_package(pid, keys)
    return {"removed": keys}


def package_set_dependencies(args):
    pid = _int(args.get("package_id"), "package_id")
    fields = {k: args[k] for k in ("conf", "conf_none", "db_script", "rollback", "db_none", "impact") if k in args}
    if not fields:
        raise ToolError("Give at least one of conf, conf_none, db_script, rollback, db_none, impact.")
    store.set_release(pid, fields)
    return package_read({"package_id": pid})["dependency_report"]


def package_add_check(args):
    pid = _int(args.get("package_id"), "package_id")
    cid = store.add_check(pid, args.get("title"))
    return {"check_id": cid}


def package_update_check(args):
    cid = _int(args.get("check_id"), "check_id")
    store.update_check(cid, state=args.get("state"), note=args.get("note"), title=args.get("title"))
    return {"ok": True}


def code_trace(args):
    keys = _keys(args.get("keys"))
    if not keys:
        raise ToolError("Give at least one issue key.")
    st = codetrace.settings()
    if not st["repos"]:
        raise ToolError(f"No code repositories set up. The user adds them in {APP_NAME} > Settings > Code trace.")
    out = codetrace.trace(keys[:20])
    paths = {r["name"]: r["path"] for r in st["repos"]}
    for r in out["repos"]:
        r["path"] = paths.get(r["name"])
        for b in r["branches"]:
            b["git_ref"] = b.pop("ref").replace("refs/remotes/", "").replace("refs/heads/", "") or None
    out["note"] = ("Commits are matched by the issue key in the commit message, last %d days, merges skipped. "
                   "Read files of a branch with `git -C <path> show <git_ref>:<file>`; never write to the repository."
                   % out["days"])
    return out


def code_compare(args):
    repo, base, target = (str(args.get(k) or "").strip() for k in ("repo", "base", "target"))
    if not (repo and base and target):
        raise ToolError("Give repo, base (e.g. master or a release) and target (e.g. develop).")
    out = codetrace.compare(repo, base, target)
    with store.connect() as con:
        for g in out["not_moved"] + out["partly"] + out["moved"] + out["base_only"]:
            b = _issue_brief(con, g["key"])
            g["summary"], g["status"] = b.get("summary"), b.get("status")
    codetrace.attach_lines(out["not_moved"] + out["partly"] + out["moved"] + out["base_only"])
    out["moved"] = [{k: g[k] for k in ("key", "summary", "last", "line", "line_stale") if k in g} for g in out["moved"]]
    for k in out["keyless"]:
        k.pop("full", None)
    out["path"] = next((r["path"] for r in codetrace.settings()["repos"] if r["name"] == repo), None)
    out["note"] = ("Issues are compared, not commits: not_moved = has commits on target, none on base; moved = some "
                   "commit is on base too; base_only = only on base (e.g. a hotfix not merged back); keyless = commits on "
                   "target without an issue key, not on base (cherry-picked copies left out), with their files; partly = some "
                   "commit is on base, but left_commits are still only on target (count in left). "
                   "line = the one-line summary already written (line_stale: commits came after it). Read a commit with "
                   "`git -C <path> show --stat <sha>`; never write to the repository.")
    return out


def code_issue_detail(args):
    key = (args.get("key") or "").strip().upper()
    if not codetrace.settings()["repos"]:
        raise ToolError(f"No code repositories set up. The user adds them in {APP_NAME} > Settings > Code trace.")
    try:
        out = codetrace.issue_detail(key)
    except ValueError as e:
        raise ToolError(str(e))
    ln = codetrace.lines_for([key]).get(key)
    if ln:
        out["line"] = ln
    out["note"] = ("Every commit under the key (message, a merge naming it, or linked by the user), newest first, last %d "
                   "days. Read one with `git -C <path> show --stat <sha>` and then the diff of the files that matter; "
                   "never write to the repository." % out["days"])
    return out


def code_link_suggest(args):
    items = args.get("items")
    if isinstance(items, dict):
        items = [items]
    try:
        return codetrace.suggest_links(items)
    except ValueError as e:
        raise ToolError(str(e))


def code_lines_write(args):
    items = args.get("items")
    if isinstance(items, dict):
        items = [items]
    try:
        return codetrace.save_lines(items, by="agent")
    except ValueError as e:
        raise ToolError(str(e))


def code_check_read(args):
    pid = _int(args.get("package_id"), "package_id")
    p = store.get_package(pid)
    if not p:
        raise ToolError("Package not found.")
    s = codetrace.summary(p["keys"]) if codetrace.settings()["repos"] else {"keys": {}}
    checks = codetrace.checks_for_package(pid)
    with store.connect() as con:
        issues = []
        for k in p["keys"]:
            b = _issue_brief(con, k)
            c = checks.get(k) or {}
            issues.append({"key": k, "summary": b.get("summary"), "status": b.get("status"),
                           "branches": s["keys"].get(k, {}), "verdict": c.get("verdict", "unknown"),
                           "note": c.get("note", ""), "checked": c.get("checked")})
    st = codetrace.package_status(pid, p["keys"]) if codetrace.settings()["repos"] else {"targets": {}, "in_target": {}}
    for i in issues:
        i["releases"] = s.get("releases", {}).get(i["key"], {})
        i["in_target"] = st["in_target"].get(i["key"], {})
    return {"package": p["name"], "targets": st["targets"], "issues": issues}


def code_check_write(args):
    pid = _int(args.get("package_id"), "package_id")
    key = (args.get("key") or "").strip().upper()
    if args.get("verdict") is None and args.get("note") is None:
        raise ToolError("Give a verdict and/or a note.")
    c = codetrace.save_check(pid, key, verdict=args.get("verdict"), note=args.get("note"), by="agent")
    return {"key": key, "verdict": c["verdict"], "branches_seen": c["branches"], "note_length": len(c["note"])}


# ---------------------------------------------------------------- tool table

def _s(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


STR, INT, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
KEYS = {"oneOf": [{"type": "array", "items": STR}, STR], "description": "Jira keys, e.g. [\"ABC-1234\"]"}
CONTENT = {"html": dict(STR, description="Page HTML (allow-list, see server instructions)"),
           "text": dict(STR, description="Plain text instead of html")}

# name: (function, writes?, description, input schema)
TOOLS = {
    "notes_search": (notes_search, False, "Full-text search over all note pages (titles and bodies). Returns page ids, titles, notebook/section and a snippet.",
                     _s({"query": STR, "limit": dict(INT, description="1-50, default 20")}, ["query"])),
    "notes_tree": (notes_tree, False, "Notebooks > sections > pages (ids and titles only).",
                   _s({"include_pages": dict(BOOL, description="default true")})),
    "notes_read_page": (notes_read_page, False, "Read one page: plain text (default) or its HTML (format=html, needed before editing it by hand).",
                        _s({"page_id": INT, "format": {"type": "string", "enum": ["text", "html"]}}, ["page_id"])),
    "notes_pages_for_issue": (notes_pages_for_issue, False, "Note pages that mention a Jira key.", _s({"key": STR}, ["key"])),
    "packages_list": (packages_list, False, "Packages (releases and tracking lists) with stage, target date, item count, dependency report and checklist state.",
                      _s({"include_closed": dict(BOOL, description="default false")})),
    "package_read": (package_read, False, "One package in full: description, stage, dependency report (config / DB script / rollback / impact), release checklist and its issues (summary, status, effort, test results).",
                     _s({"package_id": INT}, ["package_id"])),
    "issue_read": (issue_read, False, "One Jira issue from Radar's local copy plus the analyst's data: issue notes, test cases, effort, packages, linked note pages.",
                   _s({"key": STR}, ["key"])),
    "notes_create_page": (notes_create_page, True, "Create a note page. Target either section_id, or notebook (+ section, default 'General') by name; create_missing=true creates them.",
                          _s(dict({"title": STR, "section_id": INT, "notebook": STR, "section": STR, "create_missing": BOOL,
                                   "icon": dict(STR, description="one emoji")}, **CONTENT), ["title"])),
    "notes_update_page": (notes_update_page, True, "Change a page: new title and/or content. mode=append (default) adds to the end, mode=replace overwrites the whole page.",
                          _s(dict({"page_id": INT, "title": STR, "mode": {"type": "string", "enum": ["append", "replace"]}}, **CONTENT), ["page_id"])),
    "notes_create_section": (notes_create_section, True, "Create a section in a notebook (by notebook_id or notebook name).",
                             _s({"name": STR, "notebook_id": INT, "notebook": STR, "create_missing": BOOL}, ["name"])),
    "notes_create_notebook": (notes_create_notebook, True, "Create a notebook (it gets a 'General' section).", _s({"name": STR}, ["name"])),
    "notes_move_page": (notes_move_page, True, "Move one page (page_id) or several (page_ids) to another section: section_id, or notebook (+ section, default 'General') by name; create_missing=true creates them.",
                        _s({"page_id": INT, "page_ids": {"type": "array", "items": INT}, "section_id": INT, "notebook": STR, "section": STR,
                            "create_missing": BOOL})),
    "notes_move_section": (notes_move_section, True, "Move a section (with all its pages) to another notebook (notebook_id or notebook name).",
                           _s({"section_id": INT, "notebook_id": INT, "notebook": STR, "create_missing": BOOL}, ["section_id"])),
    "notes_rename": (notes_rename, True, "Rename a notebook or a section.",
                     _s({"kind": {"type": "string", "enum": ["notebook", "section"]}, "id": INT, "name": STR}, ["kind", "id", "name"])),
    "tasks_list": (tasks_list, False, "Task cards on the Kanban board with column, project, Jira key, due date, priority, checklist progress; plus the board's columns and projects. Filters: project (name or 'Inbox'), column (name), due (overdue / today / week), include_done, archived (old done cards).",
                   _s({"project": STR, "column": STR, "due": {"type": "string", "enum": ["overdue", "today", "week"]}, "include_done": BOOL,
                       "archived": BOOL, "limit": INT, "with_board": BOOL})),
    "tasks_search": (tasks_search, False, "Find task cards by words in the title or Jira key (open cards first).", _s({"query": STR, "limit": INT}, ["query"])),
    "task_read": (task_read, False, "One task card in full: note, checklist, due, focus time, linked note page, done history.", _s({"task_id": INT}, ["task_id"])),
    "work_log_read": (work_log_read, False, "What was done recently: the work log pages of the last N days (default 7) and the tasks ticked done.", _s({"days": INT})),
    "task_create": (task_create, True, "Create a task card. project by name ('Inbox' / empty = none; create_missing=true creates it), column by name (default: first open column), priority 1 (highest) - 4, due_date YYYY-MM-DD, due_time HH:MM, checklist as a list of lines ('[x] ' = done), repeat: days:N (days:1 = every day), weekdays, weekly:0,2 (0 = Monday), weeks:N, monthly:D, yearly:MM-DD.",
                    _s({"title": STR, "project": STR, "project_id": INT, "create_missing": BOOL, "column": STR, "top": BOOL, "issue_key": STR,
                        "note": STR, "checklist": {"type": "array", "items": STR}, "estimate_min": INT, "due_date": STR, "due_time": STR,
                        "priority": INT, "repeat": STR}, ["title"])),
    "task_update": (task_update, True, "Change a task card: title, note (replace) or append_note (add to the end), checklist (replace) or check_items (tick items by text or index), project, Jira key, due date / time, priority, repeat. Empty due_date clears it.",
                    _s({"task_id": INT, "title": STR, "note": STR, "append_note": STR, "checklist": {"type": "array", "items": STR},
                        "check_items": {"type": "array", "items": {"oneOf": [STR, INT]}}, "project": STR, "project_id": INT, "create_missing": BOOL,
                        "issue_key": STR, "estimate_min": INT, "due_date": STR, "due_time": STR, "priority": INT, "repeat": STR}, ["task_id"])),
    "task_move": (task_move, True, "Move a task card to another column (by name, e.g. 'In progress'; 'done' = the Done column). Optional log = one line for the work log.",
                  _s({"task_id": INT, "column": STR, "top": BOOL, "position": INT, "log": STR}, ["task_id", "column"])),
    "task_complete": (task_complete, True, "Tick a task done (a repeating one moves to its next date). log = what was done and how: added to the card's note and to today's work log page.",
                      _s({"task_id": INT, "log": STR}, ["task_id"])),
    "tests_list": (tests_list, False, "Test cases of one issue (key, or the Jira key of task_id) or of every issue in a package (package_id), with ids and results.",
                   _s({"key": STR, "task_id": INT, "package_id": INT})),
    "test_add": (test_add, True, "Add test cases to an issue (key, or the card's Jira key via task_id): cases = list of {title, steps, expected, env (DEV / TEST / PREPROD / PROD, default TEST), note}. New cases start as not run. Use it to turn a test document into cases.",
                 _s({"key": STR, "task_id": INT, "cases": {"type": "array", "items": {"type": "object", "properties": {
                     "title": STR, "steps": STR, "expected": STR, "env": STR, "note": STR}, "required": ["title"]}}}, ["cases"])),
    "test_update": (test_update, True, "Change a test case: result (todo / pass / fail / blocked), bug_url (link to the bug), note, title, steps, expected, env.",
                    _s({"test_id": INT, "result": {"type": "string", "enum": list(store.TEST_RESULTS)}, "bug_url": STR, "note": STR,
                        "title": STR, "steps": STR, "expected": STR, "env": STR}, ["test_id"])),
    "bugs_list": (bugs_list, False, "Radar's own bugs (LOCAL-n): status, priority, system, env, linked Jira issues, card. Filters: status, system, include_closed. include_jira=true also lists open Jira Bugs / Defects (read-only).",
                  _s({"status": {"type": "string", "enum": list(local_items.STATUSES)}, "system": STR, "include_closed": BOOL, "include_jira": BOOL})),
    "bug_read": (bug_read, False, "One bug in full: description, comments, its test cases and the failed test cases that point at it.", _s({"key": STR}, ["key"])),
    "bug_create": (bug_create, True, "Open a bug in Radar (LOCAL-n, nothing goes to Jira). priority: Highest / High / Medium / Low; system e.g. " + ", ".join(local_items.SYSTEMS) + "; env DEV / TEST / PREPROD / PROD; links = related Jira keys. from_test_id: the failed test case (it is marked failed, gets 'Bug: LOCAL-n' in its note, and its issue is linked). board=true adds a card in the Tasks project 'Bugs'; package_id adds it to a package.",
                   _s({"summary": STR, "description": STR, "priority": {"type": "string", "enum": list(local_items.PRIORITIES)}, "system": STR, "env": STR,
                       "links": KEYS, "from_test_id": INT, "board": BOOL, "column": STR, "package_id": INT}, ["summary"])),
    "bug_update": (bug_update, True, "Change one of Radar's own bugs: status (Open, In Dev, In Test, Closed, Rejected), summary, description or append_description, priority, system, env, links; comment = a dated comment line on the bug.",
                   _s({"key": STR, "status": {"type": "string", "enum": list(local_items.STATUSES)}, "summary": STR, "description": STR,
                       "append_description": STR, "priority": {"type": "string", "enum": list(local_items.PRIORITIES)}, "system": STR, "env": STR,
                       "links": KEYS, "comment": STR}, ["key"])),
    "followups_list": (followups_list, False, "Follow-ups: what the user is waiting on from someone (a developer, tester, the business), each optionally linked to Jira issues. status: active (default: open + waiting) | open (not asked yet) | waiting (asked) | done | all. Filter by person or key.",
                       _s({"status": {"type": "string", "enum": ["active", "open", "waiting", "done", "all"]}, "person": STR, "key": STR})),
    "followup_create": (followup_create, True, "Add follow-ups. One item: title (+ detail, person, kind feedback/bug/question/decision, priority high/medium/low, system e.g. DEMO / Backend / Web / Mobile, decision = the user's own decision note, keys, source, due_date YYYY-MM-DD, status open|waiting|dropped). Many: items=[{...}] (all or nothing). Use for feedback lists sent to developers, open questions, things to check later.",
                        _s({"title": STR, "detail": STR, "person": STR, "kind": {"type": "string", "enum": list(followups.KINDS)}, "keys": KEYS, "source": STR,
                            "due_date": STR, "priority": {"type": "string", "enum": list(followups.PRIORITIES)}, "system": STR, "decision": STR,
                            "status": {"type": "string", "enum": ["open", "waiting", "dropped"]}, "items": {"type": "array", "items": {"type": "object"}}})),
    "followup_update": (followup_update, True, "Change a follow-up: title, detail or append_detail, person, kind, priority, system, decision, keys (replaces the list), source, due_date; action: asked (the user asked; waiting from now) | nudge (asked again) | done | drop | reopen.",
                        _s({"id": INT, "title": STR, "detail": STR, "append_detail": STR, "person": STR, "kind": {"type": "string", "enum": list(followups.KINDS)},
                            "keys": KEYS, "source": STR, "due_date": STR, "priority": {"type": "string", "enum": list(followups.PRIORITIES)}, "system": STR,
                            "decision": STR, "action": {"type": "string", "enum": list(followups.ACTIONS)}}, ["id"])),
    "work_log": (work_log, True, "Add one line to today's work log page (notebook 'Work log' > YYYY-MM > YYYY-MM-DD): what was done and how. Optional task_id / issue_key for the reference.",
                 _s({"text": STR, "task_id": INT, "issue_key": STR}, ["text"])),
    "package_create": (package_create, True, "Create a package. kind: release (default) or list (tracking list). stage: planning, test, preprod, deploying, live, rolled_back.",
                       _s({"name": STR, "description": STR, "target_date": dict(STR, description="YYYY-MM-DD"),
                           "kind": {"type": "string", "enum": ["release", "list"]},
                           "stage": {"type": "string", "enum": list(store.PKG_STAGES)}, "keys": KEYS}, ["name"])),
    "package_update": (package_update, True, "Change a package's name, description, target date, status (open/closed) or stage.",
                       _s({"package_id": INT, "name": STR, "description": STR, "target_date": STR,
                           "status": {"type": "string", "enum": ["open", "closed"]},
                           "stage": {"type": "string", "enum": list(store.PKG_STAGES)}}, ["package_id"])),
    "package_add_items": (package_add_items, True, "Add Jira issues to a package.", _s({"package_id": INT, "keys": KEYS}, ["package_id", "keys"])),
    "package_remove_items": (package_remove_items, True, "Take Jira issues out of a package (the issues themselves stay).",
                             _s({"package_id": INT, "keys": KEYS}, ["package_id", "keys"])),
    "package_set_dependencies": (package_set_dependencies, True, "Fill the package's dependency report. Fields left out keep their value; conf_none / db_none mark a part as not needed.",
                                 _s({"package_id": INT, "conf": STR, "conf_none": BOOL, "db_script": STR, "rollback": STR,
                                     "db_none": BOOL, "impact": STR}, ["package_id"])),
    "package_add_check": (package_add_check, True, "Add a row to the package's release checklist.", _s({"package_id": INT, "title": STR}, ["package_id", "title"])),
    "code_trace": (code_trace, False, "Where issues are in the code: per repo and branch, commits naming the key (local git, read-only), plus each repo's folder to read the code.",
                   _s({"keys": KEYS}, ["keys"])),
    "code_compare": (code_compare, False, "Compare two branches of a repo per issue: what target (e.g. develop) holds that base (e.g. master or a release) does not, issues only on base, and keyless commits with their files. For 'what is waiting on develop / what can move to master'.",
                     _s({"repo": STR, "base": STR, "target": STR}, ["repo", "base", "target"])),
    "code_issue_detail": (code_issue_detail, False, "For the fit check of one issue: its Jira summary and description, and every commit under its key in every repo (full ids), to read the diffs.",
                          _s({"key": STR}, ["key"])),
    "code_lines_write": (code_lines_write, True, "Write one-line summaries of what came with issues in the code, with the fit check (shown on the Code screen and in the issue panel). items: [{key, line, fit, fit_key}], up to 200; line at most %d characters; fit: match / partial / mismatch / unclear; fit_key: the issue the commits probably belong to (mismatch). An empty line removes it." % codetrace.LINE_MAX,
                         _s({"items": {"type": "array", "items": _s({"key": STR, "line": STR, "fit": {"type": "string", "enum": list(codetrace.FITS)},
                                                                    "fit_key": STR}, ["key", "line"])}}, ["items"])),
    "code_link_suggest": (code_link_suggest, True, "Suggest the issue of keyless commits (from code_compare keyless); the user accepts or dismisses each on the Code screen. items: [{repo, sha, key}], up to 200.",
                          _s({"items": {"type": "array", "items": _s({"repo": STR, "sha": STR, "key": STR}, ["repo", "sha", "key"])}}, ["items"])),
    "code_check_read": (code_check_read, False, "A package's code check: per issue the branches with commits, the verdict and the note.",
                        _s({"package_id": INT}, ["package_id"])),
    "code_check_write": (code_check_write, True, "Record the code check of one issue in a package: verdict and a compact note (at most %d characters: what changed, how it works, where, what to test)." % codetrace.NOTE_MAX,
                         _s({"package_id": INT, "key": STR, "verdict": {"type": "string", "enum": list(codetrace.VERDICTS)},
                             "note": STR}, ["package_id", "key"])),
    "package_update_check": (package_update_check, True, "Tick a checklist row (state: open, done, na) and/or set its note. Ids come from package_read checklist items with kind=manual.",
                             _s({"check_id": INT, "state": {"type": "string", "enum": list(store.CHECK_STATES)}, "note": STR, "title": STR}, ["check_id"])),
}


def tool_list():
    out = []
    for name, (_, write, desc, schema) in TOOLS.items():
        if write and READONLY:
            continue
        out.append({"name": name, "description": desc, "inputSchema": schema,
                    "annotations": {"readOnlyHint": not write, "destructiveHint": False, "openWorldHint": False}})
    return out


def _areas(name):
    """Which screens of the open Radar window a write tool touches (they refresh themselves)."""
    if name.startswith("notes_") or name == "work_log":
        return ("notes",)
    if name.startswith("task"):
        return ("tasks",)
    if name.startswith("bug"):
        return ("issues", "tasks")  # a bug can get a card on the board
    if name.startswith(("test", "package", "code")):
        return ("issues",)  # packages, tests and local bugs come with the issue list
    if name.startswith("followup"):
        return ("followups",)
    return ("notes", "tasks", "issues", "followups")


def call_tool(name, args):
    entry = TOOLS.get(name)
    if not entry or (entry[1] and READONLY):
        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    try:
        result = entry[0](args or {})
        if entry[1]:
            try:
                store.mark_external(_areas(name))
            except OSError:
                traceback.print_exc(file=sys.stderr)  # the write itself succeeded; Radar just refreshes later
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1, default=str)}]}
    except (ToolError, ValueError) as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:  # keep serving; the trace goes to stderr (the agent's MCP log)
        traceback.print_exc(file=sys.stderr)
        return {"content": [{"type": "text", "text": f"{APP_NAME} error: {e}"}], "isError": True}


# ---------------------------------------------------------------- JSON-RPC over stdio

def _instructions():
    text = INSTRUCTIONS + ("\n- Read-only mode: write tools are off." if READONLY else "")
    rules = rules_text()
    if rules:
        text += "\n\n# The user's AI rules (note page \"AI rules\")\n" + rules
    return text


def handle(msg):
    """One request -> its response dict (None for notifications)."""
    method, mid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if mid is None:  # notification (initialized, cancelled ...)
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "radar", "title": f"{APP_NAME} notes and packages", "version": VERSION},
                  "instructions": _instructions()}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tool_list()}
    elif method == "tools/call":
        result = call_tool(params.get("name"), params.get("arguments"))
    elif method in ("resources/list", "prompts/list"):
        result = {method.split("/")[0]: []}
    elif method == "resources/templates/list":
        result = {"resourceTemplates": []}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(inp=None, out=None):
    inp = inp or sys.stdin.buffer
    out = out or sys.stdout.buffer
    for raw in inp:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            batch = msg if isinstance(msg, list) else [msg]
            resps = [r for r in (handle(m) for m in batch if isinstance(m, dict)) if r is not None]
            resp = resps if isinstance(msg, list) else (resps[0] if resps else None)
        if resp:
            out.write(json.dumps(resp, ensure_ascii=False).encode("utf-8") + b"\n")
            out.flush()


def main():
    try:
        serve()
    except (KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
