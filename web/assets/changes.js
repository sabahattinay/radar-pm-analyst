/* Radar Changes screen (loaded on the first visit): what the syncs saw change in Jira — status, assignee,
   priority, sprint, summary, development / test sub-task status, new issues and other updates (a comment, say).
   Nothing is fetched from Jira here; the list comes from the local database. */
"use strict";
(function () {
  const view = $("#view-changes");
  const FIELD = {
    status: "Status", assignee: "Assignee", priority: "Priority", sprint: "Sprint", summary: "Summary",
    subtask: "Sub-task", new: "New issue", updated: "Updated in Jira",
  };
  const FILTERS = [
    ["all", "All", () => true],
    ["mine", "In my packages", (c) => c.packages.length > 0],
    ["status", "Status", (c) => c.field === "status" || c.field === "subtask"],
    ["assignee", "Assignee", (c) => c.field === "assignee"],
    ["new", "New issues", (c) => c.field === "new"],
    ["bugs", "Bugs", (c) => /bug|defect/i.test(c.type || "")],
  ];
  const C = { rows: [], seen: "", prevSeen: "", days: store.get("chg.days", 7), filter: store.get("chg.filter", "all"), seq: 0, loading: false };

  const dayLabel = (at) => {
    const d = String(at).slice(0, 10);
    const t = new Date(); const pad = (n) => String(n).padStart(2, "0");
    const iso = (x) => `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
    if (d === iso(t)) return "Today";
    t.setDate(t.getDate() - 1);
    if (d === iso(t)) return "Yesterday";
    return fmtDate(d);
  };

  function what(c) {
    const arrow = (o, n) => `<span class="chg-old">${esc(o || "—")}</span>${icon("chev-right")}<b>${esc(n || "—")}</b>`;
    if (c.field === "new") return `New in Jira · <b>${esc(c.new || "")}</b>`;
    if (c.field === "updated") return `<span class="muted">Changed in Jira (a comment, the description or another field)</span>`;
    if (c.field === "subtask") return `${esc(subAbbr(c.sub_type) || "Sub-task")} <span class="muted">${esc(c.sub_key)}</span> ${arrow(c.old, c.new)}`;
    if (c.field === "summary") return `Summary: <span class="chg-old">${esc(c.old)}</span>`;
    return `${FIELD[c.field] || esc(c.field)}: ${arrow(c.old, c.new)}`;
  }

  // one row per issue and sync: the changes a sync saw on the same issue are listed together
  function grouped(rows) {
    const out = [], at = new Map();
    rows.forEach((c) => {
      const id = c.issue_key + "|" + c.at;
      let g = at.get(id);
      if (!g) { g = { key: c.issue_key, at: c.at, summary: c.summary, type: c.type, now: c.now_status, packages: c.packages, list: [] }; at.set(id, g); out.push(g); }
      g.list.push(c);
    });
    return out;
  }

  function paint() {
    const flt = (FILTERS.find((f) => f[0] === C.filter) || FILTERS[0])[2];
    const rows = C.rows.filter(flt);
    const groups = grouped(rows);
    const count = (f) => grouped(C.rows.filter(f)).length;
    let day = "";
    const body = groups.map((g) => {
      const label = dayLabel(g.at);
      const head = label !== day ? `<div class="chg-day">${esc(label)}</div>` : "";
      day = label;
      const fresh = C.prevSeen !== null && g.at > (C.prevSeen || "");
      const pk = g.packages.map(pkgById).filter(Boolean).map((p) => `<span class="badge c-gray">${icon("package")}${esc(p.name)}</span>`).join("");
      return `${head}<div class="chg-row ${fresh ? "fresh" : ""}" data-k="${esc(g.key)}">
        <span class="chg-time">${esc(String(g.at).slice(11, 16))}</span>
        <div class="grow"><div class="chg-top"><a href="#" class="k">${esc(g.key)}</a><span class="badge ${typeClass(g.type)}">${esc(g.type || "")}</span>
          <span class="chg-sum">${esc(g.summary || "")}</span>${pk}</div>
          ${g.list.map((c) => `<div class="chg-what">${what(c)}</div>`).join("")}</div>
        ${fresh ? `<span class="badge c-blue">New</span>` : ""}</div>`;
    }).join("");
    view.innerHTML = `<div class="chg-wrap">
      <div class="toolbar">
        <div class="chips" id="chgFilter">${FILTERS.map(([k, l, f]) => `<button data-v="${k}" class="${C.filter === k ? "active" : ""}">${l}<span class="n">${count(f)}</span></button>`).join("")}</div>
        <span class="grow"></span>
        <div class="chips" id="chgDays">${[[1, "1 day"], [7, "7 days"], [30, "30 days"], [90, "90 days"]].map(([d, l]) => `<button data-v="${d}" class="${C.days === d ? "active" : ""}">${l}</button>`).join("")}</div>
      </div>
      <p class="muted small" style="margin:0 0 10px">What the syncs saw change in Jira. Nothing is fetched here; sync to see the latest. Status changes of Development / Test tasks show under their issue.</p>
      ${C.loading && !C.rows.length ? `<div class="muted small">Loading…</div>` : groups.length ? body
        : `<div class="empty"><h3>No changes</h3><div>${C.rows.length ? "Nothing matches this filter." : "When a sync sees a status, assignee or sub-task change in Jira, it shows up here."}</div></div>`}
    </div>`;
    $$("#chgFilter button", view).forEach((b) => b.onclick = () => { C.filter = b.dataset.v; store.set("chg.filter", C.filter); paint(); });
    $$("#chgDays button", view).forEach((b) => b.onclick = () => { C.days = +b.dataset.v; store.set("chg.days", C.days); load(); });
    $$(".chg-row", view).forEach((r) => r.onclick = (ev) => { ev.preventDefault(); openIssue(r.dataset.k); });
  }

  async function load() {
    const seq = ++C.seq;
    C.loading = true;
    paint();
    try {
      const r = await api(`/api/changes?days=${C.days}`);
      if (seq !== C.seq) return;
      C.rows = r.changes;
      if (C.prevSeen === "" || C.prevSeen === undefined) C.prevSeen = r.seen;  // highlight what came since the last visit
      C.loading = false;
      paint();
      if (S.view === "changes" && S.changesNew) {  // opening the screen counts as seeing them
        await api("/api/changes/seen", { method: "POST" });
        S.changesNew = 0;
        renderNav();
      }
    } catch (e) { C.loading = false; fail(e); }
  }

  window.Changes = {
    show() { C.prevSeen = ""; load(); },
    refresh: load,
  };
})();
