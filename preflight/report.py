"""Package report (self-contained HTML, print-friendly) and CSV export."""
import csv
import html
import io
import os
import pathlib
import shutil
import subprocess
import tempfile
from datetime import datetime

from . import config, local_items, store

EFFORT_TR = {"unknown": "Unknown", "given": "Given", "missing": "Not given", "partial": "Partial", "na": "No effort needed"}
RESULT_TR = {"todo": "Not run", "pass": "Passed", "fail": "Failed", "blocked": "Blocked"}
STATUS_CAT_TR = {"new": "To do", "indeterminate": "In progress", "done": "Done"}
STAGE_TR = {"planning": "Planning", "test": "In test", "preprod": "Preprod / UAT", "deploying": "Deployment steps",
            "live": "Live", "rolled_back": "Rolled back", "": "Not set"}
DEP_TR = {"yes": "Given", "none": "None", "": "Missing"}
CELL_MAX = 32_000  # Excel keeps at most 32,767 characters in a cell


def _e(v):
    return html.escape(str(v if v is not None else ""))


def _days(v):
    if v in (None, ""):
        return ""
    v = float(v)
    return str(int(v)) if v.is_integer() else str(v)


def _key_html(base, key):
    if local_items.is_local(key):  # the analyst's own item: there is no Jira page to link to
        return f"{_e(key)} <span class='muted'>(not in Jira)</span>"
    return f"<a href='{_e(base)}/browse/{_e(key)}'>{_e(key)}</a>"


def _db_states(r):
    """'Given' / 'None' / 'Missing' for the DB script and for the rollback script."""
    r = r or {}
    db, rb = bool((r.get("db_script") or "").strip()), bool((r.get("rollback") or "").strip())
    none = r.get("db_none") and not db and not rb
    return ("Given" if db else "None" if none else "Missing"), ("Given" if rb else "None" if none else "Missing")


def _dep_text(r, key):
    """Config or impact text for the report, or ('', 'None' / 'Missing') when there is none."""
    r = r or {}
    text = (r.get(key) or "").strip()
    if text:
        return text, None
    if key == "conf" and r.get("conf_none"):
        return None, "None"
    return None, "Missing"


def _dep_cell(state):
    cls = {"Given": "pass", "None": "na", "Missing": "fail"}.get(state, "todo")
    return f"<td><span class='res {cls}'>{_e(state)}</span></td>"


def _dependency_html(r):
    """Dependency report of the package (one block per package): a status row per part, then the texts and scripts."""
    s = store.release_summary(r)
    r = r or {}
    db_state, rb_state = _db_states(r)
    states = (("Configuration", DEP_TR[s["conf"]]), ("DB script", db_state), ("Rollback script", rb_state),
              ("Impact analysis", DEP_TR[s["impact"]]))
    head = "<table class='deps'><tr>" + "".join(f"<th>{_e(n)}</th>" for n, _ in states) + "</tr><tr>"
    head += "".join(_dep_cell(st) for _, st in states) + "</tr></table>"
    parts = []
    conf, _ = _dep_text(r, "conf")
    if conf:
        parts.append(f"<h4>Configuration</h4><div class='pre box'>{_e(conf)}</div>")
    if db_state == "Given":
        parts.append(f"<h4>DB script</h4><pre class='sql'>{_e(r['db_script'])}</pre>")
    if rb_state == "Given":
        parts.append(f"<h4>Rollback script</h4><pre class='sql'>{_e(r['rollback'])}</pre>")
    impact, _ = _dep_text(r, "impact")
    if impact:
        parts.append(f"<h4>Impact analysis</h4><div class='pre box'>{_e(impact)}</div>")
    return head + "".join(parts)


CHECK_TR = {"open": "Open", "done": "Done", "na": "Not needed"}


def _checklist_html(c):
    """Release checklist: automatic rows (Jira, tests, dependency report) and hand-ticked rows (security scan, own)."""
    cls = {"open": "fail", "done": "pass", "na": "na"}
    rows = []
    for x in c["items"]:
        kind = "Automatic" if x["kind"] == "auto" else "Checked by hand"
        info = x.get("detail") if x["kind"] == "auto" else x.get("note")
        rows.append(f"<tr><td>{_e(x['title'])}</td><td><span class='res {cls[x['state']]}'>{CHECK_TR[x['state']]}</span></td>"
                    f"<td class='muted'>{kind}</td><td>{_e(info or '')}</td></tr>")
    return ("<table><tr><th>Item</th><th>Status</th><th>How</th><th>Detail / note</th></tr>" + "".join(rows) + "</table>")


