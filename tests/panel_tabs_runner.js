"use strict";
/* Runs the panel's tab code (cut out of glowstage/ui/app.js) with a small stand-in for the page, for
   tests/test_panel_tabs.py: reads {devices, steps} from stdin, prints what the tab strip shows after each step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start, end) {
  const a = app.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = app.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return app.slice(a, b + 1 + end.length);
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const keyHandlers = [];
const document = { activeElement: null, addEventListener: (type, fn) => { if (type === "keydown") keyHandlers.push(fn); },
  querySelectorAll: sel => sel === ".tabs button" ? buttons : [] };
const el = id => ({ id, hidden: false, tabIndex: 0, attrs: {}, textContent: "", focus() { document.activeElement = this; },
  setAttribute(k, v) { this.attrs[k] = v; }, contains(x) { return x === this || x === this.child; } });
const strip = { querySelectorAll: () => buttons };
const buttons = ["color", "effects", "native"].map(t => Object.assign(el("tabbtn-" + t), {
  dataset: { tab: t }, click() { ctx.api.switchTab(t); }, getAttribute: () => "tab",
  closest(sel) { return sel.startsWith('[role="tablist"]') ? strip : this; },
}));
const els = {};
for (const b of buttons) els["#" + b.id] = b;
for (const t of ["color", "effects", "native"]) els["#tab-" + t] = el("tab-" + t);
els["#tab-native"].child = el("native-search");
const title = el("title");
els["#native-empty"] = Object.assign(el("native-empty"), { querySelector: () => title });
els["#native-body"] = el("native-body");

const S = { data: { devices: input.devices }, selected: null, tab: "color", tabWanted: "color", tabFor: null, sheetOpen: true, native: {} };
const ctx = { S, JSON, Object, String, Date, document, $: sel => els[sel], toast() {}, callRaw: () => new Promise(() => {}),
  byId: id => S.data.devices.find(d => d.id === id), render: () => ctx.api.syncTabs() };
vm.createContext(ctx);
vm.runInContext([cut("function nativeDevice() {", "}"), app.slice(app.indexOf("const OWN_EFFECT_KINDS"), app.indexOf("\nconst nativeAsk")),
  "const nativeAsk = {}; const NATIVE_RETRY_MS = 10000;", cut("async function renderNative() {", "}"),
  cut("function bindRovingKeys() {", "}"), cut("function syncTabs() {", "}"), cut("function switchTab(tab) {", "}"),
  "this.api = { syncTabs, switchTab, renderNative, bindRovingKeys };"].join("\n"), ctx);
ctx.api.bindRovingKeys();

const out = [];
for (const step of input.steps) {
  if ("select" in step) { S.selected = step.select; ctx.api.syncTabs(); }
  else if (step.open) { S.tabFor = null; ctx.api.syncTabs(); }
  else if (step.tab) ctx.api.switchTab(step.tab);
  else if (step.poll) ctx.api.syncTabs();
  else if (step.set) Object.assign(ctx.byId(step.set[0]), step.set[1]);
  else if (step.focus) document.activeElement = step.focus === "search" ? els["#tab-native"].child : els["#tabbtn-" + step.focus];
  else if (step.key) keyHandlers.forEach(fn => fn({ key: step.key, target: document.activeElement, preventDefault() {} }));
  else if (step.draw) ctx.api.renderNative();
  const shown = buttons.filter(b => !b.hidden);
  out.push({
    tabs: shown.map(b => b.dataset.tab), tab: S.tab,
    selected: shown.filter(b => b.attrs["aria-selected"] === "true").map(b => b.dataset.tab),
    stops: shown.filter(b => b.tabIndex === 0).map(b => b.dataset.tab),
    panels: ["color", "effects", "native"].filter(t => !els["#tab-" + t].hidden),
    focus: document.activeElement && document.activeElement.id,
    empty: els["#native-empty"].hidden ? "" : title.textContent, body: !els["#native-body"].hidden,
  });
}
console.log(JSON.stringify(out));
