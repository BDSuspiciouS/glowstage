"use strict";
/* Runs moving a preset on the Presets page (presetSections, presetDrag and the preset's menu, cut out of
   glowstage/ui/app.js) with a small stand-in for the page, for tests/test_preset_groups.py: reads {presets, drag: [from, onto]}
   or {presets, menu: name} from stdin and prints the move_preset calls (and the menu's buttons) as JSON. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const line = start => app.split("\n").find(l => l.startsWith(start));

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], buttons = [];
const h = (tag, attrs = {}) => {
  const node = { attrs, value: attrs.value, addEventListener() {}, classList: { add() {} } };
  if (tag === "button") buttons.push(node);
  return node;
};
const ctx = {
  S: { data: { presets: input.presets, settings: {} } }, h, JSON, Object,
  callRaw: async (...args) => { calls.push(args); return { ok: true }; },
  openModal: () => {}, closeModal: () => {}, toast: () => {}, refresh: () => {}, presetKey: () => "", presetSets: () => "",
  setText: () => {}, $: () => ({}),
  document: { querySelectorAll: () => [] },
};
vm.createContext(ctx);
vm.runInContext([line("const isMusicPreset = "), cut("function presetSections(", "/** The cards the page shows now"),
  cut("function presetDrag(", "function presetCard("), cut("function openPresetMenu(", "/** Put text on the clipboard"),
  "this.api = { presetDrag, openPresetMenu };"].join("\n"), ctx);

const card = () => {
  const on = {};
  return { on, classList: { add() {}, remove() {}, toggle() {} }, addEventListener: (t, fn) => { on[t] = fn; }, contains: () => false };
};
const event = () => ({ preventDefault() {}, dataTransfer: { setData() {} } });

(async () => {
  if (input.drag) {
    const [from, onto] = input.drag.map(name => {
      const c = card();
      ctx.api.presetDrag(c, input.presets.find(p => p.name === name));
      return c;
    });
    from.on.dragstart(event());
    await onto.on.drop(event());
    process.stdout.write(JSON.stringify({ calls }));
    return;
  }
  ctx.api.openPresetMenu(input.presets.find(p => p.name === input.menu));
  const moves = buttons.filter(b => /^Move (earlier|later)$/.test(b.attrs["aria-label"]));
  const disabled = moves.map(b => !!b.disabled);
  if (input.press) await moves.find(b => b.attrs["aria-label"] === input.press).attrs.onclick();
  process.stdout.write(JSON.stringify({ calls, disabled }));
})();
