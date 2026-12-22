"use strict";
/* The dialogs where you tick lights or presets (lightPicker, openSavePreset, openUseLook, openShowLights and openCycle in
   glowstage/ui/app.js, openGroupDialog in setup.js), with the page's own h(), for tests/test_pick_lists.py: reads one JSON
   case from stdin ({dialog, steps}), runs the steps and prints what each "look" saw and what the app was asked. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = name => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", name), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
const cut = (src, start) => {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 3);
};
const line = start => {
  const a = app.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return app.slice(a, app.indexOf("\n", a) + 1);
};

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ""; this.style = {}; this.on = {};
    this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }      // (as in a browser: anything else becomes text)
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  get checked() { return "checked" in this.attrs; }
  set checked(v) { if (v) this.attrs.checked = ""; else delete this.attrs.checked; }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(v) { if (v) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get options() { return this.all(n => n.tag === "option"); }
  get selectedOptions() { return [this.options.find(o => o.attrs.value === this.value)].map(o => ({ text: o.textContent })); }
  get value() { if (this._value != null) return this._value;
    if (this.tag !== "select") return this.attrs.value || "";
    return (this.options.find(o => "selected" in o.attrs) || this.options[0]).attrs.value; }
  set value(v) { this._value = String(v); }
  contains(other) { return this.all(n => n === other).length > 0; }
  setAttributeNS() {}
  focus() {}
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const devices = input.devices || [];
const ok = { disabled: false, textContent: "" };
const said = [];                                // the messages: [words, its button]
const calls = [];
let shown = null;
const byId = id => devices.find(d => d.id === id);
const ctx = { document: { createElement: tag => new Node(tag) }, Node, Map, Set, Object, String, Infinity, JSON, setTimeout() {},
  S: { data: { devices, groups: input.groups || [], presets: input.presets || [], cycle: null, showExcluded: input.excluded || [],
    settings: { cycle_last: { names: input.last || [] } } } },
  visible: () => devices, byId, isLocked: id => (input.locked || []).includes(id), inShow: d => !(input.excluded || []).includes(d.id),
  myGroupIds: g => g.ids.filter(byId), fillFor: d => d.state.color, presetArt: () => "", runningShow: () => [], send() {},
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")), noLights() {}, toast: (t, bad, way) => said.push([t, way ? way.label : ""]), refresh() {}, go() {},
  undoable() {}, useLookWords: () => "", callRaw: async (...a) => { calls.push(a); return { ok: true, result: {} }; },
  $: () => ok, openModal: m => { shown = m; ok.disabled = false; ok.textContent = m.ok; } };
vm.createContext(ctx);
vm.runInContext([cut(app, "function h(tag"), line("function setText("), line("const nLights = "), cut(app, "function lightPicker("),
  line("const pcFirst = "), cut(app, "function presetGone("), cut(app, "function replaceGuard("), cut(app, "function openSavePreset("), cut(app, "function openUseLook("), cut(app, "function openShowLights("),
  line("const TURN_FIND_MIN"), cut(app, "function presetSections("), cut(app, "function presetNameMatches("), cut(app, "function openCycle("),
  cut(setup, "function openGroupDialog("),
  "this.h = h; this.dialogs = { save: openSavePreset, look: () => openUseLook(" + JSON.stringify(input.from || "") + "), show: openShowLights,"
  + " cycle: openCycle, group: () => openGroupDialog((S.data.groups || [])[" + (input.edit == null ? -1 : input.edit) + "] || null) };"].join("\n"), ctx);

ctx.dialogs[input.dialog]();
const root = ctx.h("div", {}, shown.body);
const all = test => root.all(test);
const cls = c => all(n => n.classList.contains(c));
const inputs = () => all(n => n.tag === "input" && n.type === "checkbox" && !n.classList.contains("switch"));
/* what you can see: nothing inside a hidden part */
const seen = node => node.hidden ? "" : node.kids.map(k => k instanceof Node ? seen(k) : k).join(" ");
const button = text => all(n => n.tag === "button" && n.textContent === text)[0];
const named = label => all(n => n.attrs["aria-label"] === label)[0];
const fire = (node, kind, more) => node.on[kind] && node.on[kind]({ key: "", preventDefault() {}, stopPropagation() {}, ...more });

const looks = [], answers = [];
(async () => {
  for (const [step, a, b] of input.steps || []) {
    if (step === "press") fire(button(a), "click");
    else if (step === "tick") { const box = named(a); box.checked = b; fire(box, "change"); }
    else if (step === "type") { const field = named(a); field.value = b; fire(field, "input"); }
    else if (step === "choose") { const list = named(a); list.value = b; fire(list, "change"); }
    else if (step === "ok") answers.push(await shown.onOk());
    else if (step === "look") {
      const toggle = button("Choose lights");
      looks.push({
        text: seen(root), okOff: !!ok.disabled, ok: ok.textContent,
        count: cls("pick-count").map(n => n.textContent)[0],
        quick: all(n => n.classList.contains("pick-quick")).flatMap(q => q.kids.map(k => k.textContent)),
        ticked: inputs().filter(n => n.checked).map(n => n.attrs["aria-label"]),
        shown: cls("turn-tile").filter(n => !n.hidden).map(n => n.textContent),
        headings: cls("pick-title").map(n => n.textContent),
        notes: cls("pick-note").map(n => n.textContent),
        switches: all(n => n.classList.contains("switch")).length,
        open: toggle ? toggle.attrs["aria-expanded"] : null,
      });
    }
  }
  console.log(JSON.stringify({ looks, answers, calls, said, text: root.textContent, title: shown.title }));
})();
