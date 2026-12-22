"use strict";
/* Runs Setup -> Lights (cut out of the real glowstage/ui/setup.js and app.js) over a very small stand-in for the page, for
   tests/test_setup_lights.py: reads one JSON case from stdin, prints one JSON answer. The stand-in has just what a row and its
   More menu use: elements with attributes and listeners, a document with a focus, and events that bubble. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const setup = read("setup.js"), app = read("app.js");

function cut(src, start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
const line = (src, start) => { const a = src.indexOf(start); if (a < 0) throw new Error("not found: " + start); return src.slice(a, src.indexOf("\n", a)); };

// ---- the page ----
class El {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.parent = null; this.listeners = {}; this.style = {}; this.textContent = ""; }
  set className(v) { this.attrs.class = v; }
  get className() { return this.attrs.class || ""; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  get disabled() { return "disabled" in this.attrs; }
  get open() { return "open" in this.attrs; }
  set open(v) { if (!!v === this.open) return; if (v) this.attrs.open = ""; else delete this.attrs.open; fire(this, "toggle"); }
  get tagName() { return this.tag.toUpperCase(); }
  get parentElement() { return this.parent; }
  get classList() { const el = this, names = () => (el.attrs.class || "").split(" ");
    return { contains: c => names().includes(c), add: c => { el.attrs.class = [...names(), c].join(" "); }, remove: c => { el.attrs.class = names().filter(n => n !== c).join(" "); } }; }
  closest(sel) { for (let n = this; n; n = n.parent) if (sel.split(", ").includes(n.tag) || (sel === "#settings-body" && n.attrs.id === "settings-body")) return n; return null; }
  matches(sel) { return sel.split(", ").includes(this.tag); }
  scrollIntoView() {}
  querySelector() { const stack = [...this.kids]; while (stack.length) { const n = stack.shift(); if (!n || typeof n !== "object") continue; if (["input", "select", "button", "textarea"].includes(n.tag) && !n.disabled) return n; stack.unshift(...n.kids); } return null; }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n === doc.documentElement; }
  append(...more) { for (const k of more.flat(Infinity)) { if (k == null || k === false) continue; if (typeof k === "object") { k.remove(); k.parent = this; } this.kids.push(k); } }
  replaceChildren(...more) { this.kids = []; this.append(...more); }
  remove() { if (this.parent) { this.parent.kids = this.parent.kids.filter(k => k !== this); this.parent = null; } }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter(f => f !== fn); }
  focus() { if (!this.disabled && this.isConnected) doc.activeElement = this; }
  getBoundingClientRect() { return { left: 900, right: 960, top: 100, bottom: 130, width: 60, height: 30 }; }
  get offsetWidth() { return 200; }
  get offsetHeight() { return 160; }
  querySelectorAll(sel) {
    const role = /^\[role=(\w+)\]$/.exec(sel);
    const out = [];
    const walk = n => { for (const k of n.kids) if (k && typeof k === "object") { if (role && k.attrs.role === role[1]) out.push(k); walk(k); } };
    walk(this);
    return out;
  }
}
const doc = { activeElement: null, listeners: {},
  createElement: tag => new El(tag), createElementNS: (ns, tag) => new El(tag),
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
  removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter(f => f !== fn); } };
doc.documentElement = new El("html");
doc.body = new El("body");
doc.documentElement.append(doc.body);
doc.activeElement = doc.body;

/** An event goes up from `node` through its parents (until something stops it), then to the document. */
function fire(node, type, props = {}) {
  const e = { type, target: node, defaultPrevented: false, stopped: false, ...props,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } };
  if (type === "pointerdown") {                                   // (the document hears it first: a capturing listener)
    for (const fn of doc.listeners[type] || []) fn(e);
    return e;
  }
  for (let n = node; n && !e.stopped; n = n.parent) for (const fn of n.listeners[type] || []) fn(e);
  if (!e.stopped) for (const fn of doc.listeners[type] || []) fn(e);
  return e;
}
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const textOf = n => typeof n === "string" ? n : [n.textContent || "", ...n.kids.map(textOf)].join("");

// ---- the app around it ----
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [];
const rec = name => (...a) => { calls.push([name, ...a]); };
const S = { data: {
  devices: input.devices, hubs: [], groups: input.groups || [], settings: {}, stage: input.stage || {}, locked: input.locked || [],
  drivers: [{ kind: "wled", title: "WLED" }, { kind: "hue", title: "Philips Hue" }], presets: [], touchChoices: [["none", "Nothing"]] } };
Object.assign(S.data.settings, input.settings || {});
S.page = "setup"; S.setupTab = "lights";
const win = { innerWidth: 1200, innerHeight: 800, listeners: {},
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
  removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter(f => f !== fn); } };
