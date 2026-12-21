"use strict";
/* Runs the "Now" lines of the panel (nowShowing, renderNow, renderColorNow, cut out of glowstage/ui/app.js) against a very
   small stand-in for the page, for tests/test_look_now.py: reads {effects, native, cases} as JSON from stdin, where a case is
   {devices, selected}, and prints for each case what nowShowing says and the text of the two lines. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const CODE = cut("function nowShowing()", "function renderEffects()");

class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tag = tag; this.attrs = attrs; this.children = []; this.hidden = false; this.dataset = {}; this.textContent = attrs.text || "";
    kids.flat(Infinity).forEach(k => k != null && this.children.push(k));
  }
  text() { return this.children.map(c => typeof c === "string" ? c : c.tag === "svg" ? "" : c.text()).join("") || this.textContent; }
  iconName() { const s = this.children.find(c => typeof c === "object" && c.tag === "svg"); return s ? s.attrs["data-icon"] : ""; }
}
const fxNow = new Node("p"), colorNow = new Node("p");
const ctx = {
  S: { data: null, native: {}, selected: null },
  FOLLOW_ID: "follow",
  $: sel => ({ "#fx-now": fxNow, "#color-now": colorNow }[sel]),
  h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
  fill: (n, ...kids) => { n.children = kids.flat(Infinity).filter(k => k != null); },
  icon: name => new Node("svg", { "data-icon": name }),
  setText: (n, t) => { n.textContent = t; n.children = []; },
  byId: id => ctx.S.data.devices.find(d => d.id === id),
  visible: () => ctx.S.data.devices,
};
ctx.targetIds = () => (ctx.S.selected ? ctx.S.selected.filter(ctx.byId) : ctx.S.data.devices.map(d => d.id));
vm.createContext(ctx);
vm.runInContext(CODE + "\nthis.api = { nowShowing, renderNow, renderColorNow };", ctx);

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const job = JSON.parse(raw);
  const out = job.cases.map(c => {
    ctx.S.data = { effects: job.effects, devices: c.devices };
    ctx.S.native = job.native || {};
    ctx.S.selected = c.selected || null;
    const now = ctx.api.nowShowing();
    ctx.api.renderNow(now);
    ctx.api.renderColorNow();
    return { now, fx: fxNow.hidden ? null : fxNow.text(), fxIcon: fxNow.iconName(), color: colorNow.hidden ? null : colorNow.textContent };
  });
  process.stdout.write(JSON.stringify(out));
});
