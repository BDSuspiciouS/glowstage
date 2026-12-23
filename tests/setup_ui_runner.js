"use strict";
/* Runs pieces of glowstage/ui/setup.js (cut out of the real file) with a very small stand-in for the page, for
   tests/test_setup_ui.py: reads one JSON case from stdin, prints one JSON answer. */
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

/** h() without a page: a node is {tag, attrs, kids, on}. */
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, value: "", checked: false, hidden: false, textContent: "" };
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else if (k === "text") { n.textContent = v; n.attrs.text = v; }
    else if (k === "value") { n.value = String(v); n.attrs.value = v; }
    else if (k === "checked") n.checked = true;
    else n.attrs[k] = v;
  }
  n.addEventListener = (ev, fn) => { n.on[ev] = fn; };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.select = () => {};
  n.querySelector = tag => n.kids.find(k => k && k.tag === tag) || null;     // (a child by its tag: a fold's summary)
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};
const fill = (node, ...kids) => { node.kids = kids.flat(Infinity).filter(k => k != null && k !== false); };
const all = (root, pred) => {
  const out = [];
  const walk = n => { if (!n || typeof n !== "object") return; if (pred(n)) out.push(n); (n.kids || []).forEach(walk); };
  walk(root);
  return out;
};
const noop = () => {};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const src = read("setup.js");
/** foldable() and moreInfo(): run them into a case's context when the section it draws folds things away. */
const FOLDS = cut(src, "function foldable(", "}") + "\n" + cut(src, "function moreInfo(", "}") + "\n" + cut(src, "function foldableIf(", "}")
  + "\n" + cut(src, "function connRow(", "}") + "\n" + cut(src, "function installNeeded(", "}") + "\n" + cut(src, "function installButton(", "}");
/** What Setup → Lights draws its rows and settings with. */
const LIGHT_ROWS = ["function lightAddress(", "function lightModel(", "function channelsOf(", "function lightBrand(", "function lightWord(",
  "function lightDetails(", "function lightSwitch(", "function lightBody(", "function appTucked("]
  .map(f => cut(src, f, "}")).join("\n") + "\nconst lightsChanged = () => []; const LIGHT_WORDS = {};";
const done = out => console.log(JSON.stringify(out));

