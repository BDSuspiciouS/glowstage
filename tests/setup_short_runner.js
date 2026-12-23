"use strict";
/* Draws Setup's Automatic and App sections from the real glowstage/ui/setup.js with a very small stand-in for the page, for
   tests/test_setup_short.py: reads one JSON case from stdin ({which, state}), prints what is visible without opening a fold:
   its words, its controls, and where the marked rows sit. SETUP_SRC can name another copy of setup.js (to measure an old one). */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const file = process.env.SETUP_SRC || path.join(__dirname, "..", "glowstage", "ui", "setup.js");
const src = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");

/** h() without a page: a node is {tag, attrs, kids}; a string kid is text. */
const noop = () => {};
const h = (tag, attrs = {}, ...kids) => {
  const n = { tag, attrs: {}, kids: [], on: {} };
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = noop;
  n.querySelector = tag => n.kids.find(k => k && k.tag === tag) || null;   // (a child by its tag: a fold's summary)
  n.append = (...more) => { for (const k of more.flat(Infinity)) if (k != null && k !== false) n.kids.push(k); };
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.on[k.slice(2)] = v;
    else n.attrs[k] = v;
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.kids.push(k);
  return n;
};

const PRESETS = ["Focus", "Movie", "Party", "Sleep"].map(name => ({ name }));
const DEVICES = [["desk", "Desk strip", "room"], ["bulb", "Bulb", "room"], ["kb", "Keyboard", "pc"], ["ram", "Memory", "pc"]]
  .map(([id, name, group]) => ({ id, name, group, online: true, hidden: false }));
const BOARDS = [{ name: "MCHOSE GX87", locks: ["Caps Lock", "Num Lock"], keys: ["Insert", "Home"] }];

