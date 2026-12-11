/* Radar Board screen (loaded on the first visit): the followed Jira issues as cards in workflow columns
   (To do / Analysis, Development, Ready for test, In test, UAT, Ready for release, Done), placed by their
   real status (a story still in Analysis whose Development Task is Ready For Test sits under Ready for test).
   Main issues only (sub-tasks have a parent). Read-only: nothing is fetched from Jira and cards cannot be moved;
   the data is the synced issue list. Filters: project, search, quick toggles, multi-select dropdowns (the
   Issues screen's DIMS), visible columns, card order and how long finished issues stay. */
"use strict";
(function () {
  const view = $("#view-board");

  // column id, title, workflow stages (see STAGES in app.js) that land there
  const COLS = [
    ["todo", "To do / Analysis", [0, 1, 2]],
    ["dev", "Development", [3]],
    ["rft", "Ready for test", [4]],
    ["test", "In test", []],
    ["uat", "UAT", [6]],
    ["rel", "Ready for release", [7]],
    ["done", "Done", [8]],
  ];
  const BY_STAGE = new Map(COLS.flatMap(([id, , st]) => st.map((n) => [n, id])));
  const READY_FOR_TEST = new Set(["ready to test", "ready for test"]);  // stage 5 is split: waiting vs testing
  const DONE_DAYS = [[7, "7 days"], [14, "14 days"], [30, "30 days"], [90, "90 days"]];
  const PRIO = ["highest", "blocker", "critical", "high", "major", "medium", "low", "minor", "lowest", "trivial"];
  const prioRank = (p) => { const n = PRIO.indexOf(String(p || "").toLowerCase()); return n < 0 ? 99 : n; };
  const SORTS = [
    ["updated", "Last change first", (a, b) => (b.updated || "").localeCompare(a.updated || "")],
    ["stale", "Waiting longest first", (a, b) => (a.updated || "").localeCompare(b.updated || "")],
    ["priority", "Priority", (a, b) => prioRank(a.priority) - prioRank(b.priority) || (b.updated || "").localeCompare(a.updated || "")],
    ["key", "Key", (a, b) => { const x = keyNum(a.key), y = keyNum(b.key); return x[0].localeCompare(y[0]) || y[1] - x[1]; }],
  ];

  const ageDays = (iso) => {
    const t = Date.parse(iso || "");
    return isNaN(t) ? null : Math.floor((Date.now() - t) / 86400000);
  };
  const ageText = (d) => (d === null ? "" : d === 0 ? "today" : d === 1 ? "1 day ago" : `${d} days ago`);

  // quick toggles (all that are on must hold)
  const QUICK = [
    ["bugs", "Bugs and defects", "alert", (i) => typeClass(i.type) === "t-bug", "Bug and Defect issues"],
    ["behind", "Jira behind", "clock", (i) => !!aheadInfo(i),
      "The issue's own Jira status lags behind its Development / Test sub-task; the card sits where the sub-task is"],
    ["recent", "Changed this week", "refresh", (i) => { const d = ageDays(i.updated); return d !== null && d < 7; }, "Changed in Jira in the last 7 days"],
    ["active", "Active sprint", "board", (i) => (i.sprints || []).some((n) => activeNow.has(n)), "In a sprint that is active now"],
    ["pkg", "In my packages", "package", (i) => i.packages.length > 0, "In one of your packages"],
  ];
  const quickById = (id) => QUICK.find((x) => x[0] === id);
  // multi-select dropdowns: the Issues screen's filters (same values and names)
  const DIM_IDS = ["type", "assignee", "sprint", "priority", "tag", "pkg", "jlabel", "fixv", "reporter"];
  const DIM_MORE = new Set(["jlabel", "fixv", "reporter"]);  // behind "More" until added or in use
  const dims = () => DIM_IDS.map(dimById).filter(Boolean);

  const B = Object.assign({ project: "", q: "", doneDays: 14, m: {}, quick: [], hide: [], sort: "updated", more: [] }, store.get("board.f2", {}));
  const save = () => store.set("board.f2", { project: B.project, doneDays: B.doneDays, m: B.m, quick: B.quick, hide: B.hide, sort: B.sort, more: B.more });
  const dimShown = (d) => !DIM_MORE.has(d.id) || B.more.includes(d.id) || (B.m[d.id] || []).length > 0;
  const dirty = () => !!(B.project || B.q.trim() || B.quick.length || Object.values(B.m).some((v) => v && v.length));

  // where a card goes; the column comes from the real status (effStatus), unknown statuses by their Jira category
  function colOf(i) {
    const e = effStatus(i);
    const name = String(e.status || "").trim().toLowerCase();
    if (e.cat === "done") return "done";
    if (name === "on hold") return "todo";
    const st = stageOf(name);
    if (st === 5) return READY_FOR_TEST.has(name) ? "rft" : "test";
    if (st !== null) return BY_STAGE.get(st);
    return e.cat === "new" ? "todo" : "dev";
  }

  // main issues only: sub-tasks (Analysis Task, Sub-task …) have a parent; placeholders and local items stay out
  const isMain = (i) => !i.missing && !i.parent && !isLocal(i.key);
  // done issues stay on the board for the chosen number of days (counted from the last change in Jira)
  const onBoardNow = (i) => { if (colOf(i) !== "done") return true; const d = ageDays(i.updated); return d !== null && d < B.doneDays; };

  // the cards that pass every filter except `skip` ("project", "q:<id>" or a dim id) — for the counts
  let activeNow = new Set();  // the active sprints, worked out once per filtering (the quick toggle reads it)
  function cards(skip) {
    const q = B.q.trim().toLocaleLowerCase("tr");
    const words = q ? q.split(/\s+/) : [];
    const active = activeNow = activeSprintNames();
    const quick = B.quick.filter((id) => "q:" + id !== skip).map(quickById).filter(Boolean);
    const ds = dims();
    return visibleIssues().filter((i) => {
      if (!isMain(i) || !onBoardNow(i)) return false;
      if (skip !== "project" && B.project && i.project !== B.project) return false;
      for (const x of quick) if (!x[3](i)) return false;
      for (const d of ds) if (d.id !== skip && !matchDim(i, d, B.m[d.id], active)) return false;
      if (q && !words.every((w) => searchText(i).includes(w))) return false;
      return true;
    });
  }

  function card(i) {
    const d = ageDays(i.updated);
    const res = i.resolution && !/^(done|fixed|completed)$/i.test(i.resolution) ? `<span class="badge" title="Resolution">${esc(i.resolution)}</span>` : "";
    const tags = i.tags.map(tagById).filter(Boolean).map(tagBadge).join("");
    const tests = testMini(i.tests || {});
    const who = i.assignee ? `<span class="bc-who" title="Assignee: ${esc(i.assignee)}">${esc(shortName(i.assignee))}</span>` : `<span class="bc-who muted">Unassigned</span>`;
    const hot = prioRank(i.priority) <= 3 ? `<span class="bc-prio" title="Priority: ${esc(i.priority)}">${icon("alert")}</span>` : "";
    return `<div class="bcard ${S.openKey === i.key ? "open" : ""}" data-k="${esc(i.key)}">
      <div class="bc-top"><a href="#" class="bc-key">${esc(i.key)}</a>${hot}<span class="badge ${typeClass(i.type)}">${esc(i.type || "")}</span></div>
      <div class="bc-sum">${esc(i.summary || "")}</div>
      <div class="bc-st">${statusCell(i)}${res}</div>
      ${tags || tests ? `<div class="bc-tags">${tags}${tests}</div>` : ""}
      <div class="bc-foot">${who}<span class="bc-age" title="Last change in Jira: ${esc(fmtDateTime(i.updated))}">${esc(ageText(d))}</span></div>
    </div>`;
  }

  // ---------------------------------------------------------------- toolbar
  function paintBar() {
    const forProj = cards("project");
    const projects = [...new Set(visibleIssues().filter((i) => i.project && isMain(i)).map((i) => i.project))].sort();
    const pn = (p) => forProj.filter((i) => !p || i.project === p).length;
    const projChips = [["", "All"], ...projects.map((p) => [p, p])].map(([v, l]) =>
      `<button data-p="${esc(v)}" class="${B.project === v ? "active" : ""}">${esc(l)}<span class="n">${pn(v)}</span></button>`).join("");
    const quick = QUICK.map(([id, label, ic, fn, title]) => {
      const on = B.quick.includes(id);
      const n = cards("q:" + id).filter(fn).length;  // cards() refreshes activeNow first
      return `<button class="bq ${on ? "on" : ""}" data-q="${id}" title="${esc(title)}">${icon(on ? "check" : ic)}${esc(label)}<span class="n">${n}</span></button>`;
    }).join("");
    const hiddenDims = dims().filter((d) => !dimShown(d));
    const dimBtns = dims().filter(dimShown).map((d) => {
      const sel = B.m[d.id] || [];
      const text = sel.length ? valueName(d, sel[0]) + (sel.length > 1 ? ` +${sel.length - 1}` : "") : "All";
      return `<button class="fbtn ${sel.length ? "on" : ""}" data-d="${d.id}">${esc(d.label)}: <b>${esc(text)}</b>${icon("chev-down")}</button>`;
    }).join("") + (hiddenDims.length ? `<button class="fbtn ghost" id="bdMore">More${icon("chev-down")}</button>` : "");
    const shownCols = COLS.length - B.hide.length;
    const sortName = (SORTS.find((s) => s[0] === B.sort) || SORTS[0])[1];
    $("#bdBar").innerHTML = `
      <div class="bd-row">
        <div class="input-icon bd-search">${icon("search")}<input id="bdQ" placeholder="Search key, summary, assignee…" value="${esc(B.q)}" autocomplete="off"></div>
        <div class="chips" id="bdProj" title="Project">${projChips}</div>
        <div class="bd-quick">${quick}</div>
        <span class="grow"></span>
        <div class="bd-view">
          <button class="fbtn ghost" id="bdColsBtn" title="Show or hide columns">${icon("board")}Columns: <b>${shownCols === COLS.length ? "All" : shownCols + " of " + COLS.length}</b></button>
          <button class="fbtn ghost" id="bdSort" title="Card order inside a column">${icon("list")}<b>${esc(sortName)}</b></button>
          <button class="fbtn ghost" id="bdDays" title="How long finished issues stay in the Done column (from their last change in Jira)">${icon("check")}Done: <b>${B.doneDays} days</b></button>
        </div>
      </div>
      <div class="bd-row bd-row2">
        <span class="bd-lbl">${icon("filter")}Filter</span>
        <div class="fdims">${dimBtns}</div>
        <span class="grow"></span>
        <button class="btn ghost small-btn ${dirty() ? "" : "hidden"}" id="bdClear">${icon("x")}Clear filters</button>
      </div>`;
    bindBar();
  }

  function bindBar() {
    $$("#bdProj button").forEach((b) => b.onclick = () => { B.project = b.dataset.p; save(); paint(); });
    $$(".bq").forEach((b) => b.onclick = () => {
      const id = b.dataset.q;
      B.quick = B.quick.includes(id) ? B.quick.filter((x) => x !== id) : B.quick.concat(id);
      save(); paint();
    });
    const q = $("#bdQ");
    q.oninput = debounce(() => { B.q = q.value; paint(); focusSearch(); }, 160);
    q.onkeydown = (ev) => { if (ev.key === "Escape" && q.value) { q.value = ""; B.q = ""; paint(); focusSearch(); } };
    $$("#bdBar .fbtn[data-d]").forEach((b) => b.onclick = (ev) => { ev.stopPropagation(); openPop(b, b.dataset.d); });
    if ($("#bdMore")) $("#bdMore").onclick = (ev) => { ev.stopPropagation(); showMenu(ev.currentTarget, dims().filter((d) => !dimShown(d)).map((d) => ({
      label: d.label, icon: "filter", onClick: () => { B.more = B.more.concat(d.id); save(); paintBar(); openPop($(`#bdBar .fbtn[data-d="${d.id}"]`), d.id); } }))); };
    $("#bdColsBtn").onclick = (ev) => { ev.stopPropagation(); openPop(ev.currentTarget, "__cols"); };
    $("#bdClear").onclick = () => { B.project = ""; B.q = ""; B.quick = []; B.m = {}; save(); paint(); };
    $("#bdSort").onclick = (ev) => { ev.stopPropagation(); showMenu(ev.currentTarget, SORTS.map(([id, label]) => ({
      label, icon: B.sort === id ? "check" : "none", onClick: () => { B.sort = id; save(); paintCols(); paintBar(); } }))); };
    $("#bdDays").onclick = (ev) => { ev.stopPropagation(); showMenu(ev.currentTarget, [{ hint: "Done issues changed in Jira in the last …" },
      ...DONE_DAYS.map(([v, label]) => ({ label, icon: B.doneDays === v ? "check" : "none", onClick: () => { B.doneDays = v; save(); paint(); } }))]); };
  }
  function focusSearch() { const q = $("#bdQ"); if (!q) return; q.focus(); q.setSelectionRange(q.value.length, q.value.length); }

  // ---------------------------------------------------------------- dropdown (the Issues screen's #fpop look)
  let popKind = null, popOrder = null;
  function openPop(anchor, kind) {
    const pop = $("#fpop");
    if (popKind === kind && !pop.classList.contains("hidden")) { closePop(); popKind = null; return; }
    popKind = kind; popOrder = null;
    popDim = "__board";  // app.js: tells its own filter dropdown code that the popup is in use
    pop.dataset.q = "";
    pop.classList.remove("hidden");
    const r = anchor.getBoundingClientRect();
    place(pop, Math.min(r.left, window.innerWidth - 330 * uiZoom()), r.bottom + 6);
    paintPop(true);
  }
  function paintPop(focus) {
    const pop = $("#fpop");
    if (popKind === "__cols") return paintColsPop(pop);
    const d = dimById(popKind);
    if (!d) return;
    const sel = new Set(B.m[d.id] || []);
    const counts = new Map();
    for (const i of cards(d.id)) for (const v of new Set(d.values(i))) counts.set(v, (counts.get(v) || 0) + 1);
    for (const i of visibleIssues()) if (isMain(i)) for (const v of d.values(i)) if (!counts.has(v)) counts.set(v, 0);
    sel.forEach((v) => { if (!counts.has(v)) counts.set(v, 0); });
    const values = [...counts.keys()].filter((v) => v !== "__active");
    if (d.id === "priority") values.sort((a, b) => (a === NONE) - (b === NONE) || prioRank(a) - prioRank(b));
    else values.sort((a, b) => (counts.get(b) - counts.get(a)) || valueName(d, a).localeCompare(valueName(d, b), "tr"));
    // selected values float up once, when the dropdown opens (rows must not move under the mouse afterwards)
    if (!popOrder) popOrder = values.slice().sort((a, b) => sel.has(b) - sel.has(a));
    const rank = new Map(popOrder.map((v, n) => [v, n]));
    values.sort((a, b) => (rank.has(a) ? rank.get(a) : 1e6) - (rank.has(b) ? rank.get(b) : 1e6));
    const q = (pop.dataset.q || "").toLocaleLowerCase("tr");
    const list = values.filter((v) => !q || valueName(d, v).toLocaleLowerCase("tr").includes(q));
    pop.innerHTML = `<div class="fpop-h"><div class="input-icon grow">${icon("search")}<input id="fpopQ" placeholder="Search ${esc(d.label)}…" value="${esc(pop.dataset.q || "")}" autocomplete="off"></div></div>
      <div class="fpop-list">${list.slice(0, 400).map((v) => `<label class="fpop-row ${counts.get(v) ? "" : "zero"}"><input type="checkbox" data-v="${esc(v)}" ${sel.has(v) ? "checked" : ""}>
        <span class="grow">${esc(valueName(d, v))}</span><span class="muted small">${counts.get(v)}</span></label>`).join("") || `<div class="muted small" style="padding:8px">No matching value.</div>`}</div>
      <div class="fpop-f"><span class="muted small">${sel.size ? sel.size + " selected" : "None selected = all"}</span><span class="grow"></span>
        <button class="btn small-btn ghost" id="fpopClear" ${sel.size ? "" : "disabled"}>Clear</button><button class="btn small-btn" id="fpopClose">Close</button></div>`;
    const inp = $("#fpopQ");
    inp.oninput = () => { pop.dataset.q = inp.value; const pos = inp.selectionStart; paintPop(); const n = $("#fpopQ"); n.focus(); n.setSelectionRange(pos, pos); };
    inp.onkeydown = (ev) => { if (ev.key === "Escape") closePop(); };
    if (focus) setTimeout(() => inp.focus(), 20);
    $$(".fpop-row input", pop).forEach((cb) => cb.onchange = () => {
      const cur = new Set(B.m[d.id] || []);
      cb.checked ? cur.add(cb.dataset.v) : cur.delete(cb.dataset.v);
      B.m[d.id] = [...cur];
      save(); paint(); paintPop();
    });
    $("#fpopClear").onclick = () => { B.m[d.id] = []; save(); paint(); paintPop(); };
    $("#fpopClose").onclick = closePop;
  }
  function paintColsPop(pop) {
    const by = countByCol(cards());
    pop.innerHTML = `<div class="fpop-list">${COLS.map(([id, title]) => `<label class="fpop-row"><input type="checkbox" data-c="${id}" ${B.hide.includes(id) ? "" : "checked"}>
        <span class="grow">${esc(title)}</span><span class="muted small">${by.get(id).length}</span></label>`).join("")}</div>
      <div class="fpop-f"><button class="btn small-btn ghost" id="fpopAll" ${B.hide.length ? "" : "disabled"}>Show all</button><span class="grow"></span><button class="btn small-btn" id="fpopClose">Close</button></div>`;
    $$(".fpop-row input", pop).forEach((cb) => cb.onchange = () => {
      const id = cb.dataset.c;
      B.hide = cb.checked ? B.hide.filter((x) => x !== id) : B.hide.concat(id);
      if (B.hide.length === COLS.length) { B.hide = B.hide.filter((x) => x !== id); cb.checked = true; toast("At least one column stays visible", true); return; }
      save(); paint(); paintPop();
    });
    $("#fpopAll").onclick = () => { B.hide = []; save(); paint(); paintPop(); };
    $("#fpopClose").onclick = closePop;
  }

  // ---------------------------------------------------------------- columns
  function countByCol(list) {
    const by = new Map(COLS.map(([id]) => [id, []]));
    list.forEach((i) => by.get(colOf(i)).push(i));
    return by;
  }
  let lastSig = null;
  function paintCols() {
    const list = cards();
    const by = countByCol(list);
    const order = (SORTS.find((s) => s[0] === B.sort) || SORTS[0])[2];
    const cols = COLS.filter(([id]) => !B.hide.includes(id));
    // a repaint after an edit or a sync (put on board, tag, sync …) keeps where you were; a new filter starts at the top
    const box = $("#bdCols");
    const sig = JSON.stringify([B.project, B.q.trim(), B.quick, B.m, B.hide, B.sort, B.doneDays]);
    const keep = sig === lastSig;
    lastSig = sig;
    const left = box.scrollLeft;
    const tops = new Map($$(".bcol", box).map((c) => [c.dataset.c, $(".bcards", c).scrollTop]));
    box.innerHTML = cols.map(([id, title]) => {
      const cs = by.get(id).sort(order);
      return `<div class="bcol ${cs.length ? "" : "empty"} bcol-${id}" data-c="${id}">
        <div class="bcol-h" title="${esc(title)}"><span class="bname">${esc(title)}</span><span class="bcount">${cs.length}</span></div>
        <div class="bcards">${cs.length ? cs.map(card).join("") : `<div class="bempty">${dirty() ? "No match" : "None"}</div>`}</div>
      </div>`;
    }).join("");
    if (keep) {
      box.scrollLeft = left;
      $$(".bcol", box).forEach((c) => { const t = tops.get(c.dataset.c); if (t) $(".bcards", c).scrollTop = t; });
    }
    const total = visibleIssues().filter((i) => isMain(i) && onBoardNow(i)).length;
    const hidden = cols.length < COLS.length ? ` · ${COLS.length - cols.length} column${COLS.length - cols.length === 1 ? "" : "s"} hidden` : "";
    $("#viewSub").textContent = (dirty() ? `${list.length} of ${total} issues` : `${total} issues`) + hidden + " · placed by real status. Read-only: nothing is written to Jira.";
  }

  function paint() {
    paintBar();
    paintCols();
  }

  function mount() {
    view.innerHTML = `<div class="bd-bar" id="bdBar"></div><div class="bd-cols" id="bdCols"></div>`;
    const cols = $("#bdCols");
    cols.addEventListener("click", (ev) => {
      const c = ev.target.closest(".bcard");
      if (!c) return;
      ev.preventDefault();
      if (ev.ctrlKey) { openExternal(jiraUrl(c.dataset.k)); return; }
      $$(".bcard.open").forEach((x) => x.classList.remove("open"));
      c.classList.add("open");
      openIssue(c.dataset.k);
    });
    cols.addEventListener("auxclick", (ev) => {
      const c = ev.target.closest(".bcard");
      if (c && ev.button === 1) { ev.preventDefault(); openExternal(jiraUrl(c.dataset.k)); }
    });
    cols.addEventListener("contextmenu", (ev) => {
      const c = ev.target.closest(".bcard");
      if (!c) return;
      ev.preventDefault();
      rowMenu(ev, c.dataset.k, { noSelectMenu: true });
    });
    B.mounted = true;
  }

  function show() {
    if (!B.mounted) mount();
    // a re-render (after a sync or an edit in the panel) must not steal the cursor from the search box
    const typing = document.activeElement && document.activeElement.id === "bdQ";
    paint();
    if (typing) focusSearch();
  }

  window.Board = { show, colOf };
})();
