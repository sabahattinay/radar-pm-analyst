"""Notes: notebooks > sections > pages (sanitized HTML), pasted images on disk, full-text search,
links to Jira keys mentioned in a page, and a daily backup of the database + images.

Pages are stored as HTML that went through `sanitize()` (allow-list): no scripts, styles, event handlers
or external images can survive, so a page can be rendered as-is.
"""
import os
import re
import shutil
import sqlite3
import uuid
from datetime import datetime
from html import escape
from html.parser import HTMLParser

from . import DB_FILE, USER_DIR, store

NOTES_DIR = os.path.join(USER_DIR, "notes")
IMG_DIR = os.path.join(NOTES_DIR, "images")
BACKUP_DIR = os.path.join(USER_DIR, "backups")
BACKUPS_KEEP = 7
HTML_MAX = 2_000_000          # characters of page HTML
IMAGE_MAX = 8 * 1024 * 1024   # bytes per pasted image (the page compresses before upload)

SCHEMA = """
CREATE TABLE IF NOT EXISTS notebooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, position INTEGER DEFAULT 0, created TEXT
);
CREATE TABLE IF NOT EXISTS sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT, notebook_id INTEGER, name TEXT NOT NULL, position INTEGER DEFAULT 0, created TEXT
);
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, section_id INTEGER, title TEXT DEFAULT '', html TEXT DEFAULT '',
    text TEXT DEFAULT '', created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS page_links (
    page_id INTEGER, issue_key TEXT, PRIMARY KEY (page_id, issue_key)
);
CREATE TABLE IF NOT EXISTS note_images (
    id TEXT PRIMARY KEY, page_id INTEGER, ext TEXT, bytes INTEGER, created TEXT
);
CREATE TABLE IF NOT EXISTS meeting_notes (
    event_key TEXT PRIMARY KEY, page_id INTEGER, created TEXT    -- calendar event (cal_id|uid|start) -> its note page
);
CREATE TABLE IF NOT EXISTS page_tasks (
    page_id INTEGER, item TEXT, task_id INTEGER, created TEXT,   -- checklist lines already sent to Tasks
    PRIMARY KEY (page_id, item)
);
CREATE TABLE IF NOT EXISTS page_refs (
    page_id INTEGER, target_id INTEGER, PRIMARY KEY (page_id, target_id)   -- [[page]] links between pages
);
CREATE INDEX IF NOT EXISTS ix_refs_target ON page_refs(target_id);
CREATE INDEX IF NOT EXISTS ix_pages_section ON pages(section_id);
CREATE INDEX IF NOT EXISTS ix_links_key ON page_links(issue_key);
CREATE INDEX IF NOT EXISTS ix_images_page ON note_images(page_id);
"""
FTS_SQL = "CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(title, body, tokenize='unicode61 remove_diacritics 2')"


COLORS = ("", "blue", "teal", "green", "amber", "orange", "red", "pink", "purple", "gray")
CALLOUTS = ("info", "warn", "bad", "ok")


def init(con):
    """Called by store when the database is opened the first time."""
    con.executescript(SCHEMA)
    _migrate(con)
    try:
        con.execute(FTS_SQL)
    except sqlite3.OperationalError:
        pass  # no FTS5 in this SQLite build: search falls back to LIKE


def _migrate(con):
    """Columns added in v0.24 (notebook colour, page icon / pin)."""
    nb = {r[1] for r in con.execute("PRAGMA table_info(notebooks)")}
    if "color" not in nb:
        con.execute("ALTER TABLE notebooks ADD COLUMN color TEXT DEFAULT ''")
    pg = {r[1] for r in con.execute("PRAGMA table_info(pages)")}
    if "icon" not in pg:
        con.execute("ALTER TABLE pages ADD COLUMN icon TEXT DEFAULT ''")
    if "pinned" not in pg:
        con.execute("ALTER TABLE pages ADD COLUMN pinned INTEGER DEFAULT 0")


