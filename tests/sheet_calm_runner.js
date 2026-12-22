"use strict";
/* Runs the parts of the panel and of the Balance window that decide what is on screen (the pulse switch, the light show's
   short line, the Balance window), cut out of glowstage/ui/app.js and setup.js with the page's own h() and fill, for
   tests/test_sheet_calm.py: reads one JSON job from stdin and prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = name => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", name), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
const cut = (src, a, b) => {
  const i = src.indexOf(a), j = src.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return src.slice(i, j);
};
const fn = (src, start) => cut(src, start, "\n}\n") + "\n}\n";
const line = start => cut(app, start, "\n") + "\n";
const BASE = fn(app, "function h(tag") + line("function setText(") + line("const fill =");

class Node {
  constructor(tag) {
    this.tag = tag; this.kids = []; this.attrs = {}; this.dataset = {}; this.className = ""; this.style = {}; this.on = {};
    this.hidden = false; this.value = "";
    this.classList = { contains: c => this.className.split(" ").includes(c) };
  }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); if (kid instanceof Node) kid.parent = this; }
  prepend(kid) { this.kids.unshift(kid); kid.parent = this; }
  replaceChildren(...kids) { this.kids = []; kids.forEach(k => this.append(k)); }
  remove() { this.parent.kids = this.parent.kids.filter(k => k !== this); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(k, f) { this.on[k] = f; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  focus() {}
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
  querySelector(sel) { return this.all(n => n.classList.contains(sel.slice(1)))[0] || null; }
}
const document = { createElement: tag => new Node(tag), activeElement: null };
const job = JSON.parse(fs.readFileSync(0, "utf8"));
const done = out => process.stdout.write(JSON.stringify(out));

if (job.case === "pulse") {
  const boxes = ["tab-color", "tab-effects"].map(id => {
    const box = new Node("div");
    box.parts = {};
    for (const p of [".pulse-on", ".pulse-strength", ".pulse-range", ".pulse-val", ".pulse-for", ".pulse-note", ".pulse-about", ".pulse-more"]) box.parts[p] = new Node("p");
    box.closest = () => ({ id });
    return box;
  });
  const notes = {};
  const ctx = { document, Node, S: { data: { effects: job.effects, devices: job.devices, locked: job.locked || [] }, selected: job.selected || null },
    $: (sel, box) => box.parts[sel], rangeText() {}, setNoteMore: (host, key, more) => { notes[key] = more; } };
  ctx.byId = id => job.devices.find(d => d.id === id);
  ctx.isLocked = id => (job.locked || []).includes(id);
  ctx.targetIds = () => ctx.S.selected || job.devices.map(d => d.id);
  ctx.currentFxState = () => ctx.byId(ctx.targetIds()[0]).state;
  document.querySelectorAll = () => boxes;
  vm.createContext(ctx);
  vm.runInContext(BASE + cut(app, "function movesAlready(", "function renderColor()") + "\nthis.run = renderPulse;", ctx);
  ctx.run();
  const tab = b => ({ hidden: b.hidden, checked: b.parts[".pulse-on"].checked, for: b.parts[".pulse-for"].hidden ? "" : b.parts[".pulse-for"].textContent,
    note: b.parts[".pulse-note"].hidden ? "" : b.parts[".pulse-note"].textContent, strength: !b.parts[".pulse-strength"].hidden });
  done({ color: tab(boxes[0]), effects: tab(boxes[1]), more: notes });
} else if (job.case === "live") {
  const fxNow = new Node("p"), host = new Node("div");
  const ctx = { document, Node, S: { data: {} }, $: () => fxNow, icon: () => new Node("svg") };
  vm.createContext(ctx);
  vm.runInContext(BASE + cut(app, "/** The \"Now\" line at the top", "function renderColorNow()") + cut(app, "const SHOW_SECTIONS", "/* ---- light show page ---- */")
    .replace(/\/\*\* \[what the show hears now[\s\S]*/, "") + "\nthis.api = { renderNow, showLive, setHeard, h };", ctx);
  const lines = job.shows.map(show => {
    const live = ctx.api.showLive(show);
    ctx.api.renderNow({ kind: "look", name: "Light show", icon: "music" }, live);
    return { live, drawn: fxNow.textContent };
  });
  // (the full words go at the top of "How it works", are only written again, and leave with the light show)
  host.append(ctx.api.h("details", { class: "fold" }, ctx.api.h("div", { class: "fold-body" }, ctx.api.h("p", { text: "How." }))));
  const body = host.querySelector(".fold-body"), seen = [];
  let first = null;
  for (const text of job.heard) {
    ctx.api.setHeard(host, text);
    const p = host.querySelector(".fx-heard");
    first = first || p;
    seen.push({ words: body.textContent, same: !p || p === first });
  }
  done({ lines, heard: seen });
} else if (job.case === "balance") {
  let modal = null;
  const ctx = { document, Node, S: { data: {} }, Number, String, Object, throttle: f => f, toast() {}, setInterval: () => 1, clearInterval() {},
    openModal: m => { modal = m; }, refresh: async () => {}, callRaw: async () => ({ ok: true }) };
  vm.createContext(ctx);
  vm.runInContext(BASE + fn(setup, "function orderFromSightings(") + fn(setup, "function openBalanceDialog(") + "\nthis.f = openBalanceDialog;", ctx);
  ctx.f(job.device);
  const body = modal.body, find = test => body.all(test);
  const sliders = find(n => n.tag === "input" && n.attrs.type === "range");
  const resets = find(n => n.classList.contains("balance-reset"));
  const state = () => ({ open: "open" in find(n => n.tag === "details")[0].attrs, summary: find(n => n.tag === "summary")[0].textContent,
    idle: resets.map(r => r.classList.contains("is-idle")), text: body.textContent,
    labels: find(n => n.attrs["aria-label"]).map(n => n.attrs["aria-label"]) });
  (async () => {
    const steps = [state()];
    sliders[0].value = "20"; sliders[0].on.input(); sliders[1].value = "70"; sliders[1].on.input();
    steps.push(state());
    for (const r of resets) r.on.click();
    steps.push(state());
    const order = find(n => n.tag === "select");
    order[0].value = "G"; order[1].value = "R"; await order[1].on.change();
    steps.push(state());
    done({ steps, title: modal.title });
  })();
}
