"use strict";
/* Runs the "Find a setting" field of Setup's header (cut out of glowstage/ui/app.js, with Ctrl+K's searchMatches and
   the real commands.js) against a very small stand-in for the page, for tests/test_setup_search.py: reads a JSON
   list of steps from stdin, prints [{...state after each step}] as JSON. findSetting is a recorder. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const app = fs.readFileSync(path.join(UI, "app.js"), "utf8").replace(/\r\n/g, "\n");
const Commands = require(path.join(UI, "commands.js"));
const MATCHES = app.slice(app.indexOf("function searchMatches("), app.indexOf("function buildSearch()"));
const BLOCK = app.slice(app.indexOf("/* ===== find a setting"), app.indexOf("/* ===== end of find a setting"));

class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tagName = tag.toUpperCase(); this.attrs = {}; this.listeners = {}; this.children = []; this.parentElement = null;
    this.hidden = false; this.value = ""; this.className = ""; this.textContent = "";
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") this.className = v; else if (k === "text") this.textContent = v; else this.attrs[k] = String(v);
    }
    if (this.attrs.id) this.id = this.attrs.id;
    for (const kid of kids.flat(Infinity)) if (kid) this.append(kid);
  }
  append(kid) { kid.parentElement = this; this.children.push(kid); }
  replaceChildren(...kids) { this.children = []; kids.forEach(k => this.append(k)); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  contains(n) { for (; n; n = n.parentElement) if (n === this) return true; return false; }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (sel === ".qs-row" && n.className.split(" ").includes("qs-row")) return n; return null; }
  scrollIntoView() {}
}
const reg = {};
const make = (tag, id, attrs = {}) => (reg[id] = new Node(tag, { id, ...attrs }));
const input = make("input", "setup-find-input", { role: "combobox", "aria-expanded": "false", "aria-controls": "setup-find-list", "aria-activedescendant": "" });
const list = make("ul", "setup-find-list", { role: "listbox" }); list.hidden = true;
const empty = make("p", "setup-find-empty", { role: "status" }); empty.hidden = true;
const pop = make("div", "setup-find-pop"); pop.hidden = true;
const box = make("div", "setup-find"); [input, pop].forEach(n => box.append(n)); [list, empty].forEach(n => pop.append(n));
const outside = new Node("button");
const docListeners = {};
const calls = [];
const ctx = {
  Commands, calls, clamp: (v, lo, hi) => Math.min(hi, Math.max(lo, v)),
  $: sel => reg[sel.slice(1)],
  h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
  fill: (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false)),
  findSetting: go => calls.push(go),
  document: { addEventListener: (t, fn) => { (docListeners[t] = docListeners[t] || []).push(fn); } },
};
vm.createContext(ctx);
vm.runInContext(MATCHES + BLOCK + "\nthis.api = { bindSetupFind, setupFindMatches, SETUP_FIND_MAX };", ctx);
ctx.api.bindSetupFind();

const fire = (node, type, ev = {}) => {
  const e = { type, target: node, key: "", isComposing: false, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
  for (const fn of node.listeners[type] || []) fn(e);
  return e;
};
const state = extra => ({
  value: input.value, expanded: input.attrs["aria-expanded"], active: input.attrs["aria-activedescendant"],
  popHidden: pop.hidden, listHidden: list.hidden, emptyHidden: empty.hidden, emptyText: empty.textContent,
  rows: list.children.map(r => ({ id: r.id, role: r.attrs.role, selected: r.attrs["aria-selected"], name: r.children[0].textContent, where: r.children[1].textContent })),
  calls: calls.slice(), ...extra,
});

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const out = [];
  for (const step of JSON.parse(raw)) {
    let extra = {};
    if (step.type != null) { input.value = step.type; fire(input, "input"); }
    else if (step.key) { const e = fire(input, "keydown", { key: step.key }); extra = { prevented: e.defaultPrevented, stopped: e.stopped }; }
    else if (step.focus) fire(input, "focus");
    else if (step.click != null) fire(list, "click", { target: list.children[step.click] });
    else if (step.outside) for (const fn of docListeners.mousedown || []) fn({ target: outside });
    else if (step.inside) for (const fn of docListeners.mousedown || []) fn({ target: input });
    else if (step.matches != null) extra = { matches: ctx.api.setupFindMatches(step.matches).map(s => ({ name: s.name, go: s.go, tag: s.tag })) };
    out.push(state(extra));
  }
  process.stdout.write(JSON.stringify(out));
});