def _has_fts(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE name='notes_fts'").fetchone() is not None


# ---------------------------------------------------------------- Turkish-insensitive folding

_FOLD = str.maketrans({"İ": "i", "I": "i", "ı": "i", "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g", "Ü": "u", "ü": "u",
                       "Ö": "o", "ö": "o", "Ç": "c", "ç": "c", "Â": "a", "â": "a", "Î": "i", "î": "i", "Û": "u", "û": "u"})


def fold(text):
    """Lower-case and strip Turkish letters, one character for one (so positions stay the same)."""
    out = (text or "").translate(_FOLD)
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in out)


# ---------------------------------------------------------------- HTML allow-list

ALLOWED = {"p", "br", "div", "b", "strong", "i", "em", "u", "s", "strike", "h1", "h2", "h3", "ul", "ol", "li",
           "blockquote", "pre", "code", "table", "thead", "tbody", "tr", "th", "td", "a", "img", "hr", "span", "mark"}
VOID = {"br", "img", "hr"}
DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "head", "title", "svg", "math", "template",
                     "noscript", "textarea", "select", "button", "form", "link", "meta", "base", "frame", "frameset", "video", "audio"}
BLOCK = {"p", "div", "h1", "h2", "h3", "li", "tr", "blockquote", "pre", "br", "hr", "table", "ul", "ol"}
RENAME = {"strike": "s", "strong": "b", "em": "i"}
IMG_SRC = re.compile(r"^/notes-img/([0-9a-f]{32})\.(webp|png|jpg)(?:\?.*)?$")
KEY_TEXT = re.compile(r"\b([A-Z][A-Z0-9]{1,14})-(\d{1,7})\b")
KEY_FULL = re.compile(r"^[A-Z][A-Z0-9]{1,14}-\d{1,7}$")


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.text, self.images, self.refs = [], [], [], []
        self.skip = 0
        self.stack = []

    def _attrs(self, tag, attrs):
        a = dict((k.lower(), v or "") for k, v in attrs)
        keep = []
        if tag == "a":
            href = a.get("href", "").strip()
            if a.get("data-key") and KEY_FULL.match(a["data-key"]):
                keep += [("class", "jk"), ("data-key", a["data-key"]), ("href", "#")]
            elif a.get("data-page", "").isdigit() and len(a["data-page"]) <= 9:
                keep += [("class", "pl"), ("data-page", a["data-page"]), ("href", "#")]
                self.refs.append(int(a["data-page"]))
            elif re.match(r"^https?://", href, re.I):
                keep += [("href", href), ("target", "_blank"), ("rel", "noopener noreferrer")]
        elif tag == "img":
            m = IMG_SRC.match(a.get("src", ""))
            if not m:
                return None  # external / data: images are dropped
            self.images.append(m.group(1))
            keep += [("src", f"/notes-img/{m.group(1)}.{m.group(2)}"), ("loading", "lazy"), ("alt", a.get("alt", "")[:200])]
        elif tag == "ul" and "check" in a.get("class", "").split():
            keep.append(("class", "check"))
        elif tag == "div" and "callout" in a.get("class", "").split():
            kind = next((c for c in a["class"].split() if c in CALLOUTS), "info")
            keep.append(("class", "callout " + kind))
        elif tag == "li" and a.get("data-checked") in ("0", "1"):
            keep.append(("data-checked", a["data-checked"]))
        elif tag in ("td", "th"):
            for k in ("colspan", "rowspan"):
                if a.get(k, "").isdigit() and 1 < int(a[k]) <= 20:
                    keep.append((k, a[k]))
        return keep

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            if tag not in VOID and tag not in ("link", "meta", "base"):
                self.skip += 1
            return
        if self.skip or tag not in ALLOWED:
            if tag in BLOCK:
                self.text.append("\n")
            return
        keep = self._attrs(tag, attrs)
        if keep is None:
            return
        name = RENAME.get(tag, tag)
        self.out.append("<" + name + "".join(f' {k}="{escape(v, quote=True)}"' for k, v in keep) + ">")
        if tag in BLOCK:
            self.text.append("\n")
        if tag not in VOID:
            self.stack.append(name)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and tag.lower() in ALLOWED and not self.skip and self.stack and self.stack[-1] == RENAME.get(tag.lower(), tag.lower()):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            if self.skip:
                self.skip -= 1
            return
        if self.skip or tag not in ALLOWED or tag in VOID:
            return
        name = RENAME.get(tag, tag)
        if name in self.stack:
            while self.stack:  # close anything left open inside it
                top = self.stack.pop()
                self.out.append(f"</{top}>")
                if top == name:
                    break

    def handle_data(self, data):
        if self.skip:
            return
        self.out.append(escape(data, quote=False))
        self.text.append(data)

    def result(self):
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(self.text))
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        return "".join(self.out), text, self.images


