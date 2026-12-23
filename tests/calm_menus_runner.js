"use strict";
/* Draws a preset's menu (openPresetMenu), "?" (openKeys) and Setup's Change keys (openHotkeys) with the page's own h(),
   openModal and folds, cut out of glowstage/ui, for tests/test_calm_menus.py: reads {dialog, ..., steps} from stdin, does
   the steps one by one and prints what the dialog shows after opening and after each of them. The app behind it is a small
   stand-in that keeps a preset list and a set of hotkeys. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const read = f => fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", f), "utf8").replace(/\r\n/g, "\n");
const app = read("app.js"), setup = read("setup.js");
const cut = (src, start, end = "\n}\n") => {
  const a = src.indexOf(start), b = src.indexOf(end, a);
  if (a < 0 || b < 0) throw new Error("not found: " + start);
  return src.slice(a, b + end.length);
};
const line = (src, start) => src.split("\n").find(l => l.startsWith(start)) + "\n";

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const document = { activeElement: null };

class Node {
  constructor(tag) {
    Object.assign(this, { tag, kids: [], attrs: {}, className: "", style: {}, on: {}, parent: null, disabled: false, hidden: false, value: "", checked: false, scrollTop: 0, isConnected: true });
    this.classList = { contains: c => this.className.split(" ").includes(c),
      add: c => { if (!this.classList.contains(c)) this.className = (this.className + " " + c).trim(); },
      remove: c => { this.className = this.className.split(" ").filter(x => x !== c).join(" "); },
      toggle: (c, on) => { this.classList[on ? "add" : "remove"](c); } };
  }
  adopt(kid) { if (!(kid instanceof Node)) return String(kid); kid.parent = this; return kid; }     // (as in a browser: anything else becomes text)
  append(...kids) { this.kids.push(...kids.map(k => this.adopt(k))); }
  prepend(...kids) { this.kids.unshift(...kids.map(k => this.adopt(k))); }
  replaceChildren(...kids) { this.kids = []; this.append(...kids); }
  remove() { if (this.parent) this.parent.kids = this.parent.kids.filter(k => k !== this); }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "value") this.value = String(v);
    if (k === "checked") this.checked = true;
    if (k === "disabled") this.disabled = true;
    if (k === "hidden") this.hidden = true;
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k, fn) { this.on[k] = fn; }
  set textContent(t) { this.kids = [String(t)]; }
  get textContent() { return this.kids.map(k => k instanceof Node ? k.textContent : k).join(""); }
  get type() { return this.attrs.type; }
  get dataset() { return { action: this.attrs["data-action"] }; }
  focus() { if (!this.disabled) document.activeElement = this; }
  closest() { return null; }
  all(test) { return [...(test(this) ? [this] : []), ...this.kids.flatMap(k => k instanceof Node ? k.all(test) : [])]; }
  querySelectorAll(sel) { return this.all(n => sel.startsWith(".") ? n.classList.contains(sel.slice(1)) : n.tag === sel); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
document.createElement = tag => new Node(tag);

const page = {};
for (const id of ["#modal", "#modal-title", "#modal-body", "#modal-cancel", "#modal-ok", "#modal-error", ".modal-card", ".modal-actions"]) page[id] = new Node("div");
page["#modal"].hidden = true;
page[".modal-actions"].append(page["#modal-cancel"], page["#modal-ok"]);
const $ = sel => sel === ".modal-aside" ? page[".modal-actions"].querySelector(".modal-aside") : page[sel] || null;

// ---- the app behind the window ----
const calls = [], toasts = [];
let way = null;                             // the button of the last message ({label, run})
const presets = input.presets || [];
const keys = input.keys || [];              // every hotkey action: {id, label, key, default, taken, section}
const settings = { hotkeys: !!input.hotkeys };
const S = { data: null, page: "home" };
const publish = () => {
  S.data = { presets: presets.map(p => ({ ...p })), settings: { ...settings }, devices: [], hotkeyKeys: keys.filter(k => k.key).map(k => ({ id: k.id, label: k.label, key: k.key })),
    hotkeysTaken: keys.filter(k => k.taken).map(k => ({ id: k.id, label: k.label, key: k.key })) };
};
publish();
const hotkeyList = () => ({ enabled: settings.hotkeys, presets: presets.map(p => p.name), actions: keys.map(k => ({ ...k })) });
const api = {
  rename_preset: (old, name) => { if (presets.some(p => p.name === name)) return "There's already a preset with that name";
    presets.find(p => p.name === old).name = name; },
  move_preset: (name, step) => { const i = presets.findIndex(p => p.name === name), [p] = presets.splice(i, 1); presets.splice(i + step, 0, p); },
  duplicate_preset: name => { const i = presets.findIndex(p => p.name === name), copy = { ...presets[i], name: name + " copy" }; presets.splice(i + 1, 0, copy); return { result: copy.name }; },
  save_preset: () => {}, preset_shortcut: name => ({ result: "Glowstage - " + name }), delete_preset: () => {}, preset_uses: () => ({ result: { uses: [], after: "" } }), undo_preset: () => input.refuse ? "There's no preset to bring back" : { result: calls.filter(c => c[0] !== "undo_preset").at(-1)[1] },
  set_setting: (k, v) => { if (input.refuse) return "Couldn't save that"; settings[k] = v; },
  get_hotkeys: () => ({ result: hotkeyList() }),
  set_hotkey: (id, key) => { keys.find(k => k.id === id).key = key; keys.find(k => k.id === id).taken = false; return { result: hotkeyList() }; },
  clear_hotkey: id => { keys.find(k => k.id === id).key = ""; return { result: hotkeyList() }; },
  add_preset_hotkey: name => { keys.push({ id: "preset:" + name, label: name, key: "", default: "", taken: false, section: "named" }); return { result: hotkeyList() }; },
  remove_preset_hotkey: name => { keys.splice(keys.findIndex(k => k.id === "preset:" + name), 1); return { result: hotkeyList() }; },
  reset_hotkeys: () => { keys.forEach(k => { k.key = k.default; }); return { result: hotkeyList() }; },
  pause_hotkeys: () => {}, resume_hotkeys: () => {},
};
const callRaw = async (fn, ...args) => {
  if (fn !== "preset_uses") calls.push([fn, ...args]);     // (asking what uses a preset changes nothing)
  const r = api[fn](...args);
  return typeof r === "string" ? { ok: false, error: r } : { ok: true, result: r && r.result };
};

const ctx = { document, Node, Map, Set, Object, String, Number, JSON, Infinity, Array, S, $, callRaw,
  call: async (fn, ...args) => (await callRaw(fn, ...args)).result,
  refresh: async () => publish(), toast: (t, bad, action) => { toasts.push(t); way = action || null; }, setTimeout() {}, setInterval: () => 1, clearInterval() {},
  copyPresetCode: p => calls.push(["copy code", p.name]),
  copyPresetCommand: p => calls.push(["copy command", p.name]), presetGroups: valueOf => [{ group: "Yours", options: presets.map(p => [valueOf(p), p.name]) }],
  optionNodes: items => items.flatMap(g => g.options.map(([v, t]) => ctx.h("option", { value: v, text: t }))) };
vm.createContext(ctx);
vm.runInContext([cut(app, "function h(tag"), line(app, "function setText("), line(app, "const fill = "), line(app, "const byId = "),
  line(app, "const isMusicPreset = "), cut(app, "function presetSections("), cut(app, "function presetSets("), cut(app, "function presetKey("),
  cut(app, "function presetNameMatches("), cut(app, "const WINDOW_KEYS = [", "\n];\n"), cut(app, "function anywhereKeys("),
  cut(app, "let modalOk = null;", "\nfunction closeModal() {"), app.slice(app.indexOf("  const wasOpen = !$(\"#modal\").hidden;"), app.indexOf("/** Tab and Shift+Tab")),
  cut(app, "function openPresetMenu("), cut(app, "function openKeys("), cut(app, "function presetGone("), cut(app, "function usedByLine("), cut(app, "function usedByWords("), line(app, "const usedByGone = "), cut(app, "function confirmDeletePreset("),
  cut(setup, "function foldable("), cut(setup, "function foldableIf("), cut(setup, "function moreInfo("),
  cut(setup, "function hotkeyName("), cut(setup, "const HK_CODES = ", " };\n"),
  cut(setup, "let hotkeysOpening = false;"),
  "this.h = h; this.openPresetMenu = openPresetMenu; this.openKeys = openKeys; this.openHotkeys = openHotkeys; this.closeModal = closeModal;"].join("\n"), ctx);

// ---- what the dialog shows ----
const tick = () => new Promise(r => setImmediate(r));
const body = () => page["#modal-body"];
const whole = () => [body(), page[".modal-actions"]];
const label = n => n.attrs["aria-label"] || n.textContent;
/** Everything that is not behind a closed fold. */
const inView = (n, out = []) => {
  if (!(n instanceof Node) || n.hidden) return out;
  out.push(n);
  const shut = n.tag === "details" && !("open" in n.attrs);
  for (const k of n.kids) if (!shut || (k instanceof Node && k.tag === "summary")) inView(k, out);
  return out;
};
function snapshot() {
  const seen = inView(body()), all = body().all(() => true);
  const rows = list => list.filter(n => n.classList.contains("hk-row")).map(n => n.querySelector(".hk-what").textContent);
  const buttons = whole().flatMap(n => n.all(x => x.tag === "button" && !x.hidden));
  const a = document.activeElement;
  return {
    open: !page["#modal"].hidden, title: page["#modal-title"].textContent, ok: page["#modal-ok"].textContent, cancel: !page["#modal-cancel"].hidden,
    error: page["#modal-error"].hidden ? "" : page["#modal-error"].textContent,
    text: body().textContent + " " + page[".modal-actions"].textContent + " " + toasts.join(" "),
    buttons: buttons.map(label), disabled: buttons.filter(b => b.disabled).map(label),
    aside: page[".modal-actions"].querySelectorAll(".modal-aside").map(label),
    status: all.filter(n => n.attrs.role === "status").map(n => n.textContent),
    headings: seen.filter(n => n.classList.contains("keys-head")).map(n => n.textContent),
    rows: rows(seen), allRows: rows(all),
    folds: all.filter(n => n.tag === "details").map(n => [n.querySelector("summary").textContent, "open" in n.attrs]),
    switches: all.filter(n => n.classList.contains("switch")).map(n => [label(n), n.checked]),
    find: all.filter(n => n.classList.contains("hk-find")).map(n => !n.hidden)[0] || false,
    focus: a ? (a.attrs["data-action"] || label(a) || a.tag) : "",
    input: (body().all(n => n.tag === "input" && n.attrs.type !== "checkbox")[0] || {}).value,
    presets: presets.map(p => p.name), calls: calls.slice(), toasts: toasts.slice(), way: way ? way.label : "", setting: settings.hotkeys,
  };
}

