"use strict";
/* The opened time of Setup → Schedule, for tests/test_schedule_form.py: the section is cut out of glowstage/ui/setup.js and
   drawn with the page's real h() (cut out of app.js) on a very small stand-in for the page. Reads one JSON case from stdin,
   prints one JSON answer. The clock is the case's ("now"), so nothing depends on the day. */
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
const NOW = new Date(input.now).getTime();
class Clock extends Date {
  constructor(...a) { if (a.length) super(...a); else super(NOW); }
  static now() { return NOW; }
}
const S = { data: input.data, page: "setup", setupTab: "schedule", upcoming: input.upcoming || null,
  upcomingFor: input.upcoming ? JSON.stringify(input.data.schedules) : "" };
const log = { calls: [], focused: [] };
const $ = sel => ({ focus: () => log.focused.push(sel) });
const ctx = {
  S, $, document: { createElement: tag => new Node(tag) }, Node, JSON, Object, Math, Date: Clock, Set, String, Number, Array, Promise, Infinity,
  setTimeout: () => {}, isMusicPreset: () => false, icon: () => new Node("svg"), toast: () => {}, refresh: async () => {},
  callRaw: async (...a) => { log.calls.push(JSON.parse(JSON.stringify(a))); return { ok: true, result: { skip: "2030-01-01" } }; },
  call: async () => undefined, actionMenu: null, closeActionMenu: () => {}, openActionMenu: () => {}, landOn: () => {},
};
vm.createContext(ctx);
const fns = ["mark", "foldable", "foldableIf", "moreInfo", "presetGroups", "optionNodes", "scheduleKeys", "schedulePresetLike",
  "scheduleBlankAction", "schedulePicks", "scheduleOrder", "scheduleNextMarks", "scheduleNext", "scheduleSection", "partHead", "partRow",
  "partSwitch", "newYearPart", "awayPart", "nightPart", "quietPart", "okToWakePart", "breakRemindersPart"];
vm.runInContext([cut(app, "function h(tag"),
  src.split("\n").filter(l => /^const (DAY_(LETTERS|NAMES)|flatChoices) = /.test(l)).join("\n"),
  ...fns.map(f => cut(src, "function " + f + "(")), "this.scheduleSection = scheduleSection;"].join("\n"), ctx);

const tree = ctx.scheduleSection();
const rows = all(tree, cls("sched-row"));
// (the row of the entry at place `i` of the saved list: its fold carries that entry's key)
const rowOf = i => rows.find(r => all(r, n => n.tag === "details")[0].getAttribute("data-fold") === "sched-" + S.schedKeys[i].key);

const control = (row, name) => all(row, n => (n.tag === "select" || n.tag === "input" || n.tag === "button") && n.getAttribute("aria-label") === name)[0];

(async () => {
  if (input.act) {
    const { row, name, value } = input.act, el = control(rowOf(row), name);
    if (!el) throw new Error("no control " + name);
    if (el.tag === "button") await el.on.click(); else await el.on.change({ target: { value, checked: !!value } });
    console.log(JSON.stringify({ calls: log.calls, focused: log.focused.length }));
    return;
  }
  console.log(JSON.stringify({ text: words(tree), rows: input.data.schedules.map((s, i) => {
    const r = rowOf(i), form = all(r, cls("sched-form"))[0], vary = all(r, n => n.tag === "details")[1];
    const chosen = all(r, n => n.getAttribute("role") === "radio" && n.getAttribute("aria-checked") === "true")[0];
    return {
      labels: all(form, cls("sched-label")).map(words),
      sentence: words(all(r, cls("sched-sentence"))[0]),
      notes: all(r, cls("sched-note")).map(words),
      warns: all(r, cls("sched-note")).filter(cls("is-warn")).map(words),
      kind: chosen ? words(chosen) : "",
      days: all(r, cls("day")).length,
      controls: all(form, n => n.tag === "select" || n.tag === "input").map(n => n.getAttribute("aria-label")),
      vary: { line: words(vary.kids[0]), open: "open" in vary.attrs },
      skip: all(r, cls("sched-skip")).map(words),
      editor: words(form),
    };
  }) }));
})();
