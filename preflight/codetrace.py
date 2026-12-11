"""Code trace ("where is it in the code?") and code check notes.

Code trace reads local git clones the analyst already has (read-only: `git log`, `git rev-parse`; `git fetch` only
when the analyst presses Fetch) and finds, per branch, the commits whose message names an issue key. It is a hint,
not proof: a commit may carry an umbrella key, and the same fix may come under another message.

Code check notes are the analyst's own data: per package and issue, a verdict (in code / partly / not in code) and a
compact "how it works" note, written by hand or by an AI agent through the MCP bridge. They go into the package
report. Nothing is sent to Jira, nothing is written to any repository.
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

from . import config
from .store import connect, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS code_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    package_id INTEGER, issue_key TEXT,
    verdict TEXT DEFAULT 'unknown',     -- unknown | present | partial | missing
    note TEXT DEFAULT '',               -- compact "how it works" note
    branches TEXT DEFAULT '{}',         -- what the code trace showed when checked: {"repo/branch": n commits}
    by TEXT DEFAULT 'analyst',          -- analyst | agent
    checked TEXT, updated TEXT,
    UNIQUE (package_id, issue_key)
);
CREATE INDEX IF NOT EXISTS ix_code_checks_key ON code_checks(issue_key);
CREATE TABLE IF NOT EXISTS code_links (                       -- a keyless commit tied to an issue by the analyst
    repo TEXT, sha TEXT, issue_key TEXT, created TEXT,
    PRIMARY KEY (repo, sha, issue_key)
);
CREATE TABLE IF NOT EXISTS code_targets (                     -- the release a package goes into, per repo
    package_id INTEGER, repo TEXT, ref TEXT,
    PRIMARY KEY (package_id, repo)
);
CREATE TABLE IF NOT EXISTS code_lines (                       -- one line per issue: what came with it (AI or analyst)
    issue_key TEXT PRIMARY KEY, line TEXT, by TEXT, upto TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS code_suggest (                     -- the AI's guess of the issue of a keyless commit
    repo TEXT, sha TEXT, issue_key TEXT, created TEXT,
    PRIMARY KEY (repo, sha)
);
"""

