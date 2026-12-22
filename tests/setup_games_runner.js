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
const NAMES = ["foldable", "foldableIf", "moreInfo", "gameCard", "gameSwitch", "gameConnect", "gamesSection", "csCard", "leagueCard", "dotaCard",
  "rocketLeagueCard", "racingCard", "eliteCard", "warThunderCard", "genreSection", "unfoldTo", "gameFocus"];
/** A one-line arrow from the source, by its name. */
const line = name => src.split("\n").find(l => l.startsWith("const " + name + " = "));
vm.runInContext(["gameFileGone", "gameProblem", "gameInUse"].map(line).join("\n") + "\n" + NAMES.map(n => cut("function " + n + "(")).join("\n")
  + "\nthis.games = gamesSection; this.genre = genreSection; this.unfoldTo = unfoldTo; this.gameFocus = gameFocus;", ctx);

const done = out => console.log(JSON.stringify(out));
const gameCards = sec => all(sec, n => cls(n).includes("game-card"));
/** The games "in the open" (a child of the section) and the ones under "N more games". */
function shape(sec) {
  const top = sec.kids.filter(k => cls(k).includes("game-card")).map(c => c.attrs["data-find"]);
  const box = sec.kids.find(k => cls(k).includes("games-more"));
  const fold = box && box.kids[0];
  return { top, rest: fold ? gameCards(fold).map(c => c.attrs["data-find"]) : [],
    more: fold ? fold.kids.find(k => k.tag === "summary").kids[0] : "", moreOpen: !!fold && fold.attrs.open === "" };
}

if (input.case === "games") {
  const sec = ctx.games();
  const cards = gameCards(sec).map(c => {
    const fold = c.kids.find(k => k.tag === "details");
    const summary = fold.kids.find(k => k.tag === "summary");
    const body = fold.kids.find(k => cls(k).includes("fold-body"));
    const control = c.kids.find(k => cls(k).includes("game-control"));
    const notes = c.kids.filter(k => cls(k).includes("game-note")).map(n => n.textContent);
    return {
      find: c.attrs["data-find"], oneLine: !!(fold && summary && control), open: fold.attrs.open === "",
      name: all(summary, n => n.tag === "strong").map(n => n.textContent)[0],
      state: all(summary, n => cls(n).includes("muted")).map(n => n.textContent)[0],
      dot: (all(summary, n => cls(n).includes("dev-dot"))[0] || { attrs: {} }).attrs.class,
      controlsInSummary: all(summary, n => ["input", "button", "select", "a"].includes(n.tag)).length,
      line: all(body, n => cls(n).includes("game-line")).map(n => n.textContent),
      controls: control.kids.map(k => k.tag + ":" + (k.attrs.type || "")),
      foldsInBody: all(body, n => n.tag === "details").map(d => d.attrs["data-fold"]),
      bodyWords: words(allText(body)), notes, visibleWords: words(visibleText(c)),
    };
  });
  done({ cards, ...shape(sec), visibleWords: words(visibleText(sec)), heading: all(sec, n => n.tag === "h3").map(n => n.textContent),
    sectionHints: sec.kids.filter(k => k && k.tag === "p").length,
    marks: all(sec, n => n.attrs["data-find"]).map(n => n.attrs["data-find"]),
    inFold: all(sec, n => n.tag === "details").map(d => all(d, n => n.attrs["data-find"]).map(n => n.attrs["data-find"])).flat(),
    fields: all(sec, n => n.tag === "input" && n.attrs.type !== "checkbox").map(n => n.attrs["aria-label"]),
    fieldsInFold: all(sec, n => n.tag === "details").map(d => all(d, n => n.tag === "input" && n.attrs.type !== "checkbox").map(n => n.attrs["aria-label"])).flat() });
} else if (input.case === "order") {
  // Draw the tab again and again as the person goes on: each step may change the games, the page or the tab.
  const seen = input.steps.map(step => {
    Object.assign(S, step.at || {});
    if (step.games) S.data.games = step.games;
    return shape(ctx.games());
  });
  done({ seen });
} else if (input.case === "jump") {
  // A jump to a game (Ctrl+K, a link) opens the game's own row and names what takes the keyboard.
  const card = gameCards(ctx.games()).find(c => c.attrs["data-find"] === input.find);
  const fold = card.kids.find(k => k.tag === "details"), control = card.kids.find(k => cls(k).includes("game-control")).kids[0];
  const summary = fold.kids.find(k => k.tag === "summary");
  const el = { classList: { contains: c => cls(card).includes(c) }, matches: s => s === ".game-card", closest: () => null, parentElement: null,
    querySelector: s => s === ":scope > details" ? fold : s === ":scope > details > summary" ? summary
      : s === ":scope > .game-control > :not(:disabled)" && !control.attrs.disabled ? control : null };
  ctx.$ = () => null; ctx.SETUP_TABS = [];
  ctx.unfoldTo(el);
  const focus = ctx.gameFocus(el);
  done({ opened: fold.open === true, focus: focus === control ? "control" : focus === summary ? "summary" : "" });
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
  const control = card.kids.find(k => cls(k).includes("game-control")).kids[0];
  const run = control.tag === "button" ? control.on.click() : control.on.change({ target: { checked: input.checked } });
  Promise.resolve(run).then(() => done({ calls, toasts, label: control.attrs["aria-label"] || control.textContent, disabled: !!control.attrs.disabled }));
}
