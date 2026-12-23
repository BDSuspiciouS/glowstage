"use strict";
// Runs the phone page's own script (glowstage/ui/phone.html) outside a browser, with a stand-in for the page and for the PC,
// to see the More tab's list: the state words of each row, one part open at a time, and a part that stays open when the page redraws.
// Usage: node phone_more_runner.js <phone.html> '<options as JSON>'
// Options: state (parts of the PC's answer to replace), steps (a list: "open:countdown", "close:countdown", "type:Some name",
//   "tab:more" (a tap on a tab), "stop:show" (a tap on a row's button), "state:{json}" (the PC's answer changes), "poll" (the page asks the PC and redraws)).
//   "late:show" (the same, its answer comes at "arrive"), "press:show" (a tap on any button by its id), "latepress:show" (the same, answered
//   at "arrive"), "hold:focus-start" (that button has the keyboard's focus)
// Prints one JSON object: a snapshot after the start and after every step.
const fs = require("fs"), vm = require("vm");
const [file, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson || "{}");
const html = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
const code = /<script>([\s\S]*?)<\/script>/.exec(html)[1];
const PARTS = [...html.matchAll(/ id="part-(\w+)"/g)].map(m => m[1]);
const FOLDS = [...html.matchAll(/<details id="part-(\w+)"/g)].map(m => m[1]);

const textOf = el => (typeof el === "string" ? el : el._text + el.children.map(textOf).join(""));
function makeEl(id) {
  const attrs = {}, classes = new Set();
  let open = false;
  const st = {
    id, hidden: false, dataset: {}, children: [], style: {}, tabIndex: 0, className: "", disabled: false, value: "", _text: "", attrs, focused: 0, classes,
    classList: { add: c => classes.add(c), remove: c => classes.delete(c), toggle: (c, on) => { if (on === undefined ? !classes.has(c) : on) classes.add(c); else classes.delete(c); }, contains: c => classes.has(c) },
    setAttribute(k, v) { attrs[k] = String(v); }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
    append(...a) { st.children.push(...a); },
    // (what is taken out of the page can't be found by its id any more, as in a browser: see getEl)
    replaceChildren(...a) {
      for (const c of st.children) if (c && typeof c === "object" && (c.parent || st) === st) c.gone = true;      // (one that moved to another list is there now)
      for (const c of a) if (c && typeof c === "object") { c.gone = false; c.parent = st; }
      st.children = a;
    },
    focus() { st.focused++; }, click() {}, addEventListener() {},
    // (a row below Looks sits 150 px higher while Looks is open: so closing Looks moves it down, as in a browser)
    getBoundingClientRect: () => ({ top: 400 - (id !== "summary-of-looks" && els["part-looks"] && els["part-looks"].open ? 150 : 0) }),
    querySelector(sel) {
      if (sel === "summary") return getEl("summary-of-" + id);
      const want = sel.replace(/^\./, "");
      const find = el => { for (const c of el.children) { if (typeof c === "string") continue; if ((c.className || "").split(" ").includes(want)) return c; const d = find(c); if (d) return d; } return null; };
      return find(st);
    },
  };
  // (a <details> fires "toggle" after its open changes, like a browser does; here at once)
  Object.defineProperty(st, "open", { get: () => open, set: v => { v = !!v; if (v !== open) { open = v; if (typeof st.ontoggle === "function") st.ontoggle(); } } });
  Object.defineProperty(st, "textContent", { get: () => textOf(st), set: v => { st._text = String(v); st.children = []; } });
  Object.defineProperty(st, "firstChild", { get: () => st.children[0] || null });
  return new Proxy(st, { get: (t, k) => (k in t ? t[k] : undefined), set: (t, k, v) => { t[k] = v; return true; } });
}
const els = {};
const rowOf = id => { const m = /^(?:state|part|stop)-(\w+)$/.exec(id); return m && els[m[1] === "auto" ? "auto-box" : "row-" + m[1]]; };
const getEl = id => { const row = rowOf(id); if ((els[id] && els[id].gone) || (row && row.gone)) return null; return els[id] || (els[id] = makeEl(id)); };
const document = {
  getElementById: getEl, createElement: () => makeEl(""), addEventListener() {}, querySelectorAll: () => [], hidden: false, activeElement: null,
  body: makeEl("body"), head: { append() {} },
};
const loc = { search: "?k=abc", pathname: "/", hash: "" };
const history = { replaceState() {} };
const scrollBys = [];
const window = { addEventListener() {}, scrollTo() {}, scrollBy(x, y) { scrollBys.push([x, y]); } };
const localStorage = { getItem: () => null, setItem() {} };