VERDICTS = ("unknown", "present", "partial", "missing")
NOTE_MAX = 1500          # compact on purpose: what changed, how it works, where, what to test
LINE_MAX = 240           # the one-line summary of an issue's code change
FITS = ("match", "partial", "mismatch", "unclear")  # do the commits under a key fit that Jira issue?
DEFAULT_BRANCHES = ["develop", "master"]
DAYS_DEFAULT = 365
DAYS_LIMITS = (30, 1500)
GIT_TIMEOUT = 60
FETCH_TIMEOUT = 180
KEY_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]+-\d+)\b")
LIST_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]+)-(\d+)((?:\s*[,/&]\s*\d+\b)+)")
ISSUE_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
# look like keys but are not Jira issues: JAVA-21 (a branch), UTF-8, change requests "PR-00096079" (leading zero)
NOT_KEYS = {"JAVA", "JDK", "JRE", "UTF", "ISO", "SHA", "RFC", "HTTP", "TLS", "SSL", "MD", "WIN", "X"}
NAME_RE = re.compile(r"^[A-Za-z0-9 ._-]{1,40}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
SEP = "\x1f"
RELEASES_MAX = 12        # newest release branches / tags looked at per repo
MERGE_SCAN = 150         # merges naming a key whose keyless commits are attributed to it (newest first)
COMPARE_DAYS = 180       # branch compare window

_lock = threading.Lock()
_repos = {}              # repo path -> commit index (see _repo_index)
_sets = {}               # (repo path, commit, days) -> commit numbers a branch / tag holds
_fetch = {"running": False, "done": "", "errors": []}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def init(con):
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(code_lines)")}
    if "fit" not in cols:  # before 0.67.0
        con.execute("ALTER TABLE code_lines ADD COLUMN fit TEXT DEFAULT ''")      # match | partial | mismatch | unclear
        con.execute("ALTER TABLE code_lines ADD COLUMN fit_key TEXT DEFAULT ''")  # the issue it probably belongs to


# ---------------------------------------------------------------- settings

def check_repos(repos):
    """Validated repo list from the UI: [{"name", "path", "branches": [...]}]."""
    if not isinstance(repos, list) or len(repos) > 20:
        raise ValueError("Invalid repository list.")
    out, names = [], set()
    for r in repos:
        if not isinstance(r, dict):
            raise ValueError("Invalid repository.")
        path = os.path.normpath(str(r.get("path") or "").strip().strip('"'))
        if not path or path == ".":
            raise ValueError("Repository folder is empty.")
        name = str(r.get("name") or "").strip() or os.path.basename(path)
        if not NAME_RE.match(name):
            raise ValueError(f"Invalid repository name: {name}")
        if name.lower() in names:
            raise ValueError(f"Two repositories are named {name}.")
        names.add(name.lower())
        branches = r.get("branches")
        if isinstance(branches, str):
            branches = [b for b in re.split(r"[,\s]+", branches) if b]
        branches = list(dict.fromkeys(str(b).strip() for b in (branches or DEFAULT_BRANCHES) if str(b).strip()))
        if not branches or len(branches) > 12:
            raise ValueError(f"{name}: give 1-12 branches.")
        for b in branches:
            if not BRANCH_RE.match(b) or b.startswith("-") or ".." in b:
                raise ValueError(f"{name}: invalid branch name {b}.")
        out.append({"name": name, "path": path, "branches": branches})
    return out


def check_days(value):
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise ValueError("Days must be a whole number.")
    if not DAYS_LIMITS[0] <= v <= DAYS_LIMITS[1]:
        raise ValueError(f"Days must be between {DAYS_LIMITS[0]} and {DAYS_LIMITS[1]}.")
    return v


def settings(cfg=None):
    cfg = cfg or config.load()
    return {"repos": cfg.get("code_repos") or [], "days": cfg.get("code_days") or DAYS_DEFAULT}


# ---------------------------------------------------------------- git (read-only)
#
# Per repo one `git log --all` (every commit of the last N days with its subject) is indexed by the issue keys in the
# subject; per branch / release one `git rev-list` says which of those commits it holds. Both are cached until the
# refs move (a fetch), so a warm lookup costs one `for-each-ref` per repo.
#
# A commit is linked to an issue when (1) its subject names the key, (2) a merge commit naming the key brought it in
# (e.g. "Merge feature/DEMO-123 into develop" over keyless commits), or (3) the analyst linked it by hand.

def _git(path, *args, timeout=GIT_TIMEOUT):
    p = subprocess.run(["git", "-C", path, *args], capture_output=True, timeout=timeout,
                       creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or b"").decode("utf-8", "replace").strip()[:300] or "git failed")
    return p.stdout.decode("utf-8", "replace")


class Refs(dict):
    """{full ref: commit} plus .dates {full ref: date of that commit}."""
    dates = None


def _refs(path):
    """Branches (remote + local) and tags with the commit they point at (and its date), in one git call."""
    out = _git(path, "for-each-ref",
               "--format=%(refname)%09%(objectname)%09%(*objectname)%09%(committerdate:short)%09%(*committerdate:short)",
               "refs/remotes/origin", "refs/heads", "refs/tags")
    refs = Refs()
    refs.dates = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 5 and not parts[0].endswith("/HEAD"):
            refs[parts[0]] = parts[2] or parts[1]  # an annotated tag points at its commit through *objectname
            refs.dates[parts[0]] = parts[4] or parts[3]
    return refs


def _resolve(refs, name):
    """A branch / release / tag name -> (full ref, commit); origin first (what was fetched)."""
    for ref in (f"refs/remotes/origin/{name}", f"refs/heads/{name}", f"refs/tags/{name}"):
        if refs.get(ref):
            return ref, refs[ref]
    return None, None


def _version(name):
    return tuple(int(n) for n in re.findall(r"\d+", name)) or (0,)


def releases(refs, limit=RELEASES_MAX):
    """Release branches (release/*) and tags, the most recently changed first (version numbers alone mislead: an old
    naming scheme may carry higher numbers): [{"name", "ref", "kind", "date"}]."""
    found = {}
    for ref in refs:
        if ref.startswith("refs/remotes/origin/release/"):
            name, kind = ref[len("refs/remotes/origin/"):], "branch"
        elif ref.startswith("refs/heads/release/") and "refs/remotes/origin/" + ref[len("refs/heads/"):] not in refs:
            name, kind = ref[len("refs/heads/"):], "branch"
        elif ref.startswith("refs/tags/"):
            name, kind = ref[len("refs/tags/"):], "tag"
        else:
            continue
        if re.search(r"\d", name):
            found[name] = {"name": name, "ref": ref, "kind": kind, "date": (refs.dates or {}).get(ref, "")}
    return sorted(found.values(), key=lambda r: (r["date"], _version(r["name"]), r["kind"] == "branch"), reverse=True)[:limit]


