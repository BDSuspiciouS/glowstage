"use strict";
/* Runs the Setup dot's words (setupNeeds), the sidebar's names (renderChrome) and the click's landing (landOnSetupNeed) of
   app.js against a small stand-in for the page, for tests/test_clear_words.py. Reads one JSON case from stdin, prints one JSON answer. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const app = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8").replace(/\r\n/g, "\n");
const a = app.indexOf("function renderChrome()"), b = app.indexOf("/* ============================== how a light looks");
if (a < 0 || b < 0) throw new Error("renderChrome not found");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const els = {};
const fake = id => ({
  id, hidden: false, textContent: "", title: "", attrs: {}, dataset: {},
  setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
});
const $ = sel => els[sel] || (els[sel] = fake(sel.replace("#", "")));
$("#nav-badge").parentElement = fake("setup-button");
$("#nav-live").parentElement = fake("show-button");
const landed = [], tabs = [];
const pairButtons = (input.buttons || []).map(label => ({ getAttribute: () => label, matches: () => true, closest: () => null, label }));
const body = {
  querySelectorAll: () => pairButtons,
  querySelector: sel => (input.service_row && sel === "[data-service]") ? { matches: () => false, closest: () => null, service: true } : null,
};
els["#settings-body"] = body;
const ctx = {
  S: { page: "home", data: { devices: [], hubs: [], ...input.data } },
  $, document: { querySelectorAll: () => [] },
  driverOf: kind => ({ title: "Hue bridge" }),
  showSetupTab: id => { tabs.push(id); return true; },
  landOn: (el, control) => { landed.push({ service: !!el.service, label: el.label || null, control: control ? control.label || null : null }); return true; },
  console, JSON, Array, Object,
};
vm.createContext(ctx);
vm.runInContext(app.slice(a, b) + "\nthis.renderChrome = renderChrome; this.setupNeeds = setupNeeds; this.landOnSetupNeed = landOnSetupNeed;", ctx);

ctx.renderChrome();
const need = ctx.setupNeeds();
const out = {
  need: need && need.text,
  tabNeeds: need && need.tabs,
  badgeHidden: els["#nav-badge"].hidden, badgeLabel: els["#nav-badge"].attrs["aria-label"], badgeTitle: els["#nav-badge"].title,
  setupName: els["#nav-badge"].parentElement.attrs["aria-label"],
  liveHidden: els["#nav-live"].hidden, liveLabel: els["#nav-live"].attrs["aria-label"], liveTitle: els["#nav-live"].title,
  showName: els["#nav-live"].parentElement.attrs["aria-label"],
};
ctx.landOnSetupNeed(need);
out.tabs = tabs; out.landed = landed;
console.log(JSON.stringify(out));