def _parse(html_in):
    if len(html_in or "") > HTML_MAX:
        raise ValueError("The page is too large (2 million character limit). Split the page.")
    p = _Sanitizer()
    p.feed(html_in or "")
    p.close()
    return p


def sanitize(html_in):
    """-> (clean_html, plain_text, image_ids). Anything not on the allow-list is removed."""
    return _parse(html_in).result()


def page_refs(html_in):
    """Ids of the pages a page links to with [[page]] links (in order, no repeats)."""
    return list(dict.fromkeys(_parse(html_in).refs))


def _known_projects(con):
    rows = con.execute("SELECT DISTINCT project FROM issues WHERE project IS NOT NULL AND project != ''").fetchall()
    return {r[0] for r in rows}


def extract_keys(text, projects):
    """Jira keys of tracked projects mentioned in the text (UTF-8, ISO-8859 and the like are ignored)."""
    out = []
    for m in KEY_TEXT.finditer(text or ""):
        if m.group(1) in projects:
            k = f"{m.group(1)}-{m.group(2)}"
            if k not in out:
                out.append(k)
    return out


# ---------------------------------------------------------------- notebooks / sections / pages

def _now():
    return store.now()


def tree():
    """Everything the side panels need, titles only (page bodies are loaded one at a time)."""
    with store.connect() as con:
        nbs = store._rows(con.execute("SELECT id, name, position, color FROM notebooks ORDER BY position, id"))
        secs = store._rows(con.execute("SELECT id, notebook_id, name, position FROM sections ORDER BY position, id"))
        pages = store._rows(con.execute("SELECT id, section_id, title, updated, icon, pinned FROM pages ORDER BY updated DESC, id DESC"))
    return {"notebooks": nbs, "sections": secs, "pages": pages}


def ensure_default():
    """First visit: one notebook with one section, so the user can start typing at once."""
    with store.connect() as con:
        if con.execute("SELECT 1 FROM notebooks LIMIT 1").fetchone():
            return
        nb = con.execute("INSERT INTO notebooks (name, created) VALUES (?, ?)", ("My notes", _now())).lastrowid
        con.execute("INSERT INTO sections (notebook_id, name, created) VALUES (?, ?, ?)", (nb, "General", _now()))


def _name(value, what):
    value = (value or "").strip()
    if not value:
        raise ValueError(f"{what} name cannot be empty.")
    return value[:120]


def create_notebook(name):
    with store.connect() as con:
        pos = con.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM notebooks").fetchone()[0]
        nb = con.execute("INSERT INTO notebooks (name, position, created) VALUES (?,?,?)", (_name(name, "Notebook"), pos, _now())).lastrowid
        con.execute("INSERT INTO sections (notebook_id, name, created) VALUES (?, ?, ?)", (nb, "General", _now()))
        return nb


def rename_notebook(nid, name):
    with store.connect() as con:
        con.execute("UPDATE notebooks SET name=? WHERE id=?", (_name(name, "Notebook"), nid))


def set_notebook_color(nid, color):
    color = (color or "").strip()
    if color not in COLORS:
        raise ValueError("Unknown colour.")
    with store.connect() as con:
        con.execute("UPDATE notebooks SET color=? WHERE id=?", (color, nid))


