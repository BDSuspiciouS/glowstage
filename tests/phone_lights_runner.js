"use strict";
// Runs the phone page's own script (glowstage/ui/phone.html) outside a browser, with a stand-in for the page and for the PC,
// to see the Lights tab as a list: one row per light and group (color, name, state, switch), the switch that works without opening
// the row, a row that opens its controls, one open at a time, and an open row that stays open when the page redraws.
// Usage: node phone_lights_runner.js <phone.html> '<options as JSON>'
// Options: state (parts of the PC's answer to replace), steps (a list: "open:light:kb" (a tap on the row), "switch:light:kb" (a tap on its
//   switch), "slide:light:kb:70" (the slider moves), "focus:light:kb:range", "state:{json}" (the PC's answer changes), "poll" (the page
//   asks the PC and redraws), "tab:home" (a tap on a tab)).
// Prints one JSON object: a snapshot after the start and after every step.
const fs = require("fs"), vm = require("vm");
const [file, optionsJson] = process.argv.slice(2);
const options = JSON.parse(optionsJson || "{}");
const html = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
const code = /<script>([\s\S]*?)<\/script>/.exec(html)[1];

const textOf = el => (typeof el === "string" ? el : el._text + el.children.map(textOf).join(""));
function makeEl(id) {
  const attrs = {}, classes = new Set();
  const st = {
    id, hidden: false, dataset: {}, children: [], style: {}, tabIndex: 0, className: "", disabled: false, value: "", _text: "", attrs, focused: 0, classes,
    classList: { add: c => classes.add(c), remove: c => classes.delete(c), toggle: (c, on) => { if (on === undefined ? !classes.has(c) : on) classes.add(c); else classes.delete(c); }, contains: c => classes.has(c) },
    setAttribute(k, v) { attrs[k] = String(v); }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
    append(...a) { st.children.push(...a); }, replaceChildren(...a) { st.children = a; },
    focus() { st.focused++; document.activeElement = proxy; }, click() {}, addEventListener() {},
    getBoundingClientRect: () => ({ top: 400 }), querySelector: () => null,
  };
  Object.defineProperty(st, "textContent", { get: () => textOf(st), set: v => { st._text = String(v); st.children = []; } });
  Object.defineProperty(st, "firstChild", { get: () => st.children[0] || null });
  const proxy = new Proxy(st, { get: (t, k) => (k in t ? t[k] : undefined), set: (t, k, v) => { t[k] = v; return true; } });
  return proxy;
}
const els = {};
const getEl = id => els[id] || (els[id] = makeEl(id));
const document = {
  getElementById: getEl, createElement: () => makeEl(""), addEventListener() {}, querySelectorAll: () => [], hidden: false, activeElement: null,
  body: makeEl("body"), head: { append() {} },
};
const loc = { search: "?k=abc", pathname: "/", hash: "" };
const history = { replaceState() {} };
const window = { addEventListener() {}, scrollTo() {}, scrollBy() {} };
const localStorage = { getItem: () => null, setItem() {} };

const requests = [];
const base = {
  show: false, on: 1, count: 1, free: 1, brightness: 50, presets: [], active: "",
  groups: [{ key: "pc", name: "PC", on: true, brightness: 50 }],
  lights: [{ id: "kb", name: "Keyboard", on: true, brightness: 50, online: true, color: "#ffb46b" }],
  looks: [], current: { color: "", effect: "" },
  notes: [], now: 0, sound: { on: false, last: "" }, sleep: null,
  focus: { phase: "", label: "", text: "", last: "" }, busy: { on: true, state: "", text: "" },
  breathe: { phase: "", label: "", text: "", last: "", minutes: 3, lengths: [1, 3], patterns: [] }, countdown: { items: [], choices: [3, 5], full: false },
};
const state = Object.assign({}, base, options.state || {});
const fetch = async (path, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  requests.push({ path: new URL(path, "http://127.0.0.1:8000").pathname, body });
  return { status: 200, ok: true, json: async () => (body ? { ok: true, state } : state) };
};
const RealDate = Date;
function FixedDate(...a) { return a.length ? new RealDate(...a) : new RealDate(1e12); }
FixedDate.now = () => 1e12;
const ctx = {
  location: loc, history, document, fetch, console, window, localStorage, URLSearchParams, URL, AbortController, setTimeout: fn => { timers.push(fn); return timers.length; }, clearTimeout() {},
  setInterval: () => 0, clearInterval() {}, Date: FixedDate, JSON, Math, Object, Set, Map, Array, String, Number, Promise, Error, TypeError,
  encodeURIComponent, decodeURIComponent,
};
const timers = [];
vm.createContext(ctx);
const ticks = async () => { for (let n = 0; n < 12; n++) await new Promise(r => setImmediate(r)); };

