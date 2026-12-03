"use strict";
/* Draws Setup -> Lights -> Connections (connectionsSection of glowstage/ui/setup.js, the real file) with a very small stand-in for
   the page, for tests/test_setup_connections.py: reads one JSON case from stdin ({data, shut, click}), prints each row of the section:
   its id, name, status, line, the controls on its right, and its folds (summary, open, controls inside, words inside). */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
const noop = () => {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, open: false };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = noop;
  n.focus = noop;
  n.append = (...more) => { for (const k of more.flat(Infinity)) if (k != null && k !== false) n.kids.push(k); };
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else n.attrs[k] = v;
  }
  if (n.attrs.open !== undefined) n.open = true;
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: input.data, settingsSig: "" };
if (input.shut) S.foldedShut = new Set(input.shut);
const calls = [];
const ctx = { S, h, call: async (...a) => { calls.push(a); }, callRaw: async (...a) => { calls.push(a); return { ok: true }; }, callDone: async (...a) => { calls.push(a); return true; },
  refresh: noop, toast: noop, openModal: noop, openPairDialog: noop, openDmxEditor: noop, setTimeout: noop, $: () => ({}),
  JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
vm.runInContext(src + "\nthis.sec = connectionsSection;", ctx);
const tree = ctx.sec();

const words = s => (String(s).match(/\S+/g) || []).length;
const all = (n, test, into = []) => {
  if (!n || typeof n !== "object") return into;
  if (test(n)) into.push(n);
  for (const k of n.kids) all(k, test, into);
  return into;
};
const text = n => (typeof n === "string" ? n : !n ? "" : (n.attrs.text || "") + n.kids.map(text).join(""));
const isControl = n => n.tag === "input" || n.tag === "select" || n.tag === "button";
const cls = (n, c) => String(n.attrs.class || "").split(" ").includes(c);
const rowOf = n => {
  const main = all(n, k => cls(k, "game-main"))[0];
  const control = all(n, k => cls(k, "game-control"))[0];
  const line = all(main, k => cls(k, "game-line"))[0];
  const folds = n.kids.filter(k => k && k.tag === "details").map(d => ({
    summary: text(d.kids.find(k => k.tag === "summary")), key: d.attrs["data-fold"], open: d.open,
    controls: all(d, isControl).length, words: words(text(d)) }));
  const visible = text({ attrs: {}, kids: n.kids.filter(k => !(k && k.tag === "details")) });
  return { id: n.attrs.id || null, name: text(all(main, k => k.tag === "strong")[0]), status: text(all(main, k => cls(k, "muted"))[0]).replace(/^ · /, ""),
    line: line ? line.attrs.text : "", controls: all(control, isControl).map(c => c.attrs["aria-label"] || c.attrs.text || c.tag), folds, visibleWords: words(visible) };
};

const rows = [];
const groups = [];
for (const k of tree.kids) {
  if (!k || typeof k !== "object") continue;
  if (cls(k, "conn-group")) { groups.push(k.attrs.id); for (const r of k.kids) rows.push(rowOf(r)); }
  else if (cls(k, "conn-row")) rows.push(rowOf(k));
}
const out = { section: tree.attrs.id, tag: tree.tag, heading: text(all(tree, k => k.tag === "h3")[0]), groups, rows,
  nestedSections: all(tree, k => k.tag === "section").length - 1 };
if (input.click) {         // a click on a button of the row (by its text): does the fold of that row open
  const btn = all(tree, k => k.tag === "button" && k.attrs.text === input.click.text)[0];
  const fold = all(tree, k => k.tag === "details" && k.attrs["data-fold"] === input.click.fold)[0];
  out.before = fold.open;
  if (btn.on.click) btn.on.click();
  out.after = fold.open;
}
out.calls = calls.length;
console.log(JSON.stringify(out));