def _deps_word(s):
    ok = sum(1 for k in ("conf", "db", "impact") if s[k] in ("yes", "none"))
    return {"complete": "Complete", "partial": "Partial", "empty": "Missing"}[s["state"]], ok


def _issues_of(pkg):
    by_key = {i["key"]: i for i in store.list_issues()}
    keys = pkg["keys"]
    if pkg.get("kind") == "list":  # tracking list: the latest added first
        added = pkg.get("added") or {}
        keys = sorted(keys, key=lambda k: added.get(k) or "", reverse=True)
    return [by_key.get(k) or {"key": k, "summary": "", "effort": {"state": "unknown"}, "tests": {}} for k in keys]


def _added(pkg, key):
    v = (pkg.get("added") or {}).get(key) or ""
    try:
        return datetime.strptime(v[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return ""


def _release_cards(pkg, deps_word, deps_ok):
    c = pkg["checklist"]
    return (f"<div class='card'><span class='muted'>Release checklist</span><b>{'Ready' if c['ready'] else str(c['open']) + ' open'}</b>"
            f"<span class='muted'>{c['total'] - c['open']} / {c['total']} done or not needed</span></div>"
            f"<div class='card'><span class='muted'>Dependency info</span><b>{deps_word}</b>"
            f"<span class='muted'>{deps_ok} / 3 parts settled</span></div>")


VERDICT_TR = {"present": "In code", "partial": "Partly", "missing": "Not in code", "unknown": "Not checked"}
VERDICT_CLS = {"present": "pass", "partial": "partial", "missing": "fail", "unknown": "unknown"}


def _code_html(base, issues, checks):
    """Code check notes (0.60.0): verdict, branches the code trace showed at check time, the compact note."""
    out = []
    for i in issues:
        c = checks.get(i["key"])
        if not c:
            continue
        seen = ", ".join(f"{_e(b)} ({n})" for b, n in sorted((c.get("branches") or {}).items())) or "no commits found"
        who = "AI agent" if c.get("by") == "agent" else "analyst"
        out.append(
            "<div class='code'>"
            f"<div class='codeh'>{_key_html(base, i['key'])} <span>{_e(i.get('summary'))}</span> "
            f"<span class='res {VERDICT_CLS.get(c['verdict'], 'unknown')}'>{VERDICT_TR.get(c['verdict'], c['verdict'])}</span></div>"
            f"<div class='muted small'>Branches: {seen} · checked {_e((c.get('checked') or '')[:16])} by {who}</div>"
            + (f"<div class='pre codenote'>{_e(c['note'])}</div>" if (c.get("note") or "").strip() else "")
            + "</div>")
    return "".join(out)


def package_html(pid, include_notes=False):
    pkg = store.get_package(pid)
    if not pkg:
        return None
    base = config.load()["jira"]["base_url"].rstrip("/")
    issues = _issues_of(pkg)
    tests = store.tests_for(pkg["keys"])
    notes = store.notes_for(pkg["keys"]) if include_notes else {}
    effort_notes = store.effort_notes_for(pkg["keys"]) if include_notes else {}  # private like the issue notes
    deps_word, deps_ok = _deps_word(pkg["deps"])
    from .codetrace import checks_for_package
    code = _code_html(base, issues, checks_for_package(pid))
    t = pkg["tests"]
    total_tests = sum(t.values())
    eff = pkg["effort"]
    is_list = pkg.get("kind") == "list"

    rows = []
    for i in issues:
        e = i.get("effort") or {}
        ts = i.get("tests") or {}
        tsum = " · ".join(f"{RESULT_TR[r]} {ts[r]}" for r in ("pass", "fail", "blocked", "todo") if ts.get(r))
        rows.append(
            "<tr>"
            f"<td class='k'>{_key_html(base, i['key'])}</td>"
            f"<td>{_e(i.get('summary'))}</td><td>{_e(i.get('type'))}</td><td>{_e(i.get('status'))}</td>"
            f"<td>{_e(i.get('assignee'))}</td>"
            + ("<td class='effw'>" if i["key"] in effort_notes else "<td>")
            + f"<span class='eff {e.get('state', 'unknown')}'>{EFFORT_TR.get(e.get('state', 'unknown'))}</span>"
            f"{(' ' + _days(e.get('days')) + ' md') if e.get('days') else ''}"
            + (f"<div class='effx doc'>{_e(e['doc'])}</div>" if (e.get('doc') or '').strip() else "")
            + (f"<div class='effx'>{_e(effort_notes[i['key']])}</div>" if i["key"] in effort_notes else "")
            + "</td>"
            f"<td>{_e(tsum) or '<span class=muted>None</span>'}</td>"
            + (f"<td>{_added(pkg, i['key'])}</td>" if is_list else "")
            + "</tr>")

    details = []
    for i in issues:
        tl = tests.get(i["key"], [])
        nl = notes.get(i["key"], [])
        if not tl and not nl:
            continue
        block = [f"<h3>{_key_html(base, i['key'])} {_e(i.get('summary'))}</h3>"]
        if tl:
            block.append("<table class='tests'><tr><th>#</th><th>Test case</th><th>Steps</th><th>Expected</th>"
                         "<th>Environment</th><th>Result</th><th>Bug</th></tr>")
            for n, c in enumerate(tl, 1):
                bug = f"<a href='{_e(c['bug_url'])}'>link</a>" if c.get("bug_url") else ""
                block.append(
                    f"<tr><td>{n}</td><td>{_e(c['title'])}</td><td class='pre'>{_e(c['steps'])}</td>"
                    f"<td class='pre'>{_e(c['expected'])}</td><td>{_e(c['env'])}</td>"
                    f"<td><span class='res {c['result']}'>{RESULT_TR.get(c['result'])}</span></td><td>{bug}</td></tr>")
            block.append("</table>")
        if nl:
            block.append("<ul class='notes'>" + "".join(
                f"<li><span class='muted'>{_e(x['created'][:16])}</span> {_e(x['text'])}</li>" for x in nl) + "</ul>")
        details.append("".join(block))

    stamp = datetime.now().strftime("%d.%m.%Y %H:%M")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{_e(pkg['name'])} · Package Report</title>
<style>
body{{font:13px/1.45 "Segoe UI",system-ui,sans-serif;color:#141824;margin:32px auto;max-width:1180px;padding:0 20px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 10px}} h3{{font-size:14px;margin:22px 0 8px}}
.muted{{color:#6b7386}} a{{color:#2563eb;text-decoration:none}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0}}
.card{{border:1px solid #e3e6ed;border-radius:10px;padding:10px 14px;min-width:150px}}
.card b{{display:block;font-size:20px}}
table{{border-collapse:collapse;width:100%}} th,td{{border-bottom:1px solid #e3e6ed;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f4f5f8;font-weight:600}} td.k{{white-space:nowrap;font-weight:600}} td.pre{{white-space:pre-wrap}}
.eff,.res{{padding:1px 8px;border-radius:10px;font-size:12px;white-space:nowrap}}
.given,.pass{{background:#e3f4ea;color:#138a4b}} .missing,.fail{{background:#fbe5e5;color:#c62828}}
.partial,.blocked{{background:#fdf0d9;color:#9a5c00}} .na,.unknown,.todo{{background:#eceef3;color:#3b4254}}
ul.notes{{margin:6px 0 0;padding-left:18px}}
.effx{{font-size:12px;margin-top:4px;white-space:pre-wrap;word-break:break-word;color:#3b4254}} .effx.doc{{color:#6b7386}} td.effw{{min-width:200px}}
h4{{font-size:12px;margin:12px 0 4px;color:#3b4254;text-transform:uppercase;letter-spacing:.03em}}
pre.sql{{font:12px/1.45 Consolas,"Cascadia Mono",monospace;background:#f4f5f8;border:1px solid #e3e6ed;border-radius:8px;padding:8px 10px;white-space:pre-wrap;word-break:break-word;margin:0}}
.box{{border:1px solid #e3e6ed;border-radius:8px;padding:8px 10px}} .pre{{white-space:pre-wrap}}
.stage{{display:inline-block;padding:1px 10px;border-radius:10px;background:#e8eefc;color:#1d4ed8;font-weight:600}}
.code{{border:1px solid #e3e6ed;border-radius:8px;padding:8px 10px;margin:0 0 8px;break-inside:avoid}}
.codeh{{font-weight:600}} .codeh span{{font-weight:400}} .small{{font-size:12px}} .codenote{{margin-top:6px}}
.stage.live{{background:#e3f4ea;color:#138a4b}} .stage.rolled_back{{background:#fbe5e5;color:#c62828}} .stage.deploying{{background:#fdf0d9;color:#9a5c00}}
@media print{{body{{margin:0}} a{{color:inherit}}}}
</style></head><body>
<h1>{_e(pkg['name'])}</h1>
<div class="muted">{('Project: ' + _e(pkg['project_name']) + ' · ') if pkg.get('project_name') else ''}{'Tracking list' if is_list else '<span class="stage ' + _e(pkg.get('stage') or '') + '">' + _e(STAGE_TR.get(pkg.get('stage') or '', pkg.get('stage'))) + '</span>'} · {_e(pkg.get('description'))}{' · ' if pkg.get('description') else ''}Target date: {_e(pkg.get('target_date') or '—')} · Report: {stamp}</div>
<div class="cards">
<div class="card"><span class="muted">Issues</span><b>{pkg['items']}</b><span class="muted">{pkg['done']} done in Jira</span></div>
<div class="card"><span class="muted">Effort</span><b>{_days(pkg['days']) or 0} md</b><span class="muted">{eff['given']} given · {eff['missing']} not given · {eff['partial']} partial</span></div>
<div class="card"><span class="muted">Test cases</span><b>{total_tests}</b><span class="muted">{t['pass']} passed · {t['fail']} failed · {t['blocked']} blocked · {t['todo']} not run</span></div>
{'' if is_list else _release_cards(pkg, deps_word, deps_ok)}
</div>
<h2>Issues</h2>
<table><tr><th>Key</th><th>Summary</th><th>Type</th><th>Jira status</th><th>Assignee</th><th>Effort</th><th>Tests</th>{'<th>Added</th>' if is_list else ''}</tr>
{''.join(rows) or '<tr><td colspan=8 class=muted>No issues in the package.</td></tr>'}</table>
{'' if is_list else '<h2>Release checklist</h2>' + _checklist_html(pkg['checklist']) + '<h2>Dependency report</h2>' + _dependency_html(pkg['release'])}
{'<h2>Code check</h2>' + code if code else ''}
{'<h2>Test case details' + (' and notes' if include_notes else '') + '</h2>' + ''.join(details) if details else ''}
</body></html>"""


def focus_csv(start, end):
    """Focus per day and task (Tasks > Summary > CSV): day, project, task, Jira key, minutes, hours, pomodoros."""
    from . import tasks
    s = tasks.focus_summary(start, end)
    cards = {t["id"]: t for t in s["tasks"]}
    projects = {p["id"]: p["name"] for p in tasks.list_projects()}
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Day", "Project", "Task", "Jira key", "Duration (min)", "Duration (hours)", "Pomodoros", "Completed"])
    # one row per day and task: focus rows, plus tasks ticked that day without focus
    done = {(r["day"], r["task_id"]): r for r in s.get("done", [])}
    rows = [dict(r, done=done.pop((r["day"], r["task_id"]), {}).get("count", 0)) for r in s["rows"]]
    rows += [{"day": d, "task_id": tid, "sec": 0, "count": 0, "done": r["count"], "title": r.get("title")}
             for (d, tid), r in done.items()]
    rows.sort(key=lambda r: (r["day"], r["task_id"] or 0))
    for r in rows:
        t = cards.get(r["task_id"]) or {}
        title = t.get("title") or r.get("title") or ("Focus without a task" if not r["task_id"] else "(deleted task)")
        if title[:1] in "=+-@":  # never let Excel read a title as a formula
            title = "'" + title
        day = datetime.strptime(r["day"], "%Y-%m-%d").strftime("%d.%m.%Y")
        w.writerow([day, projects.get(t.get("project_id"), ""), title, t.get("issue_key") or "",
                    round(r["sec"] / 60), f"{r['sec'] / 3600:.2f}".replace(".", ","), r["count"],
                    r["done"]])  # comma: Excel with Turkish regional settings
    return "﻿" + buf.getvalue()  # BOM so Excel reads Turkish characters


def package_csv(pid):
    pkg = store.get_package(pid)
    if not pkg:
        return None
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    is_list = pkg.get("kind") == "list"
    w.writerow(["Key", "Summary", "Type", "Jira status", "Assignee", "Sprint", "Effort status", "Effort (man-days)",
                "Effort document", "Tests passed", "Tests failed", "Tests blocked", "Tests not run",
                "Added to list" if is_list else "Package stage"])
    stage = STAGE_TR.get(pkg.get("stage") or "", pkg.get("stage"))

    def cut(v):
        v = v or ""
        if v[:1] in "=+-@":  # never let Excel read a cell as a formula
            v = "'" + v
        return v if len(v) <= CELL_MAX else v[:CELL_MAX] + " [shortened]"

    for i in _issues_of(pkg):
        e = i.get("effort") or {}
        ts = i.get("tests") or {}
        w.writerow([i["key"], cut(i.get("summary", "")), i.get("type", ""), i.get("status", ""), i.get("assignee", ""),
                    i.get("sprint", ""), EFFORT_TR.get(e.get("state", "unknown")), _days(e.get("days")).replace(".", ","),
                    cut(e.get("doc", "")), ts.get("pass", 0), ts.get("fail", 0), ts.get("blocked", 0), ts.get("todo", 0),
                    _added(pkg, i["key"]) if is_list else stage])
    if is_list:  # a tracking list has no dependency report
        return "\ufeff" + buf.getvalue()
    # the package's dependency report (one block per package) below the issues
    r = pkg["release"]
    conf, conf_flag = _dep_text(r, "conf")
    db_state, rb_state = _db_states(r)
    impact, impact_flag = _dep_text(r, "impact")
    w.writerow([])
    w.writerow(["Dependency report", "Status", "Content"])
    w.writerow(["Configuration", "Given" if conf else conf_flag, cut(conf)])
    w.writerow(["DB script", db_state, cut(r.get("db_script")) if db_state == "Given" else ""])
    w.writerow(["Rollback script", rb_state, cut(r.get("rollback")) if rb_state == "Given" else ""])
    w.writerow(["Impact analysis", "Given" if impact else impact_flag, cut(impact)])
    return "﻿" + buf.getvalue()  # BOM so Excel reads Turkish characters


# ---------------------------------------------------------------- PDF (the same report, printed by Edge)

def _edge_path():
    """Edge is on every Windows PC (WebView2 needs it); no PDF library is added for this."""
    for path in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                 os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
                 os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.exists(path):
            return path
    return shutil.which("msedge")


def package_pdf(pid, include_notes=False, timeout=90):
    """The package report as PDF bytes (None: no such package). Edge prints the HTML report headless, without
    page header / footer, into a temporary folder that is removed afterwards. Raises ValueError when it cannot."""
    page = package_html(pid, include_notes=include_notes)
    if page is None:
        return None
    edge = _edge_path()
    if not edge:
        raise ValueError("Microsoft Edge was not found. Open the Report and use Print > Save as PDF instead.")
    tmp = tempfile.mkdtemp(prefix="radar-pdf-")
    try:
        src = os.path.join(tmp, "report.html")
        out = os.path.join(tmp, "report.pdf")
        with open(src, "w", encoding="utf-8") as f:
            f.write(page)
        cmd = [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", "--no-pdf-header-footer", f"--user-data-dir={os.path.join(tmp, 'profile')}",
               f"--print-to-pdf={out}", pathlib.Path(src).as_uri()]
        try:
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout, creationflags=0x08000000 if os.name == "nt" else 0)  # no console window
        except subprocess.TimeoutExpired:
            raise ValueError("Creating the PDF took too long. Open the Report and use Print > Save as PDF instead.")
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise ValueError("The PDF could not be created. Open the Report and use Print > Save as PDF instead.")
        with open(out, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
