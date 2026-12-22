"use strict";
/* Runs the Schedule section of glowstage/ui/setup.js (cut out of the real file) with a very small stand-in for the page,
   for tests/test_schedule_rows.py: reads one JSON case from stdin, prints one JSON answer. Nothing here reads the clock
   except the section itself, and the cases only use dates that are the same on any day ("tomorrow", far ahead). */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const src = fs.readFileSync(path.join(UI, "setup.js"), "utf8").replace(/\r\n/g, "\n");

function cut(start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}

const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, value: "", checked: false, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") { n.textContent = v; n.attrs.text = v; }
    else if (k === "checked") n.checked = true;
    else n.attrs[k] = v;
  }
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const words = n => !n || typeof n !== "object" ? String(n || "") : [n.textContent, ...(n.kids || []).map(words)].filter(Boolean).join(" ");
const cls = n => (n.attrs.class || "").split(" ");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: input.data || {}, ...(input.state || {}) };
const log = { calls: [] };
const ctx = {
  S, h, JSON, Object, Math, Date, Set, String, Number, isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")),
  icon: () => h("svg"), mark: (el, key) => { el.attrs["data-find"] = key; return el; }, toast: () => {}, refresh: async () => {},
  callRaw: async (...a) => { log.calls.push(a); return { ok: true }; }, call: async () => undefined,
  actionMenu: null, closeActionMenu: () => {}, openActionMenu: (anchor, items) => { log.menu = items; },     // (the quick-pick menu: the "add" case picks Something else)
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
  "this.scheduleSection = scheduleSection; this.nightPart = nightPart; this.quietPart = quietPart; this.okToWakePart = okToWakePart;",
  "this.breakRemindersPart = breakRemindersPart; this.awayPart = awayPart; this.newYearPart = newYearPart;",
].join("\n"), ctx);

/** One time as the page draws it: its line, its tags, where its switch and remove button are, whether its editor is open. */
function rowsOf(tree) {
  return all(tree, n => cls(n).includes("sched-row")).map(row => {
    const det = all(row, n => n.tag === "details")[0];
    const sum = all(det, n => n.tag === "summary")[0];
    return {
      time: row.attrs["aria-label"].replace(/^[^,]*, /, ""),
      clock: words(all(sum, n => cls(n).includes("sched-clock"))[0]),
      line: words(all(sum, n => cls(n).includes("sched-sum-text"))[0]),
      tags: all(sum, n => cls(n).includes("sched-tag")).map(words),
      warns: all(sum, n => cls(n).includes("is-warn")).map(words),
      fold: det.attrs["data-fold"],
      open: det.attrs.open === "",
      switchInSummary: all(sum, n => n.tag === "input").length,
      buttonInSummary: all(sum, n => n.tag === "button").length,
      switchInRow: all(row, n => n.tag === "input" && cls(n).includes("switch")).length,
      removeInRow: all(row, n => n.tag === "button" && (n.attrs["aria-label"] || "").startsWith("Remove")).length,
      switchOutside: all(row, n => cls(n).includes("sched-ctl")).length === 1,
      editorSelects: all(det, n => n.tag === "select").length,
    };
  });
}

if (input.case === "rows") {
  const tree = ctx.scheduleSection();
  const sec = all(tree, n => n.tag === "p" && cls(n).includes("hint")).map(words);
  console.log(JSON.stringify({ rows: rowsOf(tree), intro: sec[0], infoFolds: all(tree, n => n.tag === "details").map(d => d.attrs["data-fold"]) }));
} else if (input.case === "selects") {
  // The choices of the "What happens" and the wake-up "Then" selects of every time, as the page draws them (options and groups, in order).
  const shape = sel => (sel.kids || []).map(k => k.tag === "optgroup"
    ? { group: k.attrs.label, options: k.kids.map(o => [o.attrs.value, o.textContent, o.attrs.selected === true]) }
    : [k.attrs.value, k.textContent, k.attrs.selected === true]);
  const tree = ctx.scheduleSection();
  console.log(JSON.stringify(all(tree, n => n.tag === "select" && ["sched-action", "sched-then"].some(c => cls(n).includes(c)))
    .map(n => ({ cls: n.attrs.class, items: shape(n) }))));
} else if (input.case === "redraws") {
  // Each step is a list of times as the server keeps them; "added" says the Add button was pressed before it; "open" toggles a fold.
  // (the page shows the times by time of day, tests/test_schedule_order.py; these cases are about which entry is which, so the
  // rows are answered and picked in the order of the list)
  const steps = [];
  const listed = st => { const got = rowsOf(ctx.scheduleSection()); return st.schedules.map(s => got.find(r => r.time === s.time)); };
  for (const st of input.steps) {
    if (st.added) S.schedAdded = true;
    S.data.schedules = st.schedules;
    let rows = listed(st);
    for (const k of st.open || []) S.unfolded.add(rows[k].fold);        // (the reader opening that time)
    rows = listed(st);
    steps.push(rows.map(r => ({ fold: r.fold, open: r.open, line: r.line })));
  }
  console.log(JSON.stringify({ steps, unfolded: [...S.unfolded].filter(k => k.startsWith("sched-")) }));
} else if (input.case === "add") {
  const tree = ctx.scheduleSection();
  const btn = all(tree, n => n.tag === "button" && /^Add (a|another) time$/.test(n.textContent))[0];
  btn.on.click({ currentTarget: btn });
  log.menu[log.menu.length - 1].run();        // ("Something else": the empty time the button added before the quick picks)
  await_();
} else if (input.case === "part") {
  const tree = ctx[input.part]();
  const head = all(tree, n => cls(n).includes("part-head"))[0];
  const ctl = all(tree, n => cls(n).includes("part-ctl"))[0];      // (the switch: beside the line, not inside it)
  console.log(JSON.stringify({
    title: words(all(head, n => n.tag === "h4")[0]),
    state: words(all(head, n => cls(n).includes("part-state"))[0]),
    switches: all(ctl, n => n.tag === "input").map(n => ({ label: n.attrs["aria-label"], on: n.checked })),
    controls: all(tree, n => ["input", "select", "button"].includes(n.tag)).length - all(ctl, n => n.tag === "input").length,
    inLine: all(head, n => ["input", "select", "button"].includes(n.tag)).length,
    folds: all(tree, n => n.tag === "details").map(d => d.attrs["data-fold"]),
    find: all(tree, n => n.attrs["data-find"]).map(n => n.attrs["data-find"]),
  }));
}

function await_() {
  console.log(JSON.stringify({ added: S.schedAdded === true, calls: log.calls.map(c => [c[0], c[1].map(e => e.time + ":" + e.action)]) }));
}