def _prefixes():
    """Jira project keys Radar knows (DEMO, APP ...): for them a key written loosely also counts."""
    try:
        with connect() as con:
            found = {r[0].upper() for r in con.execute("SELECT DISTINCT project FROM issues WHERE project != ''") if r[0]}
    except Exception:
        found = set()
    for b in config.load().get("boards") or []:
        if b.get("project"):
            found.add(str(b["project"]).upper())
    return tuple(sorted(p for p in found if re.match(r"^[A-Z][A-Z0-9_]{1,15}$", p)))


def _subject_keys(subject, loose):
    """Issue keys in a commit subject: ABC-123 anywhere, and for known projects also DEMO123 / DEMO 123 / DEMO_123."""
    keys = [m.upper() for m in KEY_RE.findall(subject)]
    for p, first, rest in LIST_RE.findall(subject):  # DEMO-2353,2352,2914 = three issues of one project
        keys += [f"{p.upper()}-{n}" for n in re.findall(r"\d+", rest)]
    if loose:
        keys += [f"{p.upper()}-{n}" for p, n in loose.findall(subject)]
    return [k for k in dict.fromkeys(keys) if not k.split("-", 1)[1].startswith("0") and k.split("-", 1)[0] not in NOT_KEYS]


def _repo_index(path, refs, days):
    """{"ids": {sha: n}, "commits": [commit], "keys": {KEY: set(n)}} for the last `days` days of every ref."""
    prefixes = _prefixes()
    loose = re.compile(r"\b(" + "|".join(prefixes) + r")[ _]?(\d{2,})\b", re.I) if prefixes else None
    fp = hash((tuple(sorted(refs.items())), prefixes))
    with _lock:
        hit = _repos.get(path)
        if hit and hit["fp"] == fp and hit["days"] == days:
            return hit
    out = _git(path, "log", "--all", f"--since={days}.days", "--date=short",
               f"--format=%H{SEP}%P{SEP}%ad{SEP}%an{SEP}%s")
    ids, commits, keys, merges = {}, [], {}, []
    for line in out.splitlines():
        parts = line.split(SEP, 4)
        if len(parts) != 5:
            continue
        h, parents, day, author, subject = parts
        n = len(commits)
        ids[h] = n
        c = {"sha": h, "date": day, "author": author, "subject": subject[:200], "merge": " " in parents.strip(),
             "keys": _subject_keys(subject, loose)}
        commits.append(c)
        for k in c["keys"]:
            keys.setdefault(k, set()).add(n)
        if c["merge"] and c["keys"]:
            merges.append((n, parents.split()))
    # (2) keyless commits brought in by a merge that names a key (newest merges first, at most MERGE_SCAN)
    via = {}
    for n, parents in merges[:MERGE_SCAN]:
        try:
            side = _git(path, "rev-list", f"--since={days}.days", f"{parents[0]}..{parents[1]}").split()
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            continue
        for h in side:
            m = ids.get(h)
            if m is not None and not commits[m]["keys"] and not commits[m]["merge"]:
                via.setdefault(m, commits[n]["keys"])
    for m, ks in via.items():
        commits[m]["via"] = ks
        for k in ks:
            keys.setdefault(k, set()).add(m)
    entry = {"fp": fp, "days": days, "ids": ids, "commits": commits, "keys": keys, "loose": loose}
    with _lock:
        _repos[path] = entry
        for k in [k for k in _sets if k[0] == path and k[2] != days]:
            _sets.pop(k, None)
    return entry


def _members(path, sha, days, idx):
    """Commit numbers (of the repo index) a branch / tag holds."""
    key = (path, sha, days)
    with _lock:
        hit = _sets.get(key)
        if hit is not None:
            return hit
    out = _git(path, "rev-list", f"--since={days}.days", sha)
    ids = idx["ids"]
    s = frozenset(ids[h] for h in out.split() if h in ids)
    with _lock:
        _sets[key] = s
        if len(_sets) > 400:  # old releases fall out first (insertion order)
            for k in list(_sets)[:100]:
                _sets.pop(k, None)
    return s


def _linked(repo_name):
    """(3) commits the analyst linked to an issue by hand: {sha: [KEY]}."""
    with connect() as con:
        out = {}
        for sha, key in con.execute("SELECT sha, issue_key FROM code_links WHERE repo=?", (repo_name,)):
            out.setdefault(sha, []).append(key)
        return out


