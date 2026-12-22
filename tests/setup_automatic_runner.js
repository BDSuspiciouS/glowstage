"use strict";
/* Draws Setup -> Automatic (glowstage/ui/setup.js) with the sample data of glowstage/ui/mock.js and a very small stand-in for
   the page, for tests/test_setup_automatic.py. Reads one JSON case from stdin ({query, steps, jump}), prints one JSON answer:
   for each step what is in view and what sits in each group's fold. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const UI = path.join(__dirname, "..", "glowstage", "ui");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const search = input.query || "?mock";
globalThis.window = globalThis;
globalThis.location = { search, href: "http://localhost/" + search, origin: "http://localhost", pathname: "/" };
require(path.join(UI, "mock.js"));

const noop = () => {};
/** h() without a page; like app.js it flattens its kids one level only. */
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {}, parentElement: null };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = noop;
  n.classList = { contains: c => String(n.attrs.class || "").split(/\s+/).includes(c) };
  n.closest = sel => { for (let x = n; x; x = x.parentElement) if (x.tag === sel) return x; return null; };
  n.querySelector = () => null;
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else n.attrs[k] = v;
  }
  for (const k of kids.flat()) {
    if (k == null) continue;
    if (Array.isArray(k)) throw new Error("a list inside a list would be written as text: " + tag);
    if (typeof k === "object") k.parentElement = n;
    n.kids.push(k);
  }
  return n;
};

const body = { id: "settings-body" };
const S = { data: null, page: "setup", setupTab: "automatic", unfolded: new Set() };
const ctx = { S, h, call: async () => undefined, callRaw: async () => ({ ok: true }), callDone: async () => true, refresh: noop, toast: noop,
  icon: noop, openModal: noop, closeModal: noop, setTimeout: noop, pausedUntil: () => "tomorrow", pauseAutomatic: noop, resumeAutomatic: noop,
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")), $: sel => sel === "#settings-body" ? body : null,
  byId: id => S.data.devices.find(d => d.id === id), localStorage: { getItem: () => null, setItem: noop },
  JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(UI, "setup.js"), "utf8") + "\nthis.draw = automaticSection; this.open = unfoldTo;", ctx);

const words = s => (String(s).match(/\S+/g) || []).length;

/** The section read from the top: its headings, the marked rows in view and, for each group, what is in its fold. */
function read(sec) {
  const out = { words: 0, pause: false, paused: false, groups: [], folds: {}, notes: [] };
  let group = null;
  const walk = (n, fold) => {
    if (typeof n === "string") { if (!fold) out.words += words(n); return; }
    if (n.tag === "option") return;
    if (n.tag === "h4" && !fold) { group = { title: n.attrs.text, view: [], fold: "", folded: [] }; out.groups.push(group); }
    if (n.attrs.text === "Pause all of these for a while") out.pause = true;
    if (n.attrs.text === "Resume") out.paused = true;
    if (n.attrs["data-find"] && group) (fold ? group.folded : group.view).push(n.attrs["data-find"]);
    if (!fold && n.attrs.text) out.words += words(n.attrs.text);
    if (!fold && n.tag === "p" && n.attrs.text) out.notes.push(n.attrs.text);
    if (n.tag === "details") {
      const summary = n.kids.find(k => k.tag === "summary");
      const line = summary.kids.join("");
      out.folds[n.attrs["data-fold"]] = { line, open: n.attrs.open === "" };
      if (!fold && group && n.attrs["data-fold"].startsWith("auto:") && line.startsWith("More: ")) group.fold = line;
      if (!fold) out.words += words(line);
      for (const k of n.kids) if (k !== summary) walk(k, true);
      return;
    }
    for (const k of n.kids) walk(k, fold);
  };
  walk(sec, false);
  return out;
}

const find = (n, key) => typeof n !== "object" ? null : n.attrs["data-find"] === key ? n : n.kids.reduce((got, k) => got || find(k, key), null);
const has = (n, tags) => typeof n === "object" && (tags.includes(n.tag) || n.kids.some(k => has(k, tags)));

(async () => {
  let data = await window.pywebview.api.get_state();
  data = data.result || data;
  S.data = data;
  let sec = null;
  const seen = (input.steps || [{}]).map(step => {
    Object.assign(S, step.at || {});
    Object.assign(data.settings, step.settings || {});
    for (const [k, v] of Object.entries(step.data || {})) data[k] = v && typeof v === "object" && !Array.isArray(v) && data[k] ? { ...data[k], ...v } : v;
    sec = ctx.draw();
    sec.parentElement = body;
    sec.id = sec.attrs.id;
    return read(sec);
  });
  const out = { seen };
  if (input.jump) {                                          // (a jump: what is folded around the row opens, and stays open)
    out.jumps = input.jump.map(key => {
      sec = ctx.draw();
      sec.parentElement = body;
      const row = find(sec, key);
      if (!row) return { key, found: false };
      ctx.open(row);
      const around = [];
      for (let d = row.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) around.push(d);
      const open = around.every(d => d.open === true);
      for (const d of around) d.on.toggle({ target: d });
      const again = read(ctx.draw());
      return { key, found: true, open, folds: around.map(d => d.attrs["data-fold"]), control: has(row, ["input", "select", "button"]),
        heading: row.tag === "h4", stays: around.every(d => again.folds[d.attrs["data-fold"]].open) };
    });
  }
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
