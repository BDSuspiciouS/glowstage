"use strict";
/* Runs paintLock() and paintSheetLock() (cut out of the real app.js) on stand-in buttons, for tests/test_tile_lock.py:
   reads one JSON case from stdin ({ locked: [ids], light: {id, name} }), prints what the two buttons end up as. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start) {
  const a = app.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = app.indexOf("\n}\n", a);
  return app.slice(a, b + 3);
}
const button = () => {
  const attrs = {}, classes = new Set(), use = { href: "", setAttribute(k, v) { this.href = v; } };
  return {
    hidden: false, title: "", attrs, classes, use,
    setAttribute(k, v) { attrs[k] = v; },
    classList: { toggle(c, on) { on ? classes.add(c) : classes.delete(c); } },
    querySelector: () => use,
  };
};
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const ctx = { isLocked: id => input.locked.includes(id) };
vm.createContext(ctx);
vm.runInContext(cut("function paintLock(") + cut("function paintSheetLock("), ctx);
const tile = button(), sheet = button();
ctx.paintLock(tile, input.light);
ctx.paintSheetLock(sheet, input.light);
const out = b => ({ hidden: b.hidden, label: b.attrs["aria-label"], pressed: b.attrs["aria-pressed"], title: b.title, on: b.classes.has("is-on"), icon: b.use.href });
console.log(JSON.stringify({ tile: out(tile), sheet: out(sheet) }));
