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
        <section class="ed-col" id="edCol">
          <div class="ed-strip" id="edStrip"></div>
          <div class="ed-bar">
            <button class="icon-btn" id="treeShow" title="Show pages (Ctrl+\\)">${icon("sidebar")}</button>
            <span id="edPath" class="muted small ed-path"></span><span class="grow"></span>
            <span id="edSaved" class="muted small"></span>
            <button class="icon-btn" id="edPin" title="Pin to the top of the tree">${icon("pin")}</button>
            <button class="icon-btn" id="edTop" title="Keep this window on top">${icon("monitor")}</button>
            <button class="icon-btn" id="edPop" title="Open in a new window (stays open next to the other screens)">${icon("external")}</button>
            <div class="wseg" id="edWidth" title="Page width">${WIDTHS.map(([k, l]) => `<button data-w="${k}">${l}</button>`).join("")}</div>
            <button class="icon-btn" id="edFocus" title="Focus mode (Esc leaves)">${icon("focus")}</button>
          </div>
          <div class="ed-empty" id="edEmpty">Select a page or start with <b>+</b> (new page).</div>
          <div class="ed hidden" id="edBox">
            <div class="ed-page" id="edPage">
              <div class="ed-titlerow"><button class="pg-icon" id="edIcon" title="Page icon"></button><input id="edTitle" class="ed-title" placeholder="Untitled" autocomplete="off"></div>
              <div id="edKeys" class="ed-keys hidden"></div>
              <div id="ed" class="ed-body" contenteditable="true" spellcheck="false" data-ph="Write here. Type / for headings, lists, checklists and tables."></div>
            </div>
          </div>
        </section>
      </div>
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
              ${open ? `<div class="pg-group">${pages.length ? pages.map(pageRow).join("") : `<div class="pg-none">No pages yet</div>`}</div>` : ""}`;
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
      $("#edTitle").focus();
    } catch (e) { fail(e); }
  }

  async function openPage(pid) {
    const seq = ++N.openSeq;
    await flush();
    try {
      const { page } = await api(`/api/notes/pages/${pid}`);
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
    $("#edBox").scrollTop = 0;
    N.recent = [page.id, ...N.recent.filter((x) => x !== page.id)].slice(0, 8);
    store.set("notes.recent", N.recent);
  }
  function closePage() {
    N.page = null;
    $("#edBox").classList.add("hidden");
    $("#edEmpty").classList.remove("hidden");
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
  const SLASH = [  // [command, label, search words, hint]
    ["h1", "Heading 1", "title big", "Large section title"],
    ["h2", "Heading 2", "title", "Section title"],
    ["h3", "Heading 3", "title small", "Small title"],
    ["p", "Text", "normal paragraph", "Plain text"],
    ["insertUnorderedList", "Bulleted list", "bullet ul", "• item"],
    ["insertOrderedList", "Numbered list", "number ordered ol", "1. item"],
    ["check", "Checklist", "todo task checkbox", "☐ item"],
    ["blockquote", "Quote", "quote", "Indented quote"],
    ["pre", "Code / log block", "code log pre", "Monospace, keeps spacing"],
    ["table", "Table", "grid", "3 × 3 table"],
    ["insertHorizontalRule", "Divider", "line hr separator", "Horizontal line"],
    ["link", "Link", "url address", "Insert a web link"],
    ["callout-info", "Info box", "callout note info", "Blue box for context"],
    ["callout-warn", "Warning box", "callout warning risk", "Amber box for risks"],
    ["callout-bad", "Error box", "callout error bug", "Red box for problems"],
    ["callout-ok", "Success box", "callout success done", "Green box for results"],
  ];

  function updateSlash() {
    const sel = window.getSelection();
    const n = sel.anchorNode;
    if (!sel.isCollapsed || !n || n.nodeType !== 3 || !$("#ed").contains(n) || n.parentElement.closest("pre")) return closeSlash();
    const m = n.nodeValue.slice(0, sel.anchorOffset).match(/(?:^|\s)\/([a-z0-9]{0,15})$/i);
    if (!m) return closeSlash();
    const q = m[1].toLowerCase();
    const items = SLASH.filter(([, label, kw]) => !q || (label + " " + kw).toLowerCase().includes(q));
    if (!items.length) return closeSlash();
    const idx = N.slash && N.slash.q === q ? N.slash.idx : 0;
    N.slash = { node: n, start: sel.anchorOffset - m[1].length - 1, end: sel.anchorOffset, items, q, idx };
    paintSlash();
  }
  function paintSlash() {
    const s = N.slash, box = $("#slashMenu");
    box.innerHTML = `<div class="sl-h">Insert block</div>` + s.items.map(([, label, , hint], i) =>
      `<div class="sl-item ${i === s.idx ? "active" : ""}" data-i="${i}"><b>${esc(label)}</b><span>${esc(hint)}</span></div>`).join("");
    $$(".sl-item", box).forEach((el) => { el.onmousedown = (ev) => { ev.preventDefault(); applySlash(+el.dataset.i); }; });
    box.classList.remove("hidden");
    const range = document.createRange();
    range.setStart(s.node, s.start); range.setEnd(s.node, s.end);
    const r = range.getBoundingClientRect(), z = uiZoom(), h = box.offsetHeight * z;
    place(box, Math.min(r.left, window.innerWidth - 270 * z), r.bottom + 6 + h > window.innerHeight ? r.top - h - 6 : r.bottom + 6);
  }
  function closeSlash() { if (N.slash) { N.slash = null; $("#slashMenu").classList.add("hidden"); } }
  function applySlash(i) {
    const s = N.slash, item = s.items[i];
    closeSlash();
    const range = document.createRange();
    range.setStart(s.node, s.start); range.setEnd(s.node, Math.min(s.end, s.node.nodeValue.length));
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    document.execCommand("delete", false, null);  // removes the typed "/word" and keeps Ctrl+Z working
    exec(item[0]);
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
        else if (/^https?:/i.test(a.getAttribute("href") || "")) openExternal(a.getAttribute("href"));
      }
    });
    $$("#fmtBubble button").forEach((b) => {
      b.onmousedown = (ev) => ev.preventDefault();  // keep the text selection
      b.onclick = async () => { await exec(b.dataset.cmd); updateBubble(); };
    });
    ed.addEventListener("input", updateSlash);
    ed.addEventListener("blur", () => { closeSlash(); updateBubble(); });
    ed.addEventListener("mousedown", closeSlash);
    document.addEventListener("selectionchange", () => { if (S.view === "notes") updateBubble(); });
    $("#edBox").addEventListener("scroll", () => { closeSlash(); updateBubble(); }, { passive: true });
    $("#nbFind").onclick = () => window.pfSearch();
    $("#treeHide").onclick = toggleTree;
    $("#treeShow").onclick = toggleTree;
    $("#edFocus").onclick = () => toggleFocus();
    $("#edPop").onclick = () => { if (N.page) popOut(N.page.id); };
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
      r.issues.forEach((i) => { if (!have.has(i.key)) S.issues.push(i); });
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
      return;
    }
    // called again after unrelated refreshes (e.g. a sync): keep the editor, refresh statuses only
    if (N.page) paintKeys(N.page.keys || []);
  }

  window.Notes = { show, openPage, newPage, quickOpen, flush, showWindow, popOut };
})();
