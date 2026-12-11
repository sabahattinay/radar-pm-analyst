// Code trace ("where is it in the code?") and code check notes (0.60.0).
// Reads local git clones through the server (read-only); notes are the analyst's own data, kept per package issue.
(function () {
  "use strict";
  const VERDICTS = [["unknown", "Not checked"], ["present", "In code"], ["partial", "Partly"], ["missing", "Not in code"]];
  const VCLS = { present: "ok", partial: "warn", missing: "bad", unknown: "" };
  const NOTE_MAX = 1500;
  let fetchTimer = null;

  const repos = () => (S.cfg && S.cfg.code_repos) || [];
  const shortRef = (b) => b.replace(/^feature\//, "");

  // per repo that has commits for the key: every configured branch, present (with count) or absent
  function whereHtml(counts, repoList) {
    const parts = [];
    for (const r of repoList) {
      const seen = r.branches.filter((b) => counts[`${r.name}/${b.name}`]);
      if (!seen.length) continue;
      const chips = r.branches.filter((b) => !b.missing).map((b) => {
        const n = counts[`${r.name}/${b.name}`];
        return n ? `<span class="cchip on" title="${n} commit${n === 1 ? "" : "s"} on ${esc(b.name)}">${esc(shortRef(b.name))}<b>${n}</b></span>`
          : `<span class="cchip off" title="No commit naming this key on ${esc(b.name)}">${esc(shortRef(b.name))}</span>`;
      }).join("");
      parts.push(`<div class="crepo"><span class="crepo-n">${esc(r.name)}</span>${chips}</div>`);
    }
    return parts.join("") || `<span class="muted small">No commits found</span>`;
  }

  function fetchLine(data) {
    const f = data.fetch || {};
    const last = (data.repos || []).filter((r) => r.last_fetch).map((r) => `${r.name} ${fmtDateTime(r.last_fetch)}`).join(" · ");
    const errs = (data.repos || []).filter((r) => r.error).map((r) => `${r.name}: ${r.error}`);
    return `<span class="muted small" title="${esc(errs.join("\n"))}">${f.running ? "Fetching…" : last ? "Last fetch: " + esc(last) : "Never fetched"}${errs.length ? ` · <span style="color:var(--bad)">${errs.length} repo error${errs.length === 1 ? "" : "s"}</span>` : ""}</span>`;
  }

  async function startFetch(after) {
    try {
      const r = await api("/api/code/fetch", { method: "POST", body: {} });
      toast(r.started ? "Fetching from the remotes (git fetch)…" : "A fetch is already running");
      clearInterval(fetchTimer);
      fetchTimer = setInterval(async () => {
        try {
          const s = (await api("/api/code/fetch")).fetch;
          if (s.running) return;
          clearInterval(fetchTimer);
          toast(s.errors && s.errors.length ? "Fetch finished with errors: " + s.errors.join("; ") : "Fetch finished", !!(s.errors && s.errors.length));
          if (after) after();
        } catch (e) { clearInterval(fetchTimer); fail(e); }
      }, 2000);
    } catch (e) { fail(e); }
  }

  function agentPrompt(p) {
    return `Do a code check for the Radar package "${p.name}" (package_id ${p.id}): read it with code_check_read, `
      + `then for each issue use code_trace, read the code in the repo folder it gives (read-only), and record `
      + `code_check_write with a verdict and a compact note (what changed, how it works, where, what to test).`;
  }

  function noRepos(box) {
    box.innerHTML = `<div class="empty"><h3>No code repositories yet</h3><div>Add the folders of your local git clones in <b>Settings › Code trace</b>. Radar only reads them (git log); nothing is written.</div><button class="btn" id="cGoSet" style="margin-top:10px">${icon("settings")}Open settings</button></div>`;
    $("#cGoSet", box).onclick = () => { go("settings"); setTimeout(() => { const el = $("#sCodePanel"); if (el) el.scrollIntoView({ block: "start" }); }, 50); };
  }

  // ------------------------------------------------------------ package screen › Code check tab
  async function packageView(p, box) {
    if (!repos().length) return noRepos(box);
    const seq = (box._seq = (box._seq || 0) + 1);
    let data;
    try { data = await api(`/api/code/package/${p.id}`); } catch (e) { box.textContent = e.message; return; }
    if (seq !== box._seq || !box.isConnected) return;
    const byKey = new Map(S.issues.map((i) => [i.key, i]));
    const keys = (pkgById(p.id) || p).keys || Object.keys(data.keys);
    const list = keys.length ? keys : Object.keys(data.keys);
    const checks = data.checks || {};
    const done = list.filter((k) => checks[k] && checks[k].verdict !== "unknown").length;
    const st = data.status || { targets: {}, in_target: {}, missing: [] };
    // repos worth a target: the ones holding commits of the package's issues (all repos when none does yet)
    const used = (data.repos || []).filter((r) => list.some((k) => Object.keys(data.keys[k] || {}).some((rb) => rb.startsWith(r.name + "/")) || ((data.releases || {})[k] || {})[r.name]));
    const tRepos = used.length ? used : (data.repos || []);
    box.innerHTML = `
      <div class="toolbar code-bar">
        <span><b>${done}</b> / ${list.length} checked</span>
        ${fetchLine(data)}
        <span class="grow"></span>
        <button class="btn" id="cCompare" title="What one branch holds that another does not, per Jira issue (e.g. develop vs master): no AI needed">${icon("list")}Compare branches</button>
        <button class="btn" id="cPrompt" title="Copies a ready instruction for your AI agent (Radar bridge): it checks every issue and writes the notes here">${icon("note")}Copy prompt for AI</button>
        <button class="btn" id="cFetch" title="Runs git fetch in every repo (reads from the remote; writes nothing to it)">${icon("refresh")}Fetch</button>
      </div>
      <div class="code-target">
        <span class="muted small">Target release</span>
        ${tRepos.map((r) => `<label class="ctg" data-repo="${esc(r.name)}"><span>${esc(r.name)}</span><select class="cTarget"><option value="">— none —</option>${st.targets[r.name] ? `<option value="${esc(st.targets[r.name])}" selected>${esc(st.targets[r.name])}</option>` : ""}</select></label>`).join("")}
        ${Object.keys(st.targets).length ? (st.missing.length ? `<span class="ctg-warn">${icon("alert")}${st.missing.length} issue${st.missing.length === 1 ? "" : "s"} not in the target</span>` : `<span class="ctg-ok">${icon("check")}All issues with commits are in the target</span>`) : ""}
      </div>
      <div class="muted small" style="margin:0 0 8px">An issue is found by its key in the commit message, by a merge that names the key (e.g. "Merge feature/DEMO-123"), or by a commit you linked by hand (Compare branches › Link). Last ${data.days} days. A hint, not proof.</div>
      <div class="table-wrap"><table class="grid code-grid"><thead><tr><th>Key</th><th>Summary</th><th>Where in the code</th><th>Releases</th><th>Verdict</th><th>Note</th></tr></thead><tbody>
      ${list.map((k) => {
        const i = byKey.get(k) || {};
        const c = checks[k] || { verdict: "unknown", note: "" };
        const miss = st.missing.includes(k);
        return `<tr data-k="${esc(k)}" class="${miss ? "cmiss" : ""}">
          <td class="k"><a href="#" class="cOpen">${esc(k)}</a>${miss ? `<div class="ctg-warn small" title="Has commits, but none on the package's target release">not in target</div>` : ""}</td>
          <td class="csum">${esc(i.summary || "")}</td>
          <td>${whereHtml(data.keys[k] || {}, data.repos || [])}</td>
          <td>${relHtml((data.releases || {})[k] || {}, st, k)}</td>
          <td><select class="cVerdict ${VCLS[c.verdict] || ""}">${VERDICTS.map(([v, l]) => `<option value="${v}" ${c.verdict === v ? "selected" : ""}>${l}</option>`).join("")}</select></td>
          <td class="cnote">${noteCell(c)}</td></tr>`;
      }).join("")}
      </tbody></table></div>`;
    $("#cFetch", box).onclick = () => startFetch(() => packageView(p, box));
    $("#cCompare", box).onclick = () => openCompare({ keys: list, pkg: p.name });
    $$(".ctg", box).forEach((lab) => {
      const repo = lab.dataset.repo;
      const sel = $("select", lab);
      let loaded = false;
      const load = async () => {
        if (loaded) return;
        loaded = true;
        try {
          const r = await api("/api/code/refs?repo=" + encodeURIComponent(repo));
          const cur = st.targets[repo] || "";
          sel.innerHTML = `<option value="">— none —</option>`
            + (r.releases.length ? `<optgroup label="Releases (newest first)">${r.releases.map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>` : "")
            + `<optgroup label="Branches">${r.branches.map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>`
            + (cur && !r.releases.includes(cur) && !r.branches.includes(cur) ? `<option selected>${esc(cur)}</option>` : "");
        } catch (e) { fail(e); }
      };
      sel.onfocus = load; sel.onmousedown = load;
      sel.onchange = async () => {
        try { await api(`/api/code/package/${p.id}/target`, { method: "PUT", body: { repo, ref: sel.value } }); toast(sel.value ? `${repo}: target ${sel.value}` : `${repo}: no target`); }
        catch (e) { fail(e); }
        packageView(p, box);
      };
    });
    $("#cPrompt", box).onclick = () => navigator.clipboard.writeText(agentPrompt(p)).then(() => toast("Prompt copied: paste it to your AI agent"), fail);
    $$("tr[data-k]", box).forEach((tr) => {
      const k = tr.dataset.k;
      $(".cOpen", tr).onclick = (ev) => { ev.preventDefault(); openIssue(k); };
      $(".cVerdict", tr).onchange = (ev) => save(p, k, { verdict: ev.target.value }, () => packageView(p, box));
      bindNote(tr, p, k, checks[k] || { note: "" }, () => packageView(p, box));
    });
  }

  function relHtml(rel, st, k) {
    const repos = Object.keys(rel);
    const inT = (st.in_target || {})[k] || {};
    const parts = repos.map((r) => {
      const names = rel[r];
      const t = st.targets[r];
      const mark = t ? (inT[r] ? `<span class="cchip on" title="In the target ${esc(t)}">✓ ${esc(shortRel(t))}</span>` : `<span class="cchip miss" title="Not in the target ${esc(t)}">✗ ${esc(shortRel(t))}</span>`) : "";
      return `<div class="crepo"><span class="crepo-n">${esc(r)}</span>${mark}${names.slice(0, 2).map((n) => n === t ? "" : `<span class="cchip rel" title="${esc(n)}">${esc(shortRel(n))}</span>`).join("")}${names.length > 2 ? `<span class="muted small" title="${esc(names.join(", "))}">+${names.length - 2}</span>` : ""}</div>`;
    });
    Object.entries(inT).forEach(([r, v]) => { if (!rel[r] && !v) parts.push(`<div class="crepo"><span class="crepo-n">${esc(r)}</span><span class="cchip miss">✗ ${esc(shortRel(st.targets[r]))}</span></div>`); });
    return parts.join("") || `<span class="muted small">In no release yet</span>`;
  }
  const FIT = { match: ["c-green", "fits the issue", "The commits do what the Jira issue asks"],
    partial: ["c-orange", "partly", "Part of the issue, or mixed with other work"],
    mismatch: ["c-red", "doesn't fit", "The commits look like other work: the key in the message is probably wrong"],
    unclear: ["c-gray", "unclear", "The AI could not tell (no description, version bumps only ...)"] };
  const fitBadge = (f) => FIT[f] ? `<span class="badge ${FIT[f][0]}" title="AI fit check: ${FIT[f][2]}">${FIT[f][1]}</span>` : "";
  const shortRel = (n) => String(n || "").replace(/^release\//, "");

  const live = { cmp: null };  // refresh of the open Compare window, run when the AI bridge writes

  // ------------------------------------------------------------ Compare branches (the Code screen; also from the package tab and Settings)
  // The Code screen (left menu). From a package it opens with "Only <package>" ready: openCompare({keys, pkg}).
  function openCompare(opts = {}) {
    S.codeOpts = opts;
    go("code");
  }

  async function screen(box) {
    if (!repos().length) { box._cmp = false; return noRepos(box); }
    const opts = S.codeOpts;
    S.codeOpts = null;
    if (box._cmp && !opts) { if (live.cmp) live.cmp(); return; }  // coming back: keep the result, refresh quietly
    box._cmp = true;
    return compare(box, opts || {});
  }

  async function compare(m, opts = {}) {
    const st = { repo: store.get("cmp.repo", repos()[0].name), base: store.get("cmp.base", "master"), target: store.get("cmp.target", "develop"), only: !!opts.keys };
    if (!repos().some((r) => r.name === st.repo)) st.repo = repos()[0].name;
    m.innerHTML = `<div class="row-gap cmp-bar">
        <select id="cmpRepo">${repos().map((r) => `<option ${r.name === st.repo ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select>
        <span class="muted small">What</span><select id="cmpTarget"></select>
        <span class="muted small">has that</span><select id="cmpBase"></select>
        <span class="muted small">does not</span>
        ${opts.keys ? `<label class="row-gap small"><input type="checkbox" id="cmpOnly" ${st.only ? "checked" : ""}>Only ${esc(opts.pkg || "this package")}</label>` : ""}
        <label class="row-gap small" title="Issues whose commits the AI found not to fit the Jira issue, only partly, or could not tell"><input type="checkbox" id="cmpCheck">Only to check</label>
        <span class="grow"></span>
        <button class="btn" id="cmpPrompt" title="Copies an instruction for your AI agent (Radar bridge): it reads each issue's commits and writes one line per issue here">${icon("note")}Copy prompt for AI</button>
        <button class="btn primary" id="cmpRun">${icon("search")}Compare</button>
      </div>
      <div id="cmpPresets" class="cmp-presets"></div>
      <div id="cmpOut" class="cmp-out"><div class="muted small pad">Choose the branches and press Compare.</div></div>`;
    const fill = async () => {
      st.repo = $("#cmpRepo").value;
      try {
        const r = await api("/api/code/refs?repo=" + encodeURIComponent(st.repo));
        const all = [...r.branches, ...r.releases];
        const opt = (cur) => `<optgroup label="Branches">${r.branches.map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>`
          + (r.releases.length ? `<optgroup label="Releases (newest first)">${r.releases.map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>` : "");
        if (!all.includes(st.target)) st.target = r.branches.includes("develop") ? "develop" : all[0];
        if (!all.includes(st.base)) st.base = r.branches.includes("master") ? "master" : all[1] || all[0];
        $("#cmpTarget").innerHTML = opt(st.target);
        $("#cmpBase").innerHTML = opt(st.base);
        presets(r.branches);
      } catch (e) { fail(e); }
    };
    // one-click pairs for the lines the team runs (only those whose branches this repo has)
    const presets = (have) => {
      const pick = (...names) => names.find((n) => have.includes(n));
      const aDev = pick("partner-develop", "develop-partner"), aMaster = pick("partner-master"), j21a = pick("feature/next-partner"), j21 = pick("feature/next");
      const list = [
        ["Main", "develop", "master", "Main: what develop has that master does not"],
        ["Partner", aDev, aMaster, "Partner: what its develop has that its master does not"],
        ["Main → Partner", "develop", aDev, "Main develop work that the Partner develop line does not have yet"],
        ["Partner next", j21a, aMaster, "The Partner next line against the Partner master"],
        ["Next", j21, "master", "The next line against master"],
      ].filter(([, t, b]) => t && b && have.includes(t) && have.includes(b));
      const cur = [$("#cmpTarget").value || st.target, $("#cmpBase").value || st.base];
      $("#cmpPresets").innerHTML = list.length < 2 ? "" : `<span class="muted small">Quick:</span><span class="chips">` + list.map(([l, t, b, tip]) =>
        `<button class="${t === cur[0] && b === cur[1] ? "active" : ""}" data-t="${esc(t)}" data-b="${esc(b)}" title="${esc(tip)} (${esc(t)} vs ${esc(b)})">${esc(l)}</button>`).join("") + `</span>`;
      $$("#cmpPresets button").forEach((c) => c.onclick = () => { $("#cmpTarget").value = c.dataset.t; $("#cmpBase").value = c.dataset.b; presets(have); run(); });
    };
    $("#cmpRepo").onchange = fill;
    $("#cmpRun").onclick = () => run();
    $("#cmpPrompt").onclick = () => {
      const t = $("#cmpTarget").value, b = $("#cmpBase").value;
      const only = st.only && opts.keys ? ` Only these issues: ${opts.keys.join(", ")}.` : "";
      const text = `In Radar, call code_compare with repo "${st.repo}", base "${b}", target "${t}". `
        + `For every issue in not_moved, partly and base_only that has no line yet (or line_stale): call code_issue_detail, read ALL its commits `
        + `in the repo folder (read-only) and compare them with the Jira summary and description. Write one short line per issue `
        + `with code_lines_write: what came with it in business terms, plus the fit check (match / partial / mismatch / unclear; `
        + `for mismatch the issue it probably belongs to in fit_key, and why in the line). Do not trust the key in the commit message.${only} `
        + `For the commits without a Jira key, record the issue each belongs to with code_link_suggest when you have good reason. `
        + `Then reply with a short summary: what looks ready to move to ${b}, what looks unfinished or risky, and which keys look wrong.`;
      navigator.clipboard.writeText(text).then(() => toast("Prompt copied: paste it to your AI agent. The lines show up here as it writes them."), fail);
    };
    if ($("#cmpOnly")) $("#cmpOnly").onchange = (ev) => { st.only = ev.target.checked; if (st.data) paint(); };
    $("#cmpCheck").onchange = (ev) => { st.check = ev.target.checked; if (st.data) paint(); };
    const run = async (quiet) => {
      if (!quiet) {
        st.base = $("#cmpBase").value; st.target = $("#cmpTarget").value;
        store.set("cmp.repo", st.repo); store.set("cmp.base", st.base); store.set("cmp.target", st.target);
        $("#cmpOut").innerHTML = `<div class="muted small pad">Comparing ${esc(st.target)} with ${esc(st.base)}…</div>`;
      }
      const seq = (st.seq = (st.seq || 0) + 1);
      try {
        const d = await api(`/api/code/compare?repo=${encodeURIComponent(st.repo)}&base=${encodeURIComponent(st.base)}&target=${encodeURIComponent(st.target)}`);
        if (seq !== st.seq || live.cmp !== refresh || !m.isConnected) return;
        st.data = d;
        const out = $("#cmpOut"), top = out.scrollTop, open = new Set($$("details[open]", out).map((x) => x.dataset.id || ""));
        paint();
        if (quiet) { $$("details", out).forEach((x) => { if (open.has(x.dataset.id || "")) x.open = true; }); out.scrollTop = top; }
      } catch (e) { if (!quiet) $("#cmpOut").innerHTML = `<div class="pad" style="color:var(--bad)">${esc(e.message)}</div>`; }
    };
    const refresh = () => { if (st.data && !$(".cmp-line-ed", $("#cmpOut"))) run(true); };  // the AI wrote lines
    live.cmp = refresh;
    const TOCHECK = ["mismatch", "partial", "unclear"];
    const keep = (g) => (!st.only || !opts.keys || opts.keys.includes(g.key)) && (!st.check || TOCHECK.includes(g.fit));
    const fitHtml = (g) => !g.fit ? "" : `<div class="cmp-fit">${fitBadge(g.fit)}${g.fit === "mismatch" && g.fit_key ? ` probably <a href="#" class="gs-k cmpOpen" data-k="${esc(g.fit_key)}">${esc(g.fit_key)}</a>` : ""}</div>`;
    const lineHtml = (g) => g.line
      ? `<div class="cmp-line" title="Click to edit">${g.line_by === "agent" ? `<span class="badge c-purple">AI</span> ` : ""}${esc(g.line)}${g.line_stale ? ` <span class="badge c-orange" title="Commits came after this line was written">new commits since</span>` : ""}</div>`
      : `<div class="cmp-line cmp-add" title="Write one line yourself, or let the AI do it (Copy prompt for AI)">+ one-line summary</div>`;
    const issueRow = (g) => `<div class="cmp-row" data-k="${esc(g.key)}">
        <a href="#" class="gs-k cmpOpen" data-k="${esc(g.key)}">${esc(g.key)}</a>
        <span class="grow cmp-sum">${g.summary ? esc(g.summary) : `<span class="muted" title="Not in Radar: the newest commit message">${esc((g.commits[0] || {}).subject || "")}</span>`}${(g.packages || []).length ? ` <span class="badge c-gray">in package</span>` : ""}${fitHtml(g)}${lineHtml(g)}</span>
        ${g.status ? `<span class="muted small">${esc(g.status)}</span>` : ""}
        <span class="muted small" title="Last commit">${esc(fmtDate(g.last))}</span>
        ${g.left ? `<span class="badge c-orange" title="Commits of this issue still only on the compared branch">${g.left} not moved</span>` : ""}
        <details class="cmp-c" data-id="c-${esc(g.key)}"><summary class="muted small">${g.count || g.commits.length} commit${(g.count || g.commits.length) === 1 ? "" : "s"}</summary>${(g.left_commits || []).length ? `<div class="small muted" style="margin-top:2px">Not moved yet:</div>` + g.left_commits.map((c) => `<div class="small"><span class="muted">${esc(fmtDate(c.date))} · ${esc(c.author)}</span> ${esc(c.subject)}</div>`).join("") + `<div class="small muted" style="margin-top:4px">All:</div>` : ""}${g.commits.map((c) => `<div class="small"><span class="muted">${esc(fmtDate(c.date))} · ${esc(c.author)}</span> ${esc(c.subject)}${c.how === "merge" ? ` <span class="badge c-teal" title="No key in the commit; a merge naming the key brought it in">via merge</span>` : c.how === "linked" ? ` <span class="badge c-purple" title="You linked this commit by hand">linked</span>` : ""}</div>`).join("")}</details>
      </div>`;
    const paint = () => {
      const d = st.data;
      const nm = d.not_moved.filter(keep), pm = (d.partly || []).filter(keep), mv = d.moved.filter(keep), bo = d.base_only.filter(keep);
      const withLine = nm.filter((g) => g.line && !g.line_stale).length;
      const all = [...d.not_moved, ...(d.partly || []), ...d.base_only];
      const nf = (f) => all.filter((g) => g.fit === f).length;
      const fits = nf("mismatch") + nf("partial") + nf("unclear") + nf("match")
        ? ` · Fit check: ${nf("mismatch") ? `<b class="fit-bad">${nf("mismatch")} don't fit</b>, ` : ""}${nf("partial")} partly, ${nf("unclear")} unclear, ${nf("match")} fit` : "";
      const sugg = d.keyless.filter((c) => c.suggest).length;
      $("#cmpOut").innerHTML = `
        <div class="muted small" style="margin-bottom:6px">One-line summaries: <b>${withLine}</b> / ${nm.length} waiting issues${fits}${sugg ? ` · ${sugg} keyless commit${sugg === 1 ? "" : "s"} with an AI suggestion` : ""} · Last ${d.days} days (since ${esc(fmtDate(d.since))}) · ${esc(d.last_fetch ? "last fetch " + fmtDateTime(d.last_fetch) : "never fetched")} · issues are compared, not single commits</div>
        <h4 class="cmp-h bad">${icon("alert")}On ${esc(d.target)}, not on ${esc(d.base)} <span class="n">${nm.length}</span></h4>
        ${nm.map(issueRow).join("") || `<div class="muted small pad">Nothing waiting.</div>`}
        <h4 class="cmp-h warn">${icon("alert")}Partly moved <span class="n">${pm.length}</span></h4>
        <div class="muted small" style="margin:-2px 0 6px">Some commits are on ${esc(d.base)}, others are still only on ${esc(d.target)} (cherry-picked copies left out). Often a version commit on ${esc(d.base)} names the issue while its real change is not there.</div>
        ${pm.map(issueRow).join("") || `<div class="muted small pad">None.</div>`}
        <h4 class="cmp-h">${icon("file")}Commits without a Jira key on ${esc(d.target)} <span class="n">${d.keyless_total}</span></h4>
        <div class="muted small" style="margin:-2px 0 6px">Not on ${esc(d.base)} (cherry-picked copies left out). Link one to an issue and Radar counts it for that issue from then on.</div>
        ${d.keyless.map((c) => `<div class="cmp-row cmp-kl" data-sha="${esc(c.full)}">
            <span class="grow"><span class="cmp-sum">${esc(c.subject)}</span><div class="muted small">${esc(fmtDate(c.date))} · ${esc(c.author)} · ${esc(c.files.join(", "))}${c.more_files ? ` +${c.more_files} files` : ""}</div></span>
            ${c.suggest ? `<span class="cmp-sug" title="The AI's guess; Accept links the commit to it">${icon("search")}AI: <a href="#" class="gs-k cmpOpen" data-k="${esc(c.suggest)}">${esc(c.suggest)}</a><button class="btn small-btn primary cmpAccept">Accept</button><button class="icon-btn cmpDismiss" title="Dismiss the suggestion">${icon("x")}</button></span>` : ""}
            <span class="cmp-link"><input placeholder="DEMO-1234" class="cmpKey" style="width:110px"><button class="btn small-btn cmpLink">Link</button></span>
          </div>`).join("") || `<div class="muted small pad">None: every commit names an issue.</div>`}
        <h4 class="cmp-h warn">${icon("alert")}Only on ${esc(d.base)} <span class="n">${bo.length}</span></h4>
        <div class="muted small" style="margin:-2px 0 6px">For example a hotfix that was not merged back into ${esc(d.target)}.</div>
        ${bo.map(issueRow).join("") || `<div class="muted small pad">None.</div>`}
        <details class="cmp-moved" data-id="moved"><summary><h4 class="cmp-h ok" style="display:inline">${icon("check")}Already on both <span class="n">${mv.length}</span></h4></summary>${mv.map(issueRow).join("")}</details>`;
      $$(".cmpOpen", $("#cmpOut")).forEach((a) => a.onclick = (ev) => { ev.preventDefault(); openIssue(a.dataset.k); });
      $$(".cmp-line", $("#cmpOut")).forEach((el) => el.onclick = () => {
        const k = el.closest(".cmp-row").dataset.k;
        const g = [...d.not_moved, ...(d.partly || []), ...d.moved, ...d.base_only].find((x) => x.key === k) || {};
        const inp = document.createElement("input");
        inp.className = "cmp-line-ed"; inp.maxLength = 240; inp.value = g.line || ""; inp.placeholder = "What came with it, in one line (empty = remove)";
        el.replaceWith(inp); inp.focus();
        let done = false;
        const save = async (keep) => {
          if (done) return; done = true;
          if (keep && inp.value.trim() !== (g.line || "")) {
            try { await api("/api/code/lines", { method: "PUT", body: { items: [{ key: k, line: inp.value }] } }); } catch (e) { fail(e); }
          }
          run(true);
        };
        inp.onkeydown = (ev) => { if (ev.key === "Enter") save(true); else if (ev.key === "Escape") { ev.stopPropagation(); save(false); } };
        inp.onblur = () => save(true);
      });
      $$(".cmp-kl", $("#cmpOut")).forEach((row) => {
        const go2 = async () => {
          const key = $(".cmpKey", row).value.trim().toUpperCase();
          if (!key) return toast("Type the Jira key", true);
          try { await api("/api/code/link", { method: "POST", body: { repo: st.repo, sha: row.dataset.sha, key } }); toast(`Commit linked to ${key}`); run(); }
          catch (e) { fail(e); }
        };
        $(".cmpLink", row).onclick = go2;
        const acc = $(".cmpAccept", row);
        if (acc) {
          acc.onclick = () => { $(".cmpKey", row).value = $(".cmp-sug .gs-k", row).dataset.k; go2(); };
          $(".cmpDismiss", row).onclick = async () => {
            try { await api("/api/code/suggest/dismiss", { method: "POST", body: { repo: st.repo, sha: row.dataset.sha } }); run(true); } catch (e) { fail(e); }
          };
        }
        $(".cmpKey", row).onkeydown = (ev) => { if (ev.key === "Enter") go2(); };
      });
    };
    await fill();
    run();
  }

  function noteCell(c) {
    const meta = c.checked ? `<div class="muted small">${c.by === "agent" ? `<span class="badge c-purple">AI</span> ` : ""}${esc(fmtDateTime(c.checked))}</div>` : "";
    return (c.note ? `<div class="cnote-t" title="Click to edit">${esc(c.note)}</div>` : `<button class="btn small-btn ghost cnote-add">${icon("plus")}Note</button>`) + meta;
  }

  function bindNote(tr, p, k, c, after) {
    const cell = $(".cnote", tr);
    const open = () => {
      cell.innerHTML = `<textarea class="cnote-ed" rows="6" maxlength="${NOTE_MAX}" placeholder="What changed · how it works · where · what to test">${esc(c.note || "")}</textarea>
        <div class="row-gap"><span class="muted small cnote-n"></span><span class="grow"></span><button class="btn small-btn ghost cnote-x">Cancel</button><button class="btn small-btn primary cnote-ok">Save</button></div>`;
      const ta = $("textarea", cell);
      const count = () => { $(".cnote-n", cell).textContent = `${ta.value.length} / ${NOTE_MAX}`; };
      ta.oninput = count; count(); ta.focus();
      $(".cnote-x", cell).onclick = after;
      $(".cnote-ok", cell).onclick = () => save(p, k, { note: ta.value }, after);
      ta.onkeydown = (ev) => { if (ev.key === "Enter" && ev.ctrlKey) save(p, k, { note: ta.value }, after); if (ev.key === "Escape") { ev.stopPropagation(); after(); } };
    };
    const t = $(".cnote-t", cell) || $(".cnote-add", cell);
    if (t) t.onclick = open;
  }

  async function save(p, k, body, after) {
    try { await api(`/api/code/package/${p.id}/${encodeURIComponent(k)}`, { method: "PUT", body }); toast(`${k}: code check saved`); }
    catch (e) { fail(e); }
    after();
  }

  // ------------------------------------------------------------ issue panel › Overview › Code
  async function issueSection(key, box) {
    if (!box) return;
    if (!repos().length) { box.innerHTML = ""; return; }
    box.innerHTML = `<div class="sec"><div class="sec-h"><h4>${icon("file")}Code</h4></div><div class="muted small">Looking in the repositories…</div></div>`;
    let data;
    try { data = await api(`/api/code/trace?keys=${encodeURIComponent(key)}`); } catch (e) { box.innerHTML = ""; return; }
    if (!box.isConnected) return;
    const per = data.keys[key] || {};
    const counts = Object.fromEntries(Object.entries(per).map(([rb, cs]) => [rb, cs.length]));
    const commits = new Map();
    Object.values(per).flat().forEach((c) => { if (!commits.has(c.sha)) commits.set(c.sha, c); });
    const latest = [...commits.values()].sort((a, b) => (b.date > a.date ? 1 : -1)).slice(0, 3);
    const checks = data.checks || [];
    const rel = (data.releases || {})[key] || {};
    const links = data.links || [];
    const ln = data.line;
    box.innerHTML = `<div class="sec">
      <div class="sec-h"><h4>${icon("file")}Code</h4><div class="right">${fetchLine(data)}</div></div>
      ${ln && ln.fit ? `<div class="cmp-fit">${fitBadge(ln.fit)}${ln.fit === "mismatch" && ln.fit_key ? ` probably <a href="#" class="gs-k" data-open="${esc(ln.fit_key)}">${esc(ln.fit_key)}</a>` : ""}</div>` : ""}
      ${ln ? `<div class="cmp-line">${ln.by === "agent" ? `<span class="badge c-purple">AI</span> ` : ""}${esc(ln.line)}</div>` : ""}
      ${whereHtml(counts, data.repos || [])}
      ${Object.keys(rel).length ? `<div class="crel muted small">Releases: ${Object.entries(rel).map(([r, ns]) => `<b>${esc(r)}</b> ${ns.slice(0, 3).map((n) => esc(shortRel(n))).join(", ")}${ns.length > 3 ? " …" : ""}`).join(" · ")}</div>` : ""}
      ${links.length ? `<div class="crel muted small">Linked by you: ${links.map((l) => `<span class="pill-x" data-repo="${esc(l.repo)}" data-sha="${esc(l.sha)}">${esc(l.repo)} ${esc(l.sha.slice(0, 8))}<button title="Remove the link">${icon("x")}</button></span>`).join(" ")}</div>` : ""}
      ${latest.length ? `<ul class="ccommits">${latest.map((c) => `<li><span class="muted">${esc(fmtDate(c.date))} · ${esc(c.author)}</span> ${esc(c.subject)}${c.how === "merge" ? ` <span class="badge c-teal">via merge</span>` : c.how === "linked" ? ` <span class="badge c-purple">linked</span>` : ""}</li>`).join("")}</ul>` : ""}
      ${checks.map((c) => `<div class="ccheck"><span class="badge ${c.verdict === "present" ? "c-green" : c.verdict === "missing" ? "c-red" : c.verdict === "partial" ? "c-orange" : "c-gray"}">${esc((VERDICTS.find((v) => v[0] === c.verdict) || [0, c.verdict])[1])}</span> <span class="muted small">${esc(c.package_name || "")}${c.by === "agent" ? " · AI" : ""} · ${esc(fmtDate(c.checked))}</span>${c.note ? `<div class="cnote-t">${esc(c.note)}</div>` : ""}</div>`).join("")}
    </div>`;
    $$("[data-open]", box).forEach((a) => a.onclick = (ev) => { ev.preventDefault(); openIssue(a.dataset.open); });
    $$(".pill-x button", box).forEach((btn) => btn.onclick = async () => {
      const pill = btn.parentElement;
      try { await api("/api/code/unlink", { method: "POST", body: { repo: pill.dataset.repo, sha: pill.dataset.sha, key } }); toast("Link removed"); issueSection(key, box); }
      catch (e) { fail(e); }
    });
  }

  // ------------------------------------------------------------ Settings › Code trace
  function renderSettings() {
    const box = $("#sCode");
    if (!box) return;
    const list = repos();
    const row = (r, n) => `<div class="list-row code-row" data-n="${n}">${icon("file")}
        <input class="cName" value="${esc(r.name)}" style="width:110px" autocomplete="off" title="Short name shown on screens">
        <input class="cPath grow" value="${esc(r.path)}" autocomplete="off" title="Folder of the local git clone">
        <input class="cBranches" value="${esc(r.branches.join(", "))}" style="width:300px" autocomplete="off" title="Branches to look at (origin/<branch> when fetched)">
        <button class="icon-btn cDel" title="Remove repository (the folder is not touched)">${icon("trash")}</button></div>`;
    box.innerHTML = list.length ? list.map(row).join("") : `<div class="muted small" style="margin-bottom:6px">No repositories yet.</div>`;
    $("#sCodeDays").value = S.cfg.code_days || 365;
    const saveRepos = async (next) => {
      try { S.cfg = (await api("/api/settings", { method: "POST", body: { code_repos: next } })).config; toast("Code repositories saved"); }
      catch (e) { fail(e); }
      renderSettings();
    };
    const current = () => $$("#sCode .code-row").map((r) => ({ name: $(".cName", r).value, path: $(".cPath", r).value, branches: $(".cBranches", r).value }));
    $$("#sCode .code-row").forEach((r) => {
      $$("input", r).forEach((inp) => inp.onchange = () => saveRepos(current()));
      $(".cDel", r).onclick = () => { const n = +r.dataset.n; saveRepos(current().filter((_, k) => k !== n)); };
    });
    $("#sCodeAdd").onclick = () => {
      const path = $("#sCodePath").value.trim();
      if (!path) return toast("Enter the folder of a git clone", true);
      saveRepos([...current(), { path, branches: $("#sCodeBranches").value.trim() || undefined }]);
      $("#sCodePath").value = "";
    };
    $("#sCodeDays").onchange = async (ev) => {
      try { S.cfg = (await api("/api/settings", { method: "POST", body: { code_days: ev.target.value } })).config; toast("Saved"); }
      catch (e) { fail(e); }
    };
    $("#sCodeFetch").onclick = () => startFetch();
    if ($("#sCodeCompare")) $("#sCodeCompare").onclick = () => openCompare();
  }

  window.Code = { packageView, issueSection, renderSettings, screen, openCompare, external: () => { if (live.cmp && S.view === "code") live.cmp(); } };
})();
