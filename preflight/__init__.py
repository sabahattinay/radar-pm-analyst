"""Radar (formerly Clearance): analyst workspace for Jira boards (packages, labels, notes, tasks, test cases)."""
import os

APP_NAME = "Radar"  # shown name (window, shortcuts, Windows Apps)
DATA_NAME = "Radar"  # data and program folder name (%LOCALAPPDATA%\Radar, %LOCALAPPDATA%\Programs\Radar)
LEGACY_NAME = "Clearance"  # name of the earlier public release: its data folder is moved once (see _user_dir)
APP_ID = "preflight-desk"  # health-check identity and Windows AppUserModelID; kept on purpose so the old and the
                          # new version recognise each other (one copy at a time, taskbar pins keep grouping)
VERSION = "0.43.0"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


MIGRATED = None  # (old, new) when this start moved the data folder; the launcher logs it


def _user_dir():
    """User data (config.json, preflight.db, notes, logs) lives apart from the code.

    PREFLIGHT_HOME overrides it (tests); otherwise %LOCALAPPDATA%\\Radar. The first start after the rename moves
    %LOCALAPPDATA%\\Clearance there in one step (a rename on the same disk: nothing is copied or lost). If the old
    folder is in use (the old version is still open), this start keeps using it and the next start moves it.
    """
    global MIGRATED
    override = os.environ.get("PREFLIGHT_HOME")
    if override:
        return os.path.abspath(override)
    local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    new, old = os.path.join(local, DATA_NAME), os.path.join(local, LEGACY_NAME)
    if not os.path.exists(new) and os.path.isdir(old):
        try:
            os.rename(old, new)
            MIGRATED = (old, new)
        except OSError:
            return old
    return new


USER_DIR = _user_dir()
DATA_DIR = os.path.join(USER_DIR, "data")
CONFIG_FILE = os.path.join(USER_DIR, "config.json")
DB_FILE = os.path.join(USER_DIR, "preflight.db")
DEFAULT_PORT = 5180  # 5060 is blocked by Chromium/WebView2 (ERR_UNSAFE_PORT)
