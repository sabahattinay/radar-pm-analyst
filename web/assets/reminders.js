/* Radar reminders: the bell under the left menu, its panel (quick add + list), the "Remind me" dialog used by task
   cards and issues, and the in-app alert when a reminder goes off. The server's watcher decides the time and shows
   the Windows notification; this page is told (window.pfReminders) and also checks once a minute.
   Uses helpers from app.js ($, $$, api, esc, icon, toast, fail, showMenu, place, S, openIssue, loadTasks, loadQuickAdd).
   Nothing here is ever written to Jira. */
"use strict";

(function () {
  const R = { list: [], waiting: 0, next: null, loaded: false, open: false, showDone: false, shown: new Set(), seq: 0 };
  const pad = (n) => String(n).padStart(2, "0");
  const DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const stamp = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const parseAt = (s) => { const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(s || ""); return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null; };
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const inMin = (n) => { const d = new Date(Date.now() + n * 60000); d.setSeconds(0, 0); return d; };
  function at(dayOffset, h, m) { const d = dayStart(new Date()); d.setDate(d.getDate() + dayOffset); d.setHours(h, m || 0); return d; }
  function nextMonday9() { const d = at(0, 9); d.setDate(d.getDate() + (((8 - d.getDay()) % 7) || 7)); return d; }

  // "in 25 min", "today 15:30", "tomorrow 09:00", "Fri 10:00", "12.12.2026 10:00"
  function whenText(s, withRel) {
    const d = parseAt(s);
    if (!d) return s || "";
    const days = Math.round((dayStart(d) - dayStart(new Date())) / 86400000);
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const mins = Math.ceil((d - Date.now()) / 60000);
    if (withRel && mins >= 0 && mins < 60) return mins <= 0 ? "now" : `in ${mins} min`;
    if (days === 0) return `today ${hm}`;
    if (days === 1) return `tomorrow ${hm}`;
    if (days === -1) return `yesterday ${hm}`;
    if (days > 1 && days < 7) return `${DAY[d.getDay()]} ${hm}`;
    return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}${d.getFullYear() !== new Date().getFullYear() ? "." + d.getFullYear() : ""} ${hm}`;
  }
  const recurLabel = (r) => (r && window.QuickAdd ? window.QuickAdd.recurLabel(r) : r ? "Repeats" : "");

  // ---------------------------------------------------------------- data
  function setCounts(r) {
    if ("waiting" in r) R.waiting = r.waiting;
    if ("next" in r) R.next = r.next;
    paintBell();
  }
  async function load() {
    const seq = ++R.seq;
    const r = await api("/api/reminders");
    if (seq !== R.seq) return;
    R.list = r.reminders; R.loaded = true;
    setCounts(r);
    if (R.open) paintPanel();
    alertNew();
    repaintTasks(R.list.map((x) => x.task_id));
  }
  function put(rem, counts) {
    const old = R.list.find((x) => x.id === rem.id);
    const n = R.list.findIndex((x) => x.id === rem.id);
    if (n >= 0) R.list[n] = rem; else R.list.push(rem);
    R.list.sort(order);
    setCounts(counts || {});
    if (R.open) paintPanel();
    repaintTasks([rem.task_id, old && old.task_id]);
  }
  function order(a, b) {
    const da = a.state === "done", db = b.state === "done";
    if (da !== db) return da ? 1 : -1;
    if (da) return (b.done_at || "").localeCompare(a.done_at || "");
    if (a.alert !== b.alert) return a.alert ? -1 : 1;
    return a.remind_at.localeCompare(b.remind_at) || a.id - b.id;
  }
  function repaintTasks(ids) {
    if (!window.Tasks || !window.Tasks.repaintTask) return;
    [...new Set(ids.filter(Boolean))].forEach((id) => window.Tasks.repaintTask(id));
    if (S.openTask && ids.includes(S.openTask)) window.Tasks.refreshTaskDrawer();
  }
  const pendingFor = (taskId) => R.list.filter((x) => x.task_id === taskId && x.state !== "done");

  async function create(body) {
    const r = await api("/api/reminders", { method: "POST", body });
    put(r.reminder, r);
    toast(`Reminder set · ${whenText(r.reminder.remind_at)}`);
    return r.reminder;
  }
  async function act(rem, action, body) {
    try {
      const r = await api(`/api/reminders/${rem.id}/${action}`, { method: "POST", body: body || {} });
      put(r.reminder, r);
      dropAlert(rem.id);
      if (action === "snooze") toast(`Snoozed until ${whenText(r.reminder.remind_at)}`);
    } catch (e) { fail(e); }
  }
  async function remove(rem) {
    try {
      const r = await api(`/api/reminders/${rem.id}`, { method: "DELETE" });
      R.list = R.list.filter((x) => x.id !== rem.id);
      setCounts(r);
      dropAlert(rem.id);
      if (R.open) paintPanel();
      repaintTasks([rem.task_id]);
      toastAction("Reminder deleted", "Undo", () => create({ title: rem.title, note: rem.note, remind_at: later(rem.remind_at),
        task_id: rem.task_id, issue_key: rem.issue_key, recur: rem.recur }).catch(fail));
    } catch (e) { fail(e); }
  }
  // Undo of a reminder whose time has passed: five minutes from now
  const later = (s) => { const d = parseAt(s); return d && d > Date.now() ? s : stamp(inMin(5)); };

  // ---------------------------------------------------------------- bell
  function paintBell() {
    const b = $("#remBtn");
    if (!b) return;
    const n = R.waiting;
    b.classList.toggle("on", n > 0);
    b.innerHTML = icon("bell") + (n ? `<span class="rem-badge">${n}</span>` : "");
    b.title = n ? `${n} reminder${n === 1 ? "" : "s"} waiting` : R.next ? `Reminders · next ${whenText(R.next)}` : "Reminders";
  }

  // ---------------------------------------------------------------- panel
  function openPanel() {
    R.open = true;
    const pop = $("#remPop");
    pop.classList.remove("hidden");
    paintPanel(true);
    placePanel();
    if (!R.loaded) load().catch(fail);
    loadQuickAdd().then(() => { if (R.open) paintPreview(); }).catch(() => {});
    setTimeout(() => document.addEventListener("mousedown", outside, true), 0);
  }
  // beside the left menu, its bottom level with the bell (the list grows upwards)
  function placePanel() {
    const pop = $("#remPop");
    const side = $(".sidebar").getBoundingClientRect(), b = $("#remBtn").getBoundingClientRect();
    const h = pop.getBoundingClientRect().height;
    place(pop, side.right + 8, Math.max(10, Math.min(b.bottom, window.innerHeight - 10) - h));
  }
  function closePanel() {
    R.open = false;
    $("#remPop").classList.add("hidden");
    document.removeEventListener("mousedown", outside, true);
  }
  function outside(ev) {
    if (ev.target.closest("#remPop, #remBtn, #menu, #modalBack")) return;
    closePanel();
  }
  function linkChip(r) {
    if (r.task_id) return `<a href="#" class="rem-link" data-task="${r.task_id}" title="Open the task card">${icon("board")}Task</a>`;
    if (r.issue_key) return `<a href="#" class="rem-link" data-key="${esc(r.issue_key)}" title="Open the issue">${icon("list")}${esc(r.issue_key)}</a>`;
    return "";
  }
  function row(r) {
    const done = r.state === "done";
    const when = done ? `done ${whenText(r.done_at)}` : r.alert ? `went off ${whenText(r.fired_at)}` : whenText(r.remind_at, true);
    return `<div class="rem-row ${r.alert ? "alert" : ""} ${done ? "done" : ""}" data-id="${r.id}">
      <span class="rem-ic">${icon(r.alert ? "bell" : done ? "check" : "clock")}</span>
      <div class="rem-main"><div class="rem-title">${esc(r.title)}</div>
        <div class="rem-meta"><span>${esc(when)}</span>${r.recur ? `<span title="${esc(recurLabel(r.recur))}">${icon("refresh")}${r.alert ? "next " + esc(whenText(r.remind_at)) : ""}</span>` : ""}${linkChip(r)}</div></div>
      ${r.alert ? `<button class="btn small-btn primary rem-done" title="Done">${icon("check")}Done</button><button class="btn small-btn rem-snooze" title="Snooze">${icon("clock")}</button>`
        : `<button class="icon-btn rem-more" title="More">${icon("more")}</button>`}
    </div>`;
  }
  function paintPanel(focus) {
    const pop = $("#remPop");
    const active = R.list.filter((x) => x.state !== "done");
    const done = R.list.filter((x) => x.state === "done");
    const keepText = $("#remText") ? $("#remText").value : "";
    pop.innerHTML = `
      <div class="rem-h"><b>Reminders</b><span class="grow"></span>
        <button class="icon-btn" id="remFull" title="New reminder with date, time and repeat">${icon("plus")}</button>
        <button class="icon-btn" id="remClose" title="Close (Esc)">${icon("x")}</button></div>
      <div class="rem-add">
        <input id="remText" placeholder="Remind me… e.g. call Ali tomorrow 10:00" autocomplete="off" value="${esc(keepText)}">
        <div class="rem-preview muted small" id="remPreview"></div>
        <div class="rem-chips">${QUICK.map((q, n) => `<button class="chip" data-q="${n}">${esc(q[0])}</button>`).join("")}<button class="chip" id="remPick">Pick…</button></div>
      </div>
      <div class="rem-list">${active.length ? active.map(row).join("") : `<div class="rem-empty muted small">No reminders. Type above, or right-click a task or an issue › Remind me.</div>`}
        ${done.length ? `<button class="rem-donet muted small" id="remDoneT">${R.showDone ? "Hide" : "Show"} done (${done.length})</button>${R.showDone ? done.slice(0, 20).map(row).join("") : ""}` : ""}</div>`;
    bindPanel(focus);
    paintPreview();
    placePanel();
  }
  // quick times: [label, () => Date]
  const QUICK = [
    ["15 min", () => inMin(15)], ["1 hour", () => inMin(60)],
    ["17:00", () => (at(0, 17) > Date.now() ? at(0, 17) : at(1, 17))], ["Tomorrow 9:00", () => at(1, 9)],
  ];
  function bindPanel(focus) {
    const pop = $("#remPop");
    const inp = $("#remText");
    if (focus) setTimeout(() => inp.focus(), 20);
    inp.oninput = paintPreview;
    inp.onkeydown = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); closePanel(); }
      if (ev.key === "Enter") { ev.preventDefault(); quickCreate(); }
    };
    $("#remClose").onclick = closePanel;
    $("#remFull").onclick = () => { const t = understand(inp.value); dialog({ title: t.title, remind_at: t.at, recur: t.recur, issue_key: t.issue_key }); };
    $("#remPick").onclick = () => { const t = understand(inp.value); dialog({ title: t.title || inp.value.trim(), remind_at: t.at, recur: t.recur, issue_key: t.issue_key }); };
    $$(".chip[data-q]", pop).forEach((c) => c.onclick = () => quickCreate(QUICK[+c.dataset.q][1]()));
    if ($("#remDoneT")) $("#remDoneT").onclick = () => { R.showDone = !R.showDone; paintPanel(); };
    $$(".rem-row", pop).forEach((el) => {
      const r = R.list.find((x) => x.id === +el.dataset.id);
      if (!r) return;
      const done = $(".rem-done", el), sn = $(".rem-snooze", el), more = $(".rem-more", el);
      if (done) done.onclick = () => act(r, "done");
      if (sn) sn.onclick = (ev) => snoozeMenu(ev.currentTarget, r);
      if (more) more.onclick = (ev) => rowMenu(ev.currentTarget, r);
      el.oncontextmenu = (ev) => { ev.preventDefault(); rowMenu(pointAnchor(ev.clientX, ev.clientY), r); };
      const link = $(".rem-link", el);
      if (link) link.onclick = (ev) => { ev.preventDefault(); openLink(r); };
    });
  }
  function openLink(r) {
    closePanel();
    if (r.task_id) { go("tasks"); loadTasks().then((T) => T.reveal(r.task_id)).catch(fail); }
    else if (r.issue_key) openIssue(r.issue_key);
  }
  function snoozeMenu(anchor, r) {
    showMenu(anchor, [{ hint: "Snooze" },
      ...[[5, "5 minutes"], [15, "15 minutes"], [60, "1 hour"], [180, "3 hours"]].map(([m, l]) => ({ label: l, onClick: () => act(r, "snooze", { minutes: m }) })),
      { label: "Tomorrow 9:00", onClick: () => act(r, "snooze", { minutes: Math.max(1, Math.round((at(1, 9) - Date.now()) / 60000)) }) },
      { label: "Pick a time…", onClick: () => dialog(Object.assign({}, r, { remind_at: stamp(inMin(60)), recur: null, snoozeOf: r })) }]);
  }
  function rowMenu(anchor, r) {
    const done = r.state === "done";
    showMenu(anchor, [{ hint: r.title.slice(0, 50) },
      ...(r.alert ? [{ label: "Done", icon: "check", onClick: () => act(r, "done") }, { label: "Snooze", icon: "clock", right: "›", onClick: () => snoozeMenu(anchor, r) }] : []),
      { label: done ? "Remind again…" : "Edit…", icon: "edit", onClick: () => dialog(Object.assign({}, r, done ? { remind_at: stamp(inMin(60)) } : {})) },
      ...(r.task_id || r.issue_key ? [{ label: r.task_id ? "Open the task" : `Open ${r.issue_key}`, icon: r.task_id ? "board" : "list", onClick: () => openLink(r) }] : []),
      "sep",
      { label: "Delete", icon: "trash", onClick: () => remove(r) }]);
  }

  // ---------------------------------------------------------------- understanding the quick line
  // "in 20 min", "20m", "2 hours", "yarım saat", "20 dk sonra", "2 saat sonra"; then the quick-add parser for dates,
  // times and repeats ("tomorrow 10:00", "cuma 14:30", "every weekday 9:30")
  const REL = /(?:^|\s)(?:in\s+)?(\d{1,4}|an?|half\s+an)\s*(m|min|mins|minutes?|h|hrs?|hours?|dk|dak|dakika|sa|saat)(?:\s+(?:sonra|later))?(?=\s|$)|(?:^|\s)yarım\s+saat(?:\s+sonra)?(?=\s|$)/i;
  function understand(text) {
    let src = String(text || "");
    let date = null;
    const m = REL.exec(src);
    if (m) {
      let n = /^yarım/i.test(m[0].trim()) || /^half/i.test(m[1] || "") ? 30 : /^an?$/i.test(m[1]) ? 1 : +m[1];
      if (m[2] && /^(h|hr|hrs|hour|hours|sa|saat)$/i.test(m[2]) && !/^yarım|^half/i.test(m[0].trim())) n *= 60;
      if (n > 0) { date = inMin(n); src = (src.slice(0, m.index) + " " + src.slice(m.index + m[0].length)); }
    }
    const out = { title: src.replace(/\s+/g, " ").trim(), at: date ? stamp(date) : null, recur: null, issue_key: null };
    const Q = window.QuickAdd;
    if (!Q) return out;
    const p = Q.parse(src, { keys: new Set((S.issues || []).map((i) => i.project).filter(Boolean)) });
    out.issue_key = p.issue_key;
    // the title keeps everything but the understood date, time and repeat words
    const cut = p.parts.filter((x) => x.type === "date" || x.type === "time" || x.type === "recur");
    if (cut.length) {
      let t = src;
      cut.sort((a, b) => b.start - a.start).forEach((x) => { t = t.slice(0, x.start) + " " + t.slice(x.end); });
      out.title = t.replace(/\s+/g, " ").replace(/^[\s,;:–-]+|[\s,;:–-]+$/g, "").trim();
    }
    out.recur = p.recur;
    if (!date && (p.due_date || p.due_time || p.recur)) {
      const [h, mi] = (p.due_time || "09:00").split(":").map(Number);
      let d;
      if (p.due_date) { d = new Date(+p.due_date.slice(0, 4), +p.due_date.slice(5, 7) - 1, +p.due_date.slice(8, 10), h, mi); }
      else { d = at(0, h, mi); if (d <= Date.now() && !p.recur) d.setDate(d.getDate() + 1); }
      out.at = stamp(d);
    }
    return out;
  }
  function paintPreview() {
    const box = $("#remPreview"), inp = $("#remText");
    if (!box || !inp) return;
    const v = inp.value.trim();
    if (!v) { box.innerHTML = ""; return; }
    const t = understand(v);
    box.innerHTML = t.at ? `${icon("bell")}<b>${esc(t.title || "…")}</b> · ${esc(whenText(t.at))}${t.recur ? " · " + esc(recurLabel(t.recur)) : ""}${t.issue_key ? " · " + esc(t.issue_key) : ""}`
      : `Add a time (15:30, tomorrow 9am, in 20 min, every monday 10:00) or pick one below`;
  }
  async function quickCreate(when) {
    const inp = $("#remText");
    const t = understand(inp.value);
    if (!t.title) { inp.focus(); toast("Write what to remind you of first"); return; }
    const remind_at = when ? stamp(when) : t.at;
    if (!remind_at) { paintPreview(); $("#remPreview").classList.add("warn"); inp.focus(); return; }
    const text = inp.value;
    inp.value = "";  // before the list is redrawn (the redraw keeps what is in the box)
    try {
      await create({ title: t.title, remind_at, recur: when ? null : t.recur, issue_key: t.issue_key });
    } catch (e) { const box = $("#remText"); if (box && !box.value) box.value = text; fail(e); }
    paintPreview();
    if ($("#remText")) $("#remText").focus();
  }

  // ---------------------------------------------------------------- dialog (new / edit / on a task or an issue)
  // o: { id?, title, remind_at?, recur?, task_id?, issue_key?, link? (shown text), snoozeOf? }
  const REPEATS = [["", "Does not repeat"], ["days:1", "Every day"], ["weekdays", "Every weekday"], ["weekly", "Every week (same day)"], ["monthly", "Every month (same date)"]];
  function repeatRule(kind, d) {
    if (kind === "weekly") return `weekly:${(d.getDay() + 6) % 7}`;
    if (kind === "monthly") return `monthly:${d.getDate()}`;
    return kind || null;
  }
  const repeatKind = (r) => (!r ? "" : r.startsWith("weekly:") ? "weekly" : r.startsWith("monthly:") ? "monthly" : REPEATS.some((x) => x[0] === r) ? r : "custom");
  function dialog(o) {
    loadQuickAdd().catch(() => {});
    const editing = !!o.id && !o.snoozeOf;
    const d = parseAt(o.remind_at) || inMin(60);
    const kind = repeatKind(o.recur);
    const link = o.link || (o.task_id ? "this task" : o.issue_key || "");
    const m = $("#modal");
    m.innerHTML = `<h3>${editing ? "Edit reminder" : o.snoozeOf ? "Snooze until" : "Remind me"}</h3>
      ${link ? `<p class="muted small">${icon("bell")} On ${esc(link)}</p>` : ""}
      <label class="field"><span>What</span><input name="title" value="${esc(o.title || "")}" placeholder="${o.task_id || o.issue_key ? "Leave empty to use the title" : "e.g. Ask the developer about the fix"}" autocomplete="off" ${o.snoozeOf ? "disabled" : ""}></label>
      <div class="rem-dt"><label class="field"><span>Date</span><input name="date" type="date" value="${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}"></label>
        <label class="field"><span>Time</span><input name="time" type="time" value="${pad(d.getHours())}:${pad(d.getMinutes())}"></label></div>
      <div class="rem-chips">${[["In 15 min", () => inMin(15)], ["In 1 hour", () => inMin(60)], ["Today 17:00", () => at(0, 17)], ["Tomorrow 9:00", () => at(1, 9)], ["Next Monday 9:00", nextMonday9]]
        .map(([l], n) => `<button class="chip" data-n="${n}">${esc(l)}</button>`).join("")}</div>
      ${o.snoozeOf ? "" : `<label class="field"><span>Repeat</span><select name="recur">${REPEATS.map(([v, l]) => `<option value="${v}" ${v === kind ? "selected" : ""}>${esc(l)}</option>`).join("")}${kind === "custom" ? `<option value="custom" selected>${esc(recurLabel(o.recur))}</option>` : ""}</select></label>
      <label class="field"><span>Note (optional, shown in the notification)</span><input name="note" value="${esc(o.note || "")}" autocomplete="off"></label>`}
      <div class="actions">${editing ? `<button class="btn ghost danger" data-a="del">Delete</button><span class="grow"></span>` : ""}<button class="btn ghost" data-a="cancel">Cancel</button><button class="btn primary" data-a="ok">${editing ? "Save" : "Set reminder"}</button></div>`;
    const presets = [() => inMin(15), () => inMin(60), () => at(0, 17), () => at(1, 9), nextMonday9];
    $("#modalBack").classList.remove("hidden");
    const f = (n) => $(`[name="${n}"]`, m);
    setTimeout(() => (o.snoozeOf ? f("time") : f("title")).focus(), 30);
    $$(".chip", m).forEach((c) => c.onclick = () => {
      const x = presets[+c.dataset.n]();
      f("date").value = `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
      f("time").value = `${pad(x.getHours())}:${pad(x.getMinutes())}`;
    });
    const close = () => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); };
    const save = async () => {
      if (!f("date").value || !f("time").value) { toast("Give a date and a time", true); return; }
      const remind_at = `${f("date").value} ${f("time").value}`;
      const when = parseAt(remind_at);
      const rk = f("recur") ? f("recur").value : "";
      const recur = rk === "custom" ? o.recur : repeatRule(rk, when);
      try {
        if (o.snoozeOf) {
          await act(o.snoozeOf, "snooze", { minutes: Math.max(1, Math.round((when - Date.now()) / 60000)) });
        } else if (editing) {
          const r = await api(`/api/reminders/${o.id}`, { method: "PATCH", body: Object.assign({ title: f("title").value, note: f("note").value, recur },
            remind_at !== o.remind_at || o.state === "done" ? { remind_at } : {}) });
          put(r.reminder, r);
          dropAlert(o.id);
          toast("Reminder saved");
        } else {
          await create({ title: f("title").value, remind_at, recur, note: f("note").value, task_id: o.task_id || null, issue_key: o.issue_key || null });
        }
        close();
      } catch (e) { fail(e); }
    };
    const onKey = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); close(); }
      if (ev.key === "Enter" && ev.target.tagName !== "SELECT") { ev.preventDefault(); save(); }
    };
    document.addEventListener("keydown", onKey, true);
    $('[data-a="cancel"]', m).onclick = close;
    $('[data-a="ok"]', m).onclick = save;
    if ($('[data-a="del"]', m)) $('[data-a="del"]', m).onclick = () => { close(); remove(o); };
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") close(); };
  }

  // ---------------------------------------------------------------- in-app alert (next to the Windows notification)
  function alertNew() {
    R.list.filter((x) => x.alert && x.state !== "done").forEach((r) => {
      const id = `${r.id}|${r.fired_at}`;
      if (R.shown.has(id)) return;
      R.shown.add(id);
      showAlert(r);
    });
  }
  function showAlert(r) {
    dropAlert(r.id);
    const el = document.createElement("div");
    el.className = "rem-alert-card";
    el.dataset.id = r.id;
    el.innerHTML = `<span class="rem-ic">${icon("bell")}</span>
      <div class="rem-main"><div class="rem-title">${esc(r.title)}</div><div class="rem-meta">${r.note ? `<span>${esc(r.note)}</span>` : ""}<span>${esc(whenText(r.fired_at || r.remind_at))}</span>${linkChip(r)}</div></div>
      <button class="btn small-btn primary" data-a="done">${icon("check")}Done</button>
      <button class="btn small-btn" data-a="snooze" title="Snooze">${icon("clock")}10 min</button>
      <button class="icon-btn" data-a="close" title="Hide (it stays under the bell)">${icon("x")}</button>`;
    $('[data-a="done"]', el).onclick = () => act(r, "done");
    $('[data-a="snooze"]', el).onclick = () => act(r, "snooze", { minutes: 10 });
    $('[data-a="close"]', el).onclick = () => el.remove();
    const link = $(".rem-link", el);
    if (link) link.onclick = (ev) => { ev.preventDefault(); openLink(r); };
    $("#remAlerts").appendChild(el);
  }
  function dropAlert(id) { const el = $(`.rem-alert-card[data-id="${id}"]`); if (el) el.remove(); }

  // ---------------------------------------------------------------- task cards and the task panel
  function chip(taskId) {
    const list = pendingFor(taskId);
    if (!list.length) return "";
    const r = list[0];
    return `<span class="kmini rem-k ${r.alert ? "on" : ""}" title="Reminder ${esc(whenText(r.remind_at))}${list.length > 1 ? ` (+${list.length - 1})` : ""}">${icon("bell")}${r.alert ? "now" : esc(whenText(r.remind_at))}</span>`;
  }
  function taskRow(t) {
    const list = pendingFor(t.id);
    return `<dt>Reminder</dt><dd class="td-rem">${list.map((r) => `<span class="badge ${r.alert ? "c-orange" : "c-gray"} td-rem-b" data-r="${r.id}" title="Click to edit">${icon("bell")}${esc(whenText(r.remind_at))}${r.recur ? icon("refresh") : ""}<button class="td-rem-x" title="Delete">${icon("x")}</button></span>`).join("")}
      <button class="btn small-btn ghost" id="tdRemAdd">${icon("plus")}Remind me</button></dd>`;
  }
  function bindTaskRow(box, t) {
    const add = $("#tdRemAdd", box);
    if (add) add.onclick = () => forTask(t);
    $$(".td-rem-b", box).forEach((b) => {
      const r = R.list.find((x) => x.id === +b.dataset.r);
      if (!r) return;
      b.onclick = (ev) => { if (ev.target.closest(".td-rem-x")) { remove(r); return; } dialog(Object.assign({ link: "this task" }, r)); };
    });
  }
  function forTask(t) {
    const due = t.due_date && t.due_time ? `${t.due_date} ${t.due_time}` : null;
    const d = parseAt(due);
    dialog({ title: "", task_id: t.id, link: `the task "${t.title.slice(0, 60)}"`, remind_at: d && d > Date.now() ? due : null });
  }
  function forIssue(key, summary) { dialog({ title: "", issue_key: key, link: `${key}${summary ? " · " + summary.slice(0, 60) : ""}` }); }

  // ---------------------------------------------------------------- start
  function init() {
    const b = $("#remBtn");
    if (!b || document.documentElement.dataset.popout) return;
    b.onclick = () => (R.open ? closePanel() : openPanel());
    paintBell();
    load().catch(() => {});
    setInterval(() => load().catch(() => {}), 60000);  // also covers the browser fallback (no window to tell)
  }
  window.pfReminders = () => load().catch(() => {});
  window.Rem = { init, setCounts, chip, taskRow, bindTaskRow, forTask, forIssue, dialog, whenText, understand };
  if (!new URLSearchParams(location.search).get("note")) init();  // not in a note window
})();
