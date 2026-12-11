"""Windows notifications (toast) without a library: a hidden PowerShell asks the Windows notification API.

The toast carries Radar's AppUserModelID, so Windows shows it with Radar's name and icon; Windows knows that id from
the Start menu shortcut made by the installer (tools/install.ps1). Without the shortcut (running from source)
PowerShell's own id is used, so the toast still appears. Texts go through environment variables and are XML-escaped
in the script: nothing the user typed becomes code.
"""
import logging
import os
import subprocess

from . import APP_ID, APP_NAME

log = logging.getLogger("notify")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PS_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

# scenario="reminder" keeps the toast on screen until it is dismissed (like an Outlook reminder)
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$e = { param($s) [Security.SecurityElement]::Escape([string]$s) }
$t = & $e $env:RADAR_N_TITLE; $b = & $e $env:RADAR_N_BODY; $a = & $e $env:RADAR_N_ATTR
$xml = "<toast scenario='reminder'><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text>" +
       "<text placement='attribution'>$a</text></binding></visual>" +
       "<actions><action activationType='system' arguments='dismiss' content=''/></actions>" +
       "<audio src='ms-winsoundevent:Notification.Reminder'/></toast>"
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:RADAR_N_APP).Show(
    [Windows.UI.Notifications.ToastNotification]::new($doc))
"""


def app_id():
    """Radar's id when its Start menu shortcut exists (Windows shows toasts only for an id it knows)."""
    programs = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs")
    return APP_ID if os.path.isfile(os.path.join(programs, f"{APP_NAME}.lnk")) else PS_APP_ID


def enabled():
    return os.name == "nt" and not os.environ.get("PREFLIGHT_NO_TOASTS")


def command(title, body="", attribution="Reminder"):
    """The PowerShell command line and its environment (separate so the test can run it and read errors)."""
    env = dict(os.environ, RADAR_N_TITLE=str(title)[:200], RADAR_N_BODY=str(body)[:300],
               RADAR_N_ATTR=str(attribution)[:60], RADAR_N_APP=app_id())
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _SCRIPT], env


def toast(title, body="", attribution="Reminder"):
    """Show one Windows notification; returns False when it could not be started (logged, never raised)."""
    if not enabled():
        return False
    args, env = command(title, body, attribution)
    try:
        subprocess.Popen(args, env=env, creationflags=CREATE_NO_WINDOW,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        log.warning("could not show a Windows notification", exc_info=True)
        return False
