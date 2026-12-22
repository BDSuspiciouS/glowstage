"use strict";
/* Draws Setup -> Automatic (glowstage/ui/setup.js) with the page's own h() (cut from app.js), the sample data of
   glowstage/ui/mock.js and a small stand-in for the page, for tests/test_setup_automatic.py. Reads one JSON case from stdin
   ({query, steps, jump}), prints one JSON answer: for each step the lines of the list, in order. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const search = input.query || "?mock";
globalThis.window = globalThis;
globalThis.location = { search, href: "http://localhost/" + search, origin: "http://localhost", pathname: "/" };
require(path.join(UI, "mock.js"));

const app = fs.readFileSync(path.join(UI, "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = start => {
  const a = app.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return app.slice(a, app.indexOf("\n}\n", a) + 3);
};

class Node {
  constructor(tag) {
    this.tag = tag; this.tagName = tag.toUpperCase(); this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {};
    this.parentElement = null;
    this.classList = { contains: c => this.className.split(" ").includes(c) };
  }
  append(kid) { if (kid instanceof Node) kid.parentElement = this; this.kids.push(kid instanceof Node ? kid : String(kid)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
  closest(sel) { for (let x = this; x; x = x.parentElement) if (x.tag === sel) return x; return null; }
  querySelector(sel) { return sel === ":scope > details" ? this.kids.find(k => k.tag === "details") || null : null; }
}

const body = new Node("div");
const S = { data: null, page: "setup", setupTab: "automatic", unfolded: new Set() };
const ctx = { S, document: { createElement: tag => new Node(tag), getElementById: () => null }, Node, call: async () => undefined,
  callRaw: async () => ({ ok: true }), callDone: async () => true, refresh() {}, toast() {}, icon: () => null, openModal() {}, closeModal() {},
  setTimeout() {}, pausedUntil: () => "tomorrow", pauseAutomatic() {}, resumeAutomatic() {},
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")), $: sel => sel === "#settings-body" ? body : null,
  byId: id => S.data.devices.find(d => d.id === id), localStorage: { getItem: () => null, setItem() {} },
  JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, Infinity, console };
vm.createContext(ctx);
vm.runInContext(cut("function h(tag") + "\nthis.h = h;\n" + fs.readFileSync(path.join(UI, "setup.js"), "utf8")
  + "\nthis.draw = automaticSection; this.open = unfoldTo;", ctx);

const words = s => (String(s).match(/\S+/g) || []).length;
const isNode = k => k instanceof Node;
const lineOf = (sec, key) => sec.all(n => n.attrs["data-find"] === key)[0];

function draw() {
  const sec = ctx.draw();
  body.kids = [];
  body.append(sec);
  return sec;
}

/** One line: where it stands, what it says and what its control is. */
function line(n, group) {
  const details = n.kids.find(k => k.tag === "details");
  const head = details ? details.kids.find(k => k.tag === "summary") : n.kids.find(k => k.classList.contains("auto-head"));
  const control = n.kids.find(k => k.classList.contains("game-control")).kids[0];
  const name = head.all(x => x.tag === "strong")[0].textContent;
  const state = head.all(x => x.classList.contains("muted"))[0];
  const chosen = control.tag === "select" ? control.all(x => x.tag === "option" && "selected" in x.attrs)[0] : null;
  return { key: n.attrs["data-find"], group, name, state: state ? state.textContent.replace(/^ · /, "") : "",
    open: details ? "open" in details.attrs : null, control: control.tag === "input" ? "switch" : control.tag,
    on: control.tag === "input" ? "checked" in control.attrs : chosen ? chosen.attrs.value : null,
    label: control.attrs["aria-label"] || "", problem: head.all(x => x.classList.contains("is-warn")).length > 0 };
}

/** The section read from the top. */
function read(sec) {
  const out = { lines: [], headings: [], words: 0, pause: false, paused: false };
  let group = "";
  for (const k of sec.kids) {
    if (!isNode(k)) continue;
    if (k.tag === "h4") { group = k.textContent; out.headings.push(group); }
    if (k.classList.contains("auto-list")) for (const n of k.kids) out.lines.push(line(n, group));
  }
  out.pause = sec.textContent.includes("Pause all of these for a while");
  out.paused = sec.all(n => n.tag === "button" && n.textContent === "Resume").length > 0;
  // (the words read without opening anything: the choices of a menu and the inside of a fold aren't)
  const seen = n => !isNode(n) ? words(n) : n.tag === "option" ? 0 : n.tag === "details"
    ? n.kids.filter(k => k.tag === "summary").reduce((t, k) => t + seen(k), 0) : n.kids.reduce((t, k) => t + seen(k), 0);
  out.words = seen(sec);
  out.keys = sec.all(n => "data-find" in n.attrs).map(n => n.attrs["data-find"]);
  out.text = sec.textContent;
  out.said = sec.all(() => true).flatMap(n => Object.values(n.attrs)).join("\n");
  out.folds = Object.fromEntries(sec.all(n => n.tag === "details").map(d => [d.attrs["data-fold"], { open: "open" in d.attrs,
    line: d.kids.find(k => k.tag === "summary").textContent, inside: d.kids.filter(k => k.tag !== "summary").map(k => k.textContent).join(" ") }]));
  return out;
}

(async () => {
  let data = await window.pywebview.api.get_state();
  data = data.result || data;
  S.data = data;
  let sec = null;
  const seen = (input.steps || [{}]).map(step => {
    Object.assign(S, step.at || {});
    if (step.use) {                                          // (the control of a line, used as a person would)
      const control = lineOf(sec, step.use.key).kids.find(k => k.classList.contains("game-control")).kids[0];
      control.on.change({ target: { checked: step.use.checked, value: step.use.value } });
    }
    if (step.close) {                                        // (a line you close yourself)
      const d = lineOf(sec, step.close).querySelector(":scope > details");
      d.on.toggle({ target: { open: false } });
    }
    Object.assign(data.settings, step.settings || {});
    for (const [k, v] of Object.entries(step.data || {})) data[k] = v && typeof v === "object" && !Array.isArray(v) && data[k] ? { ...data[k], ...v } : v;
    sec = draw();
    return read(sec);
  });
  const out = { seen };
  if (input.jump) {                                          // (a jump: what is folded around the line opens, and stays open)
    out.jumps = input.jump.map(key => {
      sec = draw();
      const row = lineOf(sec, key);
      if (!row) return { key, found: false };
      ctx.open(row);
      const own = row.classList.contains("game-card") ? row.querySelector(":scope > details") : null;
      const around = own ? [own] : [];
      for (let d = row.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) around.push(d);
      const open = around.every(d => d.open === true);
      for (const d of around) d.on.toggle({ target: d });
      const again = read(draw());
      return { key, found: true, open, stays: around.every(d => again.folds[d.attrs["data-fold"]].open),
        control: row.all(n => ["input", "select", "button"].includes(n.tag)).length > 0, heading: row.tag === "h4" };
    });
  }
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
