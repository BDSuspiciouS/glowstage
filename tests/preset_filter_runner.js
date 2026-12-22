"use strict";
/* Runs the "Find a preset" field and the Presets page (cut out of glowstage/ui/app.js) against a very small stand-in
   for the page, for tests/test_preset_filter.py: reads {presets, steps} as JSON from stdin, prints one state per step.
   presetDrag and applyPreset are recorders. */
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
const CARD = cut("function presetCard(", "/** Which lights a preset sets");
const FIND = cut("/* ===== find a preset", "function confirmDeletePreset");
const MUSIC = app.slice(app.indexOf("const isMusicPreset ="), app.indexOf("\n", app.indexOf("const isMusicPreset =")));

class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tag = tag; this.attrs = {}; this.children = []; this.listeners = {}; this.dataset = {}; this.parent = null;
    this.hidden = false; this.value = ""; this.textContent = ""; this.draggable = false;
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "text") this.textContent = v; else if (k === "onclick") this.onclick = v; else this.attrs[k] = v;
    }
    for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) this.append(kid);
  }
  append(k) { if (typeof k === "object") k.parent = this; this.children.push(k); }
  replaceChildren(...kids) { this.children = []; kids.flat(Infinity).forEach(k => k != null && k !== false && this.append(k)); }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  focus() { doc.activeElement = this; }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => typeof c === "object" && c.find(pred, out)); return out; }
}
const input = new Node("input"), box = new Node("div"), status = new Node("p"), host = new Node("div");
box.hidden = true;
const doc = { activeElement: null };
const calls = [];
const cls = n => String(n.attrs.class || "");
const ctx = {
  S: { data: null, presetQuery: "" }, document: doc, calls,
  $: sel => ({ "#preset-find": box, "#preset-find-input": input, "#preset-find-status": status, "#preset-list": host,
    "#preset-list .preset-main": host.find(n => cls(n).split(" ").includes("preset-main"))[0] }[sel]),
  h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
  fill: (n, ...kids) => n.replaceChildren(...kids),
  icon: name => new Node("svg", { "data-icon": name }),
  presetDrag: (card, p) => { card.draggable = true; card.dragWired = true; return card; },
  presetArt: () => "", nLights: n => String(n), visible: () => [], openPresetMenu: () => {}, openSavePreset: () => {},
  applyPreset: p => calls.push(p.name),
};
vm.createContext(ctx);
vm.runInContext(MUSIC + "\n" + CARD + FIND + "\nthis.api = { renderPresetPage, bindPresetFind, presetNameMatches, setPresetQuery };", ctx);
ctx.api.bindPresetFind();

const fire = (node, type, ev = {}) => {
  const e = { type, key: "", isComposing: false, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
  for (const fn of node.listeners[type] || []) fn(e);
  return e;
};
const state = extra => {
  const cards = host.find(n => cls(n).split(" ").includes("preset"));
  const buttons = host.find(n => n.tag === "button");
  return {
    fieldHidden: box.hidden, value: input.value, status: status.textContent,
    groups: host.find(n => n.tag === "h2").map(n => n.children.find(c => typeof c === "string") || ""),
    cards: cards.map(c => c.find(n => cls(n).split(" ").includes("preset-name"))[0].textContent),
    draggable: cards.map(c => !!c.draggable),
    empty: host.find(n => cls(n).includes("preset-find-empty")).map(n => n.children[0]),
    buttons: buttons.map(b => cls(b)).filter(c => c !== "preset-main" && c !== "preset-x"),
    focus: doc.activeElement === input ? "field" : doc.activeElement ? (doc.activeElement.attrs["aria-label"] || "").split(",")[0] : "",
    calls: calls.slice(), ...extra,
  };
};

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const job = JSON.parse(raw);
  ctx.S.data = { presets: job.presets, activePreset: null };
  const out = [];
  for (const step of job.steps) {
    let extra = {};
    if (step.presets) ctx.S.data = { presets: step.presets, activePreset: null };     // (the backend sends the state again)
    if (step.type != null) { input.focus(); input.value = step.type; fire(input, "input"); }
    else if (step.key) { const e = fire(input, "keydown", { key: step.key }); extra = { prevented: e.defaultPrevented, stopped: e.stopped }; }
    else if (step.clear) host.find(n => n.tag === "button" && n.textContent === "Clear")[0].onclick();
    else if (step.match) extra = { match: ctx.api.presetNameMatches(step.match[0], step.match[1]) };
    if (step.redraw || step.presets || step.draw) ctx.api.renderPresetPage();
    out.push(state(extra));
  }
  process.stdout.write(JSON.stringify(out));
});
