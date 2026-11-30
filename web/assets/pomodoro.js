/* Radar pomodoro: the small counter under the menu (every screen) and its settings card.
   Part of the core (loaded with app.js); uses its helpers ($, api, esc, icon, toast, store, go, ...).
   The clock lives on the server (start + pauses): switching screens or reloading does not disturb it. */
"use strict";

(function () {
  const KIND = { focus: "Focus", short_break: "Short break", long_break: "Long break" };
  const RING = 2 * Math.PI * 17;
  const P = {
    session: null, settings: null, today: { count: 0, focus_sec: 0 }, next: null,
    syncedAt: 0, after: null, lastTask: store.get("pomo.lastTask", null),
    busy: false, ending: false, timer: null, key: "", chimes: 0,
  };

  // ---------------------------------------------------------------- helpers
  const isBreak = (s) => s && s.kind !== "focus";
  function remaining() {
    const s = P.session;
    if (!s) return 0;
    return s.state === "running" ? s.remaining_sec - (Date.now() - P.syncedAt) / 1000 : s.remaining_sec;
  }
  function clock(sec) {
    sec = Math.max(0, Math.ceil(sec));
    const m = Math.floor(sec / 60), s = sec % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
  function minutes(min) {
    min = Math.round(min);
    const h = Math.floor(min / 60), r = min % 60;
    return h ? `${h} h${r ? " " + r + " min" : ""}` : `${r} min`;
  }
  const settings = () => P.settings || (S.cfg && S.cfg.pomodoro) || { focus_min: 25, short_min: 5, long_min: 15, long_every: 4, daily_goal: 8 };
  const label = (s) => s.issue_key || s.task_title || "";
  function setAfter(type) {
    P.after = type ? { type, at: Date.now() } : null;
    store.set("pomo.after", P.after);
  }

  // ---------------------------------------------------------------- server
  function apply(r, prev) {
    P.session = r.session || null;
    P.settings = r.settings || P.settings;
    if (P.settings && S.cfg) S.cfg.pomodoro = P.settings;
    P.today = r.today || P.today;
    P.next = r.next || P.next;
    P.syncedAt = Date.now();
    if (P.session && P.after) setAfter(null);
    if (P.session && P.session.kind === "focus") remember(P.session);
    paint();
    const s = P.session;
    const key = s ? `${s.id}:${s.state}:${s.task_id}` : "none";
    if (key !== P.key || r.ended) {
      P.key = key;
      document.dispatchEvent(new CustomEvent("pf:pomodoro", { detail: { session: P.session, prev: prev || null, ended: r.ended || null } }));
    }
  }
  function remember(s) {
    P.lastTask = s.task_id ? { id: s.task_id, title: s.task_title || "" } : null;
    store.set("pomo.lastTask", P.lastTask);
  }
  async function call(path, body) {
    if (P.busy) return null;
    P.busy = true;
    const prev = P.session;
    try {
      const r = await api(path, { method: "POST", body: body || {} });
      apply(r, prev);
      return r;
    } catch (e) { fail(e); sync(); return null; } finally { P.busy = false; }
  }
  async function sync() {
    try { apply(await api("/api/pomodoro"), P.session); } catch (e) { /* offline: keep the last state */ }
  }

  // ---------------------------------------------------------------- actions
  const startFocusRaw = (taskId) => call("/api/pomodoro/start", { kind: "focus", task_id: taskId || null });
  const startBreak = () => call("/api/pomodoro/start", { kind: "break" });
  const pause = () => call("/api/pomodoro/pause");
  const resume = () => call("/api/pomodoro/resume");
  async function stop() {
    const r = await call("/api/pomodoro/finish", {});
    if (r && r.ended) {
      const spent = Math.round((r.ended.actual_sec || 0) / 60);
      toast(`${KIND[r.ended.kind] || "Focus"} saved: ${spent ? minutes(spent) : "<1 min"}${r.ended.completed ? "" : " (partial)"}`);
    }
  }
  async function skip() {
    const s = P.session;
    if (!s) return;
    if (s.kind === "focus") return startBreak();          // a new start closes the running one as partial
    return focusAgain();
  }
  async function focusAgain() {
    const id = P.lastTask && P.lastTask.id;
    const r = await startFocusRaw(id);
    if (!r && id) { P.lastTask = null; await startFocusRaw(null); }  // the card may have been deleted
  }

  // public: ▶ on a card / "Start pomodoro" (taskId null = focus without a task)
  async function start(taskId, title) {
    taskId = taskId || null;
    const s = P.session;
    if (s && s.kind === "focus") {
      if ((s.task_id || null) === taskId) {
        if (s.state === "paused") return resume();
        toast("Focus is already running on this task.");
        return;
      }
      const choice = await switchDialog(s, title);
      if (choice === "switch") return call("/api/pomodoro/switch", { task_id: taskId });
      if (choice !== "restart") return;
    }
    return startFocusRaw(taskId);
  }

  function switchDialog(s, title) {
    return new Promise((resolve) => {
      const left = Math.max(0, remaining());
      const spent = Math.max(0, s.planned_min * 60 - left);
      const m = $("#modal");
      m.innerHTML = `<h3>Switch the current focus to this task?</h3>
        <p>Now: <b>${esc(s.task_title || "Focus without a task")}</b> · ${clock(spent)} spent, ${clock(left)} left.</p>
        <p class="muted small">If you switch, the time spent stays on the old task (partial) and the remaining time runs for <b>${esc(title || "the new task")}</b>.
          If you switch within the first 2 minutes, the whole timer moves to the new task. "Start over" opens a new ${settings().focus_min}-minute focus on the new task.</p>
        <div class="actions"><button class="btn ghost" data-a="cancel">Cancel</button><button class="btn" data-a="restart">Start over</button><button class="btn primary" data-a="switch">Switch to this task</button></div>`;
      $("#modalBack").classList.remove("hidden");
      const done = (v) => { $("#modalBack").classList.add("hidden"); document.removeEventListener("keydown", onKey, true); resolve(v); };
      const onKey = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); done(null); } if (ev.key === "Enter") { ev.preventDefault(); done("switch"); } };
      document.addEventListener("keydown", onKey, true);
      $$("[data-a]", m).forEach((b) => b.onclick = () => done(b.dataset.a === "cancel" ? null : b.dataset.a));
      $("#modalBack").onclick = (ev) => { if (ev.target.id === "modalBack") done(null); };
      setTimeout(() => $('[data-a="switch"]', m).focus(), 30);
    });
  }

  // time is up (the screen's clock reached 00:00, or the server woke the page up)
  async function timeUp() {
    if (P.ending || !P.session || P.session.state !== "running") return;
    P.ending = true;
    const prev = P.session;
    try {
      const r = await api("/api/pomodoro/finish", { method: "POST", body: { auto: true } });
      apply(r, prev);
      if (!r.ended) return;                         // not yet by the server's clock: resynced
      const set = r.settings || settings();
      if (set.sound) chime(set.volume);
      if (set.raise_window) api("/api/focus", { method: "POST", body: { raise: true } }).catch(() => {});
      if (r.ended.kind === "focus") {
        if (set.auto_break) await startBreak(); else { setAfter("break"); paint(); }
      } else if (set.auto_focus) await focusAgain();
      else { setAfter("focus"); paint(); }
    } catch (e) { fail(e); } finally { P.ending = false; }
  }
  window.pfPomoTick = () => { timeUp(); };

  // ---------------------------------------------------------------- sound (made in the page, no file)
  let actx = null;
  function chime(volume) {
    P.chimes++;
    const v = Math.max(0, Math.min(100, Number(volume) || 0)) / 100 * 0.35;
    if (!v) return;
    try {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return;
      actx = actx || new C();
      if (actx.state === "suspended") actx.resume();
      const t0 = actx.currentTime + 0.03;
      [[784, 0], [988, 0.2], [1175, 0.4]].forEach(([f, d]) => {
        const o = actx.createOscillator(), g = actx.createGain();
        o.type = "sine"; o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, t0 + d);
        g.gain.exponentialRampToValueAtTime(v, t0 + d + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.32);
        o.connect(g); g.connect(actx.destination);
        o.start(t0 + d); o.stop(t0 + d + 0.35);
      });
      clearTimeout(chime.t);
      chime.t = setTimeout(() => { if (actx) actx.suspend(); }, 1500);  // no audio work while silent
    } catch (e) { /* no sound device */ }
  }

  // ---------------------------------------------------------------- counter
  function ring(frac) {
    frac = Math.max(0, Math.min(1, frac || 0));
    return `<svg class="pomo-ring" viewBox="0 0 40 40"><circle class="bg" cx="20" cy="20" r="17"/>
      <circle class="fg" cx="20" cy="20" r="17" stroke-dasharray="${RING.toFixed(1)}" stroke-dashoffset="${(RING * (1 - frac)).toFixed(1)}"/></svg>`;
  }
  const btn = (a, ic, title) => `<button class="icon-btn" data-a="${a}" title="${esc(title)}">${icon(ic)}</button>`;
  function todayHtml() {
    const set = settings(), t = P.today || {};
    return `<span class="pomo-today" title="Pomodoros completed today${set.daily_goal ? " / daily goal" : ""} · ${minutes((t.focus_sec || 0) / 60)} focus">${icon("check")}${t.count || 0}${set.daily_goal ? "/" + set.daily_goal : ""}</span>`;
  }

  function paint() {
    const box = $("#pomo");
    if (!box) return;
    const s = P.session, set = settings();
    const after = P.after && Date.now() - P.after.at < 2 * 3600 * 1000 ? P.after : null;
    if (s) {
      const round = s.state === "paused" ? "" : s.kind === "focus" && P.next ? ` · ${Math.min(P.next.done + 1, P.next.every)}/${P.next.every}` : "";
      box.className = `pomo ${isBreak(s) ? "k-break" : "k-focus"} ${s.state === "paused" ? "paused" : ""}`;
      box.innerHTML = `<div class="pomo-main">${ring(0)}
          <div class="pomo-txt"><div class="pomo-kind">${KIND[s.kind] || "Focus"}${round}${s.state === "paused" ? " · paused" : ""}</div>
            <div class="pomo-time"></div></div></div>
        ${s.kind === "focus" ? (s.task_id ? `<button class="pomo-task" data-a="card" title="Open card: ${esc(s.task_title || "")}">${s.issue_key ? `<b>${esc(s.issue_key)}</b> ` : ""}${esc(s.task_title || "")}</button>`
          : `<div class="pomo-task muted">Focus without a task <span class="small">· ▶ on a card links it to a task</span></div>`) : ""}
        <div class="pomo-btns">
          ${s.state === "paused" ? btn("resume", "play", "Resume") : btn("pause", "pause", "Pause")}
          ${btn("skip", "skip", s.kind === "focus" ? "Skip: go to break" : "Skip: back to focus")}
          ${btn("stop", "stop", "Finish (the time so far is saved)")}
          <span class="grow"></span>${todayHtml()}${btn("settings", "settings", "Pomodoro settings")}</div>`;
    } else if (after) {
      const breakNext = after.type === "break";
      const nk = (P.next && P.next.kind) || "short_break";
      const dur = breakNext ? (nk === "long_break" ? set.long_min : set.short_min) : set.focus_min;
      box.className = `pomo ask ${breakNext ? "k-break" : "k-focus"}`;
      box.innerHTML = `<div class="pomo-main">${ring(1)}
          <div class="pomo-txt"><div class="pomo-kind">${breakNext ? "Focus finished" : "Break finished"}</div>
            <div class="pomo-q">${breakNext ? (nk === "long_break" ? "Start a long break?" : "Start a break?") : "Back to focus?"}</div></div></div>
        ${!breakNext && P.lastTask ? `<div class="pomo-task muted">${esc(P.lastTask.title)}</div>` : ""}
        <div class="pomo-btns">
          <button class="btn small-btn primary" data-a="${breakNext ? "break" : "again"}">${icon("play")}${breakNext ? KIND[nk] : "Focus"} ${dur} min</button>
          ${breakNext ? `<button class="btn small-btn ghost" data-a="again" title="Skip the break, start a new focus">Skip</button>` : ""}
          <span class="grow"></span>${btn("dismiss", "x", "Close")}</div>`;
    } else {
      const goal = set.daily_goal || 0, done = (P.today && P.today.count) || 0;
      box.className = "pomo idle";
      box.innerHTML = `<div class="pomo-main">${ring(goal ? done / goal : 0)}
          <div class="pomo-txt"><div class="pomo-kind">Pomodoro</div>
            <div class="pomo-sub">Today ${done}${goal ? "/" + goal : ""} · ${minutes(((P.today && P.today.focus_sec) || 0) / 60)}</div></div></div>
        <div class="pomo-btns">
          <button class="btn small-btn" data-a="focus" title="Starts focus without picking a task. For a task use ▶ on its card">${icon("play")}Focus ${set.focus_min} min</button>
          <span class="grow"></span>${btn("settings", "settings", "Pomodoro settings")}</div>`;
    }
    $$("[data-a]", box).forEach((b) => b.onclick = () => act(b.dataset.a));
    tick();
    clearInterval(P.timer);
    P.timer = s ? setInterval(tick, 1000) : null;
  }

  function act(a) {
    if (a === "pause") pause();
    else if (a === "resume") resume();
    else if (a === "skip") skip();
    else if (a === "stop") stop();
    else if (a === "focus") start(null);
    else if (a === "break") startBreak();
    else if (a === "again") focusAgain();
    else if (a === "dismiss") { setAfter(null); paint(); }
    else if (a === "settings") openSettings();
    else if (a === "card" && P.session && P.session.task_id) showCard(P.session.task_id);
  }

  // every second: only the time, the ring and the title change
  function tick() {
    const s = P.session;
    if (!s) { document.title = "Radar"; return; }
    const left = remaining();
    const el = $("#pomo .pomo-time");
    if (el) el.textContent = clock(left);
    const fg = $("#pomo .pomo-ring .fg");
    if (fg) fg.setAttribute("stroke-dashoffset", (RING * Math.max(0, Math.min(1, left / (s.planned_min * 60)))).toFixed(1));
    const what = s.kind === "focus" && label(s) ? ` — ${label(s)}` : "";
    document.title = `${s.state === "paused" ? "⏸ " : ""}${clock(left)} · ${KIND[s.kind] || "Focus"}${what}`;
    if (s.state === "running" && left <= 0) timeUp();
  }

  function openSettings() {
    go("settings");
    setTimeout(() => {
      const p = $("#sPomoPanel");
      if (!p) return;
      p.scrollIntoView({ block: "start", behavior: "smooth" });
      p.classList.remove("flash"); void p.offsetWidth; p.classList.add("flash");
    }, 50);
  }

  // ---------------------------------------------------------------- settings card (Settings)
  const PRESETS = [
    { id: "classic", name: "Classic", v: { focus_min: 25, short_min: 5, long_min: 15, long_every: 4 } },
    { id: "long", name: "Long focus", v: { focus_min: 50, short_min: 10, long_min: 30, long_every: 3 } },
    { id: "deep", name: "Deep work", v: { focus_min: 90, short_min: 20, long_min: 30, long_every: 2 } },
  ];
  const DURS = [["focus_min", "Focus"], ["short_min", "Short break"], ["long_min", "Long break"]];
  const LIMITS = { focus_min: [1, 180], short_min: [1, 180], long_min: [1, 180], long_every: [1, 12], volume: [0, 100], daily_goal: [0, 50] };
  const ui = { draft: null, custom: false };
  const presetOf = (d) => PRESETS.find((p) => Object.keys(p.v).every((k) => +d[k] === p.v[k]));
  const clamp = (k, v) => { const [lo, hi] = LIMITS[k]; v = Math.round(Number(v)); return isNaN(v) ? null : Math.max(lo, Math.min(hi, v)); };

  function renderSettings() {
    const box = $("#sPomo");
    if (!box) return;
    const d = ui.draft = Object.assign({}, settings());
    const pre = presetOf(d);
    const custom = ui.custom || !pre;
    box.innerHTML = `
      <div class="pp-grid">${PRESETS.map((p) => `<button class="pp ${!custom && pre === p ? "on" : ""}" data-p="${p.id}">
          <b>${p.name}</b><span class="pp-big">${p.v.focus_min}/${p.v.short_min}</span>
          <small>long break ${p.v.long_min} min · every ${p.v.long_every} focus sessions</small></button>`).join("")}
        <button class="pp ${custom ? "on" : ""}" data-p="custom"><b>Custom</b><span class="pp-big">${custom ? `${d.focus_min}/${d.short_min}` : "…"}</span><small>choose the durations yourself</small></button></div>
      <div class="pomo-custom ${custom ? "" : "hidden"}">
        ${DURS.map(([k, name]) => `<div class="pc-row"><span>${name}</span>
          <input type="range" min="5" max="180" step="5" data-r="${k}" value="${d[k]}">
          <input type="number" min="1" max="180" data-k="${k}" value="${d[k]}"><span class="muted small">min</span></div>`).join("")}
        <div class="pc-row"><span>Long break</span><span class="small">every</span>
          <input type="number" min="1" max="12" data-k="long_every" value="${d.long_every}" style="width:64px"><span class="small">focus sessions</span></div>
      </div>
      <div class="pv"><div class="pv-bar" id="pvBar"></div><div class="small" id="pvText"></div></div>
      <div class="pomo-opts">
        <label class="sw"><input type="checkbox" data-k="auto_break" ${d.auto_break ? "checked" : ""}><span>Start breaks automatically<small>Goes to the break without asking when focus ends</small></span></label>
        <label class="sw"><input type="checkbox" data-k="auto_focus" ${d.auto_focus ? "checked" : ""}><span>Start the next focus automatically<small>A new focus on the same task opens when the break ends</small></span></label>
        <label class="sw"><input type="checkbox" data-k="raise_window" ${d.raise_window ? "checked" : ""}><span>Bring the window to the front when time is up<small>Radar comes forward if it is minimised or behind other windows</small></span></label>
        <div class="sw"><label class="sw-in"><input type="checkbox" data-k="sound" ${d.sound ? "checked" : ""}><span>Sound when time is up</span></label>
          <input type="range" min="0" max="100" step="5" data-k="volume" value="${d.volume}" title="Volume" ${d.sound ? "" : "disabled"}>
          <span class="small muted" id="pvVol">${d.volume}%</span>
          <button class="btn small-btn" id="pvListen">${icon("play")}Listen</button></div>
      </div>
      <label class="field inline"><span>Daily goal</span><input type="number" min="0" max="50" data-k="daily_goal" value="${d.daily_goal}" style="width:72px">
        <span class="small">pomodoros</span><small class="muted" id="pvGoal"></small></label>
      <div class="row-gap"><span class="muted small">A running timer uses the new durations from the next round.</span><span class="grow"></span><span class="saved" id="pvSaved">Saved</span></div>`;
    preview();
    $$(".pp", box).forEach((b) => b.onclick = () => {
      if (b.dataset.p === "custom") { ui.custom = true; renderSettings(); return; }
      ui.custom = false;
      Object.assign(ui.draft, PRESETS.find((p) => p.id === b.dataset.p).v);
      save(true);
    });
    $$("[data-r]", box).forEach((r) => r.oninput = () => {
      const k = r.dataset.r;
      $(`[data-k="${k}"]`, box).value = r.value;
      ui.draft[k] = +r.value; preview(); save();
    });
    $$("[data-k]", box).forEach((inp) => {
      const k = inp.dataset.k;
      inp.oninput = inp.onchange = () => {
        if (inp.type === "checkbox") ui.draft[k] = inp.checked;
        else {
          const v = clamp(k, inp.value);
          if (v === null || inp.value === "") return;
          ui.draft[k] = v;
          const r = $(`[data-r="${k}"]`, box); if (r) r.value = v;
        }
        if (k === "sound") $('[data-k="volume"]', box).disabled = !inp.checked;
        preview(); save();
      };
      if (inp.type === "number") inp.onblur = () => { inp.value = ui.draft[k]; };
    });
    $("#pvListen").onclick = () => {
      if (ui.draft.sound) chime(ui.draft.volume);
      else toast("Sound is off; if you turn it on, it plays at this volume.");
    };
  }

  function preview() {
    const d = ui.draft, n = d.long_every;
    const blocks = [];
    for (let i = 1; i <= n; i++) {
      blocks.push(["f", d.focus_min]);
      blocks.push(i < n ? ["s", d.short_min] : ["l", d.long_min]);
    }
    const total = blocks.reduce((s, b) => s + b[1], 0);
    $("#pvBar").innerHTML = blocks.map(([k, m]) => `<i class="pv-${k}" style="flex-grow:${m}" title="${k === "f" ? "Focus" : k === "s" ? "Short break" : "Long break"} ${m} min"></i>`).join("");
    $("#pvText").innerHTML = `${n} focus${n > 1 ? ` + ${n - 1} short break${n > 2 ? "s" : ""}` : ""} + 1 long break ≈ <b>${minutes(total)}</b>
      <span class="muted">(${minutes(d.focus_min * n)} focus)</span>`;
    $("#pvVol").textContent = d.volume + "%";
    $("#pvGoal").textContent = d.daily_goal ? `≈ ${minutes(d.daily_goal * d.focus_min)} focus` : "no goal";
  }

  let saveSeq = 0;
  const saveLater = debounce(() => doSave(), 500);
  function save(now) { if (now) doSave(); else saveLater(); }
  async function doSave() {
    const seq = ++saveSeq;
    try {
      const r = await api("/api/settings", { method: "POST", body: { pomodoro: ui.draft } });
      S.cfg = r.config;
      P.settings = r.config.pomodoro;
      if (seq !== saveSeq) return;
      if (!presetOf(ui.draft) || ui.custom) { const pp = $('#sPomo .pp[data-p="custom"] .pp-big'); if (pp) pp.textContent = `${ui.draft.focus_min}/${ui.draft.short_min}`; }
      else renderSettings();
      flash($("#pvSaved"));
      paint();
    } catch (e) { fail(e); }
  }

  // ---------------------------------------------------------------- boot
  const stored = store.get("pomo.after", null);
  if (stored && Date.now() - stored.at < 2 * 3600 * 1000) P.after = stored;
  document.addEventListener("visibilitychange", () => { if (!document.hidden) sync(); });
  setInterval(() => { if (P.session) sync(); }, 60000);  // stay in step with the server's clock
  paint();
  sync();

  window.Pomo = {
    start, stop, pause, resume, sync, renderSettings,
    session: () => P.session,
    get chimes() { return P.chimes; },
  };
})();