// ---- the steps ----
const find = test => whole().flatMap(n => n.all(test))[0];
const button = name => find(n => n.tag === "button" && label(n) === name) || find(n => n.tag === "button" && n.textContent.startsWith(name));
const field = () => find(n => n.tag === "input" && n.attrs.type !== "checkbox");
const event = (key, extra = {}) => ({ key, preventDefault() {}, stopPropagation() { this.stopped = true; }, ...extra });
async function step([kind, a, b]) {
  if (kind === "press") {
    const el = button(a);
    if (!el) throw new Error("no button: " + a);
    if (!el.disabled) { el.focus(); await el.on.click({ detail: 1 }); }
  } else if (kind === "type") { const el = field(); el.focus(); el.value = a; if (el.on.input) el.on.input(); }
  else if (kind === "key") {       // a key in the text field; Escape that the field lets through closes the window
    const e = event(a);
    await field().on.keydown(e);
    if (a === "Escape" && !e.stopped) ctx.closeModal();
  } else if (kind === "done") {
    const res = await vm.runInContext("modalOk", ctx)();
    if (res === true) ctx.closeModal(); else { page["#modal-error"].textContent = res; page["#modal-error"].hidden = false; }
  } else if (kind === "escape") ctx.closeModal();
  else if (kind === "way") await way.run();       // the button of the last message
  else if (kind === "switch") { const el = find(n => n.classList.contains("switch")); el.checked = a; await el.on.change({ target: el }); }
  else if (kind === "add") { const el = find(n => n.tag === "select"); el.value = a; await el.on.change({ target: el }); }
  else if (kind === "combo") {     // a new key for an action: press its button, then the keys
    const el = find(n => n.attrs["data-action"] === a);
    el.focus();
    await el.on.keydown(event("Enter"));
    await el.on.keydown(event(b, { code: "Key" + b, ctrlKey: true, altKey: true }));
  }
  for (let i = 0; i < 40; i++) await tick();
}

(async () => {
  if (input.dialog === "menu") ctx.openPresetMenu(S.data.presets.find(p => p.name === input.menu));
  else if (input.dialog === "keys") ctx.openKeys();
  else await ctx.openHotkeys();
  const out = [snapshot()];
  for (const s of input.steps || []) { await step(s); out.push(snapshot()); }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
