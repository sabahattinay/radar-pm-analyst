/* Radar web UI: plain JS, no framework. */
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (name) => `<svg><use href="#i-${name}"/></svg>`;
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

// Debounced auto-saves that can be flushed before the drawer re-renders (otherwise typed text is lost).
const pending = new Set();
function autosave(fn, ms) {
  let t, args;
  const run = () => { clearTimeout(t); pending.delete(d); return fn(...args); };
  const d = (...a) => { args = a; clearTimeout(t); pending.add(d); t = setTimeout(run, ms); };
  d.flush = () => (pending.has(d) ? run() : Promise.resolve());
  return d;
}
const flushPending = () => Promise.all([...pending].map((d) => d.flush()));

const API_KEY = (document.querySelector('meta[name="pf-key"]') || {}).content || "";
const withKey = (url) => url + (url.includes("?") ? "&" : "?") + "k=" + encodeURIComponent(API_KEY);

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: { Accept: "application/json" } };
  init.headers["X-PF-Key"] = API_KEY;
  if (init.method !== "GET") init.headers["X-PF"] = "1";
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  let data = {};
  try { data = await res.json(); } catch (e) { /* non-JSON */ }
  if (!res.ok) {
    const err = new Error(data.error || `Request failed (${res.status})`);
    err.status = res.status; err.data = data;
    throw err;
  }
  return data;
}

function toast(text, bad) {
  const el = document.createElement("div");
  el.className = "toast" + (bad ? " bad" : "");
  el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), bad ? 6000 : 3000);
}
const fail = (e) => toast(e.message || String(e), true);
// a toast with one button (Undo, Open ...); it stays a little longer
function toastAction(text, label, fn, ms) {
  const el = document.createElement("div");
  el.className = "toast act";
  el.innerHTML = `<span>${esc(text)}</span><button>${esc(label)}</button>`;
  $("button", el).onclick = () => { el.remove(); fn(); };
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), ms || 7000);
  return el;
}

const store = {
  get(k, d) { try { const v = localStorage.getItem("pf." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("pf." + k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
};

function fmtDate(s) {
  if (!s) return "";
  const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? `${m[3]}.${m[2]}.${m[1]}` : s;
}
function fmtDateTime(s) {
  if (!s) return "";
  const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  return m ? `${m[3]}.${m[2]}.${m[1]} ${m[4]}:${m[5]}` : s;
}
function days(v) {
  if (v === null || v === undefined || v === "") return "";
  const n = Number(v);
  return String(n);
}

// ------------------------------------------------------------------ labels
const EFFORT = { unknown: "Unknown", given: "Given", missing: "Not given", partial: "Partial", na: "No effort needed" };
const RESULT = { todo: "Not run", pass: "Passed", fail: "Failed", blocked: "Blocked" };
const STATUS_CAT = { new: "To do", indeterminate: "In progress", done: "Done" };
// where a package stands on its way to production (set by the analyst; Jira knows nothing about packages)
const PKG_STAGES = [["planning", "Planning", "c-gray"], ["test", "In test", "c-blue"], ["preprod", "Preprod / UAT", "c-purple"],
  ["deploying", "Deployment steps", "c-orange"], ["live", "Live", "c-green"], ["rolled_back", "Rolled back", "c-red"]];
const stageInfo = (s) => PKG_STAGES.find((x) => x[0] === s) || ["", "Stage not set", "c-gray"];
const stageBadge = (p) => { const [, label, c] = stageInfo(p.stage); return `<span class="badge ${c}" title="Package stage (set by you)${p.stage_updated ? " · since " + esc(fmtDate(p.stage_updated)) : ""}">${esc(label)}</span>`; };
const isLocal = (key) => /^LOCAL-\d+$/i.test(String(key || ""));
const projectBadge = (p) => (p.project_name ? `<span class="badge c-${esc(p.project_color || "gray")}" title="Project">${icon("board")}${esc(p.project_name)}</span>` : "");
const projectOptions = () => [["", "No project"], ...(S.projects || []).map((x) => [String(x.id), x.name])];
const NEW_PROJECT = "__new";
// the package forms can open a project on the spot (projects are shared with Tasks: CRM, DEMO, APP …)
async function pickProjectId(v) {
  if (v.project_id !== NEW_PROJECT) return true;
  const n = await formModal({ title: "New project", text: "Projects are shared with Tasks. Use them to filter packages, e.g. CRM, DEMO, APP.",
    fields: [{ name: "name", label: "Project name", placeholder: "CRM" }], ok: "Create" });
  if (!n || !n.name.trim()) return false;
  const r = await api("/api/projects", { method: "POST", body: { name: n.name.trim() } });
  S.projects = r.projects;
  if (window.Tasks) window.Tasks.invalidate();
  v.project_id = String(r.id);
  return true;
}
// release checklist of a package: automatic rows (Jira, tests, dependency report) + hand-ticked rows (security scan, own)
const CHECK_WORD = { open: "Open", done: "Done", na: "Not needed" };
const checkSummary = (c) => (!c ? "" : c.ready ? "Ready" : `${c.open} open`);
const checkColor = (c) => (c && c.ready ? "var(--ok)" : "var(--bad)");
// dependency report of a package (one block per package): "yes" filled, "none" not needed,
// "half" DB script without rollback, "" open
const DEP_PARTS = [["conf", "Config"], ["db", "DB + rollback"], ["impact", "Impact analysis"]];
const DEP_WORD = { yes: "given", none: "none", half: "rollback missing", "": "missing" };
const depsOk = (d) => DEP_PARTS.filter(([k]) => d && (d[k] === "yes" || d[k] === "none")).length;
const depsWhy = (d) => DEP_PARTS.map(([k, l]) => `${l}: ${DEP_WORD[(d && d[k]) || ""]}`).join(" · ");
const depsColor = (d) => (d && d.state === "complete" ? "var(--ok)" : d && d.state === "partial" ? "var(--warn)" : "var(--bad)");
const depsWord = (d) => (d && d.state === "complete" ? "Complete" : d && d.state === "partial" ? "Partial" : "Missing");

function typeClass(t) {
  const s = (t || "").toLowerCase();
  if (/bug|defect|hata/.test(s)) return "t-bug";
  if (/story|hikaye/.test(s)) return "t-story";
  if (/task|görev/.test(s)) return "t-task";
  return "t-other";
}
const jiraUrl = (key) => isLocal(key) ? "" : `${(S.cfg.jira.base_url || "").replace(/\/$/, "")}/browse/${encodeURIComponent(key)}`;
const tagById = (id) => S.tags.find((t) => t.id === id);
const pkgById = (id) => S.packages.find((p) => p.id === id);
const tagBadge = (t) => `<span class="badge c-${esc(t.color)}"><span class="tagdot"></span>${esc(t.name)}</span>`;
const effortBadge = (e) => (e.state === "unknown" && !e.days ? `<span class="ef-none" title="Effort unknown">—</span>`
  : `<span class="badge ef-${esc(e.state)}">${esc(EFFORT[e.state] || e.state)}${e.days ? " · " + days(e.days) + " md" : ""}</span>`);

function testMini(t) {
  const parts = ["pass", "fail", "blocked", "todo"].filter((r) => t[r]).map((r) => `<span class="badge rs-${r}" title="${RESULT[r]}">${t[r]}</span>`);
  return parts.length ? `<span class="mini">${parts.join("")}</span>` : "";
}

// ------------------------------------------------------------------ state
function emptyFilters() { return { q: "", board: "all", cat: "all", ahead: false, m: {} }; }
function loadFilters() {
  const f = store.get("filters2", null);
  if (!f || typeof f !== "object" || typeof f.m !== "object") return emptyFilters();
  return Object.assign(emptyFilters(), f);
}
const S = {
  cfg: { jira: {}, boards: [] }, tags: [], packages: [], sprints: [], issues: [], sync: {},
  envs: ["DEV", "TEST", "PREPROD", "PROD"], colors: [],
  view: store.get("view", "issues"), sel: new Set(), openKey: null, openTask: null, pkgId: null, limit: 300, tasksOpen: 0,
  f: loadFilters(),
  sort: store.get("sort", { col: "updated", dir: -1 }),
  listSort: store.get("listSort", { col: "added", dir: -1 }),  // tracking lists: latest added first
  pkgFilter: "all", pkgProject: store.get("pkgProject", ""),
};

async function loadState() {
  const d = await api("/api/state");
  S.cfg = d.config; S.tags = d.tags; S.packages = d.packages; S.sprints = d.sprints; S.sync = d.sync;
  S.colors = d.colors; S.envs = d.envs; S.localOpts = d.local || {}; S.projects = d.projects || [];
  if (typeof d.changes_new === "number") S.changesNew = d.changes_new;
  if (typeof d.tasks_open === "number") S.tasksOpen = d.tasks_open;
  if (d.followups) S.followups = d.followups;
  if (d.reminders && window.Rem) window.Rem.setCounts(d.reminders);
  $("#appVersion").textContent = "v" + d.version;
  applyLook(lookCfg());
}
async function loadIssues() {
  S.issues = (await api("/api/issues")).issues;
}
async function reloadAll() {
  await Promise.all([loadState(), loadIssues()]);
  render();
}
// After an edit only the touched issues are re-read (a few KB) instead of the whole list (~1 MB).
// Calls within 250 ms are batched; softReload() without keys still reloads everything.
const reloadKeys = new Set();
let reloadFull = false;
const flushReload = debounce(async () => {
  const keys = [...reloadKeys], full = reloadFull;
  reloadKeys.clear(); reloadFull = false;
  try { if (full || !keys.length) await reloadAll(); else await refreshKeys(keys); } catch (e) { fail(e); }
}, 250);
function softReload(keys) {
  if (keys && keys.length) keys.forEach((k) => reloadKeys.add(k)); else reloadFull = true;
  flushReload();
}
async function refreshKeys(keys) {
  if (!keys || !keys.length) return refreshState();
  const [, r] = await Promise.all([loadState(), api("/api/issues?keys=" + encodeURIComponent(keys.join(",")))]);
  const fresh = new Map(r.issues.map((i) => [i.key, i]));
  const known = new Set();
  S.issues = S.issues.map((i) => { known.add(i.key); return fresh.get(i.key) || i; });
  fresh.forEach((i, k) => { if (!known.has(k)) S.issues.push(i); });
  render();
}
async function refreshState() { await loadState(); render(); }

// ------------------------------------------------------------------ navigation
// grouped: Track (Jira + my board), Plan (packages; effort later), Personal (notes); settings apart at the end
const NAV = [
  { id: "issues", title: "Issues", icon: "list", group: "Track", count: () => visibleIssues().length },
  { id: "board", title: "Board", icon: "chart", group: "Track" },
  { id: "tasks", title: "Tasks", icon: "board", group: "Track", count: () => S.tasksOpen },
  { id: "followups", title: "Follow-ups", icon: "flag", group: "Track", count: () => (S.followups && S.followups.active) || "" },
  { id: "changes", title: "Changes", icon: "clock", group: "Track", count: () => S.changesNew || "" },
  { id: "packages", title: "Packages", icon: "package", group: "Plan", count: () => S.packages.filter((p) => p.status === "open" && p.kind !== "list").length },
  { id: "code", title: "Code", icon: "file", group: "Plan" },
  { id: "calendar", title: "Calendar", icon: "calendar", group: "Personal" },
  { id: "notes", title: "Notes", icon: "note", group: "Personal" },
  { id: "settings", title: "Settings", icon: "settings", group: "" },
];

// Track / Plan / Personal fold away with a click on their title (remembered); a folded group still shows the open
// screen. Alt+1…9 opens the n-th screen (see bindKeys), the tooltip says which.
function renderNav() {
  const folded = store.get("navFolded", []);
  $("#nav").innerHTML = NAV.map((n, k) => {
    const c = n.count ? n.count() : "";
    const fold = !!n.group && folded.includes(n.group);
    const head = k === 0 || NAV[k - 1].group !== n.group
      ? (n.group ? `<div class="nav-g ${fold ? "folded" : ""}" data-g="${esc(n.group)}" role="button" title="${fold ? "Show" : "Hide"} the ${esc(n.group)} screens">${icon("chev-down")}<span>${esc(n.group)}</span></div>` : `<div class="nav-g sep"></div>`)
      : "";
    const cls = (S.view === n.id ? "active" : "") + (fold && S.view !== n.id ? " nav-folded" : "");
    return head + `<button data-v="${n.id}" class="${cls}" title="${n.title}${k < 9 ? ` (Alt+${k + 1})` : ""}">${icon(n.icon)}<span>${n.title}</span>${c !== "" ? `<span class="count">${c}</span>` : ""}</button>`;
  }).join("");
  $$("#nav button").forEach((b) => b.onclick = () => go(b.dataset.v));
  $$("#nav .nav-g[data-g]").forEach((h) => h.onclick = () => {
    const g = h.dataset.g, f = store.get("navFolded", []);
    store.set("navFolded", f.includes(g) ? f.filter((x) => x !== g) : f.concat(g));
    renderNav();
  });
}

function go(view) {
  if (S.view === "notes" && view !== "notes" && window.Notes) window.Notes.flush();
  S.view = view;
  store.set("view", view);
  if (view !== "packages") S.pkgId = null;
  closeDrawer();
  render();
  if (view === "issues" && staleIssueKeys.size) { softReload([...staleIssueKeys]); staleIssueKeys.clear(); }
}

function render() {
  applyNav();
  renderNav();
  renderConn();
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + S.view));
  const top = $("#topActions");
  if (S.view === "issues") {
    $("#viewTitle").textContent = "Issues";
    $("#viewSub").textContent = issuesSub();
    top.innerHTML = `<button class="btn" id="tAddKey">${icon("plus")}Add issue by key</button>`;
    $("#tAddKey").onclick = addByKey;
    renderIssues();
  } else if (S.view === "packages") {
    $("#viewTitle").textContent = "Packages";
    $("#viewSub").textContent = "Group issues into your own packages; track effort and test status per package. Right-click a package for quick actions.";
    top.innerHTML = `<button class="btn primary" id="tNewPkg">${icon("plus")}New package</button>`;
    $("#tNewPkg").onclick = () => newPackage([]);
    renderPackages();
  } else if (S.view === "tasks") {
    $("#viewTitle").textContent = "Tasks";
    $("#viewSub").textContent = "Your own work and the Jira issues you put on the board. Moving a card writes nothing to Jira.";
    top.innerHTML = `<button class="btn primary" id="tNewTask">${icon("plus")}New task</button>`;
    loadTasks().then((T) => {
      $("#tNewTask").onclick = () => T.newTask();
      T.show();
    }).catch(fail);
  } else if (S.view === "followups") {
    $("#viewTitle").textContent = "Follow-ups";
    $("#viewSub").textContent = "What you are waiting on from others, linked to Jira issues. Nothing is sent to Jira.";
    top.innerHTML = `<button class="btn" id="tFuCopy" title="Copy the open items as a message (Teams / mail)">${icon("file")}Copy as message</button>`;
    loadFollowups().then((F) => {
      $("#tFuCopy").onclick = () => F.copy();
      F.show();
    }).catch(fail);
  } else if (S.view === "board") {
    $("#viewTitle").textContent = "Board";
    $("#viewSub").textContent = "";
    top.innerHTML = `<button class="btn" id="tBdSync" title="Sync from Jira now; cards move to their new columns">${icon("refresh")}Sync now</button>`;
    $("#tBdSync").onclick = () => startSync(false);
    loadBoard().then((X) => X.show()).catch(fail);
  } else if (S.view === "notes") {
    $("#viewTitle").textContent = "Notes";
    $("#viewSub").textContent = "Notebook › section › page. Saved as you type; DEMO-/APP- keys link to issues.";
    top.innerHTML = `<button class="btn" id="tNoteFind" title="Search (Ctrl+K)">${icon("search")}Go to page<kbd style="margin-left:6px">Ctrl K</kbd></button>
      <button class="btn primary" id="tNewNote">${icon("plus")}New page</button>`;
    loadNotes().then((N) => {
      $("#tNoteFind").onclick = globalSearch;
      $("#tNewNote").onclick = () => N.newPage();
      N.show();
    }).catch(fail);
  } else if (S.view === "changes") {
    $("#viewTitle").textContent = "Changes";
    $("#viewSub").textContent = "What changed in Jira since the last syncs: status, assignee, sub-tasks, new issues.";
    top.innerHTML = `<button class="btn" id="tChgSync" title="Sync from Jira now; new changes show up here">${icon("refresh")}Sync now</button>`;
    $("#tChgSync").onclick = () => startSync(false);
    loadChanges().then((X) => X.show()).catch(fail);
  } else if (S.view === "code") {
    $("#viewTitle").textContent = "Code";
    $("#viewSub").textContent = "Compare branches per Jira issue: what develop holds that master or a release does not, commits without a key, one-line summaries. Reads your local git clones; writes nothing.";
    top.innerHTML = `<button class="btn" id="tCodeSet" title="Repositories and branches">${icon("settings")}Repositories</button>`;
    $("#tCodeSet").onclick = () => { go("settings"); setTimeout(() => { const el = $("#sCodePanel"); if (el) el.scrollIntoView({ block: "start" }); }, 50); };
    // code.js comes after app.js: when Radar opens on this screen, wait for it
    if (window.Code) window.Code.screen($("#view-code"));
    else window.addEventListener("load", () => { if (S.view === "code") window.Code.screen($("#view-code")); }, { once: true });
  } else if (S.view === "calendar") {
    $("#viewTitle").textContent = "Calendar";
    $("#viewSub").textContent = "Read-only calendars";
    top.innerHTML = `<button class="btn" id="tCalRefresh" title="Fetch the calendars now">${icon("refresh")}Refresh</button>
      <button class="btn" id="tCalManage">${icon("calendar")}Calendars</button>`;
    loadCalendar().then((K) => {
      $("#tCalRefresh").onclick = () => K.refresh();
      $("#tCalManage").onclick = () => K.manage();
      K.show();
    }).catch(fail);
  } else {
    $("#viewTitle").textContent = "Settings";
    $("#viewSub").textContent = "Jira connection, followed boards and tags.";
    top.innerHTML = "";
    renderSettings();
  }
}

// Heavy screens are separate scripts, fetched the first time they are opened (no cost until then).
const screenLoading = {};
function loadScreen(name, global, label) {
  if (window[global]) return Promise.resolve(window[global]);
  if (!screenLoading[name]) {
    screenLoading[name] = new Promise((resolve, reject) => {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = `/assets/${name}.css`;
      document.head.appendChild(css);
      const js = document.createElement("script");
      js.src = `/assets/${name}.js`;
      js.onload = () => resolve(window[global]);
      js.onerror = () => { screenLoading[name] = null; reject(new Error(`Could not load the ${label} screen`)); };
      document.body.appendChild(js);
    });
  }
  return screenLoading[name];
}
const loadNotes = () => loadScreen("notes", "Notes", "Notes");
const loadTasks = () => loadScreen("tasks", "Tasks", "Tasks");
const loadCalendar = () => loadScreen("calendar", "Cal", "Calendar");
const loadChanges = () => loadScreen("changes", "Changes", "Changes");
const loadBoard = () => loadScreen("board", "Board", "Board");
const loadFollowups = () => loadScreen("followups", "Followups", "Follow-ups");
const loadQuickAdd = () => loadScreen("quickadd", "QuickAdd", "Quick add");
// Quick add (Ctrl+Space from any screen): on the Issues screen it starts with the open / selected issue's key
function quickAdd() {
  let text = "";
  if (S.view === "issues") {
    const key = S.openKey || (S.sel.size === 1 ? [...S.sel][0] : null);
    if (key) text = key + " ";
  }
  loadQuickAdd().then((Q) => Q.open({ text })).catch(fail);
}
window.pfGo = (view) => go(view);  // used by the "Radar Notes" shortcut when the app is already open

function issuesSub() {
  const b = S.cfg.boards.map((x) => x.name).join(", ");
  return b ? `Followed boards: ${b}` : "No board added yet.";
}

// ------------------------------------------------------------------ connection box / sync
function renderConn() {
  const j = S.cfg.jira || {};
  const sy = S.sync || {};
  const nj = (S.cfg.jql_sources || []).length;
  const hasSource = S.cfg.boards.length || nj;
  let dot = "ok", text = `${S.cfg.boards.length} board${S.cfg.boards.length === 1 ? "" : "s"}${nj ? ` + ${nj} JQL` : ""} followed`;
  if (!j.token_set) { dot = "bad"; text = "No Jira token entered"; }
  else if (!hasSource) { dot = "wait"; text = "No board added"; }
  if (sy.running) dot = "wait";
  const last = [...S.cfg.boards, ...(S.cfg.jql_sources || [])].map((b) => b.last_sync).filter(Boolean).sort().pop();
  const lr = sy.last_run;
  let line = sy.running ? esc(sy.message) : sy.error ? `<span style="color:var(--bad)">${esc(sy.error)}</span>` : last ? `Last sync: ${fmtDateTime(last)}` : "Not synced yet";
  if (!sy.running && lr && lr.calls) line += `<br><span title="Requests and data sent to Jira in this sync">${lr.calls} requests · ${humanSize(lr.bytes)} · ${lr.seconds} s</span>`;
  $("#connBox").innerHTML = `
    <div class="conn-row"><span class="dot ${dot}"></span><b>Jira</b><span class="muted" style="margin-left:auto">${esc(text)}</span></div>
    <div class="small muted">${line}</div>
    <button class="btn small-btn" id="syncBtn" ${sy.running || !j.token_set || !hasSource ? "disabled" : ""}>${icon("refresh")}${sy.running ? "Syncing…" : "Sync from Jira"}</button>`;
  $("#syncBtn").onclick = (ev) => startSync(ev.shiftKey);
  $("#syncBtn").title = "Fetches changed issues. Shift+click: re-reads the selected day range from scratch.";
}

let syncTimer = null;
async function startSync(full) {
  try {
    S.sync = (await api("/api/sync", { method: "POST", body: { full: !!full } })).sync;
    renderConn();
    pollSync();
  } catch (e) { fail(e); }
}
function pollSync() {
  clearTimeout(syncTimer);
  syncTimer = setTimeout(async () => {
    try {
      S.sync = (await api("/api/sync")).sync;
      if (S.sync.running) { renderConn(); pollSync(); return; }
      if (S.sync.error) toast(S.sync.error, true); else toast(S.sync.message || "Sync complete");
      await reloadAll();
    } catch (e) { fail(e); }
  }, 900);
}

// ------------------------------------------------------------------ issues view
function activeSprintNames() {
  return new Set(S.sprints.filter((s) => s.state === "active").map((s) => s.name));
}

// "JANE DOE (Operations Group ...)" / "JOHN SMITH - Mobile Team ..." -> name only
const _short = new Map();
function shortName(n) {
  if (!n) return "";
  let v = _short.get(n);
  if (v === undefined) { v = n.split(" (")[0].split(" - ")[0].trim() || n; _short.set(n, v); }
  return v;
}

const onBoard = (i) => (i.sources || []).some((s) => s.startsWith("board:"));

// Workflow order of common Jira statuses. "Analysis" and "Ready for QA Deployment" are in the same Jira
// category (In Progress), so categories cannot tell that a story is behind its development sub-task.
const STAGES = [
  [0, ["backlog", "open", "to do", "reopened"]],
  [1, ["analysis"]],
  [2, ["ready for development"]],
  [3, ["development", "in progress", "code review", "in review"]],
  [4, ["ready for qa deployment"]],
  [5, ["ready to test", "ready for test", "test", "in test"]],
  [6, ["ready for uat", "uat"]],
  [7, ["ready for deployment", "ready for release"]],
  [8, ["done", "closed", "monitoring"]],
];
const STAGE = new Map(STAGES.flatMap(([n, names]) => names.map((x) => [x, n])));
const stageOf = (status) => { const n = STAGE.get(String(status || "").trim().toLowerCase()); return n === undefined ? null : n; };
const SUB_ABBR = { "development task": "Dev", "test task": "Test", "uat task": "UAT", "analysis task": "Analysis", "security task": "Security", "sub-task": "Sub" };
const subAbbr = (t) => SUB_ABBR[String(t || "").toLowerCase()] || t;

// The item has not passed development yet (To Do / Analysis / Ready For Development / Development) while
// one of its Development Tasks already reached QA deployment, test, UAT or done.
const STATUS_ORDER = ["backlog", "open", "to do", "reopened", "on hold", "analysis", "ready for development",
  "development", "in progress", "code review", "in review", "ready for qa deployment", "ready to test", "ready for test",
  "test", "in test", "ready for uat", "uat", "ready for deployment", "ready for release", "monitoring", "done", "closed",
  "rejected", "cancelled"];
const STATUS_RANK = new Map(STATUS_ORDER.map((x, n) => [x, n]));
const CAT_RANK = { new: 4.5, indeterminate: 15.5, done: 22.5 };  // unknown statuses sit inside their Jira group
function statusRank(status, cat) {
  const r = STATUS_RANK.get(String(status || "").trim().toLowerCase());
  return r !== undefined ? r : (CAT_RANK[cat] !== undefined ? CAT_RANK[cat] : 99);
}

// creation-date buckets for the "Created" filter (cumulative: a 2-day-old item is in 3, 7 and 30 days)
const CREATED_BUCKETS = [["d1", "Today", 1], ["d3", "Last 3 days", 3], ["d7", "Last 7 days", 7], ["d30", "Last 30 days", 30]];
const _created = new WeakMap();
function createdBuckets(i) {
  let b = _created.get(i);
  if (!b) { b = _createdBuckets(i); _created.set(i, b); }
  return b;
}
function _createdBuckets(i) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(i.created || "");
  if (!m) return [NONE];
  const created = new Date(+m[1], +m[2] - 1, +m[3]);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const age = Math.round((today - created) / 86400000);
  const out = CREATED_BUCKETS.filter(([, , d]) => age < d).map(([id]) => id);
  return out.length ? out : ["old"];
}

const _eff = new WeakMap();
function effStatus(i) {
  let e = _eff.get(i);
  if (!e) { e = _effStatus(i); _eff.set(i, e); }
  return e;
}
function _effStatus(i) {
  const ah = aheadInfo(i);
  // the item itself is not finished in Jira, so it never counts as "Done" here
  return ah ? { status: ah.child.status, cat: "indeterminate", ahead: ah } : { status: i.status, cat: i.status_cat, ahead: null };
}
// in-progress statuses: test / UAT steps and review / deploy steps get their own colour (everything else stays blue)
const stageCls = (status, cat) => (cat === "done" || cat === "new" ? "" : /test|uat/i.test(status || "") ? " st-test" : /review|deploy/i.test(status || "") ? " st-review" : "");
function statusCell(i) {
  const e = effStatus(i);
  if (!e.status) return "";
  if (!e.ahead) return `<span class="badge st-${esc(e.cat)}${stageCls(e.status, e.cat)}" title="${esc(e.status)}">${esc(e.status)}</span>`;
  const why = `Real status via ${e.ahead.child.key} (${e.ahead.child.type}): ${e.status}. The issue's Jira status: ${i.status}`;
  return `<span class="badge st-${esc(e.ahead.child.status_cat === "done" ? "done" : "indeterminate")}${stageCls(e.status, e.ahead.child.status_cat === "done" ? "done" : "indeterminate")}" title="${esc(why)}">${esc(subAbbr(e.ahead.child.type))}: ${esc(e.status)}</span><div class="jira-was" title="${esc(why)}">Jira: ${esc(i.status)}</div>`;
}

const _ahead = new WeakMap();
function aheadInfo(i) {
  if (_ahead.has(i)) return _ahead.get(i);
  const r = _aheadInfo(i);
  _ahead.set(i, r);
  return r;
}
function _aheadInfo(i) {
  const subs = i.subtasks || [];
  if (!subs.length) return null;
  const ps = stageOf(i.status);
  if (ps === null || ps > 3) return null;
  let best = null;
  for (const c of subs) {
    if (!/development/i.test(c.type || "")) continue;
    const cs = stageOf(c.status);
    if (cs !== null && cs >= 4 && (!best || cs > best.stage)) best = { child: c, stage: cs };
  }
  // development finished: if testing / UAT is under way, that is the real state of the item
  if (best && best.stage === 8) {
    let testing = null;
    for (const c of subs) {
      if (!/test|uat/i.test(c.type || "")) continue;
      const cs = stageOf(c.status);
      if (cs !== null && cs >= 5 && cs < 8 && (!testing || cs > testing.stage)) testing = { child: c, stage: cs };
    }
    if (testing) return testing;
  }
  return best;
}
const hiddenTypes = () => new Set(S.cfg.hidden_types || []);
// hidden one by one (right-click > Hide from Radar) or by a rule (Settings > Hidden issues); syncs skip them too
const hiddenKeys = () => new Set((S.cfg.hidden_keys || []).map((h) => h.key));
const HIDE_FIELD = { status: "Status", resolution: "Resolution", label: "Jira label" };
function ruleHit(i, rules) {
  const low = (v) => String(v || "").trim().toLowerCase();
  return rules.some((r) => {
    const v = low(r.value);
    if (r.field === "status") return low(i.status) === v;
    if (r.field === "resolution") return low(i.resolution) === v;
    if (r.field === "label") return (i.jira_labels || []).some((x) => low(x) === v);
    return false;
  });
}
let _vis = null, _visI = null, _visC = null;
const visibleIssues = () => {
  if (_vis && _visI === S.issues && _visC === S.cfg) return _vis;
  const h = hiddenTypes(), hk = hiddenKeys(), rules = S.cfg.hide_rules || [];
  _visI = S.issues; _visC = S.cfg;
  _vis = S.issues.filter((i) => !h.has(i.type) && !hk.has(i.key) && !(rules.length && ruleHit(i, rules)));
  return _vis;
};

// description search runs on the server (descriptions are not sent with the list)
let descSeq = 0;
async function searchDescriptions() {
  const q = S.f.q.trim();
  const seq = ++descSeq;
  if (q.length < 3) { S.descHits = new Set(); return; }
  try {
    const r = await api("/api/search?q=" + encodeURIComponent(q));
    if (seq === descSeq) { S.descHits = new Set(r.keys); renderIssues(); }
  } catch (e) { /* list still works without it */ }
}

// Multi-select filters (Jira style): within one filter values are OR'ed, filters are AND'ed.
const NONE = "__none__";  // value for "empty" (no sprint, no label, unassigned...)
const DIMS = [
  { id: "type", label: "Type", values: (i) => [i.type || NONE], none: "(No type)" },
  { id: "status", label: "Status", values: (i) => [effStatus(i).status || NONE], none: "(No status)" },
  { id: "assignee", label: "Assignee", values: (i) => [i.assignee || NONE], none: "(Unassigned)", name: shortName },
  { id: "sprint", label: "Sprint", values: (i) => (i.sprints && i.sprints.length ? i.sprints : [NONE]), none: "(No sprint)", special: true },
  { id: "resolution", label: "Resolution", values: (i) => [i.resolution || NONE], none: "Unresolved" },
  { id: "jlabel", label: "Jira label", values: (i) => (i.jira_labels && i.jira_labels.length ? i.jira_labels : [NONE]), none: "(No label)" },
  { id: "tag", label: "Tag", values: (i) => (i.tags.length ? i.tags.map((t) => "t" + t) : [NONE]), none: "(No tag)",
    name: (v) => { const t = tagById(+v.slice(1)); return t ? t.name : v; } },
  { id: "pkg", label: "Package", values: (i) => (i.packages.length ? i.packages.map((x) => "p" + x) : [NONE]), none: "(In no package)",
    name: (v) => { const p = pkgById(+v.slice(1)); return p ? p.name + (p.status === "closed" ? " (closed)" : "") : v; } },
  { id: "effort", label: "Effort", values: (i) => [i.effort.state], name: (v) => EFFORT[v] || v },
  { id: "task", label: "Task", values: (i) => [i.task ? i.task.state : NONE], none: "(Not on board)",
    name: (v) => TASK_STATE[v] || v },
  { id: "created", label: "Created", values: createdBuckets, none: "(No date)",
    name: (v) => (CREATED_BUCKETS.find((b) => b[0] === v) || [, v === "old" ? "Older than 30 days" : v])[1] },
  { id: "fixv", label: "Fix version", values: (i) => (i.fix_versions && i.fix_versions.length ? i.fix_versions : [NONE]), none: "(No fix version)", more: true },
  { id: "priority", label: "Priority", values: (i) => [i.priority || NONE], none: "(No priority)", more: true },
  { id: "reporter", label: "Reporter", values: (i) => [i.reporter || NONE], none: "(Unknown)", more: true, name: shortName },
];
const dimById = (id) => DIMS.find((d) => d.id === id);
const TASK_STATE = { open: "On board", done: "On board · done", archived: "Task archived" };
const valueName = (d, v) => (v === NONE ? d.none : v === "__active" ? "★ Active sprint" : d.name ? d.name(v) : v);

function matchDim(i, d, sel, active) {
  if (!sel || !sel.length) return true;
  const vals = d.values(i);
  return sel.some((v) => (v === "__active" ? (i.sprints || []).some((n) => active.has(n)) : vals.includes(v)));
}

// skip: a dim left out (used for the counts inside that dim's own dropdown)
function filtered(skip) {
  const f = S.f;
  const q = f.q.trim().toLocaleLowerCase("tr");
  const active = activeSprintNames();
  const descHits = S.descHits || new Set();
  const words = q ? q.split(/\s+/) : [];
  return visibleIssues().filter((i) => {
    if (f.board === "__off") { if (onBoard(i)) return false; }
    else if (f.board !== "all" && String(i.board_id) !== f.board) return false;
    if (f.cat !== "all" && effStatus(i).cat !== f.cat) return false;
    if (f.ahead && !aheadInfo(i)) return false;
    for (const d of DIMS) {
      if (d.id !== skip && !matchDim(i, d, f.m[d.id], active)) return false;
    }
    if (q) {
      const hay = searchText(i);
      if (!words.every((w) => hay.includes(w)) && !descHits.has(i.key)) return false;
    }
    return true;
  });
}
const _hay = new WeakMap();
function searchText(i) {
  let h = _hay.get(i);
  if (h === undefined) { h = `${i.key} ${i.summary || ""} ${i.assignee || ""} ${i.status || ""}`.toLocaleLowerCase("tr"); _hay.set(i, h); }
  return h;
}

function keyNum(k) { const m = /^(.*)-(\d+)$/.exec(k || ""); return m ? [m[1], +m[2]] : [k, 0]; }
function sortIssues(list, sort = S.sort, added = null) {
  const { col, dir } = sort;
  const val = (i) => {
    if (col === "added") return (added && added[i.key]) || "";  // tracking lists: the day the issue was added
    if (col === "key") return keyNum(i.key);
    if (col === "effort") return i.effort.state;
    if (col === "status") { const e = effStatus(i); return [statusRank(e.status, e.cat), (e.status || "").toLocaleLowerCase("tr")]; }
    if (col === "updated" || col === "created") return i[col] || "";  // ISO dates: no lowercasing needed
    return (i[col] || "").toString().toLocaleLowerCase("tr");
  };
  // each issue's sort key is worked out once, not twice per comparison (perf review 0.45: 11 ms -> 1.6 ms)
  const dec = list.map((i) => [val(i), i]);
  dec.sort((A, B) => {
    const x = A[0], y = B[0];
    if (Array.isArray(x)) return (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0) * dir;
    return (x < y ? -1 : x > y ? 1 : 0) * dir;
  });
  return dec.map((d) => d[1]);
}

function saveFilters() { store.set("filters2", S.f); }
const filtersDirty = () => S.f.q || S.f.cat !== "all" || S.f.ahead || Object.values(S.f.m).some((v) => v && v.length);
const shownMore = new Set(store.get("moreFilters", []));
// the filter buttons row is folded away by default: only filters in use stay visible (one toolbar line)
let facetsOpen = !!store.get("facetsOpen", false);

function renderFilters() {
  const f = S.f;
  // board chips
  const offCount = visibleIssues().filter((i) => !i.missing && !onBoard(i)).length;
  const boards = [{ id: "all", name: "All" }, ...S.cfg.boards.map((b) => ({ id: String(b.id), name: b.name })),
    ...(offCount ? [{ id: "__off", name: "Off board", n: offCount, title: "Issues that came only via JQL or by key and are on no followed board" }] : [])];
  if (f.board === "__off" && !offCount) f.board = "all";
  $("#fBoard").innerHTML = boards.map((b) => `<button data-v="${esc(b.id)}" class="${f.board === b.id ? "active" : ""}" title="${esc(b.title || "")}">${esc(b.name)}${b.n ? `<span class="n">${b.n}</span>` : ""}</button>`).join("");
  $("#fBoard").classList.toggle("hidden", boards.length < 3);
  $$("#fBoard button").forEach((b) => b.onclick = () => { f.board = b.dataset.v; saveFilters(); renderIssues(); });

  // status category chips with counts
  const base = visibleIssues();
  const cnt = (c) => base.filter((i) => effStatus(i).cat === c).length;
  $("#fStatus").innerHTML = [["all", "All"], ["new", "To do"], ["indeterminate", "In progress"], ["done", "Done"]]
    .map(([v, l]) => `<button data-v="${v}" class="${f.cat === v ? "active" : ""}">${l}${v !== "all" ? `<span class="n">${cnt(v)}</span>` : ""}</button>`).join("");
  $$("#fStatus button").forEach((b) => b.onclick = () => { f.cat = b.dataset.v; saveFilters(); renderIssues(); });
  const aheadN = base.filter((i) => aheadInfo(i)).length;
  $("#fAhead").innerHTML = `<button class="${f.ahead ? "active" : ""}" title="Issues whose Jira status lags behind: the issue shows To Do / Analysis / Ready For Development / Development, but its Development Task is in QA deployment, test, UAT or done. For these issues the status column shows the Development Task's status.">Jira status behind<span class="n">${aheadN}</span></button>`;
  $("#fAhead").classList.toggle("hidden", !aheadN && !f.ahead);
  $("#fAhead button").onclick = () => { f.ahead = !f.ahead; saveFilters(); renderIssues(); };

  // multi-select filter buttons: all of them when the row is open, otherwise only the ones in use
  const used = DIMS.filter((d) => (f.m[d.id] || []).length);
  const visible = facetsOpen ? DIMS.filter((d) => !d.more || shownMore.has(d.id) || (f.m[d.id] || []).length) : used;
  $("#fToggle").innerHTML = `${icon("filter")}Filters${used.length ? `<span class="n">${used.length}</span>` : ""}`;
  $("#fToggle").classList.toggle("on", facetsOpen);
  $(".toolbar-facets").classList.toggle("hidden", !facetsOpen && !used.length && !filtersDirty());
  $("#fDims").innerHTML = visible.map((d) => {
    const sel = f.m[d.id] || [];
    const text = sel.length ? valueName(d, sel[0]) + (sel.length > 1 ? ` +${sel.length - 1}` : "") : "All";
    return `<button class="fbtn ${sel.length ? "on" : ""}" data-d="${d.id}">${esc(d.label)}: <b>${esc(text)}</b>${icon("chev-down")}</button>`;
  }).join("") + (facetsOpen && DIMS.some((d) => d.more && !visible.includes(d)) ? `<button class="fbtn ghost" id="fMore">More${icon("chev-down")}</button>` : "");
  $$("#fDims .fbtn[data-d]").forEach((b) => b.onclick = (ev) => { ev.stopPropagation(); openDimPop(b, b.dataset.d); });
  if ($("#fMore")) $("#fMore").onclick = (ev) => showMenu(ev.currentTarget, DIMS.filter((d) => d.more && !visible.includes(d)).map((d) => ({
    label: d.label, onClick: () => { shownMore.add(d.id); store.set("moreFilters", [...shownMore]); renderIssues(); openDimPop($(`#fDims .fbtn[data-d="${d.id}"]`), d.id); },
  })));
  $("#fClear").classList.toggle("hidden", !filtersDirty());
}

function sprintOrder() {
  const order = { active: 0, future: 1, closed: 2 };
  const rank = new Map();
  S.sprints.slice().sort((a, b) => (order[a.state] - order[b.state]) || String(b.start || "").localeCompare(String(a.start || "")))
    .forEach((s, n) => { if (!rank.has(s.name)) rank.set(s.name, n); });
  return rank;
}

// dropdown with search, checkboxes and counts (counts respect every other filter)
let popDim = null, popOrder = null;
function openDimPop(anchor, dimId) {
  const pop = $("#fpop");
  if (popDim === dimId && !pop.classList.contains("hidden")) { closePop(); return; }
  popDim = dimId;
  popOrder = null;
  pop.dataset.q = "";
  pop.classList.remove("hidden");
  const r = anchor.getBoundingClientRect();
  place(pop, Math.min(r.left, window.innerWidth - 330 * uiZoom()), r.bottom + 6);
  paintPop(true);
}
function paintPop(focus) {
  const pop = $("#fpop");
  const d = dimById(popDim);
  if (!d) return;
  const sel = new Set(S.f.m[d.id] || []);
  const counts = new Map();
  const base = filtered(d.id);
  for (const i of base) for (const v of new Set(d.values(i))) counts.set(v, (counts.get(v) || 0) + 1);
  // values that exist anywhere stay listed (with 0) so a selection can always be undone
  for (const i of visibleIssues()) for (const v of d.values(i)) if (!counts.has(v)) counts.set(v, 0);
  sel.forEach((v) => { if (!counts.has(v)) counts.set(v, 0); });
  let values = [...counts.keys()].filter((v) => v !== "__active");
  if (d.id === "sprint") {
    const rank = sprintOrder();
    values.sort((a, b) => (a === NONE) - (b === NONE) || (rank.has(a) ? rank.get(a) : 1e6) - (rank.has(b) ? rank.get(b) : 1e6) || a.localeCompare(b, "tr"));
    if (activeSprintNames().size) values.unshift("__active");
  } else if (d.id === "status") {
    const cats = new Map(visibleIssues().map((i) => { const e = effStatus(i); return [e.status, e.cat]; }));
    values.sort((a, b) => statusRank(a, cats.get(a)) - statusRank(b, cats.get(b)) || a.localeCompare(b, "tr"));
  } else if (d.id === "created") {
    const order = ["d1", "d3", "d7", "d30", "old", NONE];
    values.sort((a, b) => order.indexOf(a) - order.indexOf(b));
  } else if (d.id === "effort") {
    values.sort((a, b) => Object.keys(EFFORT).indexOf(a) - Object.keys(EFFORT).indexOf(b));
  } else {
    values.sort((a, b) => (counts.get(b) - counts.get(a)) || valueName(d, a).localeCompare(valueName(d, b), "tr"));
  }
  // selected values float to the top once, when the dropdown opens; ticking boxes afterwards must not
  // move rows under the mouse
  if (!popOrder) popOrder = values.slice().sort((a, b) => sel.has(b) - sel.has(a));
  const rank = new Map(popOrder.map((v, n) => [v, n]));
  values.sort((a, b) => (rank.has(a) ? rank.get(a) : 1e6) - (rank.has(b) ? rank.get(b) : 1e6));
  const q = (pop.dataset.q || "").toLocaleLowerCase("tr");
  const shown = values.filter((v) => !q || valueName(d, v).toLocaleLowerCase("tr").includes(q));
  const act = d.id === "sprint" ? activeSprintNames() : null;
  const activeN = act ? base.filter((i) => (i.sprints || []).some((n) => act.has(n))).length : 0;
  pop.innerHTML = `<div class="fpop-h"><div class="input-icon grow">${icon("search")}<input id="fpopQ" placeholder="Search ${esc(d.label)}…" value="${esc(pop.dataset.q || "")}" autocomplete="off"></div></div>
    <div class="fpop-list">${shown.slice(0, 400).map((v) => `<label class="fpop-row ${v === "__active" ? "special" : ""}"><input type="checkbox" data-v="${esc(v)}" ${sel.has(v) ? "checked" : ""}>
      <span class="grow">${esc(valueName(d, v))}</span><span class="muted small">${v === "__active" ? activeN : counts.get(v)}</span></label>`).join("") || `<div class="muted small" style="padding:8px">No matching value.</div>`}</div>
    <div class="fpop-f"><span class="muted small">${sel.size ? sel.size + " selected" : "None selected = all"}</span><span class="grow"></span>
      <button class="btn small-btn ghost" id="fpopClear" ${sel.size ? "" : "disabled"}>Clear</button><button class="btn small-btn" id="fpopClose">Close</button></div>`;
  const inp = $("#fpopQ");
  inp.oninput = () => { pop.dataset.q = inp.value; const pos = inp.selectionStart; paintPop(); const n = $("#fpopQ"); n.focus(); n.setSelectionRange(pos, pos); };
  inp.onkeydown = (ev) => { if (ev.key === "Escape") closePop(); };
  if (focus) setTimeout(() => inp.focus(), 20);
  $$(".fpop-row input", pop).forEach((cb) => cb.onchange = () => {
    const cur = new Set(S.f.m[d.id] || []);
    cb.checked ? cur.add(cb.dataset.v) : cur.delete(cb.dataset.v);
    S.f.m[d.id] = [...cur];
    S.limit = 300;
    saveFilters();
    renderIssues();
    paintPop();
  });
  $("#fpopClear").onclick = () => { S.f.m[d.id] = []; saveFilters(); renderIssues(); paintPop(); };
  $("#fpopClose").onclick = closePop;
}
function closePop() { popDim = null; $("#fpop").classList.add("hidden"); }
document.addEventListener("mousedown", (ev) => {
  const pop = $("#fpop");
  if (pop && !pop.classList.contains("hidden") && !pop.contains(ev.target) && !ev.target.closest(".fbtn")) closePop();
});

// saved views (stored in config.json, like Jira's "Save as")
function viewsMenu(anchor) {
  const views = S.cfg.views || [];
  const pop = $("#fpop");
  popDim = "__views";
  pop.classList.remove("hidden");
  const r = anchor.getBoundingClientRect();
  place(pop, Math.min(r.left, window.innerWidth - 330 * uiZoom()), r.bottom + 6);
  pop.innerHTML = `<div class="fpop-list">${views.length ? views.map((v, n) => `<div class="fpop-row view-row" data-n="${n}"><span class="grow vname">${esc(v.name)}</span>
      <button class="icon-btn vdel" title="Delete">${icon("trash")}</button></div>`).join("") : `<div class="muted small" style="padding:8px">No saved views. Set your filters and save them.</div>`}</div>
    <div class="fpop-f"><button class="btn small-btn primary" id="vSave" ${filtersDirty() || S.f.board !== "all" ? "" : "disabled"}>${icon("plus")}Save these filters</button><span class="grow"></span><button class="btn small-btn" id="fpopClose">Close</button></div>`;
  $$(".view-row", pop).forEach((row) => {
    const v = views[+row.dataset.n];
    $(".vname", row).onclick = () => { S.f = Object.assign(emptyFilters(), JSON.parse(JSON.stringify(v.filter))); $("#fSearch").value = S.f.q; saveFilters(); closePop(); renderIssues(); searchDescriptions(); toast(`View "${v.name}" applied`); };
    $(".vdel", row).onclick = async () => {
      try { S.cfg = (await api("/api/settings", { method: "POST", body: { views: views.filter((x) => x !== v) } })).config; viewsMenu(anchor); } catch (e) { fail(e); }
    };
  });
  $("#vSave").onclick = async () => {
    closePop();
    const val = await formModal({ title: "Save view", text: "Board, status, filters and search text are saved.", fields: [{ name: "name", label: "Name", placeholder: "e.g. Sprint 8 open bugs" }], ok: "Save" });
    if (!val || !val.name.trim()) return;
    const next = (S.cfg.views || []).filter((x) => x.name !== val.name.trim()).concat([{ name: val.name.trim(), filter: S.f }]);
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { views: next } })).config; toast("View saved"); } catch (e) { fail(e); }
  };
  $("#fpopClose").onclick = closePop;
}