def reorder(kind, ids, notebook_id=None):
    """Drag and drop in the tree: new order of notebooks, or of the sections of one notebook (a section dropped
    into another notebook moves there)."""
    ids = [int(i) for i in ids or []]
    with store.connect() as con:
        if kind == "notebooks":
            for pos, nid in enumerate(ids, 1):
                con.execute("UPDATE notebooks SET position=? WHERE id=?", (pos, nid))
        elif kind == "sections":
            if not con.execute("SELECT 1 FROM notebooks WHERE id=?", (notebook_id,)).fetchone():
                raise ValueError("Notebook not found.")
            for pos, sid in enumerate(ids, 1):
                con.execute("UPDATE sections SET position=?, notebook_id=? WHERE id=?", (pos, notebook_id, sid))
        else:
            raise ValueError("Unknown list.")


def create_section(notebook_id, name):
    with store.connect() as con:
        if not con.execute("SELECT 1 FROM notebooks WHERE id=?", (notebook_id,)).fetchone():
            raise ValueError("Notebook not found.")
        pos = con.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM sections WHERE notebook_id=?", (notebook_id,)).fetchone()[0]
        return con.execute("INSERT INTO sections (notebook_id, name, position, created) VALUES (?,?,?,?)",
                           (notebook_id, _name(name, "Section"), pos, _now())).lastrowid


def rename_section(sid, name):
    with store.connect() as con:
        con.execute("UPDATE sections SET name=? WHERE id=?", (_name(name, "Section"), sid))


def _delete_pages(con, page_ids):
    fts = _has_fts(con)
    files = []
    for pid in page_ids:
        for r in con.execute("SELECT id, ext FROM note_images WHERE page_id=?", (pid,)):
            files.append(os.path.join(IMG_DIR, f"{r[0]}.{r[1]}"))
        con.execute("DELETE FROM note_images WHERE page_id=?", (pid,))
        con.execute("DELETE FROM page_links WHERE page_id=?", (pid,))
        con.execute("DELETE FROM page_refs WHERE page_id=? OR target_id=?", (pid, pid))
        con.execute("DELETE FROM pages WHERE id=?", (pid,))
        con.execute("UPDATE tasks SET note_page_id=NULL WHERE note_page_id=?", (pid,))  # a card's linked page
        if fts:
            con.execute("DELETE FROM notes_fts WHERE rowid=?", (pid,))
    return files


def _remove_files(files):
    for f in files:
        try:
            os.remove(f)
        except OSError:
            pass


def delete_section(sid):
    with store.connect() as con:
        pages = [r[0] for r in con.execute("SELECT id FROM pages WHERE section_id=?", (sid,))]
        files = _delete_pages(con, pages)
        con.execute("DELETE FROM sections WHERE id=?", (sid,))
    _remove_files(files)
    return len(pages)


def delete_notebook(nid):
    with store.connect() as con:
        secs = [r[0] for r in con.execute("SELECT id FROM sections WHERE notebook_id=?", (nid,))]
        pages = [r[0] for s in secs for r in con.execute("SELECT id FROM pages WHERE section_id=?", (s,))]
        files = _delete_pages(con, pages)
        con.execute("DELETE FROM sections WHERE notebook_id=?", (nid,))
        con.execute("DELETE FROM notebooks WHERE id=?", (nid,))
    _remove_files(files)
    return len(pages)


def create_page(section_id, title=""):
    with store.connect() as con:
        if not con.execute("SELECT 1 FROM sections WHERE id=?", (section_id,)).fetchone():
            raise ValueError("Section not found.")
        stamp = _now()
        pid = con.execute("INSERT INTO pages (section_id, title, created, updated) VALUES (?,?,?,?)",
                          (section_id, (title or "").strip()[:300], stamp, stamp)).lastrowid
        if _has_fts(con):
            con.execute("INSERT INTO notes_fts (rowid, title, body) VALUES (?,?,?)", (pid, fold(title), ""))
        return pid


