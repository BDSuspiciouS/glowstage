"use strict";
/* Runs the search box (Ctrl+K: cut out of glowstage/ui/app.js, with the real commands.js) against a very small stand-in
   for the page, for tests/test_search_first.py: reads {data, lights, page, steps} as JSON on stdin and prints what the
   box shows after each step. A step is {type}, {key}, {click: n} or {open: true}. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const app = fs.readFileSync(path.join(UI, "app.js"), "utf8").replace(/\r\n/g, "\n");
const Commands = require(path.join(UI, "commands.js"));
const cut = (from, to) => app.slice(app.indexOf(from), app.indexOf(to));
const BLOCK = cut("function quickOrder(", "/* The order is kept in S.quickOrder") + cut("const QS = {", "/* ===== end of quick search");

let doc;
class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tagName = tag.toUpperCase(); this.attrs = {}; this.listeners = {}; this.children = []; this.parentElement = null;
    this.hidden = false; this.value = ""; this.className = ""; this.textContent = ""; this.isConnected = true;
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") this.className = v; else if (k === "text") this.textContent = v; else if (k === "hidden") this.hidden = true; else this.attrs[k] = String(v);
    }
    if (this.attrs.id) this.id = this.attrs.id;
    for (const kid of kids.flat(Infinity)) if (kid) this.append(kid);
  }
  append(...kids) { for (const kid of kids) { kid.parentElement = this; this.children.push(kid); } }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelectorAll(sel) { return this.all().filter(n => n.className.split(" ").includes(sel.slice(1))); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (n.className.split(" ").includes(sel.slice(1))) return n; return null; }
  scrollIntoView() {}
  focus() { doc.activeElement = this; }
}

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const input = JSON.parse(raw);
  const data = input.data, lights = input.lights || [], calls = [];
  const opener = new Node("button");
  const body = new Node("body");
  doc = { body, activeElement: opener, addEventListener() {} };
  const record = (...a) => { calls.push(a); };
  const ctx = {
    Commands, document: doc, PAINT_ID: "paint",
    S: { data, page: input.page || "home", undoReady: false, sheetOpen: false, selected: null, quietUntil: 0 },
    h: (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids),
    fill: (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false)),
    visible: () => lights,
    byId: id => lights.find(l => l.id === id),
    unlocked: ids => ids,
    isLocked: () => false,
    runningShow: () => (input.showOn ? lights : []),
    undoHistory: () => data.history || { steps: [], redo: [] },
    myGroupIds: g => g.ids || [],
    applyPreset: p => record("applyPreset", p.name),
    openSleepTimer: () => record("openSleepTimer"),
    go: page => record("go", page),
    ...Object.fromEntries(("openCycle stopCycle openFocus stopFocus openCountdown doneCountdown stopCountdown sayBusy sayFree openBreathe stopBreathe "
      + "resumeAutomatic pauseAutomatic stopWallpaperFollow fromPicture openFromCode fromWallpaper undoNow redoNow openHistory switchMyGroup "
      + "openUseLook openChanges openAutomatic openReport openKeys selectStrip noLights toggleStrip send sendTargets showNew goToSection findSetting")
      .split(" ").map(name => [name, (...a) => record(name, ...a)])),
    callRaw: (...a) => { record(...a); return Promise.resolve({ ok: true }); },
    render() {}, refresh() {}, toast() {}, undoable() {},
  };
  vm.createContext(ctx);
  vm.runInContext(BLOCK + "\nthis.api = { openSearch, QS };", ctx);
  const { openSearch, QS } = ctx.api;
  const fire = (node, type, ev = {}) => {
    const e = { type, target: node, key: "", isComposing: false, preventDefault() {}, stopPropagation() {}, ...ev };
    for (const fn of node.listeners[type] || []) fn(e);
  };
  const row = li => ({
    id: li.id, selected: li.attrs["aria-selected"] === "true", role: li.attrs.role,
    name: (li.querySelectorAll(".qs-name")[0] || {}).textContent, kind: (li.querySelectorAll(".qs-kind")[0] || {}).textContent,
    why: (li.querySelectorAll(".qs-why")[0] || {}).textContent || "",
  });
  const state = () => {
    const groups = QS.list.all().filter(n => n.attrs.role === "group").map(g => {
      const head = g.all().find(n => n.id === g.attrs["aria-labelledby"]);
      return { title: head && head.textContent, headRole: head && (head.attrs.role || ""), rows: g.querySelectorAll(".qs-row").map(row) };
    });
    return { open: QS.open, value: QS.input.value, active: QS.input.attrs["aria-activedescendant"],
      rows: QS.list.querySelectorAll(".qs-row").map(row), groups, focusBack: doc.activeElement === opener, calls: calls.slice() };
  };
  openSearch();
  const out = [state()];
  const root = body.children[0];
  for (const step of input.steps || []) {
    if (step.open) { openSearch(); }
    else if (step.type != null) { QS.input.value = step.type; fire(QS.input, "input"); }
    else if (step.key) fire(root, "keydown", { key: step.key });
    else if (step.click != null) fire(QS.list, "click", { target: QS.list.querySelectorAll(".qs-row")[step.click] });
    out.push(state());
  }
  process.stdout.write(JSON.stringify(out));
});