function bindFilterInputs() {
  $("#fSearch").value = S.f.q;
  const descSoon = debounce(searchDescriptions, 300);
  $("#fSearch").oninput = debounce(() => { S.f.q = $("#fSearch").value; S.limit = 300; saveFilters(); renderIssues(); descSoon(); }, 150);
  $("#fClear").onclick = () => {
    const board = S.f.board;
    S.f = Object.assign(emptyFilters(), { board });
    $("#fSearch").value = "";
    S.descHits = new Set();
    saveFilters(); closePop(); renderIssues();
  };
  $("#fNewBugs").onclick = () => {
    const bugTypes = [...new Set(S.issues.map((i) => i.type).filter((t) => /bug|defect|hata/i.test(t || "")))];
    S.f = Object.assign(emptyFilters(), { board: S.f.board, m: { type: bugTypes, created: ["d7"] } });
    S.sort = { col: "created", dir: -1 };
    store.set("sort", S.sort);
    $("#fSearch").value = "";
    S.descHits = new Set();
    saveFilters(); closePop(); renderIssues();
    toast("Bugs opened in the last 7 days, newest first. You can change the period in the Created filter.");
  };
  $("#fToggle").onclick = () => { facetsOpen = !facetsOpen; store.set("facetsOpen", facetsOpen); closePop(); renderIssues(); };
  $("#fViews").onclick = (ev) => { ev.stopPropagation(); popDim === "__views" ? closePop() : viewsMenu(ev.currentTarget); };
}

const COLS = [
  { id: "key", label: "Key" }, { id: "summary", label: "Summary" }, { id: "type", label: "Type" },
  { id: "status", label: "Jira status" }, { id: "assignee", label: "Assignee" }, { id: "sprint", label: "Sprint" },
  { id: "effort", label: "Effort" }, { id: null, label: "Test · Note" }, { id: "created", label: "Created" }, { id: "updated", label: "Updated" },
];

function issueRow(i, opts = {}) {
  const tags = i.tags.map(tagById).filter(Boolean).map(tagBadge).join("");
  const pk = opts.hidePackages ? "" : i.packages.map(pkgById).filter(Boolean).map((p) => `<span class="badge c-gray">${icon(p.kind === "list" ? "list" : "package")}${esc(p.name)}</span>`).join("");
  const tk = i.task && i.task.state !== "archived" ? taskMark(i.task) : "";
  // sub-tasks are not listed in the row (the user wanted a clean list); they are in the detail panel
  const own = isLocal(i.key) ? `<span class="badge c-gray" title="Your own item; it is not in Jira">Not in Jira</span>` : "";
  const sub = tags || pk || tk || own ? `<div class="sub">${own}${tk}${tags}${pk}</div>` : "";
  const notes = i.notes ? `<span class="badge c-gray" title="${i.notes} note${i.notes === 1 ? "" : "s"}">${icon("note")}${i.notes}</span>` : "";
  return `<tr data-k="${esc(i.key)}" class="${S.sel.has(i.key) && !opts.noSelect ? "sel" : ""} ${S.openKey === i.key ? "open" : ""}">
    ${opts.noSelect ? "" : `<td class="cb"><input type="checkbox" ${S.sel.has(i.key) ? "checked" : ""}></td>`}
    <td class="k">${esc(i.key)}</td>
    <td class="sum"><div class="t">${esc(i.summary)}</div>${sub}</td>
    <td>${i.type ? `<span class="typeic ${typeClass(i.type)}">${esc(i.type)}</span>` : ""}</td>
    <td>${statusCell(i)}</td>
    <td class="nowrap" title="${esc(i.assignee || "")}">${esc(shortName(i.assignee))}</td>
    <td class="nowrap small">${esc(i.sprint || "")}</td>
    <td>${effortBadge(i.effort)}</td>
    <td class="nowrap">${testMini(i.tests)} ${notes}</td>
    <td class="nowrap small muted">${fmtDate(i.created)}</td>
    <td class="nowrap small muted">${fmtDate(i.updated)}</td>
    ${opts.added ? `<td class="nowrap small">${addedCell(opts.added[i.key])}</td>` : ""}
    ${opts.remove ? `<td><button class="icon-btn rm" title="Remove from package">${icon("x")}</button></td>` : ""}
  </tr>`;
}

