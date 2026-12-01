"use strict";
/* Runs the stage editor (glowstage/ui/stage.js) in Node with a small fake page, for tests/test_stage_ui.py:
   reads one JSON case from stdin, prints one JSON answer. The pointer and keyboard code is the real one. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "stage.js"), "utf8").replace(/\r\n/g, "\n");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const Z = input.zoom || 1;      // "Text and control size": the screen shows everything this much bigger than the stage draws it

const handlers = {};
const el = () => ({ addEventListener(t, f) { (handlers[t] = handlers[t] || []).push(f); }, classList: { add() {}, remove() {}, toggle() {} }, style: {} });
const canvas = Object.assign(el(), { getContext: () => ({}), getBoundingClientRect: () => ({ left: 0, top: 0 }), setPointerCapture() {}, setAttribute() {}, tabIndex: 0 });
const floor = Object.assign(el(), { getBoundingClientRect: () => ({ width: 800 * Z, height: 400 * Z }) });
const els = { "#plot-canvas": canvas, "#plot-floor": floor, "#arrange": el(), "#stage-reset": el(), "#plot-setup": el(), "#plot-pc": el() };

const calls = [], said = [];
let sizeNow = { width: 800 * Z, height: 400 * Z };
floor.getBoundingClientRect = () => sizeNow;
const dev = (id, extra = {}) => ({ id, name: id, kind: "wled", pixels: 60, online: true, hidden: false, state: {}, ...extra });
const devices = input.devices || [dev("strip"), dev("bulb", { pixels: 1 }), dev("wall", { kind: "nanoleaf" })];
const ctx = {
  console, Math, JSON, Object, Number, Set, Array, Promise, setTimeout, clearTimeout, performance: { now: () => 0 },
  S: { data: { devices, stage: input.stage || {}, show: null }, arrange: true, selected: null },
  window: { devicePixelRatio: 1 }, document: { activeElement: null },
  ResizeObserver: class { constructor(f) { this.f = f; } observe() {} },
  requestAnimationFrame() {}, STILL: { matches: false },
  $: sel => els[sel] || el(), clamp: (v, lo, hi) => Math.min(hi, Math.max(lo, v)),
  hexToRgb: () => null, scaleRgb: c => c, lerp: (a, b) => a, h: () => ({}), fill() {},
  visible: () => devices.filter(d => !d.hidden), byId: id => devices.find(d => d.id === id),
  callRaw: async (name, ...args) => {
    calls.push([name, ...args]);
    if (name === "set_stage" && args[1]) ctx.S.data.stage[args[0]] = { start: args[1][0], end: args[1][1], layer: args[1][2], custom: true };
    return { ok: true };
  },
  refresh: async () => {}, renderStage() {}, toast() {}, selectStrip() {}, openModal() {}, openSettings() {}, showNew() {}, noLights() {},
  call: async () => ({ ok: true }), pollLive() {}, uiZoom: () => Z,
};
vm.createContext(ctx);
vm.runInContext(src + "\nthis.ST = ST; this.bindStage = bindStage; this.renderInspector = () => {}; this.stageSay = t => said.push(t);", ctx);
// stage.js declares renderInspector / stageSay as functions: swap them for fakes (calls inside the file go through the global)
ctx.said = said;
vm.runInContext("renderInspector = () => {}; stageSay = t => said.push(t);", ctx);
const ST = ctx.ST;
ctx.bindStage();

// Where each light is drawn: front lights at x 26 + a * 748, y 150; the back wall row near y 60.
const front = (id, a, b, type = "strip", rev = false) => ({ d: byId(id), layer: "front", type, a, b, rev, x0: 26 + a * 748, x1: 26 + b * 748, y: 150, y0: 134, y1: 176 });
const byId = id => devices.find(d => d.id === id);
ST.bands = { backTop: 26, backBottom: 82, frontTop: 112, seatY: 370, padX: 26, usable: 748 };
ST.fixtures = (input.fixtures || []).map(f => f.layer === "back"
  ? { d: byId(f.id), layer: "back", type: f.type || "strip", a: 0, b: 1, rev: false, x0: 26, x1: 774, y: 44, y0: 28, y1: 66 }
  : front(f.id, f.a, f.b, f.type, f.rev));

const fire = (type, props = {}) => {
  const e = { pointerId: 1, isPrimary: true, pointerType: "mouse", button: 0, clientX: 0, clientY: 0, preventDefault() {}, ...props };
  e.clientX *= Z; e.clientY *= Z;      // (the pointer is where the user sees the light: Z times the stage's own pixels)
  for (const f of handlers[type] || []) f(e);
  return e;
};
const settle = () => new Promise(r => setTimeout(r, 5));
const pend = () => JSON.parse(JSON.stringify(ST.pending));

(async () => {
  const out = {};
  const c = input.case;
  if (c === "click") {            // press, a shake of 3 px, release
    fire("pointerdown", { clientX: 300, clientY: 150 });
    fire("pointermove", { clientX: 302, clientY: 151 });
    fire("pointermove", { clientX: 299, clientY: 149 });
    fire("pointerup", { clientX: 299, clientY: 149 });
    await settle();
  } else if (c === "drag") {      // a real drag with many moves: one save at the end
    fire("pointerdown", { clientX: 300, clientY: 150 });
    for (let i = 1; i <= 40; i++) fire("pointermove", { clientX: 300 + i * 5, clientY: 150 });
    out.during = pend();
    out.grabbed = !!ST.drag;
    fire("pointerup", { clientX: 500, clientY: 150 });
    await settle();
    out.grabbedAfter = !!ST.drag;
  } else if (c === "lost") {      // the capture is taken away without a pointerup
    fire("pointerdown", { clientX: 300, clientY: 150 });
    fire("pointermove", { clientX: 400, clientY: 150 });
    fire("lostpointercapture");
    await settle();
    out.grabbedAfter = !!ST.drag;
  } else if (c === "second") {    // a second finger / the right button while a drag runs, or alone
    fire("pointerdown", { pointerId: 1, clientX: 300, clientY: 150 });
    fire("pointerdown", { pointerId: 2, isPrimary: false, clientX: 450, clientY: 150 });
    fire("pointermove", { pointerId: 2, clientX: 600, clientY: 150 });
    out.afterOther = pend();
    fire("pointermove", { pointerId: 1, clientX: 400, clientY: 150 });
    fire("pointerup", { pointerId: 2, clientX: 400, clientY: 150 });
    out.stillGrabbed = !!ST.drag;
    fire("pointerup", { pointerId: 1, clientX: 400, clientY: 150 });
    await settle();
    fire("pointerdown", { button: 2, clientX: 300, clientY: 150 });
    out.rightButtonGrabs = !!ST.drag;
  } else if (c === "noWidth") {   // the page is hidden: the stage has no width
    ST.bands.usable = -52;
    fire("pointerdown", { clientX: 300, clientY: 150 });
    fire("pointermove", { clientX: 400, clientY: 150 });
    out.pending = pend();
    fire("pointerup", { clientX: 400, clientY: 150 });
    await settle();
  } else if (c === "resize") {    // the window gets narrower in the middle of a drag
    fire("pointerdown", { clientX: 300, clientY: 150 });
    fire("pointermove", { clientX: 400, clientY: 150 });
    out.before = pend();
    ST.bands.usable = 374; ST.w = 400;     // (the layout is drawn again for the new size)
    for (const f of ST.fixtures) { f.x0 = 26 + f.a * 374; f.x1 = 26 + f.b * 374; }
    sizeNow = { width: 400 * Z, height: 400 * Z };
    ST.fit();
    fire("pointermove", { clientX: 390, clientY: 150 });      // (the first move after a resize only sets the new starting point)
    out.same = pend();
    fire("pointermove", { clientX: 380, clientY: 150 });
    out.after = pend();
    fire("pointerup", { clientX: 390, clientY: 150 });
    await settle();
  } else if (c === "backJitter") {  // a light on the back wall pressed and shaken a little: nothing changes
    fire("pointerdown", { clientX: 300, clientY: 44 });
    fire("pointermove", { clientX: 340, clientY: 50 });
    fire("pointerup", { clientX: 340, clientY: 50 });
    await settle();
  } else if (c === "narrowEdge") {  // a light 14 px wide: the press near the right end takes the right end
    fire("pointerdown", { clientX: input.x, clientY: 150 });
    out.mode = ST.drag && ST.drag.mode;
  } else if (c === "key") {
    ST.focus = input.focus;
    const e = { key: input.key, shiftKey: !!input.shift, preventDefault() {} };
    for (let i = 0; i < (input.times || 1); i++) for (const f of handlers.keydown) await f(e);
  }
  out.calls = calls;
  out.said = said;
  console.log(JSON.stringify(out));
  process.exit(0);      // (stage.js polls on a timer for ever)
})();