const ctx = { S, document: doc, window: win, SVG_NS: "http://www.w3.org/2000/svg", Object, Set, Map, Array, String, Number, Math, JSON,
  $: () => null, isLocked: id => (S.data.locked || []).includes(id), byId: id => S.data.devices.find(d => d.id === id),
  stripMeta: d => d.paired === false ? { text: "Not paired", warn: true } : !d.online ? { text: d.error || "Offline", warn: true } : { text: "Off" },
  toggleLock: rec("toggleLock"), openBalanceDialog: rec("openBalanceDialog"), openPairDialog: rec("openPairDialog"), openRenameDialog: rec("openRenameDialog"),
  openModal: rec("openModal"), toast: rec("toast"), refresh: async () => {}, clamp: Math.min, callDone: async () => true,
  call: async (...a) => { calls.push(["call", ...a]); }, callRaw: async (...a) => { calls.push(["callRaw", ...a]); return { ok: true }; },
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")), groupsPart: () => null, plural: (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`,
  setTimeout, clockTime: () => "14:20", openDropAdvice: l => calls.push(["openDropAdvice", l[0].id]), smoothScroll: () => "auto", showSetupTab: () => {}, SETUP_TABS: [] };
vm.createContext(ctx);
vm.runInContext([
  cut(app, "function h(tag", "}"), cut(app, "function icon(name) {", "}"),
  line(setup, "const driverOf = "), line(setup, "const hubOf = "),
  cut(setup, "function foldable(", "}"), cut(setup, "function moreInfo(", "}"),
  cut(setup, "function kindTitle(", "}"), cut(setup, "function placeTape(", "}"),
  cut(setup, "function presetGroups(", "}"), cut(setup, "function optionNodes(", "}"),
  line(setup, "const TOUCH_GESTURES = "), cut(setup, "function touchBlock(", "}"), cut(setup, "function balanceHint(", "}"),
  setup.slice(setup.indexOf("let actionMenu = null;"), setup.indexOf("/** The window to rename a light")),
  cut(setup, "function lightAddress(", "}"), cut(setup, "function lightModel(", "}"), cut(setup, "function channelsOf(", "}"),
  cut(setup, "function rowFold(", "}"), line(setup, "const lightsChanged = "), cut(setup, "function appTucked(", "}"),
  line(app, "const dropWhen = "), cut(setup, "function unfoldTo(", "}"), cut(app, "function foundFlash(", "}"), cut(app, "function landOn(", "}"),
  cut(setup, "function lightsSection() {", "}"),
  "this.land = landOn;",
  "this.draw = lightsSection; this.act = lightActions; this.more = moreButton;",
].join("\n"), ctx);

const page = ctx.draw();
const body = new El("div"); body.setAttribute("id", "settings-body"); body.append(page); doc.body.append(body);
if (input.case === "open") ctx.$ = () => body;
const rows = all(page, n => n.attrs.class === "dev-row");
const cls = (root, c) => all(root, n => (n.attrs.class || "").split(" ").includes(c));
const mine = id => rows.find(r => all(r, n => n.attrs["aria-label"] === `Find ${ctx.byId(id).name}: flash it for a few seconds`).length);
const buttons = root => all(root, n => n.tag === "button").map(b => [textOf(b).trim(), b.attrs["aria-label"] || ""]);
const menuItems = () => all(doc.body, n => n.attrs.role === "menuitem");
const moreOf = id => all(mine(id), n => n.attrs["aria-haspopup"] === "menu")[0];
const key = (node, k) => fire(node, "keydown", { key: k });
const out = {};

