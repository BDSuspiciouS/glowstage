"use strict";
/* Runs the tabs of Setup (cut out of glowstage/ui/setup.js and app.js) against a very small stand-in for the page,
   for tests/test_setup_tabs.py: reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const read = f => fs.readFileSync(path.join(UI, f), "utf8").replace(/\r\n/g, "\n");
const setup = read("setup.js");
const app = read("app.js");
const TABS = setup.slice(setup.indexOf("const SETUP_TABS"), setup.indexOf('/** "Leave this light alone"'));
const UNFOLD = setup.slice(setup.indexOf("function unfoldTo("), setup.indexOf("function kindTitle("));
const GOTO = app.slice(app.indexOf("function goToSection("), app.indexOf("/* ---- settings: a jump to the row"));

/** One node of the stand-in page. */
class Node {
  constructor(tag, attrs = {}, kids = []) {
    this.tagName = tag.toUpperCase();
    this.attrs = {};
    this.listeners = {};
    this.children = [];
    this.parentElement = null;
    this.hidden = false;
    this.open = false;
    this.tabIndex = 0;
    this.focused = false;
    this.scrolled = 0;
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) this.listeners[k.slice(2)] = v;
      else if (k === "class") this.className = v;
      else if (k === "text") this.textContent = v;
      else this.attrs[k] = String(v);
    }
    this.id = this.attrs.id || "";
    for (const kid of kids.flat(Infinity)) if (kid) this.append(kid);
  }
  append(kid) { kid.parentElement = this; this.children.push(kid); }
  prepend(kid) { kid.parentElement = this; this.children.unshift(kid); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  focus() { this.focused = true; }
  scrollIntoView(o) { this.scrolledInto = o; }
  get offsetHeight() { return 40; }
  descendants() { return this.children.flatMap(c => [c, ...c.descendants()]); }
  querySelectorAll(sel) { return this.descendants().filter(n => sel.endsWith("[role=tab]") && n.attrs.role === "tab"); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (n.tagName === sel.toUpperCase()) return n; return null; }
}
const h = (tag, attrs = {}, ...kids) => new Node(tag, attrs, kids);

const ALL = ["set-lights", "set-connections", "set-games",
  "set-automatic", "set-schedule", "set-phone", "set-mqtt", "set-keyboard", "set-app", "set-backups"];

/** The page as renderSettings draws it: sections in this order under #settings-body, then the tab bar made on top of them. */
function page(input) {
  const body = new Node("div", { id: "settings-body" });
  const main = new Node("main", { class: "main" });
  main.scrollTop = input.scroll || 0;
  const details = new Node("details");
  const deep = new Node("input", { id: "deep-control" });
  details.append(new Node("div", {}, [deep]));
  for (const id of input.sections || ALL) {
    const sec = new Node("section", { id, class: "set-section" }, [new Node("h3", { text: id })]);
    if (id === "set-connections") for (const row of ["set-hubs", "set-pc", "set-razer", "set-steelseries"]) sec.append(new Node("div", { id: row }));   // (the parts keep their ids on their rows)
    if (id === "set-lights") sec.append(new Node("div", { id: "add-section" }));
    if (id === (input.foldIn || "set-app")) sec.append(details);
    body.append(sec);
  }
  const storage = input.storage === "throws"
    ? { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } }
    : { data: { ...(input.stored ? { "glowstage.setupTab": input.stored } : {}) },
        getItem(k) { return k in this.data ? this.data[k] : null; }, setItem(k, v) { this.data[k] = v; } };
  const S = { setupTab: input.tab || "", page: "setup" };
  const ids = {};
  const resizes = [];
  const props = {};
  const ctx = {
    S, h, localStorage: storage, console,
    $: sel => (sel === "#settings-body" ? body : sel === ".main" ? main : null),
    document: { getElementById: id => body.descendants().find(n => n.id === id) || null,
      documentElement: { style: { setProperty: (k, v) => { props[k] = v; } } } },
    window: { addEventListener: (ev, fn) => resizes.push(fn) },
    setTimeout: fn => { fn(); return 1; }, clearTimeout: () => {},
    smoothScroll: () => "auto",
    go: p => { S.page = p; ctx.went.push(p); },
    went: [],
  };
  vm.createContext(ctx);
  vm.runInContext(TABS + "\n" + UNFOLD + "\n" + GOTO + "\nthis.api = { SETUP_TABS, buildSetupTabs, showSetupTab, showSetupSection, unfoldTo, goToSection, setupTabKeys };", ctx);
  return { body, main, S, ctx, storage, api: ctx.api, deep, props, sections: id => ctx.document.getElementById(id) };
}

