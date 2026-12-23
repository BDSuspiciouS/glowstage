"use strict";
/* Draws Setup → Keyboard (and App beside it) with the page's own h() and the real glowstage/ui/setup.js, for
   tests/test_setup_keyboard.py: reads one JSON case from stdin ({settings, devices, taken, keys, press, jump}), prints what
   the tab says and what a press or a jump did. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const setup = read("setup.js"), app = read("app.js");
const cut = (start, src = app) => { const a = src.indexOf(start); return src.slice(a, src.indexOf("\n}\n", a) + 3); };

class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.attrs = {}; this.children = []; this.parentElement = null; this.on = {}; this.own = ""; this.style = {}; this.hidden = false; }
  set className(v) { this.attrs.class = v; }
  get className() { return this.attrs.class || ""; }
  get classList() { return { contains: c => this.className.split(" ").includes(c) }; }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => (typeof c === "string" ? c : c.textContent)).join(""); }
  get id() { return this.attrs.id || ""; }
  get type() { return this.attrs.type; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "hidden") this.hidden = true; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k, f) { this.on[k] = f; }
  append(...kids) { for (const k of kids) { const n = k instanceof Node ? k : String(k); if (n instanceof Node) n.parentElement = this; this.children.push(n); } }
  prepend(k) { k.parentElement = this; this.children.unshift(k); }
  all() { return this.children.filter(c => c instanceof Node).flatMap(c => [c, ...c.all()]); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (sel[0] === "." ? n.classList.contains(sel.slice(1)) : n.tagName === sel.toUpperCase()) return n; return null; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) { return this.all().filter(n => (sel.endsWith("[role=tab]") && n.attrs.role === "tab")
    || n.tagName === sel.toUpperCase() || (sel[0] === "." && n.classList.contains(sel.slice(1)))); }
  focus() { calls.push(["focus", this.attrs["aria-label"] || this.tagName]); }
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [];
const body = new Node("div");
const S = { page: "setup", setupTab: input.tab || "lights", settingsSig: "x", unfolded: new Set(), data: {
  settings: input.settings || {}, devices: input.devices || [], hotkeysTaken: input.taken || [], hotkeyKeys: input.keys || [], about: {},
  updating: {}, service: { setup: false }, games: {},
  lockKeys: input.boards || {}, micMute: { keys: [{ id: "pause", label: "Pause" }], ...(input.boards || {}) },
  signalKeys: { keys: [{ id: "insert", label: "Insert" }], signals: [{ label: "Busy", setting: "signal_keys_busy", key: "insert" }] },
  volumeKeys: {}, timerKeys: {}, gameKeys: {}, hotkeyGlow: { mods: "Ctrl+Alt+Shift" } } };
const noop = () => {};
const ctx = { S, console, JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise,
  document: { createElement: tag => new Node(tag), documentElement: { style: { setProperty: noop } } }, window: { addEventListener: noop },
  localStorage: { getItem: () => null, setItem: noop }, setTimeout: noop, clearTimeout: noop,
  $: sel => (sel === "#settings-body" ? body : null), PAINT_ID: "my_keyboard", UI_ZOOMS: [100],
  send: (ids, patch, key, named) => calls.push(["send", ids, patch, key, named]),
  openPaintKeys: (id, begin) => { calls.push(["openPaintKeys", id]); if (input.paint) begin(); }, byId: id => S.data.devices.find(d => d.id === id), openKeys: noop, openWizard: noop, openCheck: noop, openReport: noop, openSupport: noop, closeSettings: noop,
  callRaw: async () => ({ ok: true }), call: async () => undefined, refresh: async () => {}, toast: noop };
vm.createContext(ctx);
vm.runInContext(cut("function h(tag") + cut("function anywhereKeys()") + setup
  + "\nthis.pieces = { keyboardSection, appSection, buildSetupTabs, unfoldTo };", ctx);

ctx.openHotkeys = () => calls.push(["openHotkeys"]);             // (setup.js has its own: the window it opens isn't drawn here)
let keyboard = ctx.pieces.keyboardSection();
if (input.then) {                                     // (something is switched while you look at the tab: it is drawn again)
  Object.assign(S.data.settings, input.then);
  keyboard = ctx.pieces.keyboardSection();
}
const appTab = ctx.pieces.appSection();
const all = [keyboard, ...keyboard.all()];
const folded = n => { for (let p = n.parentElement; p; p = p.parentElement) if (p.tagName === "DETAILS") return true; return false; };
const marks = sec => [sec, ...sec.all()].filter(n => n.attrs["data-find"]).map(n => n.attrs["data-find"]);
const said = [];                                        // every text and name on the two tabs
for (const n of [...all, appTab, ...appTab.all()]) {
  if (n.own) said.push(n.own);
  for (const k of n.children) if (typeof k === "string") said.push(k);
  for (const a of ["aria-label", "title", "placeholder"]) if (n.attrs[a]) said.push(n.attrs[a]);
}
// (the lines of the list, top to bottom, with the heading each one stands under)
const lines = [];
let under = "";
for (const part of keyboard.children.filter(c => c instanceof Node)) {
  if (part.tagName === "H4") under = part.textContent;
  for (const row of part.children.filter(c => c instanceof Node && c.classList.contains("auto-line"))) {
    const said = row.all().find(n => n.classList.contains("status-line"));
    const control = row.children.find(c => c.classList.contains("game-control"));
    const fold = row.children.find(c => c.tagName === "DETAILS");
    lines.push({ key: row.attrs["data-find"], group: under, text: said.textContent, fold: !!fold, open: !!fold && fold.attrs.open !== undefined,
      problem: said.all().some(n => n.classList.contains("is-warn")), buttons: control.all().filter(n => n.tagName === "BUTTON").map(n => n.textContent),
      lists: row.all().filter(n => n.tagName === "SELECT").map(n => n.attrs["aria-label"]) });
  }
}
const out = {
  lines,
  marks: marks(keyboard), appMarks: marks(appTab), said,
  inView: all.filter(n => n.attrs["data-find"] && !folded(n)).map(n => n.attrs["data-find"]),
  hints: all.filter(n => n.tagName === "P" && !folded(n)).map(n => n.textContent),
  inside: all.filter(n => n.tagName === "P" && folded(n)).map(n => n.textContent),
  subs: all.filter(n => n.tagName === "SMALL").map(n => n.textContent),
  folds: all.filter(n => n.tagName === "SUMMARY").map(n => n.textContent),
  keys: all.filter(n => n.tagName === "UL").flatMap(u => u.children.map(li => li.children.map(c => c.textContent))),
  paint: all.filter(n => n.attrs["data-find"] === "paint-keys").flatMap(r => r.all().filter(n => n.tagName === "BUTTON").map(b => b.textContent)),
};

if (input.press) {
  const button = all.find(n => n.tagName === "BUTTON" && n.textContent === input.press);
  button.on.click({ currentTarget: button });
  out.opened = [...S.unfolded];
}
if (input.jump) {
  body.append(appTab);
  body.prepend(keyboard);
  ctx.pieces.buildSetupTabs(body);
  out.before = { keyboard: keyboard.hidden, app: appTab.hidden };
  ctx.pieces.unfoldTo(body.all().find(n => n.attrs["data-find"] === input.jump));
  out.after = { keyboard: keyboard.hidden, app: appTab.hidden, tab: S.setupTab };
}
out.calls = calls;
console.log(JSON.stringify(out));
