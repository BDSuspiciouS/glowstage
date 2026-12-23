"use strict";
/* Paints the "what needs you" line of Setup and the dot on a tab (cut out of glowstage/ui/setup.js) on a very small stand-in
   for the page, for tests/test_setup_need.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
const cut = start => {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 2);
};
const tabsAt = src.indexOf("const SETUP_TABS");
const TABS = src.slice(tabsAt, src.indexOf("\n];\n", tabsAt) + 3);

const node = attrs => ({ attrs: { ...attrs }, hidden: false, textContent: "", onclick: null,
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
  setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; } });
const line = node(), words = node(), landed = [];
line.hidden = true;
let need = null;
const ctx = { $: sel => (sel === "#setup-need" ? line : sel === "#setup-need-text" ? words : null),
  setupNeeds: () => need, landOnSetupNeed: n => landed.push(n.text) };
vm.createContext(ctx);
vm.runInContext(TABS + cut("function paintSetupNeed(") + "\n" + cut("function paintTabNeed(") + "\nthis.api = { paintSetupNeed, paintTabNeed };", ctx);

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const tabs = ["lights", "games", "app"].map(id => {
  const dot = node(); dot.hidden = true;
  const tab = node({ "data-tab": id });
  tab.querySelector = () => dot;
  return tab;
});
const seen = input.steps.map(step => {
  need = step;
  ctx.api.paintSetupNeed();
  for (const t of tabs) ctx.api.paintTabNeed(t);
  if (need) line.onclick();
  return { hidden: line.hidden, words: words.textContent,
    tabs: tabs.map(t => ({ dot: !t.querySelector().hidden, label: t.getAttribute("aria-label"), title: t.getAttribute("title") })) };
});
console.log(JSON.stringify({ seen, landed }));
