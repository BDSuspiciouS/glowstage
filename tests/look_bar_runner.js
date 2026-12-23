"use strict";
/* Runs the bar with the look that is on (fxBarFor, placeFxBar, toFxSettings, fxSpeedInput) and the Built-in effects tab
   (renderNative), cut out of glowstage/ui/app.js with the page's own h() and fill, for tests/test_look_bar.py: reads
   {bar: [steps], native: [steps]} as JSON from stdin, prints one state per step. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const cut = (a, b) => {
  const i = app.indexOf(a), j = app.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error("not found: " + a + " / " + b);
  return app.slice(i, j);
};
const fn = start => cut(start, "\n}\n") + "\n}\n";
const CODE = [fn("function h(tag"), cut("const fill =", "\n"), cut("function setText(", "\n"), cut("function rangeText(", "\n"),
  cut("/* ---- the bar under the sticky head", "/* ===== find a look"), fn("function nativeDevice()"),
  cut("const OWN_EFFECT_KINDS", "\nconst nativeAsk"), "const nativeAsk = {}; const NATIVE_RETRY_MS = 10000;",
  fn("async function renderNative()"), fn("function renderNativeNow(")].join("\n");

const doc = { activeElement: null };
class Node {
  constructor(tag) {
    this.tag = tag; this.kids = []; this.attrs = {}; this.dataset = {}; this.className = ""; this.style = {}; this.on = {};
    this.hidden = false; this.value = ""; this.top = 0; this.bottom = 0; this.scrollTop = 0; this.offsetHeight = 80; this.inside = [];
    this.classList = { contains: c => this.className.split(" ").includes(c), toggle: (c, on) => {
      const all = this.className.split(" ").filter(x => x && x !== c); this.className = (on ? [...all, c] : all).join(" "); } };
  }
  append(kid) { this.kids.push(kid instanceof Node ? kid : String(kid)); }
  replaceChildren(...kids) { this.kids = []; kids.forEach(k => this.append(k)); }
  get children() { return this.kids.filter(k => k instanceof Node); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5)] = String(v); }
  addEventListener(k, f) { this.on[k] = f; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  contains(x) { return x === this || this.inside.includes(x); }
  focus() { doc.activeElement = this; }
  scrollTo(to) { this.scrolledTo = to; }
  scrollIntoView(how) { this.scrolled = how; }
  getBoundingClientRect() { return { top: this.top, bottom: this.bottom }; }
}
const ids = {};
const $ = sel => (ids[sel] = ids[sel] || Object.assign(new Node("div"), { sel }));
const sent = [];
const ctx = {
  S: { fxBar: null, native: {}, selected: null, nativeShow: false, data: null },
  document: { createElement: tag => new Node(tag), get activeElement() { return doc.activeElement; } },
  $, icon: () => new Node("svg"), smoothScroll: () => "auto", byId: id => ctx.S.data.devices.find(d => d.id === id),
  send: (idsTo, patch) => sent.push(patch), sendTargets: (patch, key) => sent.push({ ...patch, key }), toast() {}, callRaw: async () => null,
};
vm.createContext(ctx);
vm.runInContext(CODE + "\nthis.api = { fxBarFor, placeFxBar, toFxSettings, fxSpeedInput, renderNative };", ctx);

const job = JSON.parse(fs.readFileSync(0, "utf8"));
const bar = $("#fx-bar"), panel = $("#tab-effects"), head = $("#fx-head");
bar.hidden = true;
bar.inside = [$("#fx-bar-speed"), $("#fx-bar-settings")];
head.bottom = 100;
const barOut = (job.bar || []).map(step => {
  if (step.what !== undefined) ctx.S.fxBar = step.what;
  if (step.look) {       // (fxBarFor with what renderEffects left showing)
    $("#fx-speed-row").style.display = step.speed ? "" : "none";
    $("#fx-colors").style.display = step.colors ? "" : "none";
    for (const s of ["#fx-mine", "#fx-flow", "#fx-screen", "#fx-weather", "#fx-appcolor", "#fx-follow", "#fx-paint", "#tab-effects .pulse"])
      $(s).hidden = !(step.shows || []).includes(s);
    ctx.S.fxBar = ctx.api.fxBarFor(step.look, { mode: step.mode || "effect" });
  }
  if (step.focus) doc.activeElement = $(step.focus);
  if (step.settings) ctx.api.toFxSettings();
  if (step.input !== undefined) {
    const from = $(step.from);
    from.value = String(step.input);
    ctx.api.fxSpeedInput({ target: from });
  }
  if (step.scroll !== undefined) {
    panel.scrollTop = step.scroll;
    $("#fx-speed-row").bottom = 180 - step.scroll; $("#fx-now").bottom = 140 - step.scroll;
    ctx.api.placeFxBar();
  }
  return { what: ctx.S.fxBar, shown: !bar.hidden, pad: panel.style.scrollPaddingTop, name: $("#fx-bar-name").textContent,
    slider: !$("#fx-bar-speed").hidden, label: $("#fx-bar-settings").attrs["aria-label"] || "",
    focus: doc.activeElement ? doc.activeElement.sel || "" : "", to: panel.scrolledTo || null, sent: sent.splice(0),
    values: [$("#fx-speed").value, $("#fx-bar-speed").value], said: [$("#fx-speed").attrs["aria-valuetext"] || "", $("#fx-bar-speed").attrs["aria-valuetext"] || ""] };
});

(async () => {
  const nativeOut = [];
  // (where the list starts: Speed and Palette above it take room while they show)
  Object.defineProperty($("#native-list"), "offsetTop", { get: () =>
    100 + ($("#native-speed-wrap").hidden ? 0 : 36) + ($("#native-palette-wrap").hidden ? 0 : 42) });
  for (const step of job.native || []) {
    ctx.S.data = { devices: [step.device] };
    ctx.S.selected = [step.device.id];
    ctx.S.native[step.device.id] = step.options;
    if (step.opened) ctx.S.nativeShow = true;
    if (step.focus) doc.activeElement = $(step.focus);
    $(".native-tools").inside = [$("#native-speed"), $("#native-palette")];
    await ctx.api.renderNative();
    const items = $("#native-list").children.filter(b => b.tag === "button");
    nativeOut.push({
      now: $("#native-now").textContent, muted: $("#native-now").classList.contains("muted"),
      speed: !$("#native-speed-wrap").hidden, palette: !$("#native-palette-wrap").hidden,
      pressed: items.filter(b => b.attrs["aria-pressed"] === "true").map(b => b.textContent),
      items: items.map(b => b.textContent), scrolled: items.filter(b => b.scrolled).map(b => b.dataset.id),
      focus: doc.activeElement ? doc.activeElement.sel || "" : "", tools: !$(".native-tools").hidden, tabScroll: $("#tab-native").scrollTop,
    });
    items.forEach(b => { b.scrolled = null; });
  }
  process.stdout.write(JSON.stringify({ bar: barOut, native: nativeOut }));
})();
