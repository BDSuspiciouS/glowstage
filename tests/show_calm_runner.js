"use strict";
/* Runs the value lines of the Light show's Settings rows (Listen to, Colors, Lights in the show) and the fold opening of a
   Ctrl+K jump against a small stand-in for the page, for tests/test_show_calm.py. Reads one JSON case from stdin, prints one
   JSON answer. The code is the real one, cut out of app.js and setup.js. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
const cut = (src, from, to) => {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error(`not found: ${from}`);
  return src.slice(a, b);
};
const input = JSON.parse(fs.readFileSync(0, "utf8"));

// every selector is one fake element, made when first asked for
const els = {};
const fake = id => ({
  id, hidden: false, textContent: "", value: "", dataset: {}, attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; }, classList: { toggle() {}, add() {}, remove() {} },
  get parentElement() { return fake(id + ">parent"); },
});
const $ = sel => els[sel] || (els[sel] = fake(sel));

const devices = input.devices || [];
const ctx = {
  S: { data: { settings: {}, showExcluded: [], album: {}, ...input.data }, apps: input.apps || [], mics: input.mics || [] },
  $, hexToRgb: c => /^#[0-9a-f]{6}$/i.test(c) ? [1, 2, 3] : null,
  rovingRadios() {}, setNoteMore() {}, holdFocus: () => () => {}, albumDots() {}, setText(el, t) { el.textContent = t; },
  fill() {}, h: () => ({}), callRaw: async () => ({ ok: true }), toast() {}, refresh() {}, setSlider() {}, openPasteColors() {},
  visible: () => devices, console, JSON, Set, Array, Object, Promise,
};
vm.createContext(ctx);
const lights = "const inShow = d => !(S.data.showExcluded || []).includes(d.id);\nconst isLocked = () => false, runningShow = () => [];\n"
  + cut(app, "function quietWords(", "/** The one light the panel is about") + cut(app, "/** Every visible light under one word", "/** What the \"Lights in the show\" row says") + cut(app, "/** What the \"Lights in the show\" row says", "/** The line under \"Light show\"");
const listen = cut(app, "/* Listen to: what this PC plays", "async function setShowColors(");
vm.runInContext(lights + listen + "\nthis.showLightsValue = showLightsValue; this.renderListen = renderListen; this.renderShowColors = renderShowColors;", ctx);

const out = {};
if (input.listen) { ctx.S.appPending = false; ctx.renderListen(input.listen); out.listen = $("#show-listen-val").textContent; }
if (input.colors) { ctx.renderShowColors(); out.colors = $("#show-colors-val").textContent; out.colorsSub = $("#show-colors-sub").textContent; }
if (input.lights) out.lights = ctx.showLightsValue();

// A Ctrl+K jump into a folded control: unfoldTo (setup.js) opens every fold around it.
if (input.unfold) {
  const fold = () => ({ open: false, parentElement: null, closest(sel) { return sel === "details" ? this : null; } });
  const outer = fold(), inner = fold();
  inner.parentElement = { closest: sel => sel === "details" ? outer : null };
  const control = { parentElement: null, closest: sel => sel === "details" ? inner : null };
  const body = { id: "settings-body" };
  const uctx = { $: sel => sel === "#settings-body" ? body : null, SETUP_TABS: [], showSetupTab() {} };
  vm.createContext(uctx);
  vm.runInContext(cut(setup, "function unfoldTo(el)", "function kindTitle(d)") + "\nthis.unfoldTo = unfoldTo;", uctx);
  uctx.unfoldTo(control);
  out.unfold = { inner: inner.open, outer: outer.open };
}
console.log(JSON.stringify(out));