if (input.case === "rows") {
  out.rows = rows.map(r => ({
    name: all(r, n => n.attrs.class === "dev-name").map(textOf)[0],
    sub: cls(r, "dev-sub").map(textOf)[0],
    title: cls(r, "dev-sub")[0].attrs.title,
    why: cls(r, "dev-why").map(textOf).join(""),
    dot: cls(r, "dev-dot")[0].attrs.class,
    opens: cls(r, "light-open").map(b => [textOf(b), b.attrs["aria-label"], b.attrs["aria-expanded"], b.attrs.class]),
    side: buttons(all(r, n => n.attrs.class === "dev-side")[0]),
    tape: all(r, n => n.attrs.class === "tape").map(textOf)[0],
    folds: all(r, n => n.tag === "details").map(n => textOf(n.kids[0])),
    nameBoxes: all(r, n => n.tag === "input" && n.attrs.class === "text-input").length,
  }));
  out.text = textOf(page);
  out.names = all(page, n => true).flatMap(n => [n.attrs["aria-label"], n.attrs.title].filter(Boolean)).join(" | ");
} else if (input.case === "settings") {
  // (which of the two settings are in view, and what the line of the fold calls the rest)
  const fold = all(page, n => n.attrs["data-fold"] === "lights-more")[0];
  const label = n => textOf(n).trim();
  const rowsIn = root => cls(root, "toggle-row").map(r => textOf(r.kids[0]));
  out.summary = label(fold.kids[0]);
  out.folded = rowsIn(fold);
  out.shown = page.kids.filter(k => (k.attrs.class || "") === "toggle-row").map(r => textOf(r.kids[0]));
  out.how = all(fold, n => n.tag === "summary").map(label);
  out.text = textOf(page);
} else if (input.case === "open") {
  const button = cls(mine(input.id), "light-open")[0], fold = all(mine(input.id), n => n.attrs.id === button.attrs["aria-controls"])[0];
  const state = () => [fold.open, button.attrs["aria-expanded"]];
  out.before = state();
  button.listeners.click[0](); out.clicked = state();
  out.kept = ctx.S.unfolded.has(fold.attrs["data-fold"]);
  const again = ctx.draw();
  out.redrawn = all(again, n => n.attrs.id === fold.attrs.id)[0].open;
  button.listeners.click[0](); out.closed = state();
  // (a jump from the search lands on a setting inside the closed block: it opens)
  const target = all(mine(input.id), n => n.attrs["data-find"] === input.find)[0];
  out.landed = ctx.land(target);
  out.jumped = state();
  out.focused = fold.contains(doc.activeElement);
} else if (input.case === "what") {
  const b = all(mine(input.id), n => n.tag === "button" && textOf(n) === "What to do")[0];
  b.listeners.click[0]();
  out.calls = calls;
  out.label = b.attrs["aria-label"];
} else if (input.case === "menu") {
  const note = () => all(doc.body, n => n.attrs.class === "pop-note").map(textOf);
  const more = moreOf(input.id);
  more.listeners.click[0]();
  out.expanded = more.attrs["aria-expanded"];
  out.menu = all(doc.body, n => n.attrs.role === "menu").map(m => ({ label: m.attrs["aria-label"] }));
  out.items = menuItems().map(i => [textOf(i).trim(), i.attrs["aria-label"], i.attrs.role, i.disabled]);
  out.focusOnFirst = doc.activeElement === menuItems()[0];
  out.haspopup = more.attrs["aria-haspopup"];
  out.label = more.attrs["aria-label"];
  out.sideAfter = buttons(all(mine(input.id), n => n.attrs.class === "dev-side")[0]).map(b => b[0]);
  out.note = note();
} else if (input.case === "keys") {
  const more = moreOf(input.id);
  key(more, "ArrowDown");                                          // (opens it, from the keyboard)
  const items = menuItems().filter(i => !i.disabled);
  out.opened = menuItems().length > 0;
  out.first = doc.activeElement === items[0];
  key(doc.activeElement, "ArrowDown");
  out.second = doc.activeElement === items[1];
  key(doc.activeElement, "ArrowUp"); key(doc.activeElement, "ArrowUp");
  out.wrapsToLast = doc.activeElement === items[items.length - 1];
  key(doc.activeElement, "Home");
  out.home = doc.activeElement === items[0];
  const esc = key(doc.activeElement, "Escape");
  out.closed = menuItems().length === 0;
  out.focusBack = doc.activeElement === more;
  out.escStopped = esc.stopped;                                    // (the page's own Esc handler does not also run)
  out.expandedAfter = more.attrs["aria-expanded"];
  more.listeners.click[0]();                                       // (open again, then a click elsewhere)
  out.reopened = menuItems().length > 0;
  fire(doc.body, "pointerdown", {});
  out.outsideCloses = menuItems().length === 0;
  more.listeners.click[0]();
  fire(menuItems()[0], "pointerdown", {});                         // (inside it does not close it)
  out.insideStays = menuItems().length > 0;
  more.listeners.click[0]();                                       // (the button again closes it)
  out.toggles = menuItems().length === 0;
  out.windowListeners = (win.listeners.resize || []).length + (win.listeners.scroll || []).length;
  out.docListeners = (doc.listeners.pointerdown || []).length;
} else if (input.case === "pick") {
  const more = moreOf(input.id);
  more.listeners.click[0]();
  const item = menuItems().find(i => textOf(i).trim().startsWith(input.item));
  item.listeners.click[0]();
  await_(() => {
    out.calls = calls;
    out.closed = menuItems().length === 0;
    out.focus = doc.activeElement === more;
  });
} else if (input.case === "twoMenus") {
  moreOf(input.id).listeners.click[0]();
  moreOf(input.other).listeners.click[0]();
  out.open = all(doc.body, n => n.attrs.role === "menu").length;
}

function await_(fn) { setTimeout(() => { fn(); console.log(JSON.stringify(out)); }, 5); }
if (input.case !== "pick") console.log(JSON.stringify(out));
