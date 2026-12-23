"use strict";
/* Draws Setup -> Lights -> Connections and the "Missing a light?" line (connectionsSection and addSection of glowstage/ui/setup.js, the real file) with a very small stand-in for
   the page, for tests/test_setup_connections.py: reads one JSON case from stdin ({data, shut, click, then, leave, jump, forget}), prints
   each row of the section: its id, name, status, line, the controls on its right, its folds (summary, open, controls inside, words
   inside) and whether it is in "More to connect". `then` changes the data and draws again (`leave`: after a visit to another tab). */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
const noop = () => {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, open: false };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = (ev, fn) => { n.on[ev] = fn; };
  n.focus = noop;
  n.closest = tag => { for (let x = n; x; x = x.parentElement) if (x.tag === tag) return x; return null; };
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
const S = { data: input.data, settingsSig: "", page: "setup", setupTab: "lights", addForm: null };
if (input.shut) S.foldedShut = new Set(input.shut);
const calls = [];
const modals = [], menus = [];
let tree = null;
const find = (n, id) => !n || typeof n !== "object" ? null : n.attrs.id === id ? n : n.kids.reduce((got, k) => got || find(k, id), null);
const store = {};
const ctx = { icon: noop, localStorage: { setItem: (k, v) => { store[k] = v; }, getItem: k => store[k] || null },
  document: { getElementById: id => find(tree, id) }, S, h, call: async (...a) => { calls.push(a); }, callRaw: async (...a) => { calls.push(a); return { ok: true }; }, callDone: async (...a) => { calls.push(a); return true; },
  refresh: noop, toast: noop, openModal: m => modals.push(m), openPairDialog: noop, openDmxEditor: noop, setTimeout: noop, $: () => null,
  JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
vm.runInContext(src + "\nthis.sec = connectionsSection; this.add = addSection; this.showTab = showSetupTab; this.jump = showSetupSection;", ctx);
ctx.openActionMenu = (anchor, items, name) => menus.push({ anchor, items, name });
S.addForm = { kind: "wled", values: {} };
// (the "Missing a light?" line is on the Lights card now: drawn after the connections, so a jump and a look find both)
const draw = () => { const sec = ctx.sec(); sec.append(ctx.add()); return sec; };
tree = draw();
if (input.then) {
  if (input.leave) { ctx.showTab("games"); ctx.showTab("lights"); }
  Object.assign(S.data, input.then);
  tree = draw();
}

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
const rowOf = (n, more) => {
  const main = all(n, k => cls(k, "status-line"))[0];
  const control = all(n, k => cls(k, "game-control"))[0];
  const line = all(n, k => cls(k, "game-line"))[0];
  const own = n.kids.flat(Infinity);
  const folds = own.filter(k => k && k.tag === "details").map(d => ({
    summary: text(d.kids.find(k => k.tag === "summary")), key: d.attrs["data-fold"], open: d.open,
    controls: all(d, isControl).length, words: words(text(d)) }));
  const summaries = own.filter(k => k.tag === "details").map(d => d.kids.find(k => k.tag === "summary"));
  const visible = text({ attrs: {}, kids: [...summaries, ...own.filter(k => k.tag !== "details")] });
  return { id: n.attrs.id || null, more: !!more, name: text(all(main, k => k.tag === "strong")[0]), status: text(all(main, k => cls(k, "muted"))[0]).replace(/^ · /, ""),
    line: line ? line.attrs.text : "", controls: all(control, isControl).map(c => c.attrs["aria-label"] || c.attrs.text || c.tag), folds, visibleWords: words(visible) };
};

const link = (n, parent) => { if (!n || typeof n !== "object") return; n.parentElement = parent; n.kids.forEach(k => link(k, n)); };
link(tree, null);
const more = all(tree, k => k.tag === "details" && k.attrs["data-fold"] === "conn:more")[0];
const rows = all(tree, k => cls(k, "conn-row")).map(r => rowOf(r, r.closest("details") === more && !!more));
const addLine = all(tree, k => k.attrs.id === "add-section")[0];
const addForm = all(addLine, k => k.tag === "details")[0];
const add = { words: text(all(addLine, k => cls(k, "add-line"))[0]), controls: all(all(addLine, k => cls(k, "add-line"))[0], isControl).map(c => c.attrs.text),
  dots: all(addLine, k => cls(k, "dev-dot")).length, key: addForm.attrs["data-fold"], open: addForm.open, inForm: all(addForm, isControl).length };
const out = { add, section: tree.attrs.id, tag: tree.tag, heading: text(all(tree, k => k.tag === "h3")[0]), rows,
  more: more ? { summary: text(more.kids.find(k => k.tag === "summary")), open: more.open } : null,
  addExpanded: (all(tree, k => k.tag === "button" && k.attrs.text === "Add by address")[0] || { attrs: {} }).attrs["aria-expanded"],
  nestedSections: all(tree, k => k.tag === "section").length - 1 };
if (input.click) {         // a click on a button of the row (by its text): does the fold of that row open
  const btn = all(tree, k => k.tag === "button" && k.attrs.text === input.click.text)[0];
  const fold = all(tree, k => k.tag === "details" && k.attrs["data-fold"] === input.click.fold)[0];
  out.before = fold.open;
  if (btn.on.click) btn.on.click();
  out.after = fold.open;
}
if (input.jump) {
  const el = ctx.jump(input.jump);
  out.jumped = !!el;
  out.hiddenBy = [];
  for (let n = el && el.parentElement; n; n = n.parentElement) if (n.tag === "details" && !n.open) out.hiddenBy.push(n.attrs["data-fold"]);
}
if (input.forget) {
  const btn = all(tree, k => k.tag === "button" && k.attrs["aria-label"] === `More for ${input.forget}`)[0];
  btn.on.click();
  out.menu = menus[0].items.map(i => ({ text: i.text, label: i.label, hint: i.hint }));
  menus[0].items[0].run();
  out.asked = { calls: calls.length, title: modals[0].title, ok: modals[0].ok, text: modals[0].body.attrs.text };
  modals[0].onOk();
  out.callsAfter = calls;
}
out.calls = calls.length;
console.log(JSON.stringify(out));