const requests = [];
let lateNext = false, arrive = null;      // ("late:show": the answer to that tap waits for "arrive")
const base = {
  show: false, on: 1, count: 1, free: 1, brightness: 50, presets: [], active: "", groups: [],
  lights: [{ id: "kb", name: "Keyboard", on: true, brightness: 50, online: true, color: "#ffb46b" }],
  looks: [{ id: "aurora", name: "Aurora", colors: ["#2bff9a"] }, { id: "fire", name: "Fire", colors: ["#ff5a00"] }], current: { color: "", effect: "" },
  notes: [], now: 0, sound: { on: false, last: "" }, sleep: null,
  focus: { phase: "", label: "", text: "", last: "" }, busy: { on: true, state: "", text: "" },
  breathe: { phase: "", label: "", text: "", last: "", minutes: 3, lengths: [1, 3], patterns: [] }, countdown: { items: [], choices: [3, 5], full: false },
};
const state = Object.assign({}, base, options.state || {});
const fetch = async (path, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  requests.push({ path: new URL(path, "http://127.0.0.1:8000").pathname, body });
  if (body && lateNext) { lateNext = false; await new Promise(r => { arrive = r; }); }
  return { status: 200, ok: true, json: async () => (body ? { ok: true, state } : state) };
};
const RealDate = Date;
function FixedDate(...a) { return a.length ? new RealDate(...a) : new RealDate(1e12); }     // (the clock stands still: a countdown shows what it was given)
FixedDate.now = () => 1e12;
const ctx = {
  location: loc, history, document, fetch, console, window, localStorage, URLSearchParams, URL, AbortController, setTimeout: () => 0, clearTimeout() {},
  setInterval: () => 0, clearInterval() {}, Date: FixedDate, JSON, Math, Object, Set, Map, Array, String, Number, Promise, Error, TypeError,
  encodeURIComponent, decodeURIComponent,
};
vm.createContext(ctx);
const ticks = async () => { for (let n = 0; n < 12; n++) await new Promise(r => setImmediate(r)); };

const snapshot = what => ({
  what,
  states: Object.fromEntries(FOLDS.map(p => [p, getEl("state-" + p).textContent])),
  lines: Object.fromEntries(["busy", "sound", "focus"].map(p => [p, getEl(p === "focus" ? "focus-last" : p + "-note").textContent])),
  switches: Object.fromEntries(["show", "busy", "sound"].map(p => [p, getEl(p).attrs["aria-checked"]])),
  disabled: ["show", "busy", "sound"].filter(p => getEl(p).disabled),
  buttons: ["photo-btn", "find", "focus-start", "focus-skip", "focus-stop"].filter(id => !getEl(id).hidden),
  focused: ["focus-start", "focus-stop"].filter(id => getEl(id).focused),
  running: PARTS.filter(p => getEl("part-" + p).classes.has("is-running")),
  open: PARTS.filter(p => getEl("part-" + p).open),
  order: Object.fromEntries(["on", "lights", "timers"].map(g => [g, getEl("more-" + g).children.map(c => (c.id === "auto-box" ? "auto" : c.id.slice(4)))])),
  groupsHidden: { lights: !!getEl("group-lights").hidden, timers: !!getEl("group-timers").hidden },
  stops: Object.fromEntries(PARTS.filter(p => getEl("row-" + (p === "auto" ? "none" : p)).classes.has("has-stop"))
    .map(p => [p, [getEl("stop-" + p).textContent, getEl("stop-" + p).attrs["aria-label"]]])),
  typed: getEl("photo-name").value,
  scrollBys: scrollBys.slice(),
  requests: requests.filter(r => r.body).map(r => r.body),
});

(async () => {
  try { vm.runInContext(code, ctx); } catch (e) { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); return; }
  await ticks();
  const out = { parts: PARTS, snapshots: [snapshot("start")] };
  for (const step of options.steps || []) {
    const at = step.indexOf(":"), kind = at < 0 ? step : step.slice(0, at), arg = at < 0 ? "" : step.slice(at + 1);
    if (kind === "open") getEl("part-" + arg).open = true;
    else if (kind === "close") getEl("part-" + arg).open = false;
    else if (kind === "type") getEl("photo-name").value = arg;
    else if (kind === "state") Object.assign(state, JSON.parse(arg));
    else if (kind === "poll") vm.runInContext("poll()", ctx);
    else if (kind === "tab") getEl("tab-" + arg).onclick();
    else if (kind === "stop") getEl("stop-" + arg).onclick();
    else if (kind === "late") { lateNext = true; getEl("stop-" + arg).onclick(); }
    else if (kind === "arrive") arrive();
    else if (kind === "press") getEl(arg).onclick();
    else if (kind === "latepress") { lateNext = true; getEl(arg).onclick(); }
    else if (kind === "hold") { document.activeElement = getEl(arg); }
    await ticks();
    out.snapshots.push(snapshot(step));
  }
  console.log(JSON.stringify(out));
})();