def _key_commits(idx, linked, key):
    nums = set(idx["keys"].get(key, ()))
    for sha, ks in linked.items():
        if key in ks and sha in idx["ids"]:
            nums.add(idx["ids"][sha])
    return nums


def _commit_view(c, key=None, linked=None):
    how = "message" if key in c["keys"] else "merge" if key in (c.get("via") or ()) else "linked"
    return {"sha": c["sha"][:10], "date": c["date"], "author": c["author"], "subject": c["subject"],
            "merge": c["merge"], "how": how}


def _last_fetch(path):
    f = os.path.join(path, ".git", "FETCH_HEAD")
    if os.path.isfile(f):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(f)))
    return ""


def _open_repo(repo, days):
    """(info, refs, idx) of a configured repo; info["error"] set when it cannot be read."""
    path = repo["path"]
    info = {"name": repo["name"], "last_fetch": "", "error": "", "branches": [], "releases": []}
    if not os.path.isdir(os.path.join(path, ".git")):
        info["error"] = "Not a git folder."
        return info, None, None
    info["last_fetch"] = _last_fetch(path)
    try:
        refs = _refs(path)
        idx = _repo_index(path, refs, days)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        info["error"] = str(e)[:300]
        return info, None, None
    return info, refs, idx


def trace(keys, cfg=None, with_releases=True):
    """Per issue key, for every configured repo: the branches holding its commits (with the commits) and the
    releases (release branches / tags) that hold them.

    {"repos": [{"name", "last_fetch", "error", "branches": [{"name", "ref", "missing"}], "releases": [names]}],
     "keys": {KEY: {"repo/branch": [commit, ...]}}, "releases": {KEY: {repo: [release names, newest first]}}}"""
    st = settings(cfg)
    want = list(dict.fromkeys(k.upper() for k in keys if k))
    result = {"repos": [], "keys": {k: {} for k in want}, "releases": {k: {} for k in want}, "days": st["days"]}
    for repo in st["repos"]:
        info, refs, idx = _open_repo(repo, st["days"])
        result["repos"].append(info)
        if idx is None:
            continue
        path = repo["path"]
        linked = _linked(repo["name"])
        nums = {k: _key_commits(idx, linked, k) for k in want}
        for b in repo["branches"]:
            ref, sha = _resolve(refs, b)
            info["branches"].append({"name": b, "ref": ref or "", "missing": not ref})
            if not ref:
                continue
            try:
                held = _members(path, sha, st["days"], idx)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                info["error"] = f"{b}: {e}"[:300]
                continue
            for k in want:
                hit = sorted(nums[k] & held)
                if hit:
                    result["keys"][k][f"{repo['name']}/{b}"] = [_commit_view(idx["commits"][n], k) for n in hit[:20]]
        if not with_releases or not any(nums.values()):
            info["releases"] = [r["name"] for r in releases(refs)]
            continue
        for r in releases(refs):
            info["releases"].append(r["name"])
            try:
                held = _members(path, refs[r["ref"]], st["days"], idx)
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                continue
            for k in want:
                if nums[k] & held:
                    result["releases"][k].setdefault(repo["name"], []).append(r["name"])
    return result


def summary(keys, cfg=None):
    """Compact per key: {KEY: {"repo/branch": count}} and the releases holding it (for package tables)."""
    t = trace(keys, cfg)
    return {"repos": t["repos"], "days": t["days"], "releases": t["releases"],
            "keys": {k: {rb: len(c) for rb, c in v.items()} for k, v in t["keys"].items()}}


def holds(repo_name, ref_name, keys, cfg=None):
    """Which of the keys have commits on one branch / release / tag of a repo: {KEY: True | False | None}
    (None = no commit of the key anywhere in that repo, so the target does not apply)."""
    st = settings(cfg)
    repo = next((r for r in st["repos"] if r["name"] == repo_name), None)
    if not repo:
        return {}
    info, refs, idx = _open_repo(repo, st["days"])
    if idx is None:
        return {}
    ref, sha = _resolve(refs, ref_name)
    if not ref:
        return {}
    held = _members(repo["path"], sha, st["days"], idx)
    linked = _linked(repo_name)
    out = {}
    for k in keys:
        nums = _key_commits(idx, linked, k)
        out[k] = None if not nums else bool(nums & held)
    return out


