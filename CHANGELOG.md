# Changelog

## 0.69.0 — December 2026

Everything since the previous public release (0.43.0).

### New screens

- **Code** (Plan › Code) — where an issue is in your code, read from local git clones (read-only, nothing is
  pushed or fetched). Commits per branch that name the issue key, the release branch / tag it first appears in,
  and **Compare branches**: per issue, what one branch has that the other does not (e.g. develop vs master), with
  cherry-picked copies recognised, issues that moved only partly in a group of their own, and keyless commits you
  can link to an issue by hand. Quick presets for the branch pairs your repo has. A package tab and the issue panel
  show the same per issue; a short code note per issue goes into the package report.
- **Follow-ups** — what you are waiting for from whom: person, type, status (open / waiting / done / dropped),
  priority, system, linked Jira issues, your own decision note. Grouped by source, filterable, and copyable as a
  ready message to the person. Open follow-ups show on packages and in the issue panel.
- **Reminders** — the bell at the bottom left. One line sets the time ("tomorrow 10:00", "in 20 min",
  "every day 9:30"); right-click a task or issue › *Remind me*. Windows notification plus an in-app Done / Snooze.

### Packages

- **Projects** for packages (shared with Tasks): filter by project, project history, right-click › Project.
- **Tracking list** package type: a plain list with the date each issue was added and "added this week"; no stage or
  checklist.
- **PDF report** through Microsoft Edge (no extra library); the effort document is always included.
- Target release per package with a warning when an issue is not on that release yet.

### Notes

- Markdown shortcuts while typing (`#`, `-`, `1.`, `[]`, `>`, ```` ``` ````, `---` and a space), issue suggestions when you
  type a project key.
- `[[` links to other pages, with *Linked from* at the bottom of the target page.
- Grouped "/" menu with icons (Jira issue, page link, date, time), a block handle (drag, turn into, move, duplicate,
  delete), Copy button on code blocks, an info line under the title, an outline on the right and a start page.
- **Meeting notes** from a calendar event: a note page, a reminder when the meeting ends and action items
  that become tasks.

### Search and navigation

- Ctrl+K with scopes (All / Notes / Issues / Tasks, switch with Tab), a quote from the matching note, titles ranked
  first, whole-word matching for one or two letters and `"exact phrases"`.
- A search button in the top bar on every screen, Alt+1…9 to switch screens, `?` for the shortcut list, collapsible
  menu groups.
- New tones and accent colours, a calmer *Calm* board style, clearer priority marks on board cards.

### AI agent bridge (optional)

- An MCP server (`python -m preflight.mcp`, standard library only) lets an MCP-capable agent such as Claude Code or
  OpenCode read and write your Notes, Packages, Tasks, test cases, follow-ups, local bugs and code notes. There are
  no delete tools and it never talks to Jira; `RADAR_MCP_READONLY=1` hides the write tools. A note page titled
  *AI rules* is sent to the agent at the start of every session. Changes the agent makes appear in an open Radar
  within a few seconds.

### Fixes

- Note tree alignment from the second page of a section on.
- Several layout fixes on the Code screen and in the commit list.
