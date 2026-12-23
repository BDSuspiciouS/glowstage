"use strict";
/* Opens a small menu (openActionMenu, setup.js) in a pretend page, then goes on without touching the menu, for
   tests/test_menu_closes.py. Reads one JSON case from stdin: {then: "page" | "search" | "window" | "inside"}, prints
   {open, expanded, focus, back}. The code is the real one, cut out of app.js and setup.js. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
const cut = (src, from, to = "\n}\n") => {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error("not found: " + from);
  return src.slice(a, b + (to === "\n}\n" ? 3 : 0));
};

const heard = {};                        // what the page listens to: {focusin: [fn, ...]}
const listen = { addEventListener: (k, fn) => (heard[k] = heard[k] || []).push(fn),
  removeEventListener: (k, fn) => { heard[k] = (heard[k] || []).filter(f => f !== fn); } };
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.style = {}; this.on = {}; this.hidden = false; this.up = null; }
  append(...kids) { for (const k of kids) if (k instanceof Node) { k.up = this; this.kids.push(k); } }
  remove() { if (this.up) this.up.kids = this.up.kids.filter(k => k !== this); this.up = null; if (this.contains(doc.activeElement)) doc.activeElement = body; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k, fn) { this.on[k] = fn; }
  contains(n) { for (; n; n = n.up) if (n === this) return true; return false; }
  get isConnected() { return body.contains(this); }
  querySelectorAll() { return this.kids.filter(k => k.attrs.role === "menuitem"); }
  getBoundingClientRect() { return { left: 0, right: 100, top: 0, bottom: 30 }; }
  focus() { doc.activeElement = this; for (const fn of heard.focusin || []) fn({ target: this }); }
}
const body = new Node("body");
const doc = { body, activeElement: body, ...listen };
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const nodes = {};
const $ = sel => nodes[sel] || (nodes[sel] = new Node(sel));
const QS = { open: false, root: new Node("search"), input: new Node("search input") };
body.append(QS.input);

const ctx = {
  document: doc, window: { innerWidth: 1280, innerHeight: 860, ...listen }, $, QS, S: { page: "home", data: {} }, Math, console,
  icon: () => null, uiZoom: () => 1, render() {}, renderSearch() {}, loadUpcoming() {},
  h: (tag, attrs, ...kids) => {
    const n = new Node(tag);
    for (const [k, v] of Object.entries(attrs || {})) if (typeof v === "string") n.attrs[k] = v;
    n.append(...kids);
    return n;
  },
};
vm.createContext(ctx);
vm.runInContext([cut(setup, "let actionMenu = null;", "/** The \"More\" button of a row"), cut(app, "function go(page) {"),
  cut(app, "function openSearch() {"), cut(app, "function closeSearch() {"),
  "this.go = go; this.openSearch = openSearch; this.closeSearch = closeSearch; this.openActionMenu = openActionMenu; this.isOpen = () => !!actionMenu;"].join("\n"), ctx);

const button = new Node("button"), other = new Node("button of a window");
button.name = "the menu's button";
other.name = "the window";
QS.input.name = "search";
body.append(button, other);
button.focus();
ctx.openActionMenu(button, [{ text: "Focus timer", run() {} }, { text: "Countdown", run() {} }], "Timers");
const menu = body.kids[body.kids.length - 1];
const was = ctx.isOpen();
if (input.then === "page") ctx.go("setup");
if (input.then === "search") ctx.openSearch();
if (input.then === "window") other.focus();
if (input.then === "inside") menu.kids[1].focus();
const out = { was, open: ctx.isOpen(), shown: menu.isConnected, expanded: button.attrs["aria-expanded"], focus: doc.activeElement.name || "",
  listening: (heard.focusin || []).length };
if (input.then === "search") { ctx.closeSearch(); out.back = doc.activeElement.name || ""; }
console.log(JSON.stringify(out));
