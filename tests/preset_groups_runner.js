"use strict";
/* Runs the preset dropdown helpers of glowstage/ui/setup.js (presetGroups, optionNodes, flatChoices) with a very small stand-in
   for the page, for tests/test_preset_groups.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [] };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: { presets: input.presets } };
// (the same test as app.js has: a preset that moves to the music has a music_ effect)
const ctx = { S, h, isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")), JSON, Object, String };
vm.createContext(ctx);
vm.runInContext([
  cut("function presetGroups(", "}"), cut("function optionNodes(", "}"),
  src.split("\n").filter(l => /^const flatChoices = /.test(l)).join("\n"),
  "this.presetGroups = presetGroups; this.optionNodes = optionNodes; this.flatChoices = flatChoices;",
].join("\n"), ctx);

const shape = n => n.tag === "optgroup"
  ? { group: n.attrs.label, options: n.kids.map(shape) }
  : [n.attrs.value, n.attrs.text, n.attrs.selected === true];
const items = [["", "Nothing"], ["screen", "Follow the screen"], ...ctx.presetGroups(...(input.link ? [p => "preset/" + p.name, p => "Preset: " + p.name] : []))];
console.log(JSON.stringify({
  items,
  nodes: ctx.optionNodes(items, input.chosen).map(shape),
  flat: ctx.flatChoices(items),
}));