function taskMark(t) {
  const done = t.state === "done";
  return `<button class="badge ${done ? "c-green" : "c-blue"} tmark" data-task="${t.id}" title="On the Tasks board${done ? " (in the Done column)" : ""} · click to open the card">${icon(done ? "check" : "board")}${done ? "Done" : "On board"}</button>`;
}

function tableHead(opts = {}) {
  const sort = opts.sort || S.sort;
  const arrow = (c) => (sort.col === c ? (sort.dir > 0 ? " ▲" : " ▼") : "");
  const cols = opts.added ? [...COLS, { id: "added", label: "Added" }] : COLS;
  return `<thead><tr>${opts.noSelect ? "" : `<th class="cb"><input type="checkbox" id="selAll"></th>`}` +
    cols.map((c) => `<th class="${c.id ? "sortable" : ""}" data-c="${c.id || ""}">${c.label}${c.id ? arrow(c.id) : ""}</th>`).join("") +
    (opts.remove ? "<th></th>" : "") + "</tr></thead>";
}

// "Added" column of a tracking list: today / yesterday / n days ago, the date in the tooltip
function addedCell(stamp) {
  if (!stamp) return "";
  const n = daysSince(stamp);
  const word = n <= 0 ? "Today" : n === 1 ? "Yesterday" : n < 7 ? `${n} days ago` : fmtDate(stamp);
  return `<span class="${n < 7 ? "added-new" : "muted"}" title="Added on ${esc(fmtDateTime(stamp))}">${esc(word)}</span>`;
}
function daysSince(stamp) {
  const d = new Date(String(stamp).slice(0, 10) + "T00:00:00");
  const t = new Date(); t.setHours(0, 0, 0, 0);
  return Math.round((t - d) / 86400000);
}

function bindTable(table, list, opts = {}) {
  $$("th.sortable", table).forEach((th) => th.onclick = () => {
    const c = th.dataset.c;
    const cur = opts.sort || S.sort;
    const next = { col: c, dir: cur.col === c ? -cur.dir : (c === "updated" || c === "created" || c === "added" ? -1 : 1) };
    if (opts.onSort) opts.onSort(next);  // a table with its own sort (tracking lists)
    else { S.sort = next; store.set("sort", S.sort); }
    opts.rerender();
  });
  $$("tbody tr[data-k]", table).forEach((tr) => {
    const k = tr.dataset.k;
    tr.onclick = (ev) => {
      if (ev.target.closest(".rm")) { opts.onRemove(k); return; }
      const tm = ev.target.closest(".tmark");
      if (tm) { showCard(+tm.dataset.task); return; }
      if (ev.target.closest("td.cb")) {
        const cb = $("input", tr);
        if (ev.target !== cb) cb.checked = !cb.checked;
        cb.checked ? S.sel.add(k) : S.sel.delete(k);
        tr.classList.toggle("sel", cb.checked);
        renderBulk();
        return;
      }
      openIssue(k);
    };
    tr.oncontextmenu = (ev) => { ev.preventDefault(); rowMenu(ev, k, opts); };
  });
  const all = $("#selAll", table);
  if (all) {
    all.checked = list.length > 0 && list.every((i) => S.sel.has(i.key));
    all.onchange = () => {
      list.forEach((i) => (all.checked ? S.sel.add(i.key) : S.sel.delete(i.key)));
      opts.rerender();
    };
  }
  const more = $(".more-row", table);
  if (more) more.onclick = () => { S.limit += 500; opts.rerender(); };
}

function renderIssues() {
  renderFilters();
  const list = sortIssues(filtered());
  const table = $("#issueTable");
  const empty = $("#issuesEmpty");
  const hiddenN = S.issues.length - visibleIssues().length;
  $("#viewSub").textContent = `${list.length} / ${S.issues.length - hiddenN} issues` + (hiddenN ? ` (${hiddenN} of hidden types)` : "") + " · " + issuesSub();
  if (!S.issues.length) {
    table.parentElement.classList.add("hidden");
    empty.classList.remove("hidden");
    const ready = S.cfg.jira.token_set && (S.cfg.boards.length || (S.cfg.jql_sources || []).length);
    empty.innerHTML = ready
      ? `<h3>No issues yet</h3><div>Use <b>Sync from Jira</b> at the bottom left to fetch the issues on your boards.</div><button class="btn primary" id="eSync">${icon("refresh")}Sync now</button>`
      : `<h3>First, set up the Jira connection</h3><div>On the Settings screen enter your Jira token and add the DEMO / APP board links.</div><button class="btn primary" id="eSet">${icon("settings")}Go to Settings</button>`;
    if ($("#eSync")) $("#eSync").onclick = () => startSync(false);
    if ($("#eSet")) $("#eSet").onclick = () => go("settings");
    renderBulk();
    return;
  }
  table.parentElement.classList.remove("hidden");
  empty.classList.toggle("hidden", list.length > 0);
  empty.innerHTML = list.length ? "" : `<h3>No issues match the filters</h3><div>Loosen or clear the filters.</div>`;
  const shown = list.slice(0, S.limit);
  table.innerHTML = tableHead() + "<tbody>" + shown.map((i) => issueRow(i)).join("") +
    (list.length > shown.length ? `<tr class="more-row"><td colspan="12">${list.length - shown.length} more issues · click to show</td></tr>` : "") + "</tbody>";
  if (!list.length) table.parentElement.classList.add("hidden");
  bindTable(table, list, { rerender: renderIssues });
  renderBulk();
}

// ------------------------------------------------------------------ bulk actions
function renderBulk() {
  const n = S.sel.size;
  $("#bulkbar").classList.toggle("hidden", !n || S.view !== "issues");
  $("#bulkCount").textContent = `${n} selected`;
}

function selected() { return [...S.sel]; }

// ---- row context menu (right click)
function pointAnchor(x, y) { return { getBoundingClientRect: () => ({ left: x, right: x, top: y, bottom: y }) }; }

function openExternal(url) {
  if (!url) return;  // e.g. an item of your own (LOCAL-n): there is no Jira page
  const a = document.createElement("a");
  a.href = url; a.target = "_blank"; a.rel = "noopener";
  document.body.appendChild(a); a.click(); a.remove();
}

async function copyText(text, what) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {  // older WebView: fall back to a hidden textarea
    const t = document.createElement("textarea");
    t.value = text; document.body.appendChild(t); t.select();
    try { document.execCommand("copy"); } finally { t.remove(); }
  }
  toast(`${what} copied`);
}

function rowMenu(ev, key, opts) {
  // right-clicking a selected row acts on the whole selection (package / tag / effort / copy)
  const keys = S.sel.has(key) && S.sel.size > 1 && !opts.noSelectMenu ? [...S.sel] : [key];
  const many = keys.length > 1;
  const at = pointAnchor(ev.clientX, ev.clientY);
  const issue = S.issues.find((i) => i.key === key) || { key, summary: "" };
  const byKey = new Map(S.issues.map((i) => [i.key, i]));
  const items = [
    { hint: many ? `${keys.length} issues selected` : `${key} · ${(issue.summary || "").slice(0, 40)}` },
    ...(many ? [] : [
      { label: "Open details", icon: "list", onClick: () => openIssue(key) },
      ...(isLocal(key) ? [] : [{ label: "Open in Jira", icon: "external", onClick: () => openExternal(jiraUrl(key)) }]),
    ]),
    "sep",
    !many && issue.task && issue.task.state !== "archived"
      ? { label: "Open the board card", icon: "board", onClick: () => showCard(issue.task.id) }
      : { label: many ? `Put on board (${keys.length} issues)` : "Put on board (I'm on it)", icon: "board", onClick: () => takeToBoard(keys) },
    { label: "Add to package", icon: "package", right: "›", onClick: () => packageMenu(at, keys) },
    ...(opts.onRemove && !many ? [{ label: "Remove from package", icon: "x", onClick: () => opts.onRemove(key) }] : []),
    { label: "Tag", icon: "tag", right: "›", onClick: () => tagMenu(at, keys) },
    { label: "Effort status", icon: "clock", right: "›", onClick: () => effortMenu(at, keys) },
    ...(many ? [] : [
      "sep",
      { label: "Add note…", icon: "note", onClick: () => quickNote(key) },
      { label: "Add test case…", icon: "flask", onClick: () => quickTest(key) },
      { label: "Remind me…", icon: "bell", onClick: () => window.Rem.forIssue(key, issue.summary) },
    ]),
    "sep",
    { label: many ? "Copy keys" : "Copy key", icon: "file", onClick: () => copyText(keys.join(", "), many ? "Keys" : "Key") },
    { label: many ? "Copy keys and summaries" : "Copy key and summary", icon: "file",
      onClick: () => copyText(keys.map((k) => `${k} ${(byKey.get(k) || {}).summary || ""}`.trim()).join("\n"), "Key and summary") },
    ...(keys.some((k) => !isLocal(k)) ? ["sep", { label: many ? `Hide ${keys.length} issues from Radar` : "Hide from Radar", icon: "x", onClick: () => hideIssues(keys) }] : []),
  ];
  showMenu(at, items);
}

async function quickNote(key) {
  const v = await formModal({ title: `${key} · add note`, fields: [{ name: "text", label: "Note", type: "textarea", placeholder: "e.g. Developer reply: mobile part in sprint 9" }], ok: "Save" });
  if (!v || !v.text.trim()) return;
  try {
    await api(`/api/issues/${encodeURIComponent(key)}/notes`, { method: "POST", body: { text: v.text } });
    toast(`${key}: note added`);
    softReload([key]);
    if (S.openKey === key) refreshDrawer().catch(fail);
  } catch (e) { fail(e); }
}

async function quickTest(key) {
  const v = await formModal({
    title: `${key} · add test case`,
    fields: [
      { name: "title", label: "Title", placeholder: "e.g. Order number is shown on the receipt" },
      { name: "steps", label: "Steps (optional)", type: "textarea" },
      { name: "expected", label: "Expected result (optional)", type: "textarea" },
    ], ok: "Add",
  });
  if (!v || !v.title.trim()) return;
  try {
    await api(`/api/issues/${encodeURIComponent(key)}/tests`, { method: "POST", body: { ...v, env: "TEST" } });
    toast(`${key}: test case added`);
    softReload([key]);
    if (S.openKey === key) refreshDrawer().catch(fail);
  } catch (e) { fail(e); }
}

// Hide from Radar: the issue leaves every list (packages keep their lines) and syncs drop it; Settings lists it
const hasOwnData = (i) => !!(i && (i.packages.length || i.tags.length || i.notes || Object.values(i.tests || {}).some(Boolean)
  || (i.effort && i.effort.state !== "unknown") || (i.task && i.task.state !== "archived")));
async function hideIssues(keys) {
  keys = keys.filter((k) => !isLocal(k));
  if (!keys.length) return;
  const byKey = new Map(S.issues.map((i) => [i.key, i]));
  const withData = keys.filter((k) => hasOwnData(byKey.get(k)));
  if (withData.length) {
    const list = withData.length > 5 ? withData.slice(0, 5).join(", ") + ` and ${withData.length - 5} more` : withData.join(", ");
    const ok = await confirmDialog(`${list} ${withData.length === 1 ? "has" : "have"} your own data (package, tag, note, test case, effort or board card). `
      + "A hidden issue leaves Issues and Board and stops updating from Jira; your data and package lines stay. Hide anyway?", "Hide");
    if (!ok) return;
  }
  try {
    const r = await api("/api/hidden", { method: "POST", body: { hide: keys.map((k) => ({ key: k, summary: (byKey.get(k) || {}).summary || "" })) } });
    S.cfg = r.config;
    const gone = new Set(r.removed);
    S.issues = S.issues.filter((i) => !gone.has(i.key));
    keys.forEach((k) => S.sel.delete(k));
    if (S.openKey && keys.includes(S.openKey)) closeDrawer();
    render();
    const what = keys.length === 1 ? keys[0] : `${keys.length} issues`;
    toastAction(`${what} hidden from Radar. Syncs will not bring ${keys.length === 1 ? "it" : "them"} back.`, "Undo", () => unhideIssues(keys), 9000);
  } catch (e) { fail(e); }
}
async function unhideIssues(keys) {
  try {
    S.cfg = (await api("/api/hidden", { method: "POST", body: { unhide: keys } })).config;
    const what = keys.length === 1 ? keys[0] : `${keys.length} issues`;
    try {  // read them back now; if Jira cannot be reached, the next sync does it
      await api("/api/issues/fetch", { method: "POST", body: { keys } });
      await refreshKeys(keys);
      toast(`${what} back in Radar`);
    } catch (e) { render(); toast(`${what} unhidden; ${keys.length === 1 ? "it comes" : "they come"} back with the next sync`); }
  } catch (e) { fail(e); }
}

// ------------------------------------------------------------------ meeting notes
// A calendar meeting -> its page in Notes › Meetings (made the first time; afterwards the same page opens).
async function openMeetingNote(e) {
  try {
    const r = await api("/api/meetings/note", { method: "POST", body: { cal_id: e.cal_id, uid: e.uid, start: e.start } });
    e.note_page = r.page_id;
    go("notes");
    const N = await loadNotes();
    await N.openPage(r.page_id);
    if (r.created) toast("Meeting note started in Notes › Meetings. Its action items go to Tasks with the Tasks button above the page.");
  } catch (err) { fail(err); }
}
// After a meeting ends, offer once to write its notes. Reads only the calendar data already on this computer
// (cached=1): the feeds themselves are fetched only when the Calendar screen asks.
const mtgAsked = new Set(store.get("mtgAsked", []));
async function meetingEndedCheck() {
  if (document.documentElement.dataset.popout || !(S.cfg.calendars || []).length) return;  // main window only
  const now = new Date();
  const from = new Date(now.getTime() - 3 * 3600000), to = new Date(now.getTime() + 60000);
  try {
    const r = await api(`/api/calendar/events?cached=1&from=${encodeURIComponent(from.toISOString())}&to=${encodeURIComponent(to.toISOString())}`);
    for (const e of r.events) {
      if (e.all_day || e.note_page || e.busy === "free") continue;
      const end = new Date(e.end).getTime(), id = `${e.cal_id}|${e.uid}|${e.start}`;
      if (end > now.getTime() || now.getTime() - end > 20 * 60000 || mtgAsked.has(id)) continue;
      mtgAsked.add(id);
      store.set("mtgAsked", [...mtgAsked].slice(-200));
      toastAction(`"${e.title}" has ended. Write down what was discussed?`, "Meeting note", () => openMeetingNote(e), 60000);
      break;
    }
  } catch (err) { /* the reminder is a nicety: stay quiet */ }
}
setInterval(meetingEndedCheck, 5 * 60000);
setTimeout(meetingEndedCheck, 20000);

function packageMenu(anchor, keys, after) {
  const open = S.packages.filter((p) => p.status === "open" && p.kind !== "list");
  const lists = S.packages.filter((p) => p.status === "open" && p.kind === "list");
  showMenu(anchor, [
    ...(lists.length ? [{ hint: "Add to tracking list" }] : []),
    ...lists.map((p) => ({ label: p.name, icon: "list", onClick: () => addToPackage(p.id, keys, after) })),
    ...(lists.length ? ["sep"] : []),
    ...(open.length ? [{ hint: "Add to package" }] : []),
    ...open.map((p) => ({ label: p.name, icon: "package", onClick: () => addToPackage(p.id, keys, after) })),
    ...(open.length ? ["sep"] : []),
    { label: "Create new package…", icon: "plus", onClick: () => newPackage(keys, after) },
    { label: "Create new tracking list…", icon: "plus", onClick: () => newPackage(keys, after, "list") },
  ]);
}

async function addToPackage(pid, keys, after) {
  try {
    const r = await api(`/api/packages/${pid}/items`, { method: "POST", body: { keys } });
    const p = pkgById(pid);
    toast(r.added ? `${r.added} issue${r.added === 1 ? "" : "s"} added to package "${p ? p.name : "package"}"` : "The issues are already in this package");
    after && after();
    softReload(keys);
  } catch (e) { fail(e); }
}

function tagMenu(anchor, keys, after) {
  const items = S.tags.map((t) => {
    const all = keys.every((k) => (S.issues.find((i) => i.key === k) || { tags: [] }).tags.includes(t.id));
    return { label: `${all ? "✓ " : ""}${t.name}`, icon: "tag", onClick: () => setTag(t.id, keys, !all, after) };
  });
  showMenu(anchor, [
    ...(items.length ? [{ hint: "Click: add · click a ✓ one: remove" }] : []),
    ...items,
    ...(items.length ? ["sep"] : []),
    { label: "New tag…", icon: "plus", onClick: async () => {
      const v = await formModal({ title: "New tag", fields: [{ name: "name", label: "Tag name", placeholder: "e.g. waiting for mobile team" }], ok: "Create" });
      if (!v || !v.name.trim()) return;
      try {
        const r = await api("/api/tags", { method: "POST", body: { name: v.name, color: S.colors[S.tags.length % S.colors.length] } });
        S.tags = r.tags;
        await setTag(r.id, keys, true, after);
      } catch (e) { fail(e); }
    } },
  ]);
}

async function setTag(tid, keys, on, after) {
  try {
    await api(`/api/tags/${tid}/issues`, { method: "POST", body: { keys, on } });
    after && after();
    softReload(keys);
  } catch (e) { fail(e); }
}

function effortMenu(anchor, keys) {
  showMenu(anchor, [{ hint: "Set effort status" }, ...Object.entries(EFFORT).map(([k, v]) => ({
    label: v, onClick: async () => {
      try { await api("/api/effort/bulk", { method: "POST", body: { keys, state: k } }); toast(`Effort status of ${keys.length} issue${keys.length === 1 ? "" : "s"}: ${v}`); softReload(keys); }
      catch (e) { fail(e); }
    },
  }))]);
}

function bindBulk() {
  $("#bulkPkg").onclick = (ev) => packageMenu(ev.currentTarget, selected());
  $("#bulkTake").onclick = () => takeToBoard(selected());
  $("#bulkTag").onclick = (ev) => tagMenu(ev.currentTarget, selected());
  $("#bulkEffort").onclick = (ev) => effortMenu(ev.currentTarget, selected());
  $("#bulkClear").onclick = () => { S.sel.clear(); renderIssues(); };
}

// ---- Tasks board (Issues > "Put on board"); nothing is written to Jira
async function takeToBoard(keys) {
  if (!keys.length) return;
  try {
    const r = await api("/api/tasks/take", { method: "POST", body: { keys } });
    S.tasksOpen = r.open_count;
    if (window.Tasks) window.Tasks.invalidate();
    softReload(keys);
    const nNew = r.created.length + r.restored.length;
    if (keys.length === 1 && r.existing.length) {  // already on the board: bring that card forward
      toast(`${keys[0]} is already on the board; opening the card`);
      showCard(r.existing[0]);
      return;
    }
    const col = r.column || "In progress";
    const parts = [];
    if (nNew) parts.push(keys.length === 1 ? `${keys[0]} put on the board (${col})` : `${nNew} issues put on the board (${col})`);
    if (r.restored.length && keys.length > 1) parts.push(`${r.restored.length} restored from the archive`);
    if (r.existing.length) parts.push(`${r.existing.length} already on the board`);
    toast(parts.join(" · "));
    if (S.openKey && keys.includes(S.openKey)) setTimeout(() => refreshDrawer().catch(fail), 300);
  } catch (e) { fail(e); }
}
function showCard(id) {
  go("tasks");
  loadTasks().then((T) => T.reveal(id)).catch(fail);
}
// cards changed on the Tasks screen: the Issues marks of these issues are re-read when that screen opens
const staleIssueKeys = new Set();
function issuesStale(keys) { (keys || []).forEach((k) => { if (k) staleIssueKeys.add(k); }); }

async function addByKey() {
  const v = await formModal({
    title: "Add issue by key",
    text: "You can also fetch an issue that is on none of the followed boards. Separate several keys with commas or spaces.",
    fields: [{ name: "keys", label: "Jira keys", placeholder: "DEMO-7160, APP-245" }], ok: "Fetch from Jira",
  });
  if (!v) return;
  const keys = v.keys.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  if (!keys.length) return;
  try {
    const r = await api("/api/issues/fetch", { method: "POST", body: { keys } });
    toast(`${r.keys.length} issue${r.keys.length === 1 ? "" : "s"} fetched from Jira`);
    await refreshKeys(r.keys);
    if (r.keys.length === 1) openIssue(r.keys[0]);
  } catch (e) { fail(e); }
}

// ------------------------------------------------------------------ issue drawer
let drawerSeq = 0;

async function openIssue(key) {
  await flushPending();
  S.openKey = key;
  S.openTask = null;
  $$(".kcard.open, .bcard.open").forEach((c) => c.classList.toggle("open", c.dataset.k === key));
  $$("tr[data-k]").forEach((tr) => tr.classList.toggle("open", tr.dataset.k === key));
  const seq = ++drawerSeq;
  try {
    const { issue } = await api(`/api/issues/${encodeURIComponent(key)}`);
    if (seq !== drawerSeq) return; // a newer click won
    renderDrawer(issue);
    $("#drawer").classList.add("open");
    if (!issue.missing) loadDetails(key);
  } catch (e) { fail(e); }
}

// Comments/attachments are read from Jira each time a panel opens; only #jiraBox is redrawn,
// so text being typed elsewhere in the panel is not lost.
const detailState = {};
async function loadDetails(key) {
  detailState[key] = { loading: true };
  paintJira(key);
  try {
    const r = await api(`/api/issues/${encodeURIComponent(key)}/details`, { method: "POST", body: {} });
    detailState[key] = { warning: r.warning };
    if (S.openKey === key) paintJira(key, r.issue);
  } catch (e) {
    detailState[key] = { warning: e.message };
    paintJira(key);
  }
}
let lastIssue = null;
function paintJira(key, issue) {
  if (issue) lastIssue = issue;
  const box = $("#jiraBox");
  if (!box || S.openKey !== key || !lastIssue || lastIssue.key !== key) return;
  box.innerHTML = jiraContent(lastIssue);
  bindJira(box);
}

const openSections = store.get("sections", { comments: false });
function jiraContent(i) {
  const st = detailState[i.key] || {};
  const status = st.loading ? `<span class="muted small">Reading from Jira…</span>`
    : st.warning ? `<span class="small" style="color:var(--warn)">Could not reach Jira; ${i.details_fetched ? "showing the copy from " + fmtDateTime(i.details_fetched) : "no saved copy"}.</span>`
    : i.details_fetched ? `<span class="muted small">Read from Jira at ${fmtDateTime(i.details_fetched)}</span>` : "";
  const desc = (i.description || "").trim();
  const atts = i.attachments || [];
  const comments = i.comments || [];
  const ctotal = Math.max(i.comment_total || 0, comments.length);
  const open = openSections.comments;
  const subs = i.subtasks || [];
  const ah = aheadInfo(i);
  const known = new Set(S.issues.map((x) => x.key));
  const subsHtml = subs.length ? `<div class="sec">
      <div class="sec-h"><h4>${icon("list")}Sub-tasks <span class="muted">${subs.length}</span></h4></div>
      ${ah ? `<div class="ahead-note">In Jira the issue shows <b>${esc(i.status)}</b>; its development (<b>${esc(ah.child.key)}</b>) is <b>${esc(ah.child.status)}</b>. The list shows this as the real status.</div>` : ""}
      <div class="tw"><table class="subt"><tbody>${subs.map((c, n) => `<tr>
        <td class="muted">${n + 1}.</td>
        <td><span class="typeic ${typeClass(c.type)}">${esc(subAbbr(c.type))}</span></td>
        <td class="k">${known.has(c.key) ? `<a href="#" data-open="${esc(c.key)}">${esc(c.key)}</a>` : `<a href="${esc(jiraUrl(c.key))}" target="_blank">${esc(c.key)}</a>`}</td>
        <td><span class="badge st-${esc(c.status_cat)}">${esc(c.status)}</span></td>
        <td class="small">${c.assignee === undefined ? `<span class="muted">…</span>` : esc(c.assignee || "Unassigned")}</td>
        <td class="small">${esc(c.summary)}</td></tr>`).join("")}</tbody></table></div>
    </div>` : "";
  return subsHtml + `
    <div class="sec">
      <div class="sec-h"><h4>${icon("file")}Description</h4><div class="right">${status}</div></div>
      ${desc ? `<div class="wiki clamp" id="descBox">${wiki(desc, atts)}</div><button class="btn small-btn ghost hidden" id="descMore">Show all</button>`
        : `<div class="muted small">No description${hiddenTypes().has(i.type) ? " (descriptions of hidden types are not stored)" : ""}.</div>`}
    </div>
    ${atts.length ? `<div class="sec">
      <div class="sec-h"><h4>${icon("download")}Attachments <span class="muted">${atts.length}</span></h4></div>
      <div class="atts">${atts.map((a) => `<a class="att" href="${esc(safeUrl(a.url))}" target="_blank" title="Opens in the browser">${icon("file")}<span class="grow">${esc(a.filename)}</span>
        <span class="muted small">${humanSize(a.size)} · ${esc(a.author)} · ${fmtDate(a.created)}</span></a>`).join("")}</div>
    </div>` : ""}
    <div class="sec">
      <div class="sec-h"><h4 class="toggle" id="cToggle">${icon(open ? "chev-down" : "chev-right")}Comments <span class="muted">${ctotal}</span></h4>
        ${ctotal > comments.length ? `<div class="right"><span class="muted small">last ${comments.length} comments</span></div>` : ""}</div>
      ${open ? (comments.length ? comments.slice().reverse().map((c) => `<div class="comment"><div class="when"><b>${esc(c.author)}</b> · ${fmtDateTime(c.created)}</div>
        <div class="wiki">${wiki(c.body, atts)}</div></div>`).join("") : `<div class="muted small">No comments.</div>`)
        : (comments.length ? `<div class="muted small clickable" id="cPeek">Last comment: <b>${esc(comments[comments.length - 1].author)}</b>, ${fmtDateTime(comments[comments.length - 1].created)} · click to show</div>` : `<div class="muted small">No comments.</div>`)}
    </div>`;
}
function bindJira(box) {
  $$("[data-open]", box).forEach((a) => a.onclick = (ev) => { ev.preventDefault(); openIssue(a.dataset.open); });
  const d = $("#descBox", box);
  if (d && d.scrollHeight > d.clientHeight + 4) {
    const more = $("#descMore", box);
    more.classList.remove("hidden");
    more.onclick = () => { d.classList.toggle("clamp"); more.textContent = d.classList.contains("clamp") ? "Show all" : "Collapse"; };
  }
  const toggle = () => { openSections.comments = !openSections.comments; store.set("sections", openSections); paintJira(S.openKey); };
  if ($("#cToggle", box)) $("#cToggle", box).onclick = toggle;
  if ($("#cPeek", box)) $("#cPeek", box).onclick = toggle;
}

function humanSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(0) + " KB";
  return (n / 1048576).toFixed(1) + " MB";
}
function safeUrl(u) { return /^https?:\/\//i.test(u || "") ? u : "#"; }

// Jira wiki markup -> HTML. Everything is escaped first; only a fixed set of tags is produced, links
// are limited to http(s), so text written in Jira can never run code here.
function wiki(src, atts) {
  const out = [];
  const parts = String(src || "").replace(/\r\n?/g, "\n").split(/(\{code[^}]*\}[\s\S]*?\{code\}|\{noformat\}[\s\S]*?\{noformat\})/);
  for (const part of parts) {
    const m = /^\{(code|noformat)[^}]*\}([\s\S]*?)\{\1\}$/.exec(part);
    if (m) { out.push(`<pre>${esc(m[2].replace(/^\n|\n$/g, ""))}</pre>`); continue; }
    out.push(wikiBlocks(part, atts || []));
  }
  return out.join("");
}
function wikiInline(t, atts) {
  let h = esc(t);
  h = h.replace(/\{color[^}]*\}|\{color\}/g, "");
  h = h.replace(/!([^!\s|][^!|]*?)(\|[^!]*)?!/g, (all, name) => {
    const a = atts.find((x) => x.filename === name.replace(/&amp;/g, "&"));
    return a ? `<a href="${esc(safeUrl(a.url))}" target="_blank">[image: ${name}]</a>` : `<span class="muted">[image: ${name}]</span>`;
  });
  h = h.replace(/\[([^\]|]+)\|(https?:\/\/[^\]\s]+)\]/g, (all, txt, url) => `<a href="${url}" target="_blank">${txt}</a>`);
  h = h.replace(/\[(https?:\/\/[^\]\s]+)\]/g, (all, url) => `<a href="${url}" target="_blank">${url}</a>`);
  h = h.replace(/\[~([^\]]+)\]/g, "@$1");
  h = h.replace(/(^|[\s(])(https?:\/\/[^\s<]+)/g, (all, pre, url) => `${pre}<a href="${url}" target="_blank">${url}</a>`);
  h = h.replace(/\{\{(.+?)\}\}/g, "<code>$1</code>");
  h = h.replace(/(^|[\s(>])\*(\S(?:.*?\S)?)\*(?=[\s).,:;!?<]|$)/g, "$1<b>$2</b>");
  h = h.replace(/(^|[\s(>])_(\S(?:.*?\S)?)_(?=[\s).,:;!?<]|$)/g, "$1<i>$2</i>");
  return h;
}
function wikiBlocks(text, atts) {
  const lines = text.split("\n");
  const html = [];
  let list = null, table = null, para = [];
  const flushPara = () => { if (para.length) { html.push(`<p>${para.map((l) => wikiInline(l, atts)).join("<br>")}</p>`); para = []; } };
  const flushList = () => { if (list) { html.push(`<${list.tag}>${list.items.join("")}</${list.tag}>`); list = null; } };
  const flushTable = () => { if (table) { html.push(`<div class="tw"><table>${table.join("")}</table></div>`); table = null; } };
  for (const raw of lines) {
    const line = raw.trimEnd();
    let m;
    if ((m = /^\s*([*#-]+)\s+(.*)$/.exec(line)) && !/^\*[^*\s].*\*$/.test(line.trim())) {
      flushPara(); flushTable();
      const tag = m[1].endsWith("#") ? "ol" : "ul";
      if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
      list.items.push(`<li class="lv${Math.min(m[1].length, 4)}">${wikiInline(m[2], atts)}</li>`);
      continue;
    }
    if (/^\s*\|/.test(line)) {
      flushPara(); flushList();
      table = table || [];
      const head = /^\s*\|\|/.test(line);
      const cells = line.trim().replace(/^\|\|?|\|\|?$/g, "").split(head ? "||" : "|");
      table.push("<tr>" + cells.map((c) => head ? `<th>${wikiInline(c.trim(), atts)}</th>` : `<td>${wikiInline(c.trim(), atts)}</td>`).join("") + "</tr>");
      continue;
    }
    flushList(); flushTable();
    if ((m = /^h[1-6]\.\s+(.*)$/.exec(line))) { flushPara(); html.push(`<h5>${wikiInline(m[1], atts)}</h5>`); continue; }
    if ((m = /^bq\.\s+(.*)$/.exec(line))) { flushPara(); html.push(`<blockquote>${wikiInline(m[1], atts)}</blockquote>`); continue; }
    if (/^-{4,}$/.test(line.trim())) { flushPara(); html.push("<hr>"); continue; }
    if (!line.trim()) { flushPara(); continue; }
    para.push(line);
  }
  flushPara(); flushList(); flushTable();
  return html.join("");
}

async function refreshDrawer() {
  if (!S.openKey) return;
  await flushPending();
  const seq = ++drawerSeq;
  const { issue } = await api(`/api/issues/${encodeURIComponent(S.openKey)}`);
  if (seq === drawerSeq && S.openKey === issue.key) renderDrawer(issue, true);
}

function closeDrawer() {
  flushPending().catch(fail);
  S.openKey = null;
  S.openTask = null;
  $("#drawer").classList.remove("open");
  $$("tr.open, .kcard.open, .bcard.open").forEach((tr) => tr.classList.remove("open"));
}

const openTests = new Set();
// issue panel tabs: Overview (Jira + packages, tags, effort) / Test cases / Notes; the last one chosen is kept
let drawerTab = store.get("drawerTab", "main");
if (!["main", "tests", "notes"].includes(drawerTab)) drawerTab = "main";  // the Dependencies tab moved to the package (0.36)
function setDrawerTab(tab, scrollTop) {
  drawerTab = tab;
  store.set("drawerTab", tab);
  $$("#dTabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  $$("#drawerBody .dpane").forEach((p) => p.classList.toggle("on", p.dataset.pane === tab));
  if (scrollTop) $("#drawerBody").scrollTop = 0;
}

// focus spent on the issue's card (pomodoro + manual records); the link opens the card
function durText(sec) {
  const m = Math.round((Number(sec) || 0) / 60);
  if (!m) return "<1 min";
  const h = Math.floor(m / 60), r = m % 60;
  return h ? `${h} h${r ? " " + r + " min" : ""}` : `${r} min`;
}
function focusCell(i) {
  const f = i.focus;
  if (!f || !i.task) return "";
  const span = f.first.slice(0, 10) === f.last.slice(0, 10) ? fmtDate(f.first) : `${fmtDate(f.first)} – ${fmtDate(f.last)}`;
  return `<a href="#" class="dFocus" title="Focus records on the task card (timer + manual entries); click to open the card">${esc(durText(f.sec))}</a>
    <span class="muted small">· ${f.count} pomodoro${f.count === 1 ? "" : "s"} · ${f.days} day${f.days === 1 ? "" : "s"} · ${esc(span)}</span>`;
}

function renderDrawer(i, keepScroll) {
  lastIssue = i;
  const box = $("#drawerBody");
  const scroll = keepScroll ? box.scrollTop : 0;
  const meta = [
    ["Type", i.type], ["Status", statusCell(i), true],
    ["Priority", i.priority], ["Assignee", i.assignee], ["Reporter", i.reporter],
    ["Sprint", (i.sprints || []).join(", ")], ["Fix version", (i.fix_versions || []).join(", ")],
    ["Jira label", (i.jira_labels || []).join(", ")], ["Parent", i.parent],
    ["Created", fmtDateTime(i.created)], ["Updated", fmtDateTime(i.updated)], ["Source", sourceText(i)],
    ["Focus spent", focusCell(i), true],
  ].filter((m) => m[1]);

  const pk = i.packages.map(pkgById).filter(Boolean);
  const tests = i.tests_list;
  const tcount = { pass: 0, fail: 0, blocked: 0, todo: 0 };
  tests.forEach((t) => tcount[t.result]++);
  const e = i.effort;

  box.innerHTML = `
    <div class="dh">
      ${isLocal(i.key)
        ? `<span class="key">${esc(i.key)}</span><span class="badge c-gray" title="Your own item: only in Radar, nothing is sent to Jira">Not in Jira</span>
           <button class="btn small-btn ghost" id="dLocalEdit">${icon("edit")}Edit</button><button class="icon-btn" id="dLocalDel" title="Delete this item">${icon("trash")}</button>`
        : `<a class="key" href="${esc(jiraUrl(i.key))}" target="_blank" title="Open in Jira">${esc(i.key)} ${icon("external")}</a>`}
      <span class="grow"></span>
      ${i.task && i.task.state !== "archived"
        ? `<button class="btn small-btn" id="dTask" title="Open the card on the Tasks board">${icon("board")}${i.task.state === "done" ? "On board · done" : "On board"}</button>`
        : `<button class="btn small-btn" id="dTake" title="Opens a card in the In progress column of the Tasks board (writes nothing to Jira)">${icon("board")}Put on board</button>`}
      <button class="icon-btn" id="dClose" title="Close (Esc)">${icon("x")}</button>
    </div>
    <h2>${esc(i.summary)}</h2>
    ${i.missing ? `<div class="row-gap" style="margin-bottom:8px"><span class="muted small">This issue is not stored locally.</span><button class="btn small-btn" id="dFetch">${icon("download")}Fetch from Jira</button></div>` : ""}
    <div class="dtabs" id="dTabs">
      <button data-tab="main">${icon("file")}Overview</button>
      <button data-tab="tests">${icon("flask")}Test cases${tests.length ? `<span class="n ${tcount.fail + tcount.blocked ? "bad" : ""}">${tests.length}</span>` : ""}</button>
      <button data-tab="notes">${icon("note")}Notes${i.notes_list.length + (i.note_pages || []).length ? `<span class="n">${i.notes_list.length + (i.note_pages || []).length}</span>` : ""}</button>
    </div>
    <div class="dpane" data-pane="main">
    <dl class="meta">${meta.map((m) => `<dt>${m[0]}</dt><dd>${m[2] ? m[1] : esc(m[1])}</dd>`).join("")}</dl>
    <div id="jiraBox">${jiraContent(i)}</div>

    <div class="sec">
      <div class="sec-h"><h4>${icon("package")}Packages</h4><div class="right"><button class="btn small-btn" id="dAddPkg">${icon("plus")}Add to package</button></div></div>
      <div class="row-gap">${pk.length ? pk.map((p) => `<span class="pill-x" data-p="${p.id}">${esc(p.name)}<button title="Remove from package">${icon("x")}</button></span>`).join("") : `<span class="muted small">In no package.</span>`}</div>
    </div>

    ${i.missing ? "" : fuSection(i.followups, i.key)}
    ${i.missing ? "" : `<div id="dCode"></div>`}

    <div class="sec">
      <div class="sec-h"><h4>${icon("tag")}Tags</h4><div class="right"><button class="btn small-btn ghost" id="dNewTag">${icon("plus")}New tag</button></div></div>
      <div class="row-gap">${S.tags.length ? S.tags.map((t) => {
        const on = i.tags.includes(t.id);
        return `<button class="tag-toggle ${on ? "on c-" + esc(t.color) : ""}" data-t="${t.id}"><span class="tagdot"></span>${esc(t.name)}</button>`;
      }).join("") : `<span class="muted small">No tags yet. Create one with "New tag".</span>`}</div>
    </div>

    <div class="sec">
      <div class="sec-h"><h4>${icon("clock")}Effort</h4><div class="right"><span class="saved" id="eSaved">Saved</span></div></div>
      <div class="seg" id="eState">${Object.entries(EFFORT).map(([k, v]) => `<button data-s="${k}" class="ef-${k} ${e.state === k ? "on" : ""}">${v}</button>`).join("")}</div>
      <div class="grid2">
        <label class="field"><span>Man-days</span><input id="eDays" inputmode="decimal" value="${esc(days(e.days))}" placeholder="e.g. 3.5"></label>
        <label class="field"><span>Effort document</span><input id="eDoc" value="${esc(e.doc || "")}" placeholder="e.g. DEMO Sprint 8, CR63"></label>
      </div>
      <label class="field" style="margin-top:0"><span>Effort note</span><input id="eNote" value="${esc(e.note || "")}" placeholder="e.g. BE 2 + mobile 1.5; web not given separately"></label>
    </div>
    </div>

    <div class="dpane" data-pane="tests">
    <div class="sec">
      <div class="sec-h"><h4>${icon("flask")}Test cases</h4>
        <div class="right"><span class="tsum">${["pass", "fail", "blocked", "todo"].filter((r) => tcount[r]).map((r) => `<span class="badge rs-${r}">${RESULT[r]} ${tcount[r]}</span>`).join("")}</span>
        <button class="btn small-btn" id="tAdd">${icon("plus")}Test case</button></div></div>
      <div id="tList">${tests.length ? tests.map((t, n) => testCard(t, n + 1)).join("") : `<div class="muted small">No test cases yet.</div>`}</div>
    </div>
    </div>

    <div class="dpane" data-pane="notes">
    ${(i.note_pages || []).length ? `<div class="sec">
      <div class="sec-h"><h4>${icon("file")}Mentioned in note pages <span class="muted">${i.note_pages.length}</span></h4></div>
      <div class="atts">${i.note_pages.map((p) => `<a class="att" href="#" data-page="${p.id}">${icon("note")}<span class="grow">${esc(p.title || "(Untitled)")}</span>
        <span class="muted small">${esc(p.notebook || "")} › ${esc(p.section || "")} · ${fmtDate(p.updated)}</span></a>`).join("")}</div>
    </div>` : ""}

    <div class="sec">
      <div class="sec-h"><h4>${icon("note")}Notes</h4></div>
      <textarea id="nText" placeholder="Add a note… (Ctrl+Enter to save)"></textarea>
      <div class="row-gap" style="margin:8px 0 6px"><button class="btn small-btn primary" id="nAdd">Add note</button></div>
      <div>${i.notes_list.map((x) => `<div class="note" data-n="${x.id}"><div class="when">${icon("clock")}${fmtDateTime(x.created)}${x.edited ? " · edited" : ""}
        <button class="icon-btn nEdit" title="Edit">${icon("edit")}</button><button class="icon-btn nDel" title="Delete">${icon("trash")}</button></div>
        <div class="body">${esc(x.text)}</div></div>`).join("")}</div>
    </div>
    </div>`;
  setDrawerTab(drawerTab);
  $$("#dTabs button").forEach((b) => b.onclick = () => setDrawerTab(b.dataset.tab, true));
  box.scrollTop = scroll;
  bindJira($("#jiraBox"));
  bindDrawer(i);
  bindFuSection(box, i.key, refreshDrawer);
}

// ---- follow-ups of one issue (issue panel, task card panel): tick off, open on the Follow-ups screen, add one
const fuIds = (key) => ((S.followups && S.followups.by_key) || {})[key] || [];  // ids of an issue's open follow-ups
const fuOpen = (key) => fuIds(key).length;
const fuDistinct = (issues) => new Set(issues.flatMap((i) => fuIds(i.key))).size;  // one follow-up on two issues counts once
function fuAge(f) {
  const t = f.status === "waiting" ? (f.nudged_at || f.sent_at) : null;
  if (!t) return f.status === "open" ? "Not asked yet" : "";
  const d = Math.floor((Date.now() - new Date(String(t).replace(" ", "T")).getTime()) / 86400000);
  return (f.nudged_at ? "Asked again " : "Asked ") + (d <= 0 ? "today" : d === 1 ? "yesterday" : d + " days ago");
}
function fuSection(list, key) {
  list = list || [];
  return `<div class="sec fu-mini">
      <div class="sec-h"><h4>${icon("flag")}Follow-ups${list.length ? ` <span class="muted">${list.length}</span>` : ""}</h4>
        <div class="right"><button class="btn small-btn ghost" data-fu-all title="Open the Follow-ups screen">All follow-ups</button></div></div>
      <div>${list.map((f) => `<div class="fu-mrow ${esc(f.status)}" data-fu="${f.id}">
        <button class="fu-mcheck" title="Done">${icon("check")}</button>
        <a href="#" class="grow fu-mtitle" title="${esc(f.detail ? f.detail.slice(0, 400) : f.title)}">${esc(f.title)}</a>
        ${f.person ? `<span class="fu-mperson">${esc(f.person)}</span>` : ""}
        <span class="muted small">${esc(fuAge(f))}</span></div>`).join("")}</div>
      <input class="fu-mnew" placeholder="Waiting on someone? Type it, @person, Enter" autocomplete="off">
    </div>`;
}
function bindFuSection(box, key, refresh) {
  const sec = box && $(".fu-mini", box);
  if (!sec) return;
  $("[data-fu-all]", sec).onclick = () => { closeDrawer(); go("followups"); };
  $$(".fu-mrow", sec).forEach((row) => {
    const id = +row.dataset.fu;
    $(".fu-mtitle", row).onclick = (ev) => { ev.preventDefault(); closeDrawer(); go("followups"); loadFollowups().then((F) => F.open(id)).catch(fail); };
    $(".fu-mcheck", row).onclick = async () => {
      try {
        const r = await api(`/api/followups/${id}/done`, { method: "POST" });
        S.followups = r.counts; renderNav();
        toastAction("Follow-up done", "Undo", async () => {
          const u = await api(`/api/followups/${id}/reopen`, { method: "POST" });
          S.followups = u.counts; renderNav(); refresh();
        });
        refresh();
      } catch (e) { fail(e); }
    };
  });
  $(".fu-mnew", sec).onkeydown = async (ev) => {
    const raw = ev.target.value.trim();
    if (ev.key !== "Enter" || !raw) return;
    ev.preventDefault();
    const p = fuParse(raw);
    if (!p.title) return;
    ev.target.disabled = true;
    try {
      const r = await api("/api/followups", { method: "POST", body: { ...p, keys: [key, ...p.keys.filter((k) => k !== key)] } });
      S.followups = r.counts; renderNav();
      await refresh();
      const n = $(".fu-mini .fu-mnew", box); if (n) n.focus();
    } catch (e) { fail(e); ev.target.disabled = false; }
  };
}
// "Excel export missing @Alex ABC-123 #bug" -> title, person, keys, kind
function fuParse(raw) {
  let text = " " + raw + " ", person = "", kind = "";
  text = text.replace(/\s@"([^"]+)"|\s@(\S+)/, (m, a, b) => { person = (a || b).replace(/[.,;:]+$/, ""); return " "; });
  text = text.replace(/\s#(bug|question|decision|feedback)\b/i, (m, k) => { kind = k.toLowerCase(); return " "; });
  const keys = [];
  text.replace(/\b([A-Za-z][A-Za-z0-9_]+-\d+)\b/g, (m, k) => { if (!keys.includes(k.toUpperCase())) keys.push(k.toUpperCase()); return m; });
  // keys written at the end are only links; keys inside the sentence stay in the title
  const title = text.replace(/\s+/g, " ").trim().replace(/(\s*[,;]?\s*\b[A-Za-z][A-Za-z0-9_]+-\d+\b)+$/, "").trim() || text.trim();
  const out = { title, keys };
  if (person) out.person = person;
  if (kind) out.kind = kind;
  else if (/\?$/.test(title)) out.kind = "question";
  return out;
}

function depTabMark(s) {
  s = s || { state: "empty" };
  if (s.state === "complete") return `<span class="n" title="Complete">✓</span>`;
  return `<span class="n" style="color:${depsColor(s)}" title="${esc(depsWhy(s))}">${depsOk(s)}/3</span>`;
}

function releasePane(r) {
  r = r || {};
  const chk = (id, on, label) => `<label class="dep-none"><input type="checkbox" id="${id}" ${on ? "checked" : ""}>${label}</label>`;
  return `
    <p class="muted small" style="margin:0 0 4px">The package's dependency report: one block for the whole package. Write what belongs to a single issue in that issue's notes. Saved here only; nothing is sent to Jira.</p>
    <div class="sec">
      <div class="sec-h"><h4>${icon("settings")}Configuration changes</h4><div class="right">${chk("rConfNone", r.conf_none, "No config change")}</div></div>
      <textarea id="rConf" class="dep-t" placeholder="e.g. application.yml (TEST + PROD): app.notification.login-timeout.enabled = true">${esc(r.conf || "")}</textarea>
    </div>
    <div class="sec">
      <div class="sec-h"><h4>${icon("file")}DB script</h4><div class="right">${chk("rDbNone", r.db_none, "No DB change")}</div></div>
      <textarea id="rDb" class="dep-t mono" spellcheck="false" placeholder="Paste the script, or where it is (e.g. Bitbucket path)">${esc(r.db_script || "")}</textarea>
      <label class="field"><span>Rollback script</span><textarea id="rRb" class="dep-t mono" spellcheck="false" placeholder="How the DB change is taken back">${esc(r.rollback || "")}</textarea></label>
      ${(r.db_script || "").trim() && !(r.rollback || "").trim() ? `<div class="dep-warn">${icon("alert")}There is a DB script but no rollback script.</div>` : ""}
    </div>
    <div class="sec">
      <div class="sec-h"><h4>${icon("alert")}Impact analysis</h4></div>
      <textarea id="rImpact" class="dep-t" placeholder="Which screens, flows and integrations are affected; what the tester should check">${esc(r.impact || "")}</textarea>
    </div>
    <div class="row-gap"><span class="saved" id="rSaved">Saved</span>${r.updated ? `<span class="muted small">Last change: ${esc(fmtDateTime(r.updated))}</span>` : ""}</div>`;
}

function sourceText(i) {
  const names = (i.sources || []).map((s) => {
    if (s.startsWith("board:")) { const b = S.cfg.boards.find((x) => "board:" + x.id === s); return b ? b.name + " board" : null; }
    if (s.startsWith("jql:")) { const q = (S.cfg.jql_sources || []).find((x) => "jql:" + x.id === s); return q ? "JQL: " + q.name : null; }
    if (s === "manual") return "Added by key";
    return null;
  }).filter(Boolean);
  if (names.length && !onBoard(i)) names.push("(on no board)");
  return names.join(", ");
}

function testCard(t, n) {
  const open = openTests.has(t.id);
  return `<div class="tcase" data-t="${t.id}">
    <div class="tcase-h"><span class="n">${n}</span><span class="ti">${esc(t.title)}</span>
      <span class="badge c-gray">${esc(t.env)}</span><span class="badge rs-${esc(t.result)}">${RESULT[t.result]}</span></div>
    ${open ? `<div class="tcase-b">
      <label class="field"><span>Title</span><input data-f="title" value="${esc(t.title)}"></label>
      <label class="field"><span>Steps</span><textarea data-f="steps" placeholder="1. Open an order in the TEST environment&#10;2. Finish checkout in the mobile app">${esc(t.steps)}</textarea></label>
      <label class="field"><span>Expected result</span><textarea data-f="expected">${esc(t.expected)}</textarea></label>
      <div class="row-gap" style="margin:8px 0">
        <select data-f="env">${S.envs.map((v) => `<option ${v === t.env ? "selected" : ""}>${v}</option>`).join("")}</select>
        <div class="seg tRes">${Object.entries(RESULT).map(([k, v]) => `<button data-r="${k}" class="rs-${k} ${t.result === k ? "on" : ""}">${v}</button>`).join("")}</div>
      </div>
      <label class="field"><span>Bug link</span><input data-f="bug_url" value="${esc(t.bug_url)}" placeholder="Jira bug link or key"></label>
      <label class="field"><span>Test note</span><input data-f="note" value="${esc(t.note)}"></label>
      <div class="row-gap"><span class="saved tSaved">Saved</span><span class="grow"></span>
        ${t.bug_url ? `<a class="btn small-btn ghost" href="${esc(bugHref(t.bug_url))}" target="_blank">${icon("external")}Open bug</a>` : ""}
        <button class="btn small-btn ghost danger tDel">${icon("trash")}Delete</button></div>
    </div>` : ""}
  </div>`;
}

function bugHref(v) {
  v = String(v || "").trim();
  if (/^https?:\/\//.test(v)) return v;
  if (/^[A-Z][A-Z0-9_]+-\d+$/i.test(v)) return jiraUrl(v.toUpperCase());
  return "#";
}

function flash(el) { if (!el) return; el.classList.add("show"); setTimeout(() => el.classList.remove("show"), 1200); }

function bindDrawer(i) {
  const key = i.key;
  const box = $("#drawerBody");
  $$("[data-page]", box).forEach((a) => a.onclick = (ev) => {
    ev.preventDefault();
    const pid = +a.dataset.page;
    go("notes");
    loadNotes().then((N) => N.openPage(pid)).catch(fail);
  });
  $("#dClose").onclick = closeDrawer;
  if ($("#dTake")) $("#dTake").onclick = () => takeToBoard([key]);
  if ($("#dTask")) $("#dTask").onclick = () => showCard(i.task.id);
  const df = $(".dFocus", box);
  if (df) df.onclick = (ev) => { ev.preventDefault(); showCard(i.task.id); };
  if ($("#dFetch")) $("#dFetch").onclick = async () => {
    try { await api("/api/issues/fetch", { method: "POST", body: { keys: [key] } }); await refreshKeys([key]); refreshDrawer(); } catch (e) { fail(e); }
  };

  // an item of your own (not in Jira): edit / delete
  if ($("#dLocalEdit")) $("#dLocalEdit").onclick = () => editLocalItem(i);
  if ($("#dLocalDel")) $("#dLocalDel").onclick = async () => {
    if (!(await confirmDialog(`Delete ${key} "${i.summary}"? Its test cases, notes and effort are deleted too, and it leaves every package. This cannot be undone.`, "Delete item"))) return;
    try {
      await api(`/api/local/${encodeURIComponent(key)}`, { method: "DELETE" });
      S.issues = S.issues.filter((x) => x.key !== key);
      closeDrawer();
      toast(`${key} deleted`);
      await refreshState();
    } catch (e) { fail(e); }
  };

  // packages
  $("#dAddPkg").onclick = (ev) => packageMenu(ev.currentTarget, [key], () => setTimeout(refreshDrawer, 400));
  if (window.Code && $("#dCode")) window.Code.issueSection(key, $("#dCode"));
  $$(".pill-x", box).forEach((p) => $("button", p).onclick = async () => {
    try { await api(`/api/packages/${p.dataset.p}/items/remove`, { method: "POST", body: { keys: [key] } }); softReload([key]); refreshDrawer(); } catch (e) { fail(e); }
  });

  // tags
  $$(".tag-toggle", box).forEach((b) => b.onclick = async () => {
    const tid = +b.dataset.t;
    const on = !b.classList.contains("on");
    try { await api(`/api/tags/${tid}/issues`, { method: "POST", body: { keys: [key], on } }); softReload([key]); refreshDrawer(); } catch (e) { fail(e); }
  });
  $("#dNewTag").onclick = (ev) => tagMenu(ev.currentTarget, [key], () => setTimeout(refreshDrawer, 400));

  // effort (auto-save)
  let state = i.effort.state;
  const saveEffort = async () => {
    try {
      await api(`/api/issues/${encodeURIComponent(key)}/effort`, { method: "PUT", body: { state, days: $("#eDays").value, doc: $("#eDoc").value, note: $("#eNote").value } });
      flash($("#eSaved"));
      softReload([key]);
    } catch (e) { fail(e); }
  };
  const saveEffortSoon = autosave(saveEffort, 700);
  $$("#eState button").forEach((b) => b.onclick = () => {
    state = b.dataset.s;
    $$("#eState button").forEach((x) => x.classList.toggle("on", x === b));
    saveEffort();
  });
  ["#eDays", "#eDoc", "#eNote"].forEach((id) => $(id).oninput = () => {
    if (id === "#eDays" && $("#eDays").value && state === "unknown") {  // typing a number means effort was given
      state = "given";
      $$("#eState button").forEach((x) => x.classList.toggle("on", x.dataset.s === "given"));
    }
    saveEffortSoon();
  });

  // tests
  $("#tAdd").onclick = async () => {
    try {
      await flushPending();
      const before = new Set(i.tests_list.map((t) => t.id));
      const { issue } = await api(`/api/issues/${encodeURIComponent(key)}/tests`, { method: "POST", body: { title: "New test case", env: "TEST" } });
      const added = issue.tests_list.find((t) => !before.has(t.id));
      if (added) openTests.add(added.id);
      renderDrawer(issue, true);
      const card = added && $(`.tcase[data-t="${added.id}"] input[data-f="title"]`);
      if (card) { card.focus(); card.select(); }
      softReload([key]);
    } catch (e) { fail(e); }
  };
  $$(".tcase", box).forEach((card) => {
    const tid = +card.dataset.t;
    $(".tcase-h", card).onclick = () => { openTests.has(tid) ? openTests.delete(tid) : openTests.add(tid); refreshDrawer().catch(fail); };
    if (!$(".tcase-b", card)) return;
    const save = async (patch) => {
      try { await api(`/api/tests/${tid}`, { method: "PATCH", body: patch }); flash($(".tSaved", card)); softReload([key]); }
      catch (e) { fail(e); }
    };
    const soon = {};  // one pending save per field, so fast edits in two fields both land
    const saveSoon = (f, v) => { (soon[f] = soon[f] || autosave((val) => save({ [f]: val }), 700))(v); };
    $$("[data-f]", card).forEach((el) => {
      const f = el.dataset.f;
      el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
        if (f === "title") $(".ti", card).textContent = el.value;
        if (el.tagName === "SELECT") { save({ [f]: el.value }); $(".tcase-h .badge.c-gray", card).textContent = el.value; }
        else if (f !== "title" || el.value.trim()) saveSoon(f, el.value);
      });
    });
    $$(".tRes button", card).forEach((b) => b.onclick = async () => {
      await save({ result: b.dataset.r });
      refreshDrawer().catch(fail);
    });
    $(".tDel", card).onclick = async () => {
      if (!(await confirmDialog("Delete this test case?", "Delete"))) return;
      try { await api(`/api/tests/${tid}`, { method: "DELETE" }); openTests.delete(tid); softReload([key]); refreshDrawer(); } catch (e) { fail(e); }
    };
  });

  // notes
  const addNote = async () => {
    const text = $("#nText").value.trim();
    if (!text) return;
    try { await flushPending(); const { issue } = await api(`/api/issues/${encodeURIComponent(key)}/notes`, { method: "POST", body: { text } }); renderDrawer(issue, true); softReload([key]); }
    catch (e) { fail(e); }
  };
  $("#nAdd").onclick = addNote;
  $("#nText").onkeydown = (ev) => { if (ev.key === "Enter" && ev.ctrlKey) addNote(); };
  $$(".note", box).forEach((n) => {
    const nid = n.dataset.n;
    $(".nDel", n).onclick = async () => {
      if (!(await confirmDialog("Delete this note?", "Delete"))) return;
      try { await api(`/api/notes/${nid}`, { method: "DELETE" }); refreshDrawer(); softReload([key]); } catch (e) { fail(e); }
    };
    $(".nEdit", n).onclick = async () => {
      const v = await formModal({ title: "Edit note", fields: [{ name: "text", label: "Note", type: "textarea", value: $(".body", n).textContent }], ok: "Save" });
      if (!v) return;
      try { await api(`/api/notes/${nid}`, { method: "PATCH", body: { text: v.text } }); refreshDrawer(); } catch (e) { fail(e); }
    };
  });
}

// ------------------------------------------------------------------ packages view
function testBar(t) {
  const total = t.pass + t.fail + t.blocked + t.todo;
  if (!total) return `<div class="legend">No test cases</div>`;
  const w = (n) => (100 * n / total).toFixed(1) + "%";
  return `<div class="bar"><i class="b-pass" style="width:${w(t.pass)}"></i><i class="b-fail" style="width:${w(t.fail)}"></i><i class="b-blocked" style="width:${w(t.blocked)}"></i></div>
    <div class="legend"><span>${total} test case${total === 1 ? "" : "s"}</span><span style="color:var(--ok)">${t.pass} passed</span><span style="color:var(--bad)">${t.fail} failed</span><span style="color:var(--warn)">${t.blocked} blocked</span><span>${t.todo} not run</span></div>`;
}

// where the package's issues stand in Jira, least advanced first ("Jira: 2 in test · 3 done"), as a check
// next to the stage the analyst set; your own items (not in Jira) are counted apart
const JIRA_BUCKETS = [[0, 2, "not started"], [3, 3, "in development"], [4, 5, "in test"], [6, 6, "in UAT"],
  [7, 7, "ready for deployment"], [8, 8, "done"]];
function jiraRollup(items) {
  if (!items.length) return "";
  const n = JIRA_BUCKETS.map(() => 0);
  let own = 0, other = 0;
  items.forEach((i) => {
    if (isLocal(i.key)) { own++; return; }
    const e = effStatus(i);
    let st = stageOf(e.status);
    if (st === null && e.cat === "done") st = 8;
    const b = st === null ? -1 : JIRA_BUCKETS.findIndex(([lo, hi]) => st >= lo && st <= hi);
    if (b < 0) other++; else n[b]++;
  });
  const parts = JIRA_BUCKETS.map(([, , l], k) => (n[k] ? `${n[k]} ${l}` : "")).filter(Boolean);
  if (other) parts.push(`${other} other status`);
  const jira = items.length - own;
  const all = jira && n[5] === jira ? `<span style="color:var(--ok)">all done in Jira</span>` : parts.length ? "Jira: " + parts.join(" · ") : "";
  return [all, own ? `${own} not in Jira` : ""].filter(Boolean).join(" · ");
}

function stageMenu(anchor, p) {
  showMenu(anchor, [
    { hint: "Package stage" },
    ...PKG_STAGES.map(([k, l]) => ({ label: l + (p.stage === k ? "  ✓" : ""), icon: k === "live" ? "check" : k === "rolled_back" ? "back" : "package",
      onClick: () => setStage(p, k) })),
  ]);
}

// ------------------------------------------------------------------ package actions
// Shared by the package screen's header and the right-click menu on a package card (Packages list).
const PKG_KIND_OPTS = [["release", "Release package (stage, checklist, dependency report)"], ["list", "Tracking list (shows when each issue was added)"]];
const STAGE_FLOW = ["planning", "test", "preprod", "deploying", "live"];  // the usual way forward ("Rolled back" is apart)
function nextStage(p) {
  if (p.stage === "live") return null;
  const n = STAGE_FLOW.indexOf(p.stage);
  return n < 0 ? "planning" : STAGE_FLOW[n + 1];  // not set / rolled back: start again from Planning
}
async function setStage(p, k) {
  const l = stageInfo(k)[1];
  const c = p.checklist;
  if ((k === "deploying" || k === "live") && c && c.open) {
    const left = c.items.filter((x) => x.state === "open").map((x) => x.title).join("; ");
    if (!(await confirmDialog(`${c.open} checklist item${c.open === 1 ? " is" : "s are"} still open: ${left}. Move "${p.name}" to ${l} anyway?`, `Move to ${l}`))) return;
  }
  try { await api(`/api/packages/${p.id}`, { method: "PATCH", body: { stage: k } }); toast(`"${p.name}" is now: ${l}`); await refreshState(); } catch (e) { fail(e); }
}
async function editPackage(p) {
  const v = await formModal({
    title: p.kind === "list" ? "Edit tracking list" : "Edit package",
    fields: [
      { name: "name", label: "Name", value: p.name },
      { name: "kind", label: "Kind", type: "select", options: PKG_KIND_OPTS, value: p.kind || "release" },
      { name: "project_id", label: "Project", type: "select", value: p.project_id ? String(p.project_id) : "",
        options: [...projectOptions(), ...(p.project_id && !(S.projects || []).some((x) => x.id === p.project_id) && p.project_name ? [[String(p.project_id), p.project_name + " (archived)"]] : []), [NEW_PROJECT, "+ New project…"]] },
      { name: "target_date", label: "Target date", type: "date", value: p.target_date },
      { name: "description", label: "Description", type: "textarea", value: p.description },
    ], ok: "Save",
  });
  if (!v) return;
  try {
    if (!(await pickProjectId(v))) return;
    await api(`/api/packages/${p.id}`, { method: "PATCH", body: v });
    await refreshState();
  } catch (e) { fail(e); }
}
async function setPackageProject(p, id) {
  try {
    await api(`/api/packages/${p.id}`, { method: "PATCH", body: { project_id: id } });
    const name = id ? ((S.projects || []).find((x) => String(x.id) === String(id)) || {}).name : "";
    toast(name ? `"${p.name}" is now in project ${name}` : `"${p.name}" has no project now`);
    await refreshState();
  } catch (e) { fail(e); }
}
async function togglePackage(p) {
  try {
    await api(`/api/packages/${p.id}`, { method: "PATCH", body: { status: p.status === "open" ? "closed" : "open" } });
    toast(p.status === "open" ? `"${p.name}" moved to history` : `"${p.name}" is active again`);
    await refreshState();
  } catch (e) { fail(e); }
}
async function deletePackage(p) {
  if (!(await confirmDialog(`Delete package "${p.name}"? Issues, notes, effort and test cases are not deleted; only the package is removed.`, "Delete package"))) return;
  try { await api(`/api/packages/${p.id}`, { method: "DELETE" }); if (S.pkgId === p.id) S.pkgId = null; await reloadAll(); } catch (e) { fail(e); }
}
async function addKeysToPackage(p, text) {
  const keys = String(text || "").toUpperCase().split(/[\s,;]+/).filter(Boolean);
  if (!keys.length) return;
  const known = new Set(S.issues.map((i) => i.key));
  const unknown = keys.filter((k) => !known.has(k) && !isLocal(k));
  try {
    if (unknown.length) await api("/api/issues/fetch", { method: "POST", body: { keys: unknown } });
    const r = await api(`/api/packages/${p.id}/items`, { method: "POST", body: { keys } });
    toast(`${r.added} issue${r.added === 1 ? "" : "s"} added to "${p.name}"`);
    await refreshKeys(keys);
  } catch (e) { fail(e); }
}
async function addCheckItem(p) {
  const v = await formModal({ title: "Add checklist item", text: `Release checklist of "${p.name}".`,
    fields: [{ name: "title", label: "Item", placeholder: "e.g. Deployment steps sent to the ops team" }], ok: "Add" });
  if (!v || !v.title.trim()) return;
  try { S.packages = (await api(`/api/packages/${p.id}/checks`, { method: "POST", body: { title: v.title.trim() } })).packages; toast("Checklist item added"); render(); } catch (e) { fail(e); }
}
async function setCheck(p, x, state) {
  try { S.packages = (await api(`/api/checks/${x.id}`, { method: "PATCH", body: { state } })).packages; toast(`"${x.title}": ${CHECK_WORD[state]}`); render(); } catch (e) { fail(e); }
}

// one part of the package's dependency report, edited in a dialog (only that part is sent; the rest stays)
const DEP_FORMS = {
  conf: ["Configuration changes", (r) => [
    { name: "conf", label: "Configuration changes", type: "textarea", value: r.conf, placeholder: "e.g. application.yml (TEST + PROD): app.notification.login-timeout.enabled = true" },
    { name: "conf_none", label: "No config change", type: "checkbox", value: r.conf_none }]],
  db: ["DB script and rollback", (r) => [
    { name: "db_script", label: "DB script", type: "textarea", value: r.db_script, placeholder: "Paste the script, or where it is (e.g. Bitbucket path)", mono: true },
    { name: "rollback", label: "Rollback script", type: "textarea", value: r.rollback, placeholder: "How the DB change is taken back", mono: true },
    { name: "db_none", label: "No DB change", type: "checkbox", value: r.db_none }]],
  impact: ["Impact analysis", (r) => [
    { name: "impact", label: "Impact analysis", type: "textarea", value: r.impact, placeholder: "Which screens, flows and integrations are affected; what the tester should check" }]],
};
async function editDeps(p, part) {
  let r;
  try { r = (await api(`/api/packages/${p.id}`)).package.release || {}; } catch (e) { return fail(e); }
  const [title, fields] = DEP_FORMS[part];
  const v = await formModal({ title: `${title} · ${p.name}`, text: "Part of the package's dependency report. Saved here only; nothing is sent to Jira.",
    fields: fields(r), ok: "Save", wide: true });
  if (!v) return;
  try {
    const res = await api(`/api/packages/${p.id}/release`, { method: "PUT", body: v });
    S.packages = res.packages;
    const rel = res.release;
    if ((rel.db_script || "").trim() && !(rel.rollback || "").trim()) toast(`${title} saved. There is a DB script but no rollback script.`, true);
    else toast(`${title} saved`);
    render();
  } catch (e) { fail(e); }
}

// right-click on a package card: everything that otherwise needs opening the package
function packageCardMenu(ev, p) {
  const at = pointAnchor(ev.clientX, ev.clientY);
  const nx = nextStage(p);
  const d = p.deps || {};
  const mark = (k) => (d[k] === "yes" || d[k] === "none" ? "✓" : d[k] === "half" ? "rollback missing" : "missing");
  const openChecks = (p.checklist ? p.checklist.items : []).filter((x) => x.kind !== "auto" && x.state === "open");
  const open = (tab) => { S.pkgId = p.id; S.pkgFilter = "all"; S.pkgTab = tab; renderPackages(); };
  const report = (q) => openExternal(withKey(`/report/package/${p.id}${q || ""}`));
  const isList = p.kind === "list";
  showMenu(at, [
    { hint: isList ? `${p.name} · tracking list` : `${p.name} · ${stageInfo(p.stage)[1]}` },
    { label: isList ? "Open list" : "Open package", icon: isList ? "list" : "package", onClick: () => open("items") },
    "sep",
    ...(isList ? [] : [
      ...(nx ? [{ label: `Move forward: ${stageInfo(nx)[1]}`, icon: nx === "live" ? "check" : "chev-right", onClick: () => setStage(p, nx) }] : []),
      { label: "Set stage", icon: "package", right: "›", onClick: () => stageMenu(at, p) },
    ]),
    { label: "Project", icon: "board", right: `${p.project_name || "none"} ›`, onClick: () => showMenu(at, [
      { hint: "Package project" },
      { label: "No project" + (!p.project_id ? "  ✓" : ""), icon: "none", onClick: () => setPackageProject(p, "") },
      ...(S.projects || []).filter((x) => !x.archived).map((x) => ({ label: x.name + (p.project_id === x.id ? "  ✓" : ""), icon: "board", onClick: () => setPackageProject(p, String(x.id)) })),
      "sep",
      { label: "New project…", icon: "plus", onClick: async () => {
        const v = { project_id: NEW_PROJECT };
        try { if (await pickProjectId(v)) setPackageProject(p, v.project_id); } catch (e) { fail(e); }
      } },
    ]) },
    "sep",
    ...(isList ? [] : [
      { label: "Configuration…", icon: "settings", right: mark("conf"), onClick: () => editDeps(p, "conf") },
      { label: "DB script and rollback…", icon: "file", right: mark("db"), onClick: () => editDeps(p, "db") },
      { label: "Impact analysis…", icon: "alert", right: mark("impact"), onClick: () => editDeps(p, "impact") },
      "sep",
      { label: "Checklist", icon: "check", right: p.checklist ? (p.checklist.ready ? "ready ›" : `${p.checklist.open} open ›`) : "›", onClick: () => showMenu(at, [
        { hint: openChecks.length ? "Tick an item as done" : "No open item you tick yourself" },
        ...openChecks.map((x) => ({ label: x.title, icon: "check", onClick: () => setCheck(p, x, "done") })),
        ...(openChecks.length ? ["sep"] : []),
        { label: "Add checklist item…", icon: "plus", onClick: () => addCheckItem(p) },
        { label: "Open the checklist", icon: "list", onClick: () => open("checks") },
      ]) },
    ]),
    { label: "Add issues by key…", icon: "plus", onClick: async () => {
      const v = await formModal({ title: `Add issues to "${p.name}"`, fields: [{ name: "keys", label: "Jira keys", placeholder: "DEMO-7160, APP-245" }], ok: "Add" });
      if (v) addKeysToPackage(p, v.keys);
    } },
    "sep",
    { label: "Report", icon: "file", onClick: () => report() },
    { label: "Report with notes", icon: "note", onClick: () => report("?notes=1") },
    { label: "PDF", icon: "download", onClick: () => openExternal(withKey(`/export/package/${p.id}.pdf`)) },
    { label: "PDF with notes", icon: "download", onClick: () => openExternal(withKey(`/export/package/${p.id}.pdf?notes=1`)) },
    { label: "Excel (CSV)", icon: "download", onClick: () => openExternal(withKey(`/export/package/${p.id}.csv`)) },
    "sep",
    { label: "Edit…", icon: "edit", onClick: () => editPackage(p) },
    { label: p.status === "open" ? "Move to history (close)" : "Back from history (reopen)", icon: "archive", onClick: () => togglePackage(p) },
    { label: isList ? "Delete list…" : "Delete package…", icon: "trash", onClick: () => deletePackage(p) },
  ]);
}

async function newLocalItem(p) {
  const o = S.localOpts || {};
  const v = await formModal({
    title: "New item (not in Jira)",
    text: `An item of your own, added to "${p.name}". It is kept only in Radar (key LOCAL-n); nothing is sent to Jira.`,
    fields: [
      { name: "summary", label: "Summary", placeholder: "e.g. Parameter change for the login timeout alert" },
      { name: "type", label: "Type", type: "select", options: o.types || ["Task", "Bug"], value: "Task" },
      { name: "system", label: "System (optional)", placeholder: (o.systems || []).join(", ") },
      { name: "description", label: "Description (optional)", type: "textarea" },
    ],
    ok: "Add to package",
  });
  if (!v) return;
  try {
    const r = await api(`/api/packages/${p.id}/local`, { method: "POST", body: v });
    S.packages = r.packages;
    toast(`${r.key} added to "${p.name}"`);
    await refreshKeys([r.key]);
    openIssue(r.key);
  } catch (e) { fail(e); }
}

async function editLocalItem(i) {
  const o = S.localOpts || {};
  const v = await formModal({
    title: `Edit ${i.key}`,
    fields: [
      { name: "summary", label: "Summary", value: i.summary },
      { name: "type", label: "Type", type: "select", options: o.types || ["Task", "Bug"], value: i.type },
      { name: "status", label: "Status", type: "select", options: o.statuses || ["Open", "Closed"], value: i.status },
      { name: "system", label: "System", value: i.system || "" },
      { name: "description", label: "Description", type: "textarea", value: i.description || "" },
    ],
    ok: "Save",
  });
  if (!v) return;
  try { await api(`/api/local/${encodeURIComponent(i.key)}`, { method: "PATCH", body: v }); await refreshKeys([i.key]); refreshDrawer(); } catch (e) { fail(e); }
}

function renderPackages() {
  if (S.pkgId) return renderPackageDetail();
  $("#pkgDetail").classList.add("hidden");
  const list = $("#pkgList");
  list.classList.remove("hidden");
  if (!S.packages.length) {
    list.innerHTML = `<div class="empty"><h3>No packages yet</h3><div>Open a package such as "5 December Release", "Partner Sprint 2" or "Java 21 migration";<br>then select issues on the Issues screen and add them to the package.</div>
      <button class="btn primary" id="pEmptyNew">${icon("plus")}New package</button></div>`;
    $("#pEmptyNew").onclick = () => newPackage([]);
    return;
  }
  const card = (p) => `<div class="pkg-card ${p.status}" data-p="${p.id}">
    <h3>${icon("package")}${esc(p.name)}${p.status === "closed" ? ` <span class="badge c-gray">Closed</span>` : ""}
      ${p.target_date ? `<span class="badge c-blue" style="margin-left:auto">${fmtDate(p.target_date)}</span>` : ""}</h3>
    <div class="row-gap">${stageBadge(p)}${projectBadge(p)}<span class="legend">${jiraRollup(S.issues.filter((i) => i.packages.includes(p.id)))}</span></div>
    ${p.description ? `<div class="desc">${esc(p.description)}</div>` : ""}
    <div class="kpis">
      <div class="kpi"><b>${p.items}</b><span>issues · ${p.done} done</span></div>
      <div class="kpi"><b>${days(p.days) || 0}</b><span>man-days</span></div>
      <div class="kpi"><b style="color:${p.effort.missing ? "var(--bad)" : "inherit"}">${p.effort.missing}</b><span>effort not given</span></div>
      <div class="kpi"><b>${p.effort.unknown}</b><span>effort unknown</span></div>
    </div>
    ${testBar(p.tests)}
    <div class="legend"><span>Checklist: <span style="color:${checkColor(p.checklist)}">${checkSummary(p.checklist)}</span></span><span title="${esc(depsWhy(p.deps))}">Dependency report: <span style="color:${depsColor(p.deps)}">${depsWord(p.deps)} ${depsOk(p.deps)}/3</span></span>${pkgFu(p) ? `<span title="Things you are still waiting on for the package's issues (Follow-ups)">Follow-ups: <span style="color:var(--warn)">${pkgFu(p)} open</span></span>` : ""}</div>
  </div>`;
  // project filter: only the projects that have packages, plus "No project" when some have none
  const used = new Map();
  S.packages.forEach((p) => { if (p.project_id && p.project_name) used.set(String(p.project_id), p.project_name); });
  const noProject = S.packages.some((p) => !p.project_name);
  if (S.pkgProject && S.pkgProject !== "none" && !used.has(S.pkgProject)) S.pkgProject = "";
  const inProject = (p) => !S.pkgProject || (S.pkgProject === "none" ? !p.project_name : String(p.project_id) === S.pkgProject);
  const shown = S.packages.filter(inProject);
  const chips = used.size ? `<div class="chips" id="pProject" style="margin-bottom:12px">${[["", "All projects", S.packages.length],
    ...[...used].map(([id, name]) => [id, name, S.packages.filter((p) => String(p.project_id) === id).length]),
    ...(noProject ? [["none", "No project", S.packages.filter((p) => !p.project_name).length]] : [])]
    .map(([v, l, n]) => `<button data-v="${esc(v)}" class="${(S.pkgProject || "") === v ? "active" : ""}">${esc(l)}<span class="n">${n}</span></button>`).join("")}</div>` : "";
  // the project's history: packages you closed yourself ("Move to history"); live ones stay as cards until then
  const past = (p) => p.status === "closed";
  const active = shown.filter((p) => !past(p) && p.kind !== "list");
  const lists = shown.filter((p) => !past(p) && p.kind === "list");
  // a tracking list is a compact row, not a release card: name, size, what came in this week, open in Jira
  const listRow = (p) => {
    const its = S.issues.filter((i) => i.packages.includes(p.id));
    const fresh = Object.values(p.added || {}).filter((d) => daysSince(d) < 7).length;
    const open = its.filter((i) => effStatus(i).cat !== "done").length;
    return `<div class="pkg-row pkg-list" data-p="${p.id}">${icon("list")}<b class="grow">${esc(p.name)}</b>
      ${S.pkgProject ? "" : projectBadge(p)}
      ${fresh ? `<span class="badge c-blue" title="Added in the last 7 days">${fresh} new this week</span>` : ""}
      <span class="muted small">${p.items} issue${p.items === 1 ? "" : "s"} · ${open} not done in Jira</span></div>`;
  };
  const history = shown.filter(past).sort((a, b) => String(b.stage_updated || b.created || "").localeCompare(String(a.stage_updated || a.created || "")));
  const projName = !S.pkgProject ? "" : S.pkgProject === "none" ? "No project" : used.get(S.pkgProject) || "";
  const row = (p) => `<div class="pkg-row" data-p="${p.id}">${icon(p.kind === "list" ? "list" : "package")}<b class="grow">${esc(p.name)}</b>
    ${S.pkgProject ? "" : projectBadge(p)}${p.kind === "list" ? `<span class="badge c-gray">Tracking list</span>` : stageBadge(p)}${p.status === "closed" ? `<span class="badge c-gray">Closed</span>` : ""}
    <span class="muted small">${p.items} issue${p.items === 1 ? "" : "s"}</span>
    <span class="muted small pkg-date" title="${p.stage_updated ? "Stage set on this day" : "Created"}">${esc(fmtDate(p.stage_updated || p.created))}</span></div>`;
  const tip = !used.size && S.packages.length ? `<div class="muted small" style="margin-bottom:12px">Give packages a project (right-click › Project, or Edit) to filter them by project, e.g. CRM.</div>` : "";
  list.innerHTML = chips + tip
    + (lists.length ? `<div class="section-title">Tracking lists<span class="n">${lists.length}</span></div>
      <div class="pkg-hist" style="margin-bottom:18px">${lists.map(listRow).join("")}</div>` : "")
    + (active.length ? `<div class="pkg-grid">${active.map(card).join("")}</div>` : `<div class="muted small">No active package${projName ? " in " + esc(projName) : ""}.</div>`)
    + (history.length ? `<div class="section-title">${projName ? esc(projName) + " · " : ""}History<span class="n">${history.length}</span></div>
      <div class="pkg-hist">${history.map(row).join("")}</div>` : "");
  $$("#pProject button", list).forEach((b) => b.onclick = () => { S.pkgProject = b.dataset.v; store.set("pkgProject", S.pkgProject); renderPackages(); });
  $$(".pkg-card, .pkg-row", list).forEach((c) => {
    c.onclick = () => { S.pkgId = +c.dataset.p; S.pkgFilter = "all"; S.pkgTab = "items"; renderPackages(); };
    c.oncontextmenu = (ev) => { ev.preventDefault(); const p = pkgById(+c.dataset.p); if (p) packageCardMenu(ev, p); };
  });
}

// open follow-ups on a package's issues
function pkgFu(p) { return fuDistinct(S.issues.filter((i) => i.packages.includes(p.id))); }

async function newPackage(keys, after, kind = "release") {
  const v = await formModal({
    title: kind === "list" ? "New tracking list" : "New package",
    fields: [
      { name: "name", label: "Name", placeholder: kind === "list" ? "e.g. Work I took on" : "e.g. 5 December Release" },
      { name: "kind", label: "Kind", type: "select", options: PKG_KIND_OPTS, value: kind },
      { name: "project_id", label: "Project", type: "select", options: [...projectOptions(), [NEW_PROJECT, "+ New project…"]], value: S.pkgProject && S.pkgProject !== "none" ? S.pkgProject : "" },
      { name: "target_date", label: "Target date (optional)", type: "date" },
      { name: "description", label: "Description (optional)", type: "textarea" },
    ],
    ok: keys.length ? `Create and add ${keys.length} issue${keys.length === 1 ? "" : "s"}` : "Create",
  });
  if (!v) return;
  try {
    if (!(await pickProjectId(v))) return;
    const r = await api("/api/packages", { method: "POST", body: { ...v, keys } });
    S.packages = r.packages;
    toast(`Package "${v.name}" created`);
    after && after();
    if (S.view === "packages") { S.pkgId = r.id; }
    await refreshKeys(keys);
  } catch (e) { fail(e); }
}

function renderPackageDetail() {
  const p = pkgById(S.pkgId);
  if (!p) { S.pkgId = null; return renderPackages(); }
  $("#pkgList").classList.add("hidden");
  const box = $("#pkgDetail");
  box.classList.remove("hidden");
  const byKey = new Map(S.issues.map((i) => [i.key, i]));
  const items = S.issues.filter((i) => i.packages.includes(p.id));
  const isList = p.kind === "list";
  const added = isList ? p.added || {} : null;
  if (isList && (S.pkgTab === "deps" || S.pkgTab === "checks" || S.pkgTab === "code")) S.pkgTab = "items";
  const flt = {
    all: () => true,
    new7: (i) => !!added && !!added[i.key] && daysSince(added[i.key]) < 7,
    nodone: (i) => effStatus(i).cat !== "done",
    effort: (i) => i.effort.state === "missing" || i.effort.state === "unknown",
    failing: (i) => (i.tests.fail || 0) + (i.tests.blocked || 0) > 0,
    notest: (i) => !Object.values(i.tests).some(Boolean),
    ahead: (i) => !!aheadInfo(i),
    fu: (i) => fuOpen(i.key) > 0,
  };
  const fcount = (k) => items.filter(flt[k]).length;
  const fuTotal = fuDistinct(items);
  if (!isList && S.pkgFilter === "new7") S.pkgFilter = "all";
  const list = isList ? sortIssues(items.filter(flt[S.pkgFilter] || flt.all), S.listSort, added)
    : sortIssues(items.filter(flt[S.pkgFilter] || flt.all));
  const depsView = S.pkgTab === "deps";
  const checkView = S.pkgTab === "checks";
  const codeView = S.pkgTab === "code";
  const itemsView = !depsView && !checkView && !codeView;
  const c = p.checklist;
  const t = p.tests;
  box.innerHTML = `
    <div class="pkg-head">
      <button class="icon-btn" id="pBack" title="Back to packages">${icon("back")}</button>
      <div class="grow">
        <h2>${esc(p.name)} ${p.status === "closed" ? `<span class="badge c-gray">Closed</span>` : ""}</h2>
        <div class="row-gap" style="margin:4px 0">
          ${isList ? `<span class="badge c-gray">${icon("list")}Tracking list</span>` : `<button class="btn small-btn" id="pStage" title="Where the package stands (you set it): planning, test, preprod, deployment steps, live">${stageBadge(p)}${icon("chev-down")}</button>
          ${p.stage_updated ? `<span class="muted small">since ${esc(fmtDate(p.stage_updated))}</span>` : ""}`}
          ${projectBadge(p)}
          <span class="legend">${jiraRollup(items)}</span>
        </div>
        <div class="muted small">${p.target_date ? "Target date: " + fmtDate(p.target_date) + " · " : ""}${esc(p.description || "")}</div>
      </div>
      <div class="row-gap">
        <a class="btn" href="${esc(withKey(`/report/package/${p.id}`))}" target="_blank" title="Opens in the browser; you can save it as PDF via Print">${icon("file")}Report</a>
        <a class="btn" href="${esc(withKey(`/report/package/${p.id}?notes=1`))}" target="_blank" title="Your notes are included in the report too (internal use)">${icon("note")}Report with notes</a>
        <button class="btn" id="pPdf" title="Download the report as a PDF file (made on this PC; nothing is sent anywhere)">${icon("download")}PDF</button>
        <a class="btn" href="${esc(withKey(`/export/package/${p.id}.csv`))}" target="_blank">${icon("download")}Excel (CSV)</a>
        <button class="btn" id="pEdit">${icon("edit")}Edit</button>
        <button class="btn" id="pToggle">${p.status === "open" ? "Move to history" : "Reopen"}</button>
        <button class="icon-btn" id="pDel" title="${isList ? "Delete list" : "Delete package"}">${icon("trash")}</button>
      </div>
    </div>
    ${isList ? `<div class="pkg-stats">
      <div class="stat"><span>Issues</span><b>${p.items}</b><span>${p.done} done in Jira</span></div>
      <div class="stat"><span>Added this week</span><b id="pNewWord" class="click" style="color:${fcount("new7") ? "var(--accent)" : "inherit"}" title="Show the issues added in the last 7 days">${fcount("new7")}</b><span>in the last 7 days</span></div>
      <div class="stat"><span>Not done in Jira</span><b>${fcount("nodone")}</b><span>${jiraRollup(items) || "&nbsp;"}</span></div>
      <div class="stat"><span>Total effort</span><b>${days(p.days) || 0} md</b><span>${p.effort.given} given · ${p.effort.missing + p.effort.unknown} missing</span></div>
      <div class="stat"><span>Test cases</span><b>${t.pass + t.fail + t.blocked + t.todo}</b>${testBar(t)}</div>
    </div>` : `<div class="pkg-stats">
      <div class="stat"><span>Issues</span><b>${p.items}</b><span>${p.done} done in Jira</span></div>
      <div class="stat"><span>Total effort</span><b>${days(p.days) || 0} md</b><span>${p.effort.given} given · ${p.effort.partial} partial</span></div>
      <div class="stat"><span>Effort missing</span><b style="color:${p.effort.missing ? "var(--bad)" : "inherit"}">${p.effort.missing + p.effort.unknown}</b><span>${p.effort.missing} not given · ${p.effort.unknown} unknown</span></div>
      <div class="stat"><span>Test cases</span><b>${t.pass + t.fail + t.blocked + t.todo}</b>${testBar(t)}</div>
      <div class="stat"><span>Release checklist</span><b id="pCheckWord" class="click" style="color:${checkColor(c)}" title="Open the release checklist">${checkSummary(c)}</b><span>${c.total - c.open} / ${c.total} done or not needed</span></div>
      <div class="stat"><span>Dependency report</span><b id="pDepsWord" class="click" style="color:${depsColor(p.deps)}" title="Open the package's dependency report">${depsWord(p.deps)}</b><span id="pDepsWhy" title="${esc(depsWhy(p.deps))}">${depsOk(p.deps)} / 3 parts settled</span></div>
      <div class="stat"><span>Follow-ups</span><b id="pFuWord" class="click" style="color:${fuTotal ? "var(--warn)" : "inherit"}" title="Show the issues you are still waiting on someone for">${fuTotal}</b><span>${fuTotal ? `open on ${fcount("fu")} issue${fcount("fu") === 1 ? "" : "s"}` : "nothing open"}</span></div>
    </div>`}
    <div class="toolbar">
      ${isList ? "" : `<div class="chips" id="pTab"><button data-v="items" class="${itemsView ? "active" : ""}">${icon("list")}Issues<span class="n">${items.length}</span></button><button data-v="checks" class="${checkView ? "active" : ""}" title="What must be settled before the release: Jira, tests, dependency report, security scan check and your own items">${icon("check")}Checklist<span class="n" style="color:${checkColor(c)}">${c.ready ? "✓" : c.open}</span></button><button data-v="deps" class="${depsView ? "active" : ""}" title="Configuration, DB script and rollback, impact analysis: one block for the package">${icon("file")}Dependency report<span id="pDepsMark">${depTabMark(p.deps)}</span></button><button data-v="code" class="${codeView ? "active" : ""}" title="Where each issue is in the code (local git, read-only) and your / the AI agent's code check notes">${icon("search")}Code check</button></div>`}
      ${!itemsView ? "" : `<div class="chips" id="pFilter">${(isList ? [["all", "All"], ["new7", "Added this week"], ["nodone", "Not done in Jira"], ["effort", "Effort missing"], ["notest", "No test cases"], ["ahead", "Jira status behind"]]
        : [["all", "All"], ["nodone", "Not done in Jira"], ["effort", "Effort missing"], ["failing", "Failed / blocked tests"], ["notest", "No test cases"], ["ahead", "Jira status behind"], ["fu", "Open follow-ups"]])
        .map(([k, l]) => `<button data-v="${k}" class="${S.pkgFilter === k ? "active" : ""}">${l}<span class="n">${fcount(k)}</span></button>`).join("")}</div>
      <span class="grow"></span>
      <input id="pAddKeys" placeholder="Add by key: DEMO-7160, APP-245" style="width:280px">
      <button class="btn" id="pAddBtn">${icon("plus")}Add</button>
      <button class="btn" id="pAddLocal" title="An item that is not in Jira (kept only in Radar)">${icon("plus")}Item not in Jira</button>`}
    </div>
    ${codeView ? `<div id="pCode" class="pkg-code"><div class="muted small">Loading…</div></div>` : checkView ? `<div id="pChecks" class="pkg-checks">${checklistHtml(c)}</div>` : depsView ? `<div id="pDeps" class="pkg-deps"><div class="muted small">Loading…</div></div>` : `
    <div class="table-wrap"><table class="grid" id="pkgTable"></table></div>
    ${items.length ? "" : `<div class="empty"><h3>${isList ? "List is empty" : "Package is empty"}</h3><div>Select issues on the Issues screen and use <b>Add to package</b>, type keys above, or add an <b>item not in Jira</b>.</div></div>`}`}`;
  $("#pBack").onclick = () => { S.pkgId = null; renderPackages(); };
  $$("#pTab button").forEach((b) => b.onclick = () => { S.pkgTab = b.dataset.v; renderPackageDetail(); });
  if (isList) $("#pNewWord").onclick = () => { S.pkgFilter = "new7"; renderPackageDetail(); };
  else {
    $("#pDepsWord").onclick = () => { S.pkgTab = "deps"; renderPackageDetail(); };
    $("#pCheckWord").onclick = () => { S.pkgTab = "checks"; renderPackageDetail(); };
    $("#pFuWord").onclick = () => { S.pkgTab = "items"; S.pkgFilter = "fu"; renderPackageDetail(); };
  }
  bindPackageHead(p);
  if (depsView) return loadPackageDeps(p);
  if (checkView) return bindChecklist(p);
  if (codeView) return window.Code ? window.Code.packageView(p, $("#pCode")) : undefined;
  const table = $("#pkgTable");
  const own = isList ? { sort: S.listSort, onSort: (v) => { S.listSort = v; store.set("listSort", v); } } : {};
  table.innerHTML = tableHead({ noSelect: true, remove: true, added, ...own }) + "<tbody>" + list.map((i) => issueRow(i, { noSelect: true, remove: true, hidePackages: true, added })).join("") + "</tbody>";
  if (!items.length) table.parentElement.classList.add("hidden");
  bindTable(table, list, {
    ...own,
    rerender: renderPackageDetail,
    onRemove: async (k) => {
      try { await api(`/api/packages/${p.id}/items/remove`, { method: "POST", body: { keys: [k] } }); toast(`${k} removed from the ${isList ? "list" : "package"}`); await refreshKeys([k]); } catch (e) { fail(e); }
    },
  });
  $$("#pFilter button").forEach((b) => b.onclick = () => { S.pkgFilter = b.dataset.v; renderPackageDetail(); });
  const addKeys = () => addKeysToPackage(p, $("#pAddKeys").value);
  $("#pAddBtn").onclick = addKeys;
  $("#pAddLocal").onclick = () => newLocalItem(p);
  $("#pAddKeys").onkeydown = (ev) => { if (ev.key === "Enter") addKeys(); };
}

// header buttons of the package screen (both the Issues and the Dependency report view)
function bindPackageHead(p) {
  if ($("#pStage")) $("#pStage").onclick = (ev) => stageMenu(ev.currentTarget, p);  // tracking lists have no stage
  $("#pEdit").onclick = () => editPackage(p);
  $("#pPdf").onclick = (ev) => showMenu(ev.currentTarget, [
    { hint: "Report as PDF" },
    { label: "PDF", icon: "download", onClick: () => openExternal(withKey(`/export/package/${p.id}.pdf`)) },
    { label: "PDF with notes", icon: "note", onClick: () => openExternal(withKey(`/export/package/${p.id}.pdf?notes=1`)) },
  ]);
  $("#pToggle").onclick = () => togglePackage(p);
  $("#pDel").onclick = () => deletePackage(p);
}

// the release checklist view: automatic rows link to where they are fixed; hand-ticked rows have a state and a note
function checklistHtml(c) {
  const row = (x) => {
    const mark = x.state === "done" ? `<span class="ck ok">${icon("check")}</span>` : x.state === "na" ? `<span class="ck na">–</span>` : `<span class="ck open"></span>`;
    if (x.kind === "auto") {
      return `<div class="ck-row ${x.state}" data-auto="${esc(x.id)}">${mark}<div class="grow"><div class="ck-t">${esc(x.title)}</div>
        ${x.detail ? `<div class="muted small">${esc(x.detail)}</div>` : ""}</div><span class="badge c-gray" title="Radar works this out from the package's data">Automatic</span>
        <button class="btn small-btn ghost ck-go">Show</button></div>`;
    }
    return `<div class="ck-row ${x.state}" data-c="${x.id}">${mark}<div class="grow"><div class="ck-t">${esc(x.title)}</div>
      <input class="ck-note" value="${esc(x.note || "")}" placeholder="Note (e.g. who checked it, when)">
      ${x.updated ? `<div class="muted small">Last change: ${esc(fmtDateTime(x.updated))}</div>` : ""}</div>
      <div class="seg ck-state">${Object.entries(CHECK_WORD).map(([k, l]) => `<button data-s="${k}" class="${x.state === k ? "on" : ""}">${l}</button>`).join("")}</div>
      ${x.code ? `<span style="width:30px"></span>` : `<button class="icon-btn ck-del" title="Delete this item">${icon("trash")}</button>`}</div>`;
  };
  return `<p class="muted small" style="margin:0 0 8px">${c.ready ? "Everything is settled: the package is ready for the release." : `${c.open} item${c.open === 1 ? "" : "s"} still open.`}
      Automatic rows follow the package's data; tick the others yourself. Saved here only; nothing is sent to Jira.</p>
    <div class="ck-list">${c.items.map(row).join("")}</div>
    <div class="row-gap" style="margin-top:10px"><input id="ckNew" placeholder="Add your own item, e.g. Deployment steps sent to the ops team" style="flex:1;max-width:520px"><button class="btn" id="ckAdd">${icon("plus")}Add</button></div>`;
}

function bindChecklist(p) {
  const box = $("#pChecks");
  const after = (r) => { S.packages = r.packages; renderPackageDetail(); };
  const target = { tests: ["items", "failing"], conf: ["deps"], db: ["deps"], impact: ["deps"] };
  $$("[data-auto]", box).forEach((el) => $(".ck-go", el).onclick = () => {
    const [tab, f] = target[el.dataset.auto] || ["items"];
    S.pkgTab = tab; if (f) S.pkgFilter = f;
    renderPackageDetail();
  });
  $$("[data-c]", box).forEach((el) => {
    const id = el.dataset.c;
    $$(".ck-state button", el).forEach((b) => b.onclick = async () => {
      try { after(await api(`/api/checks/${id}`, { method: "PATCH", body: { state: b.dataset.s, note: $(".ck-note", el).value } })); } catch (e) { fail(e); }
    });
    $(".ck-note", el).onchange = async (ev) => {
      try { S.packages = (await api(`/api/checks/${id}`, { method: "PATCH", body: { note: ev.target.value } })).packages; toast("Note saved"); } catch (e) { fail(e); }
    };
    const del = $(".ck-del", el);
    if (del) del.onclick = async () => {
      if (!(await confirmDialog(`Delete the checklist item "${$(".ck-t", el).textContent}"?`, "Delete"))) return;
      try { after(await api(`/api/checks/${id}`, { method: "DELETE" })); } catch (e) { fail(e); }
    };
  });
  const add = async () => {
    const title = $("#ckNew").value.trim();
    if (!title) return;
    try { after(await api(`/api/packages/${p.id}/checks`, { method: "POST", body: { title } })); setTimeout(() => $("#ckNew") && $("#ckNew").focus(), 30); } catch (e) { fail(e); }
  };
  $("#ckAdd").onclick = add;
  $("#ckNew").onkeydown = (ev) => { if (ev.key === "Enter") add(); };
}

// the package's dependency report: texts are fetched only when the view opens (the package list carries the summary)
let depsSeq = 0;
async function loadPackageDeps(p) {
  const seq = ++depsSeq;
  let release;
  try { release = (await api(`/api/packages/${p.id}`)).package.release; } catch (e) { return fail(e); }
  const box = $("#pDeps");
  if (seq !== depsSeq || !box || S.pkgId !== p.id || S.pkgTab !== "deps") return;  // the user moved on meanwhile
  box.innerHTML = releasePane(release);
  const relBody = () => ({ conf: $("#rConf").value, conf_none: $("#rConfNone").checked, db_script: $("#rDb").value,
    rollback: $("#rRb").value, db_none: $("#rDbNone").checked, impact: $("#rImpact").value });
  const save = async () => {
    try {
      const r = await api(`/api/packages/${p.id}/release`, { method: "PUT", body: relBody() });
      S.packages = r.packages;
      flash($("#rSaved"));
      // only the summary bits are refreshed in place, so typing is not interrupted
      const d = r.release.summary;
      const w = $("#pDepsWord");
      if (w) { w.textContent = depsWord(d); w.style.color = depsColor(d); }
      const why = $("#pDepsWhy");
      if (why) { why.textContent = `${depsOk(d)} / 3 parts settled`; why.title = depsWhy(d); }
      const m = $("#pDepsMark");
      if (m) m.innerHTML = depTabMark(d);
      const warn = $(".dep-warn", box);
      const needWarn = r.release.db_script.trim() && !r.release.rollback.trim();
      if (warn && !needWarn) warn.remove();
      else if (!warn && needWarn) $("#rRb").closest(".field").insertAdjacentHTML("afterend", `<div class="dep-warn">${icon("alert")}There is a DB script but no rollback script.</div>`);
    } catch (e) { fail(e); }
  };
  const soon = autosave(save, 700);
  ["#rConf", "#rDb", "#rRb", "#rImpact"].forEach((id) => $(id).oninput = soon);
  ["#rConfNone", "#rDbNone"].forEach((id) => $(id).onchange = () => { soon(); soon.flush(); });
}

// ------------------------------------------------------------------ settings view
function renderTypes() {
  const hidden = hiddenTypes();
  const counts = {};
  S.issues.forEach((i) => { if (i.type) counts[i.type] = (counts[i.type] || 0) + 1; });
  const types = [...new Set([...Object.keys(counts), ...hidden])].sort((a, b) => a.localeCompare(b, "tr"));
  $("#sTypes").innerHTML = types.length ? types.map((t) => `<label class="switch-row"><input type="checkbox" data-t="${esc(t)}" ${hidden.has(t) ? "" : "checked"}>
      <span class="sw"></span><span class="grow">${esc(t)}</span><span class="muted small">${counts[t] || 0} issues</span></label>`).join("")
    : `<div class="muted small">After a sync, the Jira issue types are listed here.</div>`;
  $$("#sTypes input").forEach((cb) => cb.onchange = async () => {
    const next = new Set(hiddenTypes());
    cb.checked ? next.delete(cb.dataset.t) : next.add(cb.dataset.t);
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { hidden_types: [...next] } })).config; renderNav(); }
    catch (e) { fail(e); cb.checked = !cb.checked; }
  });
}