def refs_of(repo_name, cfg=None):
    """Names to pick from for a repo: its configured branches (existing ones) and its releases, newest first."""
    st = settings(cfg)
    repo = next((r for r in st["repos"] if r["name"] == repo_name), None)
    if not repo or not os.path.isdir(os.path.join(repo["path"], ".git")):
        return {"branches": [], "releases": []}
    refs = _refs(repo["path"])
    return {"branches": [b for b in repo["branches"] if _resolve(refs, b)[0]],
            "releases": [r["name"] for r in releases(refs, limit=40)]}


def compare(repo_name, base, target, cfg=None, days=None):
    """What `target` (e.g. develop) holds that `base` (e.g. master or a release) does not, per issue.

    Issues are compared, not commits: the two lines are often merged / cherry-picked under other commits, so a
    commit-by-commit diff is noisy. For every issue with commits on `target` in the window: moved (some commit of it
    is on `base`) or not moved. Keyless commits on `target` that are not on `base` (patch-equivalent copies dropped)
    are listed apart with the files they touch. Also the issues only on `base` (e.g. a hotfix not merged back).
    partly = moved, but some of its commits (patch-equivalent copies dropped) are still only on target: e.g. a version
    commit "DEMO-1,2,3 <version>" on master names the issue while its real change is not there."""
    st = settings(cfg)
    days = days or min(st["days"], COMPARE_DAYS)
    repo = next((r for r in st["repos"] if r["name"] == repo_name), None)
    if not repo:
        raise ValueError("Unknown repository.")
    info, refs, idx = _open_repo(repo, st["days"])
    if idx is None:
        raise ValueError(f"{repo_name}: {info['error']}")
    path = repo["path"]
    bref, bsha = _resolve(refs, base)
    tref, tsha = _resolve(refs, target)
    if not bref or not tref:
        raise ValueError(f"Branch not found: {base if not bref else target}")
    held_b = _members(path, bsha, st["days"], idx)
    held_t = _members(path, tsha, st["days"], idx)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    linked = _linked(repo_name)
    commits = idx["commits"]

    def keys_of(n):
        c = commits[n]
        return list(dict.fromkeys(c["keys"] + list(c.get("via") or ()) + linked.get(c["sha"], [])))

    def group(on, other):
        out = {}
        for n in on:
            c = commits[n]
            if c["date"] < since:
                continue
            for k in keys_of(n):
                g = out.setdefault(k, {"key": k, "commits": [], "last": "", "moved": False, "count": 0, "_nums": set()})
                g["_nums"].add(n)
                g["count"] += 0 if c["merge"] else 1
                if not c["merge"] or len(g["commits"]) < 3:
                    g["commits"].append(_commit_view(c, k))
                g["last"] = max(g["last"], c["date"])
        for k, g in out.items():
            g["moved"] = bool(_key_commits(idx, linked, k) & other)
            g["commits"] = sorted(g["commits"], key=lambda x: x["date"], reverse=True)[:10]
        return sorted(out.values(), key=lambda g: g["last"], reverse=True)

    on_target = group(held_t, held_b)
    on_base_only = [g for g in group(held_b, held_t) if not g["moved"]]
    # keyless work on target that base does not hold, patch-equivalent copies (cherry-picks) left out
    out = _git(path, "log", "--cherry-pick", "--right-only", "--no-merges", f"--since={days}.days", "--date=short",
               f"--format=\x1e%H{SEP}%ad{SEP}%an{SEP}%s", "--name-only", f"{bsha}...{tsha}")
    keyless, right_only = [], set()
    for block in out.split("\x1e")[1:]:
        lines = [x for x in block.strip().splitlines() if x.strip()]
        if not lines:
            continue
        h, day, author, subject = (lines[0].split(SEP, 3) + ["", "", ""])[:4]
        right_only.add(h)
        n = idx["ids"].get(h)
        if n is not None and keys_of(n):
            continue
        if _subject_keys(subject, idx.get("loose")):
            continue
        files = lines[1:]
        keyless.append({"sha": h[:10], "full": h, "date": day, "author": author, "subject": subject[:200],
                        "files": [f for f in files[:8]], "more_files": max(0, len(files) - 8)})
    with connect() as con:
        sug = {r["sha"]: r["issue_key"] for r in con.execute("SELECT sha, issue_key FROM code_suggest WHERE repo=?", (repo_name,))}
    for k in keyless:
        if k["full"] in sug:
            k["suggest"] = sug[k["full"]]
    # partly moved: some commit of the issue is on base, but others (not cherry-picked copies) are still only on target
    for g in on_target:
        left = [n for n in g.pop("_nums") if commits[n]["sha"] in right_only]
        if g["moved"] and left:
            g["left"] = len(left)
            g["left_commits"] = [_commit_view(commits[n], g["key"]) for n in sorted(left, key=lambda n: commits[n]["date"], reverse=True)[:10]]
    for g in on_base_only:
        g.pop("_nums", None)
    return {"repo": repo_name, "base": base, "target": target, "days": days, "since": since,
            "last_fetch": info["last_fetch"],
            "not_moved": [g for g in on_target if not g["moved"]],
            "partly": [g for g in on_target if g["moved"] and g.get("left")],
            "moved": [g for g in on_target if g["moved"] and not g.get("left")],
            "base_only": on_base_only, "keyless": keyless[:300], "keyless_total": len(keyless)}


