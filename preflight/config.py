"""config.json: Jira connection, boards, sync window, theme. Written atomically with a .bak copy."""
import copy
import json
import os
import re
import shutil
import threading

from . import CONFIG_FILE, USER_DIR, secrets

DEFAULTS = {
    "jira": {
        "base_url": "",
        "auth": "server",     # server: personal access token (Bearer) | cloud: e-mail + API token (Basic)
        "email": "",          # Jira Cloud account e-mail (cloud only)
        "token": "",          # DPAPI-encrypted token (PAT or Cloud API token); never returned to the UI
        "first_sync_days": 180,  # first sync of a board pulls issues updated in this many days
    },
    "boards": [],             # [{"id": 123, "name": "DEMO", "project": "DEMO", "filter_jql": "...", "last_sync": "..."}]
    "jql_sources": [],
    # [{"id", "name", "color", "hidden", "url" (DPAPI-encrypted ICS link, never returned to the UI), "host",
    #   "last_sync", "last_error", "count"}] - see calendars.py
    "calendars": [],        # [{"id": "q1", "name": "All DEMO/APP", "jql": "project in (DEMO, APP)", "last_sync": ""}]
    "theme": "dark",          # kept for older versions; "appearance.mode" is the source since 0.19.0
    "appearance": {
        "mode": "dark",           # dark | light | system (follows the Windows app theme)
        "style": "soft",          # soft (Todoist-like, Inter) | classic (0.19 look)
        "light_tone": "sand",     # see APPEARANCE_CHOICES
        "dark_tone": "charcoal",
        "accent": "peach",        # the logo's colour (0.21.2)
        "rev": 2,                 # 2 = the blue default became peach (see load)
        "density": "comfortable",
        "scale": 100,             # whole UI, percent
        "sidebar": "full",        # full | mini (icons only)
    },
    # issue types hidden on the Maddeler screen (their descriptions are not stored either)
    "hidden_types": ["Security Task", "Test Task", "UAT Task", "Development Task"],
    # issues hidden one by one (right-click > Hide from Radar): [{"key", "summary", "at"}]; synced items are dropped
    "hidden_keys": [],
    # hide rules: [{"field": "status" | "resolution" | "label", "value": "Rejected"}]; sent to Jira as "not in"
    "hide_rules": [],
    "views": [],            # saved filter views: [{"name": "...", "filter": {...}}]
    # Maddeler > "Board'a al": the card's project is guessed from the issue key (a list, so deleting a rule sticks)
    "task_project_rules": [],  # e.g. [{"prefix": "APP", "project": "Mobile app"}]
    "pomodoro": {
        "focus_min": 25, "short_min": 5, "long_min": 15,   # minutes
        "long_every": 4,          # a long break after every N focus sessions
        "auto_break": False,      # start the break by itself when a focus ends
        "auto_focus": False,      # start the next focus by itself when a break ends
        "sound": True, "volume": 60,
        "raise_window": True,     # bring the window forward when time is up
        "daily_goal": 8,          # focus sessions per day
    },
    # code trace (0.60.0): local git clones read with `git log` ([{"name", "path", "branches": [...]}]) and how
    # many days of history to scan; Radar never writes to them (Fetch runs `git fetch` only when pressed)
    "code_repos": [],
    "code_days": 365,
    "task_goal": {
        "daily": 5,               # tasks ticked per day (0 = no goal, no streak)
        "days_off": [5, 6],       # 0 = Monday ... 6 = Sunday: these days never break the streak
        "sound": True,            # short sound when a task is ticked (volume from the pomodoro settings)
    },
}

POMODORO_LIMITS = {"focus_min": (1, 180), "short_min": (1, 180), "long_min": (1, 180), "long_every": (1, 12),
                   "volume": (0, 100), "daily_goal": (0, 50)}
POMODORO_FLAGS = ("auto_break", "auto_focus", "sound", "raise_window")


APPEARANCE_CHOICES = {
    "mode": ("dark", "light", "system"),
    "style": ("soft", "classic", "calm"),
    "light_tone": ("sand", "clean", "paper", "mist", "contrast", "sage", "arctic", "blush"),
    "dark_tone": ("charcoal", "midnight", "graphite", "dim", "black", "arctic", "forest", "plum", "mocha"),
    "accent": ("peach", "blue", "indigo", "violet", "teal", "green", "amber", "rose", "crimson", "sky", "slate"),
    "density": ("comfortable", "compact"),
    "sidebar": ("full", "mini"),
}
APPEARANCE_SCALES = (90, 100, 110, 125)


def check_appearance(data):
    """Validated appearance settings from the UI (only known keys and values)."""
    if not isinstance(data, dict):
        raise ValueError("Invalid appearance settings.")
    out = {}
    for k, allowed in APPEARANCE_CHOICES.items():
        if k in data:
            if data[k] not in allowed:
                raise ValueError(f"Invalid value for {k}.")
            out[k] = data[k]
    if "scale" in data:
        try:
            v = int(data["scale"])
        except (TypeError, ValueError):
            raise ValueError("Invalid UI scale.")
        if v not in APPEARANCE_SCALES:
            raise ValueError("Invalid UI scale.")
        out["scale"] = v
    return out


