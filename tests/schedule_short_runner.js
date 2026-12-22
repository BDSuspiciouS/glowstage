"use strict";
/* The short Setup → Schedule tab, for tests/test_schedule_short.py: the section and its parts are cut out of
   glowstage/ui/setup.js and drawn with the page's real h() (cut out of app.js) on a very small stand-in for the page.
   Reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), src = read("setup.js");
function cut(text, start) {
  const a = text.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return text.slice(a, text.indexOf("\n}\n", a) + 3);
}

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.className = ""; this.textContent = ""; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "type") this.type = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k, f) { this.on[k] = f; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }      // (as in a browser: anything else becomes text)
  get classList() { return { contains: c => this.className.split(" ").includes(c) }; }
}
const all = (root, pred, out = []) => {
  if (root instanceof Node) { if (pred(root)) out.push(root); root.kids.forEach(k => all(k, pred, out)); }
  return out;
};
const cls = c => n => n.classList.contains(c);
const words = n => typeof n === "string" ? n : [n.textContent, ...n.kids.map(words)].filter(Boolean).join(" ");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: input.data, page: "setup", setupTab: "schedule" };
const log = { timers: [], focused: [], calls: [] };
// (what the focus after a remove asks the page for: the line of a time, or the Add button; none of them is in a closed fold here)
const $ = sel => ({ closest: () => ({ closest: () => null }), focus: () => log.focused.push(sel) });
const ctx = {
  S, $, document: { createElement: tag => new Node(tag) }, Node, JSON, Object, Math, Date, Set, String, Number, Array, Promise, Infinity,
  setTimeout: f => log.timers.push(f), isMusicPreset: () => false, icon: () => new Node("svg"), toast: () => {}, refresh: async () => {},
  callRaw: async (...a) => { log.calls.push(a); return { ok: true }; }, call: async () => undefined,
  actionMenu: null, closeActionMenu: () => {}, openActionMenu: () => {}, landOn: () => {},
};
vm.createContext(ctx);
const fns = ["mark", "foldable", "foldableIf", "moreInfo", "presetGroups", "optionNodes", "scheduleKeys", "schedulePresetLike",
  "scheduleBlankAction", "schedulePicks", "scheduleOrder", "scheduleNextMarks", "scheduleNext", "scheduleSection", "partHead", "partRow",
  "partSwitch", "newYearPart", "awayPart", "nightPart", "quietPart", "okToWakePart", "breakRemindersPart"];
vm.runInContext([cut(app, "function h(tag"),
  src.split("\n").filter(l => /^const (DAY_(LETTERS|NAMES)|flatChoices) = /.test(l)).join("\n"),
  ...fns.map(f => cut(src, "function " + f + "(")), "this.scheduleSection = scheduleSection;"].join("\n"), ctx);

let tree = null;
const fold = key => all(tree, n => n.tag === "details" && n.attrs["data-fold"] === key)[0];
const titles = root => root ? all(root, n => n.tag === "h4" && !n.classList.contains("sched-head")).map(words) : [];
function seen() {
  const more = fold("sched-more"), past = fold("sched-past");
  const inMore = titles(more);
  return {
    inView: titles(tree).filter(t => !inMore.includes(t)),
    more: more ? { line: words(more.kids[0]), open: "open" in more.attrs, parts: inMore } : null,
    past: past ? { line: words(past.kids[0]), open: "open" in past.attrs, rows: all(past, cls("sched-row")).length } : null,
    partsOpen: all(tree, n => n.tag === "details" && /^sched-(night|quiet|wake|breaks|away|newyear)$/.test(n.attrs["data-fold"]) && "open" in n.attrs)
      .map(n => n.attrs["data-fold"].slice(6)),
    rows: all(tree, cls("sched-row")).map(r => [words(all(r, cls("sched-clock"))[0]), words(all(r, cls("sched-sum-text"))[0])]),
    addLine: all(tree, cls("sched-add")).map(a => [a.kids.map(k => k.tag), words(a.kids[0])])[0],
    text: words(tree),
  };
}
const draw = () => { tree = ctx.scheduleSection(); log.timers.splice(0).forEach(f => f()); };

draw();
const out = [seen()];
for (const [what, value] of input.steps || []) {
  if (what === "data") Object.assign(S.data, value);
  else if (what === "open") { S.unfolded = S.unfolded || new Set(); S.unfolded.add(value); }        // (the reader opening a fold)
  else if (what === "leave") { S.schedFirst = S.schedParts = null; S.setupTab = "lights"; draw(); S.setupTab = "schedule"; }
  else if (what === "remove") {
    const row = all(tree, cls("sched-row"))[value];
    all(row, n => n.tag === "button" && (n.getAttribute("aria-label") || "").startsWith("Remove"))[0].on.click();
    const calls = log.calls.splice(0);
    S.data.schedules = calls[0][1];
  }
  log.focused.length = 0;
  draw();
  const keys = S.schedKeys.map(k => k.key);
  out.push({ ...seen(), focused: log.focused.slice(), keys });
}
console.log(JSON.stringify(out));
