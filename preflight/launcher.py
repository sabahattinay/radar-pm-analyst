"""Desktop launcher: runs the API in-process and shows it in a native window (Edge app window as fallback).

Closing the window stops everything. If a copy is already running, its window is brought to the front.
"""
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from werkzeug.serving import make_server

from . import APP_ID, APP_NAME, BASE_DIR, DATA_DIR, DATA_NAME, DEFAULT_PORT

log = logging.getLogger("launcher")
ICON_FILE = os.path.join(BASE_DIR, "web", "assets", "app.ico")

# Preflight draws plain lists and forms: GPU acceleration buys nothing but costs a separate ~90 MB
# process. Software rendering inside the browser process is enough. PREFLIGHT_WEBVIEW_ARGS overrides
# (e.g. "" to go back to the WebView2 defaults).
WEBVIEW_ARGS = "--disable-gpu --disable-gpu-compositing --in-process-gpu --disable-features=msWebOOUI,msPdfOOUI"


def _webview_args():
    return os.environ.get("PREFLIGHT_WEBVIEW_ARGS", WEBVIEW_ARGS)
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _setup_logging():
    os.makedirs(DATA_DIR, exist_ok=True)
    logfile = os.path.join(DATA_DIR, "app.log")
    try:
        if os.path.exists(logfile) and os.path.getsize(logfile) > 2_000_000:
            os.replace(logfile, logfile + ".old")
    except OSError:
        pass
    logging.basicConfig(filename=logfile, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    if sys.stdout is None or sys.stderr is None:  # pythonw has no console
        stream = open(logfile, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


def _probe(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return json.loads(r.read().decode()).get("app") == APP_ID
    except Exception:
        return False


def _port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _focus_existing(port, view=None):
    try:
        payload = json.dumps({"view": view} if view else {}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/focus", data=payload, method="POST",
                                     headers={"Content-Type": "application/json", "X-PF": "1"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read().decode()).get("ok")
    except Exception:
        return False


def _message(text):
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40)


def _set_app_id():
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        log.warning("could not set AppUserModelID", exc_info=True)


def _edge():
    for path in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                 os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.exists(path):
            return path
    return shutil.which("msedge")


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    # "Radar Notes" shortcut: --view=notes opens (or switches the running copy to) the notes screen
    view = next((a.split("=", 1)[1] for a in argv if a.startswith("--view=")), None)
    view = view if view in ("notes", "issues", "packages", "settings") else None
    _setup_logging()
    _set_app_id()
    from . import MIGRATED, USER_DIR
    if MIGRATED:
        log.info("data folder moved from %s to %s (rename to Radar)", *MIGRATED)
    elif os.path.basename(USER_DIR.rstrip("\\/")) != DATA_NAME and not os.environ.get("PREFLIGHT_HOME"):
        log.info("old data folder in use, it will be moved on the next start: %s", USER_DIR)

    for port in range(DEFAULT_PORT, DEFAULT_PORT + 10):
        if _probe(port):
            if not _focus_existing(port, view):
                webbrowser.open(f"http://127.0.0.1:{port}/" + (f"#{view}" if view else ""))
            return 0
        if _port_free(port):
            break
    else:
        _message(f"No free port found ({DEFAULT_PORT}-{DEFAULT_PORT + 9}).")
        return 1

    from .server import app, start_pomodoro_watch, start_reminder_watch, state
    from . import tasks
    _close_pomodoro(tasks, "left open by the last run")
    server = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True, name="http").start()
    url = f"http://127.0.0.1:{port}/" + (f"#{view}" if view else "")
    log.info("server listening on %s", url)
    from . import notes
    threading.Thread(target=notes.backup_daily, daemon=True, name="backup").start()
    pomodoro_stop = start_pomodoro_watch()
    reminder_stop = start_reminder_watch()

    try:
        if "--browser" in argv:
            raise ImportError("browser mode requested")
        import webview
        _run_window(webview, url, state)
    except Exception as exc:
        log.warning("native window unavailable (%s); falling back to browser", exc)
        _run_browser(url, state)

    pomodoro_stop.set()
    reminder_stop.set()
    _close_pomodoro(tasks, "app closed")  # a running counter is saved as partial with the time so far
    server.shutdown()
    return 0


def _close_pomodoro(tasks, why):
    try:
        s = tasks.close_abandoned()
        if s:
            log.info("pomodoro session %s closed (%s): %s s", s["id"], why, s["actual_sec"])
    except Exception:
        log.warning("could not close the pomodoro session", exc_info=True)


_LIGHT_BG = {"sand": "#ffffff", "clean": "#f4f5f8", "paper": "#f6f3ec", "mist": "#eef2f7", "contrast": "#ffffff"}
_DARK_BG = {"charcoal": "#191918", "midnight": "#0e1118", "graphite": "#151515", "dim": "#1f2430", "black": "#000000"}


def _windows_uses_light():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return False


def _window_background():
    """The window colour before the page paints, matching the chosen theme (no flash of the wrong colour)."""
    try:
        from . import config
        a = config.load()["appearance"]
    except Exception:
        return _DARK_BG["midnight"]
    light = a["mode"] == "light" or (a["mode"] == "system" and _windows_uses_light())
    return _LIGHT_BG.get(a["light_tone"], "#f4f5f8") if light else _DARK_BG.get(a["dark_tone"], "#0e1118")


def _run_window(webview, url, state):
    args = _webview_args()
    if args and not os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"):
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = args  # read by the WebView2 runtime at start
    window = webview.create_window(APP_NAME, url, width=1480, height=920, min_size=(1000, 640),
                                   background_color=_window_background(), text_select=True)
    state["window"] = window

    def open_note_window(url, title):
        """A small window for one note page, at the right edge of the screen (Notes › open in a new window)."""
        try:
            scr = webview.screens[0]
            x, y = max(0, scr.width - 600), 70
        except Exception:
            x = y = None
        return webview.create_window(title, url, width=560, height=780, x=x, y=y, min_size=(380, 360),
                                     background_color=_window_background(), text_select=True)
    state["open_window"] = open_note_window
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    icon = ICON_FILE if os.path.isfile(ICON_FILE) else None
    webview.start(private_mode=False, storage_path=os.path.join(DATA_DIR, "webview"), icon=icon)


def _run_browser(url, state, idle_seconds=45):
    """Fallback: Edge app window (or default browser); exit when the page stops sending heartbeats."""
    edge = _edge()
    if edge:
        subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={os.path.join(DATA_DIR, 'edge')}", *_webview_args().split()],
                         creationflags=CREATE_NO_WINDOW)
    else:
        webbrowser.open(url)
    state["last_heartbeat"] = time.time() + 30
    while True:
        time.sleep(1)
        if time.time() - state["last_heartbeat"] > idle_seconds:
            log.info("no heartbeat, shutting down")
            return


if __name__ == "__main__":
    sys.exit(main())
