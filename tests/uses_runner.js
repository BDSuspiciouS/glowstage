"use strict";
/* Runs what a delete window says about who else uses a preset or a group, and what Setup says about times and looks whose preset
   or group is gone (cut out of glowstage/ui/app.js) with the page's own h(), for tests/test_uses.py. Reads one JSON case from stdin
   ({data} or {uses}), prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = start => {
  const a = app.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return app.slice(a, app.indexOf("\n}\n", a) + 3);
};
const line = start => { const a = app.indexOf(start); if (a < 0) throw new Error("not found: " + start); return app.slice(a, app.indexOf("\n", a) + 1); };

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; }
  append(k) { this.kids.push(k); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener() {}
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : String(k)).join(""); }
  set textContent(t) { this.kids = [String(t)]; }
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const asked = [], landed = [], tabs = [], sought = [];
// (a card that is taller once its line is filled)
const made = new Node("p");
const card = { style: {}, offsetTop: input.top === undefined ? 200 : input.top, get offsetHeight() { return made.textContent ? 260 : 200; } };
const control = label => ({ label, matches: () => true, closest: () => null, getAttribute: () => label });
const body = {
  querySelectorAll: () => (input.controls || []).map(control),
  querySelector: sel => { sought.push(sel); return control(sel); },
};
const ctx = {
  S: { data: input.data || {} }, Node, document: { createElement: tag => new Node(tag) }, $: sel => (sel === ".modal-card" ? card : body),
  driverOf: () => ({ title: "Hue bridge" }),
  callRaw: async (method, name) => { asked.push([method, name]); return { ok: true, result: input.uses }; },
  showSetupTab: id => { tabs.push(id); return true; },
  landOn: (el, c) => { landed.push(c ? c.label : el.label); return true; },
};
vm.createContext(ctx);
vm.runInContext([cut("function h(tag"), line("function setText("), cut("function usedByLine("), cut("function usedByWords("),
  line("const usedByGone = "), cut("function brokenUses("), cut("function setupNeeds("), cut("function landOnSetupNeed("),
  "this.api = { usedByLine, usedByGone, setupNeeds, landOnSetupNeed };"].join("\n"), ctx);

(async () => {
  if (input.uses !== undefined) {
    const p = ctx.api.usedByLine("preset_uses", "Cozy");
    p.closest = () => card;
    p.append = k => made.append(k);
    Object.defineProperty(p, "textContent", { get: () => made.textContent, set: t => { made.textContent = t; } });
    const before = p.textContent;
    await new Promise(r => setImmediate(r));
    const margin = card.style.marginBottom || "";
    ctx.api.usedByGone();
    console.log(JSON.stringify({ before, words: p.textContent, margin, after: card.style.marginBottom, asked }));
    return;
  }
  const need = ctx.api.setupNeeds();
  if (need) ctx.api.landOnSetupNeed(need);
  console.log(JSON.stringify({ need: need && { text: need.text, tabs: need.tabs }, tabs, landed }));
})();
