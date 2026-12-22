"use strict";
/* Runs the "Add a time" button of Setup → Schedule (cut out of glowstage/ui/setup.js) with a very small stand-in for the page,
   for tests/test_schedule_picks.py: reads one JSON case from stdin, prints one JSON answer. Nothing here reads the clock. */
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
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") n.textContent = v;
    else n.attrs[k] = v;
  }
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const find = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: input.data || {} };
const log = { calls: [], menu: null, menuName: null };
const ctx = {
  S, h, JSON, Object, Math, Date, Set, String, Number, isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")),
  icon: () => h("svg"), mark: (el, key) => { el.attrs["data-find"] = key; return el; }, toast: () => {}, refresh: async () => {},
  callRaw: async (...a) => { log.calls.push(JSON.parse(JSON.stringify(a))); return { ok: true }; }, call: async () => undefined,
  actionMenu: null, closeActionMenu: () => {},
  openActionMenu: (anchor, items, name) => { log.menu = items; log.menuName = name; ctx.actionMenu = { anchor }; },
};
vm.createContext(ctx);
vm.runInContext([
  cut("function foldable(", "}"), cut("function moreInfo(", "}"),
  src.split("\n").filter(l => /^const DAY_(LETTERS|NAMES) = /.test(l)).join("\n"),
  cut("function presetGroups(", "}"), cut("function optionNodes(", "}"), src.split("\n").filter(l => /^const flatChoices = /.test(l)).join("\n"),
  cut("function scheduleKeys(", "}"), cut("function schedulePresetLike(", "}"), cut("function scheduleBlankAction(", "}"),
  cut("function schedulePicks(", "}"), cut("function scheduleOrder(", "}"), cut("function scheduleNextMarks(", "}"),
  cut("function scheduleNext(", "}"), cut("function scheduleSection(", "}"), cut("function foldableIf(", "}"),
  cut("function partHead(", "}"), cut("function partRow(", "}"), cut("function partSwitch(", "}"),
  ...["newYearPart", "awayPart", "nightPart", "quietPart", "okToWakePart", "breakRemindersPart"].map(f => cut("function " + f + "(", "}")),
  "this.scheduleSection = scheduleSection;",
].join("\n"), ctx);

const tree = ctx.scheduleSection();
const btn = find(tree, n => n.tag === "button" && /^Add (a|another) time$/.test(n.textContent))[0];
btn.on.click({ currentTarget: btn });
const menu = log.menu.map(i => ({ text: i.text, icon: i.icon, hint: i.hint || "", rule: !!i.rule }));
if (input.case === "menu") {
  console.log(JSON.stringify({ button: btn.textContent, menuName: log.menuName, menu, haspopup: btn.attrs["aria-haspopup"] }));
} else {
  log.menu[input.pick].run();
  const saved = log.calls.length ? log.calls[0][1] : null;
  console.log(JSON.stringify({ added: S.schedAdded === true, call: log.calls.length ? log.calls[0][0] : null, calls: log.calls.length, saved }));
}
