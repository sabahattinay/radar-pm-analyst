/* Radar Calendar screen (loaded on the first visit): read-only ICS feeds (Outlook / Teams, Google).
   Week grid and a 14-day agenda. Feeds are fetched by the server only when this screen asks (opened, every
   15 minutes while it is open, Refresh); nothing runs while another screen is shown. */
"use strict";
(function () {
  const view = $("#view-calendar");
  const DAY = 86400000;
  const HOUR = 48;                     // px per hour in the week grid
  const STALE = 15 * 60 * 1000;
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const BUSY = { busy: "Busy", tentative: "Tentative", free: "Free", oof: "Out of office", elsewhere: "Working elsewhere" };

  const C = {
    mode: store.get("cal.mode", "week"), weekends: store.get("cal.weekends", false),
    anchor: dayStart(new Date()), events: [], cals: [], seq: 0, loadedAt: 0, scrolled: false, fetching: false,
  };

  function dayStart(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
  function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function weekStart(d) { const x = dayStart(d); return addDays(x, -((x.getDay() + 6) % 7)); }
  const pad = (n) => String(n).padStart(2, "0");
  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  const dateOf = (s) => { const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})$/); return m ? new Date(+m[1], +m[2] - 1, +m[3]) : new Date(s); };
  const calOf = (id) => C.cals.find((c) => c.id === id) || { name: "", color: "gray" };

  function range() {
    if (C.mode === "agenda") return [C.anchor, addDays(C.anchor, 14)];
    const a = weekStart(C.anchor);
    return [a, addDays(a, 7)];
  }
  function days() {
    const [a] = range();
    const n = C.mode === "agenda" ? 14 : C.weekends ? 7 : 5;
    return Array.from({ length: n }, (_, i) => addDays(a, i));
  }
  function rangeLabel() {
    const [a, b0] = range(), b = addDays(b0, C.mode === "week" && !C.weekends ? -3 : -1);
    const y = a.getFullYear() !== b.getFullYear() ? " " + a.getFullYear() : "";
    return a.getMonth() === b.getMonth() && !y
      ? `${a.getDate()} – ${b.getDate()} ${MON[b.getMonth()]} ${b.getFullYear()}`
      : `${a.getDate()} ${MON[a.getMonth()]}${y} – ${b.getDate()} ${MON[b.getMonth()]} ${b.getFullYear()}`;
  }

  // events as Date objects, once per load
  function norm(e) {
    const s = e.all_day ? dateOf(e.start) : new Date(e.start);
    const en = e.all_day ? dateOf(e.end) : new Date(e.end);
    return Object.assign({}, e, { s, e: en, cal: calOf(e.cal_id) });
  }

  // ------------------------------------------------------------------ data
  async function load(refresh) {
    const seq = ++C.seq;
    const [a, b] = range();
    try {
      const r = await api(`/api/calendar/events?from=${encodeURIComponent(a.toISOString())}&to=${encodeURIComponent(b.toISOString())}${refresh ? "&refresh=1" : ""}`);
      if (seq !== C.seq) return;
      C.cals = r.calendars || [];
      C.events = (r.events || []).map(norm);
      C.loadedAt = Date.now();
      C.fetching = !!r.fetching;
      renderBody();
      if (C.fetching) waitFetch(seq);
    } catch (e) { if (seq === C.seq) fail(e); }
  }
  async function waitFetch(seq) {
    for (let i = 0; i < 60 && seq === C.seq; i++) {
      await new Promise((ok) => setTimeout(ok, 1500));
      let st;
      try { st = await api("/api/calendar/status"); } catch (e) { return; }
      if (!st.running) { if (seq === C.seq) load(false); return; }
    }
  }

  // ------------------------------------------------------------------ screen
  function show() {
    if (!view.dataset.built) build();
    renderBar();
    renderBody();
    if (!C.loadedAt || Date.now() - C.loadedAt > 60000) load(false);
  }

  function build() {
    view.dataset.built = "1";
    view.innerHTML = `<div class="cal-bar">
        <button class="btn" data-a="today">Today</button>
        <button class="icon-btn" data-a="prev" title="Previous (←)"><svg style="transform:scaleX(-1)"><use href="#i-chev-right"/></svg></button>
        <button class="icon-btn" data-a="next" title="Next (→)">${icon("chev-right")}</button>
        <b class="cal-range"></b>
        <span class="grow"></span>
        <span class="cal-legend"></span>
        <label class="cal-we small"><input type="checkbox" data-a="weekends"> Weekend</label>
        <div class="seg"><button data-m="week">Week</button><button data-m="agenda">Agenda</button></div>
      </div>
      <div class="cal-body"></div>`;
    view.addEventListener("click", onClick);
    $('[data-a="weekends"]', view).onchange = (ev) => { C.weekends = ev.target.checked; store.set("cal.weekends", C.weekends); renderBar(); renderBody(); };
    document.addEventListener("keydown", (ev) => {
      if (S.view !== "calendar" || ev.ctrlKey || ev.altKey || ev.metaKey) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName) || ev.target.isContentEditable) return;
      if (!$("#modalBack").classList.contains("hidden")) return;
      if (ev.key === "ArrowLeft") { ev.preventDefault(); step(-1); }
      else if (ev.key === "ArrowRight") { ev.preventDefault(); step(1); }
      else if (ev.key === "t" || ev.key === "T") { ev.preventDefault(); goToday(); }
      else if (ev.key === "Escape") closePop();
    });
    // once a minute: move the now-line; every 15 minutes while the screen is open, ask the server for fresh feeds
    setInterval(() => {
      if (S.view !== "calendar" || document.hidden) return;
      if (Date.now() - C.loadedAt > STALE) load(false);
      else placeNow();
    }, 60000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && S.view === "calendar" && Date.now() - C.loadedAt > STALE) load(false);
    });
  }

  function step(n) {
    C.anchor = addDays(C.anchor, (C.mode === "agenda" ? 14 : 7) * n);
    closePop(); renderBar(); renderBody(); load(false);
  }
  function goToday() { C.anchor = dayStart(new Date()); C.scrolled = false; closePop(); renderBar(); renderBody(); load(false); }

  function onClick(ev) {
    const a = ev.target.closest("[data-a]");
    if (a && a.tagName === "BUTTON") {
      if (a.dataset.a === "today") goToday();
      else if (a.dataset.a === "prev") step(-1);
      else if (a.dataset.a === "next") step(1);
      else if (a.dataset.a === "manage") manage();
      return;
    }
    const m = ev.target.closest("[data-m]");
    if (m) {
      C.mode = m.dataset.m; store.set("cal.mode", C.mode);
      if (C.mode === "agenda") C.anchor = dayStart(new Date()) > weekStart(C.anchor) && dayStart(new Date()) < addDays(weekStart(C.anchor), 7) ? dayStart(new Date()) : weekStart(C.anchor);
      else C.scrolled = false;
      closePop(); renderBar(); renderBody(); load(false);
      return;
    }
    const lg = ev.target.closest("[data-cal]");
    if (lg) { toggleCal(lg.dataset.cal); return; }
    const join = ev.target.closest("[data-join]");
    if (join) { ev.stopPropagation(); openExternal(join.dataset.join); return; }
    const evEl = ev.target.closest("[data-ev]");
    if (evEl) { ev.stopPropagation(); openPop(evEl, C.events.find((x) => String(x.id) === evEl.dataset.ev)); }
  }

  function renderBar() {
    $(".cal-range", view).textContent = rangeLabel();
    $$(".seg button", view).forEach((b) => b.classList.toggle("on", b.dataset.m === C.mode));
    const we = $(".cal-we", view);
    we.classList.toggle("hidden", C.mode !== "week");
    $("input", we).checked = C.weekends;
  }

  function renderLegend() {
    const lg = $(".cal-legend", view);
    lg.innerHTML = C.cals.map((c) => `<button class="cal-chip cc-${esc(c.color)} ${c.hidden ? "off" : ""}" data-cal="${esc(c.id)}"
      title="${c.hidden ? "Show" : "Hide"} ${esc(c.name)}${c.last_error ? " · " + esc(c.last_error) : ""}"><i></i>${esc(c.name)}${c.last_error ? icon("alert") : ""}</button>`).join("");
  }

  async function toggleCal(id) {
    const c = calOf(id);
    try {
      const r = await api(`/api/calendars/${encodeURIComponent(id)}`, { method: "PATCH", body: { hidden: !c.hidden } });
      C.cals = r.calendars; S.cfg.calendars = r.calendars;
      load(false);
    } catch (e) { fail(e); }
  }

  function renderBody() {
    renderLegend();
    const body = $(".cal-body", view);
    if (!C.cals.length) {
      body.innerHTML = `<div class="cal-empty">
          <div class="cal-empty-ic">${icon("calendar")}</div>
          <h3>Add your calendars</h3>
          <p class="muted">Paste the ICS link of your Outlook / Teams calendar and of your Google calendar. Radar only reads them; nothing is written back.</p>
          <button class="btn primary" data-a="manage">${icon("plus")}Add a calendar</button></div>`;
      return;
    }
    if (C.mode === "agenda") renderAgenda(body); else renderWeek(body);
    renderSub();
  }

  function renderSub() {
    if (S.view !== "calendar") return;
    const errs = C.cals.filter((c) => c.last_error && !c.hidden);
    const last = C.cals.map((c) => c.last_sync).filter(Boolean).sort().pop();
    $("#viewSub").textContent = C.fetching ? "Fetching calendars…"
      : errs.length ? `${errs.map((c) => c.name).join(", ")}: ${errs[0].last_error}`
      : last ? `Updated ${fmtDateTime(last).slice(11)} · read-only · Outlook publishes changes with some delay` : "Read-only calendars";
  }

  // ------------------------------------------------------------------ week grid
  function segments(dayList) {
    // timed events cut per day (a meeting over midnight shows on both days), all-day / multi-day as chips
    const out = dayList.map(() => ({ timed: [], allday: [] }));
    for (const e of C.events) {
      dayList.forEach((d, i) => {
        const d0 = d.getTime(), d1 = addDays(d, 1).getTime();
        const s = e.s.getTime(), en = Math.max(e.e.getTime(), s + 1);
        if (s >= d1 || en <= d0) return;
        if (e.all_day || en - s >= DAY) { out[i].allday.push(e); return; }
        const top = (Math.max(s, d0) - d0) / 60000, bottom = (Math.min(en, d1) - d0) / 60000;
        out[i].timed.push({ e, top, bottom, view: Math.max(bottom, top + 22) });
      });
    }
    out.forEach((o) => layout(o.timed));
    return out;
  }

  function layout(items) {
    items.sort((a, b) => a.top - b.top || b.bottom - a.bottom);
    let group = [], ends = [], groupEnd = -1;
    const flush = () => { group.forEach((it) => it.n = ends.length); group = []; ends = []; };
    for (const it of items) {
      if (it.top >= groupEnd) { flush(); groupEnd = -1; }
      let c = ends.findIndex((end) => end <= it.top);
      if (c < 0) { c = ends.length; ends.push(it.view); } else ends[c] = it.view;
      it.col = c; group.push(it); groupEnd = Math.max(groupEnd, it.view);
    }
    flush();
  }

  function renderWeek(body) {
    const list = days(), segs = segments(list), today = dayStart(new Date()), now = Date.now();
    const cols = `56px repeat(${list.length}, minmax(0, 1fr))`;
    const hasAll = segs.some((s) => s.allday.length);
    const old = $(".cw-scroll", body), keep = old && C.scrolled ? old.scrollTop : null;  // re-render keeps the scroll
    body.innerHTML = `<div class="cw">
      <div class="cw-head" style="grid-template-columns:${cols}"><div></div>${list.map((d) =>
        `<div class="cw-dh ${sameDay(d, today) ? "today" : ""} ${d < today ? "past" : ""}"><span>${WD[(d.getDay() + 6) % 7]}</span><b>${d.getDate()}</b></div>`).join("")}</div>
      ${hasAll ? `<div class="cw-all" style="grid-template-columns:${cols}"><div class="cw-gl small muted">All day</div>${segs.map((s) =>
        `<div class="cw-ac">${s.allday.map((e) => `<button class="ca cc-${esc(e.cal.color)} b-${esc(e.busy)}" data-ev="${e.id}" title="${esc(e.title)}">${esc(e.title)}</button>`).join("")}</div>`).join("")}</div>` : ""}
      <div class="cw-scroll"><div class="cw-grid" style="grid-template-columns:${cols};height:${24 * HOUR}px">
        <div class="cw-hours">${Array.from({ length: 24 }, (_, h) => `<span style="top:${h * HOUR}px">${h ? pad(h) + ":00" : ""}</span>`).join("")}</div>
        ${segs.map((s, i) => `<div class="cw-day ${sameDay(list[i], today) ? "today" : ""}" data-day="${i}">${s.timed.map((it) => {
          const e = it.e, h = Math.max((it.view - it.top) * HOUR / 60, 20) - 2;
          const short = h < 34;
          return `<div class="ce cc-${esc(e.cal.color)} b-${esc(e.busy)} ${e.e.getTime() < now ? "done" : ""} ${short ? "short" : ""}" data-ev="${e.id}"
            style="top:${it.top * HOUR / 60}px;height:${h}px;left:calc(${it.col} * 100% / ${it.n} + 1px);width:calc(100% / ${it.n} - 3px)"
            title="${esc(hm(e.s) + "–" + hm(e.e) + " " + e.title)}"><b>${esc(e.title)}</b>${short ? ` <span>${hm(e.s)}</span>` : `<span>${hm(e.s)}–${hm(e.e)}${e.location ? " · " + esc(e.location) : ""}</span>`}${e.join_url && !short ? `<button class="ce-join" data-join="${esc(e.join_url)}" title="Join the online meeting">Join</button>` : ""}</div>`;
        }).join("")}</div>`).join("")}
        <div class="cw-now hidden"></div>
      </div></div></div>`;
    placeNow();
    if (keep !== null) $(".cw-scroll", body).scrollTop = keep;
    else {
      const sc = $(".cw-scroll", body);
      const first = segs.flatMap((s) => s.timed).reduce((m, it) => Math.min(m, it.top), 24 * 60);
      const start = list.some((d) => sameDay(d, today)) ? new Date().getHours() * 60 - 90 : Math.min(first - 30, 8 * 60);
      sc.scrollTop = Math.max(0, Math.min(start, 8 * 60) * HOUR / 60);
      C.scrolled = true;
    }
  }

  function placeNow() {
    const line = $(".cw-now", view);
    if (!line) return;
    const list = days(), i = list.findIndex((d) => sameDay(d, new Date()));
    if (i < 0) { line.classList.add("hidden"); return; }
    const n = new Date(), top = (n.getHours() * 60 + n.getMinutes()) * HOUR / 60;
    line.classList.remove("hidden");
    line.style.top = top + "px";
    line.style.left = `calc(56px + ${i} * (100% - 56px) / ${list.length})`;
    line.style.width = `calc((100% - 56px) / ${list.length})`;
  }

  // ------------------------------------------------------------------ agenda
  function renderAgenda(body) {
    const list = days(), today = dayStart(new Date()), now = Date.now();
    const html = list.map((d) => {
      const d0 = d.getTime(), d1 = addDays(d, 1).getTime();
      const evs = C.events.filter((e) => e.s.getTime() < d1 && Math.max(e.e.getTime(), e.s.getTime() + 1) > d0)
        .sort((a, b) => (b.all_day - a.all_day) || (a.s - b.s));
      if (!evs.length && !sameDay(d, today)) return "";
      return `<div class="ag-day ${sameDay(d, today) ? "today" : ""}">
        <div class="ag-dh"><b>${WD[(d.getDay() + 6) % 7]} ${d.getDate()} ${MON[d.getMonth()]}</b>${sameDay(d, today) ? `<span class="badge c-blue">Today</span>` : ""}</div>
        ${evs.length ? evs.map((e) => {
          const multi = e.all_day || e.e - e.s >= DAY;
          const time = multi ? "All day" : `${sameDay(e.s, d) ? hm(e.s) : "…"} – ${sameDay(e.e, d) || e.e.getTime() === d1 ? hm(e.e) : "…"}`;
          return `<div class="ag-row cc-${esc(e.cal.color)} b-${esc(e.busy)} ${!multi && e.e.getTime() < now ? "done" : ""}" data-ev="${e.id}">
            <span class="ag-t">${time}</span><i class="ag-dot"></i>
            <span class="ag-main"><b>${esc(e.title)}</b>${e.location ? `<span class="muted small">${esc(e.location)}</span>` : ""}</span>
            ${e.note_page ? `<span class="ag-note" title="Has a meeting note">${icon("note")}</span>` : ""}
            ${e.busy !== "busy" ? `<span class="muted small">${esc(BUSY[e.busy] || "")}</span>` : ""}
            ${e.join_url ? `<button class="btn small-btn" data-join="${esc(e.join_url)}">Join</button>` : ""}</div>`;
        }).join("") : `<div class="muted small ag-none">No meetings</div>`}</div>`;
    }).join("");
    body.innerHTML = `<div class="ag">${html || `<div class="muted cal-none">No meetings in the next 14 days.</div>`}</div>`;
  }

  // ------------------------------------------------------------------ event details
  function keyPrefixes() {
    const set = new Set(["DEMO", "APP"]);
    (S.cfg.task_project_rules || []).forEach((r) => set.add(r.prefix));
    (S.cfg.boards || []).forEach((b) => b.project && set.add(String(b.project).toUpperCase()));
    return set;
  }
  function richText(text) {
    const pre = keyPrefixes();
    return esc(text).replace(/(https?:\/\/[^\s<>"']+)|\b([A-Z][A-Z0-9_]+)-(\d+)\b/g, (m, url, p, n) => {
      if (url) {
        const clean = url.replace(/[.,;)\]]+$/, ""), tail = url.slice(clean.length);
        const label = clean.length > 70 ? clean.slice(0, 67) + "…" : clean;
        return `<a href="${clean}" target="_blank" rel="noopener">${label}</a>${tail}`;
      }
      return pre.has(p) ? `<button class="kj" data-key="${p}-${n}">${p}-${n}</button>` : m;
    }).replace(/\n/g, "<br>");
  }
  function whenText(e) {
    const opts = (d) => `${WD[(d.getDay() + 6) % 7]} ${d.getDate()} ${MON[d.getMonth()]}`;
    if (e.all_day) {
      const last = addDays(e.e, -1);
      return sameDay(e.s, last) || last < e.s ? `${opts(e.s)} · all day` : `${opts(e.s)} – ${opts(last)} · all day`;
    }
    return sameDay(e.s, e.e) ? `${opts(e.s)} · ${hm(e.s)} – ${hm(e.e)}` : `${opts(e.s)} ${hm(e.s)} – ${opts(e.e)} ${hm(e.e)}`;
  }

  function openPop(anchor, e) {
    if (!e) return;
    closePop();
    const pop = document.createElement("div");
    pop.className = "cal-pop";
    pop.innerHTML = `<div class="cp-h"><i class="cp-dot cc-${esc(e.cal.color)}"></i><b>${esc(e.title)}</b>
        <button class="icon-btn" data-close title="Close">${icon("x")}</button></div>
      <div class="cp-row">${icon("clock")}<span>${esc(whenText(e))}${e.recurring ? ` <span class="muted small">· repeats</span>` : ""}</span></div>
      ${e.location ? `<div class="cp-row">${icon("pin")}<span>${richText(e.location)}</span></div>` : ""}
      ${e.organizer ? `<div class="cp-row muted small"><span>Organizer: ${esc(e.organizer)}</span></div>` : ""}
      <div class="cp-row muted small"><span>${esc(e.cal.name)} · ${esc(BUSY[e.busy] || "Busy")}</span></div>
      <div class="cp-row cp-acts">${e.join_url ? `<button class="btn primary" data-join="${esc(e.join_url)}">${icon("external")}Join ${/teams\.microsoft/.test(e.join_url) ? "Teams meeting" : /meet\.google/.test(e.join_url) ? "Google Meet" : "online meeting"}</button>` : ""}
        <button class="btn" data-note title="${e.note_page ? "Open the note page of this meeting" : "Start a note page for this meeting in Notes › Meetings; send its action items to Tasks from there"}">${icon("note")}${e.note_page ? "Open meeting note" : "Meeting note"}</button></div>
      ${e.description ? `<div class="cp-desc">${richText(e.description)}</div>` : ""}`;
    document.body.appendChild(pop);
    const r = anchor.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    let x = r.right + 8;
    if (x + w > window.innerWidth - 10) x = Math.max(10, r.left - w - 8);
    const y = Math.max(10, Math.min(r.top, window.innerHeight - h - 10));
    pop.style.left = x + "px"; pop.style.top = y + "px";
    pop.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (ev.target.closest("[data-close]")) return closePop();
      const j = ev.target.closest("[data-join]");
      if (j) return openExternal(j.dataset.join);
      if (ev.target.closest("[data-note]")) { closePop(); return openMeetingNote(e); }
      const k = ev.target.closest("[data-key]");
      if (k) {
        closePop();
        const key = k.dataset.key;
        if (S.issues.some((i) => i.key === key)) { go("issues"); openIssue(key); } else openExternal(jiraUrl(key));
      }
    });
    setTimeout(() => document.addEventListener("click", closePopOutside), 0);
  }
  function closePopOutside(ev) { if (!ev.target.closest(".cal-pop")) closePop(); }
  function closePop() {
    $$(".cal-pop").forEach((p) => p.remove());
    document.removeEventListener("click", closePopOutside);
  }

  // ------------------------------------------------------------------ manage calendars
  const HELP = `<details class="cal-help"><summary>Where do I find the ICS link?</summary>
      <p><b>Outlook / Teams:</b> Outlook on the web › Settings › Calendar › Shared calendars › Publish a calendar ›
      choose the calendar and <i>Can view all details</i> › Publish › copy the <b>ICS</b> link (not the HTML one).</p>
      <p><b>Google:</b> Google Calendar › Settings › your calendar › Integrate calendar › <i>Secret address in iCal format</i>.</p>
      <p class="muted">The link works like a password: anyone who has it can read the calendar. Radar keeps it encrypted on this
      computer and never shows it again. If it leaks, reset it there (Reset links / Reset) and paste the new one here.</p></details>`;

  function manage() {
    const m = $("#modal");
    m.classList.add("cal-modal");
    const draw = () => {
      m.innerHTML = `<h3>Calendars</h3>
        <p class="muted small">Radar only reads these calendars (nothing is written to Outlook or Google). They are fetched when you open
        the Calendar screen and every 15 minutes while it is open.</p>
        <div class="cal-list">${C.cals.length ? C.cals.map((c) => `<div class="cal-li" data-id="${esc(c.id)}">
          <div class="cal-li-top">
            <span class="color-pick">${S.colors.map((k) => `<button class="c-${k} ${c.color === k ? "on" : ""}" data-c="${k}" title="${k}"></button>`).join("")}</span>
            <input class="inline-edit grow" value="${esc(c.name)}" maxlength="60">
            <button class="icon-btn" data-x="hide" title="${c.hidden ? "Show on the screen" : "Hide from the screen"}">${icon(c.hidden ? "x" : "check")}</button>
            <button class="icon-btn" data-x="link" title="Paste a new link">${icon("edit")}</button>
            <button class="icon-btn" data-x="del" title="Remove">${icon("trash")}</button>
          </div>
          <div class="small ${c.last_error ? "cal-err" : "muted"}">${esc(c.host)} · ${c.last_error ? esc(c.last_error) : `${c.count || 0} events · updated ${esc(fmtDateTime(c.last_sync))}`}${c.hidden ? " · hidden" : ""}</div>
          <div class="row-gap cal-relink hidden"><input class="grow" placeholder="New ICS link" autocomplete="off" spellcheck="false"><button class="btn" data-x="save-link">Save</button></div>
        </div>`).join("") : `<div class="muted small">No calendars yet.</div>`}</div>
        <h4 class="cal-add-h">Add a calendar</h4>
        <div class="row-gap"><input id="calName" placeholder="Name (e.g. Outlook, Google)" style="width:170px" maxlength="60">
          <input id="calUrl" class="grow" placeholder="ICS link: https://… or webcal://…" autocomplete="off" spellcheck="false"></div>
        ${HELP}
        <div class="actions"><span class="small grow" id="calMsg"></span><button class="btn ghost" data-x="close">Close</button>
          <button class="btn primary" data-x="add">${icon("plus")}Add</button></div>`;
    };
    draw();
    $("#modalBack").classList.remove("hidden");
    setTimeout(() => { const n = $("#calName"); if (n && !C.cals.length) n.focus(); }, 30);
    const done = () => {
      $("#modalBack").classList.add("hidden");
      m.classList.remove("cal-modal");
      document.removeEventListener("keydown", onKey, true);
      $("#modalBack").onclick = null;
      m.onclick = null; m.onchange = null;
      if (S.view === "calendar") { renderBody(); load(false); }
    };
    const onKey = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); done(); } };
    document.addEventListener("keydown", onKey, true);
    $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") done(); };
    const apply = (r) => { C.cals = r.calendars; S.cfg.calendars = r.calendars; draw(); };
    const patch = (id, body) => api(`/api/calendars/${encodeURIComponent(id)}`, { method: "PATCH", body });
    m.onchange = async (ev) => {
      const row = ev.target.closest(".cal-li");
      if (!row || !ev.target.classList.contains("inline-edit")) return;
      try { apply(await patch(row.dataset.id, { name: ev.target.value })); } catch (e) { fail(e); draw(); }
    };
    m.onclick = async (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      const row = b.closest(".cal-li"), id = row && row.dataset.id;
      const msg = $("#calMsg");
      try {
        if (b.dataset.c && row) apply(await patch(id, { color: b.dataset.c }));
        else if (b.dataset.x === "hide") apply(await patch(id, { hidden: !calOf(id).hidden }));
        else if (b.dataset.x === "link") { $(".cal-relink", row).classList.toggle("hidden"); $(".cal-relink input", row).focus(); }
        else if (b.dataset.x === "save-link") {
          const url = $(".cal-relink input", row).value.trim();
          if (!url) return;
          b.disabled = true; msg.textContent = "Checking the link…"; msg.className = "small grow";
          apply(await patch(id, { url }));
          toast("Calendar link updated");
        } else if (b.dataset.x === "del") {
          const c = calOf(id);
          $("#modalBack").classList.add("hidden");
          const ok = await confirmDialog(`Remove the calendar "${c.name}" from Radar? The calendar itself is not touched.`, "Remove");
          if (ok) C.cals = (await api(`/api/calendars/${encodeURIComponent(id)}`, { method: "DELETE" })).calendars;
          S.cfg.calendars = C.cals;
          $("#modalBack").classList.remove("hidden");
          $("#modalBack").onclick = (e2) => { if (e2.target.id === "modalBack") done(); };
          draw();
        } else if (b.dataset.x === "close") done();
        else if (b.dataset.x === "add") {
          const name = $("#calName").value.trim(), url = $("#calUrl").value.trim();
          if (!url) { msg.textContent = "Paste the ICS link first."; msg.className = "small grow cal-err"; return; }
          b.disabled = true; msg.textContent = "Checking the link…"; msg.className = "small grow";
          const r = await api("/api/calendars", { method: "POST", body: { name: name || (/google/i.test(url) ? "Google" : /office365|outlook|live\.com/i.test(url) ? "Outlook" : "Calendar"), url } });
          apply(r);
          const c = calOf(r.id);
          toast(`${c.name} added · ${c.count} events`);
        }
      } catch (e) {
        const out = $("#calMsg");
        if (out) { out.textContent = e.message; out.className = "small grow cal-err"; }
        $$("button[disabled]", m).forEach((x) => x.disabled = false);
      }
    };
  }

  window.Cal = { show, manage, refresh: () => load(true) };
})();