def _full_sha(repo_name, sha):
    """The full id of a commit of a configured repo (ValueError when it is not there)."""
    sha = str(sha or "").strip().lower()
    if not re.match(r"^[0-9a-f]{7,40}$", sha):
        raise ValueError("Invalid commit.")
    repo = next((r for r in settings()["repos"] if r["name"] == repo_name), None)
    if not repo:
        raise ValueError("Unknown repository.")
    try:
        full = _git(repo["path"], "rev-parse", "--verify", "--quiet", sha + "^{commit}").strip()
    except RuntimeError:
        full = ""
    if not full:
        raise ValueError(f"Commit {sha[:10]} not found in {repo_name}.")
    return full


def link_commit(repo_name, sha, key):
    """(3) Tie a commit without a key to an issue (the analyst's own knowledge; nothing is written to git)."""
    key = _key(key)
    full = _full_sha(repo_name, sha)
    with connect() as con:
        con.execute("INSERT OR IGNORE INTO code_links (repo, sha, issue_key, created) VALUES (?,?,?,?)",
                    (repo_name, full, key, now()))
        con.execute("DELETE FROM code_suggest WHERE repo=? AND sha=?", (repo_name, full))  # the suggestion is settled
    return {"repo": repo_name, "sha": full[:10], "key": key}


def suggest_links(items):
    """The AI's guess of the issue of keyless commits: [{repo, sha, key}]; the analyst accepts (link) or dismisses."""
    if not isinstance(items, list) or not items or len(items) > 200:
        raise ValueError("Give 1-200 suggestions.")
    rows = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("Each suggestion needs repo, sha and key.")
        rows.append((str(it.get("repo") or ""), _full_sha(str(it.get("repo") or ""), it.get("sha")), _key(it.get("key"))))
    with connect() as con:
        for repo, full, key in rows:
            con.execute("INSERT INTO code_suggest (repo, sha, issue_key, created) VALUES (?,?,?,?) ON CONFLICT(repo, sha) "
                        "DO UPDATE SET issue_key=excluded.issue_key, created=excluded.created", (repo, full, key, now()))
    return {"saved": len(rows)}


def dismiss_suggestion(repo_name, sha):
    with connect() as con:
        con.execute("DELETE FROM code_suggest WHERE repo=? AND sha LIKE ?", (repo_name, str(sha or "x").lower() + "%"))


def issue_detail(key, cfg=None):
    """For the AI's fit check: the Jira text Radar holds and every commit under the key (all repos, the full window)."""
    key = _key(key)
    with connect() as con:
        r = con.execute("SELECT summary, type, status, description FROM issues WHERE key=?", (key,)).fetchone()
    jira = ({"summary": r["summary"], "type": r["type"], "status": r["status"],
             "description": (r["description"] or "")[:4000]} if r else {"summary": None, "note": "Not in Radar (not fetched from Jira)."})
    st = settings(cfg)
    repos = []
    for repo in st["repos"]:
        info, refs, idx = _open_repo(repo, st["days"])
        if idx is None:
            continue
        nums = _key_commits(idx, _linked(repo["name"]), key)
        if not nums:
            continue
        cs = sorted((idx["commits"][n] for n in nums), key=lambda c: c["date"], reverse=True)
        repos.append({"repo": repo["name"], "path": repo["path"], "count": len(cs),
                      "commits": [dict(_commit_view(c, key), sha=c["sha"]) for c in cs[:150]]})
    return {"key": key, "jira": jira, "repos": repos, "days": st["days"]}


def unlink_commit(repo_name, sha, key):
    with connect() as con:
        con.execute("DELETE FROM code_links WHERE repo=? AND sha LIKE ? AND issue_key=?",
                    (repo_name, str(sha).lower() + "%", _key(key)))


def links_for_key(key):
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT repo, sha, issue_key, created FROM code_links WHERE issue_key=? "
                                             "ORDER BY created", (_key(key),))]


