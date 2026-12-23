"use strict";
/* Runs Setup -> Lights (cut out of glowstage/ui/setup.js) and the groups part over a very small stand-in for the page, for
   tests/test_lights_first.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const setup = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
function cut(src, start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "" };
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") { n.textContent = v; n.attrs.text = v; }
    else n.attrs[k] = v;
  }
  n.append = (...more) => n.kids.push(...more);
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const words = n => !n || typeof n !== "object" ? String(n || "") : [n.textContent, ...(n.kids || []).map(words)].filter(Boolean).join(" ");
const all = (root, pred) => { const out = []; const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); }; walk(root); return out; };

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], toasts = [];
const S = { data: { devices: input.devices, groups: input.groups || [], settings: {}, hubs: [] } };
const stub = () => null;
const ctx = { S, h, JSON, Object, Math, calls, toasts,
  plural: (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`,
  callRaw: async () => ({ ok: true }), call: async () => {}, refresh: () => {}, toast: t => toasts.push(t), icon: stub, byId: () => null,
  callDone: async (...a) => { calls.push(a); return true; },
  placeTape: stub, lockButton: stub, driverOf: () => null, kindTitle: () => "Light", isLocked: () => false, clamp: Math.min,
  stripMeta: d => d.paired === false ? { text: "Not paired", warn: true } : !d.online ? { text: d.error || "Offline", warn: true } : { text: "Off" },
  moreButton: () => h("button", { text: "More" }), openPairDialog: stub, openGroupDialog: stub, openModal: stub,
  lightWord: () => "Light", lightBody: () => [], addSection: stub,     // (what is behind a light's line: tests/test_setup_lights.py)
  confirmDeleteGroup: stub, touchBlock: stub, foldable: (k, s, ...b) => Object.assign(h("details", {}, h("summary", {}, s), b), { setAttribute() {}, addEventListener() {}, querySelector() { return this.kids[0]; } }), moreInfo: () => null,
  appTucked: () => null, visible: () => [], $: stub };
vm.createContext(ctx);
const helpers = ["function lightAddress(", "function channelsOf("].map(f => cut(setup, f, "}")).join("\n")
  + "\nconst lightsChanged = () => [];\n";
vm.runInContext("const MAX_GROUPS = 12;\n" + helpers + cut(setup, "function lightsSection() {", "}") + "\n" + cut(setup, "function groupsPart() {", "}")
  + "\nthis.lights = lightsSection; this.groups = groupsPart;", ctx);

(async () => {
  const sec = ctx.lights();
  const kids = sec.kids;
  const rows = kids.filter(k => k && k.attrs && k.attrs.class && k.attrs.class.split(" ").includes("light-row"));
  const names = rows.map(r => all(r, n => n.attrs && n.attrs.class === "dev-name")[0].textContent);
  const groupsAt = kids.findIndex(k => k && k.attrs && k.attrs.class === "your-groups");
  const firstRowAt = kids.indexOf(rows[0]);
  const btn = all(sec, n => n.attrs && n.attrs.id === "find-lights")[0];
  let toastAfter = null;
  if (btn) { await btn.on.click(); toastAfter = toasts.slice(); }
  const counts = all(sec, n => n.attrs && n.attrs.class === "hint light-count").map(words);
  const g = ctx.groups();
  const makeBtn = all(g, n => n.tag === "button" && n.attrs.text === "Make a group")[0];
  done({ names, groupsAt, firstRowAt, count: counts[0] || null, find: btn ? { text: btn.attrs.text, calls: calls.slice(), toasts: toastAfter } : null,
    groupsText: words(g), makeDisabled: !!(makeBtn && makeBtn.attrs.disabled), makeInHead: !!all(g, n => n.attrs && n.attrs.class === "groups-head")[0] });
  function done(o) { console.log(JSON.stringify(o)); }
})();
