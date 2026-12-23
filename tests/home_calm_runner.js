"use strict";
/* Draws Home's groups and section heads (cut out of the real app.js, its h() included) on a small stand-in for the page, for
   tests/test_home_calm.py: reads one JSON case from stdin, clicks what it names, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 3);
}
const line = start => { const a = src.indexOf(start); if (a < 0) throw new Error("not found: " + start); return src.slice(a, src.indexOf("\n", a) + 1); };

let active = null;
class Node {
  constructor(tag) {
    this.tag = tag; this.attrs = {}; this.kids = []; this.on = {}; this.hidden = false; this.disabled = false; this.dataset = {}; this.parent = null; this.own = "";
    this.style = { setProperty() {} };
    const has = () => (this.className || "").split(" ").filter(Boolean);
    this.classList = { contains: c => has().includes(c), toggle: (c, on) => { const s = new Set(has()); on ? s.add(c) : s.delete(c); this.className = [...s].join(" "); } };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5)] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { this.on[type] = fn; }
  append(...kids) { for (const k of kids) { if (k instanceof Node) k.parent = this; this.kids.push(k); } }
  prepend(...kids) { for (const k of kids) k.parent = this; this.kids.unshift(...kids); }
  replaceChildren(...kids) { this.kids = []; this.append(...kids); }
  remove() { this.parent.kids = this.parent.kids.filter(k => k !== this); }
  get children() { return this.kids.filter(k => k instanceof Node); }
  get textContent() { return this.own + this.kids.map(k => (k instanceof Node ? k.textContent : String(k))).join(""); }
  set textContent(v) { this.own = String(v); this.kids = []; }
  all(pred, out = []) { if (pred(this)) out.push(this); for (const k of this.children) k.all(pred, out); return out; }
  is(sel) { return sel.startsWith(".") ? this.classList.contains(sel.slice(1)) : this.tag === sel; }
  closest(sel) { const any = sel.split(",").map(s => s.trim()); for (let n = this; n; n = n.parent) if (any.some(s => n.is(s))) return n; return null; }
  focus() { active = this; }
}
/** A click as the browser gives it: the node's own listener, then its parents'. */
const click = node => { if (node.disabled) return; let stop = false; const e = { target: node, stopPropagation() { stop = true; } }; for (let n = node; n && !stop; n = n.parent) if (n.on.click) n.on.click(e); };

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const host = new Node("div");
const devices = input.devices.map(d => ({ online: true, group: "room", ...d, state: { on: true, brightness: 80, ...d.state } }));
const log = { toasts: [], opened: [] };
const S = { data: { groups: input.groups, locked: input.locked || [], devices }, selected: null, targetName: input.targetName || "", tiles: new Map(), dragging: null };
const ctx = {
  S, Map, Set, Math, Object, String, Array, document: { createElement: tag => new Node(tag) },
  $: (sel, within) => (within ? within.all(n => n.is(sel))[0] : host), visible: () => devices, byId: id => devices.find(d => d.id === id),
  icon: () => new Node("svg"), bindSlider: el => el.addEventListener("click", e => e.stopPropagation()), setSlider() {}, glowColor: () => "#fff",
  makeTile: id => { const n = new Node("div"); n.setAttribute("data-id", id); return n; }, updateTile() {}, send() {}, toggleGroup() {}, toggleMyGroup() {},
  toast: t => log.toasts.push(t),
  openSheet: () => log.opened.push({ selected: S.selected, targetName: S.targetName }),
};
vm.createContext(ctx);
vm.runInContext([cut("function h(tag"), line("const fill = "), line("const isLocked = "), line("const unlocked = "), line("const groupIds = "),
  line("const myGroupIds = "), line("const myGroup = "), cut("function makeGroupCard("), cut("function renderMyGroups("), cut("function renderTiles(")].join("\n")
  + "\nthis.renderTiles = renderTiles;", ctx);
ctx.renderTiles();

const card = name => host.all(n => n.is(".group-card") && n.dataset.name === name)[0];
const heads = () => host.all(n => n.is(".section-open"));
if (input.click) {
  const [where, what] = input.click;
  if (where === "head") { click(heads()[what]); }
  else click(what === "card" ? card(where) : card(where).all(n => n.is("." + what))[0]);
}
if (input.redraw) ctx.renderTiles();

const out = { ...log, focus: active ? active.className : "", text: host.textContent, cards: {} };
for (const g of input.groups) {
  const c = card(g.name), open = c.all(n => n.is(".tile-open"))[0];
  out.cards[g.name] = {
    role: c.getAttribute("role"), name: c.getAttribute("aria-label"), classes: c.className,
    buttons: c.all(n => n.tag === "button").map(b => b.className), openTag: open.tag, openName: open.getAttribute("aria-label"),
    pressed: open.getAttribute("aria-pressed"), disabled: open.disabled,
  };
}
out.heads = heads().map(b => ({ inside: b.parent.tag, label: b.getAttribute("aria-label"), title: b.getAttribute("title"), text: b.textContent }));
out.headButtons = host.all(n => n.is(".section-head")).map(s => s.all(n => n.tag === "button").map(b => b.className));
console.log(JSON.stringify(out));
