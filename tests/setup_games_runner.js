"use strict";
/* Draws Setup's Games and Genre AI sections (cut out of the real glowstage/ui/setup.js) with a very small stand-in for the page,
   for tests/test_setup_games.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "setup.js"), "utf8").replace(/\r\n/g, "\n");

/** The source from `start` up to and including the first line that equals "}" (a closing brace at the line start). */
function cut(start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n}\n", a);
  return src.slice(a, b + 2);
}

/** h() without a page: a node is {tag, attrs, kids, on}. */
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, value: "", checked: false, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") { n.textContent = v; n.attrs.text = v; }
    else if (k === "value") { n.value = String(v); n.attrs.value = v; }
    else if (k === "checked") n.checked = true;
    else n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const cls = n => String(n.attrs.class || "").split(/\s+/);
const words = s => (String(s).match(/\S+/g) || []).length;

/** The words you see without opening anything: text outside every <details> body (a summary counts), outside <select> options. */
function visibleText(n) {
  if (typeof n === "string") return n;
  if (!n || typeof n !== "object" || n.tag === "option") return "";
  if (n.tag === "details") return n.kids.filter(k => k.tag === "summary").map(visibleText).join(" ");
  return (n.textContent || "") + " " + n.kids.map(visibleText).join(" ");
}
function allText(n) {
  if (typeof n === "string") return n;
  if (!n || typeof n !== "object" || n.tag === "option") return "";
  return (n.textContent || "") + " " + n.kids.map(allText).join(" ");
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const calls = [], toasts = [];
const S = { data: { settings: {}, genreAi: input.genre, games: input.games }, settingsSig: "x", unfolded: new Set() };
const ctx = { S, h, JSON, Object, Set,
  call: async (...a) => { calls.push(["call", ...a]); return {}; },
  callDone: async (...a) => { calls.push(["callDone", ...a]); return true; },
  callRaw: async (...a) => { calls.push(["callRaw", ...a]); return { ok: true }; },
  refresh: () => {}, toast: t => toasts.push(t) };
vm.createContext(ctx);
const NAMES = ["foldable", "moreInfo", "gameCard", "gameSwitch", "gameConnect", "gamesSection", "leagueCard", "dotaCard", "rocketLeagueCard",
  "racingCard", "eliteCard", "warThunderCard", "genreSection"];
vm.runInContext(NAMES.map(n => cut("function " + n + "(")).join("\n") + "\nthis.games = gamesSection; this.genre = genreSection;", ctx);

const done = out => console.log(JSON.stringify(out));

if (input.case === "games") {
  const sec = ctx.games();
  const cards = all(sec, n => cls(n).includes("game-card")).map(c => {
    const row = c.kids.find(k => cls(k).includes("game-row"));
    const main = row && row.kids.find(k => cls(k).includes("game-main"));
    const control = row && row.kids.find(k => cls(k).includes("game-control"));
    const status = main && main.kids.find(k => cls(k).includes("status-line"));
    const folds = all(c, n => n.tag === "details");
    const hints = all(c, n => n.tag === "p" && cls(n).includes("hint"));
    const open = hints.filter(p => !all(c, d => d.tag === "details" && all(d, x => x === p).length).length);
    return {
      find: c.attrs["data-find"], inRow: !!(row && main && control),
      name: status && all(status, n => n.tag === "strong").map(n => n.textContent)[0],
      state: status && all(status, n => cls(n).includes("muted")).map(n => n.textContent)[0],
      dot: !!(status && all(status, n => cls(n).includes("dev-dot")).length),
      lines: main ? all(main, n => n.tag === "p").map(n => n.textContent) : [],
      controls: control ? control.kids.filter(k => typeof k === "object").map(k => k.tag + ":" + (k.attrs.type || "")) : [],
      controlFolds: control ? all(control, n => n.tag === "details").length : 0,
      foldKeys: folds.map(d => d.attrs["data-fold"]),
      openHints: open.map(p => p.textContent),
      visibleWords: words(visibleText(c)), totalWords: words(allText(c)),
      foldWords: folds.reduce((t, d) => t + words(allText(d)) - words(visibleText(d)), 0),
    };
  });
  done({ cards, visibleWords: words(visibleText(sec)), heading: all(sec, n => n.tag === "h3").map(n => n.textContent),
    sectionHints: sec.kids.filter(k => k && k.tag === "p").length,
    marks: all(sec, n => n.attrs["data-find"]).map(n => n.attrs["data-find"]),
    inFold: all(sec, n => n.tag === "details").map(d => all(d, n => n.attrs["data-find"]).map(n => n.attrs["data-find"])).flat(),
    fields: all(sec, n => n.tag === "input" && n.attrs.type !== "checkbox").map(n => n.attrs["aria-label"]),
    fieldsInFold: all(sec, n => n.tag === "details").map(d => all(d, n => n.tag === "input" && n.attrs.type !== "checkbox").map(n => n.attrs["aria-label"])).flat() });
} else if (input.case === "genre") {
  const sec = ctx.genre();
  const folds = all(sec, n => n.tag === "details");
  done({ visibleWords: words(visibleText(sec)), foldKeys: folds.map(d => d.attrs["data-fold"]),
    buttons: all(sec, n => n.tag === "button").map(n => n.textContent),
    buttonsInFold: folds.map(d => all(d, n => n.tag === "button").map(n => n.textContent)).flat(),
    hints: all(sec, n => n.tag === "p" && cls(n).includes("hint") && !folds.some(d => all(d, x => x === n).length)).map(n => n.textContent) });
} else if (input.case === "click") {
  // The controls do what they did: the button or switch of the game `find` is used, and the app is called as before.
  const sec = ctx.games();
  const card = all(sec, n => n.attrs["data-find"] === input.find && cls(n).includes("game-card"))[0];
  const control = all(card, n => cls(n).includes("game-control"))[0].kids[0];
  const run = control.tag === "button" ? control.on.click() : control.on.change({ target: { checked: input.checked } });
  Promise.resolve(run).then(() => done({ calls, toasts, label: control.attrs["aria-label"] || control.textContent, disabled: !!control.attrs.disabled }));
}
