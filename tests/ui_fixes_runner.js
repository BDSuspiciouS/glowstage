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
    ST, S: { data: { stage: {} } }, toast() {}, refresh: async () => {}, renderStage() {},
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
} else if (input.case === "modal") {
  /* The dialog code with a small fake page: what has the focus after it closes, and what runs when. */
  const src = read("app.js");
  const a = src.indexOf("let modalOk = null;");
  const code = src.slice(a, src.indexOf("/** Tab and Shift+Tab", a));
  const log = [];
  const el = (id, extra = {}) => ({ id, hidden: true, isConnected: true, disabled: false, textContent: "",
    attrs: {}, classList: { toggle() {} }, hasAttribute(n) { return n in this.attrs; }, setAttribute(n, v) { this.attrs[n] = v; },
    focus() { log.push("focus:" + id); }, closest() { return null; }, ...extra });
  const els = { "#modal": el("modal"), "#modal-title": el("title"), "#modal-cancel": el("cancel"), "#modal-ok": el("ok"),
    "#modal-error": el("error"), "#modal-body": el("body"), ".modal-card": el("card"), "#settings-body": el("settings"),
    "#page-setup h1": el("h1") };
  const redrawn = el("redrawn-opener");
  const ctx = {
    $: sel => els[sel] || null, fill() {}, setTimeout: () => 0, S: { page: "setup" }, document: { activeElement: null },
    focusLocator: () => ({ same: true }),
    refocus: () => { if (input.found) redrawn.focus(); return !!input.found; },
  };
  vm.createContext(ctx);
  vm.runInContext(code + "\nthis.openModal = openModal; this.closeModal = closeModal;", ctx);
  const opener = el("opener", { closest: s => (s === "#settings-body" && input.inSettings ? els["#settings-body"] : null) });
  opener.isConnected = !input.redrawn;
  ctx.document.activeElement = opener;
  if (input.nested) {
    ctx.openModal({ title: "A", body: null, ok: "OK", onClose: () => log.push("closeA") });
    ctx.document.activeElement = els["#modal-ok"];
    ctx.openModal({ title: "B", body: null, ok: "OK", onClose: () => log.push("closeB") });
    log.push("title:" + els["#modal-title"].textContent);
    ctx.closeModal();
    ctx.closeModal();
  } else {
    ctx.openModal({ title: "A", body: null, ok: "OK" });
    ctx.closeModal();
  }
  console.log(JSON.stringify({ log }));
} else if (input.case === "holdFocus") {
  /* A row of color chips drawn anew: where does the focus go? */
  const src = read("app.js");
  const log = [];
  const btn = (id, cls) => ({ id, isConnected: true, classList: { contains: c => c === cls }, focus() { log.push(id); } });
  const ctx = { document: { activeElement: null } };
  const was = btn(input.pressed.id, input.pressed.cls);
  const after = input.after.map(([id, cls]) => btn(id, cls));
  const radio = btn("radio", "radio");
  let current = input.before.map(([id, cls]) => (id === was.id ? was : btn(id, cls)));
  const box = {
    contains: e => current.includes(e),
    querySelectorAll: sel => (sel === ".chip-x" ? current.filter(e => e.classList.contains("chip-x")) : []),
    querySelector: sel => (sel === ".chip-add" && current.find(e => e.classList.contains("chip-add"))) || null,
    parentElement: { querySelector: () => radio },
  };
  ctx.document.activeElement = was;
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function holdFocus(", "}") + "\nthis.holdFocus = holdFocus;", ctx);
  const keep = ctx.holdFocus(box);
  was.isConnected = false;                 // (the redraw removed it)
  current = after;
  keep();
  console.log(JSON.stringify({ log }));
} else if (input.case === "setSlider") {
  const src = read("app.js");
  const attrs = {};
  const el = { style: { setProperty() {} }, classList: { toggle() {} }, setAttribute: (k, v) => { attrs[k] = String(v); }, hasAttribute: k => input.own && k === "data-own-valuetext" };
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function setSlider(", "}") + "\nthis.setSlider = setSlider;", ctx);
  ctx.setSlider(el, 60);
  console.log(JSON.stringify({ attrs }));
} else if (input.case === "setText") {
  const src = read("app.js");
  let writes = 0, text = "";
  const el = { get textContent() { return text; }, set textContent(v) { writes++; text = v; } };
  const ctx = {};
  vm.createContext(ctx);
  const at = src.indexOf("function setText(");
  vm.runInContext(src.slice(at, src.indexOf("\n", at)) + "\nthis.setText = setText;", ctx);
  for (const t of input.texts) ctx.setText(el, t);
  console.log(JSON.stringify({ writes }));
}
