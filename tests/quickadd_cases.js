// Quick-add parser cases, run by tests/test_todo.py (node tests/quickadd_cases.js). Today is Monday 30.11.2026.
"use strict";
const path = require("path");
const QA = require(path.join(__dirname, "..", "web", "assets", "quickadd.js"));

const ctx = {
  today: new Date(2026, 10, 30),
  projects: [{ id: 1, name: "DEMO" }, { id: 2, name: "DEMO-APP" }, { id: 3, name: "Backend" }],
  tags: [{ id: 7, name: "waiting" }, { id: 8, name: "mobil ekip" }],
  keys: new Set(["DEMO", "APP"]),
};
// [input, expected fields (only the listed ones are checked)]
const CASES = [
  ["Buy milk", { title: "Buy milk", due_date: null, project: null }],
  ["Call Alex tomorrow 14:00 #DEMO @waiting !1", { title: "Call Alex", due_date: "2026-12-01", due_time: "14:00", project: 1, tags: [7], priority: 1 }],
  ["yarın saat 9 rapor", { title: "rapor", due_date: "2026-12-01", due_time: "09:00" }],
  ["Yarın test planı", { title: "test planı", due_date: "2026-12-01" }],
  ["bugün release notu p2", { title: "release notu", due_date: "2026-11-30", priority: 2 }],
  ["APP-32 test et cuma", { title: "APP-32 test et", issue_key: "APP-32", due_date: "2026-12-04" }],
  ["app-32", { title: "app-32", issue_key: "APP-32" }],
  ["ABC-12 not a known key", { issue_key: null }],
  ["Rapor cuma'ya kadar", { title: "Rapor kadar", due_date: "2026-12-04" }],
  ["pazartesi toplantı", { title: "toplantı", due_date: "2026-12-07" }],  // today is Monday: the next one
  ["mon standup", { due_date: "2026-12-07" }],
  ["pazarlama sunumu", { title: "pazarlama sunumu", due_date: null }],  // "pazar" inside a word is not Sunday
  ["haftaya sprint review", { title: "sprint review", due_date: "2026-12-07" }],
  ["next week plan", { title: "plan", due_date: "2026-12-07" }],
  ["hafta sonu kitap", { title: "kitap", due_date: "2026-12-05" }],
  ["3 gün sonra kontrol", { title: "kontrol", due_date: "2026-12-03" }],
  ["in 2 weeks retro", { title: "retro", due_date: "2026-12-14" }],
  ["5 aralık demo", { title: "demo", due_date: "2026-12-05" }],
  ["dec 24 party", { title: "party", due_date: "2026-12-24" }],
  ["05.12 deploy", { title: "deploy", due_date: "2026-12-05" }],
  ["15.01.2027 audit", { title: "audit", due_date: "2027-01-15" }],
  ["3 mart sınav", { title: "sınav", due_date: "2027-03-03" }],  // passed this year: next year
  ["31.02 nonsense", { due_date: null }],
  ["meet 2pm", { title: "meet", due_time: "14:00" }],
  ["her pazartesi release paketi", { title: "release paketi", recur: "weekly:0", due_date: null }],
  ["every mon, wed standup", { title: "standup", recur: "weekly:0,2" }],
  ["her salı ve perşembe 1:1", { title: "1:1", recur: "weekly:1,3" }],
  ["every day water plants", { title: "water plants", recur: "days:1" }],
  ["her gün log kontrol", { title: "log kontrol", recur: "days:1" }],
  ["hafta içi her gün daily", { recur: "weekdays" }],
  ["every weekday mail", { title: "mail", recur: "weekdays" }],
  ["every 2 weeks sprint", { title: "sprint", recur: "weeks:2" }],
  ["her ayın 15'i fatura", { title: "fatura", recur: "monthly:15" }],
  ["every month report", { title: "report", recur: "monthly:30" }],
  ["every week cuma retro", { recur: "weekly:4", due_date: "2026-12-04" }],
  ["every year 5 dec birthday", { recur: "yearly:12-05", due_date: "2026-12-05" }],
  ["#backend kuyruk raporu", { title: "kuyruk raporu", project: 3 }],
  ["#demo-app bildirim", { project: 2 }],
  ["#Yeni iş", { title: "iş", project: "new:Yeni" }],
  ["@mobil-ekip sor", { tags: [8], title: "sor" }],
  ["@yeni-etiket sor", { tags: ["new:yeni-etiket"] }],
  ["mail me@example.com", { tags: [], title: "mail me@example.com" }],
  ["price 3.5 per user", { due_date: null }],
  ["today tomorrow", { due_date: "2026-11-30", title: "tomorrow" }],  // the first date wins, the rest stays text
];

let failed = 0;
for (const [text, want] of CASES) {
  const r = QA.parse(text, ctx);
  const got = {
    title: r.title, due_date: r.due_date, due_time: r.due_time, priority: r.priority, recur: r.recur,
    issue_key: r.issue_key,
    project: r.project ? (r.project.id || "new:" + r.project.name) : null,
    tags: r.tags.map((t) => t.id || "new:" + t.name),
  };
  for (const [k, v] of Object.entries(want)) {
    if (JSON.stringify(got[k]) !== JSON.stringify(v)) {
      failed++;
      console.log(`FAIL ${JSON.stringify(text)}: ${k} = ${JSON.stringify(got[k])}, expected ${JSON.stringify(v)}`);
    }
  }
}
// clicking a chip keeps those words as text
const r = QA.parse("Call tomorrow", Object.assign({}, ctx, { ignore: new Set(["tomorrow"]) }));
if (r.due_date || r.title !== "Call tomorrow") { failed++; console.log("FAIL ignore", JSON.stringify(r)); }
if (QA.recurLabel("weekly:0,2") !== "Every Mon, Wed" || QA.recurLabel("monthly:1") !== "Every month on the 1st") { failed++; console.log("FAIL labels"); }
console.log(`${CASES.length + 2 - failed}/${CASES.length + 2} quick-add cases passed`);
process.exit(failed ? 1 : 0);
