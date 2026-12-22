"use strict";
/* Runs pieces of the window code (cut out of the real files) with a very small stand-in for the page, for
   tests/test_empty_states.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");

/** The source from `start` up to and including the first line that equals `end` (a closing brace at the line start). */
function cut(src, start, end) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n" + end + "\n", a);
  if (b < 0) throw new Error("no end for: " + start);
  return src.slice(a, b + 1 + end.length);
}
/** One line (a one-line const) from `start`. */
function line(src, start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  const b = src.indexOf("\n", a);
  return src.slice(a, b < 0 ? src.length : b);
}

/** h() without a page: a node is {tag, attrs, kids, on}. */
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") { n.textContent = v; n.attrs.text = v; }
    else n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
/** All the text in a tree, in order. */
const words = n => !n || typeof n !== "object" ? String(n || "") : [n.textContent, ...(n.kids || []).map(words)].filter(Boolean).join(" ");
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const app = read("app.js"), setup = read("setup.js");
/** foldable() and moreInfo(): run them into a case's context when the section it draws folds things away. */
const FOLDS = cut(setup, "function foldable(", "}") + "\n" + cut(setup, "function moreInfo(", "}") + "\n" + cut(setup, "function foldableIf(", "}")
  + "\n" + cut(setup, "function connRow(", "}") + "\n" + cut(setup, "function installNeeded(", "}") + "\n" + cut(setup, "function installButton(", "}");
/** What Setup → Lights draws its rows and settings with. */
const LIGHT_ROWS = ["function lightAddress(", "function lightModel(", "function channelsOf(", "function rowFold(", "function appTucked("]
  .map(f => cut(setup, f, "}")).join("\n") + "\nconst lightsChanged = () => [];";
const done = out => console.log(JSON.stringify(out));
const dev = (id, o = {}) => ({ id, name: id, online: true, hidden: false, group: "room", state: { on: true, brightness: 100, mode: "color" }, ...o });

/** The pieces of app.js the cases need, in one context with a recording stand-in for the page. */
function appContext(data) {
  const log = { toasts: [], calls: [], modals: [], went: [] };
  const ctx = {
    S: { data, selected: null, page: "home" }, h, JSON, Math, Object,
    toast: (t, bad, action) => log.toasts.push({ text: t, bad: !!bad, action: action ? [].concat(action).map(a => a.label) : [] }),
    go: p => log.went.push(p),
    callRaw: async (...a) => { log.calls.push(a); return { ok: true }; },
    callDone: async (...a) => { log.calls.push(a); return true; },
    call: async (...a) => { log.calls.push(a); },
    send: (...a) => log.calls.push(["send", ...a]),
    applyNow: async (...a) => { log.calls.push(["applyNow", ...a]); return true; },
    refresh: () => {}, undoable: () => {}, openModal: m => log.modals.push(m.title), render: () => {},
    document: { activeElement: null }, setTimeout: () => 0,
  };
  vm.createContext(ctx);
  vm.runInContext([line(app, "const visible = "), line(app, "const byId = "), line(app, "const isLocked = "), line(app, "const unlocked = "),
    line(app, "const nLights = "), cut(app, "function noLights() {", "}"), cut(app, "function noLightsText(", "}"),
    cut(app, "function homeCount(", "}"), line(app, "const inShow = "), line(app, "const showLights = "), line(app, "const runningShow = "),
    cut(app, "function showStartProblem() {", "}"), cut(app, "function toggleShow() {", "}"), cut(app, "function showCount(", "}"),
    cut(app, "function seePresetsText(", "}"), cut(app, "function toggleStrip(", "}"), cut(app, "async function applyPreset(", "}"),
    cut(app, "function openSavePreset() {", "}"),
    "this.api = { nLights, noLights, noLightsText, homeCount, showStartProblem, toggleShow, showCount, seePresetsText, toggleStrip, applyPreset, openSavePreset };",
  ].join("\n"), ctx);
  return { ctx, log };
}

