"use strict";
// Runs the phone page's own script (glowstage/ui/phone.html) outside a browser, with a stand-in for the page and for the PC,
// to see how the tab bar and the "running" line behave.
// Usage: node phone_tabs_runner.js <phone.html> '<options as JSON>'
// Options: hash (the address's #...), stored ("home" / "lights" / "more" in the phone's storage, or "blocked" when storage throws),
//   state (parts of the PC's answer to replace), steps (a list: "click:more", "key:more:ArrowLeft", "hash:#lights", "stop:focus").
// Prints one JSON object: a snapshot after the start and after every step.
const fs = require("fs"), vm = require("vm");
const [file, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson || "{}");
const html = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
const code = /<script>([\s\S]*?)<\/script>/.exec(html)[1];

const textOf = el => (typeof el === "string" ? el : el._text + el.children.map(textOf).join(""));
function makeEl(id) {
  const attrs = {};
  const st = {
    id, hidden: false, dataset: {}, children: [], style: {}, tabIndex: 0, className: "", disabled: false, value: "", _text: "", attrs, focused: 0,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    setAttribute(k, v) { attrs[k] = String(v); }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
    append(...a) { st.children.push(...a); }, replaceChildren(...a) { st.children = a; },
    focus() { st.focused++; }, click() {}, addEventListener() {}, querySelector(sel) {
      const want = sel.replace(/^\./, "");
      const find = el => { for (const c of el.children) { if (typeof c === "string") continue; if ((c.className || "").split(" ").includes(want)) return c; const d = find(c); if (d) return d; } return null; };
      return find(st);
    },
  };
  Object.defineProperty(st, "textContent", { get: () => textOf(st), set: v => { st._text = String(v); st.children = []; } });
  Object.defineProperty(st, "firstChild", { get: () => st.children[0] || null });
  return new Proxy(st, { get: (t, k) => (k in t ? t[k] : undefined), set: (t, k, v) => { t[k] = v; return true; } });
}
const els = {};
const getEl = id => els[id] || (els[id] = makeEl(id));
const document = {
  getElementById: getEl, createElement: () => makeEl(""), addEventListener() {}, querySelectorAll: () => [], hidden: false, activeElement: null,
  body: makeEl("body"), head: { append() {} },
};
const loc = { search: "?k=abc", pathname: "/", hash: options.hash || "" };
const replaced = [];
const history = { replaceState(_s, _t, path) { replaced.push(path); const i = path.indexOf("#"); loc.hash = i < 0 ? "" : path.slice(i); } };
const listeners = {}, scrolls = [], store = {};
const window = { addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); }, scrollTo(x, y) { scrolls.push([x, y]); } };
const localStorage = options.stored === "blocked"
  ? { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } }
  : { getItem: k => (k in store ? store[k] : null), setItem(k, v) { store[k] = String(v); } };
if (options.stored && options.stored !== "blocked") store["glowstage-phone-tab"] = options.stored;

const requests = [];
const base = {
  show: false, on: 1, count: 1, free: 1, brightness: 50, presets: [], active: "", groups: [],
  lights: [{ id: "kb", name: "Keyboard", on: true, brightness: 50, online: true, color: "#ffb46b" }],
  looks: [], current: { color: "", effect: "" }, notes: [], now: 0, sound: { on: false }, sleep: null,
  focus: { phase: "", label: "", text: "", last: "" }, busy: { on: true, state: "", text: "" },
  breathe: { phase: "", label: "", text: "", last: "", minutes: 3, lengths: [1, 3], patterns: [] }, countdown: { items: [], choices: [3, 5], full: false },
};
const state = Object.assign({}, base, options.state || {});
const fetch = async (path, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  requests.push({ path: new URL(path, "http://127.0.0.1:8000").pathname, body });
  return { status: 200, ok: true, json: async () => (body ? { ok: true, state } : state) };
};
const ctx = {
  location: loc, history, document, fetch, console, window, localStorage, URLSearchParams, URL, AbortController, setTimeout: () => 0, clearTimeout() {},
  setInterval: () => 0, clearInterval() {}, Date, JSON, Math, Object, Set, Map, Array, String, Number, Promise, Error, TypeError,
  encodeURIComponent, decodeURIComponent,
};
vm.createContext(ctx);
const ticks = async () => { for (let n = 0; n < 12; n++) await new Promise(r => setImmediate(r)); };

const TABS = ["home", "lights", "more"];
const snapshot = what => ({
  what,
  hidden: Object.fromEntries(TABS.map(t => [t, !!getEl("panel-" + t).hidden])),
  selected: Object.fromEntries(TABS.map(t => [t, getEl("tab-" + t).getAttribute("aria-selected")])),
  tabIndex: Object.fromEntries(TABS.map(t => [t, getEl("tab-" + t).tabIndex])),
  focused: Object.fromEntries(TABS.map(t => [t, getEl("tab-" + t).focused])),
  stored: store["glowstage-phone-tab"] === undefined ? null : store["glowstage-phone-tab"],
  hash: loc.hash, scrolls: scrolls.length, replaced: replaced.slice(),
  runningHidden: !!getEl("running").hidden,
  running: getEl("running").children.map(r => ({ key: r.dataset.key, text: textOf(r.children[0]), stop: r.children[1].getAttribute("aria-label") })),
  requests: requests.filter(r => r.body).map(r => r.body),
  lightsDrawn: getEl("lights").children.length,
});

(async () => {
  try { vm.runInContext(code, ctx); } catch (e) { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); return; }
  await ticks();
  const out = { snapshots: [snapshot("start")] };
  for (const step of options.steps || []) {
    const [kind, a, b] = step.split(":");
    if (kind === "click") getEl("tab-" + a).onclick();
    else if (kind === "key") getEl("tab-" + a).onkeydown({ key: b, preventDefault() {} });
    else if (kind === "hash") { loc.hash = step.slice(5); for (const fn of listeners.hashchange || []) fn(); }
    else if (kind === "stop") { const row = getEl("running").children.find(r => r.dataset.key === a); row.children[1].onclick(); }
    await ticks();
    out.snapshots.push(snapshot(step));
  }
  console.log(JSON.stringify(out));
})();