function renderHidden() {
  const rules = S.cfg.hide_rules || [];
  const field = $("#hrField") ? $("#hrField").value : "status";
  // values to pick from: what the cached issues carry (with counts); a label can also be typed
  const counts = new Map();
  const vals = (i) => (field === "status" ? [i.status] : field === "resolution" ? [i.resolution] : i.jira_labels || []);
  S.issues.forEach((i) => vals(i).forEach((v) => { if (v) counts.set(v, (counts.get(v) || 0) + 1); }));
  const opts = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "tr")).slice(0, 300);
  $("#sHideRules").innerHTML = (rules.length ? `<div class="hide-list">${rules.map((r, n) => `<div class="hide-row"><span class="badge c-gray">${esc(HIDE_FIELD[r.field] || r.field)}</span>
      <span class="muted small">is</span><b class="grow">${esc(r.value)}</b><button class="btn small-btn ghost" data-rule="${n}">${icon("x")}Remove</button></div>`).join("")}</div>`
    : `<div class="muted small" style="margin-bottom:8px">No rule yet. Example: Status is Rejected, Resolution is Won't Do, Jira label is partner.</div>`) + `
    <div class="row-gap hide-add"><select id="hrField">${Object.entries(HIDE_FIELD).map(([k, l]) => `<option value="${k}" ${k === field ? "selected" : ""}>${l}</option>`).join("")}</select>
      <span class="muted small">is</span>
      <input id="hrValue" list="hrList" placeholder="${field === "label" ? "Pick or type a label" : "Pick a value"}" autocomplete="off" style="flex:1;max-width:320px">
      <datalist id="hrList">${opts.map(([v, c]) => `<option value="${esc(v)}" label="${c} issue${c === 1 ? "" : "s"}">`).join("")}</datalist>
      <button class="btn" id="hrAdd">${icon("plus")}Add rule</button></div>`;
  $("#hrField").onchange = renderHidden;
  const saveRules = async (next, msg) => {
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { hide_rules: next } })).config; toast(msg); render(); renderHidden(); } catch (e) { fail(e); }
  };
  const add = () => {
    const v = $("#hrValue").value.trim();
    if (!v) { $("#hrValue").focus(); return; }
    const n = S.issues.filter((i) => ruleHit(i, [{ field, value: v }])).length;
    saveRules(rules.concat({ field, value: v }), `Rule added${n ? ` · ${n} issue${n === 1 ? "" : "s"} hidden` : ""}. Syncs leave these issues out.`);
  };
  $("#hrAdd").onclick = add;
  $("#hrValue").onkeydown = (ev) => { if (ev.key === "Enter") add(); };
  $$("[data-rule]", $("#sHideRules")).forEach((b) => b.onclick = () =>
    saveRules(rules.filter((_, n) => n !== +b.dataset.rule), "Rule removed. The next sync reads everything once to bring those issues back."));

  const hk = S.cfg.hidden_keys || [];
  $("#sHidden").innerHTML = hk.length ? `<div class="hide-list hide-keys">${hk.map((h) => `<div class="hide-row">
      <a href="#" class="hk mono" data-k="${esc(h.key)}" title="Open in Jira">${esc(h.key)}</a><span class="grow hide-sum">${esc(h.summary || "")}</span>
      <span class="muted small">${esc(fmtDate(h.at))}</span><button class="btn small-btn ghost" data-un="${esc(h.key)}">Unhide</button></div>`).join("")}</div>
      <div class="muted small" style="margin-top:6px">${hk.length} hidden issue${hk.length === 1 ? "" : "s"}</div>`
    : `<div class="muted small">No hidden issue. Right-click an issue on Issues or Board › <b>Hide from Radar</b>.</div>`;
  $$("#sHidden .hk").forEach((a) => a.onclick = (ev) => { ev.preventDefault(); openExternal(jiraUrl(a.dataset.k)); });
  $$("#sHidden [data-un]").forEach((b) => b.onclick = async () => { b.disabled = true; await unhideIssues([b.dataset.un]); renderHidden(); });
}