if (input.case === "words") {
  const { ctx } = appContext({ devices: [] });
  done({
    count: input.counts.map(([on, total, left, show]) => ctx.api.homeCount(on, total, left, !!show)),
    show: input.shows.map(a => ctx.api.showCount(...a)),
    presets: input.presetCounts.map(n => ctx.api.seePresetsText(n)),
    lights: [0, 1, 2].map(n => ctx.api.nLights(n)),
    emptyText: input.openrgb.map(o => ctx.api.noLightsText(o)),
  });
} else if (input.case === "noLightsControls") {
  // With no lights at all, the controls that change lights say so and ask the app for nothing.
  const { ctx, log } = appContext({ devices: [], presets: [{ name: "Warm white" }], locked: [], showExcluded: [] });
  const run = async () => {
    ctx.api.toggleStrip("__all");
    await ctx.api.applyPreset({ name: "Warm white" });
    ctx.api.toggleShow();
    ctx.api.openSavePreset();
    done({ toasts: log.toasts, calls: log.calls, modals: log.modals });
  };
  run();
} else if (input.case === "showStart") {
  // Start the show: only on the lights that join and answer; never with an empty list (that would mean every light).
  const devices = input.devices.map(([id, online, on, effect]) => dev(id, { online, state: { on, brightness: 100, mode: effect ? "effect" : "color", effect } }));
  const { ctx, log } = appContext({ devices, showExcluded: input.excluded });
  ctx.api.toggleShow();
  done({ toasts: log.toasts.map(t => t.text), calls: log.calls.map(c => [c[0], c[1], c[2] && c[2].mode]), problem: ctx.api.showStartProblem() });
} else if (input.case === "allOffline") {
  // All on with every light offline: the answer says nothing lit up.
  const devices = [dev("a", { online: false, state: { on: false, brightness: 100, mode: "color" } }), dev("b", { online: false, state: { on: true, brightness: 100, mode: "color" } })];
  const { ctx, log } = appContext({ devices, locked: [] });
  ctx.api.toggleStrip("__all");
  setTimeout(() => done({ toasts: log.toasts.map(t => t.text), calls: log.calls.map(c => c[0]) }), 20);
} else if (input.case === "presetPage") {
  const host = { dataset: {}, kids: [] };
  const ctx = { S: { data: { presets: input.presets, activePreset: "" } }, h, JSON, Object, $: () => host,
    fill: (node, ...k) => { node.kids = k.flat(Infinity).filter(Boolean); }, icon: () => null, isMusicPreset: () => false,
    presetCard: p => h("div", { text: p.name }), openSavePreset: () => {}, document: { activeElement: null } };
  vm.createContext(ctx);
  vm.runInContext(app.slice(app.indexOf("/* ===== find a preset"), app.indexOf("/* ===== end of find a preset")) + cut(app, "function renderPresetPage() {", "}") + "\nthis.f = renderPresetPage;", ctx);
  ctx.f();
  const buttons = all({ kids: host.kids }, n => n.tag === "button").map(n => n.attrs.text);
  done({ text: words({ kids: host.kids }), buttons });
} else if (input.case === "wizard") {
  const ctx = { JSON };
  vm.createContext(ctx);
  vm.runInContext(cut(setup, "const WIZ_MORE = [", "];") + "\n" + cut(setup, "function wizardMore(", "}") + "\nthis.f = wizardMore;", ctx);
  done({ without: ctx.f(false).map(x => x[0]), withLights: ctx.f(true).map(x => x[0]) });
} else if (input.case === "setupSections") {
  const toasts = [];
  const S = { data: { devices: input.devices, groups: [], settings: {}, openrgb: input.openrgb, hubs: [] } };
  const ctx = { S, h, plural: (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`, JSON, Object, Math, callRaw: async () => ({ ok: true }), callDone: async () => true,
    call: async () => {}, refresh: () => {}, toast: t => toasts.push(t), installBlock: () => null, icon: () => null, byId: () => null,
    groupsPart: () => null, placeTape: () => null, lockButton: () => null, driverOf: () => null, kindTitle: () => "", clamp: Math.min };
  vm.createContext(ctx);
  vm.runInContext(FOLDS, ctx);
  vm.runInContext(LIGHT_ROWS, ctx);
  vm.runInContext(cut(setup, "function openrgbSection() {", "}") + "\nthis.pc = openrgbSection;\n" + cut(setup, "function lightsSection() {", "}") + "\nthis.lights = lightsSection;", ctx);
  done({ pc: words(ctx.pc()), lights: words(ctx.lights()) });
}
