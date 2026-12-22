"use strict";
/* Opens the three windows that belong together (openAutomatic, openChanges, openHistory in glowstage/ui/app.js) with the
   page's own h() and a very small stand-in for the page, for tests/test_why_windows.py: reads one JSON case from stdin,
   does its steps and prints what the window says after each as one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const between = (a, b) => {
  const i = src.indexOf(a), j = src.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + (i < 0 ? a : b));
  return src.slice(i, j);
};
const line = start => between(start, "\n") + "\n";

let doc;
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {}; this.hidden = false; this.checked = false;
    this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }      // (as in a browser: anything else becomes text)
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "checked") this.checked = true; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  focus() { doc.activeElement = this; }
  all() { return [this, ...this.kids.flatMap(k => k instanceof Node ? k.all() : [])]; }
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
doc = { createElement: tag => new Node(tag), activeElement: null };
const log = { calls: [], toasts: [], jumps: [], closed: 0, opened: 0 };
const lists = (input.lists || []).slice();
let shown = null;
const modal = { hidden: true };
const find = id => shown && shown.body.all().find(n => n.attrs.id === id);
const ctx = { document: doc, Node, Map, Set, Object, String, Array, Date, Infinity, Math, RegExp,
  setTimeout: fn => { fn(); return 0; },
  S: { data: input.data || {} },
  $: sel => sel === "#modal" ? modal : find(sel.slice(1)),
  openModal: m => { shown = m; modal.hidden = false; log.opened++; },
  closeModal: () => { modal.hidden = true; log.closed++; },
  toast: (msg, isError) => log.toasts.push([msg, !!isError]),
  refresh: async () => {},
  jumpToAutomatic: where => log.jumps.push(where),
  undoTo: step => log.calls.push(["undoTo", step.id]),
  redoNow: () => log.calls.push(["redo"]),
  call: async name => { log.calls.push([name]); return name === "change_log" ? input.changes : lists.shift(); },
  callRaw: async (name, ...args) => {
    log.calls.push([name, ...args]);
    const r = (input.answers || []).shift();
    return r || { ok: true, result: lists.shift() || [] };
  },
};
vm.createContext(ctx);
vm.runInContext(between("function h(tag", "\n/** Replaces a node's children")
  + between("/* ===== The three windows that belong together", "/* ===== end of Undo")
  + line("const undoHistory = ") + line("const stepTime = ") + line("const changeLine = ") + line("const kindWord = ")
  + between("/** Where the setting is of what made a change", "/* ===== end of Why did my lights change?")
  + between("/** One row of \"What's switched on\"", "/* ===== end of What's switched on")
  + "\nthis.open = { automatic: openAutomatic, changes: openChanges, history: openHistory }; this.causeSetting = causeSetting; this.dayWord = dayWord;", ctx);

const tick = () => new Promise(r => setImmediate(r));
const rowsOf = () => shown.body.all().filter(n => /(^| )(automatic|history)-row( |$)/.test(n.className));
function picture() {
  const all = shown.body.all();
  const texts = [shown.title, shown.body.textContent,
    ...all.flatMap(n => ["aria-label", "title"].map(k => n.attrs[k]).filter(v => v !== undefined))];
  return {
    title: shown.title, text: shown.body.textContent, texts,
    tabs: all.filter(n => n.attrs.role === "tab").map(n => [n.textContent, n.attrs["aria-selected"]]),
    heads: all.filter(n => n.tag === "h3").map(n => n.textContent),
    focus: doc.activeElement ? doc.activeElement.attrs["aria-label"] || doc.activeElement.textContent : "",
    rows: rowsOf().map(r => {
      const inside = r.all();
      const box = inside.find(n => n.tag === "input");
      return {
        text: r.textContent, role: r.attrs.role,
        parts: Object.fromEntries(inside.filter(n => /(history-time|history-what|history-by|automatic-detail)/.test(n.className)).map(n => [n.className.split(" ")[0], n.textContent])),
        buttons: inside.filter(n => n.tag === "button" && !n.hidden).map(n => n.attrs["aria-label"] || n.textContent),
        box: box ? { checked: box.checked, name: box.attrs["aria-label"], role: box.attrs.role } : null,
      };
    }),
  };
}

(async () => {
  const out = { shots: [] };
  if (input.causes) out.causes = input.causes.map(ctx.causeSetting);
  for (const [what, a, b] of input.steps || []) {
    if (what === "open") await ctx.open[a](b);
    else if (what === "switch") { const box = rowsOf()[a].all().find(n => n.tag === "input"); box.focus(); box.checked = !box.checked; await box.on.change(); }
    else if (what === "press") { const btn = rowsOf()[a].all().find(n => n.tag === "button" && (n.attrs["aria-label"] || n.textContent).startsWith(b)); await btn.on.click(); }
    else if (what === "close") ctx.closeModal();
    else if (what === "tab") await find(`why-tab-${a}`).on.click();
    await tick(); await tick();
    out.shots.push(picture());
  }
  Object.assign(out, log);
  console.log(JSON.stringify(out));
})();
