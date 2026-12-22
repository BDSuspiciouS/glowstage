"use strict";
/* Draws Setup → App (appSection of glowstage/ui/setup.js, cut out of the real file) with a very small stand-in for the
   page, for tests/test_boot_lights_late.py: reads one JSON case from stdin ({"service": ...}) and prints the lines the
   fold "Lights when Windows starts and shuts down" shows about the last boot and shutdown (service.lights). */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");

function cut(text, start, end) {
  const a = text.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = text.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return text.slice(a, b + 1 + end.length);
}

const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") { n.textContent = v; n.attrs.text = v; } else if (!k.startsWith("on")) n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const noop = () => {};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: { settings: {}, updating: { canInstall: true }, about: {}, hotkeysTaken: [], devices: [], games: {}, service: input.service } };
const ctx = { S, h, call: async () => undefined, callDone: async () => false, callRaw: async () => ({ ok: true }),
  refresh: noop, toast: noop, installBlock: () => null, anywhereKeys: () => [], openSupport: noop,
  lockKeysRows: () => [], micMuteRows: () => [], signalKeysRows: () => [], volumeRows: () => [], timerKeysRows: () => [],
  gameKeysRows: () => [], hotkeyGlowRows: () => [], commandLineRows: () => [], autoUpdateRows: () => [], openHotkeys: noop,
  closeSettings: noop, openWizard: noop, openCheck: noop, openReport: noop, openKeys: noop, JSON, Object, Date,
  UI_ZOOMS: [90, 100, 115, 130, 150] };
vm.createContext(ctx);
vm.runInContext(cut(src, "function foldable(", "}") + "\n" + cut(src, "function lightsLastLines(", "}") + "\n"
  + src.slice(src.indexOf("const APP_NORMAL"), src.indexOf("\n/* \"Change keys\": every hotkey action")) + "\nthis.f = appSection;", ctx);
const fold = all(ctx.f(), n => n.attrs["data-fold"] === "app-windows-lights")[0];
const body = fold.kids.find(k => k.attrs.class === "fold-body");
console.log(JSON.stringify({
  last: all(body, n => n.attrs["data-service"] === "lights-last").map(n => n.textContent),
  hints: all(body, n => n.tag === "p").map(n => n.textContent),
}));
