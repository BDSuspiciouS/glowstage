"use strict";
/* Runs the More button code of the Presets page (cut out of app.js) against a very small stand-in for the page, for
   tests/test_presets_more.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const a = app.indexOf("const PRESET_WAYS = [");
const b = app.indexOf("/** \"Show me\" on the what's-new card");
if (a < 0 || b < 0) throw new Error("the More code was not found");
const code = app.slice(a, b);

const input = JSON.parse(fs.readFileSync(0, "utf8"));

const clicks = [];
const make = id => ({ id, hidden: false, click() { clicks.push(id); } });
const els = {};
for (const id of ["take-turns", "from-picture", "hue-scenes", "from-code", "presets-more"]) els[id] = make(id);
els["hue-scenes"].hidden = !input.hue;               // (the page hides it until there is a Hue bridge)

const opened = [];
const ctx = {
  $: sel => els[sel.slice(1)],
  actionMenu: input.open ? { anchor: els["presets-more"] } : null,
  closeActionMenu: back => opened.push(["close", back]),
  openActionMenu: (anchor, items, name) => opened.push(["open", anchor.id, name, items]),
};
vm.createContext(ctx);
vm.runInContext(code + "\nthis.presetMoreItems = presetMoreItems; this.togglePresetsMenu = togglePresetsMenu; this.PRESET_WAYS = PRESET_WAYS;", ctx);

const out = {};
out.items = ctx.presetMoreItems().map(i => ({ text: i.text, icon: i.icon, label: i.label, hint: i.hint }));
ctx.presetMoreItems().forEach(i => i.run());
out.clicks = clicks.slice();
ctx.togglePresetsMenu();
out.toggle = opened.map(o => o[0] === "open" ? ["open", o[1], o[2], o[3].length] : o);
console.log(JSON.stringify(out));