def get_page(pid):
    with store.connect() as con:
        row = con.execute("SELECT p.*, s.name AS section, s.notebook_id, n.name AS notebook FROM pages p "
                          "LEFT JOIN sections s ON s.id=p.section_id LEFT JOIN notebooks n ON n.id=s.notebook_id "
                          "WHERE p.id=?", (pid,)).fetchone()
        if not row:
            return None
        page = dict(row)
        page["keys"] = [r[0] for r in con.execute("SELECT issue_key FROM page_links WHERE page_id=? ORDER BY issue_key", (pid,))]
        # pages whose [[link]] points here, newest first
        page["backlinks"] = store._rows(con.execute(
            "SELECT p.id, p.title, p.icon, p.updated FROM page_refs r JOIN pages p ON p.id=r.page_id "
            "WHERE r.target_id=? ORDER BY p.updated DESC LIMIT 50", (pid,)))
        page["words"] = len((page.pop("text", None) or "").split())
        return page


def save_page(pid, title=None, html=None):
    """Sanitize, store, re-index (search + Jira keys) one page. Returns the stored page."""
    with store.connect() as con:
        row = con.execute("SELECT title, html FROM pages WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ValueError("Page not found.")
        title = (row[0] if title is None else title).strip()[:300]
        parsed = _parse(row[1] if html is None else html)
        clean, text, images = parsed.result()
        keys = extract_keys(title + "\n" + text, _known_projects(con))
        con.execute("UPDATE pages SET title=?, html=?, text=?, updated=? WHERE id=?", (title, clean, text, _now(), pid))
        con.execute("DELETE FROM page_links WHERE page_id=?", (pid,))
        for k in keys:
            con.execute("INSERT OR IGNORE INTO page_links (page_id, issue_key) VALUES (?,?)", (pid, k))
        con.execute("DELETE FROM page_refs WHERE page_id=?", (pid,))
        for target in dict.fromkeys(parsed.refs):
            if target != pid:
                con.execute("INSERT OR IGNORE INTO page_refs (page_id, target_id) VALUES (?,?)", (pid, target))
        for img in images:  # an image pasted here belongs to this page (deleted with it)
            con.execute("UPDATE note_images SET page_id=? WHERE id=? AND (page_id IS NULL OR page_id=?)", (pid, img, pid))
        if _has_fts(con):
            con.execute("DELETE FROM notes_fts WHERE rowid=?", (pid,))
            con.execute("INSERT INTO notes_fts (rowid, title, body) VALUES (?,?,?)", (pid, fold(title), fold(text)))
    backup_daily()
    return get_page(pid)


def move_page(pid, section_id):
    with store.connect() as con:
        if not con.execute("SELECT 1 FROM sections WHERE id=?", (section_id,)).fetchone():
            raise ValueError("Section not found.")
        con.execute("UPDATE pages SET section_id=? WHERE id=?", (section_id, pid))


def set_page_look(pid, icon=None, pinned=None):
    """Page icon (a short emoji / symbol, shown in the tree and before the title) and pinning. Not a content change:
    the 'updated' time stays."""
    with store.connect() as con:
        if icon is not None:
            icon = str(icon).strip()
            if len(icon) > 8 or "<" in icon or ">" in icon:
                raise ValueError("The icon must be a single emoji or symbol.")
            con.execute("UPDATE pages SET icon=? WHERE id=?", (icon, pid))
        if pinned is not None:
            con.execute("UPDATE pages SET pinned=? WHERE id=?", (1 if pinned else 0, pid))


def delete_page(pid):
    with store.connect() as con:
        files = _delete_pages(con, [pid])
    _remove_files(files)


# ---------------------------------------------------------------- search

def _snippet(text, terms, width=70):
    """A short piece of the original text around the first match, with the matches marked."""
    folded = fold(text)
    pos = min([folded.find(t) for t in terms if folded.find(t) >= 0] or [0])
    start = max(0, pos - width // 3)
    piece, fpiece = text[start:start + width], folded[start:start + width]
    marks = []
    for t in terms:
        i = fpiece.find(t)
        while t and i >= 0:
            marks.append((i, i + len(t)))
            i = fpiece.find(t, i + len(t))
    out, last = [], 0
    for a, b in sorted(marks):
        if a < last:
            continue
        out.append({"t": piece[last:a]})
        out.append({"t": piece[a:b], "m": True})
        last = b
    out.append({"t": piece[last:]})
    return {"pre": start > 0, "post": start + width < len(text), "parts": [p for p in out if p["t"]]}


# notebooks written by the AI agent / made from the calendar: their pages come after the analyst's own notes
DEMOTED_NOTEBOOKS = ("work log", "meetings")
TITLE_WEIGHT = 5.0  # a word in the title counts this many times a word in the text


def _query(q):
    """Folded search text -> (FTS5 query, words to mark in the snippet).

    "quoted text" = that exact phrase; a word joined by - . / (DEMO-7245, 3.4) = its parts as a phrase; words of one or
    two letters match whole words only (no "ga" -> "gate"), longer words also as the start of a word. All must occur."""
    groups, terms = [], []
    for m in re.finditer(r'"([^"]*)"?|(\S+)', fold(q)):
        quoted = m.group(1) is not None
        parts = [p for p in re.split(r"[^\w]+", m.group(1) if quoted else m.group(2)) if p]
        if not parts:
            continue
        terms += parts
        prefix = not quoted and len(parts[-1]) > 2
        groups.append('"' + " ".join(parts) + '"' + ("*" if prefix else ""))
    return " ".join(groups), list(dict.fromkeys(terms))


def search(q, limit=50):
    match, terms = _query(q)
    if not terms:
        return []
    with store.connect() as con:
        if _has_fts(con):
            score = {r[0]: r[1] for r in con.execute(
                "SELECT rowid, bm25(notes_fts, ?, 1.0) FROM notes_fts WHERE notes_fts MATCH ? ORDER BY 2 LIMIT ?",
                (TITLE_WEIGHT, match, limit * 4 + 20))}
        else:
            score = {r[0]: 0.0 for r in con.execute("SELECT id, title, text FROM pages").fetchall()
                     if all(t in fold((r[1] or "") + " " + (r[2] or "")) for t in terms)}
        if not score:
            return []
        marks = ",".join("?" * len(score))
        rows = con.execute(f"SELECT p.id, p.title, p.text, p.updated, s.name, n.name FROM pages p "
                           f"LEFT JOIN sections s ON s.id=p.section_id LEFT JOIN notebooks n ON n.id=s.notebook_id "
                           f"WHERE p.id IN ({marks})", list(score)).fetchall()
        # newest first among equally good matches, then: own notes before agent / calendar notebooks, best match first
        # bm25 is negative (lower = better) and its scale depends on the notes, so compare to the best match:
        # pages within 10% of each other count as equally good
        best = min(score.values()) or -1.0
        rows.sort(key=lambda r: r[3] or "", reverse=True)
        rows.sort(key=lambda r: (fold(r[5] or "") in DEMOTED_NOTEBOOKS, -round(score[r[0]] / best, 1)))
        return [{"id": r[0], "title": r[1], "updated": r[3], "section": r[4], "notebook": r[5],
                 "snippet": _snippet(r[2] or "", terms)} for r in rows[:limit]]


def pages_for_key(key):
    with store.connect() as con:
        return store._rows(con.execute(
            "SELECT p.id, p.title, p.updated, s.name AS section, n.name AS notebook FROM page_links l JOIN pages p ON p.id=l.page_id "
            "LEFT JOIN sections s ON s.id=p.section_id LEFT JOIN notebooks n ON n.id=s.notebook_id "
            "WHERE l.issue_key=? ORDER BY p.updated DESC", (key,)))


def relink_all():
    """Re-extract Jira keys of every page (after a sync brought in new projects)."""
    with store.connect() as con:
        projects = _known_projects(con)
        for pid, title, text in con.execute("SELECT id, title, text FROM pages").fetchall():
            con.execute("DELETE FROM page_links WHERE page_id=?", (pid,))
            for k in extract_keys((title or "") + "\n" + (text or ""), projects):
                con.execute("INSERT OR IGNORE INTO page_links (page_id, issue_key) VALUES (?,?)", (pid, k))


# ---------------------------------------------------------------- images

_MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"))


def _image_ext(data):
    for sig, ext in _MAGIC:
        if data.startswith(sig):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_image(data):
    if not data:
        raise ValueError("The image is empty.")
    if len(data) > IMAGE_MAX:
        raise ValueError("The image is too large (8 MB limit).")
    ext = _image_ext(data)
    if not ext:
        raise ValueError("Only PNG, JPEG or WebP images can be added.")
    os.makedirs(IMG_DIR, exist_ok=True)
    iid = uuid.uuid4().hex
    with open(os.path.join(IMG_DIR, f"{iid}.{ext}"), "wb") as f:
        f.write(data)
    with store.connect() as con:
        con.execute("INSERT INTO note_images (id, page_id, ext, bytes, created) VALUES (?,?,?,?,?)", (iid, None, ext, len(data), _now()))
    return {"id": iid, "url": f"/notes-img/{iid}.{ext}", "bytes": len(data)}


def image_file(name):
    m = re.match(r"^([0-9a-f]{32})\.(webp|png|jpg)$", name or "")
    if not m:
        return None
    path = os.path.join(IMG_DIR, name)
    return path if os.path.isfile(path) else None


def stats():
    with store.connect() as con:
        pages = con.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(html)), 0) FROM pages").fetchone()
        imgs = con.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM note_images").fetchone()
    return {"pages": pages[0], "page_bytes": pages[1], "images": imgs[0], "image_bytes": imgs[1]}