async function renderUsage() {
  const box = $("#sUsage");
  try {
    const u = (await api("/api/usage")).usage;
    const t = u.today;
    const maxDay = Math.max(1, ...u.daily.map((d) => d.calls));
    box.innerHTML = `
      <div class="usage-today"><div><span class="muted small">Today</span><b>${t.calls} requests</b><span class="muted small">${humanSize(t.bytes)}</span></div>
        <div class="usage-split">${t.by_purpose.map((x) => `<span><b>${x.calls}</b> ${esc(x.purpose)}</span>`).join("") || `<span class="muted">No requests yet today.</span>`}</div></div>
      ${t.by_kind.length ? `<div class="muted small" style="margin:6px 0 12px">${t.by_kind.map((x) => `${esc(x.kind)}: ${x.calls}`).join(" · ")}</div>` : ""}
      <div class="usage-cols">
        <div><div class="section-sub">Last 14 days</div>
          ${u.daily.length ? `<table class="mini-table">${u.daily.map((d) => `<tr><td>${fmtDate(d.day)}</td>
            <td class="barcell"><i style="width:${(100 * d.calls / maxDay).toFixed(0)}%"></i></td><td class="num">${d.calls}</td>
            <td class="num muted">${humanSize(d.bytes)}</td>${d.errors ? `<td class="num" style="color:var(--bad)" title="Requests that returned an error">${d.errors} error${d.errors === 1 ? "" : "s"}</td>` : "<td></td>"}</tr>`).join("")}</table>`
            : `<div class="muted small">No records yet.</div>`}</div>
        <div><div class="section-sub">Recent syncs</div>
          ${u.runs.length ? `<table class="mini-table">${u.runs.map((r) => `<tr><td>${fmtDateTime(r.started)}</td>
            <td class="num">${r.calls} requests</td><td class="num muted">${humanSize(r.bytes)}</td><td class="num muted">${r.seconds} s</td>
            <td class="small">${r.error ? `<span style="color:var(--bad)" title="${esc(r.error)}">error</span>` : r.full ? `<span class="badge c-orange" title="The selected day range was re-read from scratch">full</span>` : `${r.items} issues`}</td></tr>`).join("")}</table>`
            : `<div class="muted small">No syncs yet.</div>`}</div>
      </div>`;
  } catch (e) { box.textContent = e.message; }
}

