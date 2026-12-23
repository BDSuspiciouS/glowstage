"use strict";
/* The two lists of Setup → App that each stand for two settings, and the jumps into the tab, for tests/test_setup_app_choices.py:
   appSection, autoUpdateRows and saveTogether of the real glowstage/ui/setup.js and findSetting of app.js, drawn with the page's
   real h(). Reads one JSON case from stdin: {settings, can, pick: [list name, value], refuse: [keys], jump}. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const src = read("setup.js"), app = read("app.js");
const cut = (text, start) => {
  const a = text.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return text.slice(a, text.indexOf("\n}\n", a) + 3);
};

class Node {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.on = {}; this.style = {}; this.textContent = ""; this.className = "";
    this.type = ""; this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(name, fn) { this.on[name] = fn; }
  append(...kids) { this.kids.push(...kids); }
}
const noop = () => {};
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const settings = { check_updates: true, auto_update: false, pc_lights_off_at_shutdown: true, room_lights_off_at_shutdown: true,
  restore_on_launch: true, ...(input.settings || {}) };
const calls = [], toasts = [], modals = [], went = [];
let refreshed = 0;
const S = { page: "setup", setupTab: "app", settingsSig: "x", data: { settings, updating: { canInstall: input.can !== false },
  about: { name: "Glowstage", version: "1.0", commandLine: { prefix: "Glowstage.exe", rows: [{ args: "--on", text: "Switch the lights on" }] } },
  devices: [], hotkeysTaken: [], service: {} } };
const ctx = { S, Node, document: { createElement: tag => new Node(tag) }, toast: t => toasts.push(t), refresh: async () => { refreshed++; },
  callRaw: async (m, key, value) => {
    calls.push([m, key, value]);
    if ((input.refuse || []).includes(key)) return { ok: false, error: "Refused: " + key };
    settings[key] = value;
    return { ok: true };
  },
  call: noop, copyText: async () => true, openModal: m => modals.push(m), openSupport: noop, openHotkeys: noop, closeSettings: noop,
  openWizard: noop, openCheck: noop, openReport: noop, openKeys: noop, closeSheet: noop, go: page => went.push(page), landOn: () => true,
  setTimeout: noop, UI_ZOOMS: [100], JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, Infinity, console };
vm.createContext(ctx);
vm.runInContext(cut(app, "function h(tag") + src + cut(app, "function findSetting(") + "\nthis.f = appSection; this.find = findSetting;", ctx);

const all = (root, pred, out = []) => {
  if (root && typeof root === "object") { if (pred(root)) out.push(root); (root.kids || []).forEach(k => all(k, pred, out)); }
  return out;
};
const textOf = n => (typeof n === "string" ? n : n.textContent + (n.kids || []).map(textOf).join(" "));
const lists = () => {
  const out = {};
  for (const row of all(ctx.f(), n => n.tag === "label")) {
    const select = all(row, n => n.tag === "select")[0];
    if (!select) continue;
    const options = select.kids, chosen = options.find(o => "selected" in o.attrs);
    out[select.attrs["aria-label"]] = { find: row.attrs["data-find"], chosen: chosen && chosen.attrs.value, options: options.map(o => o.textContent),
      sub: all(row, n => n.tag === "small").map(textOf).join(""), select };
  }
  return out;
};

(async () => {
  const out = {};
  if (input.jump) {
    ctx.find(input.jump);
    out.findKey = S.findKey; out.went = went; out.windows = modals.map(m => ({ title: m.title, wide: m.wide, top: m.top, text: textOf(m.body) }));
  } else {
    if (input.pick) await lists()[input.pick[0]].select.on.change({ target: { value: input.pick[1] } });
    const drawn = lists();
    for (const k of Object.keys(drawn)) delete drawn[k].select;
    Object.assign(out, { lists: drawn, page: textOf(ctx.f()), settings, calls, toasts, refreshed, sig: S.settingsSig });
  }
  console.log(JSON.stringify(out));
})();
