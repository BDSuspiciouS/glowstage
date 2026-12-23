"use strict";
/* The panel of a light that doesn't answer, the head of the panel for several lights and the tile's power button: the page's
   own code, cut out of glowstage/ui/app.js, for tests/test_sheet_offline.py. Reads one JSON job from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const line = start => cut(start, "\n") + "\n";

const job = JSON.parse(fs.readFileSync(0, "utf8"));
const document = { activeElement: null };
const log = [];
class Node {
  constructor(name) {
    this.name = name; this.kids = []; this.attrs = {}; this.dataset = {}; this.hidden = false; this.textContent = ""; this.title = "";
    this.classes = new Set(); this.style = { setProperty() {} }; this.parts = {};
    this.classList = { toggle: (c, on) => { on ? this.classes.add(c) : this.classes.delete(c); }, contains: c => this.classes.has(c) };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  contains(n) { return n === this || this.kids.includes(n); }
  focus() { document.activeElement = this; log.push("focus " + this.name); }
}
const nodes = {};
const $ = (sel, box) => {
  const where = box ? box.parts : nodes;
  return where[sel] || (where[sel] = new Node(sel));
};
$("#sheet-offline").kids = [$("#sheet-retry"), $("#sheet-fix")];

let devices = job.devices;
const ctx = {
  document, $, S: { selected: job.selected || null, tab: "color", data: { devices, drivers: job.drivers || [] } },
  byId: id => devices.find(d => d.id === id), driverOf: kind => (job.drivers || []).find(x => x.kind === kind),
  openPairDialog: d => log.push("pair " + d.id), closeSheet: () => log.push("close"), go: p => log.push("go " + p),
  showSetupTab: t => log.push("tab " + t), landOn() {}, renderTarget: () => ctx.draw(), refresh: () => ctx.draw(),
  call: async (name, ...args) => { log.push([name, ...args]); ctx.draw(); log.push($("#sheet-retry").textContent); },
};
vm.createContext(ctx);
vm.runInContext("let modalFrom = null;" + line("function setText(") + cut("const OFFLINE_TIPS", "function offlineLights()") +
  cut("/** Who of several lights", "function renderTarget()") +
  "this.draw = () => renderSheetOffline(sheetLight()); this.words = quietWords; this.retry = retrySheetLight; this.fix = fixSheetLight;" +
  "this.opener = n => { modalFrom = n; }; this.openerNow = () => modalFrom && modalFrom.name;", ctx);

const box = () => ({
  hidden: $("#sheet-offline").hidden, title: $("#sheet-offline-title").textContent, tip: $("#sheet-offline-tip").textContent,
  later: $("#sheet-offline-later").textContent, retry: !$("#sheet-retry").hidden && $("#sheet-retry").textContent,
  fix: $("#sheet-fix").textContent, fixLabel: $("#sheet-fix").attrs["aria-label"], primary: $("#sheet-fix").classes.has("btn-primary"),
});

(async () => {
  let out;
  if (job.case === "words") out = ctx.words(devices);
  else if (job.case === "box") { ctx.draw(); out = box(); }
  else if (job.case === "back") {          // the focus is in the box (or the pair window was opened from it) when the light answers
    ctx.draw();
    const held = $(job.focus || "#sheet-retry");
    if (job.modal) ctx.opener(held); else document.activeElement = held;
    for (const d of devices) Object.assign(d, job.then);
    ctx.draw();
    out = { hidden: $("#sheet-offline").hidden, focus: document.activeElement && document.activeElement.name, opener: ctx.openerNow() };
  } else if (job.case === "retry") {
    ctx.draw();
    await ctx.retry();
    out = { log, after: $("#sheet-retry").textContent, busy: $("#sheet-retry").attrs["aria-disabled"] };
  } else if (job.case === "fix") { ctx.fix(); out = log; }
  else if (job.case === "tile") {
    Object.assign(ctx, {
      glowColor: () => "#fff", typeIcon: () => "bulb", icon: () => null, fill() {}, stripMeta: () => ({ text: "" }), isLocked: () => false,
      paintLock() {}, setSlider: (s, v, f, off) => { s.off = off; }, fillFor: () => "",
    });
    vm.runInContext(cut("function updateTile(", "function renderTiles()") + "this.tile = updateTile;", ctx);
    const node = new Node("tile");
    ctx.tile(node, devices[0]);
    const power = node.parts[".tile-power"];
    out = { lit: power.classes.has("is-on"), label: power.attrs["aria-label"], sliderOff: node.parts[".slider"].off };
  }
  process.stdout.write(JSON.stringify(out));
})();