async function renderStorage() {
  try {
    const st = (await api("/api/storage")).storage;
    const mb = (n) => (n / 1048576).toFixed(1) + " MB";
    $("#sStorage").innerHTML = `<div class="kv"><span>Database</span><b>${mb(st.db_bytes)}</b></div>
      <div class="kv"><span>Issues</span><b>${st.issues}</b><span class="muted small">descriptions ${mb(st.description_bytes)}</span></div>
      <div class="kv"><span>Comment cache</span><b>${st.comments} comments</b><span class="muted small">${st.detail_issues} issues opened · ${mb(st.comment_bytes)} · ${st.attachments} attachment records</span></div>
      ${st.notes ? `<div class="kv"><span>Notes</span><b>${st.notes.pages} pages</b><span class="muted small">text ${mb(st.notes.page_bytes)} · ${st.notes.images} images ${mb(st.notes.image_bytes)}</span></div>` : ""}`;
  } catch (e) { $("#sStorage").textContent = e.message; }
}

function renderRules() {
  const rules = S.cfg.task_project_rules || [];
  const row = (r, n) => `<div class="list-row rule-row" data-n="${n}">${icon("board")}
      <input class="rPrefix" value="${esc(r.prefix)}" placeholder="APP" style="width:90px" autocomplete="off">
      <span class="muted">→</span>
      <input class="rProject grow" value="${esc(r.project)}" placeholder="DEMO-APP" autocomplete="off">
      <button class="icon-btn rDel" title="Delete rule">${icon("trash")}</button></div>`;
  $("#sRules").innerHTML = rules.length ? rules.map(row).join("") : `<div class="muted small" style="margin-bottom:6px">No rules: issues put on the board open without a project.</div>`;
  const save = async (next) => {
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { task_project_rules: next } })).config; toast("Project rules saved"); }
    catch (e) { fail(e); }
    renderRules();
  };
  const current = () => $$("#sRules .rule-row").map((r) => ({ prefix: $(".rPrefix", r).value, project: $(".rProject", r).value }));
  $$("#sRules .rule-row").forEach((r) => {
    $$("input", r).forEach((inp) => inp.onchange = () => save(current()));
    $(".rDel", r).onclick = () => { const n = +r.dataset.n; save(current().filter((_, k) => k !== n)); };
  });
}

function renderTaskGoal() {
  const box = $("#sGoal");
  if (!box) return;
  const g = Object.assign({ daily: 5, days_off: [5, 6], sound: true }, S.cfg.task_goal || {});
  const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  box.innerHTML = `
    <div class="ap-row"><div class="ap-l">Daily goal<small>Tasks ticked per day</small></div><div class="row-gap">
      <input type="number" id="gDaily" min="0" max="50" value="${g.daily}" style="width:80px"><span class="muted small">0 = no goal and no streak</span></div></div>
    <div class="ap-row"><div class="ap-l">Days off<small>Never break the streak</small></div><div class="seg" id="gOff">${names.map((n, i) =>
      `<button data-d="${i}" class="${g.days_off.includes(i) ? "on ap-on" : ""}">${n}</button>`).join("")}</div></div>
    <div class="ap-row"><div class="ap-l">Sound</div><label class="sw"><input type="checkbox" id="gSound" ${g.sound ? "checked" : ""}>
      <span>Short sound when a task is ticked<small>Volume follows Settings › Pomodoro.</small></span></label></div>`;
  const save = async (patch) => {
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { task_goal: patch } })).config; renderTaskGoal(); } catch (e) { fail(e); renderTaskGoal(); }
  };
  $("#gDaily").onchange = () => save({ daily: +$("#gDaily").value || 0 });
  $$("#gOff button").forEach((b) => b.onclick = () => {
    const d = +b.dataset.d, cur = new Set(g.days_off);
    cur.has(d) ? cur.delete(d) : cur.add(d);
    save({ days_off: [...cur] });
  });
  $("#gSound").onchange = () => save({ sound: $("#gSound").checked });
}

function renderSettings() {
  renderLook();
  renderTaskGoal();
  renderSettingsIndex();
  renderTypes();
  renderHidden();
  renderRules();
  if (window.Code) window.Code.renderSettings();
  if (window.Pomo) window.Pomo.renderSettings();
  renderStorage();
  renderUsage();
  const cals = S.cfg.calendars || [];
  $("#sCalState").textContent = cals.length ? cals.map((c) => c.name + (c.last_error ? " (link not working)" : "")).join(", ") : "No calendars yet.";
  $("#sCalOpen").onclick = () => { go("calendar"); loadCalendar().then((K) => K.manage()).catch(fail); };
  const j = S.cfg.jira;
  $("#sJiraUrl").value = j.base_url || "";
  $("#sEmail").value = j.email || "";
  setAuthChoice(j.auth || "server");
  $("#sToken").value = "";
  $("#sTokenState").textContent = j.token_set ? "Token saved. To change it, type a new one and save." : "No token entered.";
  $("#sDelToken").classList.toggle("hidden", !j.token_set);
  $("#sDays").value = j.first_sync_days;

  $("#sBoards").innerHTML = S.cfg.boards.length ? S.cfg.boards.map((b) => `<div class="list-row" data-b="${b.id}">
      ${icon("list")}<b>${esc(b.name)}</b><span class="muted small">${esc(b.project || "")} · ${esc(b.type || "")} · #${b.id}</span>
      <span class="grow"></span><span class="muted small">${b.last_sync ? "Last sync " + fmtDateTime(b.last_sync) : "Not synced yet"}</span>
      <button class="icon-btn bDel" title="Stop following">${icon("trash")}</button></div>
      ${b.filter_jql ? `<div class="muted small filter-line" title="${esc(b.filter_name || "")}">Board filter: <span class="mono">${esc(b.filter_jql)}</span></div>` : ""}`).join("")
    : `<div class="muted small" style="margin-bottom:10px">No boards yet.</div>`;
  $$("#sBoards .bDel").forEach((btn) => btn.onclick = async () => {
    const id = btn.closest(".list-row").dataset.b;
    if (!(await confirmDialog("Stop following this board? Fetched issues and your own data are not deleted.", "Stop following"))) return;
    try { S.cfg = (await api(`/api/boards/${id}`, { method: "DELETE" })).config; render(); } catch (e) { fail(e); }
  });

  const qs = S.cfg.jql_sources || [];
  $("#sJql").innerHTML = qs.length ? qs.map((q) => `<div class="list-row" data-q="${esc(q.id)}">
      ${icon("search")}<b>${esc(q.name)}</b><span class="grow"></span>
      <span class="muted small">${q.last_sync ? "Last sync " + fmtDateTime(q.last_sync) : "Not synced yet"}</span>
      <button class="icon-btn qDel" title="Stop following">${icon("trash")}</button></div>
      <div class="muted small filter-line"><span class="mono">${esc(q.jql)}</span></div>`).join("")
    : `<div class="muted small" style="margin-bottom:6px">No JQL yet.</div>`;
  $$("#sJql .qDel").forEach((btn) => btn.onclick = async () => {
    const id = btn.closest(".list-row").dataset.q;
    if (!(await confirmDialog("Stop following this JQL? Fetched issues and your own data are not deleted.", "Stop following"))) return;
    try { S.cfg = (await api(`/api/jql/${encodeURIComponent(id)}`, { method: "DELETE" })).config; softReload(); render(); } catch (e) { fail(e); }
  });

  $("#sTags").innerHTML = S.tags.length ? S.tags.map((t) => `<div class="list-row" data-t="${t.id}">
      <span class="color-pick">${S.colors.map((c) => `<button class="c-${c} ${t.color === c ? "on" : ""}" data-c="${c}" title="${c}"></button>`).join("")}</span>
      <input class="inline-edit grow" value="${esc(t.name)}">
      <span class="muted small">${t.count} issues</span>
      <button class="icon-btn tgDel" title="Delete">${icon("trash")}</button></div>`).join("")
    : `<div class="muted small" style="margin-bottom:10px">No tags yet.</div>`;
  $$("#sTags .list-row").forEach((row) => {
    const id = row.dataset.t;
    $$(".color-pick button", row).forEach((b) => b.onclick = async () => {
      try { S.tags = (await api(`/api/tags/${id}`, { method: "PATCH", body: { color: b.dataset.c } })).tags; renderSettings(); } catch (e) { fail(e); }
    });
    const inp = $("input", row);
    inp.onchange = async () => {
      try { S.tags = (await api(`/api/tags/${id}`, { method: "PATCH", body: { name: inp.value } })).tags; toast("Tag updated"); } catch (e) { fail(e); renderSettings(); }
    };
    $(".tgDel", row).onclick = async () => {
      const t = tagById(+id);
      if (!(await confirmDialog(`Delete tag "${t.name}"? It will be removed from ${t.count} issue${t.count === 1 ? "" : "s"}.`, "Delete"))) return;
      try { S.tags = (await api(`/api/tags/${id}`, { method: "DELETE" })).tags; softReload(); renderSettings(); } catch (e) { fail(e); }
    };
  });
}

// Server/DC: personal access token (Bearer). Cloud: account e-mail + API token (Basic).
function authChoice() { const b = $("#sAuth button.active"); return b ? b.dataset.a : "server"; }
function setAuthChoice(a) {
  $$("#sAuth button").forEach((b) => b.classList.toggle("active", b.dataset.a === a));
  const cloud = a === "cloud";
  $("#sEmailRow").classList.toggle("hidden", !cloud);
  $("#sTokenLabel").textContent = cloud ? "API token" : "Personal access token";
  $("#sToken").placeholder = cloud ? "id.atlassian.com › Security › API tokens" : "Jira › Profile › Personal Access Tokens";
}

function bindSettings() {
  $$("#sAuth button").forEach((b) => b.onclick = () => setAuthChoice(b.dataset.a));
  $("#sJiraUrl").addEventListener("change", () => {
    if (/\.atlassian\.net(\/|$)/i.test($("#sJiraUrl").value.trim())) setAuthChoice("cloud");
  });
  $("#sSaveJira").onclick = async () => {
    try {
      const auth = authChoice();
      const body = { jira: { base_url: $("#sJiraUrl").value, auth } };
      if (auth === "cloud") body.jira.email = $("#sEmail").value;
      const tok = $("#sToken").value.trim();
      if (tok) body.token = tok;
      S.cfg = (await api("/api/settings", { method: "POST", body })).config;
      $("#sToken").value = "";
      toast("Jira settings saved");
      render();
      if (tok) $("#sTestJira").click();
    } catch (e) { fail(e); }
  };
  $("#sTestJira").onclick = async () => {
    const out = $("#sTestResult");
    out.textContent = "Testing…"; out.style.color = "";
    try {
      const r = await api("/api/jira/test", { method: "POST", body: {} });
      out.textContent = `Connected: ${r.name}`; out.style.color = "var(--ok)";
    } catch (e) { out.textContent = e.message; out.style.color = "var(--bad)"; }
  };
  $("#sDelToken").onclick = async () => {
    if (!(await confirmDialog("Delete the saved Jira token?", "Delete"))) return;
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { token: null } })).config; render(); } catch (e) { fail(e); }
  };
  $("#sAddBoard").onclick = async () => {
    const link = $("#sBoardLink").value.trim();
    if (!link) return;
    try {
      const r = await api("/api/boards", { method: "POST", body: { link } });
      S.cfg = r.config;
      $("#sBoardLink").value = "";
      toast(`Board "${r.board.name}" added. You can sync from the bottom left.`);
      render();
    } catch (e) { fail(e); }
  };
  $("#sBoardLink").onkeydown = (ev) => { if (ev.key === "Enter") $("#sAddBoard").click(); };
  $("#sDays").onchange = async () => {
    try { S.cfg = (await api("/api/settings", { method: "POST", body: { jira: { first_sync_days: $("#sDays").value } } })).config; toast("Saved"); } catch (e) { fail(e); }
  };
  const jqlOut = (text, ok) => { const o = $("#sJqlResult"); o.textContent = text; o.style.color = ok === undefined ? "" : ok ? "var(--ok)" : "var(--bad)"; };
  $("#sJqlTest").onclick = async () => {
    const jql = $("#sJqlText").value.trim();
    if (!jql) return;
    jqlOut("Testing…");
    try { const r = await api("/api/jql/test", { method: "POST", body: { jql } }); jqlOut(`Valid: ${r.total} issues match`, true); }
    catch (e) { jqlOut(e.message, false); }
  };
  $("#sJqlAdd").onclick = async () => {
    const jql = $("#sJqlText").value.trim();
    if (!jql) return;
    jqlOut("Checking…");
    try {
      const r = await api("/api/jql", { method: "POST", body: { name: $("#sJqlName").value, jql } });
      S.cfg = r.config;
      $("#sJqlName").value = ""; $("#sJqlText").value = "";
      jqlOut(`Added (${r.total} issues match). You can sync from the bottom left.`, true);
      render();
    } catch (e) { jqlOut(e.message, false); }
  };

  $("#sClearCache").onclick = async () => {
    if (!(await confirmDialog("Clear the comment and attachment cache? It is read from Jira again when you open an issue. Packages, notes, effort and test cases are not affected.", "Clear"))) return;
    try { await api("/api/storage/clear", { method: "POST", body: {} }); toast("Cache cleared"); renderStorage(); } catch (e) { fail(e); }
  };

  const addTag = async () => {
    const name = $("#sTagName").value.trim();
    if (!name) return;
    try {
      S.tags = (await api("/api/tags", { method: "POST", body: { name, color: S.colors[S.tags.length % S.colors.length] } })).tags;
      $("#sTagName").value = "";
      renderSettings();
    } catch (e) { fail(e); }
  };
  $("#sAddTag").onclick = addTag;
  const addRule = () => {
    const prefix = $("#sRulePrefix").value.trim(), project = $("#sRuleProject").value.trim();
    if (!prefix || !project) { toast("Jira project key and task project are required", true); return; }
    const next = [...(S.cfg.task_project_rules || []).filter((r) => r.prefix.toUpperCase() !== prefix.toUpperCase()), { prefix, project }];
    api("/api/settings", { method: "POST", body: { task_project_rules: next } }).then((r) => {
      S.cfg = r.config; $("#sRulePrefix").value = ""; $("#sRuleProject").value = ""; renderRules(); toast("Rule added");
    }).catch(fail);
  };
  $("#sAddRule").onclick = addRule;
  $("#sRuleProject").onkeydown = (ev) => { if (ev.key === "Enter") addRule(); };
  $("#sTagName").onkeydown = (ev) => { if (ev.key === "Enter") addTag(); };
}

// ------------------------------------------------------------------ modal / menu
function formModal({ title, text, fields, ok, wide }) {
  return new Promise((resolve) => {
    const m = $("#modal");
    m.classList.toggle("wide", !!wide);
    m.innerHTML = `<h3>${esc(title)}</h3>${text ? `<p class="muted small">${esc(text)}</p>` : ""}
      ${fields.map((f) => f.type === "checkbox"
        ? `<label class="field-check"><input type="checkbox" name="${f.name}" ${f.value ? "checked" : ""}>${esc(f.label)}</label>`
        : `<label class="field"><span>${esc(f.label)}</span>${f.type === "textarea"
        ? `<textarea name="${f.name}" class="${f.mono ? "mono" : ""}" spellcheck="${f.mono ? "false" : "true"}" placeholder="${esc(f.placeholder || "")}">${esc(f.value || "")}</textarea>`
        : f.type === "select"
        ? `<select name="${f.name}">${(f.options || []).map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o]; return `<option value="${esc(v)}" ${v === f.value ? "selected" : ""}>${esc(l)}</option>`; }).join("")}</select>`
        : `<input name="${f.name}" type="${f.type || "text"}" value="${esc(f.value || "")}" placeholder="${esc(f.placeholder || "")}" autocomplete="off">`}</label>`).join("")}
      <div class="actions"><button class="btn ghost" data-a="cancel">Cancel</button><button class="btn primary" data-a="ok">${esc(ok || "OK")}</button></div>`;
    $("#modalBack").classList.remove("hidden");
    const first = $("input, textarea", m);
    if (first) setTimeout(() => first.focus(), 30);
    const done = (val) => { $("#modalBack").classList.add("hidden"); m.classList.remove("wide"); document.removeEventListener("keydown", onKey, true); resolve(val); };
    const collect = () => Object.fromEntries(fields.map((f) => { const el = $(`[name="${f.name}"]`, m); return [f.name, f.type === "checkbox" ? el.checked : el.value]; }));
    const onKey = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); done(null); }
      if (ev.key === "Enter" && (ev.target.tagName !== "TEXTAREA" || ev.ctrlKey)) { ev.preventDefault(); done(collect()); }
    };
    document.addEventListener("keydown", onKey, true);
    $('[data-a="cancel"]', m).onclick = () => done(null);
    $('[data-a="ok"]', m).onclick = () => done(collect());
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") done(null); };
  });
}

function confirmDialog(text, ok) {
  return new Promise((resolve) => {
    const m = $("#modal");
    m.innerHTML = `<h3>Are you sure?</h3><p>${esc(text)}</p><div class="actions"><button class="btn ghost" data-a="cancel">Cancel</button><button class="btn primary" data-a="ok">${esc(ok || "OK")}</button></div>`;
    $("#modalBack").classList.remove("hidden");
    const done = (v) => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); resolve(v); };
    const onKey = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); done(false); } if (ev.key === "Enter") { ev.preventDefault(); done(true); } };
    document.addEventListener("keydown", onKey, true);
    $('[data-a="cancel"]', m).onclick = () => done(false);
    $('[data-a="ok"]', m).onclick = () => done(true);
    setTimeout(() => $('[data-a="ok"]', m).focus(), 30);
  });
}

function showMenu(anchor, items) {
  const menu = $("#menu");
  menu.innerHTML = items.map((it, n) => it === "sep" ? `<div class="sep"></div>` : it.hint ? `<div class="hint">${esc(it.hint)}</div>` : `<button data-n="${n}">${it.icon ? icon(it.icon) : ""}<span class="grow">${esc(it.label)}</span>${it.right ? `<span class="muted small">${esc(it.right)}</span>` : ""}</button>`).join("");
  menu.classList.remove("hidden");
  const r = anchor.getBoundingClientRect();
  const mr = menu.getBoundingClientRect(), mw = mr.width, mh = mr.height;
  place(menu, Math.min(r.left, window.innerWidth - mw - 10), r.bottom + mh + 6 > window.innerHeight ? Math.max(10, r.top - mh - 6) : r.bottom + 6);
  $$("button", menu).forEach((b) => b.onclick = (ev) => { ev.stopPropagation(); hideMenu(); items[+b.dataset.n].onClick(); });
  setTimeout(() => document.addEventListener("click", hideMenu, { once: true }), 0);
}
function hideMenu() { $("#menu").classList.add("hidden"); }

// ------------------------------------------------------------------ appearance (theme, tone, accent, density, scale, menu)
// <html> already carries the saved look on the first frame (server.py › index); this keeps it in step.
const LOOK_DEFAULT = { mode: "dark", style: "soft", light_tone: "sand", dark_tone: "charcoal", accent: "peach", density: "comfortable", scale: 100, sidebar: "full" };
// [id, name, hint, mini-window colours: bg, side, panel, border, text, muted]
const LOOK_TONES = {
  light: [
    ["sand", "Sand", "Warm white (Radix sand)", ["#ffffff", "#faf9f7", "#ffffff", "#ebeae7", "#21201c", "#7a7974"]],
    ["clean", "Clean", "Cool white, crisp", ["#f4f5f8", "#ffffff", "#ffffff", "#e3e6ed", "#141824", "#6b7386"]],
    ["paper", "Paper", "Warm, easy on the eyes", ["#f6f3ec", "#f9f6ef", "#fffdf8", "#e8e2d6", "#221d16", "#7b7266"]],
    ["mist", "Mist", "Soft blue-grey", ["#eef2f7", "#e7edf5", "#fbfcfe", "#dbe3ed", "#0f1a2b", "#64748b"]],
    ["contrast", "High contrast", "Sharper text and lines", ["#ffffff", "#ffffff", "#ffffff", "#8f97a6", "#000000", "#464c59"]],
    ["sage", "Sage", "Soft green-grey, restful", ["#f1f4f0", "#edf1eb", "#fcfdfb", "#dde4db", "#18211a", "#66756a"]],
    ["arctic", "Arctic", "Cool snow grey", ["#eceff4", "#e5e9f0", "#f8f9fb", "#d8dee9", "#2e3440", "#6b7488"]],
    ["blush", "Blush", "Warm rosy white", ["#f8f3f2", "#f6efed", "#fffcfb", "#ece1de", "#261b1a", "#806f6c"]],
  ],
  dark: [
    ["charcoal", "Charcoal", "Warm dark grey (Radix sand)", ["#191918", "#151514", "#1f1f1e", "#2c2c2a", "#eeeeec", "#95938c"]],
    ["midnight", "Midnight", "Deep navy", ["#0e1118", "#12161e", "#161a23", "#262c39", "#e8ebf2", "#8a93a6"]],
    ["graphite", "Graphite", "Neutral grey", ["#151515", "#191919", "#1e1e1e", "#2e2e2e", "#ececec", "#999999"]],
    ["dim", "Dim", "Softer, lower contrast", ["#1f2430", "#232937", "#272d3a", "#353d4c", "#dfe4ec", "#919bab"]],
    ["black", "Black", "True black, for OLED", ["#000000", "#060607", "#0c0c0e", "#1f1f25", "#f2f2f4", "#8d8d97"]],
    ["arctic", "Arctic", "Blue-grey night, soft contrast", ["#2e3440", "#2a2f3a", "#3b4252", "#434c5e", "#eceff4", "#a3abbd"]],
    ["forest", "Forest", "Deep green-black", ["#111915", "#0f1612", "#17211c", "#24332b", "#e4ece7", "#87998e"]],
    ["plum", "Plum", "Dark violet", ["#17131c", "#141019", "#1e1925", "#2d2638", "#ece7f2", "#968ba5"]],
    ["mocha", "Mocha", "Warm coffee brown", ["#1c1814", "#18150f", "#241f1a", "#342c25", "#f0e9e1", "#9d9184"]],
  ],
};
// [id, name, on light, on dark]
const LOOK_ACCENTS = [
  ["peach", "Peach (logo)", "#d4733a", "#f4a261"], ["blue", "Blue", "#2563eb", "#6ea0ff"], ["indigo", "Indigo", "#4f46e5", "#8f95ff"], ["violet", "Violet", "#7c3aed", "#b48dff"],
  ["teal", "Teal", "#0d7f80", "#4fd1c5"], ["green", "Green", "#15803d", "#4ade80"], ["amber", "Amber", "#b45309", "#f5b544"],
  ["rose", "Rose", "#db2777", "#f472b6"], ["crimson", "Crimson", "#c8102e", "#ff6b7a"], ["sky", "Sky", "#0277b5", "#38bdf8"],
  ["slate", "Slate", "#475569", "#a5b4c8"],
];
const sysDark = window.matchMedia("(prefers-color-scheme: dark)");

