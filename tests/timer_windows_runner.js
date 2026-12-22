"use strict";
/* Opens the four timer windows (openSleepTimer, openCountdown, openFocus, openBreathe in glowstage/ui/app.js) with the
   page's own h() and folds, on a small stand-in for the page and a clock it is given, for tests/test_timer_windows.py:
   reads one JSON case from stdin ({fn, data, now: [y, m, d, h, min], steps}), prints what the window shows after
   opening and after every step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = name => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", name), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
function cut(src, start, end) {
  const a = src.indexOf(start), b = a < 0 ? -1 : src.indexOf(end, a + start.length);
  if (b < 0) throw new Error("not found: " + start);
  return src.slice(a, b + (end === "\n}\n" || end === "\n" ? end.length : 0));
}
const code = [cut(app, "function h(tag", "\n}\n"), cut(app, "function setText(", "\n"), cut(app, "const clockTime = ", "\n"),
  cut(app, "/* ---- the timer windows", "const TURN_FIND_MIN"), cut(app, "const FOCUS_RHYTHMS", "/** Home's countdown notes."),
  cut(app, "const COUNTDOWN_MAX", '/** "I\'m busy"'), cut(app, "const BREATHE_PATTERNS", "function renderChrome()"),
  cut(app, "function rovingRadios(", "\n}\n"), cut(app, "async function doneCountdown(", "\n}\n"), cut(setup, "function foldable(", "\n}\n"), cut(setup, "function foldableIf(", "\n}\n")].join("\n");

let active = null;
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {}; this.parent = null; this.typed = null;
    this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  append(kid) { if (kid instanceof Node) { kid.parent = this; this.kids.push(kid); } else this.kids.push(String(kid)); }      // (as in a browser: anything else becomes text)
  remove() { if (this.parent) this.parent.kids = this.parent.kids.filter(k => k !== this); this.parent = null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(v) { if (v) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get disabled() { return "disabled" in this.attrs; }
  set disabled(v) { if (v) this.attrs.disabled = ""; else delete this.attrs.disabled; }
  get value() {
    if (this.typed != null) return this.typed;
    if (this.tag !== "select") return this.attrs.value || "";
    const options = this.all(n => n.tag === "option");
    return (options.find(o => "selected" in o.attrs) || options[0]).attrs.value;
  }
  set value(v) { this.typed = String(v); }
  focus() { active = this; }
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
  querySelectorAll() { return this.all(n => n.attrs.role === "radio"); }
  shown() { return this.hidden ? [] : [this, ...this.kids.flatMap(k => k instanceof Node ? k.shown() : [])]; }
  words() { return this.hidden ? "" : this.kids.map(k => k instanceof Node ? k.words() : k).join(" "); }
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
let now = new Date(...(input.now || [2026, 0, 10, 18, 0])).getTime();
class FakeDate extends Date {
  constructor(...a) { if (a.length) super(...a); else super(now); }
  static now() { return now; }
  toLocaleTimeString() { return `${String(this.getHours()).padStart(2, "0")}:${String(this.getMinutes()).padStart(2, "0")}`; }
}
let timers = [], serial = 0;
const calls = [], toasts = [];
const modal = { "#modal-error": new Node("p"), "#modal": new Node("div") };
modal["#modal-error"].hidden = true;
modal["#modal"].hidden = true;
let shown = null;
const data = input.data || {};
data.settings = data.settings || {};
const failing = new Set(input.fail || []);
const ctx = { document: { createElement: tag => new Node(tag) }, Node, Map, Set, Object, String, Number, Math, Infinity, Date: FakeDate,
  setTimeout: (fn, ms) => { timers.push({ id: ++serial, fn, ms }); return serial; },
  clearTimeout: id => { timers = timers.filter(t => t.id !== id); },
  S: { data }, $: sel => modal[sel],
  visible: () => [{}], noLights() {}, groupIds: () => ["a"], myGroupIds: g => g.ids || [],
  toast: msg => toasts.push(msg), refresh: async () => {}, call: async () => {},
  callRaw: async (...a) => { calls.push(a); return failing.has(a[0]) ? { ok: false, error: "No luck" } : { ok: true }; },
  callDone: async (...a) => { calls.push(a); return !failing.has(a[0]); },
  openModal: m => { if (shown && shown.onClose) shown.onClose(); shown = m; modal["#modal"].hidden = false; modal["#modal-error"].hidden = true; active = null; },
  closeModal: () => { modal["#modal"].hidden = true; const m = shown; if (m && m.onClose) m.onClose(); },
};
vm.createContext(ctx);
vm.runInContext(code + "\nthis.windows = { openSleepTimer, openCountdown, openFocus, openBreathe };", ctx);

const nameOf = n => n.attrs["aria-label"] || n.textContent;
const buttons = () => shown.body.shown().filter(n => n.tag === "button");
const settle = async () => { for (let i = 0; i < 20; i++) await null; };
const run = ms => { const due = timers.filter(t => t.ms <= ms); timers = timers.filter(t => !due.includes(t)); due.forEach(t => t.fn()); };
const snapshot = () => ({
  calls: calls.slice(), toasts: toasts.slice(), open: !modal["#modal"].hidden, ok: shown.ok, cancel: shown.cancel,
  error: modal["#modal-error"].hidden ? "" : modal["#modal-error"].textContent,
  text: shown.body.words().replace(/\s+/g, " ").trim(),
  buttons: buttons().map(n => ({ name: nameOf(n), text: n.words().replace(/\s+/g, " ").trim(), disabled: n.disabled, checked: n.attrs["aria-checked"] })),
  labels: shown.body.all(n => n.tag === "label").map(n => [n.attrs.for, n.textContent]),
  ids: shown.body.shown().filter(n => n.attrs.id).map(n => n.attrs.id),
  open_folds: shown.body.all(n => n.tag === "details").filter(n => "open" in n.attrs).length,
  focus: active ? active.attrs.id || nameOf(active) : "",
  timers: timers.length,
});

(async () => {
  ctx.windows[input.fn]();
  run(100);                       // (the focus, a moment after the window opens)
  const out = [snapshot()];
  const find = name => {
    const n = buttons().find(b => nameOf(b).startsWith(name));
    if (!n) throw new Error("no button " + name + " in: " + buttons().map(nameOf).join(" | "));
    return n;
  };
  const byId = id => shown.body.all(n => n.attrs.id === id)[0];
  for (const step of input.steps || []) {
    if (step.click) { const n = find(step.click); if (!n.disabled) n.on.click(); }
    else if (step.type) byId(step.type[0]).value = step.type[1];
    else if (step.enter) byId(step.enter).on.keydown({ key: "Enter", preventDefault() {} });
    else if (step.choose) { byId(step.choose[0]).value = step.choose[1]; byId(step.choose[0]).on.change(); }
    else if (step.minutes) { for (let i = 0; i < step.minutes; i++) { now += 60000; run(61000); } }
    else if (step.data) Object.assign(data, step.data);
    else if (step.close) ctx.closeModal();
    await settle();
    out.push(snapshot());
  }
  console.log(JSON.stringify(out));
})();
