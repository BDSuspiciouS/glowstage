"use strict";
/* Runs "Music styles" of the Light show page (renderGenre and what it calls, cut out of the real glowstage/ui/app.js and
   setup.js) with a very small stand-in for the page, for tests/test_show_genre.py: reads one JSON case, prints one answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ui = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = ui("app.js"), setup = ui("setup.js");

/** The source from `start` up to and including the first line that equals "}". */
function cut(src, start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 2);
}

const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") n.textContent = String(v);
    else n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); n.kids.forEach(walk); };
  walk(root);
  return out;
};
const text = n => typeof n === "string" ? n : [n.textContent, ...n.kids.map(text)].filter(Boolean).join(" ");
/** What you see without opening anything more inside the row. */
const seen = n => typeof n === "string" ? n : n.tag === "details" ? n.kids.filter(k => k.tag === "summary").map(seen).join(" ")
  : [n.textContent, ...n.kids.map(seen)].filter(Boolean).join(" ");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], toasts = [];
let fills = 0;
const document = { activeElement: null };
const node = id => ({ id, hidden: true, textContent: "", kids: [], attrs: {}, tag: "div",
  contains(n) { return !!n && all(this, x => x === n).length > 0; },
  focus() { document.activeElement = this; } });
const page = { "#show-genre-row": node("show-genre-row"), "#show-genre-val": node("show-genre-val"),
  "#show-genre": node("show-genre"), "#show-genre-line": node("show-genre-line") };
const S = {};
const ctx = { S, h, document, JSON, Set, Math, String, $: sel => page[sel],
  fill: (n, ...kids) => { fills++; n.kids = kids.flat(Infinity).filter(k => k != null && k !== false); },
  call: async (...a) => { calls.push(a); return {}; }, callDone: async (...a) => { calls.push(a); return true; },
  refresh: () => {}, toast: t => toasts.push(t) };
vm.createContext(ctx);
vm.runInContext([cut(setup, "function foldable("), cut(setup, "function moreInfo("), ...["genreValue", "genreBody", "renderGenre", "genreArrived"]
  .map(n => cut(app, "function " + n + "("))].join("\n") + "\nthis.draw = renderGenre; this.arrived = genreArrived;", ctx);

const shots = [];
(async () => {
  for (const step of input.steps) {
    if (step.focus) document.activeElement = all(page["#show-genre"], n => n.tag === "button" && n.textContent === step.focus)[0];
    if (step.click) await all(page["#show-genre"], n => n.tag === "button" && n.textContent === step.click)[0].on.click();
    if ("genre" in step) { ctx.arrived(step.genre); ctx.draw(step.genre); }
    const box = page["#show-genre"], folds = all(box, n => n.tag === "details");
    shots.push({ hidden: page["#show-genre-row"].hidden, value: page["#show-genre-val"].textContent, seen: seen(box), text: text(box),
      buttons: all(box, n => n.tag === "button" && !folds.some(f => all(f, x => x === n).length)).map(n => n.textContent),
      folded: folds.map(f => all(f, n => n.tag === "button").map(n => n.textContent)).flat(),
      bar: all(box, n => n.attrs.class === "progress").map(n => n.kids[0].attrs.style)[0] || "",
      fills, focus: (document.activeElement || {}).id || "" });
  }
  console.log(JSON.stringify({ shots, calls, toasts }));
})();
