"use strict";
/* Draws the Light show page (renderShow in glowstage/ui/app.js) with the page's own h() and clicks "Add them" and "Set them",
   for tests/test_show_join.py. Reads one JSON case from stdin, prints one JSON answer. The code is cut out of app.js. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start, end = "\n}\n") {
  const a = src.indexOf(start), b = src.indexOf(end, a);
  if (a < 0 || b < 0) throw new Error("not found: " + start);
  return src.slice(a, b + (end === "\n}\n" ? 3 : 0));
}
const line = start => cut(start, "\n") + "\n";

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {}; this.dataset = {};
    this.hidden = false; this.classList = { contains: c => this.className.split(" ").includes(c), toggle() {} }; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "value") this.value = v; if (k === "disabled") this.disabled = true; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  focus() { ctx.document.activeElement = this; }
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const els = {};
const $ = sel => els[sel] || (els[sel] = new Node(sel));
const log = { calls: [], undo: [], modal: null };
const data = { devices: input.lights || [], locked: input.locked || [], showExcluded: input.excluded || [], settings: input.settings || {},
  quietHours: input.quiet, audio: {}, auto: null };
const nothing = () => {};
const ctx = {
  S: { data }, $, Set, Map, Object, String, JSON, Infinity, Promise,
  document: { activeElement: null, createElement: tag => new Node(tag) }, Node,
  setTimeout: fn => { fn(); }, setSlider: nothing, renderShowColors: nothing, renderGenre: nothing, renderListen: nothing, renderSync: nothing,
  applyNow: async (ids, patch) => {
    log.calls.push(["applyNow", ids, patch]);
    for (const d of data.devices) if (ids.includes(d.id)) Object.assign(d.state, patch);
    ctx.renderShow();
    return true;
  },
  undoable: t => log.undo.push(t), openModal: m => { log.modal = m; }, toast: nothing,
  callRaw: async (...a) => { log.calls.push(a); return input.refuse ? { ok: false, error: input.refuse } : { ok: true }; },
  refresh: async () => {},
};
vm.createContext(ctx);
vm.runInContext([cut("function h(tag"), line("function setText("), line("const visible = "), line("const isLocked = "), line("const nLights = "),
  line("const inShow = "), line("const showLights = "), line("const runningShow = "), cut("function showStartProblem() {"),
  cut("function quietWords("), cut("/** Every visible light under one word", "/* Which lights join the show"), cut("function openShowQuiet() {"), cut("function renderShow() {"),
  "this.renderShow = renderShow; this.addToShow = addToShow; this.openShowQuiet = openShowQuiet; this.showStartProblem = showStartProblem;"].join("\n"), ctx);

function page() {
  ctx.renderShow();
  const add = $("#show-lights-add");
  return { line: $("#show-sub").textContent.split(" · listening")[0], row: $("#show-lights-val").textContent,
    add: add.hidden ? "" : add.textContent, addName: add.hidden ? "" : add.attrs["aria-label"],
    calm: $("#show-calm-sub").textContent, set: !$("#show-calm-set").hidden,
    strobe: $("#show-strobe-sub").textContent, where: !$("#show-strobe-where").hidden };
}

(async () => {
  const out = { page: page(), problem: ctx.showStartProblem() };
  if (input.add) {
    ctx.document.activeElement = $("#show-lights-add");
    await ctx.addToShow();
    Object.assign(out, { after: page(), undo: log.undo, focus: ctx.document.activeElement === $("#show-lights-pick") });
  }
  if (input.save) {
    ctx.openShowQuiet();
    const times = log.modal.body.flat().filter(Boolean).flatMap(n => n.all(k => k.tag === "input"));
    out.fields = times.map(t => [t.attrs["aria-label"], t.value, !!t.disabled]);
    out.text = log.modal.body.filter(Boolean).map(n => n.textContent).join(" | ");
    input.save.forEach((v, i) => { if (v != null) times[i].value = v; });
    out.result = await log.modal.onOk();
  }
  out.calls = log.calls;
  console.log(JSON.stringify(out));
})();
