"use strict";
/* Runs Home's preset strip (cut out of glowstage/ui/app.js, with the real presetCard and go) against a very small
   stand-in for the page, for tests/test_preset_home.py: reads {presets, recent, steps} as JSON from stdin, prints one
   state after the first drawing and one after each step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const CARD = cut("function presetCard(", "/** Which lights a preset sets");
const HOME = cut("/* ===== Home's presets", "/* ===== end of Home's presets");
const LINK = cut("function seePresetsText(", "/* ===== find a preset");
const GO = cut("function go(page) {", "/* ---- the look of the window");

const doc = { activeElement: null, hidden: false };
class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tag = tag; this.attrs = {}; this.children = []; this.dataset = {}; this.hidden = false; this.textContent = "";
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "text") this.textContent = v; else if (k === "onclick") this.onclick = v; else this.attrs[k] = v;
    }
    for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) this.children.push(kid);
  }
  get classList() { const list = String(this.attrs.class || "").split(" "); return { contains: c => list.includes(c) }; }
  contains(n) { return n === this || this.children.some(c => c instanceof Node && c.contains(n)); }
  find(cls) { if (this.classList.contains(cls)) return this; for (const c of this.children) { const f = c instanceof Node && c.find(cls); if (f) return f; } return null; }
  querySelector(sel) { return this.find(sel.slice(1)); }
  focus() { doc.activeElement = this; }
}
const host = new Node("div"), link = new Node("button"), main = new Node("main");
link.firstChild = { textContent: "" };
const pages = {};
for (const id of ["home", "presets", "show", "setup"]) pages["#page-" + id] = new Node("section");
let redraws = 0, dragged = 0;
const ctx = {
  S: { data: null, page: "home" }, document: doc,
  $: sel => ({ "#quick-presets": host, "#see-presets": link, ".main": main, ...pages }[sel]),
  h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
  fill: (n, ...kids) => { redraws += 1; n.children = kids.flat(Infinity).filter(Boolean); doc.activeElement = null; },
  icon: () => new Node("svg"), presetDrag: c => { dragged += 1; return c; }, presetArt: () => "", isMusicPreset: () => false,
  nLights: n => String(n), visible: () => [], openPresetMenu: () => {}, loadUpcoming: () => {},
  applyPreset: p => {                                           // (as the app: it marks it, and notes it as used)
    ctx.S.data.activePreset = p.name;
    ctx.S.data.settings.recent_presets = [p.name, ...ctx.S.data.settings.recent_presets.filter(n => n !== p.name)];
    ctx.api.render();
  },
};
vm.createContext(ctx);
vm.runInContext(CARD + HOME + LINK + GO + `
function render() { if (S.page === "home") renderQuickPresets(); }
async function refresh() {}
this.api = { render, go, windowShownAgain };`, ctx);

const names = () => host.children.map(c => c.find("preset-name").textContent);
const state = () => {
  const held = doc.activeElement;
  const at = host.children.findIndex(c => c.contains(held));
  return { names: names(), active: host.children.filter(c => c.classList.contains("is-active")).map(c => c.find("preset-name").textContent),
    focus: at < 0 ? null : [names()[at], held.classList.contains("preset-x") ? "menu" : "card"], link: link.firstChild.textContent, redraws, dragged };
};
const card = name => host.children[names().indexOf(name)];

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", async () => {
  const job = JSON.parse(raw);
  ctx.S.data = { presets: job.presets.map(name => ({ name })), activePreset: "", settings: job.recent ? { recent_presets: job.recent } : {} };
  ctx.api.render();
  const out = [state()];
  for (const step of job.steps || []) {
    if (step.click) { const b = card(step.click).find("preset-main"); b.focus(); b.onclick(); }
    else if (step.focusMenu) card(step.focusMenu).find("preset-x").focus();
    else if (step.go) ctx.api.go(step.go);
    else if (step.shown != null) { doc.hidden = !step.shown; await ctx.api.windowShownAgain(); }
    else if (step.used) ctx.S.data.settings.recent_presets = step.used;      // (used elsewhere: the tray, the phone)
    else if (step.presets) ctx.S.data.presets = step.presets.map(name => ({ name }));
    ctx.api.render();
    out.push(state());
  }
  process.stdout.write(JSON.stringify(out));
});
