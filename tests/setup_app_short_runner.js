"use strict";
/* Draws Setup → App from the real glowstage/ui/setup.js (with anywhereKeys of app.js) with a very small stand-in for the page,
   for tests/test_setup_app_short.py. Reads one JSON case from stdin: {settings, keys, taken, update, updating, opened, look,
   check: [answers]}. Prints the marked rows in view and folded, the fold lines, the key list, and the version row; with
   "check" it presses "Check for updates" and prints every text the row went through and the backend calls. "opened" are the
   settings as they were when the tab was opened, when they changed since. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const src = read("setup.js"), app = read("app.js");
const noop = () => {};
const byId = {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "", hidden: false };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = noop;
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "hidden") n.hidden = true;
    else { n.attrs[k] = v; if (k === "text") n.textContent = v; if (k === "id") byId["#" + v] = n; }
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], said = [], answers = (input.check || []).slice();
const settings = input.settings || {};
const S = { page: "setup", setupTab: "app", settingsSig: "x", updateLook: input.look || "", data: {
  settings: input.opened || settings, update: input.update || null, updating: { canInstall: true, ...(input.updating || {}) },
  about: { name: "Glowstage", version: "0.9.15", repo: "https://example.test", donate: [], commandLine: { prefix: "g", rows: [{ args: "--on", text: "On" }] } },
  hotkeysTaken: input.taken || [], hotkeyKeys: input.keys || [], devices: [{ id: "a", name: "Desk strip" }], games: {},
  lockKeys: {}, micMute: {}, signalKeys: {}, volumeKeys: {}, timerKeys: {}, gameKeys: {}, hotkeyGlow: {}, service: { setup: false } } };
const note = () => { const t = byId["#app-update-text"]; if (t) said.push(t.textContent); };
const ctx = { S, h, mark: null, $: sel => byId[sel] || null, call: async (...a) => { calls.push(a); },
  callRaw: async (m, ...a) => {
    calls.push([m, ...a]);
    note();
    if (m !== "online_check_state") return { ok: true };
    const answer = answers.shift();
    if (answer && answer.update !== undefined) S.data.update = answer.update;      // (the page hears of it with its next poll)
    return answer && answer.fail ? { ok: false, error: "no" } : { ok: true, result: answer || { looking: true, failed: false, version: "" } };
  },
  refresh: async () => {}, setTimeout: done => done(), toast: noop, installBlock: () => null, copyText: async () => true,
  openSupport: noop, openHotkeys: noop, closeSettings: noop, openWizard: noop, openCheck: noop, openReport: noop, openKeys: noop,
  openModal: noop, UI_ZOOMS: [90, 100, 115, 130, 150], JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
const a = app.indexOf("function anywhereKeys()");
vm.runInContext(app.slice(a, app.indexOf("\n}\n", a) + 3), ctx);
vm.runInContext(src + "\nthis.pieces = { appSection, appChanged };", ctx);

let tree = ctx.pieces.appSection();
if (input.opened) {                                      // (switched while the tab is open: drawn again, what is in view held)
  S.data.settings = settings;
  tree = ctx.pieces.appSection();
}

const textOf = n => (typeof n === "string" ? n : !n ? "" : n.textContent || (n.kids || []).map(textOf).join(" ").trim());
const out = { visible: [], folded: [], folds: [], keys: [], keysFolded: null, warning: "" };
const walk = (n, folded) => {
  if (!n || typeof n !== "object") return;
  if (n.attrs["data-find"]) (folded ? out.folded : out.visible).push(n.attrs["data-find"]);
  if (n.tag === "p" && /^Another program/.test(n.textContent) && !folded) out.warning = n.textContent;
  if (n.tag === "ul") { out.keys = n.kids.map(li => li.kids.map(textOf)); out.keysFolded = folded; }
  if (n.tag === "details") {
    const summary = n.kids.find(k => k && k.tag === "summary");
    out.folds.push(textOf(summary));
    for (const k of n.kids) if (k !== summary) walk(k, true);
    return;
  }
  for (const k of n.kids) walk(k, folded);
};
walk(tree, false);

const versionRow = () => ({ text: byId["#app-update-text"].textContent,
  button: byId["#app-update-get"].hidden ? "" : byId["#app-update-get"].textContent, role: byId["#app-update-text"].attrs.role });
(async () => {
  out.row = versionRow();
  if (input.press === "check") {
    await byId["#app-update-look"].on.click();
    note();
    out.row = versionRow();
  }
  if (input.press === "get") await byId["#app-update-get"].on.click();
  console.log(JSON.stringify({ ...out, said, calls, look: S.updateLook }));
})();
