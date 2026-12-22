"use strict";
/* Runs the Effects tab's list of looks ("Used last", the jumps to a group, the pulse block), cut out of glowstage/ui/app.js,
   with the page's own h() and fill, for tests/test_look_used.py: reads {effects, recent, devices, steps} as JSON from stdin,
   prints one state per step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const fn = start => cut(start, "\n}\n") + "\n}\n";
const CODE = fn("function h(tag") + cut("const fill =", "\n") + "\n" + fn("function presetNameMatches(")
  + cut("/* The looks that follow something else", "function currentFxState") + fn("function switchTab(") + fn("function openSheet()")
  + cut("function movesAlready(", "function renderColor()");

const doc = { activeElement: null };
class Node {
  constructor(tag) {
    this.tag = tag; this.kids = []; this.attrs = {}; this.dataset = {}; this.className = ""; this.style = {}; this.on = {};
    this.hidden = false; this.value = ""; this.top = 0; this.scrollTop = 0; this.clientHeight = 0; this.scrollHeight = 0; this.offsetHeight = 80;
    this.classList = { contains: c => this.className.split(" ").includes(c) };
  }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }
  replaceChildren(...kids) { this.kids = []; kids.forEach(k => this.append(k)); }
  get children() { return this.kids.filter(k => k instanceof Node); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5)] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  toggleAttribute(k, on) { if (on) this.attrs[k] = ""; else delete this.attrs[k]; }
  addEventListener(k, f) { this.on[k] = f; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  focus() { doc.activeElement = this; }
  click() { if (this.on.click) this.on.click(); }
  scrollIntoView() { this.scrolled = (this.scrolled || 0) + 1; }
  getBoundingClientRect() { return { top: this.top, bottom: this.top }; }
  all(test) { return [...(test(this) ? [this] : []), ...this.children.flatMap(k => k.all(test))]; }
}
const ids = {};
const $ = (sel, box) => box ? box.parts[sel] : (ids[sel] = ids[sel] || new Node("div"));
const grid = $("#fx-grid");
const has = (n, c) => n.classList.contains(c);
const pulses = ["tab-color", "tab-effects"].map(id => {
  const box = new Node("div");
  box.parts = {};
  for (const p of [".pulse-on", ".pulse-strength", ".pulse-range", ".pulse-val", ".pulse-for", ".pulse-note", ".pulse-about", ".pulse-more"]) box.parts[p] = new Node("p");
  box.closest = () => ({ id });
  return box;
});
const calls = [];
const job = JSON.parse(fs.readFileSync(0, "utf8"));
const ctx = {
  S: { data: { effects: job.effects, settings: { recent_looks: job.recent }, devices: job.devices || [] },
    selected: null, sheetOpen: false, fxQuery: "", fxBuilt: "", fxUsed: null, tab: "effects" },
  document: {
    createElement: tag => new Node(tag),
    get activeElement() { return doc.activeElement; },
    querySelectorAll: sel => sel === "#fx-grid .fx-card" ? grid.all(n => has(n, "fx-card"))
      : sel === "#fx-grid .fx-group" ? grid.all(n => has(n, "fx-group")) : sel === "[data-pulse]" ? pulses : [],
  },
  $, icon: () => new Node("svg"), smoothScroll: () => "auto", PAINT_ID: "my_keyboard", FOLLOW_ID: "follow", PULSE_DEFAULT: 40,
  paintKeyboards: () => [], send: () => calls.push("paint"), startFollow: () => calls.push("follow"), sendTargets: p => calls.push(p.effect),
  syncTabs() {}, render() {}, noLights() {}, visible: () => [{}], rangeText() {}, setNoteMore() {}, isLocked: () => false, setText: (n, t) => { n.textContent = t; },
  byId: id => ctx.S.data.devices.find(d => d.id === id),
  currentFxState: () => (ctx.S.data.devices[0] || { state: { mode: "color" } }).state,
};
ctx.targetIds = () => ctx.S.selected || ctx.S.data.devices.map(d => d.id);
vm.createContext(ctx);
vm.runInContext(CODE + "\nthis.api = { buildEffects, syncLookFind, setLookQuery, switchTab, openSheet, renderPulse, markFxJump };", ctx);

const redraw = () => { ctx.api.buildEffects(); ctx.api.syncLookFind(); };
const shown = n => !n.hidden && !n.hasAttribute("data-fx-off");
const state = () => {
  const cards = grid.all(n => has(n, "fx-card")), jumps = $("#fx-jumps");
  return {
    order: grid.children.filter(shown).map(n => has(n, "fx-group") ? "#" + n.dataset.fxgroup : n.dataset.fx),
    names: cards.filter(shown).map(c => c.attrs["aria-label"] || c.all(n => has(n, "fx-name"))[0].textContent),
    jumps: jumps.children.map(b => b.textContent), current: jumps.children.filter(b => b.attrs["aria-current"]).map(b => b.textContent),
    jumpsHidden: jumps.hidden, text: grid.textContent + jumps.textContent + cards.map(c => c.attrs["aria-label"] || "").join(""),
    ids: grid.all(n => "id" in n.attrs).length, calls: calls.slice(),
    focus: doc.activeElement ? doc.activeElement.dataset.fxgroup || "" : "",
    pulseHidden: pulses.map(p => p.hidden),
  };
};
redraw();
const out = job.steps.map(step => {
  let extra = {};
  if (step.recent !== undefined) ctx.S.data.settings.recent_looks = step.recent;
  if (step.devices) ctx.S.data.devices = step.devices;
  if (step.query !== undefined) ctx.api.setLookQuery(step.query);
  else if (step.tab) ctx.api.switchTab(step.tab);
  else if (step.open) { ctx.S.sheetOpen = false; ctx.api.openSheet(); }
  else if (step.select !== undefined) ctx.S.selected = step.select;
  else if (step.pick) grid.all(n => has(n, "fx-card") && n.dataset.fx === step.pick)[0].click();
  else if (step.jump) {
    $("#fx-jumps").children.find(b => b.textContent === step.jump).click();
    extra = { scrolled: grid.all(n => has(n, "fx-group") && n.scrolled).map(n => n.dataset.fxgroup) };
  } else if (step.tops) {
    grid.all(n => has(n, "fx-group")).forEach(g => { g.top = step.tops[g.dataset.fxgroup] || 0; });
    ctx.api.markFxJump();
  }
  if (step.pulse) ctx.api.renderPulse();
  redraw();
  return { ...state(), ...extra };
});
process.stdout.write(JSON.stringify(out));
