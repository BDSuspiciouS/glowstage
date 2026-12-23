"use strict";
/* Runs the "Find a look" field of the Effects tab (cut out of glowstage/ui/app.js) against a very small stand-in for
   the page, for tests/test_look_filter.py: reads {effects, steps} as JSON from stdin, prints one state per step.
   sendTargets, startFollow and send are recorders. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const app = fs.readFileSync(path.join(UI, "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const MATCH = cut("function presetNameMatches(", "/** The text filtering the page now");
const BUILD = cut("/* The looks that follow something else", "/* ===== find a look");
const FIND = cut("/* ===== find a look", "function currentFxState");
const JUMP = cut("const FX_SETTING =", "/** Where a setting found by Ctrl+K lives");
const OPEN = cut("function openSheet()", "function closeSheet()");

class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tag = tag; this.attrs = {}; this.children = []; this.listeners = {}; this.dataset = {}; this.parent = null;
    this.hidden = false; this.value = ""; this.textContent = ""; this.flags = {};
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "text") this.textContent = v;
      else if (k === "onclick") this.onclick = v;
      else if (k.startsWith("data-")) this.dataset[k.slice(5)] = v;
      else this.attrs[k] = v;
    }
    for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) this.append(kid);
  }
  append(k) { if (typeof k === "object") k.parent = this; this.children.push(k); }
  replaceChildren(...kids) { this.children = []; kids.flat(Infinity).forEach(k => k != null && k !== false && this.append(k)); }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  focus() { doc.activeElement = this; }
  closest() { return null; }
  click() { if (this.onclick) this.onclick(); for (const fn of this.listeners.click || []) fn({}); }
  hasAttribute(n) { return n in this.flags; }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  getBoundingClientRect() { return { top: 0, bottom: 0 }; }
  toggleAttribute(n, on) { if (on) this.flags[n] = ""; else delete this.flags[n]; }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => typeof c === "object" && c.find(pred, out)); return out; }
}
const cls = n => String(n.attrs.class || "").split(" ");
const input = new Node("input"), status = new Node("p"), empty = new Node("p", {}, ["No look is called that"]);
const clear = new Node("button"), grid = new Node("div"), sheet = new Node("div"), closeBtn = new Node("button");
const allColor = new Node("button");
empty.hidden = true;
const doc = { activeElement: null };
// (the jumps and the scrolling tab: tests/look_used_runner.js looks at those)
const jumps = new Node("nav"), head = Object.assign(new Node("div"), { offsetHeight: 0, getBoundingClientRect: () => ({ top: 0, bottom: 0 }) });
const panel = Object.assign(new Node("section"), { style: {}, scrollTop: 0, clientHeight: 0, scrollHeight: 0 });
const calls = [];
const ctx = {
  S: { data: null, fxQuery: "", fxBuilt: "", selected: null, sheetOpen: false, tab: "effects" },
  document: Object.assign(doc, {
    querySelectorAll: sel => sel === "#fx-grid .fx-card" ? grid.find(n => cls(n).includes("fx-card"))
      : sel === "#fx-grid .fx-group" ? grid.find(n => cls(n).includes("fx-group")) : [],
    querySelector: sel => { const m = /data-fx="([^"]+)"\]/.exec(sel); return m ? grid.find(n => n.dataset.fx === m[1] && n.dataset.fxgroup !== "used")[0] || null : null; },
  }),
  $: sel => ({ "#fx-find-input": input, "#fx-find-status": status, "#fx-find-empty": empty, "#fx-find-clear": clear,
    "#fx-grid": grid, "#fx-jumps": jumps, "#fx-head": head, "#fx-bar": Object.assign(new Node("div"), { hidden: true }), "#tab-effects": panel, "#tab-color": new Node("section"), "#tab-native": new Node("section"), "#sheet": sheet, "#sheet-close": closeBtn, "#all-color": allColor }[sel]),
  h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
  fill: (n, ...kids) => n.replaceChildren(...kids), smoothScroll: () => "auto",
  icon: name => new Node("svg", { "data-icon": name }),
  PAINT_ID: "my_keyboard", FOLLOW_ID: "follow",
  paintKeyboards: () => [], send: () => calls.push("paint"), startFollow: () => calls.push("follow"),
  sendTargets: st => calls.push(st.effect),
  visible: () => [{}], noLights: () => {}, render: () => {}, switchTab: t => calls.push("tab:" + t),
  landOn: card => calls.push("landed:" + (card && card.dataset.fx)), toast: m => calls.push("toast:" + m),
  setTimeout: fn => fn(), calls,
};
vm.createContext(ctx);
vm.runInContext(MATCH + "\n" + BUILD + FIND + "\n" + JUMP + "\n" + OPEN +
  "\nthis.api = { buildEffects, syncLookFind, bindLookFind, lookMatches, looksShown, jumpToEffect, openSheet };", ctx);
allColor.onclick = () => ctx.api.openSheet();
ctx.api.bindLookFind();

const fire = (node, type, ev = {}) => {
  const e = { type, key: "", isComposing: false, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
  for (const fn of node.listeners[type] || []) fn(e);
  return e;
};
const redraw = () => { ctx.api.buildEffects(); ctx.api.syncLookFind(); };     // (what renderEffects does for the find)
const visibleOf = n => !n.hidden && !n.hasAttribute("data-fx-off");
const state = extra => {
  const cards = grid.find(n => cls(n).includes("fx-card")), groups = grid.find(n => cls(n).includes("fx-group"));
  return {
    value: input.value, query: ctx.S.fxQuery, status: status.textContent,
    cards: cards.filter(visibleOf).map(c => c.dataset.fx),
    groups: groups.filter(g => !g.hasAttribute("data-fx-off")).map(g => g.dataset.fxgroup),
    emptyShown: !empty.hidden, emptyText: empty.children.find(c => typeof c === "string") || "",
    focus: doc.activeElement === input ? "field" : doc.activeElement && doc.activeElement.dataset ? doc.activeElement.dataset.fx || "" : "",
    calls: calls.slice(), ...extra,
  };
};

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const job = JSON.parse(raw);
  ctx.S.data = { effects: job.effects };
  redraw();
  const out = [];
  for (const step of job.steps) {
    let extra = {};
    if (step.effects) ctx.S.data = { effects: step.effects };
    if (step.type != null) { input.focus(); input.value = step.type; fire(input, "input"); }
    else if (step.key) { const e = fire(input, "keydown", { key: step.key }); extra = { prevented: e.defaultPrevented, stopped: e.stopped }; }
    else if (step.clear) clear.click();
    else if (step.match) extra = { match: ctx.api.lookMatches(grid.find(n => n.dataset.fx === step.match[0])[0], step.match[1]) };
    else if (step.hide) grid.find(n => n.dataset.fx === step.hide)[0].hidden = true;
    else if (step.show) grid.find(n => n.dataset.fx === step.show)[0].hidden = false;
    else if (step.click) grid.find(n => n.dataset.fx === step.click)[0].click();
    else if (step.jump) ctx.api.jumpToEffect(step.jump);
    else if (step.open) { ctx.S.sheetOpen = false; ctx.api.openSheet(); }
    if (step.redraw || step.effects || step.hide || step.show) redraw();
    out.push(state(extra));
  }
  process.stdout.write(JSON.stringify(out));
});