if (input.case === "refusedSwitch") {
  // A switch the backend turns down: Setup must be drawn again from the real state, so the switch goes back.
  const toasts = [];
  const S = { data: { settings: { autostart: false, close_to_tray: true }, openrgb: { status: "connected", path: "x", autoLaunch: false },
    updating: { canInstall: true }, about: {}, hotkeysTaken: [], devices: [], games: {} }, settingsSig: "stale" };
  let refreshed = 0;
  const ctx = { S, h, call: async () => undefined, callDone: async () => false, callRaw: async () => ({ ok: false, error: "no" }),
    refresh: async () => { refreshed++; }, toast: (t, bad) => toasts.push([t, !!bad]), installBlock: () => null, anywhereKeys: () => [], openSupport: noop,
    lockKeysRows: () => [], micMuteRows: () => [], signalKeysRows: () => [], volumeRows: () => [], timerKeysRows: () => [], gameKeysRows: () => [], hotkeyGlowRows: () => [],
    commandLineRows: () => [], autoUpdateRows: () => [], openHotkeys: noop, closeSettings: noop, openWizard: noop, openCheck: noop,
    openReport: noop, openKeys: noop, JSON, Object, UI_ZOOMS: [90, 100, 115, 130, 150] };
  vm.createContext(ctx);
  vm.runInContext(FOLDS, ctx);
  const name = input.which;
  if (name === "leagueCard") vm.runInContext(FOLDS + "\n" + cut(src, "function gameCard(", "}") + "\n" + cut(src, "function gameSwitch(", "}"), ctx);   // (a game's row and its fold)
  vm.runInContext((name === "appSection" ? src.slice(src.indexOf("const APP_NORMAL"), src.indexOf("\n/* \"Change keys\": every hotkey action")) : cut(src, "function " + name + "(", "}")) + `\nthis.f = ${name};`, ctx);
  let tree, box;
  if (name === "appSection") {
    tree = ctx.f();
    box = all(tree, n => n.attrs["data-find"] === "autostart")[0].kids.find(k => k.tag === "input");
  } else if (name === "autoUpdateRows") {
    tree = h("div", {}, ctx.f({ auto_update: false, check_updates: false }));
    box = all(tree, n => n.tag === "select")[0];
    vm.runInContext(cut(src, "async function saveTogether(", "}"), ctx);
  } else {
    tree = ctx.f();
    box = all(tree, n => n.tag === "input" && n.attrs.type === "checkbox")[0];
  }
  box.on.change({ target: { checked: true, value: "install" } }).then(() => {
    done({ sig: S.settingsSig, refreshed, toasts });
  });
} else if (input.case === "serviceLine") {
  // Setup → App → Updates: the line about Glowstage Service (only for the app the setup installed) and the other hints.
  const S = { data: { settings: {}, updating: { canInstall: input.can }, service: input.service } };
  const ctx = { S, h, callDone: async () => false, refresh: noop, toast: noop, JSON, Object };
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function autoUpdateRows(", "}") + "\nthis.f = autoUpdateRows;", ctx);
  const rows = ctx.f({ auto_update: input.auto, check_updates: false }).filter(n => n);
  const hints = rows.filter(n => n.tag === "p");
  const lines = rows.filter(n => n.attrs["data-service"]);
  const texts = n => (n.attrs.text ? [n.attrs.text] : []).concat((n.kids || []).flatMap(k => (typeof k === "object" ? texts(k) : [])));
  done({ service: lines.map(n => texts(n.kids.find(k => k.tag === "span")).join(" ")),     // (the title and the short line under it)
         buttons: lines.flatMap(n => all(n, k => k.tag === "button").map(k => k.attrs.text)),
         kinds: lines.map(n => n.attrs["data-service"]),
         hints: hints.map(n => n.textContent) });
} else if (input.case === "focus") {
  // After a redraw the focus goes back to the same control, also when many controls share a name or have none.
  const body = { id: "settings-body" };
  const make = spec => {
    const controls = spec.map(c => ({ tagName: c.tag.toUpperCase(), id: c.id || "", label: c.label || "", find: c.find || "", disabled: false,
      focused: false, getAttribute(n) { return n === "aria-label" ? (this.label || null) : null; },
      closest(sel) { return sel === "[data-find]" ? (this.find ? rows[this.find] : null) : sel === "#settings-body" ? body : null; },
      focus() { this.focused = true; } }));
    const rows = {};
    for (const c of controls) if (c.find) (rows[c.find] = rows[c.find] || { find: c.find, controls: [],
      getAttribute() { return this.find; }, querySelectorAll() { return this.controls; } }).controls.push(c);
    return { controls, rows, querySelectorAll(sel) { return sel.includes(",") ? controls : controls.filter(c => c.tagName.toLowerCase() === sel); },
      querySelector(sel) { return sel.startsWith("#") ? controls.find(c => c.id === sel.slice(1)) || null : rows[sel.replace(/^\[data-find="|"\]$/g, "")] || null; } };
  };
  const ctx = { CSS: { escape: s => s } };
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function focusLocator(", "}") + "\n" + cut(src, "function refocus(", "}") + "\nthis.loc = focusLocator; this.back = refocus;", ctx);
  const before = make(input.spec), after = make(input.spec);
  body.querySelectorAll = sel => before.querySelectorAll(sel);          // (the page as it was: the locator reads it)
  const loc = ctx.loc(before.controls[input.pick]);
  Object.assign(body, { querySelectorAll: sel => after.querySelectorAll(sel), querySelector: sel => after.querySelector(sel) });   // (the page drawn anew)
  const found = ctx.back(body, loc);
  done({ found, focused: after.controls.map(c => c.focused) });
} else if (input.case === "isTextLike") {
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function isTextLike(", "}") + "\nthis.f = isTextLike;", ctx);
  done(input.types.map(t => ctx.f({ matches: sel => sel === "input" && t !== "textarea" || sel === "textarea" && t === "textarea",
    getAttribute: () => (t === "none" ? null : t) })));
} else if (input.case === "hotkeys") {
  const calls = [], modals = [], gates = [];
  const ctx = { h, fill, S: {}, toast: noop, refresh: async () => {}, setTimeout: noop, setInterval: () => 1, clearInterval: noop, Object, Map,
    openModal: m => modals.push(m),
    call: () => (input.gate ? new Promise(res => gates.push(res)) : Promise.resolve(input.state)),
    callRaw: async m => { calls.push(m); return { ok: true, result: null }; } };
  vm.createContext(ctx);
  vm.runInContext(FOLDS + "\n" + cut(src, "let hotkeysOpening = false;", "}") + "\nthis.f = openHotkeys;", ctx);
  (async () => {
    const out = {};
    if (input.gate) {
      const a = ctx.f(), b = ctx.f();
      gates.forEach(g => g(input.state));
      await Promise.all([a, b]);
      out.opened = modals.length;
      await modals[0].onClose();                                       // (the window closes)
      ctx.call = () => Promise.resolve(input.state);
      await ctx.f();
      out.openedAgain = modals.length;
      out.resumed = calls.filter(c => c === "resume_hotkeys").length;
    } else {
      await ctx.f();
      const body = modals[0].body;
      const keys = all(body, n => n.tag === "button" && n.attrs["data-action"]);
      const msgs = all(body, n => n.attrs && n.attrs.class === "hk-msg");
      out.keys = keys.map(k => [k.attrs["data-action"], k.attrs["aria-describedby"] || ""]);
      out.msgs = msgs.map(m => m.attrs.id || "");
    }
    done(out);
  })();
} else if (input.case === "buttonNames") {
  // Each button of a light's or a bridge's row says which one it belongs to.
  const S = { data: { devices: [{ id: "a", name: "Desk strip", online: true, paired: false, hidden: false, kind: "wled", zones: [] }],
    hubs: [{ id: "h", name: "Hue bridge", kind: "hue", online: true, paired: false, lights: 3 }, { id: "d", name: "", kind: "dmx", online: true, lights: 1 }],
    settings: {}, drivers: [], stage: {} } };
  const ctx = { S, h, fill, driverOf: k => ({ hue: "Philips Hue", dmx: "DMX", wled: "WLED" }[k] ? { kind: k, title: { hue: "Philips Hue", dmx: "DMX", wled: "WLED" }[k] } : null),
    hubOf: () => null, kindTitle: () => "WLED", stripMeta: () => ({ warn: false, text: "" }), balanceHint: () => "", placeTape: () => null,
    isLocked: () => false, toggleLock: noop, openRenameDialog: noop, groupsPart: () => null, icon: () => null, callRaw: async () => ({ ok: true }), call: async () => null,
    callDone: async () => true, toast: noop, refresh: async () => {}, clamp: (v, a, b) => Math.min(b, Math.max(a, v)), byId: () => null,
    openPairDialog: noop, openBalanceDialog: noop, openDmxEditor: noop, touchBlock: () => null, addSection: () => null, placeButtons: () => [], paintPlace: noop,
    go: noop, selectStrip: noop, wizardPut: noop, plural: (n, w) => `${n} ${w}` };
  // (what a bridge's More menu holds counts as its buttons: the menu itself is drawn when it opens)
  const menus = [];
  ctx.moreButton = (name, items) => { menus.push(...items().filter(i => !i.note)); return h("button", { text: "More", "aria-label": `More for ${name}` }); };
  vm.createContext(ctx);
  vm.runInContext(FOLDS, ctx);
  vm.runInContext(LIGHT_ROWS + "\n" + cut(src, "function lightsSection() {", "}") + "\n" + cut(src, "function hubsSection() {", "}") + "\nthis.l = lightsSection; this.hb = hubsSection;", ctx);
  // (a light's switches count too: "Hide it" is one)
  const names = tree => all(tree, n => n.tag === "button" || (n.tag === "input" && /^Hide /.test(n.attrs["aria-label"])))
    .map(b => [b.attrs.text || b.textContent || b.attrs["aria-label"].split(" ")[0], b.attrs["aria-label"] || ""]);
  const lights = names(ctx.l());
  const rows = names({ kids: ctx.hb().map(x => x.row) });
  done({ lights, hubs: rows.concat(menus.map(m => [m.text.replace("…", ""), m.label])) });
} else if (input.case === "balance") {
  // A light that doesn't take the balance: one message, not one for every step of the drag.
  const toasts = [], saves = [];
  const ctx = { h, S: { data: {} }, toast: (t, bad) => toasts.push([t, !!bad]), throttle: fn => fn, icon: () => null, setInterval: () => 1, clearInterval: noop,
    openModal: m => { ctx.modal = m; }, refresh: async () => {}, closeModal: noop, Number, String,
    callRaw: async (m, ...a) => { if (m === "set_balance") { saves.push(a); return input.reply[Math.min(saves.length - 1, input.reply.length - 1)]; } return { ok: true }; } };
  vm.createContext(ctx);
  vm.runInContext(cut(src, "function orderFromSightings(", "}") + "\n" + cut(src, "function openBalanceDialog(", "}") + "\nthis.f = openBalanceDialog;", ctx);
  ctx.f({ id: "a", name: "Desk strip", online: true, balance: { warmth: 0, max: 100 } });
  const warm = all(ctx.modal.body, n => n.tag === "input" && n.attrs.type === "range")[0];
  (async () => {
    for (const v of input.drags) { warm.value = String(v); warm.on.input(); await new Promise(r => setTimeout(r, 5)); }
    await new Promise(r => setTimeout(r, 20));
    done({ toasts, saves: saves.length });
  })();
} else {
  throw new Error("unknown case " + input.case);
}
