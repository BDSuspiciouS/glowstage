"use strict";
/* Runs the "Coming up" card's code (cut out of the real app.js) with a very small stand-in for the page, for
   tests/test_upcoming.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const app = fs.readFileSync(path.join(UI, "app.js"), "utf8").replace(/\r\n/g, "\n");

/** The source from `start` up to and including the first line that equals `end` (a closing brace at the line start). */
function cut(src, start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
const line = (src, start) => { const a = src.indexOf(start); if (a < 0) throw new Error("not found: " + start); return src.slice(a, src.indexOf("\n", a)); };

/** A node: tag, attributes, children, listeners; enough of the DOM for h(), fill() and the card. */
class Node {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.on = {}; this.hidden = false; this.dataset = {}; this.textContent = ""; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { this.on[type] = fn; }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; }
  contains() { return false; }
  querySelectorAll(sel) { const out = []; const walk = n => { for (const k of n.kids) { if (k.tag === sel) out.push(k); walk(k); } }; walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  focus() {}
  set className(v) { this.attrs.class = v; }
  get className() { return this.attrs.class || ""; }
  style = {};
  classList = { contains: () => false };
}
const words = n => (typeof n === "string" ? n : [n.textContent, ...n.kids.map(words)].filter(Boolean).join(" "));
const find = (n, pred, out = []) => { if (pred(n)) out.push(n); n.kids.forEach(k => typeof k === "object" && find(k, pred, out)); return out; };

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const nodes = { "#home-upcoming": new Node("section"), "#upcoming-more": new Node("span"), "#upcoming-list": new Node("ul"), "#upcoming-empty": new Node("p") };
const log = { opened: [], skipped: [], undone: [] };
const ctx = {
  S: { upcoming: input.upcoming, data: {} }, Array, JSON, Object, document: { createElement: tag => new Node(tag), activeElement: null },
  $: sel => nodes[sel], visible: () => (input.lights === 0 ? [] : [{}]),
  jumpToAutomatic: ref => log.opened.push(ref), skipUpcoming: it => log.skipped.push(it.what), unskipUpcoming: it => log.undone.push(it.what),
};
vm.createContext(ctx);
vm.runInContext([cut(app, "function h(tag, attrs = {}, ...kids) {", "}"), line(app, "function setText("), line(app, "const fill = "),
  line(app, "const UPCOMING_MAX = "), cut(app, "function upcomingRow(", "}"), cut(app, "function renderUpcoming() {", "}"),
  "this.api = { upcomingRow, renderUpcoming };"].join("\n"), ctx);

const node = n => ({ tag: n.tag, class: n.attrs.class || "", text: words(n) });
if (input.case === "card") {
  ctx.api.renderUpcoming();
  const rows = nodes["#upcoming-list"].kids;
  console.log(JSON.stringify({
    hidden: nodes["#home-upcoming"].hidden, listHidden: nodes["#upcoming-list"].hidden, emptyHidden: nodes["#upcoming-empty"].hidden,
    more: nodes["#upcoming-more"].textContent, rows: rows.length, rowTags: rows.map(r => r.tag),
    buttons: rows.map(r => find(r, n => n.tag === "button").map(b => ({ text: words(b), label: b.attrs["aria-label"] || "" }))),
    text: rows.map(words),
  }));
} else if (input.case === "click") {
  const row = ctx.api.upcomingRow(input.item, { open: it => log.opened.push(it.ref), skip: it => log.skipped.push(it.what), undo: it => log.undone.push(it.what) });
  const buttons = find(row, n => n.tag === "button");
  for (const b of buttons) b.on.click();
  console.log(JSON.stringify({ buttons: buttons.map(b => b.attrs["data-act"]), ...log, rowClass: row.attrs.class }));
}