function data(on) {
  const settings = on ? {
    auto_game: "preset:Focus", auto_video: "screen", auto_call: "preset:Focus", auto_show: true, away_lights: "pc", idle_dim: 10, idle_dim_level: 20,
    battery_ease: true, battery_pause: true, battery_low: 15, attention: true, attention_glow: true, attention_color: "#ffb000",
    net_watch: true, net_watch_light: "desk", rain_watch: true, rain_watch_light: "desk", air_watch: true, air_watch_light: "desk",
    busy_light: "desk", busy_free: true, busy_call: true, auto_live: "preset:Focus",
    soft_flashes: true, colorblind_signals: true, auto_update: true, check_updates: true, hotkeys: true, hotkey_keys_glow: true,
    lock_keys: true, mic_mute_key: "insert", mic_mute_light: "desk", signal_keys: true, volume_keys: true, timer_keys: true, game_keys: true,
    close_to_tray: true, autostart: true,
  } : { theme: "dark", ui_zoom: 100, close_to_tray: true };
  return {
    settings, devices: DEVICES.map((d, i) => ({ ...d, kind: i < 2 ? "wled" : "openrgb", label: "Ready", zones: [], paired: true })), presets: PRESETS, groups: [], autoPaused: null, appLooks: [],
    battery: { present: true, text: "Plugged in: 64%" },
    attention: { programs: [{ name: "WhatsApp" }, { name: "Teams" }], groups: [] },
    netWatch: {}, rainWatch: {}, airWatch: {}, busy: {},
    soundAlerts: on ? { on: true, mic: "default", groups: [], listening: true, device: "Mic", kinds: [
      { key: "doorbell", label: "Doorbell", on: true, color: "#ffb000" }, { key: "smoke", label: "Smoke alarm", on: true, color: "#ff2a2a" }] } : {},
    clap: on ? { on: true, groups: [], hasRoom: true, listening: true, device: "Mic" } : {},
    obs: on ? { on: true, port: 4455, status: "connected", text: "Connected", scenes: ["Main", "Chat"], hasPassword: true } : {},
    lockKeys: { which: ["caps", "num"], keyboards: BOARDS }, micMute: { keys: [{ id: "insert", label: "Insert" }], keyboards: BOARDS },
    signalKeys: { keys: [{ id: "insert", label: "Insert" }], signals: [{ label: "Busy", setting: "signal_keys_busy", key: "" }], keyboards: BOARDS },
    volumeKeys: { keyboards: BOARDS }, timerKeys: { keyboards: BOARDS }, gameKeys: { keyboards: BOARDS }, hotkeyGlow: { keyboards: BOARDS, mods: "Ctrl+Alt+Shift" },
    drivers: [{ kind: "wled", title: "WLED", fields: [{ key: "host", label: "IP address", placeholder: "192.168.1.50" }] }],
    hubs: [{ id: "hue1", kind: "hue", name: "Hue bridge", online: true, lights: 3 }], stage: {}, locked: [],
    openrgb: { status: "connected", path: "C:/OpenRGB/OpenRGB.exe", autoLaunch: true, pawnio: true, install: { state: "idle" } },
    razer: { on, status: "connected", text: "Connected", lights: 1, types: ["keyboard"], kinds: [{ id: "keyboard", name: "Razer keyboards" }, { id: "mouse", name: "Razer mice" }] },
    steelseries: { on, types: ["mouse"], available: [{ id: "mouse", title: "Mouse" }], status: "connected", message: "Connected" },
    remote: { on, url: on ? "http://192.168.1.20:8765/r/abc" : "", api: on ? "http://192.168.1.20:8765/do" : "", key: "abc" },
    mqtt: { on, host: on ? "192.168.1.20" : "", port: 1883, status: "connected", text: "Connected", hasPassword: false },
    hotkeysTaken: [], updating: { canInstall: true }, service: { setup: true, running: false },
    about: { name: "Glowstage", version: "0.9.13", repo: "https://example.test", donate: [{ name: "Ko-fi", url: "https://example.test" }],
      commandLine: { prefix: "Glowstage.exe", rows: Array.from({ length: 12 }, (_, i) => ({ args: `--option-${i}`, text: `Does thing number ${i}` })) } },
  };
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const S = { data: data(input.state === "on"), settingsSig: "" };
const ctx = { S, h, call: async () => undefined, callRaw: async () => ({ ok: true }), callDone: async () => true, refresh: noop, toast: noop,
  icon: noop, openModal: noop, closeModal: noop, closeSettings: noop, openWizard: noop, openCheck: noop, openReport: noop, openKeys: noop, openHotkeys: noop, setTimeout: noop, copyText: async () => true,
  isMusicPreset: p => (p.effects || []).some(e => e.startsWith("music_")),
  pausedUntil: () => "tomorrow", pauseAutomatic: noop, resumeAutomatic: noop, anywhereKeys: () => Array.from({ length: 12 }, (_, i) => [`Ctrl+Alt+${i}`, `Does thing number ${i}`]), openSupport: noop,
  stripMeta: () => ({ warn: false, text: "" }), paintLock: noop, isLocked: () => false, byId: id => S.data.devices.find(d => d.id === id),
  clamp: (v, lo, hi) => Math.min(hi, Math.max(lo, v)), $: () => ({}), visible: () => S.data.devices, navigator: {},
  stageOf: () => ({ start: 0, end: 1, layer: "front" }), fixtureType: () => "strip",      // (stage.js: where a light is, on its line in Setup)
  UI_ZOOMS: [90, 100, 115, 130, 150], JSON, Object, Set, Map, Array, Number, String, Math, Date, Promise, console };
vm.createContext(ctx);
vm.runInContext(src + `
this.sections = { automaticSection, appSection, keyboardSection, lightsSection, hubsSection, addSection, openrgbSection, razerSection,
  steelseriesSection, phoneSection, mqttSection, backupSection };`, ctx);
let tree = ctx.sections[input.which]();
if (Array.isArray(tree)) tree = h("div", {}, tree.map(x => x.row));       // (the bridges' rows)

const words = s => (String(s).match(/\S+/g) || []).length;
const out = { words: 0, controls: 0, foldedControls: 0, folds: [], visible: [], folded: [], inside: [] };
const walk = (n, folded) => {
  if (typeof n === "string") { if (!folded) { out.words += words(n); if (input.dump) (out.texts = out.texts || []).push(n); } return; }
  if (!n || typeof n !== "object") return;
  if (n.attrs["data-find"]) (folded ? out.folded : out.visible).push(n.attrs["data-find"]);   // (where each marked row sits)
  if (n.tag === "option") return;                                  // (the choices of a menu are not read until it is opened)
  if (n.tag === "details") {
    const summary = n.kids.find(k => k && k.tag === "summary");
    const said = k => typeof k === "string" ? k : !k ? "" : (k.attrs.text || "") + k.kids.map(said).join("");   // (a row's line is its fold's)
    if (summary) { out.folds.push(said(summary)); walk(summary, folded); }
    for (const k of n.kids) if (k !== summary) walk(k, true);
    return;
  }
  if (n.tag === "input" || n.tag === "select" || n.tag === "button") { if (folded) out.foldedControls++; else out.controls++; }
  if (folded && input.dump && n.attrs && n.attrs.text) out.inside.push(n.attrs.text);      // (what is read once it is opened)
  if (!folded && n.attrs.text) { out.words += words(n.attrs.text); if (input.dump) (out.texts = out.texts || []).push(n.attrs.text); }
  for (const k of n.kids) walk(k, folded);
};
walk(tree, false);
console.log(JSON.stringify(out));
