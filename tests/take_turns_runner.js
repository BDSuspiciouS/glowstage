"use strict";
/* Opens Presets → Take turns (openCycle in glowstage/ui/app.js) with the page's own h(), for tests/test_take_turns_dialog.py:
   reads one JSON case from stdin, prints what the dialog says as one JSON answer. The other runners bring an h() of their
   own; here the real one matters: what it is given has to become nodes, never "[object HTMLDivElement]". */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 3);
}
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {};
    this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }      // (as in a browser: anything else becomes text)
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  get checked() { return "checked" in this.attrs; }
  focus() {}
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const ok = {};
let shown = null;
const ctx = { document: { createElement: tag => new Node(tag) }, Node, Map, Set, Object, String, Infinity, setTimeout() {}, presetArt: () => "",
  S: { data: { presets: input.presets || [], cycle: null, settings: { cycle_last: { names: input.last || [] } } } },
  visible: () => [{}], noLights() {}, toast() {}, isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")),
  $: () => ok, openModal: m => { shown = m; } };
vm.createContext(ctx);
const line = start => src.slice(src.indexOf(start), src.indexOf("\n", src.indexOf(start)) + 1);
vm.runInContext(cut("function h(tag") + line("function setText(") + line("const TURN_FIND_MIN") + cut("function presetSections(") + cut("function openCycle(")
  + "\nthis.h = h; this.openCycle = openCycle;", ctx);

const out = { nested: ctx.h("div", {}, [[ctx.h("p", { text: "a" }), [ctx.h("p", { text: "b" })]], null, false, "c"]).textContent };
if (input.presets) {
  ctx.openCycle();
  const of = cls => shown.body.all(n => n.classList.contains(cls));
  out.text = shown.body.textContent;
  out.groups = of("pick-title").map(n => n.textContent);
  out.names = of("check-name").map(n => n.textContent);
  out.ticked = shown.body.all(n => n.tag === "input" && n.attrs["aria-label"] && n.checked).map(n => n.attrs["aria-label"]);
  out.canStart = !ok.disabled;
}
console.log(JSON.stringify(out));
