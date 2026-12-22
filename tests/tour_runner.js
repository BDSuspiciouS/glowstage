"use strict";
/* Runs the welcome tour (glowstage/ui/setup.js) with the page's own h() and the real code it leans on (the stage's places,
   applyPreset), for tests/test_tour_last_step.py: reads one JSON case from stdin, prints what happened as one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js"), stage = read("stage.js");
function cut(src, start, end = "\n}\n") {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf(end, a) + end.length);
}
const line = (src, start) => cut(src, start, "\n");

const doc = { activeElement: null };
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {}; this.hidden = false;
    this.scrollTop = 0; this.isConnected = true;
    this.classList = { contains: c => this.className.split(" ").includes(c),
      toggle: (c, yes) => { const s = new Set(this.className.split(" ").filter(Boolean)); if (yes) s.add(c); else s.delete(c); this.className = [...s].join(" "); } }; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }      // (as in a browser: anything else becomes text)
  replaceChildren(...kids) { this.kids = []; kids.forEach(k => this.append(k)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get disabled() { return "disabled" in this.attrs; }
  focus() { doc.activeElement = this; }
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
  contains(n) { return this.all(x => x === n).length > 0; }
  querySelectorAll(sel) { return this.all(n => sel === "[data-key]" ? "data-key" in n.attrs : n.tag === sel); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
doc.createElement = tag => new Node(tag);

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], shown = [];
const fixed = { "#wizard": new Node("div"), "#wizard-body": new Node("div"), "#wizard-steps": new Node("ol"),
  "#wizard-back": new Node("button"), "#wizard-next": new Node("button"), "#wizard-skip": new Node("button") };
const $ = sel => sel === "#wizard-title" ? fixed["#wizard-body"].all(n => n.attrs.id === "wizard-title")[0] : fixed[sel];
const devices = (input.devices || []).map(d => ({ name: d.id, kind: "wled", group: "room", online: true, pixels: 30, ...d,
  state: { on: true, mode: "color", color: "#ff0000" } }));
const S = { selected: null, quietUntil: 0, data: { devices, hubs: input.hubs || [], stage: input.stage || {}, drivers: [],
  openrgb: input.openrgb || { status: "connected", path: "x" }, presets: input.presets || [], activePreset: "", settings: {} } };
const ctx = { document: doc, Node, S, $, JSON, Object, Math, String, Set, Map, Infinity, setTimeout() {},
  ST: { pending: {} }, renderStage() {}, refresh: async () => {}, toast() {}, call: async () => {}, noLights() {},
  callRaw: async (...a) => { calls.push(a); return { ok: true }; }, callDone: async (...a) => { calls.push(a); if (a[0] === "apply_preset") S.data.activePreset = a[1]; return true; },
  undoable: msg => shown.push(msg), moreInfo: () => new Node("details"), icon: () => new Node("svg"), presetArt: () => "",
  fillFor: d => d.state.color, kindTitle: () => "WLED", installNeeded: () => ({ inst: { state: "idle" }, busy: false, needed: false }),
  installBlock: () => null, openPairDialog() {}, findLight() {}, addByAddress() {}, go() {}, showNew() {},
  runningShow: () => devices.filter(d => d.state.effect === "music_show"), toggleShow() {},
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")) };
vm.createContext(ctx);
vm.runInContext([cut(app, "function h(tag"), line(app, "function setText("), line(app, "const fill = "), line(app, "const visible = "),
  line(app, "const byId = "), cut(app, "async function applyPreset("), line(stage, "const stageOf = "), cut(stage, "function fixtureType("),
  cut(stage, "async function setStage("),
  setup.slice(setup.indexOf("/* ============================== the welcome tour"), setup.indexOf("function bindSetup()")),
  "this.api = { renderWizard, wizardGo, wizardPlace, wizardPresets };"].join("\n"), ctx);

const body = fixed["#wizard-body"];
const tick = () => new Promise(r => setImmediate(r));
const key = k => body.all(n => n.attrs["data-key"] === k)[0];
const click = async k => { const b = key(k); if (!b) throw new Error("no control " + k); doc.activeElement = b; b.on.click(); await tick(); await tick(); };
const buttons = () => body.all(n => n.tag === "button").map(n => n.textContent || n.attrs["aria-label"]);

(async () => {
  S.wiz.open = true;
  S.wiz.step = input.step || 0;
  ctx.api.renderWizard(true);
  const out = {};
  const pressed = () => Object.fromEntries(devices.map(d => [d.id, body.all(n => n.attrs["aria-pressed"] === "true" && (n.attrs["data-key"] || "").startsWith(`place:${d.id}:`))
    .map(n => n.textContent)]));
  if (input.case === "places") {
    out.shown = pressed();
    out.after = [];
    for (const [id, place] of input.clicks) {
      calls.length = 0;
      await click(`place:${id}:${place}`);
      out.after.push({ calls: calls.map(c => [c[0], c[1], c[2]]), shown: pressed()[id] });
      const c = calls[0];
      if (c && c[2]) S.data.stage[c[1]] = { start: c[2][0], end: c[2][1], layer: c[2][2], custom: true };
      ctx.ST.pending = {};
    }
  } else if (input.case === "preset") {
    out.tiles = body.all(n => n.classList.contains("preset-name")).map(n => n.textContent);
    await click("preset:" + input.pick);
    ctx.api.renderWizard();
    out.calls = calls.map(c => c.slice(0, 2));
    out.open = S.wiz.open;
    out.on = body.all(n => n.classList.contains("is-active")).map(n => n.all(x => x.classList.contains("preset-name"))[0].textContent);
    out.undo = shown;
    out.focus = doc.activeElement.attrs["data-key"];
  } else if (input.case === "redraw") {
    const first = key("find:a");
    first.focus();
    body.scrollTop = 40;
    devices[0].state.color = "#00ff00";
    ctx.api.renderWizard();
    out.same = key("find:a") === first;
    out.dot = body.all(n => n.classList.contains("dev-dot"))[0].style.background;
    devices.push({ ...devices[0], id: "z", name: "z" });
    ctx.api.renderWizard();
    out.rebuilt = key("find:a") !== first;
    out.focus = doc.activeElement === key("find:a");
    out.scroll = body.scrollTop;
    ctx.api.wizardGo(1);
    out.afterNext = [doc.activeElement.attrs.id, body.scrollTop];
  } else {
    out.steps = [0, 1, 2].map(step => { S.wiz.step = step; ctx.api.renderWizard(true); return { buttons: buttons(), text: body.textContent }; });
  }
  console.log(JSON.stringify(out));
})();