# ---------------------------------------------------------------- daily backup

def backup_daily(force=False):
    """Once a day: a consistent copy of the database (everything: packages, notes, tests…) and new images."""
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        day = datetime.now().strftime("%Y-%m-%d")
        target = os.path.join(BACKUP_DIR, f"preflight-{day}.db")
        if os.path.exists(target) and not force:
            return None
        src = sqlite3.connect(DB_FILE)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        if os.path.isdir(IMG_DIR):
            img_bak = os.path.join(BACKUP_DIR, "images")
            os.makedirs(img_bak, exist_ok=True)
            for name in os.listdir(IMG_DIR):
                if not os.path.exists(os.path.join(img_bak, name)):
                    shutil.copy2(os.path.join(IMG_DIR, name), img_bak)
        olds = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("preflight-") and f.endswith(".db"))
        for f in olds[:-BACKUPS_KEEP]:
            os.remove(os.path.join(BACKUP_DIR, f))
        return target
    except OSError:
        return None

# ---------------------------------------------------------------- meeting notes (from a calendar event)

MEETINGS_NOTEBOOK = "Meetings"
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_KEY_IN_TEXT = re.compile(r"\b([A-Z][A-Z0-9_]+-\d+)\b")


def event_key(cal_id, uid, start):
    return f"{cal_id}|{uid}|{start}"


