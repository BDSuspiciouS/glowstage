"use strict";
/* Runs small pieces of the window code (cut out of the real files) for tests/test_ui_fixes.py: reads one JSON
   case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");

/** The source from `start` up to and including the first line that equals `end` (a closing brace at the line start). */
function cut(src, start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};

if (input.case === "signature") {
  const src = read("setup.js");
  const code = cut(src, "const SIG_KEYS = {", "};") + "\nconst sigPick = (obj, keys) => keys.map(k => (obj || {})[k]);\n"
    + cut(src, "const SIG_PARTS = {", "};") + "\n" + cut(src, "function settingsSignature() {", "}");
  const ctx = { S: { data: null }, JSON, Math, Object };
  vm.createContext(ctx);
  vm.runInContext(code + "\nthis.sig = settingsSignature;", ctx);
  out.sigs = input.states.map(st => { ctx.S.data = st; return ctx.sig(); });
  console.log(JSON.stringify(out));
} else if (input.case === "callDone") {
  const src = read("app.js");
  const toasts = [];
  const ctx = { toast: (t, bad) => toasts.push([t, !!bad]), callRaw: async () => input.reply };
  vm.createContext(ctx);
  vm.runInContext(cut(src, "async function callDone(", "}") + "\nthis.callDone = callDone;", ctx);
  ctx.callDone("x").then(ok => { out.ok = ok; out.toasts = toasts; console.log(JSON.stringify(out)); });
} else if (input.case === "setStage") {
  const src = read("stage.js");
  const ST = { pending: {} };
  const gates = [];
  const ctx = {
    ST, toast() {}, refresh: async () => {}, renderStage() {},
    callRaw: () => new Promise(res => gates.push(res)),
  };
  vm.createContext(ctx);
  vm.runInContext(cut(src, "async function setStage(", "}") + "\nthis.setStage = setStage;", ctx);
  const first = ctx.setStage("a", [0, 0.5, "front"]);
  const second = ctx.setStage("a", [0.5, 1, "front"]);
  gates[0]({ ok: true });
  first.then(() => {
    out.afterFirst = ST.pending.a ? ST.pending.a.start : null;
    gates[1]({ ok: true });
    return second;
  }).then(() => { out.afterSecond = ST.pending.a ? ST.pending.a.start : null; console.log(JSON.stringify(out)); });
}