# ---------------------------------------------------------------- package target (which release it goes into)

def targets(pid):
    with connect() as con:
        return {r[0]: r[1] for r in con.execute("SELECT repo, ref FROM code_targets WHERE package_id=?", (pid,))}


def set_target(pid, repo_name, ref_name):
    ref_name = str(ref_name or "").strip()
    if ref_name and (not BRANCH_RE.match(ref_name) or ".." in ref_name):
        raise ValueError("Invalid branch or release name.")
    if not any(r["name"] == repo_name for r in settings()["repos"]):
        raise ValueError("Unknown repository.")
    with connect() as con:
        if not con.execute("SELECT 1 FROM packages WHERE id=?", (pid,)).fetchone():
            raise ValueError("Package not found.")
        con.execute("DELETE FROM code_targets WHERE package_id=? AND repo=?", (pid, repo_name))
        if ref_name:
            con.execute("INSERT INTO code_targets (package_id, repo, ref) VALUES (?,?,?)", (pid, repo_name, ref_name))
    return targets(pid)


def package_status(pid, keys):
    """Per key and repo with a target: True (in the target) / False (has commits, not in the target) / None."""
    out, tg = {}, targets(pid)
    for repo_name, ref in tg.items():
        try:
            h = holds(repo_name, ref, keys)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            continue
        for k, v in h.items():
            if v is not None:
                out.setdefault(k, {})[repo_name] = v
    return {"targets": tg, "in_target": out,
            "missing": sorted(k for k, v in out.items() if not all(v.values()))}


def fetch_all(cfg=None):
    """`git fetch origin` in every configured repo, in the background (one run at a time)."""
    st = settings(cfg)
    with _lock:
        if _fetch["running"]:
            return False
        _fetch.update(running=True, errors=[])

    def run():
        errors = []
        for repo in st["repos"]:
            if not os.path.isdir(os.path.join(repo["path"], ".git")):
                errors.append(f"{repo['name']}: not a git folder")
                continue
            try:
                _git(repo["path"], "fetch", "--quiet", "origin", timeout=FETCH_TIMEOUT)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                errors.append(f"{repo['name']}: {e}"[:300])
        with _lock:
            _fetch.update(running=False, done=now(), errors=errors)

    threading.Thread(target=run, daemon=True, name="code-fetch").start()
    return True


def fetch_state():
    with _lock:
        return dict(_fetch)


# ---------------------------------------------------------------- code check notes

def _key(value):
    k = str(value or "").strip().upper()
    if not ISSUE_KEY_RE.match(k):
        raise ValueError("Invalid issue key.")
    return k


def _view(r):
    d = dict(r)
    try:
        d["branches"] = json.loads(d.get("branches") or "{}")
    except ValueError:
        d["branches"] = {}
    return d


def checks_for_package(pid):
    with connect() as con:
        return {r["issue_key"]: _view(r) for r in
                con.execute("SELECT * FROM code_checks WHERE package_id=? ORDER BY issue_key", (pid,))}


def checks_for_key(key):
    key = _key(key)
    with connect() as con:
        return [dict(_view(r), package_name=r["package_name"]) for r in con.execute(
            "SELECT c.*, p.name AS package_name FROM code_checks c LEFT JOIN packages p ON p.id = c.package_id "
            "WHERE c.issue_key=? ORDER BY c.updated DESC", (key,))]


