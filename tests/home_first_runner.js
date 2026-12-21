"use strict";
/* Runs Home's status line code (cut out of the real app.js) with a very small stand-in for the page, for
   tests/test_home_first.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (src, start, end) => {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
};
const line = (src, start) => { const a = src.indexOf(start); if (a < 0) throw new Error("not found: " + start); return src.slice(a, src.indexOf("\n", a)); };

class Node {
  constructor() { this.hidden = false; this.title = ""; this.textContent = ""; this.attrs = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const nodes = { "#last-change": new Node(), "#automatic-line": new Node() };
const ctx = { S: { data: input.data }, $: sel => nodes[sel], Date, Number, String };
vm.createContext(ctx);
vm.runInContext([line(app, "function setText("), line(app, "const changeLine = "), line(app, "const kindWord = "), line(app, "const stepTime = "),
  cut(app, "function renderLastChange() {", "}"), cut(app, "function renderAutomaticLine() {", "}"),
  "this.api = { renderLastChange, renderAutomaticLine };"].join("\n"), ctx);
ctx.api.renderLastChange();
ctx.api.renderAutomaticLine();
const out = n => ({ hidden: n.hidden, text: n.textContent, title: n.title, label: n.attrs["aria-label"] || "" });
console.log(JSON.stringify({ last: out(nodes["#last-change"]), automatic: out(nodes["#automatic-line"]) }));