def check_task_goal(data):
    """Validated daily task goal settings from the UI."""
    if not isinstance(data, dict):
        raise ValueError("Invalid task goal settings.")
    out = {}
    if "daily" in data:
        try:
            v = int(data["daily"])
        except (TypeError, ValueError):
            raise ValueError("The daily goal must be a whole number.")
        if not 0 <= v <= 50:
            raise ValueError("The daily goal must be between 0 and 50.")
        out["daily"] = v
    if "days_off" in data:
        d = data["days_off"]
        if not isinstance(d, list) or not all(isinstance(x, int) and 0 <= x <= 6 for x in d) or len(set(d)) > 6:
            raise ValueError("Invalid days off.")
        out["days_off"] = sorted(set(d))
    if "sound" in data:
        out["sound"] = bool(data["sound"])
    return out


PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,19}$")


def check_project_rules(rules):
    """Validated "Jira project key -> task project name" rules from the UI (empty rows are dropped)."""
    if not isinstance(rules, list) or len(rules) > 50:
        raise ValueError("Invalid project rules.")
    out, seen = [], set()
    for r in rules:
        if not isinstance(r, dict):
            raise ValueError("Invalid project rules.")
        prefix = str(r.get("prefix") or "").strip().upper()
        project = str(r.get("project") or "").strip()[:80]
        if not prefix and not project:
            continue
        if not PREFIX_RE.match(prefix):
            raise ValueError("Invalid Jira project key: " + (prefix or "(empty)"))
        if not project:
            raise ValueError("The task project for " + prefix + " cannot be empty.")
        if prefix in seen:
            raise ValueError("There are two rules for " + prefix + ".")
        seen.add(prefix)
        out.append({"prefix": prefix, "project": project})
    return out


def check_pomodoro(data):
    """Validated pomodoro settings from the UI (only known keys; numbers within limits)."""
    if not isinstance(data, dict):
        raise ValueError("Invalid pomodoro settings.")
    out = {}
    for k, (lo, hi) in POMODORO_LIMITS.items():
        if k in data:
            try:
                v = int(data[k])
            except (TypeError, ValueError):
                raise ValueError("Pomodoro durations must be whole numbers.")
            if not lo <= v <= hi:
                raise ValueError(f"Pomodoro value must be between {lo} and {hi}.")
            out[k] = v
    for k in POMODORO_FLAGS:
        if k in data:
            out[k] = bool(data[k])
    return out

_lock = threading.RLock()


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load():
    with _lock:
        data = {}
        if os.path.isfile(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                bak = CONFIG_FILE + ".bak"
                if os.path.isfile(bak):
                    with open(bak, encoding="utf-8") as f:
                        data = json.load(f)
        if "appearance" not in data and data.get("theme") in ("dark", "light"):
            data["appearance"] = {"mode": data["theme"]}  # config written before 0.19.0
        a = data.get("appearance")
        if isinstance(a, dict) and a.get("rev", 1) < 2:  # before 0.21.2: the old blue default follows the new logo
            if a.get("accent", "blue") == "blue":
                a["accent"] = "peach"
            a["rev"] = 2
        if isinstance(a, dict) and "style" not in a:  # before 0.21.0: move to the new look, the old one stays a choice
            a["style"] = "soft"
            if a.get("light_tone") in (None, "clean"):
                a["light_tone"] = "sand"
            if a.get("dark_tone") in (None, "midnight"):
                a["dark_tone"] = "charcoal"
        cfg = _merge(DEFAULTS, data)
        try:  # a hand-edited bad value falls back to the default instead of breaking the page
            check_appearance(cfg["appearance"])
        except ValueError:
            cfg["appearance"] = copy.deepcopy(DEFAULTS["appearance"])
        return cfg


def save(cfg):
    with _lock:
        os.makedirs(USER_DIR, exist_ok=True)
        if os.path.isfile(CONFIG_FILE):
            shutil.copyfile(CONFIG_FILE, CONFIG_FILE + ".bak")
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)


def update(fn):
    """Load, let fn mutate, save; returns the new config."""
    with _lock:
        cfg = load()
        fn(cfg)
        save(cfg)
        return cfg


def token(cfg=None):
    cfg = cfg or load()
    return secrets.decrypt(cfg["jira"].get("token") or "")


def set_token(value):
    """'' keeps the current token, None removes it."""
    if value == "":
        return
    def fn(cfg):
        cfg["jira"]["token"] = secrets.encrypt(value) if value else ""
    update(fn)


def public(cfg=None):
    """Config as the UI may see it: the token is reduced to a flag."""
    cfg = copy.deepcopy(cfg or load())
    cfg["jira"]["token_set"] = bool(cfg["jira"].pop("token", ""))
    for c in cfg.get("calendars") or []:  # the ICS link is a secret too
        c.pop("url", None)
    return cfg