def save_check(pid, key, verdict=None, note=None, by="analyst", snapshot=True):
    """Create or update the code check of one issue in one package. snapshot=True stores what the code trace
    shows now (branch -> number of commits), so the report says what was seen at check time."""
    key = _key(key)
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise ValueError("Invalid package.")
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError("Verdict must be one of: " + ", ".join(VERDICTS) + ".")
    if note is not None:
        note = str(note).replace("\r\n", "\n").strip()
        if len(note) > NOTE_MAX:
            raise ValueError(f"The note is too long ({len(note)} characters); keep it compact, at most {NOTE_MAX}.")
    if by not in ("analyst", "agent"):
        by = "analyst"
    branches = None
    if snapshot:
        try:
            branches = json.dumps(summary([key])["keys"].get(key, {}))
        except Exception:  # a broken repo must not block writing the note
            branches = None
    with connect() as con:
        if not con.execute("SELECT 1 FROM packages WHERE id=?", (pid,)).fetchone():
            raise ValueError("Package not found.")
        if not con.execute("SELECT 1 FROM package_items WHERE package_id=? AND issue_key=?", (pid, key)).fetchone():
            raise ValueError(f"{key} is not in this package.")
        stamp = now()
        row = con.execute("SELECT * FROM code_checks WHERE package_id=? AND issue_key=?", (pid, key)).fetchone()
        if row:
            sets = {"updated": stamp, "by": by, "checked": stamp}
            if verdict is not None:
                sets["verdict"] = verdict
            if note is not None:
                sets["note"] = note
            if branches is not None:
                sets["branches"] = branches
            con.execute(f"UPDATE code_checks SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                        (*sets.values(), row["id"]))
        else:
            con.execute("INSERT INTO code_checks (package_id, issue_key, verdict, note, branches, by, checked, updated) "
                        "VALUES (?,?,?,?,?,?,?,?)", (pid, key, verdict or "unknown", note or "", branches or "{}",
                                                    by, stamp, stamp))
        return _view(con.execute("SELECT * FROM code_checks WHERE package_id=? AND issue_key=?", (pid, key)).fetchone())


def delete_check(pid, key):
    with connect() as con:
        con.execute("DELETE FROM code_checks WHERE package_id=? AND issue_key=?", (int(pid), _key(key)))


# ---------------------------------------------------------------- one-line summaries per issue

def lines_for(keys):
    """{KEY: {line, by, upto, updated}} for the keys that have a line."""
    keys = [k for k in dict.fromkeys(str(k).upper() for k in keys or []) if ISSUE_KEY_RE.match(k)]
    out = {}
    with connect() as con:
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            for r in con.execute(f"SELECT issue_key, line, by, upto, updated, fit, fit_key FROM code_lines WHERE issue_key IN ({','.join('?' * len(part))})", part):
                out[r["issue_key"]] = {"line": r["line"], "by": r["by"], "upto": r["upto"], "updated": r["updated"],
                                       "fit": r["fit"] or "", "fit_key": r["fit_key"] or ""}
    return out


def save_lines(items, by="analyst"):
    """items: [{key, line, fit?, fit_key?}]. An empty line removes it. upto = the day written: a later commit marks it
    stale. fit / fit_key left out keep their value (the analyst editing the line does not drop the AI's fit check)."""
    if not isinstance(items, list) or not items or len(items) > 200:
        raise ValueError("Give 1-200 lines.")
    rows = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("Each line needs a key and a line.")
        k = _key(it.get("key"))
        line = " ".join(str(it.get("line") or "").split())
        if len(line) > LINE_MAX:
            raise ValueError(f"{k}: the line is longer than {LINE_MAX} characters; keep it to one short line.")
        fit = it.get("fit")
        if fit is not None:
            fit = str(fit).strip().lower()
            if fit and fit not in FITS:
                raise ValueError(f"{k}: fit is one of {', '.join(FITS)}.")
        fk = it.get("fit_key")
        if fk is not None:
            fk = _key(fk) if str(fk).strip() else ""
        rows.append((k, line, fit, fk))
    day, ts = datetime.now().strftime("%Y-%m-%d"), now()
    with connect() as con:
        for k, line, fit, fk in rows:
            if line:
                con.execute("INSERT INTO code_lines (issue_key, line, by, upto, updated, fit, fit_key) VALUES (?,?,?,?,?,?,?) "
                            "ON CONFLICT(issue_key) DO UPDATE SET line=excluded.line, by=excluded.by, upto=excluded.upto, "
                            "updated=excluded.updated, fit=COALESCE(?, fit), fit_key=COALESCE(?, fit_key)",
                            (k, line, by, day, ts, fit or "", fk or "", fit, fk))
            else:
                con.execute("DELETE FROM code_lines WHERE issue_key=?", (k,))
    return {"saved": sum(1 for r in rows if r[1]), "removed": sum(1 for r in rows if not r[1])}


def attach_lines(groups):
    """Put each group's line on it; stale = a commit came after the line was written."""
    lines = lines_for([g["key"] for g in groups])
    for g in groups:
        ln = lines.get(g["key"])
        if ln:
            g["line"], g["line_by"], g["fit"], g["fit_key"] = ln["line"], ln["by"], ln["fit"], ln["fit_key"]
            g["line_stale"] = bool(g.get("last") and ln["upto"] and g["last"] > ln["upto"])
    return groups


def drop_package(con, pid):
    con.execute("DELETE FROM code_checks WHERE package_id=?", (pid,))
    con.execute("DELETE FROM code_targets WHERE package_id=?", (pid,))