function lookCfg() { return Object.assign({}, LOOK_DEFAULT, (S.cfg && S.cfg.appearance) || {}); }
function lookTheme(a) { return a.mode === "system" ? (sysDark.matches ? "dark" : "light") : a.mode; }
function uiZoom() { return parseFloat(getComputedStyle(document.documentElement).zoom) || 1; }
// fixed pop-ups: coordinates come from the screen, CSS lengths are scaled by the UI zoom
function place(el, left, top) { const z = uiZoom(); el.style.left = left / z + "px"; el.style.top = top / z + "px"; }

function applyLook(a, animate) {
  const root = document.documentElement, d = root.dataset;
  if (animate) {
    root.classList.add("theme-anim");
    clearTimeout(applyLook.t);
    applyLook.t = setTimeout(() => root.classList.remove("theme-anim"), 400);
  }
  Object.assign(d, { theme: lookTheme(a), mode: a.mode, style: a.style, toneLight: a.light_tone, toneDark: a.dark_tone, accent: a.accent,
    density: a.density, scale: String(a.scale) });
  const light = d.theme === "light";
  $("#themeToggle").innerHTML = icon(light ? "moon" : "sun");
  $("#themeToggle").title = light ? "Switch to dark" : "Switch to light";
  applyNav();
}
// Notes starts with the menu as icons (more room to write); the toggle there only lasts for the session
let notesNavFull = false;
function navMode() { return S.view === "notes" ? (notesNavFull ? "full" : "mini") : lookCfg().sidebar; }
function applyNav() {
  const mode = navMode(), root = document.documentElement;
  root.dataset.nav = mode;
  root.dataset.view = S.view;
  $("#navToggle").title = mode === "mini" ? "Expand menu (Ctrl+.)" : "Collapse menu (Ctrl+.)";
}

let lookSeq = 0;
async function saveLook(patch) {
  S.cfg.appearance = Object.assign(lookCfg(), patch);
  applyLook(S.cfg.appearance, true);
  if (S.view === "settings") renderLook();
  const seq = ++lookSeq;
  try {
    const cfg = (await api("/api/settings", { method: "POST", body: { appearance: patch } })).config;
    if (seq === lookSeq) S.cfg = cfg;
  } catch (e) { fail(e); }
}

// the Calm preview tile: page, side, panel, border, text, muted (same order as LOOK_TONES)
const CALM_MOCK = { light: ["#f3f4f2", "#eef0ed", "#fbfbfa", "#e1e4e0", "#1c2124", "#5f686d"],
  dark: ["#16191b", "#131618", "#1c2023", "#272c30", "#e3e6e6", "#8e979b"] };
function renderLook() {
  const box = $("#sLook");
  if (!box) return;
  const a = lookCfg(), theme = lookTheme(a);
  const seg = (key, opts) => `<div class="seg">${opts.map(([v, label]) =>
    `<button data-k="${key}" data-v="${v}" class="${String(a[key]) === String(v) ? "on ap-on" : ""}">${label}</button>`).join("")}</div>`;
  const tones = (mode) => `<div class="ap-tones">${LOOK_TONES[mode].map(([id, name, hint, c]) => {
    const key = mode + "_tone", acc = LOOK_ACCENTS.find((x) => x[0] === a.accent) || LOOK_ACCENTS[0];
    const st = `--m-bg:${c[0]};--m-side:${c[1]};--m-panel:${c[2]};--m-bd:${c[3]};--m-text:${c[4]};--m-mut:${c[5]};--accent:${mode === "light" ? acc[2] : acc[3]}`;
    const on = a[key] === id;
    return `<button class="ap-tone ${on ? "on" : ""}" data-k="${key}" data-v="${id}" data-m="${mode}">
      <span class="ap-mock" style="${st}"><span class="ms"><i></i><i></i><i></i></span><span class="mm"><span class="mc"><i></i><i></i></span><span class="mb"></span></span></span>
      <b>${name}${on ? icon("check") : ""}</b><small>${hint}</small></button>`;
  }).join("")}</div>`;
  box.innerHTML = `
    <div class="ap-row"><div class="ap-l">Mode</div><div>
      <div class="ap-modes">${[["light", "Light", "sun"], ["dark", "Dark", "moon"], ["system", "Match Windows", "monitor"]].map(([v, l, ic]) =>
        `<button class="ap-mode ${a.mode === v ? "on" : ""}" data-k="mode" data-v="${v}">${icon(ic)}${l}</button>`).join("")}</div>
      ${a.mode === "system" ? `<div class="ap-hint">Windows is using the ${theme} theme now; Radar follows it when it changes.</div>` : ""}
    </div></div>
    <div class="ap-row"><div class="ap-l">Style<small>Type, shapes, lists</small></div><div class="ap-styles">${[
      ["soft", "Todoist", "Calm lists, round checks, Inter font, few boxes"],
      ["calm", "Calm", "Low-glare tinted page, quiet tables, tabular numbers; its own colours"],
      ["classic", "Classic", "The earlier look: cards, pills, Segoe UI"]].map(([id, name, hint]) => {
        const c = id === "calm" ? CALM_MOCK[theme] : (LOOK_TONES[theme].find((x) => x[0] === a[theme + "_tone"]) || LOOK_TONES[theme][0])[3];
        const acc = LOOK_ACCENTS.find((x) => x[0] === a.accent) || LOOK_ACCENTS[0];
        const st = `--m-bg:${c[0]};--m-side:${c[1]};--m-panel:${c[2]};--m-bd:${c[3]};--m-text:${c[4]};--m-mut:${c[5]};--accent:${theme === "light" ? acc[2] : acc[3]}`;
        const on = a.style === id;
        return `<button class="ap-tone ap-style ${on ? "on" : ""}" data-k="style" data-v="${id}">
          <span class="ap-mock ${id}" style="${st}"><span class="ms"><i></i><i></i><i></i></span><span class="mm"><span class="mc"><i></i><i></i></span><span class="mc"><i></i><i></i></span></span></span>
          <b>${name}${on ? icon("check") : ""}</b><small>${hint}</small></button>`;
      }).join("")}</div></div>
    ${a.style === "calm" ? `<div class="ap-row"><div class="ap-l">Theme colours</div><div class="ap-hint" style="margin:0">Calm brings its own low-glare light and dark colours. The light / dark tones below apply to Todoist and Classic.</div></div>` : ""}
    <div class="ap-row ${a.style === "calm" ? "ap-off" : ""}"><div class="ap-l">Light theme</div><div>${tones("light")}</div></div>
    <div class="ap-row ${a.style === "calm" ? "ap-off" : ""}"><div class="ap-l">Dark theme</div><div>${tones("dark")}</div></div>
    <div class="ap-row"><div class="ap-l">Accent<small>Buttons, selection, links</small></div><div>
      <div class="ap-accents">${LOOK_ACCENTS.map(([id, name, lc, dc]) =>
        `<button class="ap-acc ${a.accent === id ? "on" : ""}" data-k="accent" data-v="${id}" title="${name}" style="background:${theme === "light" ? lc : dc}">${icon("check")}</button>`).join("")}</div>
      <div class="ap-hint">Status colours (Done, In progress, Bug) do not change with the accent.</div>
    </div></div>
    <div class="ap-row"><div class="ap-l">Density<small>Row height and spacing</small></div><div>${seg("density", [["comfortable", "Comfortable"], ["compact", "Compact"]])}</div></div>
    <div class="ap-row"><div class="ap-l">Size<small>Text and controls</small></div><div>${seg("scale", [[90, "90%"], [100, "100%"], [110, "110%"], [125, "125%"]])}</div></div>
    <div class="ap-row"><div class="ap-l">Left menu</div><div>${seg("sidebar", [["full", "Full"], ["mini", "Icons only"]])}
      <div class="ap-hint">Ctrl+. switches it from any screen.</div></div></div>
    <div class="ap-foot"><span class="muted small grow">The sun / moon button under the left menu switches between light and dark.</span>
      <button class="btn ghost" id="lookReset">Reset to default</button></div>`;
  $$("[data-k]", box).forEach((b) => b.onclick = () => {
    const k = b.dataset.k, v = k === "scale" ? +b.dataset.v : b.dataset.v;
    const patch = { [k]: v };
    // picking a tone of the other theme shows it (unless the mode follows Windows)
    if (b.dataset.m && a.mode !== "system" && a.mode !== b.dataset.m) patch.mode = b.dataset.m;
    saveLook(patch);
  });
  $("#lookReset").onclick = () => saveLook(Object.assign({}, LOOK_DEFAULT, { mode: a.mode }));
}

// settings: a section index on the left, built from the panel titles
function renderSettingsIndex() {
  const idx = $("#sIndex");
  const panels = $$("#view-settings .settings > .panel");
  idx.innerHTML = panels.map((p, n) => `<button data-n="${n}">${esc($("h3", p).textContent)}</button>`).join("");
  $$("button", idx).forEach((b) => b.onclick = () => {
    const p = panels[+b.dataset.n];
    p.scrollIntoView({ behavior: "smooth", block: "start" });
    p.classList.remove("flash"); void p.offsetWidth; p.classList.add("flash");
  });
  markSettingsIndex();
}
function markSettingsIndex() {
  const view = $("#view-settings"), top = view.getBoundingClientRect().top + 60;
  const panels = $$("#view-settings .settings > .panel");
  let cur = 0;
  panels.forEach((p, n) => { if (p.getBoundingClientRect().top <= top) cur = n; });
  if (view.scrollTop + view.clientHeight >= view.scrollHeight - 4) cur = panels.length - 1;
  $$("#sIndex button").forEach((b, n) => b.classList.toggle("on", n === cur));
}

function bindQuickAdd() {
  $("#qaBtn").onclick = quickAdd;
  document.addEventListener("keydown", (ev) => {
    const space = ev.ctrlKey && !ev.altKey && (ev.code === "Space" || ev.key === " ");
    const alt = ev.ctrlKey && ev.shiftKey && !ev.altKey && (ev.key === "A" || ev.key === "a");
    if (!space && !alt) return;
    if ($(".qa-back") && !$(".qa-back").classList.contains("hidden")) return;
    ev.preventDefault();
    quickAdd();
  }, true);
}

function bindLook() {
  $("#themeToggle").onclick = () => saveLook({ mode: document.documentElement.dataset.theme === "dark" ? "light" : "dark" });
  $("#navToggle").onclick = () => {
    if (S.view === "notes") { notesNavFull = !notesNavFull; applyNav(); }
    else saveLook({ sidebar: lookCfg().sidebar === "mini" ? "full" : "mini" });
  };
  sysDark.addEventListener("change", () => {
    if (lookCfg().mode !== "system") return;
    applyLook(lookCfg(), true);
    if (S.view === "settings") renderLook();
  });
  $("#view-settings").addEventListener("scroll", () => requestAnimationFrame(markSettingsIndex), { passive: true });
  document.addEventListener("keydown", (ev) => {
    if (ev.ctrlKey && !ev.altKey && (ev.key === "." || ev.code === "Period")) {
      ev.preventDefault();
      $("#navToggle").click();
    }
  });
}

// ------------------------------------------------------------------ Ctrl+K: search everything, from any screen
const foldTr = (s) => String(s || "").replace(/[İIı]/g, "i").replace(/[Şş]/g, "s").replace(/[Ğğ]/g, "g").replace(/[Üü]/g, "u")
  .replace(/[Öö]/g, "o").replace(/[Çç]/g, "c").toLowerCase();
let searchSeq = 0;
function globalSearch() {
  if (document.documentElement.dataset.popout) return;
  const m = $("#modal");
  m.classList.add("gs");
  // scope: what to search; on the Notes screen it starts with note pages only (Tab / Shift+Tab switches)
  const SCOPES = [["all", "All"], ["notes", "Notes"], ["issues", "Issues"], ["tasks", "Tasks"]];
  let scope = S.view === "notes" ? "notes" : "all";
  m.innerHTML = `<div class="input-icon">${icon("search")}<input id="gsIn" placeholder="Search issues, note pages, tasks… or a screen name" autocomplete="off"></div>
    <div class="chips gs-scope" id="gsScope">${SCOPES.map(([v, l]) => `<button data-v="${v}">${l}</button>`).join("")}</div>
    <div class="gs-list" id="gsList"></div><div class="gs-foot muted small">↑ ↓ choose · Enter open · Tab scope · "exact phrase" · Esc close</div>`;
  $("#modalBack").classList.remove("hidden");
  let items = [], idx = 0, remote = { pages: [], tasks: [] }, timer = 0;
  const snip = (s) => s && s.parts && s.parts.length ? `<div class="gs-snip">${s.pre ? "…" : ""}${s.parts.map((x) => x.m ? `<mark>${esc(x.t)}</mark>` : esc(x.t)).join("")}${s.post ? "…" : ""}</div>` : "";
  const SCREENS = NAV.map((n) => ({ kind: "screen", id: n.id, title: n.title, icon: n.icon }));
  const local = (q) => {
    const f = foldTr(q).trim();
    const terms = f.split(/\s+/).filter(Boolean);
    const screens = SCREENS.filter((s) => !f || foldTr(s.title).startsWith(f));
    if (!terms.length) return { issues: [], screens };
    const up = q.trim().toUpperCase();
    const issues = S.issues.filter((i) => {
      if (i.key === up || i.key.startsWith(up)) return true;
      const hay = foldTr(i.key + " " + i.summary + " " + (i.assignee || ""));
      return terms.every((t) => hay.includes(t));
    }).sort((a, b) => (b.key === up) - (a.key === up) || String(b.updated).localeCompare(String(a.updated))).slice(0, scope === "issues" ? 30 : 8);
    return { issues, screens };
  };
  const paint = () => {
    const q = $("#gsIn").value;
    const l = local(q);
    if (scope !== "all") l.screens = [];
    if (scope !== "all" && scope !== "issues") l.issues = [];
    $$("#gsScope button").forEach((b) => b.classList.toggle("active", b.dataset.v === scope));
    $("#gsIn").placeholder = { all: "Search issues, note pages, tasks… or a screen name", notes: "Search in your notes (title and text)", issues: "Search issues: key, summary, assignee", tasks: "Search task cards" }[scope];
    const scr = l.screens.map((s) => ({ kind: "screen", id: s.id, html: `${icon(s.icon)}<span class="grow gs-t">Go to ${esc(s.title)}</span>` }));
    const first = q.trim() && scr.length ? scr : [];  // a typed screen name ("tas" -> Tasks) comes first
    items = [
      ...first,
      ...l.issues.map((i) => ({ kind: "issue", key: i.key, html: `<span class="gs-k">${esc(i.key)}</span><span class="grow gs-t">${esc(i.summary)}</span>${statusCell(i).replace(/<div class="jira-was"[\s\S]*?<\/div>/, "")}` })),
      ...remote.pages.map((p) => ({ kind: "page", id: p.id, html: `${icon("note")}<div class="grow gs-pg"><div class="gs-row"><span class="grow gs-t">${esc(p.title || "(Untitled)")}</span><span class="muted small">${esc(p.notebook || "")} › ${esc(p.section || "")}</span></div>${snip(p.snippet)}</div>` })),
      ...remote.tasks.map((t) => ({ kind: "task", id: t.id, html: `${icon("board")}<span class="grow gs-t">${esc(t.title)}</span>${t.issue_key ? `<span class="gs-k">${esc(t.issue_key)}</span>` : ""}<span class="muted small">${t.archived ? "archived" : t.done ? "done" : ""}</span>` })),
      ...(first.length ? [] : scr),
    ];
    idx = Math.min(idx, Math.max(0, items.length - 1));
    const head = { issue: "Issues", page: "Note pages", task: "Tasks", screen: "Screens" };
    let last = "";
    $("#gsList").innerHTML = items.map((it, n) => {
      const h = it.kind !== last ? `<div class="gs-h">${head[it.kind]}</div>` : "";
      last = it.kind;
      return h + `<div class="gs-item ${n === idx ? "active" : ""}" data-n="${n}">${it.html}</div>`;
    }).join("") || `<div class="muted small pad">Nothing found.</div>`;
    $$(".gs-item", $("#gsList")).forEach((el) => el.onclick = () => pick(+el.dataset.n));
    const a = $(".gs-item.active", $("#gsList"));
    if (a) a.scrollIntoView({ block: "nearest" });
  };
  const fetchRemote = () => {
    clearTimeout(timer);
    const q = $("#gsIn").value.trim();
    if (q.length < 2 || scope === "issues") { remote = { pages: [], tasks: [] }; return; }
    const seq = ++searchSeq;
    timer = setTimeout(async () => {
      try {
        const r = await api("/api/find?q=" + encodeURIComponent(q) + "&scope=" + scope);
        if (seq === searchSeq && $("#gsIn")) { remote = r; paint(); }
      } catch (e) { /* the local results stay */ }
    }, 160);
  };
  const close = () => { $("#modalBack").classList.add("hidden"); m.classList.remove("gs"); document.removeEventListener("keydown", onKey, true); };
  const pick = (n) => {
    const it = items[n];
    close();
    if (!it) return;
    if (it.kind === "issue") openIssue(it.key);
    else if (it.kind === "page") { go("notes"); loadNotes().then((N) => N.openPage(it.id)).catch(fail); }
    else if (it.kind === "task") showCard(it.id);
    else go(it.id);
  };
  const onKey = (ev) => {
    if (ev.key === "Escape") { ev.stopPropagation(); ev.preventDefault(); close(); }
    else if (ev.key === "ArrowDown") { ev.preventDefault(); idx = Math.min(idx + 1, items.length - 1); paint(); }
    else if (ev.key === "ArrowUp") { ev.preventDefault(); idx = Math.max(idx - 1, 0); paint(); }
    else if (ev.key === "Enter") { ev.preventDefault(); pick(idx); }
    else if (ev.key === "Tab") {
      ev.preventDefault();
      const n = SCOPES.findIndex((s) => s[0] === scope);
      setScope(SCOPES[(n + (ev.shiftKey ? SCOPES.length - 1 : 1)) % SCOPES.length][0]);
    }
  };
  const setScope = (v) => { scope = v; idx = 0; remote = { pages: [], tasks: [] }; paint(); fetchRemote(); $("#gsIn").focus(); };
  $$("#gsScope button").forEach((b) => b.onclick = () => setScope(b.dataset.v));
  document.addEventListener("keydown", onKey, true);
  $("#gsIn").oninput = () => { idx = 0; remote = { pages: [], tasks: [] }; paint(); fetchRemote(); };
  $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") close(); };
  paint();
  setTimeout(() => $("#gsIn").focus(), 20);
}
window.pfSearch = globalSearch;
document.addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === "k") {
    ev.preventDefault();
    if ($("#modalBack").classList.contains("hidden")) globalSearch();
  }
});

// ------------------------------------------------------------------ keyboard: Alt+1…9 screens, ? shortcut list
const SHORTCUTS = [
  ["Anywhere", [["Ctrl K", "Search issues, note pages, tasks and screens"], ["Ctrl Space", "Quick add a task (or Ctrl Shift A)"],
    ["Alt 1 … 9", "Open a screen, in menu order"], ["Ctrl .", "Collapse or expand the left menu"], ["?", "This list"],
    ["Esc", "Close the open panel, menu or window"]]],
  ["Issues", [["/", "Focus the search box"], ["Ctrl Enter", "Save the note in the issue panel"]]],
  ["Tasks list", [["↑ ↓ or J K", "Move the selection"], ["Space", "Complete the selected task"], ["Enter", "Open it"],
    ["T M", "Due today / tomorrow"], ["1 … 4", "Priority"]]],
  ["Board", [["Ctrl Click", "Open the card's issue in Jira"]]],
  ["Notes", [["Ctrl S", "Save now (it also saves as you type)"], ["Ctrl \\", "Show or hide the page tree"]]],
  ["Calendar", [["← →", "Previous / next"], ["T", "Today"]]],
];
function showShortcuts() {
  if (!$("#modalBack").classList.contains("hidden")) return;
  const m = $("#modal");
  const keys = (s) => s.split(" ").map((p) => (p === "…" || p === "or") ? `<span class="muted">${p}</span>` : `<kbd>${esc(p)}</kbd>`).join(" ");
  m.classList.add("wide", "keys");
  m.innerHTML = `<h3>Keyboard shortcuts</h3><div class="keys-grid">${SHORTCUTS.map(([g, rows]) =>
    `<div class="keys-g"><h4>${esc(g)}</h4>${rows.map(([k, d]) => `<div class="keys-r"><span class="keys-k">${keys(k)}</span><span>${esc(d)}</span></div>`).join("")}</div>`).join("")}</div>
    <div class="actions"><span class="muted small grow">Hover a menu item to see its Alt shortcut.</span><button class="btn primary" data-a="ok">Close</button></div>`;
  $("#modalBack").classList.remove("hidden");
  const done = () => { $("#modalBack").classList.add("hidden"); m.classList.remove("wide", "keys"); document.removeEventListener("keydown", onKey, true); };
  const onKey = (ev) => { if (ev.key === "Escape" || ev.key === "Enter" || ev.key === "?") { ev.preventDefault(); ev.stopPropagation(); done(); } };
  document.addEventListener("keydown", onKey, true);
  $('[data-a="ok"]', m).onclick = done;
  $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") done(); };
}
function bindKeys() {
  $("#gsBtn").onclick = globalSearch;
  $("#keysBtn").onclick = showShortcuts;
  document.addEventListener("keydown", (ev) => {
    const free = $("#modalBack").classList.contains("hidden") && !($(".qa-back") && !$(".qa-back").classList.contains("hidden"));
    if (!free || ev.ctrlKey || ev.metaKey) return;
    if (ev.altKey && /^Digit[1-9]$/.test(ev.code)) {  // code, not key: the same on every keyboard layout
      const n = NAV[+ev.code.slice(5) - 1];
      if (n) { ev.preventDefault(); go(n.id); }
      return;
    }
    const el = document.activeElement;
    if (ev.key === "?" && !ev.altKey && !/INPUT|TEXTAREA|SELECT/.test(el.tagName) && !el.isContentEditable) { ev.preventDefault(); showShortcuts(); }
  });
}

// ------------------------------------------------------------------ boot

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    if (!$("#fpop").classList.contains("hidden")) return closePop();
    if (!$("#menu").classList.contains("hidden")) return hideMenu();
    if (S.openKey || S.openTask) return closeDrawer();
  }
  if (ev.key === "/" && S.view === "issues" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
    ev.preventDefault();
    $("#fSearch").focus();
  }
});

// A note window (/?note=<id>): only that page, no menus; the issue list (~1 MB) is not loaded, only the issues
// the page mentions (for their status chips).
// ------------------------------------------------------------------ writes of the AI agent bridge
// The MCP bridge (DeepSeek, OpenCode, Claude Code ...) is another process writing the same database; it stamps
// the areas it touched and the window polls the stamps, then refreshes only those screens.
const ext = { seen: null, busy: false };
async function checkExternal() {
  if (ext.busy || document.hidden) return;
  ext.busy = true;
  try {
    const a = (await api("/api/external")).areas || {};
    const prev = ext.seen;
    ext.seen = a;
    if (!prev) return;  // first look: only the baseline
    const changed = new Set(Object.keys(a).filter((k) => a[k] !== prev[k]));
    if (changed.size) await applyExternal(changed);
  } catch (e) { /* next round */ } finally { ext.busy = false; }
}
async function applyExternal(ch) {
  const popout = document.documentElement.dataset.popout === "1";
  if (!popout) {
    if (ch.has("issues")) softReload();  // packages, tests and local bugs come with the issue list
    else if (ch.has("tasks") || ch.has("followups")) { await loadState(); renderNav(); }  // menu counters
  }
  if (ch.has("notes") && window.Notes) await window.Notes.external();
  if (popout) return;
  if (ch.has("issues") && window.Code) window.Code.external();  // one-line summaries in an open Compare window
  if (ch.has("tasks") && window.Tasks) await window.Tasks.external();
  if (ch.has("followups") && window.Followups && S.view === "followups") window.Followups.show();
}
function watchExternal() {
  checkExternal();
  setInterval(checkExternal, 4000);
  window.addEventListener("focus", checkExternal);
  document.addEventListener("visibilitychange", checkExternal);
}

async function bootNoteWindow(pid) {
  const root = document.documentElement;
  root.dataset.popout = "1";
  if (new URLSearchParams(location.search).get("native")) root.dataset.native = "1";
  bindLook();
  S.view = "notes";
  S.issues = [];
  try {
    await loadState();
    applyNav();
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-notes"));
    const N = await loadNotes();
    await N.showWindow(pid);
    watchExternal();
  } catch (e) { fail(e); }
}

async function boot() {
  const notePid = +(new URLSearchParams(location.search).get("note") || 0);
  if (notePid) return bootNoteWindow(notePid);
  bindLook();
  bindQuickAdd();
  bindFilterInputs();
  bindBulk();
  bindKeys();
  bindSettings();
  setInterval(() => api("/api/heartbeat", { method: "POST", body: {} }).catch(() => {}), 15000);
  const wanted = (location.hash || "").slice(1);
  if (["notes", "tasks", "issues", "packages", "settings"].includes(wanted)) { S.view = wanted; history.replaceState(null, "", "/"); }
  try {
    await reloadAll();
    watchExternal();
    if (S.sync.running) pollSync();
    if (!S.cfg.jira.token_set && S.view !== "settings") go("settings");
  } catch (e) { fail(e); }
}

boot();
