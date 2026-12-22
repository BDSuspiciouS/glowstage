"use strict";
/* Runs Home's start screen (cut out of glowstage/ui/app.js) with a small stand-in for the page, for
   tests/test_start_screen.py: reads {data, steps} from stdin, prints what the screen says after each step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const from = app.indexOf("/* The start screen:"), to = app.indexOf('/** The line under "Your lights"');
if (from < 0 || to < 0) throw new Error("the start screen is not found");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const make = () => {
  const e = { hidden: false, textContent: "", attrs: {}, dataset: {}, kids: [], classes: new Set(), setAttribute(k, v) { this.attrs[k] = v; } };
  e.classList = { toggle: (c, on) => { on ? e.classes.add(c) : e.classes.delete(c); } };
  return e;
};
const els = {};
const $ = sel => els[sel] || (els[sel] = make());
const actions = make(), text = make();
$("#home-empty").querySelector = sel => sel === ".empty-text" ? text : actions;
const h = (tag, attrs = {}, ...kids) => ({ tag, attrs, kids });
const words = n => !n ? "" : [n.attrs.text, ...n.kids.map(words)].filter(Boolean).join(" ");
const all = (n, tag) => [...(n.tag === tag ? [n] : []), ...n.kids.flatMap(k => all(k, tag))];

const calls = [], paired = [];
let timer = null, ok = true;
const S = { data: input.data };
const ctx = { S, $, h, JSON, Object, setText: (e, t) => { e.textContent = t; }, fill: (e, kids) => { e.kids = kids; },
  callDone: async (...a) => { calls.push(a); return ok; }, openPairDialog: hub => paired.push(hub.id),
  setTimeout: (fn, ms) => { timer = { fn, ms }; return 1; }, clearTimeout: () => { timer = null; } };
vm.createContext(ctx);
vm.runInContext(app.slice(from, to) + "\nthis.api = { renderStart, findLights, startPcLine };", ctx);

(async () => {
  const out = [];
  for (const step of input.steps) {
    if (step === "draw") ctx.api.renderStart();
    else if (step === "find") await ctx.api.findLights();
    else if (step === "refuse") ok = false;
    else if (step === "wait") { const t = timer; timer = null; if (t) t.fn(); }
    else if (step === "pair") all($("#start-pair").kids[0], "button")[0].attrs.onclick();
    else if (step.data) Object.assign(S.data, step.data);
    out.push({
      start: !$("#home-start").hidden, oldButtons: !actions.hidden, button: $("#start-find").textContent,
      busy: $("#start-find").attrs["aria-disabled"], status: $("#start-find-status").textContent,
      dot: $("#start-find-status").classes.has("scanning"), pc: $("#start-pc-line").textContent,
      pairs: ($("#start-pair").kids || []).map(words), waits: timer && timer.ms, calls: calls.map(c => c[0]), paired,
    });
  }
  console.log(JSON.stringify(out));
})();
