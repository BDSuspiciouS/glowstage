"use strict";
/* Runs the "Glowstage started again" note of Home (cut out of app.js) against a small stand-in for the page, for
   tests/test_started_again.py: reads one JSON case ({info}) from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const a = app.indexOf("const STARTED_AGAIN = ");
const b = app.indexOf("function renderHomeNotes() {");
if (a < 0 || b < 0) throw new Error("the started-again code was not found");
const code = app.slice(a, b);

const input = JSON.parse(fs.readFileSync(0, "utf8"));

const calls = [];
const h = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat(Infinity).filter(k => k != null) });
const ctx = {
  S: { restartedClosed: false },
  h,
  icon: name => ({ icon: name }),
  clockTime: epoch => `clock:${epoch}`,
  openReport: () => calls.push("openReport"),
  call: name => calls.push(["call", name]),
  renderHomeNotes: () => calls.push("renderHomeNotes"),
};
vm.createContext(ctx);
vm.runInContext(code + "\nthis.startedAgainText = startedAgainText; this.startedAgainNote = startedAgainNote;", ctx);

const find = (node, pred, out = []) => {
  if (node && node.tag) { if (pred(node)) out.push(node); node.kids.forEach(k => find(k, pred, out)); }
  return out;
};
const textOf = node => (typeof node === "string" ? node : node.props.text || node.kids.map(textOf).join(""));

const out = { text: ctx.startedAgainText(input.info) };
const note = ctx.startedAgainNote(input.info);
out.note = note === null ? null : true;
if (note) {
  out.role = note.props.role;
  out.heading = find(note, n => n.tag === "strong").map(textOf);
  const buttons = find(note, n => n.tag === "button");
  out.buttons = buttons.map(n => n.props.text);
  buttons[0].props.onclick();
  out.afterReport = calls.splice(0);
  buttons[1].props.onclick();
  out.afterDismiss = calls.splice(0);
  out.closed = ctx.S.restartedClosed;
}
console.log(JSON.stringify(out));
