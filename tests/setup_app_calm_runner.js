"use strict";
/* Draws Setup → App (appSection and autoUpdateRows of the real glowstage/ui/setup.js, with a very small stand-in for the page)
   for tests/test_setup_app_calm.py. Reads one JSON case from stdin: {service, can, settings, reply, click}; prints what is in view
   (rows with their title, short line and controls), what sits in a fold, and what a click on "Restart Glowstage Service" does. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
const noop = () => {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, disabled: false };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = noop;
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], toasts = [];
let refreshed = 0;
const S = { data: { settings: input.settings || {}, updating: { canInstall: input.can !== false }, about: { name: "Glowstage", version: "0.9.14", repo: "https://example.test",
  donate: [{ name: "Ko-fi", url: "https://example.test/k" }], commandLine: null }, hotkeysTaken: [], devices: [], games: {}, service: input.service }, settingsSig: "x" };
const ctx = { S, h, call: async () => undefined, callDone: async () => false, callRaw: async (m, ...a) => { calls.push([m, ...a]); return input.reply; },
  refresh: async () => { refreshed++; }, toast: (t, bad) => toasts.push([t, !!bad]), installBlock: () => null, anywhereKeys: () => [["Ctrl+Alt+Shift+L", "All lights on or off"]], openSupport: noop,
  closeSettings: noop, openWizard: noop, openCheck: noop, openReport: noop, openKeys: noop, openHotkeys: noop, setTimeout: noop,
  UI_ZOOMS: [90, 100, 115, 130, 150], JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
vm.runInContext(src + "\nthis.pieces = { appSection };", ctx);
for (const name of ["lockKeysRows", "micMuteRows", "signalKeysRows", "volumeRows", "timerKeysRows", "gameKeysRows", "hotkeyGlowRows", "commandLineRows"]) ctx[name] = () => [];
const tree = ctx.pieces.appSection();

const textOf = n => (typeof n === "string" ? n : !n ? "" : (n.attrs && n.attrs.text) || (n.kids || []).map(textOf).join(" ").trim());
const rows = [], folds = [], paragraphs = [];
let button = null;
const walk = (n, folded) => {
  if (!n || typeof n !== "object") return;
  if (n.tag === "details") {
    const summary = n.kids.find(k => k && k.tag === "summary");
    folds.push(textOf(summary));
    for (const k of n.kids) if (k !== summary) walk(k, true);
    return;
  }
  if (n.tag === "button" && n.attrs.text === "Restart Glowstage Service") button = n;
  if (n.attrs && /\btoggle-row\b/.test(n.attrs.class || "")) {
    const first = n.kids[0] && n.kids[0].tag === "span" ? n.kids[0] : null;
    const spans = first ? (first.kids.length && first.kids.every(k => typeof k === "object") ? first.kids : [first]) : [];
    (function find(x) { if (x && typeof x === "object") { if (x.tag === "button" && x.attrs.text === "Restart Glowstage Service") button = x; (x.kids || []).forEach(find); } })(n);
    rows.push({ key: n.attrs["data-find"] || n.attrs["data-service"] || "", folded,
      title: textOf(spans[0]), sub: spans[1] ? textOf(spans[1]) : "",
      controls: (function c(x) { return !x || typeof x !== "object" ? [] : ["input", "select", "button"].includes(x.tag) ? [x.attrs.text || x.tag] : (x.kids || []).flatMap(c); })(n) });
    return;
  }
  if (n.tag === "p") paragraphs.push({ folded, text: textOf(n) });
  for (const k of n.kids || []) walk(k, folded);
};
walk(tree, false);

const done = out => console.log(JSON.stringify({ rows, folds, paragraphs, button: !!button, ...out }));
if (input.click && button) {
  const btn = { disabled: false };
  button.on.click({ currentTarget: btn }).then(() => done({ calls, toasts, refreshed, sig: S.settingsSig, disabledAfter: btn.disabled }));
} else done({ calls, toasts, refreshed });
