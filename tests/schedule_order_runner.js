"use strict";
/* Runs the order of Setup → Schedule, the actions on its rows and the "Next" mark (cut out of glowstage/ui/setup.js) with a
   very small stand-in for the page, for tests/test_schedule_order.py: reads one JSON case from stdin, prints one JSON answer.
   The clock is the case's "now"; the sun times come with the case. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") n.textContent = v;
    else n.attrs[k] = v;
  }
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  // (as in app.js h(): one level of lists only, a list inside a list would show as text)
  for (const k of kids.flat()) if (k != null && k !== false) {
    if (Array.isArray(k)) throw new Error("a list inside a list in " + tag);
    n.kids.push(k);
  }
  return n;
};
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const cls = n => (n.attrs.class || "").split(" ");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const NOW = new Date(input.now).getTime();
class FakeDate extends Date {
  constructor(...a) { super(...(a.length ? a : [NOW])); }
  static now() { return NOW; }
}
const S = { data: input.data, page: "setup", setupTab: "schedule" };
const log = { calls: [], landed: [], timers: [] };
let menu = null;
const ctx = {
  S, h, JSON, Object, Math, Date: FakeDate, Set, String, Number, Array, Promise, isMusicPreset: () => false,
  icon: () => h("svg"), mark: (el, key) => { el.attrs["data-find"] = key; return el; }, toast: () => {}, refresh: async () => {},
  callRaw: async (...a) => { log.calls.push(JSON.parse(JSON.stringify(a))); return { ok: true, result: { skip: "2026-12-01" } }; },
  call: async () => undefined, actionMenu: null, closeActionMenu: () => {}, openActionMenu: (anchor, items) => { menu = items; },
  setTimeout: f => log.timers.push(f), $: sel => ({ sel, closest: () => ({ closest: () => null }), focus: () => {} }), landOn: (el, control) => log.landed.push(control.sel),
};
if (input.upcoming) ctx.loadUpcoming = async () => { log.asked = (log.asked || 0) + 1; await null; S.upcoming = input.upcoming; S.upcomingFor = JSON.stringify(S.data.schedules || []); };
if (input.known) { S.upcoming = input.upcoming; S.upcomingFor = JSON.stringify(S.data.schedules); }      // (asked for on Home)
vm.createContext(ctx);
vm.runInContext([
  cut("function foldable(", "}"), cut("function foldableIf(", "}"), cut("function moreInfo(", "}"),
  src.split("\n").filter(l => /^const DAY_(LETTERS|NAMES) = /.test(l)).join("\n"),
  cut("function presetGroups(", "}"), cut("function optionNodes(", "}"), src.split("\n").filter(l => /^const flatChoices = /.test(l)).join("\n"),
  cut("function scheduleKeys(", "}"), cut("function schedulePresetLike(", "}"), cut("function scheduleBlankAction(", "}"),
  cut("function schedulePicks(", "}"), cut("function scheduleOrder(", "}"), cut("function scheduleNextMarks(", "}"),
  cut("function scheduleNext(", "}"), cut("function scheduleSection(", "}"),
  cut("function partHead(", "}"), cut("function partRow(", "}"), cut("function partSwitch(", "}"),
  ...["newYearPart", "awayPart", "nightPart", "quietPart", "okToWakePart", "breakRemindersPart"].map(f => cut("function " + f + "(", "}")),
  "this.scheduleSection = scheduleSection; this.scheduleNextMarks = scheduleNextMarks;",
].join("\n"), ctx);

let tree = null;
const rows = () => all(tree, n => cls(n).includes("sched-row"));
/* The list as it shows: the rows by the time they stand for (their name), the headings and the fold, top to bottom. */
function seen() {
  const out = [];
  const walk = n => {
    if (!n || typeof n !== "object") return;
    if (cls(n).includes("sched-row")) return out.push(n.attrs["aria-label"].replace(/^Schedule entry \d+, /, ""));
    if (cls(n).includes("sched-head")) out.push("# " + n.textContent);
    if (n.tag === "details" && ["sched-off", "sched-past"].includes(n.attrs["data-fold"])) {      // (the line of a fold: its words and tags)
      const say = k => typeof k === "string" ? k : [k.textContent, ...(k.kids || []).map(say)].filter(Boolean).join(" ");
      out.push(`> ${say(n.kids[0])}` + (n.attrs.open === "" ? " (open)" : ""));
    }
    if (cls(n).includes("sched-parts")) return;
    (n.kids || []).forEach(walk);
  };
  walk(all(tree, n => cls(n).includes("sched-list"))[0]);
  return out;
}
const marks = () => rows().map(r => all(r, n => cls(n).includes("is-next")).map(n => n.textContent)[0] || "");
const row = time => rows().find(r => r.attrs["aria-label"].endsWith(", " + time));
const draw = () => { tree = ctx.scheduleSection(); };

(async () => {
  const out = [];
  if (input.case === "marks") {
    console.log(JSON.stringify(ctx.scheduleNextMarks(input.data.schedules, input.upcoming, new FakeDate())));
    return;
  }
  draw();
  out.push({ seen: seen(), marks: marks() });
  for (const step of input.steps || []) {
    log.calls.length = 0;
    const [what, time, value] = step;
    if (what === "switch") all(row(time), n => n.attrs.class === "switch" && n.attrs["aria-label"] === "On")[0].on.change({ target: { checked: value } });
    else if (what === "remove") all(row(time), n => n.tag === "button" && (n.attrs["aria-label"] || "").startsWith("Remove"))[0].on.click();
    else if (what === "time") all(row(time), n => cls(n).includes("sched-time"))[0].on.change({ target: { value } });
    else if (what === "skip") all(row(time), n => cls(n).includes("sched-skip"))[0].on.click();
    else if (what === "add") {
      const btn = all(tree, n => n.tag === "button" && /^Add (a|another) time$/.test(n.textContent))[0];
      btn.on.click({ currentTarget: btn });
      menu[menu.length - 1].run();        // ("Something else")
    } else if (what === "draw") {} // (the next poll)
    else if (what === "leave") S.schedFirst = null;       // (what showSetupTab and go() do)
    else if (what === "data") S.data.schedules = value;     // (the list as the server answers it)
    await new Promise(r => setImmediate(r));
    const calls = log.calls.slice();
    // (the server keeps what it was sent, in order of time)
    if (calls.length && calls[0][0] === "set_schedules") S.data.schedules = calls[0][1].slice().sort((a, b) => a.time.localeCompare(b.time));
    if (what !== "skip") draw();
    log.timers.splice(0).forEach(f => f());
    out.push({ asked: log.asked || 0, calls, seen: seen(), marks: marks(), landed: log.landed.splice(0),
      open: rows().filter(r => all(r, n => n.tag === "details")[0].attrs.open === "").map(r => r.attrs["aria-label"]),
      names: rows().map(r => r.attrs["aria-label"]) });
  }
  console.log(JSON.stringify(out));
})();
