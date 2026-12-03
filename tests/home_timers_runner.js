"use strict";
/* Runs the Timers button code of the window (cut out of app.js) against a very small stand-in for the page, for
   tests/test_home_timers.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const a = app.indexOf("const TIMERS = [");
const b = app.indexOf("/** \"Show me\" on the what's-new card");
if (a < 0 || b < 0) throw new Error("the Timers code was not found");
const code = app.slice(a, b);

const input = JSON.parse(fs.readFileSync(0, "utf8"));

// A fake element: a class list, attributes, text, a hidden flag, a click that counts.
const clicks = [];
const make = (id, title) => {
  const el = { id, title: title || "", hidden: false, textContent: "", attrs: {}, classes: new Set(),
    setAttribute(k, v) { this.attrs[k] = v; }, classList: { toggle: (c, on) => (on ? el.classes.add(c) : el.classes.delete(c)) },
    click() { clicks.push(id); } };
  return el;
};
const els = {};
for (const [id, title] of Object.entries(input.titles)) els[id] = make(id, title);
els.timers = make("timers");
els["timers-state"] = make("timers-state");

const opened = [];
const ctx = {
  S: { data: input.data },
  $: sel => els[sel.slice(1)],
  actionMenu: input.open ? { anchor: els.timers } : null,
  closeActionMenu: back => opened.push(["close", back]),
  openActionMenu: (anchor, items, name) => opened.push(["open", anchor.id, name, items]),
};
vm.createContext(ctx);
vm.runInContext(code + "\nthis.timersRunning = timersRunning; this.renderTimersButton = renderTimersButton; this.timerItems = timerItems; this.toggleTimersMenu = toggleTimersMenu; this.TIMERS = TIMERS;", ctx);

const out = {};
out.running = ctx.timersRunning(ctx.S.data).map(t => t.id);
ctx.renderTimersButton();
out.button = { text: els["timers-state"].textContent, hidden: els["timers-state"].hidden, running: els.timers.classes.has("is-running"),
  aria: els.timers.attrs["aria-label"] };
out.items = ctx.timerItems().map(i => ({ text: i.text, icon: i.icon, label: i.label, hint: i.hint }));
ctx.timerItems().forEach(i => i.run());
out.clicks = clicks.slice();
ctx.toggleTimersMenu();
out.toggle = opened.map(o => o[0] === "open" ? ["open", o[1], o[2], o[3].length] : o);
console.log(JSON.stringify(out));