def meeting_pages(keys):
    """{event_key: page_id} for the events that already have a note page (deleted pages do not count)."""
    keys, out = list(keys or []), {}
    with store.connect() as con:
        for n in range(0, len(keys), 400):
            chunk = keys[n:n + 400]
            marks = ",".join("?" * len(chunk))
            for k, pid in con.execute(f"SELECT m.event_key, m.page_id FROM meeting_notes m JOIN pages p ON p.id=m.page_id "
                                      f"WHERE m.event_key IN ({marks})", chunk):
                out[k] = pid
    return out


def _local(value, all_day):
    if all_day:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d")
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


def _meeting_section(day):
    """The Meetings notebook (made on first use) and its section for the month of the meeting."""
    month = f"{_MONTHS[day.month - 1]} {day.year}"
    with store.connect() as con:
        nb = con.execute("SELECT id FROM notebooks WHERE name=? COLLATE NOCASE ORDER BY id LIMIT 1", (MEETINGS_NOTEBOOK,)).fetchone()
    if nb:
        nb = nb[0]
    else:
        nb = create_notebook(MEETINGS_NOTEBOOK)
        with store.connect() as con:  # the new notebook's empty "General" section becomes this month's
            con.execute("UPDATE sections SET name=? WHERE notebook_id=?", (month, nb))
    with store.connect() as con:
        sec = con.execute("SELECT id FROM sections WHERE notebook_id=? AND name=? ORDER BY id LIMIT 1", (nb, month)).fetchone()
    return sec[0] if sec else create_section(nb, month)


