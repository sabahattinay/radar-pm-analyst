/* Radar Notes: notebooks > sections > pages with a light rich-text editor.
   Loaded on the first visit to the Notes screen; uses helpers from app.js ($, api, esc, icon, toast, ...). */
"use strict";

(function () {
  const N = {
    mounted: false,
    tree: { notebooks: [], sections: [], pages: [] },
    sectionId: null,        // active section
    page: null,             // open page {id, title, html, keys, ...}
    openSeq: 0,
    dirty: false, saving: null, saveAgain: false,
    query: "", results: null, searchSeq: 0,
    closedNb: new Set(store.get("notes.closedNb", [])),   // collapsed notebooks
    openSec: new Set(store.get("notes.openSec", [])),     // expanded sections (pages listed under them)
    treeHidden: !!store.get("notes.treeHidden", false),
    focus: false,
    recent: store.get("notes.recent", []),                 // last opened page ids (this computer)
    drag: null,                                            // {kind: "nb" | "sec" | "pg", id}
    win: false,                                            // this is a note window (one page, no tree)
    winTop: false,
  };
  // windows tell each other about saves, so the same page open in two windows stays current
  const WID = Math.random().toString(36).slice(2);
  const bc = "BroadcastChannel" in window ? new BroadcastChannel("pf-notes") : null;
  const tell = (msg) => { if (bc) bc.postMessage(Object.assign({ from: WID }, msg)); };
  const COLORS = [["", "None"], ["blue", "Blue"], ["teal", "Teal"], ["green", "Green"], ["amber", "Amber"], ["orange", "Orange"],
    ["red", "Red"], ["pink", "Pink"], ["purple", "Purple"], ["gray", "Gray"]];
  const ICONS = ["📝", "🧪", "🐞", "✅", "⚠️", "📌", "💡", "📅", "🔧", "✈️", "📊", "🔗", "🧭", "📦", "🗂️", "⭐", "🔥", "🧩", "📣", "🔒"];
  const T_STEPS = '<ul class="check"><li data-checked="0">Step 1</li><li data-checked="0">Step 2</li></ul>';
  const TEMPLATES = [
    { id: "test", label: "Test note", icon: "🧪", title: "Test: ",
      html: '<div class="callout info">Issue: DEMO-… · Environment: TEST · Build: …</div><h2>Case</h2><p>What is tested and why.</p>'
        + '<h2>Preconditions</h2><ul><li>Test data needed</li></ul><h2>Steps</h2>' + T_STEPS
        + '<h2>Expected</h2><p></p><h2>Result</h2><p>Pass / Fail — notes, bug link</p>' },
    { id: "meeting", label: "Meeting note", icon: "📅", title: "Meeting: ",
      html: '<p><b>Date:</b> … · <b>Attendees:</b> …</p><h2>Agenda</h2><ul><li></li></ul><h2>Notes</h2><p></p>'
        + '<h2>Decisions</h2><ul><li></li></ul><h2>Action items</h2><ul class="check"><li data-checked="0">Who — what — when</li></ul>' },
    { id: "bug", label: "Bug analysis", icon: "🐞", title: "Bug: ",
      html: '<div class="callout bad">Impact: which users / screens / systems are affected</div><h2>Summary</h2><p></p>'
        + '<h2>Steps to reproduce</h2><ol><li></li></ol><h2>Expected vs actual</h2><p><b>Expected:</b> …<br><b>Actual:</b> …</p>'
        + '<h2>Logs</h2><pre>paste the log lines here</pre><h2>Root cause</h2><p></p>'
        + '<div class="callout warn">Open question / risk</div><h2>Next steps</h2><ul class="check"><li data-checked="0"></li></ul>' },
  ];
  const LAST = "notes.last";
  const WIDTHS = [["narrow", "Narrow"], ["wide", "Wide"], ["full", "Full"]];
  const saveOpen = () => { store.set("notes.closedNb", [...N.closedNb]); store.set("notes.openSec", [...N.openSec]); };

  // ---------------------------------------------------------------- mount / layout
  function mount() {
    const v = $("#view-notes");
    v.innerHTML = `
      <div class="notes">
        <aside class="nb-tree" id="nbTree">
          <div class="nb-h"><b>Notes</b><span class="grow"></span>
            <button class="icon-btn" id="nbFind" title="Search everything (Ctrl+K)">${icon("search")}</button>
            <button class="icon-btn" id="nbAdd" title="New notebook">${icon("folder")}</button>
            <button class="icon-btn" id="pgAdd" title="New page in the selected section">${icon("plus")}</button>
            <button class="icon-btn" id="treeHide" title="Hide pages (Ctrl+\\)">${icon("sidebar")}</button>
          </div>
          <div class="input-icon nb-search">${icon("search")}<input id="nSearch" placeholder="Search in notes…" autocomplete="off"></div>
          <div id="nbList" class="nb-list"></div>
        </aside>
        <section class="ed-col no-page" id="edCol">
          <div class="ed-strip" id="edStrip"></div>
          <div class="ed-bar">
            <button class="icon-btn" id="treeShow" title="Show pages (Ctrl+\\)">${icon("sidebar")}</button>
            <span id="edPath" class="muted small ed-path"></span><span class="grow"></span>
            <span id="edSaved" class="muted small"></span>
            <button class="icon-btn" id="edHome" title="Notes home (pinned, recent, templates)">${icon("note")}</button>
            <button class="icon-btn" id="edOutlineBtn" title="Outline of the page's headings">${icon("list")}</button>
            <button class="btn small-btn" id="edTasks" title="Send the open checklist items of this page to Tasks (one task each, linked to this page)">${icon("board")}Tasks</button>
            <button class="icon-btn" id="edPin" title="Pin to the top of the tree">${icon("pin")}</button>
            <button class="icon-btn" id="edTop" title="Keep this window on top">${icon("monitor")}</button>
            <button class="icon-btn" id="edPop" title="Open in a new window (stays open next to the other screens)">${icon("external")}</button>
            <div class="wseg" id="edWidth" title="Page width">${WIDTHS.map(([k, l]) => `<button data-w="${k}">${l}</button>`).join("")}</div>
            <button class="icon-btn" id="edFocus" title="Focus mode (Esc leaves)">${icon("focus")}</button>
          </div>
          <div class="ed-empty" id="edEmpty"></div>
          <div class="ed hidden" id="edBox">
            <div class="ed-page" id="edPage">
              <div class="ed-titlerow"><button class="pg-icon" id="edIcon" title="Page icon"></button><input id="edTitle" class="ed-title" placeholder="Untitled" autocomplete="off"></div>
              <div id="edMeta" class="ed-meta"></div>
              <div id="edKeys" class="ed-keys hidden"></div>
              <div id="ed" class="ed-body" contenteditable="true" spellcheck="false" data-ph="Write here. Type / for blocks, # for a heading, - for a list, [] for a checklist, [[ for a page link."></div>
              <div id="edBack" class="ed-back hidden"></div>
            </div>
            <nav class="ed-outline hidden" id="edOutline"></nav>
          </div>
        </section>
      </div>
      <div class="blk-handle hidden" id="blkHandle" draggable="true" title="Drag to move · click for options">⋮⋮</div>
      <button class="pre-copy hidden" id="preCopy" title="Copy the block">Copy</button>
      <div class="blk-drop hidden" id="blkDrop"></div>
      <div class="fmt-bubble hidden" id="fmtBubble">
        ${tool("bold", "B", "Bold (Ctrl+B)", "b")}${tool("italic", "I", "Italic (Ctrl+I)", "i")}${tool("underline", "U", "Underline (Ctrl+U)", "u")}${tool("strikeThrough", "S", "Strikethrough", "s")}
        <span class="sep"></span>${tool("h2", "H", "Heading")}${tool("p", "¶", "Normal text")}${tool("link", "Link", "Insert link")}
        <span class="sep"></span>${tool("removeFormat", "⌫", "Clear formatting")}
      </div>
      <div class="slash-menu hidden" id="slashMenu"></div>
      <div class="n-pick hidden" id="nPick"></div>`;
    bindLayout();
    applyTreeHidden();
    N.mounted = true;
  }
  function tool(cmd, label, title, cls) {
    return `<button data-cmd="${cmd}" title="${esc(title)}" class="${cls || ""}">${label}</button>`;
  }

  async function loadTree() {
    N.tree = (await api("/api/notes/tree")).tree;
    if (!N.sectionId || !N.tree.sections.some((s) => s.id === N.sectionId)) N.sectionId = (N.tree.sections[0] || {}).id || null;
  }

  // ---------------------------------------------------------------- left: one tree (notebook › section › page) or search results
  const pgIcon = (p) => p.icon ? `<span class="pg-emo">${esc(p.icon)}</span>` : icon("file");
  const pageRow = (p, flat) => `<div class="pg-item ${flat ? "flat" : ""} ${N.page && N.page.id === p.id ? "active" : ""}" data-p="${p.id}" draggable="true" title="Last change ${esc(fmtDateTime(p.updated))}">${pgIcon(p)}<span class="pg-t">${esc(p.title || "(Untitled)")}</span></div>`;
  const nbOf = (sid) => N.tree.notebooks.find((n) => n.id === (N.tree.sections.find((s) => s.id === sid) || {}).notebook_id) || {};
  function quickRows() {  // pinned pages and the last few opened ones, above the notebooks
    const byId = new Map(N.tree.pages.map((p) => [p.id, p]));
    const pinned = N.tree.pages.filter((p) => p.pinned).sort((a, b) => String(a.title).localeCompare(String(b.title)));
    const recent = N.recent.map((id) => byId.get(id)).filter((p) => p && !p.pinned).slice(0, 5);
    let out = "";
    if (pinned.length) out += `<div class="tq-h">${icon("pin")}Pinned</div>` + pinned.map((p) => pageRow(p, true)).join("");
    if (recent.length) out += `<div class="tq-h">${icon("clock")}Recent</div>` + recent.map((p) => pageRow(p, true)).join("");
    return out ? `<div class="tq">${out}</div>` : "";
  }

  function paintTree() {
    const box = $("#nbList");
    if (N.results) {
      box.innerHTML = N.results.length ? N.results.map((r) => `<div class="pg-item res ${N.page && N.page.id === r.id ? "active" : ""}" data-p="${r.id}">
          <div class="pg-t">${esc(r.title || "(Untitled)")}</div>
          <div class="pg-s">${r.snippet.pre ? "…" : ""}${r.snippet.parts.map((x) => x.m ? `<mark>${esc(x.t)}</mark>` : esc(x.t)).join("")}${r.snippet.post ? "…" : ""}</div>
          <div class="muted small">${esc(r.notebook || "")} › ${esc(r.section || "")}</div></div>`).join("")
        : `<div class="muted small pad">No matching notes.</div>`;
    } else {
      const bySec = new Map();
      N.tree.pages.forEach((p) => { if (!bySec.has(p.section_id)) bySec.set(p.section_id, []); bySec.get(p.section_id).push(p); });
      box.innerHTML = quickRows() + N.tree.notebooks.map((nb) => {
        const shut = N.closedNb.has(nb.id);
        const secs = shut ? [] : N.tree.sections.filter((s) => s.notebook_id === nb.id);
        return `<div class="nb nbc-${esc(nb.color || "none")}">
          <div class="nb-name" data-nb="${nb.id}" draggable="true">${icon(shut ? "chev-right" : "chev-down")}<span class="nb-dot"></span><span class="grow">${esc(nb.name)}</span><button class="icon-btn nb-sec-add" title="New section">${icon("plus")}</button></div>
          ${secs.map((s) => {
            const pages = bySec.get(s.id) || [];
            const open = N.openSec.has(s.id);
            return `<div class="sec-item ${s.id === N.sectionId ? "active" : ""}" data-sec="${s.id}" draggable="true">${icon(open ? "chev-down" : "chev-right")}<span class="grow">${esc(s.name)}</span><span class="n">${pages.length}</span><button class="icon-btn sec-pg-add" title="New page in this section">${icon("plus")}</button></div>
              ${open ? `<div class="pg-group">${pages.length ? pages.map((p) => pageRow(p)).join("") : `<div class="pg-none">No pages yet</div>`}</div>` : ""}`;
          }).join("")}
        </div>`;
      }).join("") || `<div class="muted small pad">Create a notebook with the folder button above.</div>`;
      $$(".sec-item", box).forEach((el) => {
        const sid = +el.dataset.sec;
        el.onclick = () => { N.sectionId = sid; N.openSec.has(sid) ? N.openSec.delete(sid) : N.openSec.add(sid); saveOpen(); paintTree(); };
        el.oncontextmenu = (ev) => { ev.preventDefault(); sectionMenu(ev, sid); };
        $(".sec-pg-add", el).onclick = (ev) => { ev.stopPropagation(); N.sectionId = sid; newPageMenu(ev.currentTarget); };
      });
      $$(".nb-name", box).forEach((el) => {
        const nid = +el.dataset.nb;
        el.onclick = () => { N.closedNb.has(nid) ? N.closedNb.delete(nid) : N.closedNb.add(nid); saveOpen(); paintTree(); };
        el.oncontextmenu = (ev) => { ev.preventDefault(); notebookMenu(ev, nid); };
        $(".nb-sec-add", el).onclick = (ev) => { ev.stopPropagation(); newSection(nid); };
      });
    }
    $$(".pg-item", box).forEach((el) => {
      el.onclick = () => openPage(+el.dataset.p);
      el.oncontextmenu = (ev) => { ev.preventDefault(); pageMenu(ev, +el.dataset.p); };
    });
  }
  // drag and drop: page -> section (move), section -> section / notebook (order, other notebook), notebook -> notebook (order)
  function dropTarget(ev) {
    const d = N.drag;
    if (!d || N.results) return null;
    if (d.kind === "pg") { const el = ev.target.closest(".sec-item"); return el ? { el, cls: "drop-in" } : null; }
    if (d.kind === "sec") {
      const el = ev.target.closest(".sec-item, .nb-name");
      if (!el || (el.dataset.sec && +el.dataset.sec === d.id)) return null;
      return { el, cls: el.dataset.sec ? "drop-before" : "drop-in" };
    }
    const el = ev.target.closest(".nb-name");
    return el && +el.dataset.nb !== d.id ? { el, cls: "drop-before" } : null;
  }
  function clearDrop() { $$("#nbList .drop-in, #nbList .drop-before").forEach((e) => e.classList.remove("drop-in", "drop-before")); }
  function bindDrag() {
    const box = $("#nbList");
    box.addEventListener("dragstart", (ev) => {
      const el = ev.target.closest && ev.target.closest("[draggable=true]");
      if (!el) return;
      N.drag = el.dataset.p ? { kind: "pg", id: +el.dataset.p } : el.dataset.sec ? { kind: "sec", id: +el.dataset.sec } : { kind: "nb", id: +el.dataset.nb };
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", "");
      el.classList.add("dragging");
    });
    box.addEventListener("dragover", (ev) => {
      const t = dropTarget(ev);
      clearDrop();
      if (!t) return;
      ev.preventDefault();
      t.el.classList.add(t.cls);
    });
    box.addEventListener("dragleave", (ev) => { if (!box.contains(ev.relatedTarget)) clearDrop(); });
    box.addEventListener("dragend", () => { clearDrop(); $$("#nbList .dragging").forEach((e) => e.classList.remove("dragging")); N.drag = null; });
    box.addEventListener("drop", async (ev) => {
      const t = dropTarget(ev), d = N.drag;
      clearDrop();
      if (!t) return;
      ev.preventDefault();
      try {
        if (d.kind === "pg") {
          const sid = +t.el.dataset.sec, p = N.tree.pages.find((x) => x.id === d.id);
          if (!p || p.section_id === sid) return;
          await api(`/api/notes/pages/${d.id}`, { method: "PATCH", body: { section_id: sid } });
          p.section_id = sid;
          if (N.page && N.page.id === d.id) N.page.section_id = sid;
          N.openSec.add(sid); saveOpen();
          toast("Page moved");
        } else if (d.kind === "sec") {
          const nid = t.el.dataset.sec ? N.tree.sections.find((s) => s.id === +t.el.dataset.sec).notebook_id : +t.el.dataset.nb;
          const ids = N.tree.sections.filter((s) => s.notebook_id === nid && s.id !== d.id).map((s) => s.id);
          const at = t.el.dataset.sec ? ids.indexOf(+t.el.dataset.sec) : ids.length;
          ids.splice(at, 0, d.id);
          N.tree = (await api("/api/notes/order", { method: "POST", body: { kind: "sections", notebook_id: nid, ids } })).tree;
          N.closedNb.delete(nid); saveOpen();
        } else {
          const ids = N.tree.notebooks.filter((n) => n.id !== d.id).map((n) => n.id);
          ids.splice(ids.indexOf(+t.el.dataset.nb), 0, d.id);
          N.tree = (await api("/api/notes/order", { method: "POST", body: { kind: "notebooks", ids } })).tree;
        }
        paintTree(); paintPath();
      } catch (e) { fail(e); }
    });
  }

  // highlight the open page without rebuilding the tree
  function markActive() {
    $$("#nbList .pg-item").forEach((el) => el.classList.toggle("active", !!N.page && +el.dataset.p === N.page.id));
  }

  // tree hide (Ctrl+\) and focus mode (hides every menu; Esc leaves)
  function applyTreeHidden() {
    $("#view-notes").classList.toggle("tree-hidden", N.treeHidden || N.focus);
    document.documentElement.dataset.focus = N.focus ? "1" : "";
    $("#edFocus").classList.toggle("on", N.focus);
  }
  function toggleTree() { if (N.focus) N.focus = false; else { N.treeHidden = !N.treeHidden; store.set("notes.treeHidden", N.treeHidden); } applyTreeHidden(); }
  function toggleFocus(on) { N.focus = on === undefined ? !N.focus : on; applyTreeHidden(); if (N.focus && N.page) $("#ed").focus(); }

  // page width is a per-page view choice, kept on this computer only
  function applyWidth() {
    const w = N.page ? (store.get("notes.width", {})[N.page.id] || "wide") : "wide";
    $("#edPage").dataset.w = w;
    $$("#edWidth button").forEach((b) => b.classList.toggle("on", b.dataset.w === w));
  }
  function setWidth(w) {
    if (!N.page) return;
    const all = store.get("notes.width", {});
    if (w === "wide") delete all[N.page.id]; else all[N.page.id] = w;
    store.set("notes.width", all);
    applyWidth();
  }

  const at = (ev) => ({ getBoundingClientRect: () => ({ left: ev.clientX, right: ev.clientX, top: ev.clientY, bottom: ev.clientY }) });

  function notebookMenu(ev, nid) {
    const nb = N.tree.notebooks.find((x) => x.id === nid);
    showMenu(at(ev), [
      { hint: nb.name },
      { label: "New section", icon: "plus", onClick: () => newSection(nid) },
      { label: "Rename", icon: "edit", onClick: () => rename("notebooks", nid, nb.name, "Notebook name") },
      { label: "Colour…", icon: "tag", onClick: () => colorPicker(at(ev), nid) },
      "sep",
      { label: "Delete notebook", icon: "trash", onClick: async () => {
        const secs = N.tree.sections.filter((s) => s.notebook_id === nid).map((s) => s.id);
        const n = N.tree.pages.filter((p) => secs.includes(p.section_id)).length;
        if (!(await confirmDialog(`Delete notebook "${nb.name}" and the ${n} page${n === 1 ? "" : "s"} in it? This cannot be undone (the daily backup keeps a copy).`, "Delete"))) return;
        try { N.tree = (await api(`/api/notes/notebooks/${nid}`, { method: "DELETE" })).tree; afterTreeChange(); } catch (e) { fail(e); }
      } },
    ]);
  }
  function sectionMenu(ev, sid) {
    const sec = N.tree.sections.find((x) => x.id === sid);
    showMenu(at(ev), [
      { hint: sec.name },
      { label: "New page", icon: "plus", onClick: () => { N.sectionId = sid; newPage(); } },
      { label: "Rename", icon: "edit", onClick: () => rename("sections", sid, sec.name, "Section name") },
      "sep",
      { label: "Delete section", icon: "trash", onClick: async () => {
        const n = N.tree.pages.filter((p) => p.section_id === sid).length;
        if (!(await confirmDialog(`Delete section "${sec.name}" and the ${n} page${n === 1 ? "" : "s"} in it? This cannot be undone (the daily backup keeps a copy).`, "Delete"))) return;
        try { N.tree = (await api(`/api/notes/sections/${sid}`, { method: "DELETE" })).tree; afterTreeChange(); } catch (e) { fail(e); }
      } },
    ]);
  }
  async function rename(kind, id, current, label) {
    const v = await formModal({ title: "Rename", fields: [{ name: "name", label, value: current }], ok: "Save" });
    if (!v || !v.name.trim()) return;
    try { N.tree = (await api(`/api/notes/${kind}/${id}`, { method: "PATCH", body: { name: v.name } })).tree; paintTree(); paintPath(); } catch (e) { fail(e); }
  }
  async function newNotebook() {
    const v = await formModal({ title: "New notebook", fields: [{ name: "name", label: "Notebook name", placeholder: "e.g. Meetings, Partner, Test notes" }], ok: "Create" });
    if (!v || !v.name.trim()) return;
    try {
      const r = await api("/api/notes/notebooks", { method: "POST", body: { name: v.name } });
      N.tree = r.tree;
      N.sectionId = (N.tree.sections.find((s) => s.notebook_id === r.id) || {}).id || N.sectionId;
      afterTreeChange();
    } catch (e) { fail(e); }
  }
  async function newSection(nid) {
    const v = await formModal({ title: "New section", fields: [{ name: "name", label: "Section name", placeholder: "e.g. Sprint 8, Payments" }], ok: "Create" });
    if (!v || !v.name.trim()) return;
    try { const r = await api("/api/notes/sections", { method: "POST", body: { notebook_id: nid, name: v.name } }); N.tree = r.tree; N.sectionId = r.id; afterTreeChange(); } catch (e) { fail(e); }
  }
  function afterTreeChange() {
    if (!N.tree.sections.some((s) => s.id === N.sectionId)) N.sectionId = (N.tree.sections[0] || {}).id || null;
    if (N.page && !N.tree.pages.some((p) => p.id === N.page.id)) closePage();
    paintTree();
  }

  // ---------------------------------------------------------------- page menu
  function pageMenu(ev, pid) {
    const p = N.tree.pages.find((x) => x.id === pid) || {};
    const moveTo = N.tree.sections.filter((s) => s.id !== p.section_id).map((s) => {
      const nb = N.tree.notebooks.find((n) => n.id === s.notebook_id) || {};
      return { label: `${nb.name} › ${s.name}`, onClick: async () => {
        try { await api(`/api/notes/pages/${pid}`, { method: "PATCH", body: { section_id: s.id } }); await loadTree(); paintTree(); paintPath(); toast("Page moved"); } catch (e) { fail(e); }
      } };
    });
    showMenu(at(ev), [
      { hint: p.title || "(Untitled)" },
      { label: "Open", icon: "file", onClick: () => openPage(pid) },
      { label: "Open in new window", icon: "external", onClick: () => popOut(pid) },
      { label: p.pinned ? "Unpin" : "Pin to top", icon: "pin", onClick: () => setLook(pid, { pinned: !p.pinned }) },
      { label: "Icon…", icon: "edit", onClick: () => iconPicker(at(ev), pid) },
      ...(moveTo.length ? [{ hint: "Move" }, ...moveTo] : []),
      "sep",
      { label: "Delete page", icon: "trash", onClick: async () => {
        if (!(await confirmDialog(`Delete page "${p.title || "Untitled"}"? This cannot be undone (the daily backup keeps a copy).`, "Delete"))) return;
        try {
          await api(`/api/notes/pages/${pid}`, { method: "DELETE" });
          if (N.page && N.page.id === pid) closePage();
          await loadTree(); paintTree();
        } catch (e) { fail(e); }
      } },
    ]);
  }

  const runSearch = debounce(async () => {
    const q = N.query.trim();
    const seq = ++N.searchSeq;
    if (q.length < 2) { N.results = null; paintTree(); return; }
    try {
      const r = await api("/api/notes/search?q=" + encodeURIComponent(q));
      if (seq === N.searchSeq) { N.results = r.results; paintTree(); }
    } catch (e) { fail(e); }
  }, 200);
  function clearSearch() { N.query = ""; N.results = null; const s = $("#nSearch"); if (s) s.value = ""; }

  // ---------------------------------------------------------------- right: editor
  function newPageMenu(anchor) {
    showMenu(anchor, [
      { hint: "New page" },
      { label: "Blank page", icon: "file", onClick: () => newPage() },
      ...TEMPLATES.map((t) => ({ label: t.icon + "  " + t.label, onClick: () => newPage(t) })),
    ]);
  }
  async function newPage(tpl) {
    if (!N.sectionId) { await newNotebook(); if (!N.sectionId) return; }
    await flush();
    try {
      const body = tpl ? { section_id: N.sectionId, title: tpl.title, html: tpl.html, icon: tpl.icon } : { section_id: N.sectionId, title: "" };
      const r = await api("/api/notes/pages", { method: "POST", body });
      await loadTree();
      clearSearch();
      N.closedNb.delete((N.tree.sections.find((s) => s.id === N.sectionId) || {}).notebook_id);
      N.openSec.add(N.sectionId); saveOpen();
      paintTree();
      showPage(r.page);
      if (tpl) $("#edTitle").value = tpl.title;  // "Bug: " keeps its space (the server trims the stored title)
      $("#edTitle").focus();
    } catch (e) { fail(e); }
  }

  async function openPage(pid) {
    const seq = ++N.openSeq;
    await flush();
    try {
      const { page } = await api(`/api/notes/pages/${pid}`);
      if (seq !== N.openSeq) return;
      // a page made elsewhere (a meeting note, a task's page) may sit in a notebook the tree has not seen yet
      if (N.tree && !N.tree.pages.some((p) => p.id === page.id)) { await loadTree(); paintTree(); }
      if (seq !== N.openSeq) return;
      const fresh = !N.openSec.has(page.section_id) || N.closedNb.has((N.tree.sections.find((s) => s.id === page.section_id) || {}).notebook_id);
      if (!N.results) N.sectionId = page.section_id;
      showPage(page);
      if (!N.results && fresh) {  // unfold the page's section so it shows in the tree
        N.openSec.add(page.section_id);
        N.closedNb.delete((N.tree.sections.find((s) => s.id === page.section_id) || {}).notebook_id);
        saveOpen();
        paintTree();
      }
    } catch (e) { fail(e); }
  }

  // stored pages reference images as /notes-img/<id>.<ext>; the session key is added only for display
  const withImgKey = (html) => (html || "").replace(/(src="\/notes-img\/[0-9a-f]{32}\.(?:webp|png|jpg))(")/g, (m, a, b) => a + "?k=" + encodeURIComponent(API_KEY) + b);

  function showPage(page) {
    N.page = page;
    N.dirty = false;
    if (!N.win) { try { localStorage.setItem("pf." + LAST, String(page.id)); } catch (e) { /* ignore */ } }
    if (N.win) document.title = page.title || "Note";
    $("#edEmpty").classList.add("hidden");
    $("#edBox").classList.remove("hidden");
    $("#edCol").classList.remove("no-page");
    $("#edTitle").value = page.title || "";
    const ed = $("#ed");
    ed.innerHTML = withImgKey(page.html);
    linkKeys(ed);
    paintPath();
    paintKeys(page.keys || []);
    $("#edSaved").textContent = page.updated ? "Last change " + fmtDateTime(page.updated) : "";
    applyWidth();
    markActive();
    paintLook();
    paintMeta();
    paintBack(page.backlinks || []);
    refreshPageLinks(ed);
    paintOutline();
    hideHandles();
    $("#edBox").scrollTop = 0;
    N.recent = [page.id, ...N.recent.filter((x) => x !== page.id)].slice(0, 8);
    store.set("notes.recent", N.recent);
  }
  function closePage() {
    N.page = null;
    $("#edBox").classList.add("hidden");
    $("#edEmpty").classList.remove("hidden");
    $("#edCol").classList.add("no-page");
    hideHandles();
    markActive();
    paintHome();
  }
  const secPath = (sid) => { const s = N.tree.sections.find((x) => x.id === sid) || {}; const nb = N.tree.notebooks.find((n) => n.id === s.notebook_id) || {}; return `${nb.name || ""} › ${s.name || ""}`; };

  // start page (no page open): new page from a template, pinned and recent pages, a few tips
  function paintHome() {
    const box = $("#edEmpty");
    if (!box || N.win) return;
    const byId = new Map(N.tree.pages.map((p) => [p.id, p]));
    const pinned = N.tree.pages.filter((p) => p.pinned).sort((a, b) => String(a.title).localeCompare(String(b.title)));
    const recent = N.recent.map((id) => byId.get(id)).filter((p) => p && !p.pinned).slice(0, 6);
    const seen = new Set([...pinned, ...recent].map((p) => p.id));
    const edited = N.tree.pages.filter((p) => !seen.has(p.id)).slice(0, 6);  // the tree is newest first
    const card = (p) => `<button class="nh-card" data-p="${p.id}"><span class="nh-ico">${p.icon ? esc(p.icon) : icon("file")}</span>
      <span class="nh-txt"><b>${esc(p.title || "(Untitled)")}</b><span>${esc(secPath(p.section_id))} · ${esc(fmtDateTime(p.updated))}</span></span></button>`;
    const block = (title, list) => list.length ? `<div class="nh-h">${title}</div><div class="nh-grid">${list.map(card).join("")}</div>` : "";
    const target = N.sectionId ? secPath(N.sectionId) : "";
    box.innerHTML = `<div class="nh">
      <h2>Notes</h2>
      <p class="muted small">${N.tree.pages.length} page${N.tree.pages.length === 1 ? "" : "s"} in ${N.tree.notebooks.length} notebook${N.tree.notebooks.length === 1 ? "" : "s"}${target ? ` · a new page goes to <b>${esc(target)}</b>` : ""}</p>
      <div class="nh-new">${[{ id: "", label: "Blank page", icon: "📄" }, ...TEMPLATES].map((t) => `<button class="nh-tpl" data-t="${t.id}"><span>${t.icon}</span>${esc(t.label)}</button>`).join("")}</div>
      ${block("Pinned", pinned)}${block("Recently opened", recent)}${block("Recently edited", edited)}
      <div class="nh-tips muted small"><b>Tips</b> · <kbd>/</kbd> blocks · <kbd>#</kbd> <kbd>-</kbd> <kbd>[]</kbd> then space: heading, list, checklist · <kbd>[[</kbd> link a page · type <kbd>DEMO-</kbd> to pick an issue · <kbd>Ctrl K</kbd> search · <kbd>Ctrl \\</kbd> hide the tree</div>
    </div>`;
    $$(".nh-card", box).forEach((b) => b.onclick = () => openPage(+b.dataset.p));
    $$(".nh-tpl", box).forEach((b) => b.onclick = () => newPage(TEMPLATES.find((t) => t.id === b.dataset.t)));
  }

  // created / edited / words under the title
  function paintMeta() {
    const p = N.page;
    if (!p) return;
    const bits = [];
    if (p.created) bits.push("Created " + fmtDateTime(p.created).slice(0, 10));
    if (p.updated) bits.push("Edited " + fmtDateTime(p.updated));
    if (p.words != null) bits.push(`${p.words} word${p.words === 1 ? "" : "s"}`);
    const n = (p.backlinks || []).length;
    if (n) bits.push(`<a href="#" id="edBackJump">Linked from ${n} page${n === 1 ? "" : "s"}</a>`);
    $("#edMeta").innerHTML = bits.map((b) => b.startsWith("<a") ? b : esc(b)).join(" · ");
    const j = $("#edBackJump");
    if (j) j.onclick = (ev) => { ev.preventDefault(); $("#edBack").scrollIntoView({ behavior: "smooth", block: "center" }); };
  }

  // pages whose [[link]] points to this one, below the text
  function paintBack(list) {
    const box = $("#edBack");
    if (!list.length) { box.classList.add("hidden"); box.innerHTML = ""; return; }
    const byId = new Map(N.tree.pages.map((p) => [p.id, p]));
    box.classList.remove("hidden");
    box.innerHTML = `<div class="eb-h">${icon("back")}Linked from</div>` + list.map((b) => {
      const tp = byId.get(b.id) || {};
      return `<button class="eb-item" data-p="${b.id}"><span class="nh-ico">${b.icon ? esc(b.icon) : icon("file")}</span><b>${esc(b.title || "(Untitled)")}</b><span class="muted small">${esc(tp.section_id ? secPath(tp.section_id) : "")}</span></button>`;
    }).join("");
    $$(".eb-item", box).forEach((el) => el.onclick = () => openPage(+el.dataset.p));
  }

  // [[page]] links show the page's current title; a deleted page is marked
  function refreshPageLinks(root) {
    const byId = new Map(N.tree.pages.map((p) => [p.id, p]));
    $$("a.pl", root).forEach((a) => {
      const p = byId.get(+a.dataset.page);
      a.classList.toggle("pl-missing", !p);
      a.title = p ? "Ctrl+click: open the page" : "This page was deleted";
      if (p && (p.title || "(Untitled)") !== a.textContent) a.textContent = p.title || "(Untitled)";
    });
  }

  // outline: the page's headings at the right, the one in view highlighted
  const HEADS = "#ed h1, #ed h2, #ed h3";
  function paintOutline() {
    const box = $("#edOutline"), hs = $$(HEADS);
    const on = store.get("notes.outline", true);
    $("#edOutlineBtn").classList.toggle("on", on);
    if (!on || hs.length < 2 || N.win) { box.classList.add("hidden"); box.innerHTML = ""; return; }
    box.classList.remove("hidden");
    box.innerHTML = `<div class="eo-h">On this page</div>` + hs.map((h, i) =>
      `<a href="#" data-i="${i}" class="eo-${h.tagName.toLowerCase()}">${esc(h.textContent.trim() || "(empty heading)")}</a>`).join("");
    $$("a", box).forEach((a) => a.onclick = (ev) => {
      ev.preventDefault();
      const h = $$(HEADS)[+a.dataset.i];
      if (h) h.scrollIntoView({ block: "start", behavior: "smooth" });
    });
    markOutline();
  }
  const outlineSoon = debounce(paintOutline, 400);
  function markOutline() {
    const box = $("#edOutline");
    if (box.classList.contains("hidden")) return;
    const top = $("#edBox").getBoundingClientRect().top + 60;
    let cur = 0;
    $$(HEADS).forEach((h, i) => { if (h.getBoundingClientRect().top <= top) cur = i; });
    $$("a", box).forEach((a, i) => a.classList.toggle("on", i === cur));
  }
  function paintPath() {
    if (!N.page) return;
    const p = N.tree.pages.find((x) => x.id === N.page.id) || N.page;
    const sec = N.tree.sections.find((s) => s.id === (p.section_id || N.page.section_id)) || {};
    const nb = N.tree.notebooks.find((n) => n.id === sec.notebook_id) || {};
    $("#edPath").textContent = `${nb.name || ""} › ${sec.name || ""}`;
    $("#edStrip").className = "ed-strip nbc-" + (nb.color || "none");
  }
  // icon before the title and the pin button follow the tree's copy of the page
  function paintLook() {
    if (!N.page) return;
    const p = N.tree.pages.find((x) => x.id === N.page.id) || N.page;
    $("#edIcon").textContent = p.icon || "";
    $("#edIcon").classList.toggle("empty", !p.icon);
    $("#edPin").classList.toggle("on", !!p.pinned);
    $("#edPin").title = p.pinned ? "Unpin" : "Pin to the top of the tree";
  }
  async function setLook(pid, patch) {
    try {
      await api(`/api/notes/pages/${pid}`, { method: "PATCH", body: patch });
      const tp = N.tree.pages.find((x) => x.id === pid);
      if (tp) { if ("icon" in patch) tp.icon = patch.icon; if ("pinned" in patch) tp.pinned = patch.pinned ? 1 : 0; }
      tell({ type: "look", pid, patch });
      if (N.page && N.page.id === pid) paintLook();
      paintTree();
    } catch (e) { fail(e); }
  }

  // small grid pop-up for colours and icons
  function picker(anchor, html, onPick) {
    const pop = $("#nPick");
    pop.innerHTML = html;
    pop.classList.remove("hidden");
    const r = anchor.getBoundingClientRect(), z = uiZoom();
    place(pop, Math.min(r.left, window.innerWidth - pop.offsetWidth * z - 10), r.bottom + 6);
    const close = () => { pop.classList.add("hidden"); document.removeEventListener("mousedown", away, true); };
    const away = (ev) => { if (!pop.contains(ev.target)) close(); };
    setTimeout(() => document.addEventListener("mousedown", away, true), 0);
    $$("[data-v]", pop).forEach((b) => b.onclick = () => { close(); onPick(b.dataset.v); });
  }
  function colorPicker(anchor, nid) {
    const nb = N.tree.notebooks.find((n) => n.id === nid) || {};
    picker(anchor, `<div class="np-h">Notebook colour</div><div class="np-grid">${COLORS.map(([k, l]) =>
      `<button data-v="${k}" class="np-col nbc-${k || "none"} ${(nb.color || "") === k ? "on" : ""}" title="${l}"><span class="nb-dot"></span></button>`).join("")}</div>`,
    async (v) => {
      try { N.tree = (await api(`/api/notes/notebooks/${nid}`, { method: "PATCH", body: { color: v } })).tree; paintTree(); paintPath(); } catch (e) { fail(e); }
    });
  }
  function iconPicker(anchor, pid) {
    picker(anchor, `<div class="np-h">Page icon</div><div class="np-grid">${ICONS.map((i) => `<button data-v="${i}" class="np-emo">${i}</button>`).join("")}</div>
      <button data-v="" class="btn small-btn ghost np-none">No icon</button>`, (v) => setLook(pid, { icon: v }));
  }

  // Jira keys in the page: a strip with their real status (from the already loaded list; no Jira calls)
  function paintKeys(keys) {
    const box = $("#edKeys");
    if (!keys.length) { box.classList.add("hidden"); box.innerHTML = ""; return; }
    const byKey = new Map(S.issues.map((i) => [i.key, i]));
    box.classList.remove("hidden");
    box.innerHTML = `<span class="muted small">Issues on this page:</span>` + keys.map((k) => {
      const i = byKey.get(k);
      const st = i ? statusCell(i).replace(/<div class="jira-was"[\s\S]*?<\/div>/, "") : `<span class="badge c-gray">Not in Radar</span>`;
      return `<button class="kchip" data-key="${esc(k)}" title="${esc(i ? i.summary : "Open in Jira")}"><b>${esc(k)}</b>${st}</button>`;
    }).join("");
    $$(".kchip", box).forEach((b) => b.onclick = () => openKey(b.dataset.key));
  }
  function openKey(key) {
    if (S.issues.some((i) => i.key === key)) openIssue(key);
    else openExternal(jiraUrl(key));
  }

  // wrap DEMO-123 style keys of known projects into links (only when the editor is not being typed in)
  function linkKeys(root) {
    const projects = new Set(S.issues.map((i) => i.project).filter(Boolean));
    if (!projects.size) return;
    const re = /\b([A-Z][A-Z0-9]{1,14})-(\d{1,7})\b/g;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => (n.parentElement && n.parentElement.closest("a, pre, code") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    const todo = [];
    while (walker.nextNode()) if (re.test(walker.currentNode.nodeValue)) todo.push(walker.currentNode);
    for (const node of todo) {
      const frag = document.createDocumentFragment();
      let last = 0;
      const text = node.nodeValue;
      text.replace(re, (m, proj, num, idx) => {
        if (!projects.has(proj)) return m;
        frag.appendChild(document.createTextNode(text.slice(last, idx)));
        const a = document.createElement("a");
        a.className = "jk"; a.href = "#"; a.dataset.key = m; a.textContent = m; a.title = "Ctrl+click: open the issue";
        frag.appendChild(a);
        last = idx + m.length;
        return m;
      });
      if (!last) continue;
      frag.appendChild(document.createTextNode(text.slice(last)));
      node.parentNode.replaceChild(frag, node);
    }
  }

  // ---------------------------------------------------------------- saving
  const saveSoon = debounce(() => save(), 500);
  function markDirty() {
    if (!N.page) return;
    N.dirty = true;
    $("#edSaved").textContent = "Not saved…";
    saveSoon();
  }
  async function save() {
    if (!N.page || !N.dirty) return;
    if (N.saving) { N.saveAgain = true; return N.saving; }
    const page = N.page;
    N.dirty = false;
    const body = { title: $("#edTitle").value, html: $("#ed").innerHTML };
    $("#edSaved").textContent = "Saving…";
    N.saving = api(`/api/notes/pages/${page.id}`, { method: "PUT", body }).then((r) => {
      tell({ type: "saved", pid: page.id, title: r.page.title, updated: r.page.updated });
      if (N.page && N.page.id === page.id) {
        N.page.updated = r.page.updated;
        N.page.words = r.page.words;
        paintMeta();
        if (N.win) document.title = r.page.title || "Note";
        $("#edSaved").textContent = "Saved " + fmtDateTime(r.page.updated).slice(-5);
        if (JSON.stringify(r.page.keys) !== JSON.stringify(N.page.keys || [])) { N.page.keys = r.page.keys; paintKeys(r.page.keys); }
      }
      const tp = N.tree.pages.find((x) => x.id === page.id);
      if (tp) { tp.title = r.page.title; tp.updated = r.page.updated; }
      if (!N.results) {  // keep the order (newest first) and the title current; rebuild the tree only if the order changed
        const before = N.tree.pages.map((x) => x.id).join();
        N.tree.pages.sort((a, b) => String(b.updated).localeCompare(String(a.updated)) || b.id - a.id);
        const row = $(`#nbList .pg-item[data-p="${page.id}"] .pg-t`);
        if (N.tree.pages.map((x) => x.id).join() !== before) paintTree();
        else if (row) row.textContent = r.page.title || "(Untitled)";
      }
    }).catch((e) => { N.dirty = true; $("#edSaved").textContent = "Could not save"; fail(e); })
      .finally(() => {
        N.saving = null;
        if (N.saveAgain) { N.saveAgain = false; save(); }
      });
    return N.saving;
  }
  async function flush() {
    if (N.saving) await N.saving;
    if (N.dirty) await save();
  }

  // ---------------------------------------------------------------- toolbar commands
  function exec(cmd) {
    const ed = $("#ed");
    ed.focus();
    if (["h1", "h2", "h3", "p", "blockquote", "pre"].includes(cmd)) document.execCommand("formatBlock", false, cmd);
    else if (cmd === "check") makeChecklist();
    else if (cmd === "table") insertTable();
    else if (cmd === "link") return insertLink();
    else if (cmd.startsWith("callout-")) insertCallout(cmd.slice(8));
    else if (cmd === "jira") document.execCommand("insertText", false, mainProject() + "-");  // opens the issue list
    else if (cmd === "page") document.execCommand("insertText", false, "[[");                 // opens the page list
    else if (cmd === "date") document.execCommand("insertText", false, today());
    else if (cmd === "time") document.execCommand("insertText", false, nowTime());
    else document.execCommand(cmd, false, null);
    markDirty();
  }
  function makeChecklist() {
    const sel = window.getSelection();
    let ul = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest("ul, ol");
    if (!ul || !$("#ed").contains(ul)) {
      document.execCommand("insertUnorderedList", false, null);
      ul = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest("ul");
    }
    if (!ul) return;
    if (ul.classList.contains("check")) { ul.classList.remove("check"); $$("li", ul).forEach((li) => li.removeAttribute("data-checked")); return; }
    ul.classList.add("check");
    $$("li", ul).forEach((li) => { if (!li.dataset.checked) li.dataset.checked = "0"; });
  }
  // a coloured box; the current empty line becomes the box, otherwise the box goes below
  function insertCallout(kind) {
    const sel = window.getSelection();
    const text = sel.isCollapsed ? "" : esc(sel.toString());
    document.execCommand("insertHTML", false, `<div class="callout ${kind}" id="coNew">${text || "<br>"}</div><p><br></p>`);
    const box = $("#coNew");
    if (!box) return;
    box.removeAttribute("id");
    const r = document.createRange();
    r.selectNodeContents(box); r.collapse(false);
    sel.removeAllRanges(); sel.addRange(r);
  }
  // the editor's top-level block holding the caret
  function curBlock() {
    const n = window.getSelection().anchorNode, ed = $("#ed");
    let el = n && (n.nodeType === 1 ? n : n.parentElement);
    while (el && el.parentElement !== ed) el = el.parentElement;
    return el && ed.contains(el) ? el : null;
  }

  // folding: click the arrow left of a heading; hides everything up to the next heading of the same or higher level.
  // View only: the server's allow-list drops data-fold and the hiding class, so folds are never saved.
  function applyFolds() {
    const ed = $("#ed");
    $$(".fold-hide", ed).forEach((e) => e.classList.remove("fold-hide"));
    $$("h1[data-fold], h2[data-fold], h3[data-fold]", ed).forEach((h) => {
      const level = +h.tagName[1];
      for (let n = h.nextElementSibling; n; n = n.nextElementSibling) {
        if (/^H[1-3]$/.test(n.tagName) && +n.tagName[1] <= level) break;
        n.classList.add("fold-hide");
      }
    });
  }

  function insertTable() {
    const cell = "<td><br></td>";
    const row = `<tr>${cell.repeat(3)}</tr>`;
    document.execCommand("insertHTML", false, `<table><tbody>${row.repeat(3)}</tbody></table><p><br></p>`);
  }
  async function insertLink() {
    const sel = window.getSelection();
    const range = sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null;
    const v = await formModal({ title: "Insert link", fields: [{ name: "url", label: "Address", placeholder: "https://…" }], ok: "Insert" });
    if (!v || !/^https?:\/\//i.test(v.url.trim())) { if (v) toast("The address must start with http:// or https://", true); return; }
    $("#ed").focus();
    if (range) { sel.removeAllRanges(); sel.addRange(range); }
    if (range && !range.collapsed) document.execCommand("createLink", false, v.url.trim());
    else document.execCommand("insertHTML", false, `<a href="${esc(v.url.trim())}">${esc(v.url.trim())}</a>`);
    markDirty();
  }

  // ---------------------------------------------------------------- selection bubble and "/" menu (replace the fixed toolbar)
  const SLASH = [  // [command, label, search words, hint, icon, group]
    ["p", "Text", "normal paragraph", "Plain text", "¶", "Text"],
    ["h1", "Heading 1", "title big #", "Large section title", "H1", "Text"],
    ["h2", "Heading 2", "title ##", "Section title", "H2", "Text"],
    ["h3", "Heading 3", "title small ###", "Small title", "H3", "Text"],
    ["insertUnorderedList", "Bulleted list", "bullet ul -", "• item  (or - then space)", "•", "Lists"],
    ["insertOrderedList", "Numbered list", "number ordered ol", "1. item  (or 1. then space)", "1.", "Lists"],
    ["check", "Checklist", "todo task checkbox []", "☐ item  (or [] then space)", "☐", "Lists"],
    ["callout-info", "Info box", "callout note info", "Blue box for context", "i", "Boxes"],
    ["callout-warn", "Warning box", "callout warning risk", "Amber box for risks", "!", "Boxes"],
    ["callout-bad", "Error box", "callout error bug", "Red box for problems", "×", "Boxes"],
    ["callout-ok", "Success box", "callout success done", "Green box for results", "✓", "Boxes"],
    ["blockquote", "Quote", "quote >", "Indented quote", "❝", "Boxes"],
    ["pre", "Code / log block", "code log pre ```", "Monospace, keeps spacing", "{}", "Boxes"],
    ["jira", "Jira issue", "issue key demo app bug", "Pick an issue (or type DEMO-)", "◆", "Insert"],
    ["page", "Page link", "link page wiki [[", "Link another note page (or [[)", "↗", "Insert"],
    ["table", "Table", "grid", "3 × 3 table", "▦", "Insert"],
    ["insertHorizontalRule", "Divider", "line hr separator ---", "Horizontal line", "—", "Insert"],
    ["link", "Web link", "url address", "Insert a web link", "🔗", "Insert"],
    ["date", "Today's date", "date today now", "", "📅", "Insert"],
    ["time", "Current time", "time clock now", "", "🕒", "Insert"],
  ];
  const pad2 = (n) => String(n).padStart(2, "0");
  const today = () => { const d = new Date(); return `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear()}`; };
  const nowTime = () => { const d = new Date(); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
  // the project most issues belong to (the prefix "Jira issue" starts with)
  function mainProject() {
    const c = {};
    S.issues.forEach((i) => { if (i.project) c[i.project] = (c[i.project] || 0) + 1; });
    return Object.keys(c).sort((a, b) => c[b] - c[a])[0] || "DEMO";
  }

  // one pop-up for three things typed in the text: "/" blocks, "PROJ-" issues, "[[" pages
  function updateSlash() {
    const sel = window.getSelection();
    const n = sel.anchorNode;
    if (!sel.isCollapsed || !n || n.nodeType !== 3 || !$("#ed").contains(n) || n.parentElement.closest("pre, a")) return closeSlash();
    const before = n.nodeValue.slice(0, sel.anchorOffset);
    let m, kind, q, items;
    if ((m = before.match(/(?:^|\s)\/([a-z0-9]{0,15})$/i))) {
      kind = "block"; q = m[1].toLowerCase();
      items = SLASH.filter(([, label, kw]) => !q || (label + " " + kw).toLowerCase().includes(q));
    } else if ((m = before.match(/\[\[([^[\]\n]{0,60})$/))) {
      kind = "page"; q = m[1];
      const f = fold(q.trim()), here = N.page && N.page.id;
      items = N.tree.pages.filter((p) => p.id !== here && (!f || fold(p.title || "").includes(f)))
        .sort((a, b) => (fold(a.title || "").startsWith(f) ? 0 : 1) - (fold(b.title || "").startsWith(f) ? 0 : 1)).slice(0, 8)
        .map((p) => ({ page: p }));
      if (q.trim()) items.push({ create: q.trim() });
    } else if ((m = before.match(/(?:^|[^\w-])([A-Z][A-Z0-9]{1,14})-(\d{0,7})$/))) {
      if (!S.issues.some((i) => i.project === m[1])) return closeSlash();
      kind = "key"; q = m[1] + "-" + m[2];
      const exact = q.toUpperCase();
      items = S.issues.filter((i) => i.key.startsWith(exact))
        .sort((a, b) => (a.key === exact ? -1 : b.key === exact ? 1 : 0) || String(b.updated || "").localeCompare(String(a.updated || "")))
        .slice(0, 8).map((i) => ({ issue: i }));
    } else return closeSlash();
    if (!items.length) return closeSlash();
    const idx = N.slash && N.slash.kind === kind && N.slash.q === q ? Math.min(N.slash.idx, items.length - 1) : 0;
    const len = kind === "block" ? q.length + 1 : kind === "page" ? q.length + 2 : q.length;
    N.slash = { kind, node: n, start: sel.anchorOffset - len, end: sel.anchorOffset, items, q, idx };
    paintSlash();
  }
  function slashRow(it, i, s) {
    const on = i === s.idx ? "active" : "";
    if (s.kind === "block") {
      const [, label, , hint, ic] = it;
      return `<div class="sl-item ${on}" data-i="${i}"><span class="sl-ic">${esc(ic)}</span><span class="sl-tx"><b>${esc(label)}</b>${hint ? `<span>${esc(hint)}</span>` : ""}</span></div>`;
    }
    if (s.kind === "page") {
      if (it.create) return `<div class="sl-item ${on}" data-i="${i}"><span class="sl-ic">+</span><span class="sl-tx"><b>New page “${esc(it.create)}”</b><span>In ${esc(N.page ? secPath(N.page.section_id) : "")}</span></span></div>`;
      const p = it.page;
      return `<div class="sl-item ${on}" data-i="${i}"><span class="sl-ic">${p.icon ? esc(p.icon) : "↗"}</span><span class="sl-tx"><b>${esc(p.title || "(Untitled)")}</b><span>${esc(secPath(p.section_id))}</span></span></div>`;
    }
    const x = it.issue;
    return `<div class="sl-item ${on}" data-i="${i}"><span class="sl-ic sl-key">${esc(x.key.split("-")[0])}</span><span class="sl-tx"><b><span class="mono">${esc(x.key)}</span> ${esc(x.summary || "")}</b><span>${esc([x.type, x.status].filter(Boolean).join(" · "))}</span></span></div>`;
  }
  function paintSlash() {
    const s = N.slash, box = $("#slashMenu");
    const head = { block: "Insert block", page: "Link a page", key: "Jira issue" }[s.kind];
    let html = `<div class="sl-h">${head}</div>`, group = "";
    s.items.forEach((it, i) => {
      if (s.kind === "block" && !s.q && it[5] !== group) { group = it[5]; if (i) html += `<div class="sl-g">${esc(group)}</div>`; }
      html += slashRow(it, i, s);
    });
    box.innerHTML = html;
    box.classList.toggle("wide", s.kind !== "block");
    $$(".sl-item", box).forEach((el) => { el.onmousedown = (ev) => { ev.preventDefault(); applySlash(+el.dataset.i); }; });
    box.classList.remove("hidden");
    const act = $(".sl-item.active", box);
    if (act) act.scrollIntoView({ block: "nearest" });
    const range = document.createRange();
    range.setStart(s.node, Math.max(0, s.start)); range.setEnd(s.node, s.end);
    const r = range.getBoundingClientRect(), z = uiZoom(), h = box.offsetHeight * z, w = box.offsetWidth * z;
    place(box, Math.min(r.left, window.innerWidth - w - 10), r.bottom + 6 + h > window.innerHeight ? r.top - h - 6 : r.bottom + 6);
  }
  function closeSlash() { if (N.slash) { N.slash = null; $("#slashMenu").classList.add("hidden"); } }
  async function applySlash(i) {
    const s = N.slash, item = s.items[i];
    closeSlash();
    const range = document.createRange();
    range.setStart(s.node, Math.max(0, s.start)); range.setEnd(s.node, Math.min(s.end, s.node.nodeValue.length));
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    if (s.kind === "block") {
      document.execCommand("delete", false, null);  // removes the typed "/word" and keeps Ctrl+Z working
      exec(item[0]);
    } else if (s.kind === "key") {
      const k = item.issue.key;
      document.execCommand("insertHTML", false, `<a class="jk" href="#" data-key="${esc(k)}">${esc(k)}</a>&nbsp;`);
      markDirty();
    } else {
      let p = item.page;
      if (item.create) {  // a new page in the open page's section, then the link to it
        const keep = sel.getRangeAt(0).cloneRange();
        try {
          const r = await api("/api/notes/pages", { method: "POST", body: { section_id: N.page.section_id, title: item.create } });
          p = r.page;
          await loadTree(); paintTree();
        } catch (e) { return fail(e); }
        $("#ed").focus();
        sel.removeAllRanges(); sel.addRange(keep);
      }
      document.execCommand("insertHTML", false, `<a class="pl" href="#" data-page="${p.id}">${esc(p.title || "(Untitled)")}</a>&nbsp;`);
      markDirty();
    }
  }

  // Markdown-style shortcuts at the start of a line, run when space is typed: "# " heading, "- " list, "[] " checklist ...
  const MD = [[/^#$/, "h1"], [/^##$/, "h2"], [/^###$/, "h3"], [/^[-*]$/, "insertUnorderedList"], [/^1[.)]$/, "insertOrderedList"],
    [/^\[ ?\]$/, "check"], [/^>$/, "blockquote"], [/^```$/, "pre"], [/^---$/, "insertHorizontalRule"]];
  function markdownShortcut() {
    const sel = window.getSelection(), n = sel.anchorNode, ed = $("#ed");
    if (!sel.isCollapsed || !n || n.nodeType !== 3 || !ed.contains(n)) return false;
    if (n.parentElement.closest("pre, li, h1, h2, h3, td, th, blockquote, a, .callout")) return false;
    const blk = curBlock();
    const r = document.createRange();
    if (blk) r.setStart(blk, 0); else r.setStart(n, 0);
    r.setEnd(n, sel.anchorOffset);
    const typed = r.toString();
    const hit = MD.find(([re]) => re.test(typed));
    if (!hit) return false;
    sel.removeAllRanges(); sel.addRange(r);
    document.execCommand("delete", false, null);
    exec(hit[1]);
    return true;
  }

  let bubbleFrame = 0;
  function updateBubble() {
    cancelAnimationFrame(bubbleFrame);
    bubbleFrame = requestAnimationFrame(() => {
      const b = $("#fmtBubble"), ed = $("#ed"), sel = window.getSelection();
      if (S.view !== "notes" || !sel.rangeCount || sel.isCollapsed || !ed.contains(sel.anchorNode) || !ed.contains(sel.focusNode)) { b.classList.add("hidden"); return; }
      const r = sel.getRangeAt(0).getBoundingClientRect();
      if (!r.width && !r.height) { b.classList.add("hidden"); return; }
      b.classList.remove("hidden");
      const z = uiZoom(), w = b.offsetWidth * z, h = b.offsetHeight * z;
      place(b, Math.max(8, Math.min(r.left + r.width / 2 - w / 2, window.innerWidth - w - 8)), r.top - h - 8 < 8 ? r.bottom + 8 : r.top - h - 8);
    });
  }

  // ---------------------------------------------------------------- block handle (⋮⋮ left of a line) and copy button on code blocks
  const H = { blk: null, pre: null, drag: null, frame: 0 };
  function hideHandles() {
    ["#blkHandle", "#preCopy", "#blkDrop"].forEach((s) => { const e = $(s); if (e) e.classList.add("hidden"); });
    H.blk = null; H.pre = null;
  }
  // the editor's top-level block at a screen height (the mouse may be in the margin left of the text)
  function blockAtY(y) {
    for (const el of $("#ed").children) {
      const r = el.getBoundingClientRect();
      if (r.height && y >= r.top - 2 && y <= r.bottom + 2) return el;
    }
    return null;
  }
  function onEdMove(ev) {
    if (H.drag) return;
    cancelAnimationFrame(H.frame);
    const x = ev.clientX, y = ev.clientY, target = ev.target;
    H.frame = requestAnimationFrame(() => {
      const hd = $("#blkHandle"), cp = $("#preCopy");
      const blk = target === hd ? H.blk : blockAtY(y);
      const er = $("#ed").getBoundingClientRect();
      if (blk && x > er.left - 60 && x < er.right + 20) {
        const r = blk.getBoundingClientRect(), z = uiZoom();
        const lh = Math.min(r.height, parseFloat(getComputedStyle(blk).lineHeight) * z || 24);
        H.blk = blk;
        hd.classList.remove("hidden");
        place(hd, r.left - 26 * z, r.top + lh / 2 - 11 * z);
      } else if (target !== hd) { hd.classList.add("hidden"); H.blk = null; }
      const pre = target.closest && target.closest("#ed pre");
      if (pre || target === cp) {
        if (pre) H.pre = pre;
        const r = H.pre.getBoundingClientRect(), z = uiZoom();
        cp.classList.remove("hidden");
        place(cp, r.right - cp.offsetWidth * z - 6, r.top + 6);
      } else { cp.classList.add("hidden"); H.pre = null; }
    });
  }
  function caretInto(el, all) {
    const r = document.createRange();
    r.selectNodeContents(el);
    if (!all) r.collapse(true);
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(r);
  }
  // turn a whole block into another kind (lists are un-listed first, boxes unwrapped)
  function turnInto(blk, cmd) {
    const ed = $("#ed");
    ed.focus();
    if (blk.classList.contains("callout")) {
      if (cmd.startsWith("callout-")) { blk.className = "callout " + cmd.slice(8); markDirty(); return; }
      const d = document.createElement("div");
      d.innerHTML = blk.innerHTML || "<br>";
      blk.replaceWith(d); blk = d;
    }
    if (cmd.startsWith("callout-")) {
      const box = document.createElement("div");
      box.className = "callout " + cmd.slice(8);
      box.innerHTML = /^(P|DIV|H[1-3]|BLOCKQUOTE)$/.test(blk.tagName) ? (blk.innerHTML || "<br>") : blk.outerHTML;
      blk.replaceWith(box);
      markDirty();
      return;
    }
    const list = /^(UL|OL)$/.test(blk.tagName) ? blk : null;
    if (list) {
      if (cmd === "check") { caretInto(list.querySelector("li") || list); if (list.tagName === "OL") document.execCommand("insertUnorderedList", false, null); makeChecklist(); markDirty(); return; }
      const listCmd = list.tagName === "OL" ? "insertOrderedList" : "insertUnorderedList";
      if (cmd === listCmd && !list.classList.contains("check")) return;
      list.classList.remove("check");
      caretInto(list, true);
      document.execCommand(listCmd, false, null);  // back to plain lines
      if (cmd === "insertUnorderedList" || cmd === "insertOrderedList") document.execCommand(cmd, false, null);
      else document.execCommand("formatBlock", false, cmd);
      markDirty();
      return;
    }
    caretInto(blk, true);
    if (cmd === "check") makeChecklist();
    else if (cmd === "insertUnorderedList" || cmd === "insertOrderedList") document.execCommand(cmd, false, null);
    else document.execCommand("formatBlock", false, cmd);
    markDirty();
  }
  function blockMenu() {
    const blk = H.blk;
    if (!blk) return;
    const turn = [["p", "Text"], ["h1", "Heading 1"], ["h2", "Heading 2"], ["h3", "Heading 3"], ["insertUnorderedList", "Bulleted list"],
      ["insertOrderedList", "Numbered list"], ["check", "Checklist"], ["blockquote", "Quote"], ["pre", "Code / log block"],
      ["callout-info", "Info box"], ["callout-warn", "Warning box"], ["callout-bad", "Error box"], ["callout-ok", "Success box"]];
    const done = () => { markDirty(); hideHandles(); outlineSoon(); };
    showMenu($("#blkHandle"), [
      { hint: "Turn into" },
      ...turn.map(([c, l]) => ({ label: l, onClick: () => { turnInto(blk, c); hideHandles(); outlineSoon(); } })),
      "sep",
      { label: "Move up", onClick: () => { const p = blk.previousElementSibling; if (p) { p.before(blk); done(); } } },
      { label: "Move down", onClick: () => { const n = blk.nextElementSibling; if (n) { n.after(blk); done(); } } },
      { label: "Duplicate", icon: "file", onClick: () => { blk.after(blk.cloneNode(true)); done(); } },
      { label: "Delete block", icon: "trash", onClick: () => { blk.remove(); if (!$("#ed").children.length) $("#ed").innerHTML = ""; done(); } },
    ]);
  }
  function bindBlocks() {
    const box = $("#edBox"), hd = $("#blkHandle"), cp = $("#preCopy"), drop = $("#blkDrop"), ed = $("#ed");
    box.addEventListener("mousemove", onEdMove, { passive: true });
    box.addEventListener("mouseleave", (ev) => { if (ev.relatedTarget !== hd && ev.relatedTarget !== cp) hideHandles(); });
    hd.addEventListener("mouseleave", (ev) => { if (!box.contains(ev.relatedTarget)) hideHandles(); });
    hd.onclick = (ev) => { ev.stopPropagation(); blockMenu(); };
    cp.onmousedown = (ev) => ev.preventDefault();
    cp.onclick = async () => {
      if (!H.pre) return;
      const text = H.pre.innerText;
      try { await navigator.clipboard.writeText(text); }
      catch (e) {  // older WebView: copy through a hidden text area
        const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select();
        document.execCommand("copy"); t.remove();
      }
      toast("Copied");
    };
    hd.addEventListener("dragstart", (ev) => {
      if (!H.blk) { ev.preventDefault(); return; }
      H.drag = H.blk;
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", "");
      try { ev.dataTransfer.setDragImage(H.blk, 0, 10); } catch (e) { /* default image */ }
      H.drag.classList.add("blk-dragging");
    });
    const where = (ev) => {  // [block, before?] for the drop line
      const b = blockAtY(ev.clientY) || ed.lastElementChild;
      if (!b) return null;
      const r = b.getBoundingClientRect();
      return [b, ev.clientY < r.top + r.height / 2];
    };
    box.addEventListener("dragover", (ev) => {
      if (!H.drag) return;
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "move";
      const w = where(ev);
      if (!w) return;
      const r = w[0].getBoundingClientRect(), z = uiZoom();
      drop.classList.remove("hidden");
      drop.style.width = r.width / z + "px";
      place(drop, r.left, (w[1] ? r.top : r.bottom) - 1);
    });
    box.addEventListener("drop", (ev) => {
      if (!H.drag) return;
      ev.preventDefault();
      const w = where(ev), b = H.drag;
      if (w && w[0] !== b) { if (w[1]) w[0].before(b); else w[0].after(b); markDirty(); outlineSoon(); }
    });
    hd.addEventListener("dragend", () => {
      if (H.drag) H.drag.classList.remove("blk-dragging");
      H.drag = null;
      hideHandles();
    });
  }

  // ---------------------------------------------------------------- paste: clean HTML, compress images
  const OK_TAGS = new Set(["P", "BR", "DIV", "B", "STRONG", "I", "EM", "U", "S", "STRIKE", "H1", "H2", "H3", "UL", "OL", "LI",
    "BLOCKQUOTE", "PRE", "CODE", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "A", "HR", "SPAN"]);
  const DROP = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "HEAD", "TITLE", "SVG", "MATH", "TEMPLATE", "NOSCRIPT", "META", "LINK", "IMG", "VIDEO", "AUDIO", "BUTTON", "FORM", "INPUT", "SELECT", "TEXTAREA"]);
  function cleanHtml(html) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const walk = (node) => {
      let out = "";
      node.childNodes.forEach((c) => {
        if (c.nodeType === 3) { out += esc(c.nodeValue); return; }
        if (c.nodeType !== 1 || DROP.has(c.tagName)) return;
        const inner = walk(c);
        if (!OK_TAGS.has(c.tagName)) { out += inner; return; }
        const tag = { STRONG: "b", EM: "i", STRIKE: "s", SPAN: "" }[c.tagName];
        if (tag === "") { out += inner; return; }
        const t = (tag || c.tagName).toLowerCase();
        let attrs = "";
        if (t === "a" && /^https?:\/\//i.test(c.getAttribute("href") || "")) attrs = ` href="${esc(c.getAttribute("href"))}"`;
        if ((t === "td" || t === "th") && /^\d+$/.test(c.getAttribute("colspan") || "")) attrs += ` colspan="${c.getAttribute("colspan")}"`;
        out += t === "br" || t === "hr" ? `<${t}>` : `<${t}${attrs}>${inner}</${t}>`;
      });
      return out;
    };
    return walk(doc.body);
  }

  async function compressImage(blob) {
    const bmp = await createImageBitmap(blob);
    const scale = Math.min(1, 1920 / bmp.width);
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bmp.width * scale);
    canvas.height = Math.round(bmp.height * scale);
    canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
    bmp.close && bmp.close();
    const webp = await new Promise((r) => canvas.toBlob(r, "image/webp", 0.82));
    if (webp && webp.type === "image/webp") return webp;
    return new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.85));
  }
  async function uploadImage(blob) {
    const small = await compressImage(blob);
    const res = await fetch("/api/notes/images", { method: "POST", body: small,
      headers: { "X-PF": "1", "X-PF-Key": API_KEY, "Content-Type": small.type } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "Could not upload the image");
    return data.image;
  }
  async function onPaste(ev) {
    const cd = ev.clipboardData;
    if (!cd) return;
    const files = [...cd.items].filter((it) => it.kind === "file" && /^image\//.test(it.type)).map((it) => it.getAsFile());
    if (files.length) {
      ev.preventDefault();
      for (const f of files) {
        try {
          $("#edSaved").textContent = "Adding image…";
          const img = await uploadImage(f);
          document.execCommand("insertHTML", false, `<img src="${img.url}?k=${encodeURIComponent(API_KEY)}" loading="lazy" alt="">`);
          markDirty();
        } catch (e) { fail(e); }
      }
      return;
    }
    const html = cd.getData("text/html");
    if (html) {
      ev.preventDefault();
      document.execCommand("insertHTML", false, cleanHtml(html));
      markDirty();
    }
    // plain text: the browser inserts it as text by itself
  }

  // ---------------------------------------------------------------- quick open (Ctrl+K)
  async function quickOpen() {
    await flush();
    const m = $("#modal");
    const secName = (sid) => { const s = N.tree.sections.find((x) => x.id === sid) || {}; const nb = N.tree.notebooks.find((n) => n.id === s.notebook_id) || {}; return `${nb.name || ""} › ${s.name || ""}`; };
    m.innerHTML = `<h3>Go to page</h3><div class="input-icon">${icon("search")}<input id="qoIn" placeholder="Page title…" autocomplete="off"></div><div class="qo-list" id="qoList"></div>`;
    $("#modalBack").classList.remove("hidden");
    let idx = 0, shown = [];
    const paint = () => {
      const q = fold($("#qoIn").value);
      shown = N.tree.pages.filter((p) => !q || fold(p.title || "").includes(q)).slice(0, 20);
      idx = Math.min(idx, Math.max(0, shown.length - 1));
      $("#qoList").innerHTML = shown.map((p, n) => `<div class="qo-item ${n === idx ? "active" : ""}" data-n="${n}"><b>${esc(p.title || "(Untitled)")}</b><span class="muted small">${esc(secName(p.section_id))}</span></div>`).join("")
        || `<div class="muted small pad">No matching page.</div>`;
      $$(".qo-item", $("#qoList")).forEach((el) => el.onclick = () => pick(+el.dataset.n));
    };
    const close = () => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); };
    const pick = (n) => { const p = shown[n]; close(); if (p) { clearSearch(); openPage(p.id); } };
    const onKey = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); close(); }
      else if (ev.key === "ArrowDown") { ev.preventDefault(); idx = Math.min(idx + 1, shown.length - 1); paint(); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); idx = Math.max(idx - 1, 0); paint(); }
      else if (ev.key === "Enter") { ev.preventDefault(); pick(idx); }
    };
    document.addEventListener("keydown", onKey, true);
    $("#qoIn").oninput = () => { idx = 0; paint(); };
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") close(); };
    paint();
    setTimeout(() => $("#qoIn").focus(), 20);
  }
  // same folding as the server: case and Turkish letters do not matter when searching
  function fold(s) {
    return String(s || "").replace(/[İIı]/g, "i").replace(/[Şş]/g, "s").replace(/[Ğğ]/g, "g").replace(/[Üü]/g, "u")
      .replace(/[Öö]/g, "o").replace(/[Çç]/g, "c").toLowerCase();
  }

  // ---------------------------------------------------------------- events
  function bindLayout() {
    $("#nbAdd").onclick = newNotebook;
    $("#nSearch").oninput = () => { N.query = $("#nSearch").value; runSearch(); };
    const ed = $("#ed");
    $("#edTitle").oninput = markDirty;
    $("#edTitle").onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); ed.focus(); } };
    ed.addEventListener("input", markDirty);
    ed.addEventListener("paste", onPaste);
    ed.addEventListener("blur", () => { linkKeys(ed); });
    ed.addEventListener("keydown", (ev) => {
      if (H.blk || H.pre) hideHandles();  // typing hides the block handle
      if (ev.key === " " && !N.slash && !ev.ctrlKey && !ev.altKey && markdownShortcut()) { ev.preventDefault(); outlineSoon(); return; }
      if (N.slash) {  // "/" menu open: arrows choose, Enter/Tab insert, Esc closes
        const n = N.slash.items.length;
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); N.slash.idx = (N.slash.idx + (ev.key === "ArrowDown" ? 1 : n - 1)) % n; paintSlash(); return; }
        if (ev.key === "Enter" || ev.key === "Tab") { ev.preventDefault(); applySlash(N.slash.idx); return; }
        if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); closeSlash(); return; }
      }
      if (ev.key === "Tab") {  // indent lists, otherwise a few spaces
        ev.preventDefault();
        const inList = window.getSelection().anchorNode && (window.getSelection().anchorNode.parentElement || {}).closest && window.getSelection().anchorNode.parentElement.closest("li");
        if (inList) document.execCommand(ev.shiftKey ? "outdent" : "indent", false, null);
        else if (!ev.shiftKey) document.execCommand("insertText", false, "    ");
        markDirty();
      }
      if (ev.key === "Enter" && !ev.shiftKey) {  // Enter on an empty line of a box leaves the box
        const b = curBlock();
        if (b && b.classList.contains("callout") && !b.textContent.trim() && !b.querySelector("img")) {
          ev.preventDefault();
          const p = document.createElement("p");
          p.innerHTML = "<br>";
          b.replaceWith(p);
          const r = document.createRange(); r.setStart(p, 0); r.collapse(true);
          window.getSelection().removeAllRanges(); window.getSelection().addRange(r);
          markDirty();
          return;
        }
      }
      if (ev.key === "Enter") {  // a new checklist item starts unticked
        setTimeout(() => {
          const n = window.getSelection().anchorNode;
          const li = n && (n.nodeType === 1 ? n : n.parentElement).closest("ul.check > li");
          if (li && !li.textContent.trim()) li.dataset.checked = "0";
        }, 0);
      }
    });
    ed.addEventListener("click", (ev) => {
      const h = ev.target.closest && ev.target.closest("h1, h2, h3");
      if (h && ev.target === h && ev.offsetX < 0) {  // the fold arrow drawn left of the heading
        if (h.dataset.fold) delete h.dataset.fold; else h.dataset.fold = "1";
        applyFolds();
        return;
      }
      const li = ev.target.closest && ev.target.closest("ul.check > li");
      if (li && ev.offsetX < 22 && ev.target === li) {  // the box drawn before the item
        li.dataset.checked = li.dataset.checked === "1" ? "0" : "1";
        markDirty();
        return;
      }
      const a = ev.target.closest && ev.target.closest("a");
      if (a && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        if (a.classList.contains("jk")) openKey(a.dataset.key);
        else if (a.classList.contains("pl")) { if (N.tree.pages.some((p) => p.id === +a.dataset.page)) openPage(+a.dataset.page); else toast("This page was deleted", true); }
        else if (/^https?:/i.test(a.getAttribute("href") || "")) openExternal(a.getAttribute("href"));
      }
    });
    $$("#fmtBubble button").forEach((b) => {
      b.onmousedown = (ev) => ev.preventDefault();  // keep the text selection
      b.onclick = async () => { await exec(b.dataset.cmd); updateBubble(); };
    });
    ed.addEventListener("input", updateSlash);
    ed.addEventListener("input", outlineSoon);
    ed.addEventListener("blur", () => { closeSlash(); updateBubble(); });
    ed.addEventListener("mousedown", closeSlash);
    document.addEventListener("selectionchange", () => { if (S.view === "notes") updateBubble(); });
    let outlineFrame = 0;
    $("#edBox").addEventListener("scroll", () => {
      closeSlash(); updateBubble(); hideHandles();
      cancelAnimationFrame(outlineFrame); outlineFrame = requestAnimationFrame(markOutline);
    }, { passive: true });
    bindBlocks();
    $("#edHome").onclick = async () => {
      await flush();
      try { localStorage.removeItem("pf." + LAST); } catch (e) { /* ignore */ }
      closePage();
    };
    $("#edOutlineBtn").onclick = () => { store.set("notes.outline", !store.get("notes.outline", true)); paintOutline(); };
    $("#nbFind").onclick = () => window.pfSearch();
    $("#treeHide").onclick = toggleTree;
    $("#treeShow").onclick = toggleTree;
    $("#edFocus").onclick = () => toggleFocus();
    $("#edPop").onclick = () => { if (N.page) popOut(N.page.id); };
    $("#edTasks").onclick = toTasks;
    $("#edTop").onclick = () => { if (N.page) toggleTop(); };
    $("#edPin").onclick = () => { if (N.page) { const p = N.tree.pages.find((x) => x.id === N.page.id) || {}; setLook(N.page.id, { pinned: !p.pinned }); } };
    $("#edIcon").onclick = (ev) => { if (N.page) iconPicker(ev.currentTarget, N.page.id); };
    $("#pgAdd").onclick = (ev) => newPageMenu(ev.currentTarget);
    bindDrag();
    $$("#edWidth button").forEach((b) => b.onclick = () => setWidth(b.dataset.w));
    document.addEventListener("keydown", (ev) => {
      if (S.view !== "notes") return;
      if (ev.key === "Escape" && N.focus && $("#modalBack").classList.contains("hidden")) { toggleFocus(false); return; }
      if (ev.ctrlKey && !ev.altKey && (ev.key === "\\" || ev.code === "Backslash")) { ev.preventDefault(); toggleTree(); }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") { ev.preventDefault(); if (N.page) { N.dirty = true; save(); } }
    });

  }

  // ---------------------------------------------------------------- note windows
  // open checklist lines of the page -> tasks (lines sent before are left out; the server keeps that list)
  async function toTasks() {
    if (!N.page) return;
    await flush();
    const pid = N.page.id;
    const items = $$("#ed ul.check li").filter((li) => li.dataset.checked !== "1")
      .map((li) => li.textContent.replace(/\s+/g, " ").trim().slice(0, 300)).filter(Boolean);
    let sent;
    try { sent = new Set((await api(`/api/notes/pages/${pid}/tasks`)).sent); } catch (e) { return fail(e); }
    const fresh = [...new Set(items)].filter((t) => !sent.has(t));
    if (!fresh.length) {
      toast(items.length ? "These checklist items are already in Tasks." : "No open checklist item on this page. Type / › Checklist to add one.", !items.length);
      return;
    }
    const v = await formModal({
      title: "Send to Tasks",
      text: `${fresh.length} open checklist item${fresh.length === 1 ? "" : "s"}${sent.size ? ` (${sent.size} sent before)` : ""}. Each becomes a task linked to this page; a Jira key in the line links the task to that issue.`,
      fields: fresh.map((t, n) => ({ name: "i" + n, label: t, type: "checkbox", value: true })), ok: "Send", wide: true,
    });
    if (!v) return;
    const pick = fresh.filter((t, n) => v["i" + n]);
    if (!pick.length) return;
    try {
      const r = await api(`/api/notes/pages/${pid}/tasks`, { method: "POST", body: { items: pick } });
      if (typeof S !== "undefined") S.tasksOpen = r.open_count;
      if (window.Tasks) window.Tasks.invalidate();
      if (typeof renderNav === "function" && !N.win) renderNav();
      toast(`${r.created} task${r.created === 1 ? "" : "s"} added to Tasks`);
    } catch (e) { fail(e); }
  }

  async function popOut(pid) {
    await flush();
    try {
      const r = await api("/api/notes/popout", { method: "POST", body: { page_id: pid } });
      if (r.mode === "browser") {  // Edge app window / browser: a pop-up window at the right edge
        const w = 560, h = 780, left = Math.max(0, screen.availWidth - w - 40);
        window.open(r.url, "pf-note-" + pid, `popup,width=${w},height=${h},left=${left},top=70`);
      }
    } catch (e) { fail(e); }
  }
  async function toggleTop() {
    try {
      const r = await api(`/api/notes/popout/${N.page.id}/top`, { method: "POST", body: { on: !N.winTop } });
      if (!r.ok) return toast("Keeping on top works in the desktop window only", true);
      N.winTop = r.on;
      $("#edTop").classList.toggle("on", N.winTop);
    } catch (e) { fail(e); }
  }
  // the same page saved in another window: reload it here unless this window has unsaved typing
  async function reloadCurrent() {
    const box = $("#edBox"), top = box.scrollTop, pid = N.page.id;
    try {
      const { page } = await api(`/api/notes/pages/${pid}`);
      if (!N.page || N.page.id !== pid || N.dirty || N.saving) return;
      showPage(page);
      box.scrollTop = top;
      if (N.win) loadKeyIssues(page.keys || []);
    } catch (e) { /* deleted elsewhere: keep what is shown */ }
  }
  let warnedConflict = 0;
  if (bc) bc.onmessage = (ev) => {
    const m = ev.data || {};
    if (m.from === WID || !N.mounted) return;
    const tp = N.tree.pages.find((x) => x.id === m.pid);
    if (m.type === "saved") {
      if (tp) {
        tp.title = m.title; tp.updated = m.updated;
        const row = $(`#nbList .pg-item[data-p="${m.pid}"] .pg-t`);
        if (row) row.textContent = m.title || "(Untitled)";
      }
      if (N.page && N.page.id === m.pid && m.updated !== N.page.updated) {
        if (!N.dirty && !N.saving) reloadCurrent();
        else if (Date.now() - warnedConflict > 30000) {
          warnedConflict = Date.now();
          toast("This page was also changed in another window. Your next save keeps your version.", true);
        }
      }
    } else if (m.type === "look" && tp) {
      if ("icon" in m.patch) tp.icon = m.patch.icon;
      if ("pinned" in m.patch) tp.pinned = m.patch.pinned ? 1 : 0;
      if (N.page && N.page.id === m.pid) paintLook();
      if (!N.win) paintTree();
    }
  };
  // a note window loads only the issues its page mentions (status chips, key links)
  async function loadKeyIssues(keys) {
    if (!keys.length) return;
    try {
      const r = await api("/api/issues?keys=" + encodeURIComponent(keys.join(",")));
      const have = new Set(S.issues.map((i) => i.key));
      S.issues = S.issues.concat(r.issues.filter((i) => !have.has(i.key)));  // a new array: visibleIssues() is memoized on it
      if (N.page) { paintKeys(N.page.keys || []); linkKeys($("#ed")); }
    } catch (e) { /* chips stay plain */ }
  }
  async function showWindow(pid) {
    N.win = true;
    mount();
    await loadTree();
    const { page } = await api(`/api/notes/pages/${pid}`);
    showPage(page);
    paintTree();
    await loadKeyIssues(page.keys || []);
  }
  // closing a window right after typing: send the last change even while the page unloads
  window.addEventListener("pagehide", () => {
    if (!N.page || !N.dirty) return;
    N.dirty = false;
    try {
      fetch(`/api/notes/pages/${N.page.id}`, { method: "PUT", keepalive: true,
        headers: { "Content-Type": "application/json", "X-PF": "1", "X-PF-Key": API_KEY },
        body: JSON.stringify({ title: $("#edTitle").value, html: $("#ed").innerHTML }) });
    } catch (e) { /* nothing more can be done while closing */ }
  });

  // ---------------------------------------------------------------- public
  async function show() {
    if (!N.mounted) {
      mount();
      await loadTree();
      paintTree();
      let last = null;
      try { last = +localStorage.getItem("pf." + LAST); } catch (e) { /* ignore */ }
      if (last && N.tree.pages.some((p) => p.id === last) && !N.page) openPage(last);
      else paintHome();
      return;
    }
    // called again after unrelated refreshes (e.g. a sync): keep the editor, refresh statuses only
    if (N.page) paintKeys(N.page.keys || []);
  }

  // the AI agent bridge (another process) wrote notes: re-read the tree, and the open page if it changed
  // (never over unsaved typing; the next save keeps this window's version, as with two windows)
  async function external() {
    if (!N.mounted) return;
    await loadTree();
    paintTree();
    if (!N.page) paintHome();
    const tp = N.page && N.tree.pages.find((p) => p.id === N.page.id);
    if (!tp || tp.updated === N.page.updated) return;
    if (!N.dirty && !N.saving) await reloadCurrent();
    else toast("The AI agent changed this page while you were typing. Your next save keeps your version.", true);
  }

  window.Notes = { show, openPage, newPage, quickOpen, flush, showWindow, popOut, external };
})();
