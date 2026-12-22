"use strict";
/* Runs the Light show page's Sync row, its readings strip, a jump into the Sync fold and the Sync slider against a small
   stand-in for the page, for tests/test_show_one_screen.py. Reads one JSON case from stdin, prints one JSON answer. The
   code is the real one, cut out of app.js, stage.js and setup.js. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), stage = read("stage.js"), setup = read("setup.js");
const cut = (src, from, to) => {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error(`not found: ${from}`);
  return src.slice(a, b);
};
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const el = () => ({ textContent: "", hidden: false, attrs: {}, on: {}, style: { setProperty() {} }, classList: { add() {}, remove() {}, toggle() {} },
  setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
  addEventListener(k, f) { this.on[k] = f; }, setPointerCapture() { this.captured = true; }, hasPointerCapture() { return !!this.captured; },
  getBoundingClientRect() { return { left: 0, width: 100 }; } });
const els = {};
const $ = sel => els[sel] || (els[sel] = el());

const calls = [], timers = [];
const ctx = {
  $, S: { dragging: null, data: { audio: input.audio || {} } }, Date, Number, Math,
  setSlider: (e, v) => e.setAttribute("aria-valuenow", v), setText: (e, t) => { e.textContent = t; }, setNoteMore() {},
  clamp: (v, a, b) => Math.min(b, Math.max(a, v)), call: (...a) => calls.push(a), refresh() {},
  setTimeout: f => { timers.push(f); return timers.length; }, clearTimeout: n => { if (n) timers[n - 1] = null; },
};
vm.createContext(ctx);
const run = () => timers.splice(0).forEach(f => f && f());
vm.runInContext(cut(app, "/* Sync: the slider runs from", "/* Windows' \"Show animations\" off") + "\nthis.renderSync = renderSync;", ctx);

const row = () => ({ value: $("#show-sync-val").textContent, note: $("#show-sync-note").hidden ? "" : $("#show-sync-note").textContent,
  hint: $("#show-sync-hint").textContent, auto: !$("#show-sync-auto").hidden });
const out = {};
if (input.row) { ctx.renderSync(input.audio || {}); out.row = row(); }

if (input.slider) {
  vm.runInContext(cut(app, "function bindSlider(el, key", "/* ============================== home")
    + "\n(function () {\n" + cut(app, "  let syncTimer = 0;", "  $(\"#show-sync-auto\").addEventListener") + "\n})();", ctx);
  ctx.renderSync(input.audio);
  const s = $("#show-sync");
  s.on.keydown({ key: "ArrowRight", preventDefault() {} });
  s.on.keydown({ key: "ArrowRight", preventDefault() {} });
  run();
  out.keys = { calls: calls.splice(0), value: row().value, said: s.getAttribute("aria-valuetext") };
  s.on.pointerdown({ clientX: 20, pointerId: 1, stopPropagation() {} });
  ctx.renderSync(input.audio);      // (a poll while you drag must not put the old value back)
  out.drag = { value: row().value, at: s.getAttribute("aria-valuenow") };
  run();
  out.drag.calls = calls.splice(0);
}

if (input.readings) {
  const hud = $("#plot-hud");
  Object.assign(ctx, { ST: { hudSig: "" }, visible: () => [{}], renderNoLights() {}, renderInspector() {},
    h: (tag, attrs, ...kids) => ({ tag, attrs, kids: kids.filter(Boolean) }), fill: (box, ...kids) => { box.kids = kids; } });
  ctx.S.data.show = input.readings.show;
  vm.runInContext(cut(stage, "const SECTION_NAMES", "function renderInspector()") + "\nthis.renderStage = renderStage;", ctx);
  ctx.renderStage();
  const words = (n, seen) => n.kids && n.kids.length ? n.kids.map(k => words(k, seen)).join("")
    : seen && n.attrs.class === "sr-only" || !seen && n.attrs["aria-hidden"] ? "" : n.attrs.text;
  out.readings = { hidden: hud.hidden, live: hud.attrs["aria-live"] || "", cells: (hud.kids || []).map(c => ({ title: c.attrs.title,
    seen: words(c, true), heard: words(c, false), hot: c.kids.some(k => /is-hot/.test(k.attrs.class)) })) };
}

if (input.jump) {
  // findSetting's "show:" branch with unfoldTo: the fold around the slider opens before the page scrolls to the row
  const fold = { open: false, parentElement: null };
  const rowEl = {};
  const slider = { hidden: false, parentElement: null, closest: sel => sel === "[hidden]" ? null : sel === "details" ? fold
    : sel === ".show-row, .control" ? rowEl : null };
  let landed = null;
  Object.assign(ctx, { document: { querySelectorAll: sel => sel === "#show-sync" ? [slider] : [] }, go: page => { out.page = page; },
    SETUP_TABS: [], showSetupTab() {}, landOn: (r, c) => { landed = { row: r === rowEl, control: c === slider, open: fold.open }; } });
  vm.runInContext(cut(setup, "function unfoldTo(el)", "function kindTitle(d)")
    + "\nfunction jump(where) {\n" + cut(app, "  if (where.startsWith(\"show:\")) {", "  S.findKey = where;") + "}\nthis.jump = jump;", ctx);
  ctx.jump(input.jump);
  run();
  out.landed = landed;
}
console.log(JSON.stringify(out));
