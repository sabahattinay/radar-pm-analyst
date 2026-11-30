/* Radar quick add: one line that understands dates, times, #project, @tag, !priority, repeats and Jira keys,
   in English and Turkish ("tomorrow 14:00 #DEMO !1", "her pazartesi rapor @bekliyor", "APP-32 test et cuma").
   The parser is pure (also run by tests/quickadd_cases.js with node); the box is loaded on the first Ctrl+Space.
   Nothing here is ever written to Jira. */
"use strict";

(function (root) {
  // ---------------------------------------------------------------- words
  const DAYS = [  // 0 = Monday
    ["monday", "mon", "pazartesi", "pzt"],
    ["tuesday", "tues", "tue", "salı", "sali"],
    ["wednesday", "wed", "çarşamba", "carsamba", "çrş", "crs"],
    ["thursday", "thurs", "thur", "thu", "perşembe", "persembe", "prş", "prs"],
    ["friday", "fri", "cuma"],
    ["saturday", "sat", "cumartesi", "cmt"],
    ["sunday", "sun", "pazar"],
  ];
  const MONTHS = [
    ["january", "jan", "ocak"], ["february", "feb", "şubat", "subat"], ["march", "mar", "mart"],
    ["april", "apr", "nisan"], ["may", "mayıs", "mayis"], ["june", "jun", "haziran"], ["july", "jul", "temmuz"],
    ["august", "aug", "ağustos", "agustos"], ["september", "sept", "sep", "eylül", "eylul"],
    ["october", "oct", "ekim"], ["november", "nov", "kasım", "kasim"], ["december", "dec", "aralık", "aralik"],
  ];
  const byLength = (a, b) => b.length - a.length;
  const DAY_WORDS = DAYS.flat().sort(byLength);
  const MONTH_WORDS = MONTHS.flat().sort(byLength);
  const dayOf = (w) => DAYS.findIndex((x) => x.includes(w));
  const monthOf = (w) => MONTHS.findIndex((x) => x.includes(w));
  const DAY_RE = `(?:${DAY_WORDS.join("|")})`;
  const MONTH_RE = `(?:${MONTH_WORDS.join("|")})`;
  // Turkish suffixes people add: 15'i, cuma'ya, 14:00'te ... are allowed after a word and swallowed
  const SUF = `(?:['’][\\p{L}]{1,4})?`;
  const B = "(?<![\\p{L}\\p{N}_#@!.:/'’-])";
  const E = `${SUF}(?![\\p{L}\\p{N}_])`;

  // ---------------------------------------------------------------- dates
  const pad = (n) => String(n).padStart(2, "0");
  const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const addDays = (d, n) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() + n); return x; };
  const wd = (d) => (d.getDay() + 6) % 7;  // 0 = Monday
  const nextDay = (today, day, allowToday) => { let n = (day - wd(today) + 7) % 7; if (!n && !allowToday) n = 7; return addDays(today, n); };
  function dayMonth(today, d, m, y) {
    if (m < 0 || m > 11 || d < 1 || d > 31) return null;
    let x = new Date(y || today.getFullYear(), m, d);
    if (x.getMonth() !== m) return null;  // 31 February
    if (!y && x < addDays(today, 0)) x = new Date(today.getFullYear() + 1, m, d);  // already passed: next year
    return x;
  }

  // ---------------------------------------------------------------- parser
  // ctx: { today: Date, projects: [{id, name}], tags: [{id, name}], keys: Set of Jira project keys, ignore: Set }
  function parse(text, ctx) {
    ctx = ctx || {};
    const today = ctx.today ? addDays(ctx.today, 0) : addDays(new Date(), 0);
    const ignore = ctx.ignore || new Set();
    const src = String(text || "");
    const low = src.toLocaleLowerCase("tr-TR");
    const taken = new Array(src.length).fill(false);
    const parts = [];
    const out = { due_date: null, due_time: null, priority: null, recur: null, project: null, tags: [], issue_key: null };

    // try a pattern on the lower-case text; fn(match) returns a part or null (null = leave the words alone)
    function scan(pattern, fn) {
      const re = new RegExp(pattern, "giu");
      let m;
      while ((m = re.exec(low))) {
        const start = m.index, end = m.index + m[0].length;
        if (!m[0].length) { re.lastIndex++; continue; }
        if (taken.slice(start, end).some(Boolean)) continue;
        const raw = src.slice(start, end);
        if (ignore.has(raw.toLocaleLowerCase("tr-TR").trim())) continue;
        const p = fn(m);
        if (!p) continue;
        for (let i = start; i < end; i++) taken[i] = true;
        parts.push(Object.assign({ raw, start, end }, p));
      }
    }
    const num = (s, dflt) => (s ? parseInt(s, 10) : dflt);
    const dayList = (s) => [...new Set((s.match(new RegExp(DAY_RE, "giu")) || []).map((w) => dayOf(w.toLocaleLowerCase("tr-TR"))))].sort();

    // repeats (before plain day names: "every mon" is a repeat, not a date)
    scan(`${B}(?:every\\s+(?:weekday|workday|work\\s+day)s?|weekdays|(?:her\\s+)?hafta\\s+içi(?:\\s+her\\s+gün)?|hafta\\s+ici|iş\\s+günleri)${E}`, () => ({ type: "recur", value: "weekdays" }));
    scan(`${B}(?:every\\s+day|everyday|daily|her\\s*gün|hergün|her\\s+gun)${E}`, () => ({ type: "recur", value: "days:1" }));
    scan(`${B}(?:every\\s+(\\d{1,3})\\s+days?|her\\s+(\\d{1,3})\\s+gün(?:de\\s+bir)?)${E}`, (m) => {
      const n = num(m[1] || m[2]);
      return n >= 1 && n <= 365 ? { type: "recur", value: `days:${n}` } : null;
    });
    scan(`${B}(?:every\\s+(\\d{1,2})\\s+weeks?|her\\s+(\\d{1,2})\\s+hafta(?:da\\s+bir)?)${E}`, (m) => {
      const n = num(m[1] || m[2]);
      return n >= 1 && n <= 52 ? { type: "recur", value: n === 1 ? "weekly:?" : `weeks:${n}` } : null;
    });
    scan(`${B}(?:every|her)\\s+${DAY_RE}${SUF}(?:\\s*(?:,|and|ve|&)\\s*${DAY_RE}${SUF})*${E}`, (m) => ({ type: "recur", value: "weekly:" + dayList(m[0]).join(",") }));
    scan(`${B}(?:every\\s+week|weekly|her\\s+hafta)${E}`, () => ({ type: "recur", value: "weekly:?" }));
    scan(`${B}(?:every\\s+month(?:\\s+on)?(?:\\s+the)?(?:\\s+(\\d{1,2})(?:st|nd|rd|th)?)?|monthly|her\\s+ay(?:ın)?(?:\\s+(\\d{1,2})(?:\\.|['’][\\p{L}]{1,3})?)?)${E}`, (m) => {
      const d = num(m[1] || m[2], 0);
      return d >= 0 && d <= 31 ? { type: "recur", value: `monthly:${d || "?"}` } : null;
    });
    scan(`${B}(?:every\\s+year|yearly|annually|her\\s+yıl|her\\s+yil|her\\s+sene)${E}`, () => ({ type: "recur", value: "yearly:?" }));

    // dates
    const date = (d) => (d ? { type: "date", value: ymd(d) } : null);
    scan(`${B}(?:day\\s+after\\s+tomorrow|öbür\\s*gün|obur\\s*gun|yarından\\s+sonra|yarindan\\s+sonra)${E}`, () => date(addDays(today, 2)));
    scan(`${B}(?:today|tod|bugün|bugun)${E}`, () => date(today));
    scan(`${B}(?:tomorrow|tmrw|tmr|yarın|yarin)${E}`, () => date(addDays(today, 1)));
    scan(`${B}(?:next\\s+week|gelecek\\s+hafta|haftaya)${E}`, () => date(nextDay(today, 0, false)));
    scan(`${B}(?:this\\s+weekend|weekend|hafta\\s*sonu)${E}`, () => date(nextDay(today, 5, true)));
    scan(`${B}(?:next\\s+month|gelecek\\s+ay)${E}`, () => date(new Date(today.getFullYear(), today.getMonth() + 1, 1)));
    scan(`${B}(?:in\\s+(\\d{1,3})\\s+(days?|weeks?)|(\\d{1,3})\\s+(gün|hafta)\\s+(?:sonra|içinde))${E}`, (m) => {
      const n = num(m[1] || m[3]), unit = m[2] || m[4];
      return date(addDays(today, /^w|^h/.test(unit) ? n * 7 : n));
    });
    scan(`${B}(?:(?:next|this|bu|gelecek|haftaya)\\s+)?(${DAY_RE})${E}`, (m) => {
      const word = m[1].toLocaleLowerCase("tr-TR");
      return date(nextDay(today, dayOf(word), false));
    });
    scan(`${B}(\\d{1,2})[./](\\d{1,2})(?:[./](\\d{4}))?${E}`, (m) => {
      if (!m[3] && m[1].length < 2 && m[2].length < 2) return null;  // "3.5" is a number; "03.05" / "3.05" a date
      return date(dayMonth(today, num(m[1]), num(m[2]) - 1, num(m[3], 0)));
    });
    scan(`${B}(\\d{1,2})\\s+(${MONTH_RE})(?:\\s+(\\d{4}))?${E}`, (m) => date(dayMonth(today, num(m[1]), monthOf(m[2]), num(m[3], 0))));
    scan(`${B}(${MONTH_RE})\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?${E}`, (m) => date(dayMonth(today, num(m[2]), monthOf(m[1]), num(m[3], 0))));

    // time: 14:00, 9.30 after "saat"/"at", 2pm, "saat 14"
    const time = (h, mi) => (h <= 23 && mi <= 59 ? { type: "time", value: `${pad(h)}:${pad(mi)}` } : null);
    scan(`${B}(?:(?:at|saat)\\s+)?(\\d{1,2})\\s*(am|pm)${E}`, (m) => {
      let h = num(m[1]); if (h < 1 || h > 12) return null;
      if (m[2] === "pm" && h < 12) h += 12; if (m[2] === "am" && h === 12) h = 0;
      return time(h, 0);
    });
    scan(`${B}(?:(?:at|saat)\\s+)?(\\d{1,2}):(\\d{2})${E}`, (m) => time(num(m[1]), num(m[2])));
    scan(`${B}(?:at|saat)\\s+(\\d{1,2})(?:\\.(\\d{2}))?${E}`, (m) => time(num(m[1]), num(m[2], 0)));

    // priority, project, tags
    scan(`${B}(?:!([1-4])|p([1-4]))(?![\\p{L}\\p{N}_])`, (m) => ({ type: "priority", value: num(m[1] || m[2]) }));
    const fold = (s) => String(s || "").toLocaleLowerCase("tr-TR").replace(/[\s_-]+/g, "");
    scan(`#([\\p{L}\\p{N}_.\\-]+)`, (m) => {
      const name = src.slice(m.index + 1, m.index + m[0].length);
      const p = (ctx.projects || []).find((x) => fold(x.name) === fold(name));
      return { type: "project", value: p ? { id: p.id, name: p.name } : { id: null, name } };
    });
    scan(`(?<![\\p{L}\\p{N}_.])@([\\p{L}\\p{N}_.\\-]+)`, (m) => {
      const name = src.slice(m.index + 1, m.index + m[0].length);
      const t = (ctx.tags || []).find((x) => fold(x.name) === fold(name));
      return { type: "tag", value: t ? { id: t.id, name: t.name } : { id: null, name } };
    });

    // Jira key of a known project: links the card, the words stay in the title
    const keyRe = /(?<![\p{L}\p{N}_])([A-Za-z][A-Za-z0-9_]{1,14})-(\d{1,7})(?![\p{L}\p{N}_])/gu;
    let km;
    const known = ctx.keys && ctx.keys.size ? ctx.keys : new Set(["DEMO", "APP"]);
    while ((km = keyRe.exec(src))) {
      if (known.has(km[1].toUpperCase()) && !ignore.has(km[0].toLowerCase())) {
        out.issue_key = `${km[1].toUpperCase()}-${km[2]}`;
        parts.push({ type: "key", value: out.issue_key, raw: km[0], start: km.index, end: km.index + km[0].length, keep: true });
        break;
      }
    }

    // fill the result; the first of each kind wins (later ones stay in the title)
    parts.sort((a, b) => a.start - b.start);
    const used = [];
    for (const p of parts) {
      if (p.type === "date" && !out.due_date) out.due_date = p.value;
      else if (p.type === "time" && !out.due_time) out.due_time = p.value;
      else if (p.type === "priority" && out.priority == null) out.priority = p.value;
      else if (p.type === "recur" && !out.recur) out.recur = p.value;
      else if (p.type === "project" && !out.project) out.project = p.value;
      else if (p.type === "tag") { if (!out.tags.some((t) => fold(t.name) === fold(p.value.name))) out.tags.push(p.value); }
      else if (p.type !== "key") { for (let i = p.start; i < p.end; i++) taken[i] = false; continue; }
      used.push(p);
    }
    // repeats that need a day from the date: "every week" / "every month" / "every year"
    if (out.recur && out.recur.includes("?")) {
      const base = out.due_date ? new Date(+out.due_date.slice(0, 4), +out.due_date.slice(5, 7) - 1, +out.due_date.slice(8, 10)) : today;
      if (out.recur === "weekly:?") out.recur = `weekly:${wd(base)}`;
      else if (out.recur === "monthly:?") out.recur = `monthly:${base.getDate()}`;
      else if (out.recur === "yearly:?") out.recur = `yearly:${pad(base.getMonth() + 1)}-${pad(base.getDate())}`;
    }
    // the title: the text without the understood words (a Jira key stays)
    let title = "";
    for (let i = 0; i < src.length; i++) title += taken[i] ? " " : src[i];
    title = title.replace(/\s+/g, " ").replace(/\s+([,.;:!?])/g, "$1").replace(/^[\s,;:–-]+|[\s,;:–-]+$/g, "").trim();
    out.title = title;
    out.parts = used.map((p) => ({ type: p.type, value: p.value, raw: p.raw, start: p.start, end: p.end }));
    return out;
  }

  // ---------------------------------------------------------------- labels (shared with the Tasks screen)
  const DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MON_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const ord = (n) => n + (n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th");
  function recurLabel(rule) {
    if (!rule) return "";
    const [kind, arg] = rule.split(":");
    if (kind === "days") return +arg === 1 ? "Every day" : `Every ${arg} days`;
    if (kind === "weekdays") return "Every weekday";
    if (kind === "weekly") return "Every " + arg.split(",").map((d) => DAY_SHORT[+d]).join(", ");
    if (kind === "weeks") return `Every ${arg} weeks`;
    if (kind === "monthly") return `Every month on the ${ord(+arg)}`;
    if (kind === "yearly") { const [m, d] = arg.split("-"); return `Every year on ${+d} ${MON_SHORT[+m - 1]}`; }
    return rule;
  }

  const api = { parse, recurLabel, ymd, addDays };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.QuickAdd = api;
})(typeof window !== "undefined" ? window : globalThis);

