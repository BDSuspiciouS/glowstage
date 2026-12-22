"use strict";
/* Opens and closes a light's panel (openSheet, keepInPlace and closeSheet in glowstage/ui/app.js) on a small stand-in for Home,
   for tests/test_panel_in_place.py: when the panel is open the page is narrower and every tile sits lower. Reads one JSON case
   from stdin, prints where the clicked thing is on screen before, with the panel open and after closing. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
function cut(start) {
  const a = src.indexOf(start);
  if (a < 0) throw new Error("not found: " + start);
  return src.slice(a, src.indexOf("\n}\n", a) + 3);
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const zoom = input.zoom || 1;
const sheet = { hidden: true, contains: () => false };
const page = { scrollTop: input.scroll || 0, contains: el => el.inPage, getBoundingClientRect: () => ({ top: 0, bottom: 860 }) };
// (a thing on Home: its height on the page with the panel closed and open; the screen shows it `zoom` times as big)
const thing = (closed, open, group) => ({ inPage: true, isConnected: true, focus() {}, closest: s => s === ".light-group" && group ? {} : null,
  getBoundingClientRect() { const top = ((sheet.hidden ? closed : open) - page.scrollTop) * zoom; return { top, bottom: top + 24 * zoom }; } });
const what = thing(input.closed, input.open, input.group !== false);
const other = thing(400, 640, true);
const body = { inPage: false, closest: () => null };
const document = { body, activeElement: input.focus === false ? body : what, querySelectorAll: () => [] };
const S = { selected: input.selected || null, sheetOpen: false, tab: input.tab || "color", tabWanted: input.tab || "color", tiles: new Map([["lamp", what], ["strip", other]]) };
// (where the last light left them; as in a browser, a tab that is hidden, or in a closed panel, keeps its place whatever you set)
const tab = (id, top) => ({ hidden: id !== (input.tab || "color"), contains: () => false, focus() {},
  get scrollTop() { return this.hidden || sheet.hidden ? null : top; }, set scrollTop(v) { if (!this.hidden && !sheet.hidden) top = v; } });
const tabs = { "#tab-color": tab("color", 90), "#tab-effects": tab("effects", 700), "#tab-native": tab("native", 40) };
const find = { value: "" }, close = { focus() { document.activeElement = close; }, closest: () => null };
const ctx = { S, document, uiZoom: () => zoom, visible: () => [{}], noLights() {}, render() { if (S.sheetOpen) ctx.syncTabs(); }, ownEffectsLight: () => ({}), sheetFrom: null,
  $: s => ({ "#sheet": sheet, ".main": page, "#fx-find-input": find, "#sheet-close": close, "#tabbtn-native": {}, ...tabs })[s] };
vm.createContext(ctx);
vm.runInContext(cut("function openSheet()") + cut("function keepInPlace(") + cut("function closeSheet()") + cut("function syncTabs()") + cut("function switchTab(")
  + "\nthis.openSheet = openSheet; this.closeSheet = closeSheet; this.syncTabs = syncTabs; this.switchTab = switchTab;", ctx);
const at = t => Math.round(t.getBoundingClientRect().top);
const out = { before: at(what), scrollBefore: page.scrollTop };
ctx.openSheet();
out.open = at(what); out.scrollOpen = page.scrollTop; out.tabs = {};
for (const id of input.visit || []) { ctx.switchTab(id); out.tabs[id] = tabs["#tab-" + id].scrollTop; }
if (input.browse) { tabs["#tab-" + S.tab].scrollTop = 300; ctx.render(); const at = S.tab; ctx.switchTab("color"); ctx.switchTab(at); out.browsed = tabs["#tab-" + at].scrollTop; }
if (input.then) { ctx.S.selected = [input.then]; out.thenOpen = at(other); }
if (input.scrollTo != null) page.scrollTop = input.scrollTo;
ctx.closeSheet();
out.after = at(what); out.scrollAfter = page.scrollTop; out.thenAfter = at(other);
console.log(JSON.stringify(out));
