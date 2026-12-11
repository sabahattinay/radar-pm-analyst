/* Radar Follow-ups screen (loaded on the first visit): what the analyst is waiting on from others.
   Not a board: a list of collapsible groups (your own groups such as "APP v2", or by person / issue). An item is
   open (not asked yet), waiting (asked), done or dropped; ticking it off finishes it. Each item may link to several
   Jira issues. Nothing goes to Jira. The group of an item is stored in its "source" field. */
"use strict";
(function () {
  const view = $("#view-followups");
  const KIND = { feedback: "Feedback", bug: "Bug", question: "Question", decision: "Decision" };
  const FILTERS = [["active", "Open", (c) => c.active], ["done", "Done", () => ""]];
  const GROUPS = [["source", "Group"], ["person", "Person"], ["issue", "Issue"]];
  const PRIO = { high: "High", medium: "Medium", low: "Low" };
  const LATE_DAYS = 5;  // waiting this long without an answer -> shown as late
  const F = {
    rows: [], people: [], systems: [], groups: [], counts: { open: 0, waiting: 0, active: 0 },
    filter: store.get("fu.filter", "active"), group: store.get("fu.group", "source"), q: "",
    opened: new Set(store.get("fu.opened", [])),  // "<group by>:<group id>" of the groups shown open
    extra: [],          // new, still empty groups (this session only; they exist once an item is added)
    openId: null, editDetail: null, seq: 0, loaded: false,
  };
  if (!FILTERS.some((f) => f[0] === F.filter)) F.filter = "active";
  if (!GROUPS.some((g) => g[0] === F.group)) F.group = "source";

  const daysSince = (t) => t ? Math.floor((Date.now() - new Date(String(t).replace(" ", "T")).getTime()) / 86400000) : null;
  const ago = (d) => d <= 0 ? "today" : d === 1 ? "yesterday" : d + " days ago";
  const initials = (n) => String(n || "?").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?";
  const hue = (n) => { let h = 0; for (const c of String(n)) h = (h * 31 + c.charCodeAt(0)) % 360; return h; };
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

  function setCounts(c) { if (c) { F.counts = c; S.followups = c; renderNav(); } }

  async function load() {
    const seq = ++F.seq;
    const r = await api(`/api/followups?status=${encodeURIComponent(F.filter)}`);
    if (seq !== F.seq) return;
    F.rows = r.followups; F.people = r.people; F.systems = r.systems || []; F.groups = r.groups || []; F.loaded = true;
    setCounts(r.counts);
    paint();
  }

  // ---------------------------------------------------------------- groups
  const gidOf = (f) => F.group === "person" ? (f.person || "") : F.group === "source" ? (f.source || "") : (f.keys.length ? f.keys[0] : "");
  const gKey = (gid) => F.group + ":" + gid;
  const isOpenGroup = (gid) => !!F.q || F.opened.has(gKey(gid));
  function setOpen(gid, on) {
    if (on) F.opened.add(gKey(gid)); else F.opened.delete(gKey(gid));
    store.set("fu.opened", [...F.opened]);
  }

  function groupsOf(rows) {
    const map = new Map();
    if (F.group === "source" && F.filter === "active" && !F.q) F.extra.forEach((n) => map.set(n, []));
    rows.forEach((f) => { const g = gidOf(f); if (!map.has(g)) map.set(g, []); map.get(g).push(f); });
    const out = [...map.entries()].map(([id, list]) => ({ id, rows: list, fresh: !list.length }));
    // new empty groups first, then the most waiting; "no group / no one / no issue" last
    out.sort((a, b) => b.fresh - a.fresh || (a.id === "") - (b.id === "")
      || b.rows.filter((f) => f.status === "waiting").length - a.rows.filter((f) => f.status === "waiting").length
      || b.rows.length - a.rows.length);
    return out;
  }
  const onlyPerson = (g) => { const p = [...new Set(g.rows.map((f) => f.person || ""))]; return p.length === 1 && p[0] ? p[0] : ""; };

  // ---------------------------------------------------------------- painting
  function stateCell(f) {
    if (f.status === "done") return `<span class="fu-st ok">${icon("check")}Done ${esc(fmtDate(f.done_at))}</span>`;
    if (f.status === "dropped") return `<span class="fu-st muted">Dropped ${esc(fmtDate(f.done_at))}</span>`;
    if (f.status === "open") return "";
    const d = daysSince(f.nudged_at || f.sent_at);
    const late = d >= LATE_DAYS;
    return `<span class="fu-st ${late ? "late" : "wait"}" title="Asked ${esc(fmtDateTime(f.sent_at))}${f.nudged_at ? " · asked again " + esc(fmtDateTime(f.nudged_at)) : ""}">${icon("clock")}${f.nudged_at ? "Asked again " : "Asked "}${ago(d)}</span>`;
  }
  function keyChip(i) {
    const cat = i.status_cat || "none";
    return `<a href="#" class="fu-key c-${esc(cat)}" data-open="${esc(i.key)}" title="${esc((i.summary || "Not stored in Radar") + (i.status ? " · " + i.status : ""))}">${esc(i.key)}${i.status ? `<span class="fu-kst">${esc(i.status)}</span>` : ""}</a>`;
  }

  function row(f, ctx) {
    const done = f.status === "done" || f.status === "dropped";
    const keys = (f.issues || []).filter((i) => !(ctx.group === "issue" && i.key === ctx.gkey));
    const isOpen = F.openId === f.id;
    const action = done ? `<button class="btn small-btn ghost" data-a="reopen">Reopen</button>`
      : f.status === "open" ? `<button class="btn small-btn" data-a="asked" title="You asked: from now on it waits for an answer">${icon("check")}Mark asked</button>`
      : `<button class="btn small-btn ghost" data-a="nudge" title="You asked again today">${icon("refresh")}Asked again</button>`;
    const meta = [
      f.kind === "bug" ? `<span class="fu-kind k-bug">Bug</span>` : "",
      f.system ? `<span class="fu-sys">${esc(f.system)}</span>` : "",
      !ctx.hidePerson && f.person ? `<span class="fu-person-s">${esc(f.person)}</span>` : "",
      keys.map(keyChip).join(""),
      f.due_date ? `<span class="fu-due ${!done && f.due_date < todayIso() ? "late" : ""}">${icon("calendar")}${esc(fmtDate(f.due_date))}</span>` : "",
      !isOpen && f.decision ? `<span class="fu-hasdec" title="${esc(f.decision.slice(0, 600))}">${icon("note")}Decision</span>` : "",
    ].join("");
    return `<div class="fu-row ${esc(f.status)} ${isOpen ? "expanded" : ""}" data-id="${f.id}">
      <div class="fu-line">
        <button class="fu-check" data-a="${done ? "reopen" : "done"}" title="${done ? "Reopen" : "Done"}">${icon("check")}</button>
        <div class="fu-main">
          <div class="fu-title">${f.priority === "high" ? `<span class="fu-pri p-high" title="High priority"></span>` : ""}${esc(f.title)}</div>
          ${meta.trim() ? `<div class="fu-meta">${meta}</div>` : ""}
        </div>
        <div class="fu-side">${stateCell(f)}<div class="fu-acts">${action}</div></div>
      </div>
      ${isOpen ? editor(f) : ""}
    </div>`;
  }

  // "Label: value" lines (as in a bug report) are shown as a small two-column sheet; other lines as text
  function renderDetail(text) {
    const parts = [];
    let cur = null;
    String(text || "").replace(/\r/g, "").split("\n").forEach((line) => {
      const m = line.match(/^([A-ZÇĞİÖŞÜ][^:\n]{1,38}):\s+(.*)$/);
      if (m && !/\d$/.test(m[1]) && !/^https?$/i.test(m[1])) { cur = { label: m[1], val: [m[2]] }; parts.push(cur); }
      else if (cur) cur.val.push(line);
      else { cur = { label: "", val: [line] }; parts.push(cur); }
    });
    return parts.map((p) => {
      const v = p.val.join("\n").trim();
      if (!v && !p.label) return "";
      return p.label ? `<div class="fu-dt">${esc(p.label)}</div><div class="fu-dd">${esc(v)}</div>`
        : `<div class="fu-dp">${esc(v)}</div>`;
    }).join("");
  }

  function editor(f) {
    const people = F.people.filter((p) => p);
    const editing = F.editDetail === f.id || !f.detail;
    return `<div class="fu-edit" data-id="${f.id}">
      <div class="fu-sech"><span>Details</span>${f.detail ? `<button class="btn small-btn ghost" data-e="detail">${editing ? "Done editing" : icon("edit") + "Edit"}</button>` : ""}</div>
      ${editing ? `<textarea class="fu-detail" placeholder="Details: what exactly is expected, where it was seen, code places, the open question…  (Lines like  Example: …  are shown as a neat sheet)">${esc(f.detail || "")}</textarea>`
        : `<div class="fu-read" title="Double-click to edit">${renderDetail(f.detail)}</div>`}
      <label class="field fu-decf"><span>Decision <span class="muted">· your own note, not included in copied messages</span></span>
        <textarea class="fu-decision" placeholder="What was decided, or what you think (e.g. send to the developer, ask the business, not a bug)">${esc(f.decision || "")}</textarea></label>
      <div class="fu-fields">
        <label class="field"><span>Group</span><input class="fu-in" data-f="source" value="${esc(f.source || "")}" list="fuGroups" placeholder="e.g. APP v2"></label>
        <label class="field"><span>Waiting on</span><input class="fu-in" data-f="person" value="${esc(f.person || "")}" list="fuPeople" placeholder="Name or team"></label>
        <label class="field"><span>System</span><input class="fu-in" data-f="system" value="${esc(f.system || "")}" list="fuSystems" placeholder="e.g. DEMO, Backend, Web, Mobile"></label>
        <label class="field"><span>Kind</span><select class="fu-in" data-f="kind">${Object.entries(KIND).map(([k, v]) => `<option value="${k}" ${f.kind === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label class="field"><span>Priority</span><select class="fu-in" data-f="priority"><option value="">Not set</option>${Object.entries(PRIO).map(([k, v]) => `<option value="${k}" ${f.priority === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label class="field"><span>Needed by</span><input class="fu-in" data-f="due_date" type="date" value="${esc(f.due_date || "")}"></label>
      </div>
      <div class="field"><span>Jira issues</span>
        <div class="fu-keys">${(f.issues || []).map((i) => `<span class="pill-x" data-k="${esc(i.key)}">${esc(i.key)}${i.summary ? `<span class="muted small"> ${esc(i.summary.length > 50 ? i.summary.slice(0, 48) + "…" : i.summary)}</span>` : ""}<button title="Unlink">${icon("x")}</button></span>`).join("")}
          <input class="fu-keyin" placeholder="Add issue key · Enter" autocomplete="off"></div>
      </div>
      <datalist id="fuPeople">${people.map((p) => `<option value="${esc(p)}">`).join("")}</datalist>
      <datalist id="fuGroups">${F.groups.map((p) => `<option value="${esc(p)}">`).join("")}</datalist>
      <datalist id="fuSystems">${[...new Set([...F.systems, "DEMO", "Backend", "Web", "Mobile", "CRM", "Business"])].map((p) => `<option value="${esc(p)}">`).join("")}</datalist>
      <div class="fu-foot">
        <span class="muted small">Added ${esc(fmtDate(f.created))}${f.sent_at ? " · asked " + esc(fmtDate(f.sent_at)) : ""}${f.nudged_at ? " · asked again " + esc(fmtDate(f.nudged_at)) : ""}</span>
        <span class="saved" id="fuSaved">Saved</span>
        <span class="grow"></span>
        <button class="icon-btn" data-a="delete" title="Delete">${icon("trash")}</button>
        ${f.status === "open" || f.status === "waiting" ? `<button class="btn small-btn ghost" data-a="drop" title="Not needed any more">Drop</button>` : ""}
        <button class="btn small-btn ghost" data-a="copy1" title="Copy this item as text">Copy</button>
        <button class="btn small-btn ghost" data-a="close">Close</button>
      </div>
    </div>`;
  }

  function todayIso() { const d = new Date(), p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; }

  function matches(f) {
    if (!F.q) return true;
    const q = F.q.toLowerCase();
    return [f.title, f.detail, f.decision, f.person, f.system, f.source, ...(f.keys || []), ...(f.issues || []).map((i) => i.summary)].some((x) => String(x || "").toLowerCase().includes(q));
  }

  function groupHead(g, open) {
    const waiting = g.rows.filter((f) => f.status === "waiting");
    const late = waiting.filter((f) => daysSince(f.nudged_at || f.sent_at) >= LATE_DAYS).length;
    const notAsked = g.rows.filter((f) => f.status === "open").length;
    const active = F.filter !== "done";
    const bits = [g.fresh ? "new group" : plural(g.rows.length, "item")];
    if (waiting.length) bits.push(`${waiting.length} waiting`);
    if (late) bits.push(`<span class="late">${late} late</span>`);
    const who = F.group !== "person" ? onlyPerson(g) : "";
    if (who) bits.push(esc(who));
    let lead, name;
    if (F.group === "person") {
      name = g.id || "No one yet";
      lead = `<span class="fu-av" style="--h:${hue(name)}">${esc(g.id ? initials(g.id) : "?")}</span><b class="fu-gname">${esc(name)}</b>`;
    } else if (F.group === "source") {
      name = g.id || "No group";
      lead = `<span class="fu-av fu-src">${icon("folder")}</span><b class="fu-gname">${esc(name)}</b>`;
    } else {
      const info = g.id ? ((g.rows[0].issues || []).find((i) => i.key === g.id) || { key: g.id }) : null;
      name = g.id || "No issue";
      lead = info ? `${keyChip(info)}<b class="fu-gname fu-gsum">${esc(info.summary || "")}</b>` : `<b class="fu-gname">No issue</b>`;
    }
    const field = F.group === "issue" ? "" : F.group;
    return `<header class="fu-gh ${open ? "open" : ""}" data-gid="${esc(g.id)}" title="${open ? "Collapse" : "Open"}">
      <span class="fu-chev">${icon("chev-right")}</span>
      ${lead}<span class="muted small fu-gbits">${bits.join(" · ")}</span>
      <span class="grow"></span>
      <span class="fu-gacts">
        ${active && field && g.id && g.rows.length ? `<button class="btn small-btn ghost" data-g="copy" data-field="${field}" data-val="${esc(g.id)}" title="Copy the open items of ${esc(name)} as a message (Teams / mail)">${icon("file")}Copy message</button>` : ""}
        ${active && field && notAsked ? `<button class="btn small-btn ghost" data-g="asked" data-field="${field}" data-val="${esc(g.id)}" title="You sent it: mark every not-asked item of ${esc(name)} as asked">${icon("check")}Mark all asked</button>` : ""}
        ${F.group === "source" && g.id ? `<button class="icon-btn" data-g="rename" data-val="${esc(g.id)}" title="Rename group">${icon("edit")}</button>` : ""}
      </span>
    </header>`;
  }

  function groupBody(g) {
    const ctx = { group: F.group, gkey: g.id, hidePerson: F.group === "person" || !!onlyPerson(g) };
    const add = F.filter === "active" && (F.group !== "issue" || g.id)
      ? `<div class="fu-addrow">${icon("plus")}<input class="fu-gadd" data-gid="${esc(g.id)}" autocomplete="off" placeholder="Add to ${esc(g.id || (F.group === "source" ? "No group" : F.group === "person" ? "No one yet" : ""))}  ·  Enter"></div>` : "";
    return `<div class="fu-rows">${g.rows.map((f) => row(f, ctx)).join("")}${add}</div>`;
  }

  function paint() {
    if (!F.loaded) { view.innerHTML = `<div class="fu-wrap"><div class="muted small" style="padding:20px">Loading…</div></div>`; return; }
    const rows = F.rows.filter(matches);
    const groups = groupsOf(rows);
    const empty = F.rows.length === 0 && !F.extra.length
      ? (F.filter === "done" ? "Nothing finished in the last 60 days." : `<div class="fu-empty-big">${icon("flag")}<b>Nothing to follow up</b><span>Write what you are waiting on above: <code>Excel export missing @Name ABC-123</code>. Put items in groups (e.g. APP v2), copy a group as a message, tick an item off when it is done.</span></div>`)
      : "No follow-up matches the search.";
    // a repaint (after a save or an action) must not eat what is being typed in the add / search boxes
    const act = document.activeElement;
    const keep = { text: ($("#fuNew", view) || {}).value || "", focus: act && act.id && ["fuNew", "fuQ"].includes(act.id) ? act.id : "" };
    const gadd = act && act.classList && act.classList.contains("fu-gadd") ? { gid: act.dataset.gid, text: act.value } : null;
    view.innerHTML = `<div class="fu-wrap">
      <div class="fu-add">
        ${icon("plus")}
        <input id="fuNew" autocomplete="off" placeholder="What are you waiting on? e.g.  Excel export missing @Alex ABC-123  ·  Enter">
      </div>
      <div class="fu-hint muted small" id="fuHint">@name = who it waits on · Jira keys are linked · #bug #question #decision · a question mark makes it a question</div>
      <div class="fu-bar">
        <div class="seg" id="fuFilter">${FILTERS.map(([id, label, n]) => { const c = n(F.counts); return `<button data-f="${id}" class="${F.filter === id ? "on" : ""}">${label}${c ? ` <span class="n">${c}</span>` : ""}</button>`; }).join("")}</div>
        ${F.counts.waiting && F.filter === "active" ? `<span class="muted small">${F.counts.waiting} waiting for an answer</span>` : ""}
        <span class="grow"></span>
        <div class="fu-search">${icon("search")}<input id="fuQ" placeholder="Search" value="${esc(F.q)}"></div>
        <label class="fu-gsel"><span class="muted small">Group by</span><select id="fuGroup">${GROUPS.map(([id, label]) => `<option value="${id}" ${F.group === id ? "selected" : ""}>${label}</option>`).join("")}</select></label>
        ${F.group === "source" && F.filter === "active" ? `<button class="btn small-btn ghost" id="fuNewGroup">${icon("plus")}New group</button>` : ""}
      </div>
      <div id="fuList">${groups.length ? groups.map((g) => { const open = isOpenGroup(g.id); return `<section class="fu-group ${open ? "open" : ""}">${groupHead(g, open)}${open ? groupBody(g) : ""}</section>`; }).join("")
        : `<div class="fu-empty">${empty}</div>`}</div>
    </div>`;
    bind();
    const nw = $("#fuNew", view);
    if (keep.text) { nw.value = keep.text; nw.oninput(); }
    if (keep.focus) { const el = $("#" + keep.focus, view); el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
    if (gadd) { const el = $$(".fu-gadd", view).find((x) => x.dataset.gid === gadd.gid); if (el) { el.value = gadd.text; el.focus(); } }
  }

  // ---------------------------------------------------------------- actions
  function replaceRow(f) {
    const i = F.rows.findIndex((x) => x.id === f.id);
    if (i >= 0) F.rows[i] = f; else F.rows.unshift(f);
  }

  async function act(id, action) {
    const el = $(`.fu-row[data-id="${id}"]`, view);
    try {
      if (action === "done" || action === "drop") {
        if (el) el.classList.add("leaving");
        const r = await api(`/api/followups/${id}/${action}`, { method: "POST" });
        setCounts(r.counts);
        toastAction(action === "done" ? "Follow-up done" : "Follow-up dropped", "Undo", async () => {
          const u = await api(`/api/followups/${id}/reopen`, { method: "POST" });
          setCounts(u.counts); replaceRow(u.followup); if (F.filter === "done") F.rows = F.rows.filter((x) => x.id !== id); paint();
        });
        setTimeout(() => {
          if (F.filter === "done") replaceRow(r.followup); else F.rows = F.rows.filter((x) => x.id !== id);
          if (F.openId === id) F.openId = null;
          paint();
        }, 260);
        return;
      }
      const r = await api(`/api/followups/${id}/${action}`, { method: "POST" });
      setCounts(r.counts);
      const f = r.followup;
      const keep = F.filter === "active" ? ["open", "waiting"].includes(f.status) : ["done", "dropped"].includes(f.status);
      if (keep) replaceRow(f); else { F.rows = F.rows.filter((x) => x.id !== id); toast("Moved"); }
      paint();
    } catch (e) { fail(e); if (el) el.classList.remove("leaving"); }
  }

  async function save(id, body) {
    try {
      const r = await api(`/api/followups/${id}`, { method: "PATCH", body });
      replaceRow(r.followup);
      F.people = r.people; F.groups = r.groups || F.groups;
      const s = $("#fuSaved", view);
      if (s) { s.classList.add("show"); setTimeout(() => s.classList.remove("show"), 1200); }
      return r.followup;
    } catch (e) { fail(e); return null; }
  }

  // extra: fields the group adds (its name, person or issue)
  async function create(raw, extra) {
    const p = Object.assign(fuParse(raw), extra || {});
    if (!p.title) return;
    if (extra && extra.keys) p.keys = [...new Set([...extra.keys, ...fuParse(raw).keys])];
    const r = await api("/api/followups", { method: "POST", body: p });
    setCounts(r.counts);
    F.people = r.people; F.groups = r.groups || F.groups;
    if (p.source) F.extra = F.extra.filter((n) => n !== p.source);
    setOpen(gidOf(r.followup), true);
    if (F.filter !== "active") { F.filter = "active"; store.set("fu.filter", "active"); await load(); }
    else { F.rows.push(r.followup); paint(); }
    const n = $(`.fu-row[data-id="${r.followup.id}"]`, view);
    if (n) { n.classList.add("fresh"); n.scrollIntoView({ block: "nearest" }); }
  }

  async function copyMessage(person, ids, source) {
    try {
      const r = await api("/api/followups/message", { method: "POST", body: { person: person || null, ids: ids || null, source: source || null } });
      if (!r.count) { toast("Nothing open to copy"); return; }
      await copyText(r.text, r.count === 1 ? "1 item" : `${r.count} items`);
    } catch (e) { fail(e); }
  }

  // an inline name box in place of `el` (group rename, new group)
  function nameBox(el, value, placeholder, done) {
    const i = document.createElement("input");
    i.className = "fu-namein"; i.value = value; i.placeholder = placeholder;
    el.replaceWith(i); i.focus(); i.select();
    let fired = false;
    const finish = (ok) => { if (fired) return; fired = true; done(ok ? i.value.replace(/\s+/g, " ").trim() : null); };
    i.onclick = (e) => e.stopPropagation();
    i.onkeydown = (e) => { if (e.key === "Enter") finish(true); if (e.key === "Escape") { e.stopPropagation(); finish(false); } };
    i.onblur = () => finish(true);
  }

  async function renameGroup(old, name) {
    if (!name || name === old) { paint(); return; }
    const wasOpen = F.opened.has(gKey(old));
    try {
      if (F.extra.includes(old)) F.extra = F.extra.map((n) => n === old ? name : n);
      else {
        const r = await api("/api/followups/rename-group", { method: "POST", body: { old, new: name } });
        F.groups = r.groups;
        F.rows.forEach((f) => { if (f.source === old) f.source = name; });
        toast(`Group renamed (${plural(r.changed, "item")})`);
      }
      setOpen(old, false); if (wasOpen) setOpen(name, true);
    } catch (e) { fail(e); }
    paint();
  }

  function bind() {
    const inp = $("#fuNew", view);
    inp.onkeydown = async (ev) => {
      if (ev.key !== "Enter" || !inp.value.trim()) return;
      ev.preventDefault();
      const raw = inp.value;
      inp.disabled = true;
      try { await create(raw); const n = $("#fuNew", view); if (n) { n.value = ""; n.focus(); } }
      catch (e) { fail(e); inp.disabled = false; }
    };
    inp.oninput = () => {
      const p = fuParse(inp.value);
      const bits = [];
      if (p.person) bits.push(`waiting on <b>${esc(p.person)}</b>`);
      if (p.keys.length) bits.push(`linked to <b>${esc(p.keys.join(", "))}</b>`);
      if (p.kind) bits.push(`<b>${esc(KIND[p.kind])}</b>`);
      $("#fuHint", view).innerHTML = inp.value.trim() && bits.length ? bits.join(" · ") : "@name = who it waits on · Jira keys are linked · #bug #question #decision · a question mark makes it a question";
    };
    $$("#fuFilter button", view).forEach((b) => b.onclick = () => { F.filter = b.dataset.f; store.set("fu.filter", F.filter); F.openId = null; load().catch(fail); });
    $("#fuGroup", view).onchange = (ev) => { F.group = ev.target.value; store.set("fu.group", F.group); F.openId = null; paint(); };
    const ng = $("#fuNewGroup", view);
    if (ng) ng.onclick = () => nameBox(ng, "", "Group name · Enter", (name) => {
      if (name && !F.extra.includes(name)) {
        if (F.rows.some((f) => f.source === name)) setOpen(name, true);
        else F.extra.unshift(name);
        setOpen(name, true);
      }
      paint();
      if (name) { const a = $$(".fu-gadd", view).find((x) => x.dataset.gid === name); if (a) a.focus(); }
    });
    const q = $("#fuQ", view);
    q.oninput = debounce(() => { F.q = q.value.trim(); paint(); const n = $("#fuQ", view); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 200);
    $$("[data-open]", view).forEach((a) => a.onclick = (ev) => { ev.preventDefault(); ev.stopPropagation(); openIssue(a.dataset.open); });

    $$(".fu-gh", view).forEach((h) => h.onclick = (ev) => {
      if (ev.target.closest("button, input, a")) return;
      if (F.q) return;  // a search shows every matching group open
      const gid = h.dataset.gid;
      setOpen(gid, !F.opened.has(gKey(gid)));
      paint();
    });
    $$("[data-g=copy]", view).forEach((b) => b.onclick = () => (b.dataset.field === "source" ? copyMessage(null, null, b.dataset.val) : copyMessage(b.dataset.val)));
    $$("[data-g=asked]", view).forEach((b) => b.onclick = async () => {
      const ids = F.rows.filter((f) => (f[b.dataset.field] || "") === b.dataset.val && f.status === "open").map((f) => f.id);
      try {
        for (const id of ids) { const r = await api(`/api/followups/${id}/asked`, { method: "POST" }); replaceRow(r.followup); setCounts(r.counts); }
        toast(`${ids.length} marked as asked`);
        paint();
      } catch (e) { fail(e); }
    });
    $$("[data-g=rename]", view).forEach((b) => b.onclick = () => {
      const old = b.dataset.val;
      const nameEl = $(".fu-gname", b.closest(".fu-gh"));
      nameBox(nameEl, old, "Group name · Enter", (name) => renameGroup(old, name));
    });
    $$(".fu-gadd", view).forEach((a) => a.onkeydown = async (ev) => {
      if (ev.key !== "Enter" || !a.value.trim()) return;
      ev.preventDefault();
      const gid = a.dataset.gid, g = groupsOf(F.rows).find((x) => x.id === gid) || { rows: [] };
      const extra = F.group === "source" ? { source: gid } : F.group === "person" ? { person: gid } : { keys: [gid] };
      const p = fuParse(a.value);
      if (!p.person && F.group !== "person" && onlyPerson(g)) extra.person = onlyPerson(g);
      if (F.group === "person" && p.person) delete extra.person;
      a.disabled = true;
      try { await create(a.value, extra); const n = $$(".fu-gadd", view).find((x) => x.dataset.gid === gid); if (n) { n.value = ""; n.focus(); } }
      catch (e) { fail(e); a.disabled = false; }
    });

    $$(".fu-row", view).forEach((el) => {
      const id = +el.dataset.id;
      const f = F.rows.find((x) => x.id === id);
      $(".fu-line", el).onclick = (ev) => {
        const a = ev.target.closest("[data-a]");
        if (a) { ev.stopPropagation(); act(id, a.dataset.a); return; }
        if (ev.target.closest("a")) return;
        F.openId = F.openId === id ? null : id;
        F.editDetail = null;
        paint();
      };
      el.oncontextmenu = (ev) => { ev.preventDefault(); menu(ev, f); };
      if (F.openId === id) bindEditor(el, f);
    });
  }

  function grow(t, min) { t.style.height = "auto"; t.style.height = Math.min(Math.max(t.scrollHeight + 2, min || 90), 520) + "px"; }

  function bindEditor(el, f) {
    const ed = $(".fu-edit", el);
    const detail = $(".fu-detail", ed);
    const saveDetail = detail ? autosave(() => save(f.id, { detail: detail.value }), 600) : { flush: async () => {} };
    if (detail) {
      grow(detail);
      detail.oninput = () => { grow(detail); saveDetail(); };
      detail.onblur = () => saveDetail.flush();
      if (F.editDetail === f.id) detail.focus();
    }
    const toggleDetail = async () => { await saveDetail.flush(); F.editDetail = F.editDetail === f.id ? null : f.id; paint(); };
    const eb = $("[data-e=detail]", ed);
    if (eb) eb.onclick = (ev) => { ev.stopPropagation(); toggleDetail(); };
    const rd = $(".fu-read", ed);
    if (rd) rd.ondblclick = () => toggleDetail();
    const dec = $(".fu-decision", ed);
    const saveDec = autosave(() => save(f.id, { decision: dec.value }), 600);
    dec.oninput = () => { grow(dec, 54); saveDec(); };
    dec.onblur = () => saveDec.flush();
    grow(dec, 54);
    $$(".fu-in", ed).forEach((inp) => inp.onchange = async () => {
      await saveDetail.flush(); await saveDec.flush();
      const g = await save(f.id, { [inp.dataset.f]: inp.value });
      if (!g) return;
      if (inp.dataset.f === "source" || inp.dataset.f === "person") setOpen(gidOf(g), true);  // follow it to its group
      if (["person", "kind", "priority", "system", "source"].includes(inp.dataset.f)) paint();
    });
    // title: double-click on the title row edits it in place
    const title = $(".fu-title", el);
    title.ondblclick = (ev) => {
      ev.stopPropagation();
      const i = document.createElement("input");
      i.className = "fu-title-in"; i.value = f.title;
      title.replaceWith(i); i.focus(); i.select();
      i.onclick = (e) => e.stopPropagation();
      const done = async (keep) => { if (keep && i.value.trim() && i.value.trim() !== f.title) await save(f.id, { title: i.value }); paint(); };
      i.onkeydown = (e) => { if (e.key === "Enter") done(true); if (e.key === "Escape") { e.stopPropagation(); done(false); } };
      i.onblur = () => done(true);
    };
    $$(".fu-keys .pill-x button", ed).forEach((b) => b.onclick = async () => {
      const k = b.closest(".pill-x").dataset.k;
      await saveDetail.flush();
      if (await save(f.id, { keys: f.keys.filter((x) => x !== k) })) paint();
    });
    const ki = $(".fu-keyin", ed);
    ki.onkeydown = async (ev) => {
      if (ev.key !== "Enter" || !ki.value.trim()) return;
      ev.preventDefault();
      const add = ki.value.toUpperCase().split(/[\s,;]+/).filter(Boolean);
      await saveDetail.flush();
      if (await save(f.id, { keys: [...f.keys, ...add] })) { paint(); const n = $(".fu-row.expanded .fu-keyin", view); if (n) n.focus(); }
    };
    $$(".fu-foot [data-a]", ed).forEach((b) => b.onclick = async (ev) => {
      ev.stopPropagation();
      const a = b.dataset.a;
      await saveDetail.flush();
      await saveDec.flush();
      if (a === "close") { F.openId = null; F.editDetail = null; paint(); }
      else if (a === "copy1") copyMessage(null, [f.id]);
      else if (a === "delete") {
        if (!(await confirmDialog(`Delete the follow-up "${f.title}"? This cannot be undone.`, "Delete"))) return;
        try { const r = await api(`/api/followups/${f.id}`, { method: "DELETE" }); setCounts(r.counts); F.rows = F.rows.filter((x) => x.id !== f.id); F.openId = null; paint(); }
        catch (e) { fail(e); }
      } else act(f.id, a);
    });
    ed.onclick = (ev) => ev.stopPropagation();
  }

  function menu(ev, f) {
    const done = f.status === "done" || f.status === "dropped";
    const items = [];
    if (!done) {
      items.push({ label: "Done", icon: "check", onClick: () => act(f.id, "done") });
      if (f.status === "open") items.push({ label: "Mark asked", icon: "clock", onClick: () => act(f.id, "asked") });
      else items.push({ label: "Asked again today", icon: "refresh", onClick: () => act(f.id, "nudge") });
    } else items.push({ label: "Reopen", icon: "back", onClick: () => act(f.id, "reopen") });
    items.push({ label: "Copy as text", icon: "file", onClick: () => copyMessage(null, [f.id]) });
    if (f.person && !done) items.push({ label: `Copy all of ${f.person}`, icon: "file", onClick: () => copyMessage(f.person) });
    (f.keys || []).forEach((k) => items.push({ label: `Open ${k}`, icon: "external", onClick: () => openIssue(k) }));
    if (!done) items.push("sep", { label: "Drop (not needed)", icon: "x", onClick: () => act(f.id, "drop") });
    showMenu(pointAnchor(ev.clientX, ev.clientY), items);
  }

  document.addEventListener("keydown", (ev) => {
    if (S.view !== "followups" || ev.key !== "Escape" || !F.openId || $("#drawer").classList.contains("open")) return;
    if (!$("#modalBack").classList.contains("hidden")) return;
    F.openId = null; F.editDetail = null; paint();
  });

  window.Followups = {
    show() { paint(); load().catch(fail); },
    open(id) {
      F.openId = id;
      if (F.filter !== "active") { F.filter = "active"; store.set("fu.filter", "active"); }
      load().then(() => {
        const f = F.rows.find((x) => x.id === id);
        if (f && !isOpenGroup(gidOf(f))) { setOpen(gidOf(f), true); paint(); }
        const el = $(`.fu-row[data-id="${id}"]`, view); if (el) el.scrollIntoView({ block: "center" });
      }).catch(fail);
    },
    copy() { copyMessage(null); },
  };
})();