// (the page's tree: box > item > [top > [main > [dot?, name, sep, state], switch], body > [row > [range, num], color button?, picker?]])
function rowsOf(boxId) {
  return getEl(boxId).children.map(item => {
    const [top, body] = item.children, [main, sw] = top.children;
    const named = c => main.children.find(x => x.className === c);
    const range = body.children[0].children[0], num = body.children[0].children[1];
    const colorBtn = body.children.find(x => x.className === "chip");
    return {
      reason: (body.children.find(x => x.className === "hint") || {}).hidden === false ? textOf(body.children.find(x => x.className === "hint")) : "",
      slider: !body.children[0].hidden,
      cls: item.className, name: named("name").textContent, state: named("state").textContent, stateClass: [...named("state").classes],
      dot: named("dot") ? named("dot").style.background : null, main: { type: main.type, cls: main.className, expanded: main.attrs["aria-expanded"], controls: main.attrs["aria-controls"], label: main.attrs["aria-label"] || null, text: main.textContent },
      sw: { type: sw.type, role: sw.attrs.role, checked: sw.attrs["aria-checked"], label: sw.attrs["aria-label"], disabled: sw.disabled },
      bodyId: body.id, bodyHidden: body.hidden, range: { label: range.attrs["aria-label"], value: range.value, disabled: range.disabled, text: range.attrs["aria-valuetext"] }, num: num.textContent,
      color: colorBtn ? { label: colorBtn.attrs["aria-label"], disabled: colorBtn.disabled } : null,
      nodes: { main, sw, range, colorBtn },
    };
  });
}
const find = (boxId, key) => {
  const [kind, id] = [key.split(":")[0], key.split(":").slice(1).join(":")];
  const box = kind === "group" ? "groups" : "lights";
  return rowsOf(box).find(r => r.bodyId === `body-${kind}-${id.replace(/[^\w-]/g, "_")}`);
};
const snapshot = what => {
  const strip = r => { const { nodes, ...rest } = r; return rest; };
  return {
    what, lights: rowsOf("lights").map(strip), groups: rowsOf("groups").map(strip),
    lightsHidden: getEl("lights-box").hidden, groupsHidden: getEl("groups-box").hidden,
    requests: requests.filter(r => r.body).map(r => r.body),
    focus: (() => { for (const box of ["lights", "groups"]) for (const r of rowsOf(box)) for (const [k, n] of Object.entries(r.nodes)) if (n && n === document.activeElement) return `${box}:${r.name}:${k}`; return ""; })(),
  };
};

(async () => {
  try { vm.runInContext(code, ctx); } catch (e) { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); return; }
  await ticks();
  const out = { snapshots: [snapshot("start")] };
  for (const step of options.steps || []) {
    const parts = step.split(":"), kind = parts[0];
    if (kind === "open" || kind === "switch" || kind === "slide" || kind === "focus") {
      const key = `${parts[1]}:${parts[2]}`, r = find(null, key);
      if (kind === "open") r.nodes.main.onclick();
      else if (kind === "switch") r.nodes.sw.onclick();
      else if (kind === "slide") { r.nodes.range.value = parts[3]; r.nodes.range.oninput(); r.nodes.range.dataset.drag = "1"; timers.splice(0).forEach(fn => fn()); }
      else if (kind === "focus") r.nodes[parts[3]].focus();
    } else if (kind === "tab") getEl("tab-" + parts[1]).onclick();
    else if (kind === "state") Object.assign(state, JSON.parse(step.slice(6)));
    else if (kind === "poll") vm.runInContext("poll()", ctx);
    await ticks();
    out.snapshots.push(snapshot(step));
  }
  console.log(JSON.stringify(out));
})();