// ------------------------------------------------------------------ the box (page only)
(function () {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const QA = window.QuickAdd;
  const PRIO = { 1: "c-red", 2: "c-orange", 3: "c-blue" };
  let box = null, ignore = new Set(), opts = {}, busy = false, projectsCache = null;

  async function projects() {
    if (window.Tasks && window.Tasks.projects) { const p = window.Tasks.projects(); if (p) return p; }
    if (!projectsCache) projectsCache = (await api("/api/projects")).projects;
    return projectsCache;
  }
  function jiraKeys() { return new Set(S.issues.map((i) => i.project).filter(Boolean)); }

  function ctx(list) {
    return { today: new Date(), projects: (list || []).filter((p) => !p.archived), tags: S.tags, keys: jiraKeys(), ignore };
  }

  function chip(p) {
    const today = QA.ymd(new Date());
    let text = "", cls = "c-blue", ic = "";
    if (p.type === "date") { text = dueText(p.value, today); ic = "clock"; cls = p.value < today ? "c-red" : p.value === today ? "c-green" : "c-purple"; }
    else if (p.type === "time") { text = p.value; ic = "clock"; cls = "c-purple"; }
    else if (p.type === "recur") { text = QA.recurLabel(p.value.includes("?") ? null : p.value) || "Repeats"; ic = "refresh"; cls = "c-teal"; }
    else if (p.type === "priority") { text = `Priority ${p.value}`; ic = "alert"; cls = PRIO[p.value] || "c-gray"; }
    else if (p.type === "project") { text = (p.value.id ? "" : "New project: ") + p.value.name; ic = "folder"; cls = "c-blue"; }
    else if (p.type === "tag") { text = (p.value.id ? "" : "New tag: ") + p.value.name; ic = "tag"; cls = "c-gray"; }
    else if (p.type === "key") { text = p.value; ic = "external"; cls = "c-blue"; }
    return `<button class="badge ${cls} qa-chip" data-raw="${esc(p.raw.toLocaleLowerCase("tr-TR").trim())}" title="Understood from “${esc(p.raw.trim())}”. Click to keep it as plain text.">${icon(ic)}${esc(text)}<span class="qa-x">×</span></button>`;
  }
  function dueText(d, today) {
    const t = new Date(+today.slice(0, 4), +today.slice(5, 7) - 1, +today.slice(8, 10));
    const x = new Date(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10));
    const n = Math.round((x - t) / 86400000);
    if (n === 0) return "Today";
    if (n === 1) return "Tomorrow";
    if (n === -1) return "Yesterday";
    const names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    if (n > 1 && n < 7) return names[x.getDay()];
    return `${x.getDate()} ${months[x.getMonth()]}${x.getFullYear() !== t.getFullYear() ? " " + x.getFullYear() : ""}`;
  }

  // create the task from a parsed line (also used by the inline boxes of the Tasks screen)
  async function submit(text, o) {
    o = o || {};
    const list = await projects();
    const r = QA.parse(text, Object.assign(ctx(list), { ignore: o.ignore || new Set() }));
    let title = r.title;
    if (r.issue_key && (!title || title.toUpperCase() === r.issue_key)) {
      const i = S.issues.find((x) => x.key === r.issue_key);
      title = (i && i.summary) || r.issue_key;
    }
    if (!title) throw new Error("Write what the task is (the date, project and tags were understood).");
    const body = { title, position: 0 };
    if (r.due_date || o.due_date) body.due_date = r.due_date || o.due_date;
    if (r.due_time) body.due_time = r.due_time;
    if (r.priority) body.priority = r.priority;
    if (r.recur) body.recur = r.recur;
    if (r.issue_key) body.issue_key = r.issue_key;
    const pid = r.project ? r.project.id : (o.project_id || null);
    if (pid) body.project_id = pid;
    const tagIds = r.tags.filter((t) => t.id).map((t) => t.id);
    if (tagIds.length) body.tags = tagIds;
    let res = await api("/api/tasks", { method: "POST", body });
    // a new #project / @tag is made only after the task exists (a refused task leaves nothing behind)
    const newTags = r.tags.filter((t) => !t.id);
    if ((r.project && !r.project.id) || newTags.length) {
      const fix = {};
      if (r.project && !r.project.id) {
        const pr = await api("/api/projects", { method: "POST", body: { name: r.project.name, color: S.colors[list.length % S.colors.length] } });
        fix.project_id = pr.id; projectsCache = pr.projects;
        if (window.Tasks && window.Tasks.setProjects) window.Tasks.setProjects(pr.projects);
      }
      for (const t of newTags) {
        const tr = await api("/api/tags", { method: "POST", body: { name: t.name, color: S.colors[S.tags.length % S.colors.length] } });
        S.tags = tr.tags; tagIds.push(tr.id);
      }
      if (newTags.length) fix.tags = tagIds;
      res = Object.assign(res, await api(`/api/tasks/${res.task.id}`, { method: "PATCH", body: fix }));
    }
    if (typeof issuesStale === "function" && r.issue_key) issuesStale([r.issue_key]);
    if (typeof res.open_count === "number") { S.tasksOpen = res.open_count; renderNav(); }
    if (window.Tasks && window.Tasks.added) window.Tasks.added(res.task, res);
    return res.task;
  }

  function paint() {
    const inp = $("#qaIn", box);
    projects().then((list) => {
      const r = QA.parse(inp.value, ctx(list));
      const where = r.project ? "" : (opts.project_id ? "" : "Inbox");
      $("#qaChips", box).innerHTML = r.parts.map(chip).join("")
        + (where && inp.value.trim() ? `<span class="badge c-gray qa-where">${icon("archive")}${where}</span>` : "")
        + (opts.due_date && !r.due_date && inp.value.trim() ? `<span class="badge c-green">${icon("clock")}${dueText(opts.due_date, QA.ymd(new Date()))}</span>` : "");
      $$(".qa-chip", box).forEach((b) => b.onmousedown = (ev) => { ev.preventDefault(); ignore.add(b.dataset.raw); paint(); });
    }).catch(() => {});
  }

  function close() {
    if (!box) return;
    box.classList.add("hidden");
    document.removeEventListener("keydown", onKey, true);
    if (opts.restore && document.contains(opts.restore)) opts.restore.focus();
  }
  function onKey(ev) {
    if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); }
  }

  async function add(keepOpen) {
    const inp = $("#qaIn", box);
    if (busy || !inp.value.trim()) return;
    busy = true;
    try {
      const t = await submit(inp.value, { ignore, project_id: opts.project_id, due_date: opts.due_date });
      inp.value = ""; ignore = new Set(); paint();
      toastAction(`Added${t.project_id ? "" : " to Inbox"}: ${t.title.slice(0, 60)}`, "Open", () => openCard(t.id));
      if (!keepOpen) close();
    } catch (e) {
      if (e.status === 409 && e.data && e.data.task_id) {
        toastAction(e.message, "Open card", () => openCard(e.data.task_id));
      } else fail(e);
    } finally { busy = false; }
  }
  function openCard(id) {
    go("tasks");
    loadTasks().then((Tk) => Tk.reveal(id)).catch(fail);
  }

  function open(o) {
    opts = Object.assign({}, o || {});
    opts.restore = document.activeElement;
    if (!box) {
      box = document.createElement("div");
      box.className = "qa-back hidden";
      box.innerHTML = `<div class="qa" role="dialog" aria-label="Quick add">
          <div class="qa-row">${icon("plus")}<input id="qaIn" autocomplete="off" spellcheck="false" placeholder="e.g. Call Alex tomorrow 14:00 #DEMO @waiting !1"></div>
          <div class="qa-chips" id="qaChips"></div>
          <div class="qa-foot"><span class="muted small">Dates: <b>today</b>, <b>tomorrow</b>/<b>yarın</b>, <b>fri</b>/<b>cuma</b>, <b>5 dec</b>, <b>14:00</b> · <b>#project</b> · <b>@tag</b> · <b>!1</b>–<b>!4</b> · <b>every mon</b>/<b>her pzt</b> · <b>APP-32</b> links the issue. Without a #project it goes to the <b>Inbox</b>.</span>
            <span class="grow"></span><span class="qa-keys"><kbd>Enter</kbd> add · <kbd>Ctrl</kbd>+<kbd>Enter</kbd> add another · <kbd>Esc</kbd></span></div>
        </div>`;
      document.body.appendChild(box);
      box.onmousedown = (ev) => { if (ev.target === box) { ev.preventDefault(); close(); } };
      const inp = $("#qaIn", box);
      inp.oninput = paint;
      inp.onkeydown = (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); add(ev.ctrlKey || ev.shiftKey); }
      };
    }
    ignore = new Set();
    projectsCache = null;
    const inp = $("#qaIn", box);
    inp.value = opts.text || "";
    box.classList.remove("hidden");
    document.addEventListener("keydown", onKey, true);
    paint();
    setTimeout(() => { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }, 0);
  }

  Object.assign(QA, { open, close, submit, dueText, chipHtml: chip });
})();
