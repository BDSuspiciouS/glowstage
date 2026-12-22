"use strict";
// Runs the phone page's own script (glowstage/ui/phone.html) outside a browser, with a stand-in for the page and for the PC,
// to see Home: which presets it shows, the full list, the last change with Undo and Redo, and the power button.
// Usage: node phone_home_runner.js <phone.html> '<options as JSON>'
// Options: state (parts of the PC's answer to replace), steps (a list of [kind, value]: ["tap", name] taps a preset, ["more"],
//   ["find", text] types in "Find a preset", ["clear"] empties it, ["pc", {parts}] (the PC's answer changes), ["poll"], ["front"] (the page goes to the back and comes to the front)).
// Prints one JSON object: a snapshot after the start and after every step.
const fs = require("fs"), vm = require("vm");
const [file, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson || "{}");
const html = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
const code = /<script>([\s\S]*?)<\/script>/.exec(html)[1];

const textOf = el => (typeof el === "string" ? el : el._text + el.children.map(textOf).join(""));
let focusedEl = null;
function makeEl(id) {
  const attrs = {}, classes = new Set();
  const st = {
    id, hidden: false, dataset: {}, children: [], style: {}, tabIndex: 0, className: "", disabled: false, value: "", _text: "", attrs,
    classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c),
      toggle: (c, on) => { if (on === undefined ? !classes.has(c) : on) classes.add(c); else classes.delete(c); } },
    classes,
    setAttribute(k, v) { attrs[k] = String(v); }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
    append(...a) { st.children.push(...a); }, replaceChildren(...a) { st.children = a; },
    focus() { focusedEl = st; }, click() {}, addEventListener() {}, querySelector: () => null,
  };
  Object.defineProperty(st, "textContent", { get: () => textOf(st), set: v => { st._text = String(v); st.children = []; } });
  Object.defineProperty(st, "firstChild", { get: () => st.children[0] || null });
  return st;
}
const els = {};
const getEl = id => els[id] || (els[id] = makeEl(id));
const listeners = {};
const document = {
  getElementById: getEl, createElement: () => makeEl(""), addEventListener(type, fn) { listeners[type] = fn; }, querySelectorAll: () => [],
  hidden: false, activeElement: null, body: makeEl("body"), head: { append() {} },
};
const state = Object.assign({
  show: false, on: 1, count: 1, free: 1, brightness: 50, presets: [], active: "", groups: [], lights: [], looks: [], current: { color: "", effect: "" },
  notes: [], now: 0, sound: { on: false }, sleep: null, focus: { phase: "", label: "", text: "", last: "" }, busy: { on: true, state: "", text: "" },
  breathe: { phase: "", label: "", text: "", last: "", minutes: 3, lengths: [1], patterns: [] }, countdown: { items: [], choices: [], full: false },
  canUndo: false, canRedo: false, lastChange: null,
}, options.state || {});
const requests = [];
const fetch = async (path, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  if (body) { requests.push(body); if (body.do === "preset") state.active = body.name; }
  const copy = JSON.parse(JSON.stringify(state));
  return { status: 200, ok: true, json: async () => (body ? { ok: true, state: copy } : copy) };
};
let later = 0, pollFn = null;
class Clock extends Date { static now() { return Date.now() + later; } }
const ctx = {
  location: { search: "?k=abc", pathname: "/", hash: "" }, history: { replaceState() {} }, document, fetch, console,
  window: { addEventListener() {}, scrollTo() {}, scrollBy() {} }, URLSearchParams, URL, AbortController,
  setTimeout: fn => { if (fn.name === "poll") pollFn = fn; return 0; }, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  Date: Clock, JSON, Math, Object, Set, Map, Array, String, Number, Promise, Error, TypeError, encodeURIComponent, decodeURIComponent,
};
vm.createContext(ctx);
const ticks = async () => { for (let n = 0; n < 12; n++) await new Promise(r => setImmediate(r)); };

const button = b => ({ name: textOf(b), active: b.classList.contains("is-active"), pressed: b.getAttribute("aria-pressed") });
const snapshot = () => {
  const all = getEl("presets-all").children, groups = [];
  for (let i = 0; i < all.length; i += 2) groups.push({ title: textOf(all[i]), names: all[i + 1].children.map(textOf), buttons: all[i + 1].children.map(button) });
  const more = getEl("presets-more"), power = getEl("power");
  return {
    short: getEl("presets").hidden ? [] : getEl("presets").children.map(button), groups,
    more: { hidden: !!more.hidden, text: textOf(more), expanded: more.getAttribute("aria-expanded") },
    row: !getEl("change-row").hidden, last: getEl("last-change").hidden ? "" : textOf(getEl("last-change")),
    undo: !getEl("undo").disabled, redo: !getEl("redo").disabled,
    power: { pressed: power.getAttribute("aria-pressed"), on: power.classList.contains("is-on"), some: power.classList.contains("is-some") },
    find: { hidden: !!getEl("preset-find").hidden, value: getEl("preset-find").value, status: textOf(getEl("preset-find-status")), none: !getEl("preset-none").hidden },
    focusedHeading: focusedEl && focusedEl.className === "sub-title" ? textOf(focusedEl) : "",
    requests: requests.slice(),
  };
};

(async () => {
  try { vm.runInContext(code, ctx); } catch (e) { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); return; }
  await ticks();
  const out = { snapshots: [snapshot()] };
  for (const [kind, value] of options.steps || []) {
    if (kind === "tap") {
      const shown = [...getEl("presets").children, ...getEl("presets-all").children.flatMap(c => c.children)];
      shown.find(b => textOf(b) === value).onclick();
    } else if (kind === "more") getEl("presets-more").onclick();
    else if (kind === "find") { getEl("preset-find").value = value; getEl("preset-find").oninput({ target: getEl("preset-find") }); }
    else if (kind === "clear") getEl("preset-find-clear").onclick();
    else if (kind === "pc") Object.assign(state, value);
    else if (kind === "poll") { later += 60000; pollFn(); }
    else if (kind === "front") { later += 60000; document.hidden = true; listeners.visibilitychange(); document.hidden = false; listeners.visibilitychange(); }
    await ticks();
    out.snapshots.push(snapshot());
  }
  console.log(JSON.stringify(out));
})();
