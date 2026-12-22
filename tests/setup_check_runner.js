"use strict";
/* Draws the "Check my setup" list from the real glowstage/ui/setup.js with a very small stand-in for the page, for
   tests/test_setup_check_order.py: reads {rows, running} from stdin and prints the order of the rows, the fold and its words. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");
const noop = () => {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [] };
  for (const [k, v] of Object.entries(attrs || {})) if (v != null && v !== false) n.attrs[k] = v;
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { unfolded: new Set() };
const doc = { activeElement: null };
const ctx = { document: doc, S, h, JSON, Object, Set, Array, String, Math, console, toast: noop, callRaw: async () => ({ ok: true }) };
vm.createContext(ctx);
vm.runInContext(src + "\nthis.items = checkItems; this.focusOn = checkFocus;", ctx);
if (input.focus) {        // ({focus: {rows: [[key, "button" | "folded" | ""]], key}}: where the keyboard goes when the list is drawn again)
  const node = (name, can = true) => ({ name, focus() { if (can) doc.activeElement = this; } });
  const lis = input.focus.rows.map(([key, has]) => ({ getAttribute: () => key,
    querySelector: sel => sel === "button" && has ? node(key, has !== "folded") : null }));
  ctx.focusOn(Object.assign(node("the list"), { querySelectorAll: () => lis }), input.focus.key);
  console.log(JSON.stringify(doc.activeElement && doc.activeElement.name));
  process.exit(0);
}
const items = ctx.items(input.rows, !!input.running, noop);

const out = { top: [], fold: null, fine: [], foldOpen: null };
const titleOf = li => {
  const body = li.kids.find(k => k.attrs && k.attrs.class === "check-body");
  const t = body.kids[0];
  return t.kids[t.kids.length - 1];
};
for (const li of items) {
  if (li.attrs.class === "check-fold") {
    const d = li.kids[0];
    out.fold = d.kids[0].kids.join("");
    out.foldOpen = d.attrs.open !== undefined && d.attrs.open !== null;
    const ul = d.kids[1].kids[0];
    out.fine = ul.kids.map(titleOf);
  } else out.top.push(titleOf(li));
}
console.log(JSON.stringify(out));
