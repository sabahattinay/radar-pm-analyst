# Radar

A desktop workspace for business analysts and testers who live in Jira.

Radar **reads** issues from the Jira boards and JQL queries you follow and lets you organise your own work around
them: release packages with a checklist and a dependency report, a board of where every issue really stands, a
"what changed since the last sync" feed, private tags, effort estimates, test cases, notes, your Outlook / Google
calendar, follow-ups and reminders, a view of where each issue is in your git branches, a personal Kanban board with
a pomodoro timer and a Todoist-style quick add.

- **Jira is read-only.** Radar only sends GET requests. Moving a card, ticking a task, tagging or hiding an issue
  or writing a note never changes anything in Jira.
- **Your data stays on your computer.** Packages, tags, notes, effort, test cases, tasks and focus records live in a
  local SQLite database. Nothing is sent anywhere except the read requests to your own Jira (and to the calendar
  links you add).
- **Works with Jira Server / Data Center and Jira Cloud.**
- Windows only, no administrator rights needed, about 190 MB of memory while open.

## Features

- **Issues** — Jira-like multi-select filters (type, status, assignee, sprint, resolution, labels, fix version …)
  with counts, saved views, "new bugs" (last 7 days), right-click menu, bulk actions, and an issue panel with
  Overview / Test cases / Notes tabs (description, comments, attachments as links, sub-tasks).
- **"Real status"** — when a story still says *Analysis* in Jira but its development sub-task is already in test,
  Radar shows the sub-task's stage ("Dev: Ready for Test", with "Jira: Analysis" underneath). Works with sub-task
  types such as *Development Task* and *Test Task*.
- **Board** — every followed issue as a card in stage columns (To do / Analysis, Development, Ready for test,
  In test, UAT, Ready for release, Done), placed by its real status. Quick filters, column hiding, sorting.
- **Changes** — what the last syncs saw: status, assignee, priority, sprint and sub-task changes and new issues, day
  by day. No extra Jira requests.
- **Packages** — group issues into releases or sprints. Stage (Planning … Live, Rolled back), effort (man-days),
  test progress, a release **checklist** (tests passed, dependency report given, a security scan row and your own
  rows) and a **dependency report** (configuration changes, DB script + rollback, impact analysis). Items that are
  not in Jira can be added too. Printable HTML report and CSV.
- **Hide issues** — right-click › *Hide from Radar*, or rules (status, resolution, label) that keep whole groups
  out of every sync.
- **Code** — where each issue is in your code, read from local git clones (read-only): commits per branch, the
  release branch / tag it first appears in, and *Compare branches* (per issue, what develop has that master or a
  release does not, keyless commits you can link by hand). Shown in packages, the issue panel and the report.
- **Follow-ups** — what you are waiting for from whom, linked to Jira issues, copyable as a message to the person.
- **Reminders** — one line sets the time ("tomorrow 10:00", "every day 9:30"); Windows notification + in-app snooze.
- **Test cases** — steps, expected result, environment, result and bug link per issue.
- **Notes** — notebooks › sections › pages in one tree, Markdown shortcuts while typing, `[[` page links with
  backlinks, block handle, outline, pasted screenshots, slash menu, templates, callouts, meeting notes from the
  calendar, full-text search that ignores Turkish letters, issue keys become links, pages in a separate small window,
  daily automatic backup.
- **Calendar** — your Outlook / Teams and Google calendars, read-only, through their private ICS links (stored
  encrypted). Week view, 14-day list, *Join Teams meeting* button.
- **Tasks** — Kanban board for your own work (optionally linked to a Jira issue), projects, checklists, archive.
- **Quick add** (Ctrl+Space) — one line that understands dates, times, `#project`, `@tag`, `!priority`, repeats
  ("every mon", "her pazartesi") and Jira keys, in English and Turkish. Inbox / Today / Upcoming views.
- **Pomodoro and focus summary** — timer on every screen, weekly summary per project, CSV export.
- **Ctrl+K** — search issues, note pages, tasks and screens from anywhere (scopes with Tab); Alt+1…9 switches
  screens, `?` lists the shortcuts.
- **AI agent bridge (optional)** — an MCP server (`python -m preflight.mcp`) lets an agent such as Claude Code or
  OpenCode read and write your notes, packages, tasks and follow-ups. No delete tools, no Jira requests;
  `RADAR_MCP_READONLY=1` makes it read-only.
- **Request counter** — every request sent to Jira is counted (Settings › Jira usage).
- **Appearance** — light / dark / follow Windows, tones, accent colours, density, UI scale.

See [CHANGELOG.md](CHANGELOG.md) for what is new.

## Requirements