const bar = p => p.body.children.find(n => n.id === "set-tabbar") || null;
const tabButtons = p => (bar(p) ? bar(p).descendants().filter(n => n.attrs.role === "tab") : []);
const state = p => ({
  tab: p.S.setupTab,
  tabs: tabButtons(p).map(b => ({ id: b.attrs["data-tab"], text: b.textContent, selected: b.attrs["aria-selected"], index: b.tabIndex,
    controls: b.attrs["aria-controls"], elementId: b.id, focused: b.focused })),
  hidden: p.body.children.filter(n => n.tagName === "SECTION").map(n => [n.id, n.hidden]),
  stored: p.storage.data ? p.storage.data["glowstage.setupTab"] || null : "throws",
  top: p.main.scrollTop,
});
const key = (p, name, target, mods = {}) => {
  const list = bar(p).descendants().find(n => n.attrs.role === "tablist");
  const e = { key: name, target, currentTarget: list, prevented: false, preventDefault() { this.prevented = true; }, ...mods };
  list.listeners.keydown(e);
  return e.prevented;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const done = out => console.log(JSON.stringify(out));
const p = page(input);

if (input.case === "draw") {
  p.api.buildSetupTabs(p.body);
  done({ ...state(p), table: p.api.SETUP_TABS, order: p.body.children.map(n => n.id || n.tagName), props: p.props,
    barClass: bar(p) ? bar(p).children[0].className : null });
} else if (input.case === "sections") {
  p.api.buildSetupTabs(p.body);
  const roles = p.body.children.filter(n => n.tagName === "SECTION").map(n => [n.id, n.attrs.role || null, n.attrs["aria-labelledby"] || null]);
  const list = bar(p) ? bar(p).children[0] : null;
  done({ roles, list: list ? { role: list.attrs.role, label: list.attrs["aria-label"] } : null,
    buttons: tabButtons(p).map(b => ({ role: b.attrs.role, type: b.attrs.type, id: b.id })) });
} else if (input.case === "click") {
  p.api.buildSetupTabs(p.body);
  const b = tabButtons(p).find(x => x.attrs["data-tab"] === input.tab);
  b.listeners.click();
  done(state(p));
} else if (input.case === "redraw") {
  // renderSettings draws the sections and the bar anew: the chosen tab shows again
  p.api.buildSetupTabs(p.body);
  tabButtons(p).find(x => x.attrs["data-tab"] === input.tab).listeners.click();
  const again = page({ ...input, tab: p.S.setupTab, scroll: 0 });
  again.S.setupTab = p.S.setupTab;
  again.api.buildSetupTabs(again.body);
  done(state(again));
} else if (input.case === "keys") {
  p.api.buildSetupTabs(p.body);
  const out = [];
  for (const step of input.steps) {
    const buttons = tabButtons(p);
    const prevented = key(p, step.key, buttons[step.from], step.mods || {});
    const s = state(p);
    out.push({ prevented, tab: s.tab, selected: s.tabs.filter(t => t.selected === "true").map(t => t.id), focused: s.tabs.filter(t => t.focused).map(t => t.id), top: s.top });
    s.tabs.forEach(t => { buttons.find(b => b.id === t.elementId).focused = false; });
  }
  done(out);
} else if (input.case === "unfold") {
  p.api.buildSetupTabs(p.body);
  p.api.unfoldTo(p.deep);
  done({ ...state(p), open: p.deep.parentElement.parentElement.open });
} else if (input.case === "goto") {
  p.api.buildSetupTabs(p.body);
  p.api.goToSection(input.id);
  const sec = p.sections(input.id);
  done({ ...state(p), went: p.ctx.went, scrolled: !!(sec && sec.scrolledInto), hiddenNow: sec ? sec.hidden : null });
} else if (input.case === "section") {
  p.api.buildSetupTabs(p.body);
  const sec = p.api.showSetupSection(input.id);
  done({ ...state(p), found: !!sec, hiddenNow: sec ? sec.hidden : null });
}