def meeting_note(ev, key_prefixes=()):
    """The note page of a calendar event (cal_events row): opened if it exists, otherwise made in Meetings ›
    <month> with the meeting's time, organizer and the Jira keys of its description. Returns (page_id, created)."""
    key = event_key(ev["cal_id"], ev["uid"], ev["start"])
    found = meeting_pages([key]).get(key)
    if found:
        return found, False
    start, end = _local(ev["start"], ev["all_day"]), _local(ev["end"], ev["all_day"])
    day = f"{_WEEKDAYS[start.weekday()]} {start.day} {_MONTHS[start.month - 1]} {start.year}"
    when = day if ev["all_day"] else f"{day} · {start:%H:%M}–{end:%H:%M}"
    title = f"{(ev['title'] or 'Meeting').strip()[:150]} · {start:%d.%m.%Y}"
    pre = set(key_prefixes or ())
    keys = []
    for k in _KEY_IN_TEXT.findall(f"{ev['title'] or ''} {ev['description'] or ''}"):
        if (not pre or k.split("-")[0] in pre) and k not in keys:
            keys.append(k)
    html = f"<p><b>Date:</b> {escape(when)}"
    if ev["organizer"]:
        html += f" · <b>Organizer:</b> {escape(ev['organizer'])}"
    html += "</p>"
    if keys:
        html += f"<p><b>Issues:</b> {escape(', '.join(keys[:30]))}</p>"
    html += ("<h2>Notes</h2><p><br></p><h2>Decisions</h2><ul><li><br></li></ul>"
             '<h2>Action items</h2><ul class="check"><li data-checked="0"><br></li></ul>')
    pid = create_page(_meeting_section(start), title)
    save_page(pid, title, html)
    set_page_look(pid, icon="📅")
    with store.connect() as con:
        con.execute("INSERT OR REPLACE INTO meeting_notes (event_key, page_id, created) VALUES (?,?,?)", (key, pid, _now()))
    return pid, True


# ---------------------------------------------------------------- checklist lines -> Tasks

def _item(text):
    return " ".join(str(text or "").split())[:300]


def sent_items(pid):
    with store.connect() as con:
        return [r[0] for r in con.execute("SELECT item FROM page_tasks WHERE page_id=? ORDER BY created, rowid", (pid,))]


def send_to_tasks(pid, items):
    """One task per checklist line (lines sent before are skipped). The task links back to the page; a Jira key in
    the line links the task to that issue unless the issue already has a card. Returns the new task ids."""
    from . import tasks
    page = get_page(pid)
    if not page:
        raise ValueError("Page not found.")
    done = set(sent_items(pid))
    note = f'From the note page "{page["title"] or "Untitled"}".'
    made = []
    for raw in items or []:
        text = _item(raw)
        if not text or text in done:
            continue
        m = _KEY_IN_TEXT.search(text)
        try:
            tid = tasks.create_task(text, issue_key=m.group(1) if m else None, note=note)
        except tasks.DuplicateKey:
            tid = tasks.create_task(text, note=note)
        tasks.update_task(tid, note_page_id=pid)
        with store.connect() as con:
            con.execute("INSERT OR IGNORE INTO page_tasks (page_id, item, task_id, created) VALUES (?,?,?,?)", (pid, text, tid, _now()))
        done.add(text)
        made.append(tid)
    return made
