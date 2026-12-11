/* Radar Tasks: Kanban board of the analyst's own tasks (optionally linked to one Jira key).
   Loaded on the first visit; uses helpers from app.js ($, api, esc, icon, toast, showMenu, formModal, ...).
   Nothing here is ever written to Jira. */
"use strict";

(function () {
  const T = {
    mounted: false, loaded: false,
    projects: [], columns: [], tasks: [],
    archive: null, showArchive: false, archiveQ: "",
    showSummary: false, sum: null, sumWeek: null, sumDay: null, today: null,  // work summary (4.5)
    f: Object.assign({ q: "", projects: [], tags: [], kind: "all" }, store.get("tasks.filter", {})),
    adding: null,          // column id whose quick-add box is open
    addedInRow: 0,         // cards added in a row (they go to the top, in typing order)
    drag: null,            // id of the card being dragged
    session: null,         // running pomodoro session (shown on its card)
    openSeq: 0,
    mode: ["board", "inbox", "today", "upcoming"].includes(store.get("tasks.mode", "board")) ? store.get("tasks.mode", "board") : "board",
    done: null,            // today's ticks / goal / streak
    completed: [],         // today's completion records (the Today list's "Completed today")
    ticking: new Set(),    // cards being ticked (their row animates before it leaves)
    sel: null,             // selected row in a list (keyboard)
    upStart: 0,            // Upcoming: first day shown, days from today
    doneOpen: false,
    addIgnore: new Set(),  // list add box: words the user clicked off
  };
  const NO_PROJECT = 0;
  const DAY_MS = 86400000;

  // ---------------------------------------------------------------- helpers
  const byId = (id) => T.tasks.find((t) => t.id === id);
  const colById = (id) => T.columns.find((c) => c.id === id);
  const projById = (id) => T.projects.find((p) => p.id === id);
  const doneCol = () => T.columns.find((c) => c.is_done);
  const openCol = () => T.columns.find((c) => !c.is_done) || T.columns[0];
  const issueMap = () => new Map(S.issues.map((i) => [i.key, i]));
  const byPos = (a, b) => a.position - b.position || a.id - b.id;
  function fold(s) {
    return String(s || "").replace(/[İIı]/g, "i").replace(/[Şş]/g, "s").replace(/[Ğğ]/g, "g").replace(/[Üü]/g, "u")
      .replace(/[Öö]/g, "o").replace(/[Çç]/g, "c").toLowerCase();
  }
  function fmtDur(sec) {
    sec = Number(sec) || 0;
    if (!sec) return "";
    const m = Math.round(sec / 60);
    if (!m) return "<1 min";
    const h = Math.floor(m / 60), r = m % 60;
    return h ? `${h} h${r ? " " + r + " min" : ""}` : `${r} min`;
  }
  const at = (ev) => pointAnchor(ev.clientX, ev.clientY);
  function setOpenCount(n) { if (typeof n === "number") { S.tasksOpen = n; renderNav(); } }

  // keys of projects Radar knows (DEMO, APP, ...): "APP-32" in a title links the card to that issue
  function keyInTitle(title) {
    const projects = new Set(S.issues.map((i) => i.project).filter(Boolean));
    if (!projects.size) ["DEMO", "APP"].forEach((p) => projects.add(p));
    const re = /\b([A-Za-z][A-Za-z0-9_]{1,14})-(\d{1,7})\b/g;
    let m;
    while ((m = re.exec(title))) if (projects.has(m[1].toUpperCase())) return `${m[1].toUpperCase()}-${m[2]}`;
    return null;
  }

  // ---------------------------------------------------------------- data
  async function loadBoard() {
    const b = await api("/api/tasks/board");
    T.projects = b.projects; T.columns = b.columns; T.tasks = b.tasks;
    T.session = window.Pomo ? window.Pomo.session() : null;
    setOpenCount(b.open_count);
    T.loaded = true;
  }
  // a card came back from the server: replace it locally and redraw only that card (+ column headers)
  function putTask(task) {
    if (!task) return;
    const n = T.tasks.findIndex((t) => t.id === task.id);
    const onBoard = !task.archived && !(task.done_at && Date.now() - parseStamp(task.done_at) > 14 * DAY_MS);
    if (n >= 0 && onBoard) T.tasks[n] = task;
    else if (n >= 0) T.tasks.splice(n, 1);
    else if (onBoard) T.tasks.push(task);
    if (T.archive) {
      const a = T.archive.findIndex((t) => t.id === task.id);
      if (a >= 0 && onBoard) T.archive.splice(a, 1); else if (a >= 0) T.archive[a] = task; else if (!onBoard) T.archive.unshift(task);
    }
    if (T.showSummary) return;
    if (T.showArchive) return paintArchive();
    paintModeCounts();
    if (T.mode !== "board") { if (!T.ticking.has(task.id) && S.view === "tasks") paintList(); return; }
    const el = cardEl(task.id);
    if (el && n >= 0 && onBoard && visible(task) && el.closest(".kcards").dataset.col == task.column_id) {
      el.outerHTML = cardHtml(task, issueMap());
      bindCard(cardEl(task.id));
    } else paintBoard();
    paintHeads();
  }
  function parseStamp(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):?(\d{2})?/.exec(s || "");
    return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime() : 0;
  }
  // the Issues screen shows an "On board" mark: issues whose card changed are re-read when it opens
  const stale = (...keys) => { if (typeof issuesStale === "function") issuesStale(keys); };
  async function patch(id, body) {
    const old = (byId(id) || (T.archive || []).find((x) => x.id === id) || {}).issue_key;
    const r = await api(`/api/tasks/${id}`, { method: "PATCH", body });
    if ("issue_key" in body || "archived" in body) stale(old, r.task && r.task.issue_key);
    putTask(r.task);
    setOpenCount(r.open_count);
    return r.task;
  }

  // ---------------------------------------------------------------- filters
  function saveFilter() { store.set("tasks.filter", T.f); }
  const filterDirty = () => T.f.q || T.f.projects.length || T.f.tags.length || T.f.kind !== "all";
  function visible(t) {
    const f = T.f;
    if (f.kind === "jira" && !t.issue_key) return false;
    if (f.kind === "own" && t.issue_key) return false;
    if (f.projects.length && !f.projects.includes(t.project_id || NO_PROJECT)) return false;
    if (f.tags.length && !t.tags.some((x) => f.tags.includes(x))) return false;
    if (f.q.trim()) {
      const p = projById(t.project_id);
      const hay = fold(`${t.title} ${t.issue_key || ""} ${p ? p.name : ""} ${t.note || ""}`);
      if (!fold(f.q).split(/\s+/).filter(Boolean).every((w) => hay.includes(w))) return false;
    }
    return true;
  }

  function paintBar() {
    const f = T.f;
    const pText = f.projects.length ? f.projects.map((id) => (id === NO_PROJECT ? "No project" : (projById(id) || {}).name || "?")).join(", ") : "All";
    const tText = f.tags.length ? f.tags.map((id) => (tagById(id) || {}).name || "?").join(", ") : "All";
    const modes = [["board", "Board", "board"], ["inbox", "Inbox", "archive"], ["today", "Today", "check"], ["upcoming", "Upcoming", "clock"]];
    const counts = modeCounts();
    $("#tkBar").innerHTML = `
      <div class="chips tk-modes" id="tkMode">${modes.map(([v, l, ic]) => `<button data-v="${v}" class="${T.mode === v && !T.showArchive && !T.showSummary ? "active" : ""}">${icon(ic)}${l}${counts[v] ? `<span class="n">${counts[v]}</span>` : ""}</button>`).join("")}</div>
      <div class="input-icon tk-search">${icon("search")}<input id="tkQ" placeholder="Search tasks…" value="${esc(f.q)}" autocomplete="off"></div>
      <button class="fbtn ${f.projects.length ? "on" : ""}" id="tkFP">Project: <b>${esc(pText)}</b>${icon("chev-down")}</button>
      <button class="fbtn ${f.tags.length ? "on" : ""}" id="tkFT">Tag: <b>${esc(tText)}</b>${icon("chev-down")}</button>
      <div class="chips" id="tkKind">${[["all", "All"], ["jira", "With Jira"], ["own", "My own tasks"]].map(([v, l]) => `<button data-v="${v}" class="${f.kind === v ? "active" : ""}">${l}</button>`).join("")}</div>
      <button class="btn ghost small-btn ${filterDirty() ? "" : "hidden"}" id="tkClear">${icon("x")}Clear</button>
      <span class="grow"></span>
      <button class="btn ${T.showSummary ? "primary" : ""}" id="tkSumBtn" title="Weekly work summary: focus by day, project split, CSV">${icon("chart")}Summary</button>
      <button class="btn ${T.showArchive ? "primary" : ""}" id="tkArch" title="Archived tasks and tasks finished more than 14 days ago">${icon("archive")}Archive</button>
      <button class="btn" id="tkProj">${icon("folder")}Projects</button>`;
    const q = $("#tkQ");
    q.oninput = debounce(() => { f.q = q.value; saveFilter(); refreshView(); paintClear(); }, 120);
    $("#tkFP").onclick = (ev) => { ev.stopPropagation(); multiPop(ev.currentTarget, "p"); };
    $("#tkFT").onclick = (ev) => { ev.stopPropagation(); multiPop(ev.currentTarget, "t"); };
    $$("#tkKind button").forEach((b) => b.onclick = () => { f.kind = b.dataset.v; saveFilter(); paintBar(); refreshView(); });
    $("#tkClear").onclick = () => { T.f = { q: "", projects: [], tags: [], kind: "all" }; saveFilter(); paintBar(); refreshView(); };
    $("#tkArch").onclick = () => toggleArchive();
    $$("#tkMode button").forEach((b) => b.onclick = () => setMode(b.dataset.v));
    $("#tkSumBtn").onclick = () => toggleSummary();
    $("#tkProj").onclick = () => projectsDialog();
  }
  function paintClear() { const b = $("#tkClear"); if (b) b.classList.toggle("hidden", !filterDirty()); }
  function refreshView() { paintModeCounts(); if (T.showSummary) paintSummary(); else if (T.showArchive) paintArchive(); else if (T.mode !== "board") paintList(); else paintBoard(); }
  // Inbox / Today numbers on the view switch follow every change
  function modeCounts() {
    return { inbox: T.tasks.filter((t) => isOpen(t) && !t.project_id).length,
      today: T.tasks.filter((t) => isOpen(t) && t.due_date && t.due_date <= todayStr()).length };
  }
  function paintModeCounts() {
    const c = modeCounts();
    $$("#tkMode button").forEach((b) => {
      const v = b.dataset.v, n = $(".n", b);
      if (!(v in c)) return;
      if (c[v] && n) n.textContent = c[v];
      else if (c[v]) b.insertAdjacentHTML("beforeend", `<span class="n">${c[v]}</span>`);
      else if (n) n.remove();
    });
  }

  // project / tag dropdown with checkboxes (the same pop-up the Issues filters use)
  function multiPop(anchor, kind) {
    const pop = $("#fpop");
    if (popDim === "__tk" + kind && !pop.classList.contains("hidden")) { closePop(); return; }
    popDim = "__tk" + kind;
    pop.classList.remove("hidden");
    const r = anchor.getBoundingClientRect();
    place(pop, Math.min(r.left, window.innerWidth - 330 * uiZoom()), r.bottom + 6);
    const key = kind === "p" ? "projects" : "tags";
    const count = (v) => T.tasks.filter((t) => (kind === "p" ? (t.project_id || NO_PROJECT) === v : t.tags.includes(v))).length;
    const values = kind === "p"
      ? [...T.projects.filter((p) => !p.archived || T.f.projects.includes(p.id)).map((p) => ({ v: p.id, name: p.name, color: p.color })), { v: NO_PROJECT, name: "No project", color: "gray" }]
      : S.tags.map((t) => ({ v: t.id, name: t.name, color: t.color }));
    const paint = () => {
      const sel = new Set(T.f[key]);
      pop.innerHTML = `<div class="fpop-list">${values.length ? values.map((x) => `<label class="fpop-row"><input type="checkbox" data-v="${x.v}" ${sel.has(x.v) ? "checked" : ""}>
          <span class="badge c-${esc(x.color)}"><span class="tagdot"></span></span><span class="grow">${esc(x.name)}</span><span class="muted small">${count(x.v)}</span></label>`).join("")
        : `<div class="muted small" style="padding:8px">${kind === "p" ? "No projects yet. Add one with the Projects button." : "No tags yet."}</div>`}</div>
        <div class="fpop-f"><span class="muted small">${sel.size ? sel.size + " selected" : "None selected = all"}</span><span class="grow"></span>
          <button class="btn small-btn ghost" id="tkPopClear" ${sel.size ? "" : "disabled"}>Clear</button><button class="btn small-btn" id="tkPopClose">Close</button></div>`;
      $$(".fpop-row input", pop).forEach((cb) => cb.onchange = () => {
        const cur = new Set(T.f[key]);
        cb.checked ? cur.add(+cb.dataset.v) : cur.delete(+cb.dataset.v);
        T.f[key] = [...cur];
        saveFilter(); refreshView(); repaintBarKeepPop(); paint();
      });
      $("#tkPopClear").onclick = () => { T.f[key] = []; saveFilter(); refreshView(); repaintBarKeepPop(); paint(); };
      $("#tkPopClose").onclick = closePop;
    };
    paint();
  }
  function repaintBarKeepPop() {
    const d = popDim;
    paintBar();
    popDim = d;
  }

  // ---------------------------------------------------------------- board
  function paintBoard() {
    $("#tkList").classList.add("hidden");
    $("#tkArchive").classList.add("hidden");
    $("#tkSum").classList.add("hidden");
    const kb = $("#kb");
    kb.classList.remove("hidden");
    const keys = issueMap();
    kb.innerHTML = T.columns.map((c) => {
      const cards = T.tasks.filter((t) => t.column_id === c.id && visible(t)).sort(byPos);
      return `<div class="kcol ${c.is_done ? "done" : ""}" data-col="${c.id}">
        <div class="kcol-h" data-col="${c.id}">${headHtml(c)}</div>
        <div class="kadd ${T.adding === c.id ? "" : "hidden"}"><input placeholder="Task title · Enter to add (typing APP-32 links it to that issue)" autocomplete="off"></div>
        <div class="kcards" data-col="${c.id}">${cards.map((t) => cardHtml(t, keys)).join("")}${cards.length ? "" : `<div class="kempty">${c.is_done ? "Tasks you finish stay here for 14 days." : "No cards"}</div>`}</div>
      </div>`;
    }).join("") + `<button class="kcol-new" id="kColNew" title="Add column">${icon("plus")}Column</button>`;
    $$(".kcol", kb).forEach(bindColumn);
    $$(".kcard", kb).forEach(bindCard);
    $("#kColNew").onclick = newColumn;
    if (T.adding) { const inp = $(`.kcol[data-col="${T.adding}"] .kadd input`); if (inp) inp.focus(); }
  }
  function headHtml(c) {
    const cards = T.tasks.filter((t) => t.column_id === c.id && visible(t));
    const all = T.tasks.filter((t) => t.column_id === c.id).length;
    const sec = cards.reduce((s, t) => s + (t.focus_sec || 0), 0);
    const n = cards.length === all ? `${all}` : `${cards.length}/${all}`;
    return `<b class="kname" title="Right-click: column menu">${esc(c.name)}</b>
      <span class="kcount" title="${cards.length === all ? "Number of cards" : "Matching / total cards"}">${c.is_done ? "✓ " : ""}${n}</span>
      ${sec ? `<span class="kfocus" title="Total focus time of the cards in this column">${icon("clock")}${fmtDur(sec)}</span>` : ""}
      <span class="grow"></span>
      <button class="icon-btn kplus" title="Add">${icon("plus")}</button>
      <button class="icon-btn kmenu" title="Column menu">${icon("more")}</button>`;
  }
  function paintHeads() {
    T.columns.forEach((c) => {
      const h = $(`.kcol-h[data-col="${c.id}"]`);
      if (!h) return;
      h.innerHTML = headHtml(c);
      bindHead(h, c);
      const box = $(`.kcards[data-col="${c.id}"]`);
      const empty = $(".kempty", box);
      const has = !!$(".kcard", box);
      if (has && empty) empty.remove();
      if (!has && !empty) box.insertAdjacentHTML("beforeend", `<div class="kempty">No cards</div>`);
    });
  }
  function cardEl(id) { return $(`.kcard[data-id="${id}"]`); }

  // t: the card; its copy of the issue (jira_summary / jira_status / jira_cat) is shown when the issue is no
  // longer in Radar (hidden type, outside the filters), so the card keeps its last known state
  function jiraBadge(key, keys, t) {
    const i = keys.get(key);
    let st = `<span class="badge c-gray">Not in Radar</span>`;
    let why = "This issue is not in Radar; click to open it in Jira";
    if (i) {
      const e = effStatus(i);
      const cls = e.ahead ? (e.ahead.child.status_cat === "done" ? "done" : "indeterminate") : e.cat;
      st = e.status ? `<span class="badge st-${esc(cls)}">${esc(e.ahead ? subAbbr(e.ahead.child.type) + ": " + e.status : e.status)}</span>` : "";
      why = `${i.summary || ""}${e.ahead ? ` · Jira: ${i.status}` : ""}`;
    } else if (t && t.jira_status) {
      st = `<span class="badge st-${esc(t.jira_cat || "new")}">${esc(t.jira_status)}</span>`;
      why = `${t.jira_summary || ""} · last known status (the issue is no longer synced); click to open it in Jira`;
    }
    return `<button class="kjira" data-key="${esc(key)}" title="${esc(why)}"><b>${esc(key)}</b>${st}</button>`;
  }
  const jiraSummary = (t, keys) => { const i = keys.get(t.issue_key); return (i && !i.missing && i.summary) || t.jira_summary || ""; };
  // closed in Jira while the card is still open: only a warning, the card is never moved by itself
  function jiraClosed(t, keys) {
    if (!t.issue_key) return false;
    const col = colById(t.column_id);
    if (col && col.is_done) return false;
    const i = keys.get(t.issue_key);
    return ((i && !i.missing) ? i.status_cat : t.jira_cat) === "done";
  }
  const closedBadge = () => `<span class="badge c-orange kclosed" title="The issue was closed in Jira. The card does not move by itself; if you are finished, move it to Done.">${icon("alert")}Closed in Jira</span>`;

  function cardHtml(t, keys) {
    const col = colById(t.column_id) || {};
    const p = projById(t.project_id);
    const tags = t.tags.map(tagById).filter(Boolean);
    const cl = t.checklist || [];
    const cdone = cl.filter((x) => x.done).length;
    const run = T.session && T.session.task_id === t.id ? T.session : null;
    const meta = [
      dueChip(t),
      window.Rem ? window.Rem.chip(t.id) : "",
      p ? `<span class="badge c-${esc(p.color)} kproj"><span class="tagdot"></span>${esc(p.name)}</span>` : "",
      ...tags.map(tagBadge),
      cl.length ? `<span class="kmini ${cdone === cl.length ? "ok" : ""}" title="Checklist">${icon("check")}${cdone}/${cl.length}</span>` : "",
      t.focus_sec ? `<span class="kmini" title="${t.focus_count} focus session${t.focus_count === 1 ? "" : "s"}">${icon("clock")}${fmtDur(t.focus_sec)}</span>` : "",
      t.note ? `<span class="kmini" title="Has a note">${icon("note")}</span>` : "",
      run ? `<span class="badge c-orange" title="Pomodoro is on this task">${icon("clock")}${run.state === "paused" ? "paused" : "in focus"}</span>` : "",
    ].filter(Boolean).join("");
    const sum = t.issue_key ? jiraSummary(t, keys) : "";
    return `<div class="kcard p${t.priority || 4} ${col.is_done ? "done" : ""} ${S.openTask === t.id ? "open" : ""}" draggable="true" data-id="${t.id}">
      <div class="kc-top"><input type="checkbox" class="kcb" ${col.is_done ? "checked" : ""} title="${col.is_done ? "Undo (move to an open column)" : "Move to Done"}">
        <div class="kc-tt"><div class="kc-title">${esc(t.title)}</div>${sum && sum !== t.title ? `<div class="kc-sum" title="Jira summary">${esc(sum)}</div>` : ""}</div>
        <button class="kplay ${run ? "on" : ""}" title="${run ? (run.state === "paused" ? "Resume" : "Pause") : "Start pomodoro"}">${icon(run && run.state !== "paused" ? "pause" : "play")}</button></div>
      ${t.issue_key ? `<div class="kc-jira">${jiraBadge(t.issue_key, keys, t)}${jiraClosed(t, keys) ? closedBadge() : ""}${notReady(t, keys) ? notReadyBadge(t, keys) : ""}</div>` : ""}
      ${meta ? `<div class="kc-meta">${meta}</div>` : ""}
    </div>`;
  }

  function bindColumn(colEl) {
    const cid = +colEl.dataset.col;
    const c = colById(cid);
    bindHead($(".kcol-h", colEl), c);
    const box = $(".kcards", colEl);
    const inp = $(".kadd input", colEl);
    inp.onkeydown = (ev) => {
      if (ev.key === "Enter" && inp.value.trim()) { ev.preventDefault(); quickAdd(cid, inp); }
      if (ev.key === "Escape") { ev.stopPropagation(); closeAdd(); }
    };
    inp.onblur = () => setTimeout(() => {
      const cur = $(`.kcol[data-col="${cid}"] .kadd input`);  // the board may have been redrawn meanwhile
      if (T.adding === cid && cur && document.activeElement !== cur && !cur.value.trim() && document.hasFocus()) closeAdd();
    }, 150);
    // drag & drop (the browser's own; no library)
    box.addEventListener("dragover", (ev) => {
      if (!T.drag) return;
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "move";
      placeholder(box, ev.clientY);
    });
    box.addEventListener("dragleave", (ev) => { if (!box.contains(ev.relatedTarget)) dropMark(null); });
    box.addEventListener("drop", (ev) => { ev.preventDefault(); drop(box); });
  }
  function bindHead(h, c) {
    $(".kplus", h).onclick = () => openAdd(c.id);
    $(".kmenu", h).onclick = (ev) => { ev.stopPropagation(); columnMenu(ev.currentTarget, c); };
    h.oncontextmenu = (ev) => { ev.preventDefault(); columnMenu(at(ev), c); };
    $(".kname", h).ondblclick = () => renameColumn(c);
  }

  function bindCard(el) {
    if (!el) return;
    const id = +el.dataset.id;
    el.onclick = (ev) => {
      if (ev.target.closest(".kcb")) return;
      if (ev.target.closest(".kplay")) { ev.stopPropagation(); playCard(id); return; }
      const jb = ev.target.closest(".kjira");
      if (jb) { ev.stopPropagation(); openKey(jb.dataset.key); return; }
      openTask(id);
    };
    $(".kcb", el).onchange = (ev) => { ev.stopPropagation(); toggleDone(id); };
    el.oncontextmenu = (ev) => { ev.preventDefault(); cardMenu(ev, id); };
    el.addEventListener("dragstart", (ev) => {
      T.drag = id;
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", String(id));
      setTimeout(() => el.classList.add("dragging"), 0);
    });
    el.addEventListener("dragend", () => { el.classList.remove("dragging"); T.drag = null; dropMark(null); });
  }
  function openKey(key) {
    if (S.issues.some((i) => i.key === key)) openIssue(key);
    else openExternal(jiraUrl(key));
  }

  // ---- drag & drop
  let ph = null;
  function dropMark(box) { if (!box && ph) { ph.remove(); ph = null; } }
  function placeholder(box, y) {
    if (!ph) { ph = document.createElement("div"); ph.className = "kph"; }
    const cards = $$(".kcard:not(.dragging)", box);
    const next = cards.find((c) => { const r = c.getBoundingClientRect(); return y < r.top + r.height / 2; });
    if (next) { if (ph.nextSibling !== next) box.insertBefore(ph, next); }
    else if (ph.parentNode !== box || ph.nextSibling) box.appendChild(ph);
  }
  async function drop(box) {
    const id = T.drag;
    if (!id || !ph || ph.parentNode !== box) { dropMark(null); return; }
    const cid = +box.dataset.col;
    let next = ph.nextElementSibling;
    while (next && (!next.classList.contains("kcard") || next.classList.contains("dragging"))) next = next.nextElementSibling;
    let prev = ph.previousElementSibling;
    while (prev && (!prev.classList.contains("kcard") || prev.classList.contains("dragging"))) prev = prev.previousElementSibling;
    const el = cardEl(id);
    const t = byId(id);
    const fromCol = t.column_id;
    // nothing moved: dropped right where it was
    if (fromCol === cid && el && ((next && el.nextElementSibling === next) || (!next && el === box.lastElementChild) ||
        el.nextElementSibling === ph || el.previousElementSibling === ph)) { dropMark(null); return; }
    if (el) box.insertBefore(el, ph);  // the card is already where the user let it go
    dropMark(null);
    await moveTo(id, cid, next ? { before_id: +next.dataset.id } : prev ? { after_id: +prev.dataset.id } : {});
  }

  // same placement as the server (tasks._place), so the local order matches without reloading the board
  function placeLocal(t, cid, where) {
    const src = t.column_id;
    const list = T.tasks.filter((x) => x.column_id === cid && x.id !== t.id).sort(byPos);
    let pos = list.length;
    const bi = list.findIndex((x) => x.id === where.before_id);
    const ai = list.findIndex((x) => x.id === where.after_id);
    if (where.before_id && bi >= 0) pos = bi;
    else if (where.after_id && ai >= 0) pos = ai + 1;
    else if (where.position !== undefined) pos = Math.max(0, Math.min(where.position, list.length));
    list.splice(pos, 0, t);
    list.forEach((x, n) => { x.position = n; });
    t.column_id = cid;
    if (src !== cid) T.tasks.filter((x) => x.column_id === src).sort(byPos).forEach((x, n) => { x.position = n; });
  }

  async function moveTo(id, cid, where = {}) {
    const t = byId(id);
    if (!t) return;
    const from = t.column_id;
    placeLocal(t, cid, where);
    try {
      const r = await api(`/api/tasks/${id}/move`, { method: "POST", body: Object.assign({ column_id: cid }, where) });
      setDone(r.done);
      if (r.completion_id) {
        tickSound();
        T.completed.unshift({ id: r.completion_id, task_id: id, title: t.title, done_at: new Date().toISOString().slice(0, 19).replace("T", " "), recurring: r.recurred ? 1 : 0 });
        toastAction(r.recurred ? `Repeating task done · next: ${QX().dueText(r.recurred, todayStr())}` : `Done: ${t.title.slice(0, 50)}`, "Undo", () => undo(r.completion_id));
      }
      if (r.recurred) { await loadBoard(); refreshView(); if (S.openTask === id) refreshTaskDrawer(); return; }  // it stayed in its column
      const fresh = r.task;
      if (from !== cid) stale(fresh.issue_key);
      fresh.position = t.position;  // local numbering already follows the drop
      Object.assign(t, fresh);
      setOpenCount(r.open_count);
      const el = cardEl(id);
      const box = $(`.kcards[data-col="${cid}"]`);
      if (el && box && el.parentNode === box) { el.outerHTML = cardHtml(t, issueMap()); bindCard(cardEl(id)); }
      else paintBoard();
      paintHeads();
      if (from !== cid && S.openTask === id) refreshTaskDrawer();
    } catch (e) {
      fail(e);
      await loadBoard();
      paintBoard();
    }
  }

  async function toggleDone(id) {
    const t = byId(id);
    if (!t) return;
    const col = colById(t.column_id);
    if (col && col.is_done) { const o = openCol(); if (o) await moveTo(id, o.id, {}); }
    else {
      if (!doneCol()) { toast("The board has no Done column (make a column the Done column from the column menu)", true); paintBoard(); return; }
      await complete(id);  // newest done on top; a repeating card moves to its next date
    }
  }

  // ---- quick add
  function openAdd(cid) {
    T.adding = cid; T.addedInRow = 0;
    $$(".kadd").forEach((b) => b.classList.toggle("hidden", +b.closest(".kcol").dataset.col !== cid));
    const inp = $(`.kcol[data-col="${cid}"] .kadd input`);
    if (inp) { inp.value = ""; inp.focus(); }
  }
  function closeAdd() {
    T.adding = null;
    $$(".kadd").forEach((b) => b.classList.add("hidden"));
  }
  async function quickAdd(cid, inp) {
    const typed = inp.value.trim();
    // dates, times, !priority, repeats, an existing #project / @tag are understood here too (quick-add rules)
    const pr = QX() ? QX().parse(typed, { today: new Date(), projects: T.projects.filter((p) => !p.archived), tags: S.tags, keys: new Set(S.issues.map((i) => i.project).filter(Boolean)) }) : null;
    let title = pr && pr.title ? pr.title : typed;
    const key = keyInTitle(title);
    if (key && title.toUpperCase() === key) {  // only the key typed: the Jira summary becomes the title
      const i = S.issues.find((x) => x.key === key);
      if (i && i.summary) title = i.summary;
    }
    const body = { title, column_id: cid, position: T.addedInRow };
    if (key) body.issue_key = key;
    if (T.f.projects.length === 1 && T.f.projects[0] !== NO_PROJECT) body.project_id = T.f.projects[0];
    if (pr) {
      if (pr.due_date) body.due_date = pr.due_date;
      if (pr.due_time) body.due_time = pr.due_time;
      if (pr.priority) body.priority = pr.priority;
      if (pr.recur) body.recur = pr.recur;
      if (pr.project && pr.project.id) body.project_id = pr.project.id;
      const tg = pr.tags.filter((x) => x.id).map((x) => x.id);
      if (tg.length) body.tags = tg;
    }
    inp.value = "";
    try {
      const r = await api("/api/tasks", { method: "POST", body });
      stale(key);
      T.addedInRow++;
      T.tasks.filter((x) => x.column_id === cid && x.position >= body.position).forEach((x) => { x.position++; });
      T.tasks.push(r.task);
      setOpenCount(r.open_count);
      if (visible(r.task)) {  // only the new card is drawn; the add box keeps its focus
        const box = $(`.kcards[data-col="${cid}"]`);
        const shown = T.tasks.filter((x) => x.column_id === cid && visible(x)).sort(byPos);
        const next = shown[shown.indexOf(r.task) + 1];
        const nextEl = next && cardEl(next.id);
        if (nextEl) nextEl.insertAdjacentHTML("beforebegin", cardHtml(r.task, issueMap()));
        else box.insertAdjacentHTML("beforeend", cardHtml(r.task, issueMap()));
        bindCard(cardEl(r.task.id));
        paintHeads();
      } else toast("Task added, but it is hidden on the board by the selected filters.");
    } catch (e) {
      if (/already on the board/.test(e.message)) {
        inp.value = typed;
        toast(`${key} is already on a card on the board.`, true);
        const t = T.tasks.find((x) => x.issue_key === key);
        if (t) flashCard(t.id);
      } else { inp.value = typed; fail(e); }
    }
  }
  function flashCard(id) {
    const el = cardEl(id);
    if (!el) return;
    el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  }

  // ---------------------------------------------------------------- menus
  function cardMenu(ev, id) {
    const t = byId(id) || (T.archive || []).find((x) => x.id === id);
    if (!t) return;
    const anchor = at(ev);
    const run = T.session && T.session.task_id === id;
    showMenu(anchor, [
      { hint: t.title.slice(0, 60) },
      { label: "Open", icon: "list", onClick: () => openTask(id) },
      ...(run ? [
        T.session.state === "paused" ? { label: "Resume focus", icon: "play", onClick: () => window.Pomo.resume() }
          : { label: "Pause focus", icon: "pause", onClick: () => window.Pomo.pause() },
        { label: "End focus", icon: "stop", onClick: () => window.Pomo.stop() }]
        : [{ label: "Start pomodoro", icon: "play", onClick: () => window.Pomo.start(id, t.title) }]),
      ...(isOpen(t) ? [{ label: t.recur ? "Complete (moves to the next date)" : "Complete", icon: "check", right: "Space", onClick: () => complete(id) }] : []),
      "sep",
      ...(t.archived ? [] : [{ label: "Due date", icon: "clock", right: "›", onClick: () => dueMenu(anchor, t) },
        { label: "Priority", icon: "alert", right: "›", onClick: () => prioMenu(anchor, t) },
        { label: t.recur ? `Repeat: ${QX().recurLabel(t.recur)}` : "Repeat", icon: "refresh", right: "›", onClick: () => repeatMenu(anchor, t) },
        { label: "Remind me…", icon: "bell", onClick: () => window.Rem.forTask(t) }]),
      ...(t.archived ? [] : [{ label: "Move to column", icon: "board", right: "›", onClick: () => showMenu(anchor, [{ hint: "Move to column" },
        ...T.columns.filter((c) => c.id !== t.column_id).map((c) => ({ label: c.name, onClick: () => moveTo(id, c.id, {}) }))]) }]),
      { label: "Project", icon: "folder", right: "›", onClick: () => projectMenu(anchor, t) },
      { label: "Tag", icon: "tag", right: "›", onClick: () => taskTagMenu(anchor, t) },
      ...(t.issue_key ? [{ label: "Open in Jira", icon: "external", onClick: () => openExternal(jiraUrl(t.issue_key)) }] : []),
      "sep",
      { label: "Copy title", icon: "file", onClick: () => copyText(t.issue_key ? `${t.issue_key} ${t.title}` : t.title, "Title") },
      t.archived ? { label: "Unarchive", icon: "archive", onClick: () => setArchived(t, false) }
        : { label: "Archive", icon: "archive", onClick: () => setArchived(t, true) },
      { label: "Delete", icon: "trash", onClick: () => deleteTask(t) },
    ]);
  }
  function projectMenu(anchor, t) {
    showMenu(anchor, [{ hint: "Project" },
      ...T.projects.filter((p) => !p.archived).map((p) => ({ label: `${p.id === t.project_id ? "✓ " : ""}${p.name}`, icon: "folder", onClick: () => patch(t.id, { project_id: p.id }).catch(fail) })),
      { label: `${t.project_id ? "" : "✓ "}No project`, onClick: () => patch(t.id, { project_id: null }).catch(fail) },
      "sep",
      { label: "New project…", icon: "plus", onClick: async () => { const id = await newProject(); if (id) patch(t.id, { project_id: id }).catch(fail); } },
    ]);
  }
  function taskTagMenu(anchor, t) {
    showMenu(anchor, [
      ...(S.tags.length ? [{ hint: "Click: add · click a ✓ one: remove" }] : []),
      ...S.tags.map((g) => {
        const on = t.tags.includes(g.id);
        return { label: `${on ? "✓ " : ""}${g.name}`, icon: "tag", onClick: () => patch(t.id, { tags: on ? t.tags.filter((x) => x !== g.id) : [...t.tags, g.id] }).then(refreshIfOpen(t.id)).catch(fail) };
      }),
      ...(S.tags.length ? ["sep"] : []),
      { label: "New tag…", icon: "plus", onClick: async () => {
        const g = await newTag();
        if (g) patch(t.id, { tags: [...t.tags, g] }).then(refreshIfOpen(t.id)).catch(fail);
      } },
    ]);
  }
  const refreshIfOpen = (id) => () => { if (S.openTask === id) refreshTaskDrawer(); };
  async function newTag() {
    const v = await formModal({ title: "New tag", text: "Tags are shared with the Issues screen.", fields: [{ name: "name", label: "Tag name", placeholder: "e.g. urgent, waiting" }], ok: "Create" });
    if (!v || !v.name.trim()) return null;
    try {
      const r = await api("/api/tags", { method: "POST", body: { name: v.name, color: S.colors[S.tags.length % S.colors.length] } });
      S.tags = r.tags;
      return r.id;
    } catch (e) { fail(e); return null; }
  }
  async function setArchived(t, on) {
    try {
      await patch(t.id, { archived: on });
      toast(on ? "Task archived (you can restore it from Archive)" : "Task unarchived");
      if (S.openTask === t.id) refreshTaskDrawer();
    } catch (e) { fail(e); }
  }
  async function deleteTask(t) {
    const extra = t.focus_count ? ` Its ${t.focus_count} focus record${t.focus_count === 1 ? "" : "s"} (${fmtDur(t.focus_sec)}) will be deleted too.` : "";
    if (!(await confirmDialog(`Delete task "${t.title}"?${extra} This cannot be undone; use Archive if you want to keep it.`, "Delete"))) return;
    try {
      const r = await api(`/api/tasks/${t.id}`, { method: "DELETE" });
      stale(t.issue_key);
      T.tasks = T.tasks.filter((x) => x.id !== t.id);
      if (T.archive) T.archive = T.archive.filter((x) => x.id !== t.id);
      setOpenCount(r.open_count);
      if (S.openTask === t.id) closeDrawer();
      refreshView();
      toast("Task deleted");
    } catch (e) { fail(e); }
  }

  // pomodoro: the counter (pomodoro.js) owns the clock; cards follow it through the "pf:pomodoro" event
  function playCard(id) {
    const t = byId(id) || (T.archive || []).find((x) => x.id === id);
    const run = T.session && T.session.task_id === id ? T.session : null;
    if (run) return run.state === "paused" ? window.Pomo.resume() : window.Pomo.pause();
    window.Pomo.start(id, t ? t.title : "");
  }
  document.addEventListener("pf:pomodoro", (ev) => {
    const { session, prev, ended } = ev.detail;
    T.session = session;
    if (!T.loaded) return;
    const closed = new Set();  // cards whose focus time changed: read again
    if (ended && ended.task_id) closed.add(ended.task_id);
    if (prev && prev.task_id && (!session || session.id !== prev.id)) closed.add(prev.task_id);
    if (ended || (prev && (!session || session.id !== prev.id))) focusChanged();
    const touched = new Set([prev && prev.task_id, session && session.task_id].filter((x) => x && !closed.has(x)));
    closed.forEach((id) => api(`/api/tasks/${id}`).then((r) => {
      putTask(r.task);
      if (S.openTask === id) refreshTaskDrawer();
    }).catch(() => {}));
    touched.forEach((id) => { const t = byId(id); if (t && !T.showArchive) putTask(t); });
    if (S.openTask && touched.has(S.openTask)) refreshTaskDrawer();
  });

  // manual corrections (a forgotten counter): add / change / delete a focus record on the card
  function sessionForm(title, s) {
    const pad = (n) => String(n).padStart(2, "0");
    const focusMin = (S.cfg.pomodoro && S.cfg.pomodoro.focus_min) || 25;
    const x = new Date(Date.now() - focusMin * 60000);
    const start = s ? s.started : `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())} ${pad(x.getHours())}:${pad(x.getMinutes())}`;
    return formModal({
      title, text: "A record added or corrected by hand counts as a completed pomodoro; nothing is written to Jira.",
      fields: [
        { name: "date", label: "Date", type: "date", value: start.slice(0, 10) },
        { name: "time", label: "Start time", type: "time", value: start.slice(11, 16) },
        { name: "minutes", label: "Duration (min)", type: "number", value: s ? Math.max(1, Math.round(s.actual_sec / 60)) : focusMin },
      ], ok: "Save",
    });
  }
  async function afterSessionEdit(id) {
    const r = await api(`/api/tasks/${id}`);
    putTask(r.task);
    if (S.openTask === id) renderTaskDrawer(r.task, true);
    window.Pomo.sync();  // today's count under the counter
    focusChanged();
  }
  async function addSession(id) {
    const v = await sessionForm("Add focus record", null);
    if (!v) return;
    try {
      await api("/api/pomodoro/sessions", { method: "POST", body: { task_id: id, started: `${v.date} ${v.time}`, minutes: v.minutes } });
      await afterSessionEdit(id);
      toast("Focus record added");
    } catch (e) { fail(e); }
  }
  async function editSession(id, s) {
    const v = await sessionForm("Correct focus record", s);
    if (!v) return;
    try {
      await api(`/api/pomodoro/sessions/${s.id}`, { method: "PATCH", body: { started: `${v.date} ${v.time}`, minutes: v.minutes } });
      await afterSessionEdit(id);
      toast("Focus record updated");
    } catch (e) { fail(e); }
  }
  async function deleteSession(id, s) {
    const when = `${fmtDate(s.started)} ${(s.started || "").slice(11, 16)}`;
    if (!(await confirmDialog(`Delete the focus record that started at ${when} (${fmtDur(s.actual_sec) || "<1 min"})? This cannot be undone.`, "Delete"))) return;
    try {
      await api(`/api/pomodoro/sessions/${s.id}`, { method: "DELETE" });
      await afterSessionEdit(id);
      toast("Focus record deleted");
    } catch (e) { fail(e); }
  }

  // ---------------------------------------------------------------- columns
  function columnMenu(anchor, c) {
    const idx = T.columns.indexOf(c);
    showMenu(anchor, [
      { hint: c.name },
      { label: "Add card", icon: "plus", onClick: () => openAdd(c.id) },
      { label: "Rename", icon: "edit", onClick: () => renameColumn(c) },
      { label: c.is_done ? "Unset as Done column" : "Make Done column", icon: "check", onClick: async () => {
        try { T.columns = (await api(`/api/columns/${c.id}`, { method: "PATCH", body: { is_done: !c.is_done } })).columns; await loadBoard(); paintBoard(); } catch (e) { fail(e); }
      } },
      ...(idx > 0 ? [{ label: "Move left", icon: "back", onClick: () => orderColumn(c, -1) }] : []),
      ...(idx < T.columns.length - 1 ? [{ label: "Move right", icon: "chev-right", onClick: () => orderColumn(c, 1) }] : []),
      "sep",
      { label: "New column…", icon: "plus", onClick: newColumn },
      { label: "Delete column", icon: "trash", onClick: async () => {
        if (!(await confirmDialog(`Delete column "${c.name}"? (The column must be empty; archived cards count too.)`, "Delete"))) return;
        try { T.columns = (await api(`/api/columns/${c.id}`, { method: "DELETE" })).columns; paintBoard(); } catch (e) { fail(e); }
      } },
    ]);
  }
  async function renameColumn(c) {
    const v = await formModal({ title: "Rename column", fields: [{ name: "name", label: "Column name", value: c.name }], ok: "Save" });
    if (!v || !v.name.trim()) return;
    try { T.columns = (await api(`/api/columns/${c.id}`, { method: "PATCH", body: { name: v.name } })).columns; paintBoard(); } catch (e) { fail(e); }
  }
  async function orderColumn(c, dir) {
    const ids = T.columns.map((x) => x.id);
    const i = ids.indexOf(c.id);
    [ids[i], ids[i + dir]] = [ids[i + dir], ids[i]];
    try { T.columns = (await api("/api/columns/order", { method: "POST", body: { ids } })).columns; paintBoard(); } catch (e) { fail(e); }
  }
  async function newColumn() {
    const v = await formModal({ title: "New column", text: "The column is added at the end of the board; you can move it left from the column menu.", fields: [{ name: "name", label: "Column name", placeholder: "e.g. Waiting, In test" }], ok: "Add" });
    if (!v || !v.name.trim()) return;
    try { T.columns = (await api("/api/columns", { method: "POST", body: { name: v.name } })).columns; paintBoard(); } catch (e) { fail(e); }
  }

  // ---------------------------------------------------------------- projects
  async function newProject() {
    const v = await formModal({ title: "New project", fields: [{ name: "name", label: "Project name", placeholder: "e.g. Backend, DEMO-APP, Release, personal" }], ok: "Create" });
    if (!v || !v.name.trim()) return null;
    try {
      const r = await api("/api/projects", { method: "POST", body: { name: v.name, color: S.colors[T.projects.length % S.colors.length] } });
      T.projects = r.projects;
      paintBar();
      return r.id;
    } catch (e) { fail(e); return null; }
  }
  function projectsDialog() {
    const m = $("#modal");
    const paint = () => {
      const counts = {};
      T.tasks.forEach((t) => { if (t.project_id) counts[t.project_id] = (counts[t.project_id] || 0) + 1; });
      m.innerHTML = `<h3>Projects</h3><p class="muted small">Change the order with the arrows. An archived project is hidden from new cards and the filter; its cards stay. Cards of a deleted project become "No project".</p>
        <div class="pj-list">${T.projects.length ? T.projects.map((p, n) => `<div class="list-row pj-row ${p.archived ? "arch" : ""}" data-p="${p.id}">
          <span class="color-pick">${S.colors.map((c) => `<button class="c-${c} ${p.color === c ? "on" : ""}" data-c="${c}" title="${c}"></button>`).join("")}</span>
          <input class="inline-edit grow" value="${esc(p.name)}">
          <span class="muted small">${counts[p.id] || 0} cards</span>
          <button class="icon-btn pjUp" title="Up" ${n ? "" : "disabled"}>▲</button><button class="icon-btn pjDown" title="Down" ${n < T.projects.length - 1 ? "" : "disabled"}>▼</button>
          <button class="icon-btn pjArch" title="${p.archived ? "Unarchive" : "Archive"}">${icon("archive")}</button>
          <button class="icon-btn pjDel" title="Delete">${icon("trash")}</button></div>`).join("") : `<div class="muted small">No projects yet.</div>`}</div>
        <div class="row-gap" style="margin-top:12px"><input id="pjNew" class="grow" placeholder="New project (e.g. Backend, DEMO, DEMO-APP, Release, Partner, personal)" autocomplete="off"><button class="btn" id="pjAdd">${icon("plus")}Add</button></div>
        <div class="actions"><button class="btn primary" data-a="ok">Close</button></div>`;
      const save = async (pid, body) => {
        try { T.projects = (await api(`/api/projects/${pid}`, { method: "PATCH", body })).projects; paint(); afterProjects(); } catch (e) { fail(e); paint(); }
      };
      $$(".pj-row", m).forEach((row) => {
        const pid = +row.dataset.p;
        $$(".color-pick button", row).forEach((b) => b.onclick = () => save(pid, { color: b.dataset.c }));
        const inp = $("input", row);
        inp.onchange = () => save(pid, { name: inp.value });
        inp.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); ev.stopPropagation(); inp.blur(); } };
        $(".pjArch", row).onclick = () => save(pid, { archived: !projById(pid).archived });
        const move = async (dir) => {
          const ids = T.projects.map((x) => x.id);
          const i = ids.indexOf(pid);
          [ids[i], ids[i + dir]] = [ids[i + dir], ids[i]];
          try { T.projects = (await api("/api/projects/order", { method: "POST", body: { ids } })).projects; paint(); afterProjects(); } catch (e) { fail(e); }
        };
        $(".pjUp", row).onclick = () => move(-1);
        $(".pjDown", row).onclick = () => move(1);
        $(".pjDel", row).onclick = async () => {
          const p = projById(pid);
          close();
          const ok = await confirmDialog(`Delete project "${p.name}"? ${counts[pid] || 0} card${(counts[pid] || 0) === 1 ? "" : "s"} will become "No project".`, "Delete");
          if (ok) {
            try {
              T.projects = (await api(`/api/projects/${pid}`, { method: "DELETE" })).projects;
              T.tasks.forEach((t) => { if (t.project_id === pid) t.project_id = null; });
              T.f.projects = T.f.projects.filter((x) => x !== pid); saveFilter();
              afterProjects();
            } catch (e) { fail(e); }
          }
          projectsDialog();
        };
      });
      const add = async () => {
        const name = $("#pjNew").value.trim();
        if (!name) return;
        try {
          T.projects = (await api("/api/projects", { method: "POST", body: { name, color: S.colors[T.projects.length % S.colors.length] } })).projects;
          paint(); afterProjects();
          $("#pjNew").focus();
        } catch (e) { fail(e); }
      };
      $("#pjAdd").onclick = add;
      $("#pjNew").onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); ev.stopPropagation(); add(); } };
      $('[data-a="ok"]', m).onclick = close;
    };
    const close = () => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); };
    const onKey = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); close(); } };
    document.addEventListener("keydown", onKey, true);
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") close(); };
    $("#modalBack").classList.remove("hidden");
    paint();
  }
  function afterProjects() { paintBar(); refreshView(); if (S.openTask) refreshTaskDrawer(); }

  // ---------------------------------------------------------------- archive
  async function toggleArchive() {
    T.showArchive = !T.showArchive;
    if (T.showArchive) T.showSummary = false;
    paintBar();
    paintToday();
    if (!T.showArchive) { refreshView(); return; }
    $("#tkList").classList.add("hidden");
    $("#kb").classList.add("hidden");
    $("#tkSum").classList.add("hidden");
    $("#tkArchive").classList.remove("hidden");
    $("#tkArchive").innerHTML = `<div class="muted small pad">Loading…</div>`;
    try { T.archive = (await api("/api/tasks?archived=1")).tasks; paintArchive(); } catch (e) { fail(e); }
  }
  function paintArchive() {
    $("#tkList").classList.add("hidden");
    $("#kb").classList.add("hidden");
    $("#tkSum").classList.add("hidden");
    const box = $("#tkArchive");
    box.classList.remove("hidden");
    if (!T.archive) return;
    const keys = issueMap();
    const list = T.archive.filter(visible);
    box.innerHTML = `<div class="muted small" style="margin-bottom:8px">${list.length} / ${T.archive.length} tasks · archived by hand or finished more than 14 days ago. Search and filters work here too.</div>
      ${list.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>Task</th><th>Project</th><th>Jira</th><th>Status</th><th>Focus</th><th></th></tr></thead><tbody>
      ${list.map((t) => {
        const p = projById(t.project_id);
        const col = colById(t.column_id);
        const st = t.archived ? `Archived${t.updated ? " · " + fmtDate(t.updated) : ""}` : `Done · ${fmtDate(t.done_at)}`;
        return `<tr data-id="${t.id}"><td class="sum"><div class="t">${esc(t.title)}</div></td>
          <td>${p ? `<span class="badge c-${esc(p.color)}"><span class="tagdot"></span>${esc(p.name)}</span>` : ""}</td>
          <td>${t.issue_key ? jiraBadge(t.issue_key, keys, t) : ""}</td>
          <td class="nowrap small muted">${esc(st)}${col ? " · " + esc(col.name) : ""}</td>
          <td class="nowrap small">${fmtDur(t.focus_sec)}</td>
          <td class="nowrap">${t.archived ? `<button class="btn small-btn arBack">Back to board</button>` : `<button class="btn small-btn arBack" title="Moves to the first open column">Reopen</button>`}</td></tr>`;
      }).join("")}</tbody></table></div>` : `<div class="empty"><h3>Archive is empty</h3><div>Tasks you archive or finished more than 14 days ago are kept here.</div></div>`}`;
    $$("tr[data-id]", box).forEach((tr) => {
      const id = +tr.dataset.id;
      const t = T.archive.find((x) => x.id === id);
      tr.onclick = (ev) => {
        const jb = ev.target.closest(".kjira");
        if (jb) { openKey(jb.dataset.key); return; }
        if (ev.target.closest(".arBack")) { restore(t); return; }
        openTask(id);
      };
      tr.oncontextmenu = (ev) => { ev.preventDefault(); cardMenu(ev, id); };
    });
  }
  async function restore(t) {
    try {
      if (t.archived) await patch(t.id, { archived: false });
      if (!t.archived && t.done_at) {
        const o = openCol();
        const r = await api(`/api/tasks/${t.id}/move`, { method: "POST", body: { column_id: o.id } });
        stale(t.issue_key);
        putTask(r.task); setOpenCount(r.open_count);
      }
      toast("Task is back on the board");
    } catch (e) { fail(e); }
  }

  // ---------------------------------------------------------------- work summary (Today strip + Summary view)
  // Finished focus only (the running counter is added when it ends). The server sends rows per day and task;
  // days / projects / tasks are added up here, so the board's filters apply to the Summary view as well.
  const pad2 = (n) => String(n).padStart(2, "0");
  const ymd = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  function mondayOf(d) {
    const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    x.setDate(x.getDate() - ((x.getDay() + 6) % 7));
    return x;
  }
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const goalSec = () => { const p = (S.cfg && S.cfg.pomodoro) || {}; return (p.daily_goal || 0) * (p.focus_min || 25) * 60; };
  const goalCount = () => ((S.cfg && S.cfg.pomodoro) || {}).daily_goal || 0;
  const NO_TASK = { id: 0, title: "Focus without a task", issue_key: null, project_id: null, tags: [], note: "" };

  // per-task totals of a summary answer; filtered: only cards the board's filters let through
  function sumTasks(data, filtered, day) {
    const meta = new Map(data.tasks.map((t) => [t.id, t]));
    const out = new Map();
    data.rows.forEach((r) => {
      if (day && r.day !== day) return;
      const id = r.task_id || 0;
      const t = id ? (byId(id) || meta.get(id) || { id, title: "(deleted task)", tags: [] }) : NO_TASK;
      if (filtered && !visible(Object.assign({ note: "" }, t))) return;
      const e = out.get(id) || { t, sec: 0, count: 0, days: new Set() };
      e.sec += r.sec; e.count += r.count; e.days.add(r.day);
      out.set(id, e);
    });
    return [...out.values()].sort((a, b) => b.sec - a.sec || a.t.id - b.t.id);
  }

  // Today: a one-line strip above the board (always all tasks, like the counter's "✓ 3/8")
  async function loadToday() {
    const seq = (T.todaySeq = (T.todaySeq || 0) + 1);
    const d = ymd(new Date());
    try {
      const r = await api(`/api/pomodoro/summary?from=${d}&to=${d}`);
      if (seq === T.todaySeq) { T.today = r; paintToday(); }
    } catch (e) { /* the strip is optional: keep the last one */ }
  }
  function paintToday() {
    const box = $("#tkToday");
    if (!box) return;
    box.classList.toggle("hidden", T.showArchive || T.showSummary);
    if (!T.today) { box.innerHTML = ""; return; }
    const list = sumTasks(T.today, false);
    const sec = list.reduce((s, e) => s + e.sec, 0), count = list.reduce((s, e) => s + e.count, 0);
    const goal = goalCount(), pct = goal ? Math.min(100, Math.round((count / goal) * 100)) : 0;
    const top = list.slice(0, 3).map((e) => `<button class="tt-task ${e.t.id ? "" : "none"}" data-id="${e.t.id}" title="${esc(e.t.title)}${e.t.issue_key ? " · " + esc(e.t.issue_key) : ""} · ${e.count} pomodoro">
        ${e.t.issue_key ? `<b>${esc(e.t.issue_key)}</b>` : ""}<span class="tt-name">${esc(e.t.issue_key && e.t.title === (e.t.jira_summary || "") ? "" : e.t.title)}</span><span class="muted">${fmtDur(e.sec)}</span></button>`).join("");
    const dn = T.done;
    const tasksStat = dn ? `<span class="tt-stat" title="Tasks ticked today${dn.goal ? " / daily goal (Settings › Tasks: daily goal)" : ""}">${icon("check")}${dn.today}${dn.goal ? "/" + dn.goal : ""} task${dn.today === 1 && !dn.goal ? "" : "s"}
        ${dn.goal ? `<span class="tt-goal ok"><span style="width:${Math.min(100, Math.round((dn.today / dn.goal) * 100))}%"></span></span>` : ""}</span>
        ${dn.streak ? `<span class="tt-stat tt-streak" title="Days in a row that reached the daily task goal (days off do not break it)">${icon("chart")}${dn.streak}-day streak</span>` : ""}` : "";
    box.innerHTML = `<b class="tt-h">Today</b>${tasksStat}
      ${sec ? `<span class="tt-stat" title="Total of focus finished today (the running timer is added when it ends)">${icon("clock")}${fmtDur(sec)} focus</span>
        <span class="tt-stat" title="Completed pomodoros${goal ? " / daily goal (Settings › Pomodoro)" : ""}">${icon("check")}${count}${goal ? "/" + goal : ""} pomodoro${count === 1 && !goal ? "" : "s"}
          ${goal ? `<span class="tt-goal"><span style="width:${pct}%"></span></span>` : ""}</span>
        <span class="tt-sep">Most:</span><span class="tt-top">${top}</span>`
      : `<span class="muted">No focus yet${goal ? ` · goal ${goal} pomodoros` : ""}. Start a pomodoro with ▶ on a card.</span>`}
      <span class="grow"></span>
      <button class="btn ghost small-btn" id="ttWeek">${icon("chart")}Weekly summary</button>`;
    $$(".tt-task", box).forEach((b) => b.onclick = () => { if (+b.dataset.id) openTask(+b.dataset.id); });
    $("#ttWeek").onclick = () => toggleSummary(true);
  }

  // Summary: one week (Monday–Sunday), day bars stacked by project, project shares, task list, CSV export
  async function toggleSummary(on) {
    T.showSummary = on === undefined ? !T.showSummary : on;
    if (T.showSummary) { T.showArchive = false; T.sumDay = null; }
    if (!T.sumWeek) T.sumWeek = mondayOf(new Date());
    paintBar();
    if (!T.showSummary) { paintToday(); refreshView(); return; }
    paintToday();
    await loadSummary();
  }
  async function loadSummary() {
    const seq = (T.sumSeq = (T.sumSeq || 0) + 1);
    $("#tkList").classList.add("hidden");
    $("#kb").classList.add("hidden");
    $("#tkArchive").classList.add("hidden");
    const box = $("#tkSum");
    box.classList.remove("hidden");
    if (!T.sum) box.innerHTML = `<div class="muted small pad">Loading…</div>`;
    try {
      const r = await api(`/api/pomodoro/summary?from=${ymd(T.sumWeek)}&to=${ymd(addDays(T.sumWeek, 6))}`);
      if (seq !== T.sumSeq) return;
      T.sum = r;
      if (T.sumDay && (T.sumDay < r.from || T.sumDay > r.to)) T.sumDay = null;
      if (T.showSummary) paintSummary();
    } catch (e) { fail(e); }
  }
  function weekTitle(mon) {
    const sun = addDays(mon, 6);
    const thisWeek = ymd(mon) === ymd(mondayOf(new Date()));
    const span = mon.getMonth() === sun.getMonth()
      ? `${mon.getDate()} – ${sun.getDate()} ${MONTHS[sun.getMonth()]} ${sun.getFullYear()}`
      : `${mon.getDate()} ${MONTHS[mon.getMonth()]} – ${sun.getDate()} ${MONTHS[sun.getMonth()]} ${sun.getFullYear()}`;
    return (thisWeek ? "This week · " : "") + span;
  }
  function paintSummary() {
    $("#tkList").classList.add("hidden");
    $("#kb").classList.add("hidden");
    $("#tkArchive").classList.add("hidden");
    const box = $("#tkSum");
    box.classList.remove("hidden");
    const data = T.sum;
    if (!data) return;
    const keys = issueMap();
    const mon = T.sumWeek;
    const days = [...Array(7)].map((_, n) => ymd(addDays(mon, n)));
    const today = ymd(new Date());
    const meta = new Map(data.tasks.map((t) => [t.id, t]));
    const card = (id) => (id ? (byId(id) || meta.get(id) || { id, title: "(deleted task)", tags: [] }) : NO_TASK);
    const rows = data.rows.filter((r) => visible(Object.assign({ note: "" }, card(r.task_id || 0))));
    // per day and project (bars), per project (shares)
    const perDay = new Map(days.map((d) => [d, { sec: 0, count: 0, parts: new Map() }]));
    const perProj = new Map();
    rows.forEach((r) => {
      const pid = card(r.task_id || 0).project_id || NO_PROJECT;
      const d = perDay.get(r.day);
      if (d) { d.sec += r.sec; d.count += r.count; d.parts.set(pid, (d.parts.get(pid) || 0) + r.sec); }
      perProj.set(pid, (perProj.get(pid) || 0) + r.sec);
    });
    const total = rows.reduce((s, r) => s + r.sec, 0), count = rows.reduce((s, r) => s + r.count, 0);
    const doneRows = (data.done || []).filter((r) => visible(Object.assign({ note: "" }, r.task_id ? card(r.task_id) : NO_TASK)));
    const doneDay = new Map();
    doneRows.forEach((r) => doneDay.set(r.day, (doneDay.get(r.day) || 0) + r.count));
    const doneCount = doneRows.reduce((s, r) => s + r.count, 0);
    const worked = [...perDay.values()].filter((d) => d.sec).length;
    const goal = goalSec();
    const max = Math.max(goal, ...[...perDay.values()].map((d) => d.sec), 1);
    const projName = (pid) => (pid === NO_PROJECT ? "No project" : (projById(pid) || {}).name || "?");
    const projColor = (pid) => (pid === NO_PROJECT ? "gray" : (projById(pid) || {}).color || "gray");
    const projOrder = [...perProj.entries()].sort((a, b) => b[1] - a[1]);
    const list = sumTasks({ rows, tasks: data.tasks }, false, T.sumDay);
    const listSec = list.reduce((s, e) => s + e.sec, 0);

    const bars = days.map((d, n) => {
      const x = perDay.get(d);
      const segs = projOrder.filter(([pid]) => x.parts.get(pid)).map(([pid]) => {
        const s = x.parts.get(pid);
        return `<span class="sm-fill c-${esc(projColor(pid))}" style="height:${(s / max) * 100}%" title="${esc(projName(pid))} · ${fmtDur(s)}"></span>`;
      }).join("");
      return `<button class="sm-day ${d === today ? "today" : ""} ${T.sumDay === d ? "on" : ""} ${d > today ? "future" : ""}" data-d="${d}"
          title="${DAY_NAMES[n]} ${fmtDate(d)} · ${x.sec ? fmtDur(x.sec) + " · " + x.count + " pomodoro" + (x.count === 1 ? "" : "s") : "no focus"}${T.sumDay === d ? " · click again for the whole week" : " · click to show only this day's tasks"}">
        <span class="sm-val">${x.sec ? fmtDur(x.sec) : ""}${doneDay.get(d) ? `<i class="sm-done" title="Tasks ticked">✓${doneDay.get(d)}</i>` : ""}</span>
        <span class="sm-col">${segs}${goal ? `<i class="sm-gl" style="bottom:${(goal / max) * 100}%"></i>` : ""}</span>
        <span class="sm-lbl"><b>${DAY_NAMES[n]}</b> ${d.slice(8, 10)}.${d.slice(5, 7)}</span></button>`;
    }).join("");

    const csvFrom = T.csvFrom || data.from, csvTo = T.csvTo || data.to;
    box.innerHTML = `
      <div class="sm-head">
        <button class="icon-btn" id="smPrev" title="Previous week">${icon("back")}</button>
        <b class="sm-title">${esc(weekTitle(mon))}</b>
        <button class="icon-btn" id="smNext" title="Next week">${icon("chev-right")}</button>
        ${ymd(mon) === ymd(mondayOf(new Date())) ? "" : `<button class="btn ghost small-btn" id="smNow">Back to this week</button>`}
        <span class="grow"></span>
        ${filterDirty() ? `<span class="badge c-orange" title="The search and filters in the top bar apply to the summary too">Filter applied</span>` : ""}
      </div>
      <div class="pkg-stats">
        <div class="stat"><span>Total focus</span><b>${fmtDur(total) || "0 min"}</b><span>${worked} day${worked === 1 ? "" : "s"} worked</span></div>
        <div class="stat"><span>Pomodoro</span><b>${count}</b><span>${goalCount() ? `daily goal ${goalCount()} · weekly ${goalCount() * 5} (5 work days)` : "no daily goal"}</span></div>
        <div class="stat"><span>Daily average</span><b>${worked ? fmtDur(total / worked) : "—"}</b><span>on days worked</span></div>
        <div class="stat"><span>Completed</span><b>${doneCount}</b><span>${sumTasks({ rows, tasks: data.tasks }, false).filter((e) => e.t.id).length} tasks with focus</span></div>
      </div>
      <div class="sm-grid">
        <div class="panel sm-panel">
          <h4>By day</h4>
          <div class="sm-bars">${bars}</div>
          ${goal ? `<div class="muted small sm-note"><span class="sm-dash"></span>Daily goal: ${goalCount()} pomodoros ≈ ${fmtDur(goal)}</div>` : ""}
        </div>
        <div class="panel sm-panel">
          <h4>By project</h4>
          ${projOrder.length ? `<div class="sm-projs">${projOrder.map(([pid, s]) => `<div class="sm-proj">
              <span class="badge c-${esc(projColor(pid))}"><span class="tagdot"></span>${esc(projName(pid))}</span>
              <span class="sm-track"><span class="sm-fill c-${esc(projColor(pid))}" style="width:${(s / total) * 100}%"></span></span>
              <span class="nowrap small">${fmtDur(s)}</span><span class="muted small sm-pct">${Math.round((s / total) * 100)}%</span></div>`).join("")}</div>`
            : `<div class="muted small">No focus records this week.</div>`}
        </div>
      </div>
      <div class="panel sm-panel">
        <div class="sm-lh"><h4>${T.sumDay ? `${DAY_NAMES[days.indexOf(T.sumDay)]} ${fmtDate(T.sumDay)} · tasks` : "Tasks"}</h4>
          ${T.sumDay ? `<button class="btn ghost small-btn" id="smAll">${icon("x")}Whole week</button>` : ""}
          <span class="grow"></span><span class="muted small">${list.length} record${list.length === 1 ? "" : "s"} · ${fmtDur(listSec) || "0 min"}</span></div>
        ${list.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>Task</th><th>Project</th><th>Jira</th><th class="num">Duration</th><th class="num">Pomodoros</th><th class="num">Days</th><th></th></tr></thead><tbody>
          ${list.map((e) => {
            const p = projById(e.t.project_id);
            return `<tr data-id="${e.t.id}" class="${e.t.id ? "" : "none"}"><td class="sum"><div class="t">${e.t.id ? "" : `<span class="muted">`}${esc(e.t.title)}${e.t.id ? "" : "</span>"}</div></td>
              <td>${p ? `<span class="badge c-${esc(p.color)}"><span class="tagdot"></span>${esc(p.name)}</span>` : ""}</td>
              <td>${e.t.issue_key ? jiraBadge(e.t.issue_key, keys, e.t) : ""}</td>
              <td class="num nowrap">${fmtDur(e.sec)}</td><td class="num">${e.count}</td><td class="num">${e.days.size}</td>
              <td class="sm-share"><span class="sm-track"><span class="sm-fill c-blue" style="width:${listSec ? (e.sec / listSec) * 100 : 0}%"></span></span></td></tr>`;
          }).join("")}</tbody></table></div>` : `<div class="muted small">${filterDirty() ? "No focus records match the filter." : "No focus records in this range."}</div>`}
      </div>
      <div class="panel sm-panel">
        <h4>Export to Excel (CSV)</h4>
        <div class="muted small" style="margin-bottom:8px">Day, project, task, Jira key, duration (minutes and hours), pomodoros · one row per day and task. Filters are not applied to the CSV; all focus records are included.</div>
        <div class="row-gap">
          <label class="field inline"><span>From</span><input type="date" id="smFrom" value="${esc(csvFrom)}"></label>
          <label class="field inline"><span>To</span><input type="date" id="smTo" value="${esc(csvTo)}"></label>
          <div class="chips" id="smRange"><button data-r="week">This week</button><button data-r="month">This month</button><button data-r="last">Last month</button></div>
          <a class="btn" id="smCsv" target="_blank">${icon("download")}Download CSV</a>
        </div>
      </div>`;

    $("#smPrev").onclick = () => { T.sumWeek = addDays(T.sumWeek, -7); T.sumDay = null; loadSummary(); };
    $("#smNext").onclick = () => { T.sumWeek = addDays(T.sumWeek, 7); T.sumDay = null; loadSummary(); };
    if ($("#smNow")) $("#smNow").onclick = () => { T.sumWeek = mondayOf(new Date()); T.sumDay = null; loadSummary(); };
    if ($("#smAll")) $("#smAll").onclick = () => { T.sumDay = null; paintSummary(); };
    $$(".sm-day", box).forEach((b) => b.onclick = () => { T.sumDay = T.sumDay === b.dataset.d ? null : b.dataset.d; paintSummary(); });
    $$("tr[data-id]", box).forEach((tr) => {
      const id = +tr.dataset.id;
      tr.onclick = (ev) => {
        const jb = ev.target.closest(".kjira");
        if (jb) { openKey(jb.dataset.key); return; }
        if (id) openTask(id);
      };
      if (id) tr.oncontextmenu = (ev) => { ev.preventDefault(); cardMenu(ev, id); };
    });
    const csvLink = () => {
      const a = $("#smFrom").value, b = $("#smTo").value;
      T.csvFrom = a; T.csvTo = b;
      const ok = /^\d{4}-\d{2}-\d{2}$/.test(a) && /^\d{4}-\d{2}-\d{2}$/.test(b);
      $("#smCsv").classList.toggle("disabled", !ok);
      if (ok) $("#smCsv").href = withKey(`/export/focus.csv?from=${a}&to=${b}`); else $("#smCsv").removeAttribute("href");
    };
    $("#smFrom").onchange = csvLink;
    $("#smTo").onchange = csvLink;
    $$("#smRange button").forEach((b) => b.onclick = () => {
      const now = new Date();
      let a, z;
      if (b.dataset.r === "week") { a = mondayOf(now); z = addDays(a, 6); }
      else if (b.dataset.r === "month") { a = new Date(now.getFullYear(), now.getMonth(), 1); z = new Date(now.getFullYear(), now.getMonth() + 1, 0); }
      else { a = new Date(now.getFullYear(), now.getMonth() - 1, 1); z = new Date(now.getFullYear(), now.getMonth(), 0); }
      $("#smFrom").value = ymd(a); $("#smTo").value = ymd(z);
      csvLink();
    });
    csvLink();
  }
  // a focus ended or a record changed: the strip (and an open Summary) are read again
  function focusChanged() {
    loadToday();
    if (T.showSummary) loadSummary();
  }

  // ---------------------------------------------------------------- detail panel (right drawer)
  async function openTask(id) {
    await flushPending();
    const seq = ++T.openSeq;
    try {
      const { task } = await api(`/api/tasks/${id}`);
      if (seq !== T.openSeq) return;
      S.openKey = null;
      S.openTask = id;
      $$(".kcard.open").forEach((c) => c.classList.remove("open"));
      const el = cardEl(id); if (el) el.classList.add("open");
      renderTaskDrawer(task);
      $("#drawer").classList.add("open");
    } catch (e) { fail(e); }
  }
  async function refreshTaskDrawer() {
    const id = S.openTask;
    if (!id) return;
    await flushPending();
    const seq = ++T.openSeq;
    try {
      const { task } = await api(`/api/tasks/${id}`);
      if (seq === T.openSeq && S.openTask === id) renderTaskDrawer(task, true);
    } catch (e) { fail(e); }
  }

  function sessionsByDay(sessions) {
    const days = new Map();
    sessions.filter((s) => s.kind === "focus").forEach((s) => {
      const d = (s.started || "").slice(0, 10);
      if (!days.has(d)) days.set(d, []);
      days.get(d).push(s);
    });
    return [...days.entries()];
  }

  // test cases of the linked issue (same records as the issue panel's Test cases tab)
  function testsSection(t) {
    const tests = t.tests || [];
    const n = { pass: 0, fail: 0, blocked: 0, todo: 0 };
    tests.forEach((x) => { n[x.result] = (n[x.result] || 0) + 1; });
    const sum = ["pass", "fail", "blocked", "todo"].filter((r) => n[r]).map((r) => `<span class="badge rs-${r}">${RESULT[r]} ${n[r]}</span>`).join("");
    return `<div class="sec">
        <div class="sec-h"><h4>${icon("flask")}Test cases <span class="muted">${esc(t.issue_key)}</span></h4><div class="right"><span class="tsum">${sum}</span>
          <button class="btn small-btn ghost" id="tdTestsOpen" title="Steps, expected result, bug link, note">Full view</button></div></div>
        <div id="tdTests">${tests.map((x, i) => `<div class="td-test" data-t="${x.id}">
          <span class="muted small td-tn">${i + 1}</span>
          <select class="td-tres rs-${esc(x.result)}">${["todo", "pass", "fail", "blocked"].map((r) => `<option value="${r}" ${x.result === r ? "selected" : ""}>${RESULT[r]}</option>`).join("")}</select>
          <span class="grow td-tt" title="${esc(x.steps || x.title)}">${esc(x.title || "(Untitled)")}</span>
          <span class="muted small">${esc(x.env || "")}</span>
          ${x.bug_url ? `<a class="icon-btn" href="${esc(x.bug_url)}" target="_blank" rel="noopener" title="Bug">${icon("external")}</a>` : ""}</div>`).join("")
          || `<div class="muted small">No test cases yet. Type a title below, or ask your AI agent to add them from a document.</div>`}</div>
        <input id="tdTestNew" placeholder="Add test case · Enter" autocomplete="off" style="width:100%;margin-top:6px">
      </div>`;
  }

  function bindTests(t) {
    const box = $("#tdTests");
    if (!box) return;
    $("#tdTestsOpen").onclick = async () => { setDrawerTab("tests"); await openIssue(t.issue_key); };
    $$(".td-tres", box).forEach((sel) => sel.onchange = async () => {
      const row = sel.closest(".td-test");
      try {
        await api(`/api/tests/${row.dataset.t}`, { method: "PATCH", body: { result: sel.value } });
        sel.className = `td-tres rs-${sel.value}`;
        stale(t.issue_key);
        refreshTaskDrawer();
      } catch (e) { fail(e); }
    });
    $("#tdTestNew").onkeydown = async (ev) => {
      const title = ev.target.value.trim();
      if (ev.key !== "Enter" || !title) return;
      ev.preventDefault();
      ev.target.disabled = true;
      try {
        await api(`/api/issues/${encodeURIComponent(t.issue_key)}/tests`, { method: "POST", body: { title, env: "TEST" } });
        stale(t.issue_key);
        await refreshTaskDrawer();
        const n = $("#tdTestNew"); if (n) n.focus();
      } catch (e) { fail(e); ev.target.disabled = false; }
    };
  }

  function renderTaskDrawer(t, keepScroll) {
    const box = $("#drawerBody");
    const scroll = keepScroll ? box.scrollTop : 0;
    const col = colById(t.column_id) || {};
    const keys = issueMap();
    const issue = t.issue_key ? keys.get(t.issue_key) : null;
    const cl = t.checklist || [];
    const days = sessionsByDay(t.sessions || []);
    const projects = T.projects.filter((p) => !p.archived || p.id === t.project_id);
    box.innerHTML = `
      <div class="dh">
        <span class="muted small">Task #${t.id}${t.archived ? ` · <span class="badge c-gray">Archived</span>` : ""}</span>
        <span class="grow"></span>
        <button class="icon-btn" id="tdClose" title="Close (Esc)">${icon("x")}</button>
      </div>
      <input id="tdTitle" class="td-title" value="${esc(t.title)}" autocomplete="off">
      <dl class="meta td-meta">
        <dt>Column</dt><dd><select id="tdCol">${T.columns.map((c) => `<option value="${c.id}" ${c.id === t.column_id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></dd>
        <dt>Project</dt><dd><select id="tdProj"><option value="">No project</option>${projects.map((p) => `<option value="${p.id}" ${p.id === t.project_id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}<option value="__new">+ New project…</option></select></dd>
        <dt>Due</dt><dd class="td-due"><input id="tdDue" type="date" value="${esc(t.due_date || "")}"> <input id="tdTime" type="time" value="${esc(t.due_time || "")}" ${t.due_date ? "" : "disabled"} title="Time (optional)">
          ${t.due_date ? `<button class="icon-btn" id="tdDueClear" title="${t.recur ? "No date (stops the repeat)" : "No date"}">${icon("x")}</button>` : `<button class="btn small-btn ghost" id="tdDueToday">Today</button>`}</dd>
        <dt>Priority</dt><dd><div class="seg td-prio">${[1, 2, 3, 4].map((p) => `<button data-p="${p}" class="pr${p} ${(t.priority || 4) === p ? "on" : ""}" title="${PRIO_NAME[p]}">${p === 4 ? "None" : "P" + p}</button>`).join("")}</div></dd>
        <dt>Repeat</dt><dd><button class="btn small-btn" id="tdRepeat">${icon("refresh")}${t.recur ? esc(QX().recurLabel(t.recur)) : "Does not repeat"}</button>
          ${t.recur ? `<button class="btn small-btn ghost" id="tdSkip" title="Move to the next date without ticking">Skip this one</button>` : ""}</dd>
        ${window.Rem ? window.Rem.taskRow(t) : ""}
        <dt>Estimate</dt><dd><input id="tdEst" type="number" min="0" step="15" value="${t.estimate_min == null ? "" : t.estimate_min}" placeholder="min" style="width:90px"> <span class="muted small">min</span></dd>
        <dt>Created</dt><dd>${fmtDateTime(t.created)}</dd>
        ${t.done_at ? `<dt>Finished</dt><dd>${fmtDateTime(t.done_at)}</dd>` : ""}
        <dt>Focus</dt><dd>${t.focus_sec ? `${fmtDur(t.focus_sec)} · ${t.focus_count} session${t.focus_count === 1 ? "" : "s"}` : `<span class="muted">None yet</span>`}</dd>
      </dl>

      <div class="sec">
        <div class="sec-h"><h4>${icon("external")}Jira issue</h4></div>
        ${t.issue_key ? `<div class="td-jira">${jiraBadge(t.issue_key, keys, t)}
            <span class="grow small">${issue && !issue.missing ? esc(issue.summary) : t.jira_summary ? `${esc(t.jira_summary)} <span class="muted">(last known; the issue is not in Radar)</span>` : `<span class="muted">Not in Radar</span>`}</span>
            <button class="icon-btn" id="tdJiraOpen" title="Open in Jira">${icon("external")}</button>
            <button class="icon-btn" id="tdJiraDel" title="Remove link">${icon("x")}</button></div>
          ${jiraClosed(t, keys) ? `<div class="td-closed">${closedBadge()}<span class="muted small">The card does not move by itself; it is your call.</span><button class="btn small-btn" id="tdToDone">${icon("check")}Move to Done</button></div>` : ""}
          ${jiraSummary(t, keys) && jiraSummary(t, keys) !== t.title ? `<div class="row-gap" style="margin-top:6px"><button class="btn small-btn ghost" id="tdUseSum" title="The card title becomes the Jira summary and follows it when it changes in Jira">Use Jira summary as title</button></div>` : ""}`
          : `<div class="row-gap"><input id="tdKey" placeholder="Jira key (e.g. APP-32)" style="width:200px" autocomplete="off"><button class="btn small-btn" id="tdKeyAdd">Link</button>
            <span class="muted small">The card writes nothing to Jira; it only shows the status.</span></div>`}
      </div>

      <div class="sec">
        <div class="sec-h"><h4>${icon("tag")}Tags</h4><div class="right"><button class="btn small-btn ghost" id="tdNewTag">${icon("plus")}New tag</button></div></div>
        <div class="row-gap">${S.tags.length ? S.tags.map((g) => {
          const on = t.tags.includes(g.id);
          return `<button class="tag-toggle ${on ? "on c-" + esc(g.color) : ""}" data-t="${g.id}"><span class="tagdot"></span>${esc(g.name)}</button>`;
        }).join("") : `<span class="muted small">No tags yet.</span>`}</div>
      </div>

      <div class="sec">
        <div class="sec-h"><h4>${icon("check")}Checklist ${cl.length ? `<span class="muted">${cl.filter((x) => x.done).length}/${cl.length}</span>` : ""}</h4><div class="right"><span class="saved" id="tdClSaved">Saved</span></div></div>
        <div id="tdCl">${cl.map((x, n) => `<div class="cl-row ${x.done ? "done" : ""}" data-n="${n}" draggable="true">
          <span class="cl-grip" title="Drag to reorder">⋮⋮</span>
          <input type="checkbox" ${x.done ? "checked" : ""}>
          <input class="inline-edit grow cl-text" value="${esc(x.text)}">
          <button class="icon-btn cl-del" title="Delete">${icon("x")}</button></div>`).join("")}</div>
        <input id="tdClNew" placeholder="Add step · Enter" autocomplete="off" style="width:100%;margin-top:6px">
      </div>
      ${t.issue_key ? testsSection(t) : ""}
      ${t.issue_key ? fuSection(t.followups, t.issue_key) : ""}

      <div class="sec">
        <div class="sec-h"><h4>${icon("note")}Note</h4><div class="right"><span class="saved" id="tdNoteSaved">Saved</span></div></div>
        <textarea id="tdNote" placeholder="Note about the task… (saved as you type)">${esc(t.note || "")}</textarea>
      </div>

      <div class="sec">
        <div class="sec-h"><h4>${icon("file")}Notes page</h4></div>
        ${t.note_page ? `<div class="atts"><a class="att" href="#" id="tdPage">${icon("note")}<span class="grow">${esc(t.note_page.title || "(Untitled)")}</span>
            <span class="muted small">${esc(t.note_page.notebook || "")} › ${esc(t.note_page.section || "")} · ${fmtDate(t.note_page.updated)}</span></a></div>
            <div class="row-gap" style="margin-top:6px"><button class="btn small-btn ghost" id="tdPageUnlink">${icon("x")}Remove link</button></div>`
          : `<div class="row-gap"><button class="btn small-btn" id="tdPageNew">${icon("plus")}Create new page</button><button class="btn small-btn ghost" id="tdPagePick">Link an existing page…</button></div>`}
      </div>

      <div class="sec">
        <div class="sec-h"><h4>${icon("clock")}Focus history</h4><div class="right">
          ${T.session && T.session.task_id === t.id ? "" : `<button class="btn small-btn" id="tdPlay">${icon("play")}Start pomodoro</button>`}
          <button class="btn small-btn ghost" id="tdAddSes" title="If you forgot to start the timer">${icon("plus")}Add record</button></div></div>
        ${days.length ? `<table class="mini-table td-ses">${days.map(([d, list]) => {
          const sum = list.reduce((s, x) => s + (x.ended ? x.actual_sec : 0), 0);
          return `<tr class="day"><td colspan="3"><b>${fmtDate(d)}</b> <span class="muted">· ${list.length} session${list.length === 1 ? "" : "s"}</span></td><td class="num"><b>${fmtDur(sum) || "<1 min"}</b></td><td></td></tr>`
            + list.map((x) => {
              const end = x.ended ? x.ended.slice(11, 16) : "";
              const st = !x.ended ? `<span class="badge c-orange">running</span>` : x.source === "manual" ? `<span class="badge c-gray">manual</span>`
                : x.completed ? `<span class="badge c-green">complete</span>` : `<span class="badge c-gray">partial</span>`;
              return `<tr data-s="${x.id}"><td>${(x.started || "").slice(11, 16)}${end ? "–" + end : ""}</td><td>${st}</td><td></td>
                <td class="num">${x.ended ? fmtDur(x.actual_sec) || "<1 min" : ""}</td>
                <td class="act">${x.ended ? `<button class="icon-btn ses-edit" title="Correct">${icon("edit")}</button><button class="icon-btn ses-del" title="Delete">${icon("x")}</button>` : ""}</td></tr>`;
            }).join("");
        }).join("")}</table>` : `<div class="muted small">No pomodoros on this task yet. Use ▶ on the card or the button above.</div>`}
      </div>

      <div class="sec td-foot">
        <button class="btn small-btn" id="tdArch">${icon("archive")}${t.archived ? "Unarchive" : "Archive"}</button>
        <span class="grow"></span>
        <button class="btn small-btn ghost danger" id="tdDel">${icon("trash")}Delete</button>
      </div>`;
    box.scrollTop = scroll;
    bindTaskDrawer(t);
  }

  function bindTaskDrawer(t) {
    const id = t.id;
    if (window.Rem) window.Rem.bindTaskRow($("#drawerBody"), t);
    const save = async (body, flashEl) => {
      try { const fresh = await patch(id, body); if (flashEl) flash($(flashEl)); return fresh; } catch (e) { fail(e); return null; }
    };
    $("#tdClose").onclick = closeDrawer;
    const title = $("#tdTitle");
    const saveTitle = autosave(() => { if (title.value.trim()) save({ title: title.value }); }, 600);
    title.oninput = saveTitle;
    title.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); title.blur(); saveTitle.flush(); } };
    $("#tdCol").onchange = () => moveTo(id, +$("#tdCol").value, {});
    $("#tdProj").onchange = async () => {
      const v = $("#tdProj").value;
      if (v === "__new") { const pid = await newProject(); if (pid) await save({ project_id: pid }); refreshTaskDrawer(); return; }
      save({ project_id: v ? +v : null });
    };
    $("#tdDue").onchange = () => save({ due_date: $("#tdDue").value || null }).then(() => refreshTaskDrawer());
    $("#tdTime").onchange = () => save({ due_time: $("#tdTime").value || null });
    if ($("#tdDueClear")) $("#tdDueClear").onclick = () => save({ due_date: null }).then(() => refreshTaskDrawer());
    if ($("#tdDueToday")) $("#tdDueToday").onclick = () => save({ due_date: todayStr() }).then(() => refreshTaskDrawer());
    $$(".td-prio button").forEach((b) => b.onclick = () => save({ priority: +b.dataset.p }).then(() => refreshTaskDrawer()));
    $("#tdRepeat").onclick = (ev) => repeatMenu(ev.currentTarget, byId(id) || t);
    if ($("#tdSkip")) $("#tdSkip").onclick = () => skip(id);
    const est = $("#tdEst");
    const saveEst = autosave(() => save({ estimate_min: est.value === "" ? null : est.value }), 700);
    est.oninput = saveEst;

    // Jira link
    if ($("#tdKeyAdd")) {
      const link = async () => {
        const v = $("#tdKey").value.trim().toUpperCase();
        if (!v) return;
        try { await patch(id, { issue_key: v }); refreshTaskDrawer(); }
        catch (e) {
          fail(e);
          if (/already on the board/.test(e.message)) { const o = T.tasks.find((x) => x.issue_key === v); if (o) flashCard(o.id); }
        }
      };
      $("#tdKeyAdd").onclick = link;
      $("#tdKey").onkeydown = (ev) => { if (ev.key === "Enter") link(); };
    } else {
      $(".td-jira .kjira").onclick = () => openKey(t.issue_key);
      $("#tdJiraOpen").onclick = () => openExternal(jiraUrl(t.issue_key));
      $("#tdJiraDel").onclick = async () => { await save({ issue_key: null }); refreshTaskDrawer(); };
      if ($("#tdToDone")) $("#tdToDone").onclick = async () => { await toggleDone(id); refreshTaskDrawer(); };
      if ($("#tdUseSum")) $("#tdUseSum").onclick = async () => { await save({ title: jiraSummary(t, issueMap()) }); refreshTaskDrawer(); };
    }

    // tags
    $$(".tag-toggle", $("#drawerBody")).forEach((b) => b.onclick = async () => {
      const g = +b.dataset.t;
      const cur = byId(id) || t;
      const on = cur.tags.includes(g);
      await save({ tags: on ? cur.tags.filter((x) => x !== g) : [...cur.tags, g] });
      refreshTaskDrawer();
    });
    $("#tdNewTag").onclick = async () => {
      const g = await newTag();
      if (g) { const cur = byId(id) || t; await save({ tags: [...cur.tags, g] }); refreshTaskDrawer(); }
    };

    // checklist: kept in memory, saved as a whole (a few hundred bytes)
    let items = (t.checklist || []).map((x) => ({ ...x }));
    const saveCl = async (redraw) => {
      await save({ checklist: items }, "#tdClSaved");
      if (redraw) refreshTaskDrawer();
    };
    const saveClSoon = autosave(() => saveCl(false), 600);
    $$(".cl-row", $("#tdCl")).forEach((row) => {
      const n = +row.dataset.n;
      $('input[type="checkbox"]', row).onchange = (ev) => { items[n].done = ev.target.checked; row.classList.toggle("done", ev.target.checked); saveCl(false); };
      const txt = $(".cl-text", row);
      txt.oninput = () => { items[n].text = txt.value; saveClSoon(); };
      txt.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); $("#tdClNew").focus(); } };
      $(".cl-del", row).onclick = async () => { await saveClSoon.flush(); items.splice(n, 1); saveCl(true); };
      row.addEventListener("dragstart", (ev) => { ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", "cl" + n); row.classList.add("dragging"); });
      row.addEventListener("dragend", () => row.classList.remove("dragging"));
      row.addEventListener("dragover", (ev) => { ev.preventDefault(); row.classList.add("over"); });
      row.addEventListener("dragleave", () => row.classList.remove("over"));
      row.addEventListener("drop", async (ev) => {
        ev.preventDefault();
        row.classList.remove("over");
        const from = /^cl(\d+)$/.exec(ev.dataTransfer.getData("text/plain") || "");
        if (!from || +from[1] === n) return;
        await saveClSoon.flush();
        const [it] = items.splice(+from[1], 1);
        items.splice(n, 0, it);
        saveCl(true);
      });
    });
    bindTests(t);
    bindFuSection($("#drawerBody"), t.issue_key, refreshTaskDrawer);
    $("#tdClNew").onkeydown = async (ev) => {
      if (ev.key !== "Enter" || !ev.target.value.trim()) return;
      ev.preventDefault();
      await saveClSoon.flush();
      items.push({ text: ev.target.value.trim(), done: false });
      ev.target.value = "";
      await saveCl(true);
      const n = $("#tdClNew"); if (n) n.focus();
    };

    // note
    const note = $("#tdNote");
    const saveNote = autosave(() => save({ note: note.value }, "#tdNoteSaved"), 700);
    note.oninput = saveNote;

    // Notes page
    if ($("#tdPage")) {
      $("#tdPage").onclick = (ev) => { ev.preventDefault(); const pid = t.note_page.id; go("notes"); loadNotes().then((N) => N.openPage(pid)).catch(fail); };
      $("#tdPageUnlink").onclick = async () => { await save({ note_page_id: null }); refreshTaskDrawer(); };
    } else {
      $("#tdPageNew").onclick = async () => {
        try {
          const r = await api(`/api/tasks/${id}/note-page`, { method: "POST", body: {} });
          putTask(r.task);
          go("notes");
          loadNotes().then((N) => N.openPage(r.page_id)).catch(fail);
        } catch (e) { fail(e); }
      };
      $("#tdPagePick").onclick = () => pickPage(id);
    }

    // focus history
    if ($("#tdPlay")) $("#tdPlay").onclick = () => window.Pomo.start(id, t.title);
    $("#tdAddSes").onclick = () => addSession(id);
    $$(".td-ses tr[data-s]").forEach((row) => {
      const s = (t.sessions || []).find((x) => x.id === +row.dataset.s);
      if (!s) return;
      const e = $(".ses-edit", row), d = $(".ses-del", row);
      if (e) e.onclick = () => editSession(id, s);
      if (d) d.onclick = () => deleteSession(id, s);
    });

    $("#tdArch").onclick = () => setArchived(byId(id) || t, !t.archived);
    $("#tdDel").onclick = () => deleteTask(byId(id) || t);
  }

  async function pickPage(id) {
    let pages = [], secName = () => "";
    try {
      const { tree } = await api("/api/notes/tree");
      pages = tree.pages;
      secName = (sid) => { const s = tree.sections.find((x) => x.id === sid) || {}; const nb = tree.notebooks.find((n) => n.id === s.notebook_id) || {}; return `${nb.name || ""} › ${s.name || ""}`; };
    } catch (e) { fail(e); return; }
    const m = $("#modal");
    m.innerHTML = `<h3>Link a Notes page</h3><div class="input-icon">${icon("search")}<input id="ppIn" placeholder="Page title…" autocomplete="off"></div><div class="qo-list pp-list" id="ppList"></div>
      <div class="actions"><button class="btn ghost" data-a="cancel">Cancel</button></div>`;
    $("#modalBack").classList.remove("hidden");
    const close = () => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); };
    const onKey = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); close(); } };
    document.addEventListener("keydown", onKey, true);
    const paint = () => {
      const q = fold($("#ppIn").value);
      const shown = pages.filter((p) => !q || fold(p.title || "").includes(q)).slice(0, 30);
      $("#ppList").innerHTML = shown.map((p) => `<div class="pp-item" data-p="${p.id}"><b>${esc(p.title || "(Untitled)")}</b><span class="muted small">${esc(secName(p.section_id))} · ${fmtDate(p.updated)}</span></div>`).join("")
        || `<div class="muted small pad">No matching page.</div>`;
      $$(".pp-item", $("#ppList")).forEach((el) => el.onclick = async () => {
        close();
        try { await patch(id, { note_page_id: +el.dataset.p }); refreshTaskDrawer(); } catch (e) { fail(e); }
      });
    };
    $("#ppIn").oninput = paint;
    $('[data-a="cancel"]', m).onclick = close;
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") close(); };
    paint();
    setTimeout(() => $("#ppIn").focus(), 20);
  }

  // ---------------------------------------------------------------- Todoist layer: due date, priority, repeat, lists
  // Inbox / Today / Upcoming are other views of the same cards (no second task list). Ticking = Done column;
  // a repeating card moves to its next date instead. Nothing is written to Jira.
  const QX = () => window.QuickAdd;
  const todayStr = () => ymd(new Date());
  const PRIO_NAME = { 1: "Priority 1 (urgent)", 2: "Priority 2", 3: "Priority 3", 4: "No priority" };
  const isDone = (t) => { const c = colById(t.column_id); return !!(c && c.is_done); };
  const isOpen = (t) => !t.archived && !isDone(t);

  function dueChip(t, opts = {}) {
    if (!t.due_date || isDone(t)) return t.recur && !isDone(t) ? `<span class="kdue" title="${esc(QX().recurLabel(t.recur))}">${icon("refresh")}</span>` : "";
    const today = todayStr();
    const cls = t.due_date < today ? "over" : t.due_date === today ? "today" : "";
    const day = opts.timeOnly && t.due_date === today ? "" : QX().dueText(t.due_date, today);
    const label = [day, t.due_time || ""].filter(Boolean).join(" ");
    if (!label && !t.recur) return "";
    return `<span class="kdue ${cls}" title="Due ${esc(fmtDate(t.due_date))}${t.due_time ? " " + t.due_time : ""}${t.recur ? " · " + esc(QX().recurLabel(t.recur)) : ""}">${icon("clock")}${esc(label)}${t.recur ? icon("refresh") : ""}</span>`;
  }
  // "APP-32'yi test et" due today while development has not reached test yet
  function notReady(t, keys) {
    if (!t.issue_key || !t.due_date || t.due_date > todayStr() || isDone(t)) return false;
    const names = t.tags.map((id) => (tagById(id) || {}).name || "").join(" ");
    if (!fold(`${t.title} ${names}`).includes("test")) return false;
    const i = keys.get(t.issue_key);
    if (!i || i.missing) return false;
    const e = effStatus(i);
    if (e.cat === "done") return false;
    return statusRank(e.status, e.cat) < statusRank("ready for qa deployment", "indeterminate");
  }
  const notReadyBadge = (t, keys) => {
    const i = keys.get(t.issue_key), e = effStatus(i);
    return `<span class="badge c-orange" title="The task is due but ${esc(t.issue_key)} is still in ${esc(e.status)}: development has not reached test yet">${icon("alert")}Not in test yet</span>`;
  };

  // ---- ticking (lists, card checkbox, Space): sound, Undo, the day's count
  let tickCtx = null;
  function tickSound() {
    const g = (S.cfg && S.cfg.task_goal) || {};
    if (g.sound === false) return;
    const v = Math.max(0, Math.min(100, Number(((S.cfg && S.cfg.pomodoro) || {}).volume ?? 60))) / 100 * 0.3;
    if (!v) return;
    try {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return;
      tickCtx = tickCtx || new C();
      if (tickCtx.state === "suspended") tickCtx.resume();
      const t0 = tickCtx.currentTime + 0.01;
      [[880, 0], [1320, 0.07]].forEach(([f, d]) => {
        const o = tickCtx.createOscillator(), g2 = tickCtx.createGain();
        o.type = "triangle"; o.frequency.value = f;
        g2.gain.setValueAtTime(0.0001, t0 + d);
        g2.gain.exponentialRampToValueAtTime(v, t0 + d + 0.01);
        g2.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.16);
        o.connect(g2); g2.connect(tickCtx.destination);
        o.start(t0 + d); o.stop(t0 + d + 0.18);
      });
      clearTimeout(tickSound.t);
      tickSound.t = setTimeout(() => { if (tickCtx) tickCtx.suspend(); }, 1000);
    } catch (e) { /* no sound device */ }
  }
  function setDone(d) {
    if (!d) return;
    const before = T.done;
    T.done = d;
    paintToday();
    if (before && d.goal && before.today < d.goal && d.today >= d.goal) toast(`Daily goal reached: ${d.today} tasks ✓${d.streak > 1 ? ` · ${d.streak}-day streak` : ""}`);
  }
  async function complete(id) {
    const t = byId(id);
    if (!t || T.ticking.has(id)) return;
    T.ticking.add(id);
    const row = $(`.tl-row[data-id="${id}"]`), card = cardEl(id);
    if (row) row.classList.add("ticked");
    if (card) card.classList.add("ticked");
    tickSound();
    try {
      const r = await api(`/api/tasks/${id}/complete`, { method: "POST", body: {} });
      stale(t.issue_key);
      setOpenCount(r.open_count);
      if (r.completion_id) T.completed.unshift({ id: r.completion_id, task_id: id, title: t.title, done_at: new Date().toISOString().slice(0, 19).replace("T", " "), recurring: r.recurred ? 1 : 0 });
      setTimeout(() => { T.ticking.delete(id); putTask(r.task); setDone(r.done); if (S.openTask === id) refreshTaskDrawer(); }, row || card ? 320 : 0);
      if (r.completion_id) {
        const msg = r.recurred ? `Done · next: ${QX().dueText(r.recurred, todayStr())}` : `Done: ${t.title.slice(0, 50)}`;
        toastAction(msg, "Undo", () => undo(r.completion_id));
      }
    } catch (e) {
      T.ticking.delete(id);
      if (row) row.classList.remove("ticked");
      if (card) card.classList.remove("ticked");
      fail(e);
    }
  }
  async function undo(cid) {
    try {
      const r = await api(`/api/completions/${cid}/undo`, { method: "POST", body: {} });
      T.completed = T.completed.filter((c) => c.id !== cid);
      if (r.task) { stale(r.task.issue_key); putTask(r.task); if (S.openTask === r.task.id) refreshTaskDrawer(); }
      setOpenCount(r.open_count);
      setDone(r.done);
      if (T.mode !== "board" && !T.showArchive && !T.showSummary) paintList();
      toast("Undone");
    } catch (e) { fail(e); }
  }
  async function loadDone() {
    try {
      const r = await api("/api/tasks/done");
      T.completed = r.rows;
      T.done = r.done;
      paintToday();
      if (T.mode === "today" && !T.showArchive && !T.showSummary) paintList();
    } catch (e) { /* optional */ }
  }
  async function skip(id) {
    try {
      const r = await api(`/api/tasks/${id}/skip`, { method: "POST", body: {} });
      putTask(r.task);
      toast(`Skipped · next: ${QX().dueText(r.recurred, todayStr())}`);
      if (S.openTask === id) refreshTaskDrawer();
    } catch (e) { fail(e); }
  }
  const setDue = (id, due_date) => patch(id, { due_date }).then(() => { if (S.openTask === id) refreshTaskDrawer(); }).catch(fail);
  const setPrio = (id, priority) => patch(id, { priority }).then(() => { if (S.openTask === id) refreshTaskDrawer(); }).catch(fail);
  async function pickDate(id) {
    const t = byId(id) || {};
    const v = await formModal({ title: "Due date", fields: [
      { name: "date", label: "Day", type: "date", value: t.due_date || todayStr() },
      { name: "time", label: "Time (optional)", type: "time", value: t.due_time || "" }], ok: "Save" });
    if (!v) return;
    patch(id, { due_date: v.date || null, due_time: v.time || null }).then(() => { if (S.openTask === id) refreshTaskDrawer(); }).catch(fail);
  }
  function dueMenu(anchor, t) {
    const d = (n) => ymd(addDays(new Date(), n));
    const nextMon = ymd(addDays(new Date(), ((7 - ((new Date().getDay() + 6) % 7)) % 7) || 7));
    showMenu(anchor, [{ hint: "Due date" },
      { label: "Today", icon: "clock", right: "T", onClick: () => setDue(t.id, d(0)) },
      { label: "Tomorrow", icon: "clock", right: "M", onClick: () => setDue(t.id, d(1)) },
      { label: "Next week", icon: "clock", onClick: () => setDue(t.id, nextMon) },
      { label: "Pick a date…", icon: "edit", onClick: () => pickDate(t.id) },
      ...(t.due_date ? [{ label: t.recur ? "No date (stops the repeat)" : "No date", icon: "x", onClick: () => setDue(t.id, null) }] : []),
    ]);
  }
  function prioMenu(anchor, t) {
    showMenu(anchor, [{ hint: "Priority" }, ...[1, 2, 3, 4].map((p) => ({ label: `${t.priority === p ? "✓ " : ""}${PRIO_NAME[p]}`, right: String(p), onClick: () => setPrio(t.id, p) }))]);
  }
  function repeatMenu(anchor, t) {
    const base = t.due_date ? new Date(+t.due_date.slice(0, 4), +t.due_date.slice(5, 7) - 1, +t.due_date.slice(8, 10)) : new Date();
    const wd = (base.getDay() + 6) % 7, p2 = (n) => String(n).padStart(2, "0");
    const opts = [["days:1", "Every day"], ["weekdays", "Every weekday"], [`weekly:${wd}`, null], ["weeks:2", "Every 2 weeks"],
      [`monthly:${base.getDate()}`, null], [`yearly:${p2(base.getMonth() + 1)}-${p2(base.getDate())}`, null]];
    showMenu(anchor, [{ hint: "Repeat" },
      ...opts.map(([rule, label]) => ({ label: `${t.recur === rule ? "✓ " : ""}${label || QX().recurLabel(rule)}`, icon: "refresh", onClick: () => patch(t.id, { recur: rule }).then(refreshIfOpen(t.id)).catch(fail) })),
      { label: "Custom… (every mon, wed / her ayın 15'i)", icon: "edit", onClick: () => customRepeat(t) },
      ...(t.recur ? ["sep",
        { label: "Skip this one", icon: "skip", onClick: () => skip(t.id) },
        { label: "Stop repeating", icon: "x", onClick: () => patch(t.id, { recur: null }).then(refreshIfOpen(t.id)).catch(fail) },
        { label: "Complete forever", icon: "check", onClick: async () => { try { await patch(t.id, { recur: null }); complete(t.id); } catch (e) { fail(e); } } }] : []),
    ]);
  }
  async function customRepeat(t) {
    const v = await formModal({ title: "Repeat", text: "Write it the way you would in quick add: every mon, wed · every 3 days · every month 15 · her salı ve perşembe · her ayın 1'i.", fields: [{ name: "rule", label: "Repeat", placeholder: "every mon, wed" }], ok: "Save" });
    if (!v || !v.rule.trim()) return;
    const r = QX().parse(v.rule, { today: new Date(), projects: [], tags: [] });
    if (!r.recur) { toast("Could not read a repeat from that. Try e.g. “every mon, wed” or “her ayın 15'i”.", true); return; }
    patch(t.id, { recur: r.recur }).then(refreshIfOpen(t.id)).catch(fail);
  }

  // ---- list views
  function listRow(t, keys, opts = {}) {
    const p = projById(t.project_id);
    const tags = t.tags.map(tagById).filter(Boolean);
    const cl = t.checklist || [];
    const cdone = cl.filter((x) => x.done).length;
    const run = T.session && T.session.task_id === t.id ? T.session : null;
    const sum = t.issue_key ? jiraSummary(t, keys) : "";
    const meta = [
      dueChip(t, { timeOnly: opts.timeOnly }),
      window.Rem ? window.Rem.chip(t.id) : "",
      t.issue_key ? jiraBadge(t.issue_key, keys, t) : "",
      notReady(t, keys) ? notReadyBadge(t, keys) : "",
      t.issue_key && jiraClosed(t, keys) ? closedBadge() : "",
      cl.length ? `<span class="kmini ${cdone === cl.length ? "ok" : ""}" title="Checklist">${icon("check")}${cdone}/${cl.length}</span>` : "",
      t.focus_sec ? `<span class="kmini" title="Focus">${icon("clock")}${fmtDur(t.focus_sec)}</span>` : "",
      t.note ? `<span class="kmini" title="Has a note">${icon("note")}</span>` : "",
      ...tags.map(tagBadge),
    ].filter(Boolean).join("");
    return `<div class="tl-row p${t.priority || 4} ${T.sel === t.id ? "sel" : ""} ${S.openTask === t.id ? "open" : ""}" data-id="${t.id}" draggable="true" tabindex="-1">
      <button class="tl-check" title="Complete (Space)${t.recur ? " · moves to the next date" : ""}">${icon("check")}</button>
      <div class="tl-main"><div class="tl-title">${esc(t.title)}</div>${sum && sum !== t.title ? `<div class="kc-sum">${esc(sum)}</div>` : ""}
        ${meta ? `<div class="tl-meta">${meta}</div>` : ""}</div>
      ${p && !opts.noProject ? `<span class="badge c-${esc(p.color)} tl-proj"><span class="tagdot"></span>${esc(p.name)}</span>` : ""}
      <button class="kplay ${run ? "on" : ""}" title="${run ? (run.state === "paused" ? "Resume" : "Pause") : "Start pomodoro"}">${icon(run && run.state !== "paused" ? "pause" : "play")}</button>
    </div>`;
  }
  function sortToday(a, b) {
    if (!!a.due_time !== !!b.due_time) return a.due_time ? -1 : 1;
    if (a.due_time && b.due_time && a.due_time !== b.due_time) return a.due_time < b.due_time ? -1 : 1;
    return (a.priority || 4) - (b.priority || 4) || a.column_id - b.column_id || a.position - b.position;
  }
  const sortDue = (a, b) => (a.due_date < b.due_date ? -1 : a.due_date > b.due_date ? 1 : sortToday(a, b));

  function listGroups() {
    const today = todayStr();
    const open = T.tasks.filter((t) => isOpen(t) && visible(t));
    if (T.mode === "inbox") {
      const list = open.filter((t) => !t.project_id).sort((a, b) => (a.priority || 4) - (b.priority || 4) || (a.created < b.created ? -1 : 1));
      return [{ key: "inbox", title: null, list }];
    }
    if (T.mode === "today") {
      const over = open.filter((t) => t.due_date && t.due_date < today).sort(sortDue);
      const now = open.filter((t) => t.due_date === today).sort(sortToday);
      return [...(over.length ? [{ key: "over", title: "Overdue", list: over, over: true }] : []), { key: today, day: today, title: "Today", list: now, timeOnly: true }];
    }
    // upcoming: 7 days from T.upStart (0 = today); the first page also shows overdue
    const start = addDays(new Date(), T.upStart);
    const groups = [];
    if (!T.upStart) {
      const over = open.filter((t) => t.due_date && t.due_date < today).sort(sortDue);
      if (over.length) groups.push({ key: "over", title: "Overdue", list: over, over: true });
    }
    for (let n = 0; n < 7; n++) {
      const d = ymd(addDays(start, n));
      const x = addDays(start, n);
      const rel = QX().dueText(d, today);
      const title = `${DAY_NAMES[(x.getDay() + 6) % 7]} ${x.getDate()} ${MONTHS[x.getMonth()].slice(0, 3)}${/^(Today|Tomorrow)$/.test(rel) ? " · " + rel : ""}`;
      groups.push({ key: d, day: d, title, list: open.filter((t) => t.due_date === d).sort(sortToday), timeOnly: true });
    }
    return groups;
  }

  function paintList() {
    $("#kb").classList.add("hidden");
    $("#tkArchive").classList.add("hidden");
    $("#tkSum").classList.add("hidden");
    const box = $("#tkList");
    box.classList.remove("hidden");
    const keys = issueMap();
    const groups = listGroups();
    const total = groups.reduce((s, g) => s + g.list.length, 0);
    const mode = T.mode;
    const ph = { inbox: "Add to Inbox… (every thought; sort it out later · tomorrow, #project, @tag, !1 work here too)",
      today: "Add a task for today… (#project, @tag, !1, 14:00)", upcoming: "Add a task… (tomorrow, fri, 5 dec, every mon …)" }[mode];
    const head = mode === "upcoming" ? `<div class="tl-nav">
        <button class="icon-btn" id="tlPrev" title="Previous week" ${T.upStart ? "" : "disabled"}>${icon("back")}</button>
        <b>${esc(MONTHS[addDays(new Date(), T.upStart).getMonth()])} ${addDays(new Date(), T.upStart).getFullYear()}</b>
        <button class="icon-btn" id="tlNext" title="Next week">${icon("chev-right")}</button>
        ${T.upStart ? `<button class="btn ghost small-btn" id="tlNow">Today</button>` : ""}
        <span class="grow"></span><span class="muted small">Drag a task onto another day to move it.</span></div>` : "";
    let body = groups.map((g) => {
      const rows = g.list.map((t) => listRow(t, keys, { timeOnly: g.timeOnly, noProject: false })).join("");
      if (!g.title) return `<div class="tl-group" data-day="">${rows}</div>`;
      return `<div class="tl-group ${g.over ? "over" : ""}" data-day="${g.day || ""}">
        <div class="tl-gh"><b>${esc(g.title)}</b><span class="muted small">${g.list.length || ""}</span><span class="grow"></span>
          ${g.over ? `<button class="btn ghost small-btn tl-resched" title="Move every overdue task to today">Reschedule to today</button>` : ""}</div>
        ${rows || (mode === "upcoming" ? `<div class="tl-empty muted small">—</div>` : "")}</div>`;
    }).join("");
    if (mode === "today" && !total) {
      const n = T.done ? T.done.today : 0;
      const focus = T.today ? sumTasks(T.today, false).reduce((s, e) => s + e.sec, 0) : 0;
      body = `<div class="tl-alldone">${n ? `<div class="tl-big">${icon("check")}</div><h3>All done for today</h3>
          <div class="muted">${n} task${n === 1 ? "" : "s"} ticked${focus ? ` · ${fmtDur(focus)} focus` : ""}${T.done && T.done.streak > 1 ? ` · ${T.done.streak}-day streak` : ""}</div>`
        : `<h3>Nothing due today</h3><div class="muted">Add a task above, or give a task a date with right-click › Due date.</div>`}
        <button class="btn" id="tlTomorrow">${icon("chev-right")}Look at the coming days</button></div>`;
    } else if (mode === "inbox" && !total) {
      body = `<div class="tl-alldone"><h3>Inbox is empty</h3><div class="muted">Quick add (Ctrl+Space) without a #project lands here. Sort tasks out by giving them a project or a date.</div></div>`;
    }
    const doneToday = mode === "today" ? T.completed.filter((c) => (c.done_at || "").slice(0, 10) === todayStr()) : [];
    const doneHtml = doneToday.length ? `<div class="tl-done ${T.doneOpen ? "open" : ""}"><button class="tl-gh tl-done-h" id="tlDoneH">${icon(T.doneOpen ? "chev-down" : "chev-right")}<b>Completed today</b><span class="muted small">${doneToday.length}</span></button>
        ${T.doneOpen ? doneToday.map((c) => `<div class="tl-row done" data-cid="${c.id}" data-tid="${c.task_id || ""}"><span class="tl-check on">${icon("check")}</span>
          <div class="tl-main"><div class="tl-title">${esc(c.title || "")}</div><div class="tl-meta"><span class="muted small">${esc((c.done_at || "").slice(11, 16))}${c.recurring ? " · repeating" : ""}</span></div></div>
          <button class="btn ghost small-btn tl-undo">Undo</button></div>`).join("") : ""}</div>` : "";
    box.innerHTML = `${head}<div class="tl-add"><span class="tl-plus">${icon("plus")}</span><input id="tlAdd" placeholder="${esc(ph)}" autocomplete="off" spellcheck="false"><div class="tl-chips" id="tlChips"></div></div>
      <div class="tl-list">${body}${doneHtml}</div>`;
    bindList(box);
  }

  function bindList(box) {
    const inp = $("#tlAdd", box);
    const ctx = () => ({ today: new Date(), projects: T.projects.filter((p) => !p.archived), tags: S.tags, keys: new Set(S.issues.map((i) => i.project).filter(Boolean)), ignore: T.addIgnore });
    const chips = () => {
      const r = inp.value.trim() ? QX().parse(inp.value, ctx()) : { parts: [] };
      $("#tlChips", box).innerHTML = r.parts.map(QX().chipHtml).join("");
      $$(".qa-chip", box).forEach((b) => b.onmousedown = (ev) => { ev.preventDefault(); T.addIgnore.add(b.dataset.raw); chips(); });
    };
    inp.oninput = chips;
    inp.onkeydown = async (ev) => {
      if (ev.key === "Escape") { inp.value = ""; T.addIgnore = new Set(); chips(); inp.blur(); return; }
      if (ev.key !== "Enter" || !inp.value.trim()) return;
      ev.preventDefault();
      const text = inp.value;
      inp.value = ""; chips();
      try {
        const due = T.mode === "today" ? todayStr() : null;
        await QX().submit(text, { ignore: T.addIgnore, due_date: due });
        T.addIgnore = new Set();
        const again = $("#tlAdd"); if (again) again.focus();
      } catch (e) {
        inp.value = text; chips();
        if (e.status === 409 && e.data && e.data.task_id) toastAction(e.message, "Open card", () => openTask(e.data.task_id)); else fail(e);
      }
    };
    if (T.mode === "upcoming") {
      $("#tlNext", box).onclick = () => { T.upStart += 7; paintList(); };
      if (!$("#tlPrev", box).disabled) $("#tlPrev", box).onclick = () => { T.upStart = Math.max(0, T.upStart - 7); paintList(); };
      if ($("#tlNow", box)) $("#tlNow", box).onclick = () => { T.upStart = 0; paintList(); };
    }
    if ($("#tlTomorrow", box)) $("#tlTomorrow", box).onclick = () => setMode("upcoming");
    $$(".tl-resched", box).forEach((b) => b.onclick = async () => {
      const today = todayStr();
      const over = T.tasks.filter((t) => isOpen(t) && t.due_date && t.due_date < today && visible(t));
      for (const t of over) { try { await patch(t.id, { due_date: today }); } catch (e) { fail(e); break; } }
      toast(`${over.length} task${over.length === 1 ? "" : "s"} moved to today`);
    });
    if ($("#tlDoneH", box)) $("#tlDoneH", box).onclick = () => { T.doneOpen = !T.doneOpen; paintList(); };
    $$(".tl-row.done", box).forEach((r) => {
      $(".tl-undo", r).onclick = (ev) => { ev.stopPropagation(); undo(+r.dataset.cid); };
      r.onclick = () => { if (+r.dataset.tid && (byId(+r.dataset.tid))) openTask(+r.dataset.tid); };
    });
    $$(".tl-row[data-id]", box).forEach((r) => {
      const id = +r.dataset.id;
      r.onclick = (ev) => {
        if (ev.target.closest(".tl-check")) { ev.stopPropagation(); complete(id); return; }
        if (ev.target.closest(".kplay")) { ev.stopPropagation(); playCard(id); return; }
        const jb = ev.target.closest(".kjira");
        if (jb) { ev.stopPropagation(); openKey(jb.dataset.key); return; }
        selectRow(id);
        openTask(id);
      };
      r.oncontextmenu = (ev) => { ev.preventDefault(); selectRow(id); cardMenu(ev, id); };
      r.addEventListener("dragstart", (ev) => { T.drag = id; ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", String(id)); setTimeout(() => r.classList.add("dragging"), 0); });
      r.addEventListener("dragend", () => { r.classList.remove("dragging"); T.drag = null; $$(".tl-group.drop").forEach((g) => g.classList.remove("drop")); });
    });
    if (T.mode === "upcoming") $$(".tl-group[data-day]", box).forEach((g) => {
      if (!g.dataset.day) return;
      g.addEventListener("dragover", (ev) => { if (!T.drag) return; ev.preventDefault(); g.classList.add("drop"); });
      g.addEventListener("dragleave", (ev) => { if (!g.contains(ev.relatedTarget)) g.classList.remove("drop"); });
      g.addEventListener("drop", (ev) => {
        ev.preventDefault(); g.classList.remove("drop");
        const id = T.drag; T.drag = null;
        const t = byId(id);
        if (t && t.due_date !== g.dataset.day) setDue(id, g.dataset.day);
      });
    });
  }
  function selectRow(id) {
    T.sel = id;
    $$(".tl-row.sel").forEach((r) => r.classList.remove("sel"));
    const r = $(`.tl-row[data-id="${id}"]`);
    if (r) { r.classList.add("sel"); r.scrollIntoView({ block: "nearest" }); }
  }
  // Todoist habits in the lists: ↑↓ move, Space tick, Enter open, T today, M tomorrow, 1–4 priority
  function listKeys(ev) {
    if (S.view !== "tasks" || T.mode === "board" || T.showArchive || T.showSummary) return;
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.activeElement.isContentEditable) return;
    if (!$("#modalBack").classList.contains("hidden") || ($(".qa-back") && !$(".qa-back").classList.contains("hidden"))) return;
    const ids = $$(".tl-row[data-id]").map((r) => +r.dataset.id);
    if (!ids.length) return;
    const i = ids.indexOf(T.sel);
    const k = ev.key;
    if (k === "ArrowDown" || k === "j") { ev.preventDefault(); selectRow(ids[Math.min(ids.length - 1, i + 1)]); return; }
    if (k === "ArrowUp" || k === "k") { ev.preventDefault(); selectRow(ids[Math.max(0, i - 1)]); return; }
    if (i < 0) return;
    const id = T.sel;
    if (k === " ") { ev.preventDefault(); const next = ids[i + 1] || ids[i - 1]; complete(id); if (next) T.sel = next; }
    else if (k === "Enter") { ev.preventDefault(); openTask(id); }
    else if (k === "t" || k === "T") { ev.preventDefault(); setDue(id, todayStr()); }
    else if (k === "m" || k === "M") { ev.preventDefault(); setDue(id, ymd(addDays(new Date(), 1))); }
    else if (/^[1-4]$/.test(k)) { ev.preventDefault(); setPrio(id, +k); }
  }
  function setMode(mode) {
    T.mode = mode;
    store.set("tasks.mode", mode);
    T.showArchive = false; T.showSummary = false;
    paintBar();
    paintToday();
    refreshView();
  }

  // a task made by quick add (Ctrl+Space) or a list's add box: put it on the board without reloading
  function added(task, res) {
    if (res && res.done) T.done = res.done;
    if (!T.loaded || !task) return;
    T.tasks.filter((x) => x.column_id === task.column_id && x.id !== task.id && x.position >= task.position).forEach((x) => { x.position++; });
    if (!byId(task.id)) T.tasks.push(task);
    if (S.view !== "tasks") return;
    refreshView();
    paintHeads();
    const row = $(`.tl-row[data-id="${task.id}"]`);
    if (row) { row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 1200); }
  }

  // ---------------------------------------------------------------- mount / public
  function mount() {
    $("#view-tasks").innerHTML = `<div class="toolbar tk-bar" id="tkBar"></div><div class="tk-today" id="tkToday"></div><div class="kb" id="kb"></div><div class="tk-list hidden" id="tkList"></div><div class="tk-archive hidden" id="tkArchive"></div><div class="tk-sum hidden" id="tkSum"></div>`;
    document.addEventListener("keydown", listKeys);
    T.mounted = true;
  }

  function show() { T.showing = showBoard(); return T.showing; }
  async function showBoard() {
    if (!T.mounted) mount();
    try { await loadQuickAdd(); } catch (e) { fail(e); }  // dates, repeats and the add boxes
    if (!T.loaded) {
      $("#kb").innerHTML = `<div class="muted small pad">Loading…</div>`;
      try { await loadBoard(); } catch (e) { fail(e); return; }
    }
    // valid filter values only (a project or tag may have been deleted elsewhere)
    ["projects", "tags"].forEach((k) => { if (!Array.isArray(T.f[k])) T.f[k] = []; });
    if (typeof T.f.q !== "string") T.f.q = "";
    T.f.projects = T.f.projects.filter((id) => id === NO_PROJECT || T.projects.some((p) => p.id === id));
    T.f.tags = T.f.tags.filter((id) => S.tags.some((g) => g.id === id));
    paintBar();
    refreshView();  // after a Jira sync the cards pick up the new statuses from the list already in memory
    paintToday();
    loadToday();    // local only (no Jira request): the day may have changed since the last visit
    loadDone();
    if (T.showSummary) loadSummary();
  }

  function newTask() {
    if (T.showSummary) toggleSummary(false);
    if (T.showArchive) toggleArchive();
    if (T.mode !== "board") { const i = $("#tlAdd"); if (i) i.focus(); return; }
    const c = openCol();
    if (c) openAdd(c.id);
  }

  // Issues > "Put on board" made or restored cards: the board is read again the next time it is shown
  function invalidate() { T.loaded = false; T.archive = null; }
  // bring a card forward (Issues > "On board" mark, or "Put on board" on an issue that already has a card)
  async function reveal(id) {
    await (T.showing || show());
    if (T.showSummary && byId(id)) toggleSummary(false);
    if (T.showArchive && byId(id)) toggleArchive();
    const t = byId(id);
    if (t && !visible(t)) toast("The card is hidden on the board by the selected filters; its details are open.");
    else if (t) flashCard(id);
    openTask(id);
  }

  const projects = () => (T.loaded ? T.projects : null);
  function setProjects(list) { T.projects = list; if (T.mounted && S.view === "tasks") paintBar(); }
  // a reminder of this card changed: its bell mark is redrawn (only this card)
  function repaintTask(id) { const t = T.loaded && T.mounted && S.view === "tasks" ? byId(id) : null; if (t) putTask(t); }
  // the AI agent bridge (another process) changed cards: re-read the board (not loaded yet: the next visit loads it)
  async function external() {
    if (!T.loaded) return;
    T.archive = null;
    await loadBoard();
    if (T.mounted && S.view === "tasks") refreshView();
  }
  window.Tasks = { show, newTask, openTask, refreshTaskDrawer, invalidate, reveal, projects, setProjects, added, repaintTask, external };
})();