- Windows 10 or 11 (the window uses Microsoft Edge WebView2, which ships with Windows).
- [Python 3.10+](https://www.python.org/downloads/) with "Add python.exe to PATH" ticked.
- No administrator rights.

## Install

1. Download or clone this repository.
2. Double-click **`Setup.cmd`**.

Setup installs the app per user into `%LOCALAPPDATA%\Programs\Radar`, creates a virtual environment with the two
Python packages it needs (Flask, pywebview), adds Desktop and Start menu shortcuts (*Radar* and *Radar Notes*) and
registers the app under Windows *Settings › Apps*, from where it can be uninstalled.

To update, get the new files and run `Setup.cmd` again; your data is kept. If the app is open, close and reopen it.

## Connect to Jira

Open **Settings › Jira connection**, choose the connection type, enter the address and token, press **Save**, then
**Test connection**.

| | Jira Server / Data Center | Jira Cloud |
|---|---|---|
| Address | `https://jira.your-company.com` | `https://your-site.atlassian.net` |
| Sign-in | Personal access token | Atlassian account e-mail + API token |
| Where to get the token | Jira › your avatar › **Profile › Personal Access Tokens › Create token** | [id.atlassian.com › Security › API tokens](https://id.atlassian.com/manage-profile/security/api-tokens) › **Create API token** |

Then add what you want to follow:

- **Boards** — paste a board link from your browser's address bar (`…RapidBoard.jspa?rapidView=123` on Server/DC,
  `…/jira/software/projects/KEY/boards/123` on Cloud) or just the board number.
- **JQL** — for issues a board does not show (e.g. `project = APP AND issuetype = Bug`). **Test** shows how many
  issues match.
- Press **Sync from Jira** (bottom left). The first sync takes issues updated in the last 180 days (configurable);
  later syncs only fetch what changed. Shift+click re-reads the whole range.

Issue keys (e.g. `APP-32`) are recognised in task titles, quick add, notes and calendar events for the projects you
follow.

### Notes on Jira Cloud

- Cloud has no total count for JQL searches. Syncing is unaffected; the **Test** button counts matching issues by
  reading ids, and for very large queries it shows a lower bound.
- Cloud applies rate limits; if Jira answers *429*, wait a minute and sync again.
- Mentions in Cloud comments may show as `[~accountid:…]` because Cloud does not expose user names.

## Connect a calendar (optional)

**Calendar › Calendars** › name + ICS link › **Add**.

- Outlook / Teams: Outlook on the web › Settings › Calendar › Shared calendars › **Publish a calendar** ›
  *Can view all details* › copy the **ICS** link.
- Google: calendar settings › Integrate calendar › **Secret address in iCal format**.

The link works like a password: Radar stores it encrypted and never shows it again. Calendars are read only while
the Calendar screen is open (every 15 minutes, or **Refresh**).

## Your data

| What | Where |
|---|---|
| Database (packages, tags, notes, tasks, Jira cache) | `%LOCALAPPDATA%\Radar\preflight.db` |
| Settings | `%LOCALAPPDATA%\Radar\config.json` |
| Note images, daily backups, logs | `%LOCALAPPDATA%\Radar\` |

- The Jira token and calendar links are encrypted with Windows DPAPI (tied to your Windows account) and are never
  shown in the UI again.
- The local web server listens on `127.0.0.1` only and requires a key generated at every start, so other programs
  or users on the same computer cannot read your data. Jira text is shown as plain text with limited formatting; a
  Content Security Policy blocks external scripts and images.
- Uninstalling keeps your data unless you choose to delete it.

## Development

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests -t .
node --check web\assets\app.js
.venv\Scripts\python tools\demo_server.py
```

The demo server runs the UI against a fake Jira with made-up sample data at <http://127.0.0.1:5077> (data in
`.demo-home`; your real data is never touched). The `web/` folder is read live; restart the server after Python
changes.

Project layout:

```
Radar.pyw          entry point (pythonw, no console window)
preflight/         Flask backend (internal package name): read-only Jira client, sync, SQLite store, notes,
                   tasks, calendars, reports, follow-ups, reminders, code check, MCP bridge (mcp.py)
web/               framework-free UI (index.html, assets/*.js, *.css, fonts)
tools/             install / uninstall scripts, demo server, icon generator
tests/             unit tests with a fake Jira
```

## Third-party licenses

- [Flask](https://flask.palletsprojects.com/) — BSD-3-Clause
- [pywebview](https://pywebview.flowrl.com/) — BSD-3-Clause
- [Inter](https://rsms.me/inter/) font — SIL Open Font License 1.1 (`web/assets/fonts/Inter-OFL.txt`)
- [Radix Colors](https://www.radix-ui.com/colors) — MIT (`web/assets/fonts/RadixColors-LICENSE.txt`)

Jira and Atlassian are trademarks of Atlassian; Outlook and Teams are trademarks of Microsoft; Google Calendar is a
trademark of Google. This project is not affiliated with or endorsed by any of them.

## License

[MIT](LICENSE)
