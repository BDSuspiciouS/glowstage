"use strict";

/* ============================== helpers ============================== */

const $ = (sel, root = document) => root.querySelector(sel);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function h(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  if (tag === "input" && node.type === "checkbox" && node.classList.contains("switch")) node.setAttribute("role", "switch");   // (a switch, for screen readers)
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) node.append(kid);      // (a list inside a list would show as "[object HTMLDivElement]")
  return node;
}

/** Replaces a node's children, skipping empty (null/false) entries. */
/** Sets a text only when it is another one: a live region (role="status") is read out again at every write, even of the same words, and the pages are drawn a few times a second. */
function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
const fill = (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false));

function hexToRgb(hex) {
  let s = String(hex || "").trim().replace("#", "");
  if (s.length === 3) s = [...s].map(c => c + c).join("");
  if (!/^[0-9a-f]{6}$/i.test(s)) return null;
  return [0, 2, 4].map(i => parseInt(s.slice(i, i + 2), 16));
}
const rgbToHex = c => "#" + c.map(v => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, "0")).join("");

function hsvToRgb(hh, s, v) {
  hh = ((hh % 1) + 1) % 1;
  const i = Math.floor(hh * 6), f = hh * 6 - i;
  const p = v * (1 - s), q = v * (1 - f * s), t = v * (1 - (1 - f) * s);
  const [r, g, b] = [[v, t, p], [q, v, p], [p, v, t], [p, q, v], [t, p, v], [v, p, q]][i % 6];
  return [r * 255, g * 255, b * 255].map(Math.round);
}
function rgbToHsv([r, g, b]) {
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  let hh = 0;
  if (d) {
    if (mx === r) hh = ((g - b) / d) % 6;
    else if (mx === g) hh = (b - r) / d + 2;
    else hh = (r - g) / d + 4;
    hh /= 6;
  }
  return [(hh + 1) % 1, mx ? d / mx : 0, mx];
}
function kelvinToRgb(k) {
  const t = clamp(k, 1000, 40000) / 100;
  let r, g, b;
  if (t <= 66) {
    r = 255;
    g = 99.4708025861 * Math.log(t) - 161.1195681661;
    b = t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  } else {
    r = 329.698727446 * Math.pow(t - 60, -0.1332047592);
    g = 288.1221695283 * Math.pow(t - 60, -0.0755148492);
    b = 255;
  }
  return [r, g, b].map(v => Math.trunc(clamp(v, 0, 255)));   // cut off, like glowstage/colors.py
}
const lerp = (a, b, t) => a.map((v, i) => v + (b[i] - v) * clamp(t, 0, 1));
const scaleRgb = (c, f) => c.map(v => v * f);

/** Calls fn at most every `ms`, always delivering the latest arguments. */
function throttle(fn, ms) {
  let last = 0, timer = null, args = null;
  return (...a) => {
    args = a;
    const wait = ms - (Date.now() - last);
    if (wait <= 0 && !timer) { last = Date.now(); fn(...args); }
    else if (!timer) timer = setTimeout(() => { timer = null; last = Date.now(); fn(...args); }, Math.max(wait, 0));
  };
}

/* ============================== backend ============================== */

/* Every call gets an answer within CALL_TIMEOUT: a call that never comes back (the app busy, the
   window reloading) must not leave the page waiting forever. Pairing and adding lights wait on
   the light itself, so they get longer. */
const CALL_TIMEOUT = 15000;
const SLOW_CALLS = { pair: 60000, pair_nanoleaf: 60000, add_device: 45000, search: 45000,
  export_settings: 3600000, pick_settings_file: 3600000, pick_picture: 3600000,
  restart_service: 120000 };      // (waits for Windows' approval and for the restart)   // (these wait for you in a file dialog)
async function callRaw(method, ...args) {
  let timer;
  try {
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api[method]) return { ok: false, error: "Glowstage is still starting" };
    const late = new Promise(res => {
      timer = setTimeout(() => res({ ok: false, timeout: true, error: "Glowstage took too long to answer" }),
        SLOW_CALLS[method] || CALL_TIMEOUT);
    });
    return await Promise.race([api[method](...args), late]);
  } catch (e) {
    return { ok: false, error: String(e && e.message || e) };
  } finally {
    clearTimeout(timer);
  }
}
async function call(method, ...args) {
  const r = await callRaw(method, ...args);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return undefined; }
  return r.result;
}
/** Like call(), but says whether it worked (true/false), whatever the call returns: success toasts and Undo only follow a true. */
async function callDone(method, ...args) {
  const r = await callRaw(method, ...args);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return false; }
  return true;
}

/* ============================== state ============================== */

const S = {
  data: null,
  page: "home",            // home | presets | show | setup
  sheetOpen: false,        // the color & effects panel on the right
  selected: null,          // null = all lights, otherwise an array of device ids
  tab: "color",            // the panel's tab that shows
  tabWanted: "color",      // the tab you chose last: it shows again for the next light that has it
  tabFor: null,            // the selection S.tab was last picked for
  arrange: false,          // the stage is in Arrange mode
  dragging: null,          // which slider is being dragged
  quietUntil: 0,           // ignore polls right after local edits so sliders don't jump back
  native: {},              // device id -> {effects, palettes}
  nativeBuiltFor: "",
  tiles: new Map(),
  groups: null,            // the PC and room sections on Home
  mine: null,              // "Your groups" on Home (your own groups' cards)
  targetName: "",          // the panel's title when it shows one of your groups
  settingsSig: "",
  fxBuilt: "",
  fxQuery: "",            // the Effects tab's "Find a look" text
  fxUsed: null,           // ... and its "Used last" looks as they were when the tab opened ({key, ids})
  fxBar: null,            // ... and the bar with the look that is on ({name, speed}), null without one
  nativeShow: false,      // the Built-in effects tab has just opened: the effect that is on scrolls into view
  upcoming: null,          // "Coming up" on Home: the list (upcoming.py), null until it was asked for
  upcomingRev: -1,         // the revision it was asked for at
  upcomingFor: "",         // the schedule it was asked for (JSON)
  upcomingBusy: null,
  upcomingAgain: false,
  upcomingTimer: 0,
};

const visible = () => (S.data ? S.data.devices.filter(d => !d.hidden) : []);
const byId = id => S.data && S.data.devices.find(d => d.id === id);
const targetIds = () => (S.selected ? S.selected.filter(byId) : visible().map(d => d.id));
const primary = () => byId(targetIds()[0]);

/** "1 light", "3 lights", "0 lights". */
const nLights = n => `${n} ${n === 1 ? "light" : "lights"}`;
/** Said where a control would change lights and there are none (a first start, or a search that found nothing): what is missing, and where to go. */
function noLights() {
  toast("There are no lights to change yet. Find lights in Setup.", false, { label: "Setup", run: () => go("setup") });
}
/** What the empty Home and Light show say: what is missing and the next step. pc: OpenRGB isn't installed, so the lights inside the PC can't show up. */
function noLightsText(openrgb) {
  const pc = !(openrgb && openrgb.path);
  return { pc, text: "Check that your lights are on and on the same Wi-Fi or network."
    + (pc ? " Lights inside your PC need OpenRGB." : "") };
}
function renderNoLights(box) {
  const say = noLightsText(S.data.openrgb);
  box.querySelector(".empty-text").textContent = say.text;
  // (with no light at all, Home's start screen has the PC row: no second button for it; only hidden lights keep both)
  box.querySelector(".empty-pc").hidden = !say.pc || !S.data.devices.length;
}

/* The start screen: Home when the app knows no light at all (#home-start in index.html). */

/** What the "RGB inside your PC" row says, from what the app knows about OpenRGB. */
function startPcLine(openrgb) {
  const o = openrgb || {}, state = (o.install || {}).state;
  const also = " Razer and SteelSeries gear has its own switches in the same place.";
  if (state === "downloading" || state === "unpacking") return "Getting OpenRGB…" + also;
  if (o.status === "connected") return "OpenRGB is running but hasn't found anything in your PC yet." + also;
  if (!o.path) return "Needs OpenRGB, which Glowstage can get for you." + also;
  return (o.message || "OpenRGB isn't running.").replace(/[^.…!?]$/, "$&.") + also;
}

/* The app doesn't say when a search by hand is done (it takes a few seconds, ten at most): the button shows it looking that
   long, and then says what came of it. A light that is found takes the start screen away by itself. */
const FIND_MS = 10000;
let findState = "", findTimer = 0;      // "" | "looking" | "none"

function paintFind() {
  const b = $("#start-find"), looking = findState === "looking";
  setText(b, looking ? "Looking…" : findState === "none" ? "Search again" : "Find lights");
  b.setAttribute("aria-disabled", String(looking));       // (not `disabled`: the keyboard stays on it)
  const line = $("#start-find-status");
  setText(line, looking ? "Looking for lights on your network…"
    : findState === "none" ? "No lights found. Check that they are on and on the same Wi-Fi or network as this PC, then search again." : "");
  line.classList.toggle("scanning", looking);
}

function findDone(state) {
  clearTimeout(findTimer);
  findState = state;
  if (S.data && !S.data.devices.length) paintFind();
}

async function findLights() {
  if (findState === "looking") return;
  findDone("looking");
  if (!await callDone("search")) return findDone("");
  findTimer = setTimeout(() => findDone("none"), FIND_MS);
}

/** A bridge or hub that was found and waits to be paired has no lights yet: its own row, first. */
function paintStartPair() {
  const hubs = (S.data.hubs || []).filter(x => x.paired === false);
  const host = $("#start-pair"), sig = JSON.stringify(hubs.map(x => [x.id, x.name, x.kind]));
  if (host.dataset.sig === sig) return;                   // (drawn again only when it changes: the focus stays)
  host.dataset.sig = sig;
  fill(host, hubs.map(hub => {
    const name = hub.name || ((S.data.drivers || []).find(x => x.kind === hub.kind) || {}).title || hub.kind;
    return h("div", { class: "conn-row game-row" },
      h("div", { class: "game-main" },
        h("h2", { text: `${name} needs pairing` }),
        h("p", { class: "hint", text: "It was found. Its lights show up once it is paired." })),
      h("button", { class: "btn btn-primary", type: "button", text: "Pair", "aria-label": `Pair ${name}`, onclick: () => openPairDialog(hub) }));
  }));
}

function renderStart() {
  const none = !S.data.devices.length;
  const box = $("#home-empty");
  $("#home-start").hidden = !none;
  box.classList.toggle("is-start", none);
  box.querySelector(".empty-actions").hidden = none;
  if (!none) return findDone("");
  box.querySelector(".empty-text").textContent = "Glowstage keeps looking by itself. Pick what fits your lights.";
  setText($("#start-pc-line"), startPcLine(S.data.openrgb));
  paintStartPair();
  paintFind();
}

/** Setup → Lights → Add by address, its form open and the keyboard in the address field. */
function addByAddress() {
  goToSection("add-section");
  setTimeout(() => {
    const field = document.querySelector("#add-section .form-grid input, #add-section .form-grid select:not([aria-label=Brand])")
      || document.querySelector("#add-section select");
    if (field) landOn(field, field);
  }, 120);
}

/** The line under "Your lights": how many are on ("1 of 1 light on"); nothing without lights. */
function homeCount(on, total, left, show) {
  if (!total) return "";
  return `${on} of ${total} ${total === 1 ? "light" : "lights"} on${left ? ` · ${left} left alone` : ""}${show ? " · light show running" : ""}`;
}

/* Lights you leave alone: "all lights", groups, presets and everything automatic skip them; only
   their own controls (named: true below) and their row on the phone change them. The app decides
   it for real; the window only keeps its own picture of a change true. */
const isLocked = id => !!(S.data && (S.data.locked || []).includes(id));
const unlocked = ids => ids.filter(id => !isLocked(id));

const senders = new Map();
/** Change lights. named: these are lights you picked yourself (a tile, its panel, a command that names one), not "all lights" or a group. */
function send(ids, patch, key, named = false) {
  const list = ids || visible().map(d => d.id);
  for (const id of (named ? list : unlocked(list))) { const d = byId(id); if (d) Object.assign(d.state, patch); }
  S.quietUntil = Date.now() + 900;
  if (!senders.has(key)) senders.set(key, throttle((i, p, n) => call("update", i, p, n), 70));
  senders.get(key)(ids, patch, named);
  render();
}
const sendTargets = (patch, key) => send(S.selected ? targetIds() : null, patch, key, !!S.selected);

/* One state request at a time: the next waits for the last (a forced one right after it). The app
   sends everything only when something changed since the revision we have, otherwise just the
   parts that keep changing (the show, downloads). */
let refreshing = null, refreshAgain = false;
async function refresh(force = false) {
  if (refreshing) { refreshAgain = refreshAgain || force; return refreshing; }
  refreshing = (async () => {
    const since = !force && S.data ? S.data.revision : null;
    const r = await callRaw("get_state", since);
    if (!r || r.ok === false) return;           // keep showing the last state; the next poll tries again
    const d = r.result;
    if (!force && (S.dragging || Date.now() < S.quietUntil)) return;
    if (d.same && S.data) {
      delete d.same;
      Object.assign(S.data, d);
    } else {
      delete d.same;
      S.data = d;
    }
    if (S.selected) {
      S.selected = S.selected.filter(id => S.data.devices.some(x => x.id === id && !x.hidden));
      if (!S.selected.length) S.selected = null;
    }
    render();
    maybeTour();
  })();
  try { await refreshing; } finally {
    refreshing = null;
    if (refreshAgain) { refreshAgain = false; refresh(true); }
  }
}

async function pollState() {
  try { await refresh(); } finally { setTimeout(pollState, document.hidden ? 4000 : 1000); }
}

const SVG_NS = "http://www.w3.org/2000/svg";
function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg"), use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

/* ============================== pages ============================== */

function go(page) {
  if (typeof closeActionMenu === "function") closeActionMenu(false);      // (a menu belongs to the page it was opened on)
  if (page !== S.page) S.gamesFirst = null;                // (Setup → Games puts its games in order again on each visit)
  if (page !== S.page) S.autoFirst = null;                 // (and Setup → Automatic picks what is in view again)
  if (page !== S.page) S.keysFirst = null;                 // (and so does Setup → Keyboard)
  if (page !== S.page) { S.appFirst = null; S.updateLook = ""; }   // (so does Setup → App, and an old answer about updates goes)
  if (page !== S.page) S.schedFirst = null;                // (and Setup → Schedule its times)
  if (page !== S.page) S.schedParts = null;                // (and which of its parts are in view)
  if (page !== S.page) S.connFirst = null;                 // (and Setup → Lights orders its connections again)
  S.page = page;
  for (const id of ["home", "presets", "show", "setup"]) $(`#page-${id}`).hidden = id !== page;
  if (page !== "show") S.arrange = false;
  $(".main").scrollTop = 0;
  if (page === "setup") S.settingsSig = "";
  if (page === "home") S.quickOrder = null;   // (Home's presets: the ones used last first, as of now)
  render();
  if (page === "home") loadUpcoming();         // (Home is shown: what is coming up is asked for, then once a minute: start())
}

/* ---- the look of the window: Setup > App > "Look of the window" (dark, light or like Windows) ----
   style.css holds the colors as variables and the light ones sit under [data-theme="light"] (and under
   "system" while Windows is light, with prefers-color-scheme). The page already has its look from the
   first paint (the little script in index.html reads ?theme= from the address Glowstage opened it
   with); this only follows a change, and keeps that address current so a reload of the page keeps it. */
function applyTheme(setting) {
  const t = setting === "light" || setting === "system" ? setting : "dark";
  const root = document.documentElement;
  if (root.getAttribute("data-theme") !== t) root.setAttribute("data-theme", t);
  try { localStorage.setItem("glowstage.theme", t); }   // (read back before the first paint next time: index.html)
  catch (e) { /* no storage: the next start shows the dark look for a moment, then this one */ }
}

/* "Color-blind friendly signals" (Setup > App): the window's own green and red status colors turn blue and
   orange (the class "cb" on the body, style.css). Nothing in the window is shown by color alone, setting or not. */
function applyColorBlind(on) {
  document.body.classList.toggle("cb", !!on);
}

/* ---- "Text and control size" (Setup > App): 90%, 100%, 115%, 130% or 150% of the whole window ----
   The page already has its size from the first paint (the little script in index.html puts data-zoom on <html>,
   like the look of the window above, and style.css turns it into CSS "zoom" on the body). This follows a change,
   and keeps the size in this window's storage so the next start paints it at once.

   What the browser says about sizes once "zoom" is on (WebView2 is Chromium, whose standard "zoom" this is):
   getBoundingClientRect() and the pointer's clientX / clientY are on the screen's scale (as the user sees it),
   but offsetWidth, clientWidth, clientHeight and the pixels the page draws with are on the page's own scale
   (before zoom). So a ratio of two screen numbers needs nothing (a slider, the color wheel), a screen
   position that becomes a page position is divided by uiZoom() (the stage), and a page size that is
   compared with a screen position is multiplied by it (Setup's section index). */
const UI_ZOOMS = [90, 100, 115, 130, 150];

/** How much bigger the window is drawn now: 1 for 100%, 1.5 for 150%. */
function uiZoom() {
  const z = Number(document.documentElement.getAttribute("data-zoom"));
  return UI_ZOOMS.includes(z) ? z / 100 : 1;
}

function applyZoom(setting) {
  const z = UI_ZOOMS.includes(Number(setting)) ? Number(setting) : 100;
  const root = document.documentElement;
  if (root.getAttribute("data-zoom") !== String(z)) {
    root.setAttribute("data-zoom", String(z));
    fitWindow();                                             // (the window is as wide as fewer page pixels now: index.html)
  }
  try { localStorage.setItem("glowstage.zoom", String(z)); }   // (read back before the first paint next time: index.html)
  catch (e) { /* no storage: the next start shows 100% for a moment, then this size */ }
}

/** Ctrl+= and Ctrl+- (also Ctrl+ the plus and minus of the number pad) step through the sizes, Ctrl+0 is 100% again. */
async function stepZoom(dir) {
  if (!S.data) return;
  const was = Number((S.data.settings || {}).ui_zoom) || 100;
  const at = Math.max(0, UI_ZOOMS.indexOf(was));
  const to = dir === 0 ? 100 : UI_ZOOMS[clamp(at + dir, 0, UI_ZOOMS.length - 1)];
  if (to === was) { toast(dir > 0 ? "Already at the biggest size: 150%" : dir < 0 ? "Already at the smallest size: 90%" : "Text and control size: 100%"); return; }
  S.data.settings.ui_zoom = to;
  applyZoom(to);
  const r = await callRaw("set_setting", "ui_zoom", to);
  if (!r || r.ok === false) {
    S.data.settings.ui_zoom = was;
    applyZoom(was);
    toast((r && r.error) || "Couldn't save that", true);
    return;
  }
  toast(`Text and control size: ${to}%`);
  S.settingsSig = "";
  refresh(true);
}

function bindZoomKeys() {
  document.addEventListener("keydown", e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.defaultPrevented) return;      // (Ctrl+K is the search box; nothing else in the window takes Ctrl with these keys)
    const dir = e.key === "=" || e.key === "+" ? 1 : e.key === "-" || e.key === "_" ? -1 : e.key === "0" ? 0 : null;
    if (dir === null) return;
    if (e.target.closest && e.target.closest(".hk-key.is-capturing")) return;     // (Setup > Change keys is listening for a combination: these keys are for it)
    e.preventDefault();                                   // (the browser's own page zoom stays out of it: this one keeps the layout in step)
    if (e.repeat) return;
    stepZoom(dir);
  }, true);
}

function render() {
  if (!S.data) return;
  applyTheme(S.data.settings && S.data.settings.theme);
  applyZoom(S.data.settings && S.data.settings.ui_zoom);
  applyColorBlind(S.data.settings && S.data.settings.colorblind_signals);
  const p = primary();
  document.documentElement.style.setProperty("--tint", p && hexToRgb(p.state.color) ? p.state.color : "#8a6bff");
  renderChrome();
  genreArrived(S.data.genreAi);
  if (S.page === "home") renderHome();
  else if (S.page === "presets") renderPresetPage();
  else if (S.page === "show") { renderShow(); renderStage(); }
  else if (S.page === "setup") renderSettings();
  if (S.sheetOpen) {
    syncTabs();
    renderTarget();
    if (S.tab === "color") renderColor();
    else if (S.tab === "effects") renderEffects();
    else renderNative();
  }
  if (S.wiz && S.wiz.open) renderWizard();
}

/* ============================== support and updates ============================== */

function openSupport() {
  const about = (S.data && S.data.about) || {};
  const links = about.donate || [];
  const give = l => h("button", { class: "btn btn-support support-link", type: "button",
    onclick: () => { call("open_link", l.url); call("support_answer", "done"); S.supportClosed = true; renderHomeNotes(); } },
    icon("heart"), l.name);
  const share = async () => {
    const url = about.repo + "/releases";
    try { await navigator.clipboard.writeText(url); toast("Download link copied"); } catch { toast(url); }
  };
  openModal({
    title: "Support Glowstage",
    body: [
      h("p", { class: "support-lead", text: "Glowstage is free, has no ads and collects nothing about you." }),
      h("p", { class: "hint", text: "A donation keeps it going." }),
      links.length ? h("div", { class: "support-links" }, links.map(give)) : null,
      h("div", { class: "support-free" },
        h("span", { class: "muted", text: "Free ways to help:" }),
        about.repo ? h("button", { class: "link-btn", type: "button", text: "Star it on GitHub", onclick: () => call("open_link", about.repo) }) : null,
        about.repo ? h("button", { class: "link-btn", type: "button", text: "Share the download link", onclick: share }) : null,
        about.repo ? h("button", { class: "link-btn", type: "button", text: "Report a bug or idea",
          onclick: () => call("open_link", about.repo + "/issues/new/choose") }) : null),
    ],
    ok: "Close",
    onOk: async () => true,
    cancel: false,
  });
}

const dismissedUpdate = () => { try { return localStorage.getItem("glowstage.update.dismissed") || ""; } catch { return ""; } };

/* Notes at the top of Home: a new version is out; once in a while, the support card. */
const AUTO_NOTES = {
  live: { icon: "spark", title: "You're live", text: "Your lights changed for it by themselves and go back when you stop." },
  call: { icon: "spark", title: "You're on a call", text: "Your lights changed for it by themselves and go back when the call ends." },
  cs2: { icon: "spark", title: "Counter-Strike 2 is on", text: "Your lights play along with the match and go back when you leave it." },
  lol: { icon: "spark", title: "League of Legends is on", text: "Your lights play along with the match and go back when you leave it." },
  dota: { icon: "spark", title: "Dota 2 is on", text: "Your lights play along with the match and go back when you leave it." },
  rl: { icon: "spark", title: "Rocket League is on", text: "Your lights play along with the match and go back when you leave it." },
  elite: { icon: "spark", title: "Elite Dangerous is on", text: "Your lights play along with your ship and go back when you close the game." },
  racing: { icon: "spark", title: "A racing game is on", text: "Your lights are the rev lights while you race and go back when you leave the race." },
  wt: { icon: "spark", title: "War Thunder is on", text: "Your lights play along while you fly or drive and go back when you close the game." },
  game: { icon: "spark", title: "A game is full screen", text: "Your lights changed for it by themselves and go back when you leave the game." },
  video: { icon: "spark", title: "A video is full screen", text: "Your lights changed for it by themselves and go back when the video closes." },
  music: { icon: "show", title: "Music is playing", text: "The light show started by itself. Your lights go back 30 seconds after the music stops." },
};

/* Home: lights that haven't answered for a minute, with what to try. Counted from when this window last saw them answer. */
const OFFLINE_TIPS = {
  wled: "Check it has power and is on the same Wi-Fi. If its address changed, Find new lights in Setup finds it again.",
  nanoleaf: "Check it has power. If it was reset, pair it again in Setup.",
  openrgb: "OpenRGB may have stopped: restart it in Setup \u2192 PC lighting.",
  steelseries: "Check that SteelSeries GG is running. Glowstage connects to it by itself.",
  hue: "Check the bridge has power and is on your network.",
  asrock_gpu: "Unplug and plug it back in, or restart Glowstage.",
  qmk: "Unplug and plug it back in, or restart Glowstage.",
  razer: "Start Razer Synapse (with Chroma Connect), or tick only the Razer devices you have in Setup \u2192 Razer devices.",
};
const offlineTip = d => OFFLINE_TIPS[d.kind]
  || ((driverOf(d.kind) || {}).hub ? OFFLINE_TIPS.hue : "Check it has power and is on your network.");

function offlineLights() {
  const now = Date.now(), after = (S.data.offlineAfter ?? 60) * 1000;
  S.offSince = S.offSince || {};
  const gone = [];
  for (const d of visible()) {
    if (d.online || d.paired === false) { delete S.offSince[d.id]; continue; }   // answering, or waiting to be paired
    if (!(d.id in S.offSince)) S.offSince[d.id] = now - (S.data.offlineAge || 0) * 1000;
    if (now - S.offSince[d.id] >= after) gone.push(d);
  }
  return gone;
}

function offlineNote(gone) {
  const many = gone.length > 1;
  const check = async () => {
    S.offChecking = true; renderHomeNotes();
    try { await call("retry_lights"); } finally { S.offChecking = false; }
    refresh(true);
  };
  return h("div", { class: "note card note-offline", role: "status" },
    h("span", { class: "note-icon" }, icon("power")),
    h("div", { class: "note-text" },
      h("strong", { role: "heading", "aria-level": "2", text: many ? `${gone.length} lights aren't answering` : `${gone[0].name} isn't answering` }),
      h("ul", { class: "off-list" }, gone.map(d => h("li", {},
        h("span", { class: "new-title", text: many ? `${d.name}: ${d.error || "Offline"}` : d.error || "Offline" }),
        h("span", { class: "muted", text: offlineTip(d) }))))),
    h("div", { class: "note-actions" },
      h("button", { class: "btn btn-primary", type: "button", text: S.offChecking ? "Checking\u2026" : "Try again",
        disabled: S.offChecking, onclick: check }),
      h("button", { class: "btn", type: "button", text: "Setup", onclick: () => showNew("setup:lights") }),
      h("button", { class: "btn btn-quiet", type: "button", text: "Close", "aria-label": "Close this note",
        onclick: () => { S.offClosed = gone.map(d => d.id).join("|"); renderHomeNotes(); } })));
}

/* Home: a light that keeps dropping off and coming back (3 times or more in 24 hours, counted by the app: drops.py).
   It works right now, so the note is quiet: no warning color. The advice is the same words as Check my setup
   (DROP_TIPS in setup_check.py; a test keeps them equal). */
const DROP_FIXED = "give it a fixed address in your router (a DHCP reservation)";
const DROP_SIGNAL = `Check the Wi-Fi signal where it sits: move it or your router closer. Also ${DROP_FIXED}.`;
const DROP_USB = "Try another USB port on the PC, one on the PC itself and not on a hub.";
const DROP_TIPS = {
  wled: `Switch off WiFi sleep in its WiFi settings, keep it on 2.4 GHz and near the router, and ${DROP_FIXED}.`,
  hue: "Put the Hue bridge on a network cable instead of Wi-Fi, and check its Zigbee channel doesn't clash with your Wi-Fi channel. "
    + "Also give the bridge a fixed address in your router (a DHCP reservation).",
  govee: DROP_SIGNAL, lifx: DROP_SIGNAL, wiz: DROP_SIGNAL, yeelight: DROP_SIGNAL, shelly: DROP_SIGNAL,
  twinkly: DROP_SIGNAL, magichome: DROP_SIGNAL,
  openrgb: DROP_USB + " Check that OpenRGB keeps running.",
  qmk: DROP_USB, razer: DROP_USB, steelseries: DROP_USB,
  asrock_gpu: "Restart Glowstage. If it keeps happening, restart your PC.",
  network: DROP_SIGNAL,
};
const dropTip = d => DROP_TIPS[d.kind] || DROP_TIPS.network;
const dropWhen = d => d.drops.today ? "today" : "in the last 24 hours";
const dropLine = d => `${d.name}: dropped ${d.drops.count} times ${dropWhen(d)}, last at ${clockTime(d.drops.last)}`;

/** The lights that dropped 3 times or more in 24 hours (the app only sends `drops` from 3); `until` is when the oldest drops have aged out. */
function droppingLights() {
  const now = Date.now() / 1000;
  return visible().filter(d => d.drops && d.drops.until > now);
}

function openDropAdvice(lights) {
  openModal({
    title: lights.length > 1 ? "Lights that keep dropping off" : `${lights[0].name} keeps dropping off`,
    body: h("div", {},
      h("p", { class: "hint", text: `${lights.length > 1 ? "These lights" : "This light"} stopped answering three or more times in the last 24 hours; nothing is saved or sent.` }),
      h("ul", { class: "off-list", role: "list", "aria-label": "Lights that drop off" }, lights.map(d => h("li", {},
        h("span", { class: "new-title", text: dropLine(d) }),
        h("span", { class: "muted", text: dropTip(d) }))))),
    ok: "Check my setup", cancel: true, cancelText: "Close",
    onOk: () => { setTimeout(() => { if (typeof openCheck === "function") { go("setup"); openCheck(); } }, 0); return true; },
  });
}

function dropsNote(lights) {
  const many = lights.length > 1;
  return h("div", { class: "note card note-drops", role: "status" },
    h("span", { class: "note-icon" }, icon("strip")),
    h("div", { class: "note-text" },
      h("strong", { role: "heading", "aria-level": "2", text: many ? `${lights.length} lights keep dropping off` : `${lights[0].name} keeps dropping off` }),
      many ? h("ul", { class: "off-list", role: "list" }, lights.map(d => h("li", {}, h("span", { class: "muted", text: dropLine(d) }))))
        : h("span", { class: "muted", text: `Dropped ${lights[0].drops.count} times ${dropWhen(lights[0])}, last at ${clockTime(lights[0].drops.last)}. This can make the light show stutter.` })),
    h("div", { class: "note-actions" },
      h("button", { class: "btn", type: "button", text: "What to do",
        "aria-label": many ? "What to do about the lights that keep dropping off" : `What to do about ${lights[0].name} dropping off`,
        onclick: () => openDropAdvice(lights) }),
      h("button", { class: "btn btn-quiet", type: "button", text: "Close", "aria-label": "Close this note",
        onclick: () => { S.dropsClosed = lights.map(d => d.id).join("|"); renderHomeNotes(); } })));
}

/* Glowstage started again by itself (its window froze, or it crashed): one quiet note on Home, until it is dismissed. */
const STARTED_AGAIN = { frozen: "stopped responding", crash: "closed unexpectedly" };
function startedAgainText(info) {
  const what = STARTED_AGAIN[info && info.kind];
  if (!what) return "";
  return `Glowstage ${what}${info.at ? " at " + clockTime(info.at) : ""} and started again.`;
}
function startedAgainNote(info) {
  const text = startedAgainText(info);
  if (!text) return null;
  return h("div", { class: "note card", role: "status" },
    h("span", { class: "note-icon" }, icon("spark")),
    h("div", { class: "note-text" }, h("strong", { text })),
    h("div", { class: "note-actions" },
      h("button", { class: "btn", type: "button", text: "Report a problem", onclick: openReport }),
      h("button", { class: "btn btn-quiet", type: "button", text: "Dismiss", onclick: () => {
        S.restartedClosed = true; call("restarted_seen"); renderHomeNotes(); } })));
}

function renderHomeNotes() {
  const host = $("#home-notes");
  const gone = offlineLights();
  const showOff = gone.length && S.offClosed !== gone.map(d => d.id).join("|");
  const dropping = droppingLights();
  const showDrops = dropping.length && S.dropsClosed !== dropping.map(d => d.id).join("|");
  const up = S.data.update;
  const upd = S.data.updating || {};
  const busy = ["downloading", "checking", "installing"].includes(upd.state);
  const waiting = !!upd.ready && upd.canInstall && upd.state !== "failed";   // downloaded and checked, waiting for a good moment
  const showUpdate = up && up.version && (busy || upd.state === "failed" || dismissedUpdate() !== up.version);
  if (S.data.updateResult && !S.updateToldOnce) {
    S.updateToldOnce = true;
    if (S.data.updateResult === "updated") toast(`Glowstage is updated to ${(S.data.about || {}).version || "the new version"}`);
    else toast("The update didn't work: you still have the version you had", true);
  }
  if (S.data.recovered && !S.recoveredTold) {
    S.recoveredTold = true;
    const day = new Date(S.data.recovered).toLocaleDateString("en-GB", { day: "numeric", month: "long" });
    toast(`Your settings file couldn't be read: Glowstage went back to its copy from ${day}`, true,
      { label: "Backups", run: () => showNew("setup:backups") });
  }
  const showSupport = S.data.askSupport && !S.supportClosed;
  const app = String(S.data.auto || "").startsWith("app:")
    && (S.data.appLooks || []).find(a => "app:" + a.exe === S.data.auto);
  const auto = app ? { icon: "spark", title: `${app.name} is open`, text: "Your lights changed for it by themselves and go back when you close it." }
    : AUTO_NOTES[S.data.auto];
  const sleep = S.data.sleep;
  const busyNow = S.data.busy && S.data.busy.on && S.data.busy.state === "busy" ? S.data.busy : null;
  const wake = S.data.wake;
  const cycle = S.data.cycle;
  const focus = S.data.focus;
  const countdowns = (S.data.countdown && S.data.countdown.items) || [];
  announceRinging(countdowns);
  const breathe = S.data.breathe;
  const paused = S.data.autoPaused;
  const night = S.data.night && S.data.night.active ? S.data.night : null;
  const home = S.data.presence && S.data.presence.on ? S.data.presence : null;
  const news = !S.newsClosed && S.data.whatsNew;
  const again = !S.restartedClosed && S.data.restartedAfter;
  const asking = (S.data.openrgb || {}).status === "asking";   // a Windows prompt for OpenRGB waits for an answer
  const sig = JSON.stringify([asking, home && [home.plan, home.going], showUpdate && up, showSupport, S.data.auto, upd.state, upd.ready, Math.round((upd.progress || 0) * 50), upd.message,
    sleep && sleep.until, busyNow && [busyNow.text, busyNow.until], wake && wake.until, cycle && [cycle.now, cycle.next, cycle.at], focus && [focus.phase, focus.label, focus.text], countdowns.map(c => [c.id, c.state, c.name, c.state === "running" ? Math.round(c.at / 20) : 0]), breathe && [breathe.phase, breathe.label, breathe.text], !!S.data.wallpaper, paused, night && [night.max, night.until], news && news.version, again && [again.kind, again.at], showOff && gone.map(d => [d.id, d.name, d.error]), S.offChecking, showDrops && dropping.map(d => [d.id, d.name, d.drops.count, d.drops.last, d.drops.today])]);
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  // (the notes are rebuilt when what they say changes, every minute for the focus timer: a button
  // that had the keyboard's focus gets it back, so Tab doesn't jump to the top of the page)
  const had = host.contains(document.activeElement) ? document.activeElement : null;
  const keep = had && { at: [...host.children].indexOf(had.closest(".note")), text: had.textContent };
  fill(host,
    asking ? h("div", { class: "note card note-offline", role: "status" },
      h("span", { class: "note-icon" }, icon("power")),
      h("div", { class: "note-text" },
        h("strong", { role: "heading", "aria-level": "2", text: "Windows is asking about OpenRGB" }),
        h("span", { class: "muted", text: "Choose Yes on the Windows prompt. Can't see it? Look for the blinking shield on the taskbar." }))) : null,
    startedAgainNote(again || null),
    home ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("bulb")),
      h("div", { class: "note-text" },
        h("strong", { text: home.plan
          ? `Someone's home mode is on: ${home.plan.day === "tomorrow" ? "tomorrow " : ""}lights on around ${home.plan.on}, off around ${home.plan.off}`
          : "Someone's home mode is on" }),
        h("span", { class: "muted", text: "Your lights come on and go off at slightly different times, so it looks like someone is home. Your PC's lights stay as they are." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Stop", onclick: async () => {
          if (await callDone("stop_presence")) toast("Someone's home mode is off: your lights are back as they were"); refresh(true); } }))) : null,
    wake ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("bulb")),
      h("div", { class: "note-text" }, h("strong", { text: "Waking you up" }),
        h("span", { class: "muted", text: `Your lights come up slowly until ${clockTime(wake.until)}.` })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Stop", onclick: async () => {
          await call("cancel_wake"); refresh(true); } }))) : null,
    cycle ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("presets")),
      h("div", { class: "note-text" }, h("strong", { text: `Presets in turn: ${cycle.now} now` }),
        h("span", { class: "muted", text: `${cycle.next ? cycle.next + " next, at " : "Next one at "}${clockTime(cycle.at)}. If you change a light yourself, it stops.` })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Stop", onclick: stopCycle }))) : null,
    focus ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("timer")),
      h("div", { class: "note-text" }, h("strong", { text: focus.label }), h("span", { class: "muted", text: focus.text })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Skip", onclick: skipFocus }),
        h("button", { class: "btn", type: "button", text: "Stop", onclick: stopFocus }))) : null,
    countdownNotes(countdowns),
    breathe ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("breath")),
      h("div", { class: "note-text" }, h("strong", { text: breathe.label }), h("span", { class: "muted", text: breathe.text })),
      breathe.phase === "done" ? null : h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Stop", onclick: stopBreathe }))) : null,
    S.data.wallpaper ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("palette")),
      h("div", { class: "note-text" }, h("strong", { text: "Following your wallpaper" }),
        h("span", { class: "muted", text: "Your lights take its colors when it changes. If you change a light yourself, it stops." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Stop", onclick: stopWallpaperFollow }))) : null,
    sleep ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("moon")),
      h("div", { class: "note-text" }, h("strong", { text: `Lights off at ${clockTime(sleep.until)}` }),
        h("span", { class: "muted", text: "They fade out slowly until then. A light you change yourself is left alone." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Cancel the timer", onclick: async () => {
          if (await callDone("cancel_sleep_timer")) toast("Sleep timer cancelled: your lights are back"); refresh(true); } }))) : null,
    busyNow ? h("div", { class: "note card note-busy", role: "status" },
      h("span", { class: "note-icon" }, icon("bulb")),
      h("div", { class: "note-text" }, h("strong", { text: busyNow.text }),
        h("span", { class: "muted", text: `${busyNow.light ? `${((S.data.devices || []).find(d => d.id === busyNow.light) || {}).name || "Your busy light"} is red` : "Your busy key is lit"}${busyNow.source === "call" ? " while you're on a call" : ""}. Busy isn't remembered when Glowstage restarts.` })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "I'm free", onclick: sayFree }))) : null,
    auto ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon(auto.icon)),
      h("div", { class: "note-text" }, h("strong", { text: auto.title }), h("span", { class: "muted", text: auto.text })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Put my lights back", onclick: async () => {
          await call("stop_automation"); refresh(true); } }),
        h("button", { class: "btn", type: "button", text: "Pause for an hour", title: "No automatic looks for an hour: games, videos, calls, apps and music leave your lights alone",
          onclick: () => pauseAutomatic(60) }))) : null,
    night ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("moon")),
      h("div", { class: "note-text" }, h("strong", { text: `Night limit: lights at most ${night.max}% until ${clockTime(night.until)}` }),
        h("span", { class: "muted", text: "Whatever switches a light on stays at or below that. Your own brightness is back in the morning." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Not tonight", onclick: async () => {
          if (await callDone("skip_night_limit")) toast("No night limit tonight: your lights are at their own brightness"); refresh(true); } }))) : null,
    paused ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("spark")),
      h("div", { class: "note-text" }, h("strong", { text: `Automatic looks paused until ${pausedUntil(paused)}` }),
        h("span", { class: "muted", text: "Games, videos, calls, apps and music leave your lights alone until then." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Resume", onclick: resumeAutomatic }))) : null,
    news ? h("div", { class: "note card note-new", role: "status" },
      h("span", { class: "note-icon" }, icon("spark")),
      h("div", { class: "note-text" }, h("strong", { text: news.since ? `New since Glowstage ${news.since}` : `New in Glowstage ${news.version}` }),
        h("ul", { class: "new-list" }, news.items.map(it => h("li", {},
          h("span", { class: "new-title", text: it.title }), h("span", { class: "muted", text: it.text }),
          h("button", { class: "link-btn", type: "button", text: "Show me", onclick: () => showNew(it.go) }))))),
      h("div", { class: "note-actions" },
        h("button", { class: "btn", type: "button", text: "Got it", onclick: () => {
          S.newsClosed = true; call("whats_new_seen"); renderHomeNotes(); } }))) : null,
    showUpdate && busy ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("spark")),
      h("div", { class: "note-text" }, h("strong", { text: `Updating to Glowstage ${up.version}` }),
        h("span", { class: "muted", text: upd.message || "Getting the new version…" }),
        h("div", { class: "progress", style: "margin:8px 0 0" }, h("span", { style: `width:${Math.round((upd.progress || 0) * 100)}%` })))) : null,
    showUpdate && !busy ? h("div", { class: "note card", role: "status" },
      h("span", { class: "note-icon" }, icon("spark")),
      h("div", { class: "note-text" }, h("strong", { text: upd.state === "failed" ? "The update didn't work"
          : waiting ? `Glowstage ${upd.ready} is ready` : `Glowstage ${up.version} is out` }),
        h("span", { class: "muted", text: upd.state === "failed" ? upd.message
          : waiting ? "It installs when you quit, or now. Your lights, presets and settings stay as they are."
          : upd.canInstall ? "One click gets it from GitHub and restarts Glowstage. Your lights, presets and settings stay."
          : "Download it from GitHub: your lights, presets and settings stay as they are." })),
      h("div", { class: "note-actions" },
        upd.canInstall ? h("button", { class: "btn btn-primary", type: "button", text: upd.state === "failed" ? "Try again" : waiting ? "Install now" : "Update now",
          onclick: async () => { await call("install_update"); refresh(true); } }) : null,
        h("button", { class: upd.canInstall ? "btn" : "btn btn-primary", type: "button", text: upd.canInstall ? "What's new" : "Download",
          onclick: () => call("open_link", up.url) }),
        h("button", { class: "btn btn-quiet", type: "button", text: "Not now", onclick: () => {
          try { localStorage.setItem("glowstage.update.dismissed", up.version); } catch { /* fine */ }
          host.dataset.sig = ""; renderHomeNotes();
        } }))) : null,
    showOff ? offlineNote(gone) : null,
    showDrops ? dropsNote(dropping) : null,
    showSupport ? h("div", { class: "note card note-support" },
      h("span", { class: "note-icon" }, icon("heart")),
      h("div", { class: "note-text" }, h("strong", { text: "Enjoying Glowstage?" }),
        h("span", { class: "muted", text: "It's free and made by one person. A small donation keeps the lights on." })),
      h("div", { class: "note-actions" },
        h("button", { class: "btn btn-support", type: "button", text: "Support", onclick: openSupport }),
        h("button", { class: "btn btn-quiet", type: "button", text: "Later", onclick: () => {
          S.supportClosed = true; call("support_answer", "later"); renderHomeNotes(); } }),
        h("button", { class: "link-btn", type: "button", text: "Don't ask again", onclick: () => {
          S.supportClosed = true; call("support_answer", "never"); renderHomeNotes(); } }))) : null);
  if (keep) {
    const note = host.children[keep.at];
    const again = note && [...note.querySelectorAll("button")].find(b => b.textContent === keep.text);
    (again || host.querySelector("button"))?.focus({ preventScroll: true });
  }
}

/* ---- the Timers button on Home: one button and a small menu for the four timers; what runs shows on the button ---- */

/** The four timers: the id of the (unseen) button that opens each, its icon, and whether it runs now (from the state the notes use). */
const TIMERS = [
  { id: "focus-timer", name: "Focus timer", short: "Focus", icon: "timer", running: d => !!d.focus },
  { id: "countdown", name: "Countdown", short: "Countdown", icon: "timer", running: d => !!(d.countdown && d.countdown.items && d.countdown.items.length) },
  { id: "breathe", name: "Breathe", short: "Breathe", icon: "breath", running: d => !!(d.breathe && d.breathe.phase !== "done") },
  { id: "sleep-timer", name: "Sleep timer", short: "Sleep", icon: "moon", running: d => !!d.sleep },
];

/** The timers that run now, in menu order. */
function timersRunning(d) { return d ? TIMERS.filter(t => t.running(d)) : []; }

/** What the Timers button says: nothing extra when none runs, the name of the one that does, else how many. */
function renderTimersButton() {
  const btn = $("#timers"), on = timersRunning(S.data);
  const text = on.length === 0 ? "" : on.length === 1 ? on[0].short : `${on.length} running`;
  const state = $("#timers-state");
  state.textContent = text;
  state.hidden = !text;
  btn.classList.toggle("is-running", on.length > 0);
  btn.setAttribute("aria-label", on.length ? `Timers, ${on.map(t => t.name).join(" and ")} running` : "Timers");
}

/** The menu items of the Timers button: each presses the button of its timer, so the menu and every other way in do the same. */
function timerItems() {
  const running = new Set(timersRunning(S.data).map(t => t.id));
  return TIMERS.map(t => {
    const was = $("#" + t.id), on = running.has(t.id);
    return { text: t.name, icon: t.icon, label: on ? `${t.name}, running` : t.name, hint: (on ? "Running. " : "") + (was.title || ""),
      run: () => was.click() };
  });
}

function toggleTimersMenu() {
  const btn = $("#timers");
  if (actionMenu && actionMenu.anchor === btn) closeActionMenu(true);
  else openActionMenu(btn, timerItems(), "Timers");
}

/* ---- the More button on Presets: one button and a small menu for the four other ways to make a preset ---- */

/** The four other ways to make a preset: the id of the (unseen) button that does each, its icon and its short line. */
const PRESET_WAYS = [
  { id: "take-turns", name: "Take turns", icon: "presets", hint: "Switch between a few presets by itself" },
  { id: "from-picture", name: "From a picture", icon: "palette", hint: "Take the main colors of a photo" },
  { id: "hue-scenes", name: "Import Hue scenes", icon: "bulb", hint: "Your Hue scenes, as presets" },
  { id: "from-code", name: "Add from a code", icon: "plus", hint: "Paste a preset someone shared" },
];

/** The menu items of the More button: each presses the button of its way, so the menu and every other way in do the same.
    Import Hue scenes is only there with a Hue bridge (the unseen button is hidden without one). */
function presetMoreItems() {
  return PRESET_WAYS.filter(w => !$("#" + w.id).hidden).map(w => ({ text: w.name, icon: w.icon, label: w.name, hint: w.hint,
    run: () => $("#" + w.id).click() }));
}

function togglePresetsMenu() {
  const btn = $("#presets-more");
  if (actionMenu && actionMenu.anchor === btn) closeActionMenu(true);
  else openActionMenu(btn, presetMoreItems(), "More ways to add a preset");
}

/** "Show me" on the what's-new card: open the new thing. */
function showNew(where) {
  if (where === "sleep") return openSleepTimer();
  if (where === "focus") return openFocus();
  if (where === "breathe") return openBreathe();
  if (where === "countdown") return openCountdown();
  if (where === "automatic") return openAutomatic();
  if (where === "show") return go("show");
  if (where === "show:colors") {         // the Light show page, at its Colors choice
    go("show");
    const pick = $("#show-colors-mine");
    setTimeout(() => { if (typeof unfoldTo === "function") unfoldTo(pick); pick.scrollIntoView({ block: "center", behavior: smoothScroll() }); pick.focus({ preventScroll: true });
      pick.classList.add("btn-pulse"); setTimeout(() => pick.classList.remove("btn-pulse"), 1600); }, 200);   // (after the page is shown)
    return;
  }
  if (where === "show:styles") return findSetting("show:#show-genre-line");
  if (where === "search") return openSearch();
  if (where === "presets") return go("presets");
  if (where === "pulse") {                // Color & effects for all lights, at the "Pulse with the music" switch
    $("#all-color").click();
    switchTab("effects");
    setTimeout(() => {
      let sw = document.querySelector("#tab-effects .pulse-on");
      if (sw && sw.closest("[data-pulse]").hidden) { switchTab("color"); sw = document.querySelector("#tab-color .pulse-on"); }
      if (sw) { sw.scrollIntoView({ block: "center", behavior: smoothScroll() }); sw.focus({ preventScroll: true }); }
    }, 120);
    return;
  }
  if (where.startsWith("setup:")) {
    showSetupSection("set-" + where.slice(6));              // (its tab first: a section of another tab is hidden)
    go("setup");
    setTimeout(() => { const s = showSetupSection("set-" + where.slice(6)); if (s) s.scrollIntoView({ block: "start", behavior: smoothScroll() }); }, 60);
    return;
  }
  if (where.startsWith("presets:")) {     // the Presets page, at the button that does the new thing
    go("presets");
    // (Take turns and From a picture are in the More menu: it opens with the focus on that item)
    const way = { picture: "from-picture", turns: "take-turns" }[where.slice(8)];
    setTimeout(() => {
      const button = $(way ? "#presets-more" : "#save-preset");
      button.focus();
      if (way) {
        if (!(actionMenu && actionMenu.anchor === button)) togglePresetsMenu();
        const name = PRESET_WAYS.find(w => w.id === way).name;
        const item = [...document.querySelectorAll(".pop-menu [role=menuitem]")].find(b => b.textContent.startsWith(name));
        if (item) item.focus();
      }
      button.classList.add("btn-pulse"); setTimeout(() => button.classList.remove("btn-pulse"), 1600);
    }, 80);
    return;
  }
  if (where.startsWith("effect:")) {
    $("#all-color").click();
    switchTab("effects");
    setTimeout(() => {
      const card = document.querySelector(`#fx-grid [data-fx="${where.slice(7)}"]:not([data-fxgroup="used"])`);
      if (card) { card.scrollIntoView({ block: "center", behavior: smoothScroll() }); card.focus({ preventScroll: true }); }
    }, 120);
  }
}

const clockTime = epoch => new Date(epoch * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/* ---- the timer windows (Home → Timers): open one, click a tile, it runs ---- */

/** What went wrong, on the window's own error line (nothing: the line goes). */
function timerError(message) {
  const line = $("#modal-error");
  line.textContent = message || "";
  line.hidden = !message;
}

let timerBusy = false;
/** Starts what a tile or button stands for. run() answers true, or why not; a second click while it is on its way does nothing. */
async function timerRun(run) {
  if (timerBusy) return;
  timerBusy = true;
  try {
    timerError("");
    const res = await run();
    if (res !== true) timerError(res);
  } finally { timerBusy = false; }
}

/** Calls update() as each new minute starts, so the clock times in a window stay right, until the returned stop() is called. */
function everyMinute(update) {
  let timer;
  const next = () => { timer = setTimeout(() => { update(); next(); }, 60000 - Date.now() % 60000 + 50); };
  next();
  return () => clearTimeout(timer);
}

/** The tiles of the timer windows: a name and, muted, what it means (a clock time, a rhythm). A click runs it.
 *  items: [{ name, when(now), say(now), run }], say() being the tile's full name. columns 1: a list, one tile a row.
 *  other: { id, what, min, max, run(minutes) }: "Other…" takes what is left of the last row and turns, where it stands,
 *  into a number field (Enter or Go starts it). Returns { node, first, update(now), disable(off) }. */
function timeTiles(items, { columns = 3, other = null } = {}) {
  const tiles = items.map(item => {
    const when = h("span", { class: "muted" });
    const button = h("button", { class: "app-pick time-tile", type: "button", onclick: () => timerRun(item.run) },
      h("span", { class: "time-name", text: item.name }), when);
    const update = now => { setText(when, item.when(now)); button.setAttribute("aria-label", item.say(now)); };
    return { button, update };
  });
  const buttons = tiles.map(t => t.button), extra = [];
  if (other) {
    const span = `grid-column: span ${columns - items.length % columns}`;
    const wrong = `Choose between ${other.min} and ${other.max} minutes`;
    const asks = `Minutes (${other.min} to ${other.max})`;      // (the field's name: its label)
    const input = h("input", { id: other.id, class: "text-input", type: "number", "aria-label": asks, min: String(other.min), max: String(other.max), step: "1", inputmode: "numeric",
      onkeydown: e => { if (e.key === "Enter") { e.preventDefault(); start(); } } });
    const start = () => timerRun(async () => {
      const m = Number(input.value);
      if (!String(input.value).trim() || !Number.isInteger(m) || m < other.min || m > other.max) { input.focus(); return wrong; }
      return other.run(m);
    });
    const go = h("button", { class: "btn", type: "button", text: "Go", "aria-label": `Go, start ${other.what} with these minutes`, onclick: start });
    const field = h("div", { class: "time-other", style: span, hidden: true },
      h("label", { class: "field-label", for: other.id, text: asks }),
      h("span", { class: "time-other-row" }, input, go));
    const open = h("button", { class: "app-pick time-tile", type: "button", style: span, "aria-label": `Other…, ${other.what} of your own number of minutes`,
      onclick: () => { open.hidden = true; field.hidden = false; input.focus(); } },
      h("span", { class: "time-name", text: "Other…" }), h("span", { class: "muted", text: "your own minutes" }));
    buttons.push(open);
    extra.push(open, field);
    buttons.push(go);
  }
  const update = (now = Date.now() / 1000) => { for (const t of tiles) t.update(now); };
  update();
  return { node: h("div", { class: columns === 1 ? "sleep-choices is-list" : "sleep-choices" }, tiles.map(t => t.button), extra),
    first: buttons[0], update, disable: off => { for (const b of buttons) b.disabled = off; } };
}

/** The line at the top of a timer window when that timer runs: what it says now and a Stop. text() is "" when nothing
 *  runs; stop() answers true when it stopped, then the line goes and after() moves the focus on. */
function runningLine(text, stopName, stop, after) {
  const words = h("span", {});
  let stopped = false;
  const node = h("div", { class: "time-running" }, words,
    h("button", { class: "btn btn-sm", type: "button", text: "Stop", "aria-label": stopName,
      onclick: async () => { if (await stop()) { stopped = true; node.hidden = true; after(); } } }));
  const update = () => { const now = stopped ? "" : text(); node.hidden = !now; if (now) setText(words, now); };
  update();
  return { node, update };
}

/** A timer window: one "Close" button (and Escape), clock times that stay right, and the focus on `first`. */
function openTimerWindow(title, body, first, update) {
  let stop = null;
  openModal({ title, body, ok: "Close", cancel: false, onOk: () => true, onClose: () => { if (stop) stop(); }, top: true });      // (read from its first line)
  stop = everyMinute(update);
  setTimeout(() => first.focus(), 30);
}

async function stopSleep() {
  const done = await callDone("cancel_sleep_timer");
  if (done) toast("Sleep timer cancelled: your lights are back");
  refresh(true);
  return done;
}

/** Home → Sleep timer: the lights that are on fade out and switch off after a while (timer.py: 1 to 240 minutes). */
function openSleepTimer() {
  if (!visible().length) return noLights();
  const start = async minutes => {
    const r = await callRaw("start_sleep_timer", minutes);
    if (!r || r.ok === false) return (r && r.error) || "Couldn't start the timer";
    closeModal();
    refresh(true);
    toast(`Your lights fade out and switch off in ${minutes === 60 ? "an hour" : minutes === 90 ? "1½ hours" : plainMinutes(minutes)}`);
    return true;
  };
  const off = (minutes, now) => `off at ${clockTime(now + minutes * 60)}`;
  const tiles = timeTiles([[15, "15 minutes"], [30, "30 minutes"], [60, "1 hour"], [90, "1½ hours"]].map(([m, name]) => ({
    name, when: now => off(m, now), say: now => `Sleep timer of ${name}, ${off(m, now)}`, run: () => start(m) })),
    { other: { id: "sleep-minutes", what: "a sleep timer", min: 1, max: 240, run: start } });
  const line = runningLine(() => S.data.sleep ? `Running: your lights switch off at ${clockTime(S.data.sleep.until)}.` : "",
    "Stop the sleep timer", stopSleep, () => tiles.first.focus());
  openTimerWindow("Sleep timer",
    h("div", {}, line.node,
      h("p", { class: "hint", text: "The lights that are on fade out slowly and switch off. They come back as they were." }),
      tiles.node),
    tiles.first, () => { line.update(); tiles.update(); });
}

const TURN_FIND_MIN = 12;                  // (the Take turns window gets a find field with more presets than this)
/** Presets page → Take turns: a few presets, one after the other, every few minutes (cycle.py). */
function openCycle() {
  if (!visible().length) return noLights();
  if ((S.data.presets || []).length < 2) return toast("Take turns needs at least two presets. Save your lights as a preset first.", false, { label: "Save a preset", run: openSavePreset });
  const d = S.data, presets = d.presets || [], running = d.cycle;
  const last = (d.settings || {}).cycle_last || {};
  const have = new Set(presets.map(p => p.name));
  let chosen = ((running && running.names) || last.names || []).filter(n => have.has(n));
  if (chosen.length < 2) chosen = presets.filter(p => !isMusicPreset(p)).slice(0, 3).map(p => p.name);
  const boxes = new Map();
  const hint = h("p", { class: "hint", style: "margin-top:12px", "aria-live": "polite" });
  const sync = () => {
    const n = [...boxes.values()].filter(b => b.checked).length;
    $("#modal-ok").disabled = n < 2;
    setText(hint, n < 2 ? "Tick at least two presets." : `${n} presets, one after the other.`);
  };
  const tiles = [];
  const tile = p => {
    const box = h("input", { type: "checkbox", checked: chosen.includes(p.name), "aria-label": p.name, onchange: sync });
    boxes.set(p.name, box);
    const node = h("label", { class: "turn-tile", title: p.name }, box,
      h("span", { class: "turn-swatch", style: `background:${presetArt(p)}`, "aria-hidden": "true" }),
      h("span", { class: "check-name", text: p.name }));
    tiles.push([p.name, node]);
    return node;
  };
  // (what was ticked when the window opened comes first; a tick after that changes the tile, not its place)
  const parts = [["In turn", presets.filter(p => chosen.includes(p.name))],
    ...presetSections(presets.filter(p => !chosen.includes(p.name))).map(([title, , list]) => [title, list])]
    .filter(([, list]) => list.length)
    .map(([title, list]) => h("div", { class: "turn-part", role: "group", "aria-label": title },
      h("span", { class: "field-label pick-title", text: title }), h("div", { class: "turn-grid" }, list.map(tile))));
  const none = h("p", { class: "hint", hidden: true, text: "No preset is called that" });
  const filter = () => {
    for (const [name, node] of tiles) node.hidden = !presetNameMatches(name, find.value);
    for (const part of parts) part.hidden = tiles.every(([, node]) => node.hidden || !part.contains(node));
    none.hidden = tiles.some(([, node]) => !node.hidden);
  };
  const find = presets.length > TURN_FIND_MIN ? h("input", { class: "text-input turn-find", type: "text", placeholder: "Find a preset", "aria-label": "Find a preset",
    oninput: () => filter(),
    onkeydown: e => { if (e.key === "Escape" && find.value) { e.preventDefault(); e.stopPropagation(); find.value = ""; filter(); } } }) : null;
  const every = h("select", { "aria-label": "Every" }, [[1, "1 minute"], [5, "5 minutes"], [10, "10 minutes"], [15, "15 minutes"],
    [30, "30 minutes"], [60, "1 hour"]].map(([m, t]) => h("option", { value: String(m), text: t, selected: m === (running ? running.minutes : last.minutes || 10) })));
  const shuffle = h("input", { type: "checkbox", class: "switch", id: "cycle-shuffle", checked: !!(running ? running.shuffle : last.shuffle) });
  openModal({
    title: "Presets in turn",
    body: h("div", {},
      h("p", { class: "hint", text: running
        ? `Running now: ${running.now}. Starting again begins with the first one.`
        : "Glowstage switches between the ticked presets until you change a light yourself." }),
      // (when and how first, then the presets: the list is long and scrolls on its own)
      h("div", { class: "cycle-when" },
        h("label", { class: "field-label", for: "cycle-every", text: "Every" }), every,
        h("label", { class: "cycle-shuffle", for: "cycle-shuffle" }, h("span", { text: "Shuffle" }), shuffle)),
      find,
      h("div", { class: "cycle-list turn-list" }, parts, none),
      hint),
    ok: "Start",
    wide: true,
    onOk: async () => {
      const names = presets.map(p => p.name).filter(n => boxes.get(n).checked);
      if (names.length < 2) return "Tick at least two presets.";
      const r = await callRaw("start_cycle", names, +every.value, shuffle.checked);
      if (!r || r.ok === false) return (r && r.error) || "Couldn't start";
      toast(`${names[0]} is on, then the next one every ${every.selectedOptions[0].text.replace(/^1 /, "")}`);
      refresh(true);
      return true;
    },
  });
  every.id = "cycle-every";
  sync();
  setTimeout(() => { const first = boxes.values().next().value; if (first) first.focus(); }, 30);
}

async function stopWallpaperFollow() {
  if (await callDone("stop_wallpaper_follow")) toast("No longer following your wallpaper: your lights stay as they are");
  refresh(true);
}

/** Pause the automatic looks: 60 or 180 minutes, or "tomorrow" (until 6 in the morning). */
async function pauseAutomatic(minutes) {
  const r = await callRaw("pause_automatic", minutes);
  if (!r || r.ok === false) { toast((r && r.error) || "Couldn't pause them", true); return; }
  toast(`Automatic looks paused until ${pausedUntil(r.result)}`, false, { label: "Resume", run: resumeAutomatic });
  refresh(true);
}

async function resumeAutomatic() {
  if (await callDone("resume_automatic")) toast("Automatic looks are back on");
  refresh(true);
}

/** "21:30", or "tomorrow 06:00" when the pause runs past midnight. */
function pausedUntil(epoch) {
  const at = new Date(epoch * 1000), today = new Date();
  return (at.toDateString() === today.toDateString() ? "" : "tomorrow ") + clockTime(epoch);
}

async function stopCycle() {
  if (await callDone("stop_cycle")) toast("Presets in turn stopped: your lights stay as they are");
  refresh(true);
}

const FOCUS_RHYTHMS = [[25, 5, 4], [50, 10, 2], [15, 5, 3]];      // (work, break, rounds: the tiles)

/** When a focus timer started `now` is over: the rounds of work with a break between two (none after the last: focus.py). */
const focusEnd = (work, rest, rounds, now) => now + (rounds * work + (rounds - 1) * rest) * 60;

/** Home → Focus timer: work for a while, then a break you see in your lights, a few rounds (focus.py). */
function openFocus() {
  if (!visible().length) return noLights();
  const d = S.data, presets = d.presets || [], running = d.focus;
  const last = (d.settings || {}).focus_last || {};
  const have = new Set(presets.map(p => p.name));
  const pick = (running ? running.look : last.look !== undefined ? last.look : have.has("Focus") ? "Focus" : "") || "";
  const choose = (id, label, options, value) => {
    const select = h("select", { id, "aria-label": label }, options.map(([v, t]) => h("option", { value: String(v), text: t, selected: v === value })));
    return [h("label", { class: "field-label", for: id, text: label }), select];
  };
  const [lookLabel, look] = choose("focus-look", "Work light", [["", "Keep my lights"], ...presets.map(p => [p.name, p.name])], have.has(pick) ? pick : "");
  const start = async (work, rest, rounds) => {
    const r = await callRaw("start_focus", work, rest, rounds, look.value);
    if (!r || r.ok === false) return (r && r.error) || "Couldn't start";
    closeModal();
    toast(`Focus timer started: ${work} minutes of work${rounds > 1 ? ", then a break" : ""}`);
    refresh(true);
    return true;
  };
  const works = [15, 25, 45, 50], rests = [5, 10, 15], counts = [1, 2, 3, 4, 5, 6, 7, 8];
  const usable = works.includes(last.work) && rests.includes(last.rest) && counts.includes(last.rounds);
  const other = usable && !FOCUS_RHYTHMS.some(([w, b, n]) => w === last.work && b === last.rest && n === last.rounds);
  const rhythms = [...FOCUS_RHYTHMS.map(r => ["", ...r]), ...(other ? [["Last time: ", last.work, last.rest, last.rounds]] : [])];
  const rounded = n => `${n} round${n === 1 ? "" : "s"}`;
  const tiles = timeTiles(rhythms.map(([lead, work, rest, rounds]) => {
    const name = `${lead}${work} min work, ${rest} min break`;
    const until = now => `${rounded(rounds)} · until ${clockTime(focusEnd(work, rest, rounds, now))}`;
    return { name, when: until, say: now => `Start a focus timer: ${name}, ${until(now)}`, run: () => start(work, rest, rounds) };
  }), { columns: 1 });
  const [workLabel, work] = choose("focus-work", "Work", works.map(m => [m, `${m} minutes`]), (running ? running.work : last.work) || 25);
  const [restLabel, rest] = choose("focus-rest", "Break", rests.map(m => [m, `${m} minutes`]), (running ? running.rest : last.rest) || 5);
  const [roundsLabel, rounds] = choose("focus-rounds", "Rounds", counts.map(n => [n, String(n)]), (running ? running.rounds : last.rounds) || 4);
  const own = foldableIf("focus-own", "Your own times", other,
    h("div", { class: "focus-grid" }, workLabel, work, restLabel, rest, roundsLabel, rounds),
    h("button", { class: "btn btn-primary", type: "button", text: "Start", "aria-label": "Start a focus timer with your own times",
      onclick: () => timerRun(() => start(+work.value, +rest.value, +rounds.value)) }));
  const line = runningLine(() => S.data.focus ? `Running: ${S.data.focus.label}.` : "", "Stop the focus timer", stopFocus, () => tiles.first.focus());
  openTimerWindow("Focus timer",
    h("div", { class: "time-body" }, line.node,
      h("p", { class: "hint", text: `Work, then a short break. In the break your lights turn soft ${(d.settings || {}).colorblind_signals ? "blue" : "green"}.` }),
      h("div", { class: "time-row" }, lookLabel, look),
      tiles.node, own),
    tiles.first, () => { line.update(); tiles.update(); });
}

/** Home's countdown notes. One that rings is a card of its own: a warm accent bar and a Done to press. The ones that
 *  run share one calm card, a row each (label, the time left, Stop), so three timers don't take three tall cards.
 *  The ticking clock is never in a live region (it would be read out every second): see announceRinging. */
function countdownNotes(items) {
  const cards = items.filter(c => c.state === "ringing").map(c => h("div", { class: "note card note-ringing" },
    h("span", { class: "note-icon" }, icon("timer")),
    h("div", { class: "note-text" }, h("strong", { text: `${c.name} is done` }),
      h("span", { class: "muted", text: "Your lights pulse orange until you press Done." })),
    h("div", { class: "note-actions" },
      h("button", { class: "btn btn-primary btn-lg", type: "button", text: "Done", "aria-label": `Done, ${c.name}`, onclick: () => doneCountdown(c.id) }))));
  const running = items.filter(c => c.state !== "ringing");
  if (running.length) cards.push(h("div", { class: "note card note-countdowns" },
    h("span", { class: "note-icon" }, icon("timer")),
    h("ul", { class: "countdown-rows", "aria-label": "Countdowns" }, running.map(c => h("li", { class: "countdown-item" },
      h("span", { class: "countdown-name", text: c.name }),
      h("span", { class: "countdown-time" }, h("span", { class: "countdown-clock", "data-countdown": c.id, text: c.clock }), h("span", { class: "sr-only", text: " left" })),
      h("button", { class: "btn", type: "button", text: "Stop", "aria-label": `Stop ${c.name}`, onclick: () => stopCountdown(c.id, c.name) }))))));
  return cards;
}

const rangSeen = new Set();
/** "Tea is done", said once to a screen reader when a countdown starts to ring (not at every redraw, and never the clock). */
function announceRinging(items) {
  const ringing = items.filter(c => c.state === "ringing"), fresh = ringing.filter(c => !rangSeen.has(c.id));
  for (const id of [...rangSeen]) if (!ringing.some(c => c.id === id)) rangSeen.delete(id);
  for (const c of ringing) rangSeen.add(c.id);
  const live = $("#countdown-live");
  if (live && fresh.length) live.textContent = fresh.map(c => `${c.name} is done`).join(". ");
  else if (live && !ringing.length) live.textContent = "";      // (so the same words, "Tea is done", are read again the next time Tea rings)
}

/** minutes:seconds, like countdown.py's clock_text. */
function countdownClock(seconds) {
  const s = Math.max(0, Math.ceil(seconds)), hrs = Math.floor(s / 3600), min = Math.floor(s % 3600 / 60), sec = s % 60;
  return hrs ? `${hrs}:${String(min).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${min}:${String(sec).padStart(2, "0")}`;
}

/** Once a second: the running countdowns count down on the page (the app sends the time they end). */
function tickCountdowns() {
  const items = (S.data && S.data.countdown && S.data.countdown.items) || [];
  for (const el of document.querySelectorAll("[data-countdown]")) {
    const c = items.find(i => String(i.id) === el.dataset.countdown);
    if (c && c.state === "running") setText(el, countdownClock(c.at - Date.now() / 1000));
  }
}

const COUNTDOWN_MAX = 3;

/** Home → Countdown: a kitchen timer in light. Your lights pulse orange when the time is up (countdown.py: 1 to 180 minutes). */
function openCountdown() {
  const gone = new Set();      // (stopped here: the app's answer to get_state may still be on its way)
  const items = () => ((S.data && S.data.countdown && S.data.countdown.items) || []).filter(c => !gone.has(c.id));
  const name = h("input", { id: "countdown-label", class: "text-input time-name-field", type: "text", maxlength: "30", autocomplete: "off", placeholder: "Tea, pizza, laundry…",
    onkeydown: e => { if (e.key === "Enter") { e.preventDefault(); tiles.first.focus(); } } });   // (on to the tiles)
  const start = async minutes => {
    const label = name.value.trim();
    const r = await callRaw("start_countdown", minutes, label);
    if (!r || r.ok === false) return (r && r.error) || "Couldn't start the countdown";
    closeModal();
    refresh(true);
    toast(`Countdown started: ${label ? label + ", " : ""}${plainMinutes(minutes)}`);
    return true;
  };
  const done = (minutes, now) => `done at ${clockTime(now + minutes * 60)}`;
  const tiles = timeTiles([3, 5, 10, 15, 30].map(m => ({
    name: plainMinutes(m), when: now => done(m, now), say: now => `Start a countdown of ${plainMinutes(m)}, ${done(m, now)}`, run: () => start(m) })),
    { other: { id: "countdown-minutes", what: "a countdown", min: 1, max: 180, run: start } });
  const list = h("ul", { class: "countdown-rows time-countdowns", "aria-label": "Countdowns" });
  const full = h("p", { class: "hint time-full", text: `${COUNTDOWN_MAX} countdowns are running already: stop one first.` });
  const rows = new Map();      // id -> { node, button, show(c) }
  const row = first => {
    let now = first;
    const words = h("span", { class: "countdown-name", text: first.name });
    const clock = h("span", { class: "countdown-clock", text: first.clock });
    const left = h("span", { class: "sr-only", text: " left" });
    const button = h("button", { class: "btn", type: "button", onclick: async () => {
      if (!await (now.state === "ringing" ? doneCountdown(now.id) : stopCountdown(now.id, now.name))) return;
      gone.add(now.id);
      sync();
      tiles.first.focus();
    } });
    const show = c => {
      now = c;
      const ringing = c.state === "ringing";
      if (ringing) { clock.removeAttribute("data-countdown"); setText(clock, "done"); }
      else clock.setAttribute("data-countdown", c.id);       // (tickCountdowns counts it down every second)
      left.hidden = ringing;
      setText(button, ringing ? "Done" : "Stop");
      button.setAttribute("aria-label", `${ringing ? "Done," : "Stop"} ${c.name}`);
    };
    show(first);
    return { node: h("li", { class: "countdown-item" }, words, h("span", { class: "countdown-time" }, clock, left), button), button, show };
  };
  const sync = () => {
    const now = items();
    for (const [id, r] of rows) if (!now.some(c => c.id === id)) { r.node.remove(); rows.delete(id); }
    for (const c of now) {
      if (rows.has(c.id)) rows.get(c.id).show(c);
      else { const r = row(c); rows.set(c.id, r); list.append(r.node); }
    }
    list.hidden = !rows.size;
    full.hidden = rows.size < COUNTDOWN_MAX;
    tiles.disable(rows.size >= COUNTDOWN_MAX);
    tiles.update();
  };
  sync();
  const first = rows.size >= COUNTDOWN_MAX ? rows.values().next().value.button : name;
  openTimerWindow("Countdown",
    h("div", {}, list, full,
      h("p", { class: "hint", text: "When the time is up, your lights pulse orange. Nothing changes until then." }),
      h("label", { class: "field-label dialog-label", for: "countdown-label", text: "Name" }), name,
      tiles.node),
    first, sync);
}

async function stopCountdown(id, name) {
  const done = await callDone("stop_countdown", id);
  if (done) toast(name ? `Countdown ${name} stopped` : "Countdown stopped");
  refresh(true);
  return done;
}

/** "I'm busy" and "I'm free" (busy.py): the light you chose for it is red, or goes back. Minutes: null (until you say you're free) or 1 to 480. */
async function sayBusy(minutes) {
  const r = await callRaw("set_busy", minutes === undefined ? null : minutes);
  if (!r || r.ok === false) return toast((r && r.error) || "Couldn't do that", true);
  refresh(true);
  toast(minutes ? `${(r.result && r.result.text) || "Busy"}` : "Busy until you say you're free");
}

async function sayFree() {
  const r = await callRaw("set_free");
  if (!r || r.ok === false) return toast((r && r.error) || "Couldn't do that", true);
  refresh(true);
  toast("You're free");
}

async function doneCountdown(id) {
  const done = await callDone("done_countdown", id);
  refresh(true);
  return done;
}

const BREATHE_PATTERNS = [["calm", "Calm", "in 4, out 6"], ["box", "Box", "in 4, hold 4, out 4, hold 4"], ["478", "4-7-8", "in 4, hold 7, out 8"]];
const BREATHE_COLORS = [["teal", "Teal blue"], ["blue", "Soft blue"], ["lavender", "Lavender"], ["green", "Sage green"], ["amber", "Warm amber"]];

/** Home → Breathe: a short breathing exercise in light (breathe.py). */
function openBreathe() {
  if (!visible().length) return noLights();
  const d = S.data, now = d.breathe && d.breathe.phase !== "done" && d.breathe.pattern ? d.breathe : null;
  const last = (d.settings || {}).breathe_last || {};
  const places = [["", "All lights"]];
  if (groupIds("pc").length) places.push(["pc", "PC lights"]);
  if (groupIds("room").length) places.push(["room", "Room lights"]);
  for (const g of d.groups || []) if (myGroupIds(g).length) places.push([g.name, g.name]);
  const group = now ? now.group : last.group || "";
  const choose = (id, label, options, value) => {
    const select = h("select", { id, "aria-label": label, onchange: () => say() }, options.map(([v, t]) => h("option", { value: String(v), text: t, selected: String(v) === String(value) })));
    return [h("label", { class: "field-label", for: id, text: label }), select];
  };
  const [colorLabel, color] = choose("breathe-color", "Color", BREATHE_COLORS, (now ? now.color : last.color) || "teal");
  const [placeLabel, place] = choose("breathe-place", "Lights", places, places.some(p => p[0] === group) ? group : "");
  // (what the fold holds, said on its own line)
  const words = h("span", {});
  const say = () => {
    const where = places.find(p => p[0] === place.value) || places[0];
    setText(words, `${(BREATHE_COLORS.find(c => c[0] === color.value) || BREATHE_COLORS[0])[1]}, ${where[0] === "" || where[0] === "room" ? where[1].toLowerCase() : where[1]}`);
  };
  say();
  const LENGTHS = [1, 3, 5, 10], before = +((now ? now.minutes : last.minutes) || 3);      // (as in breathe.py)
  let minutes = LENGTHS.includes(before) ? before : 3;
  const lengths = LENGTHS.map(m => h("button", { type: "button", role: "radio", "aria-checked": String(m === minutes), "aria-label": plainMinutes(m), text: `${m} min`,
    onclick: () => {
      minutes = m;
      for (const [i, b] of lengths.entries()) b.setAttribute("aria-checked", String(LENGTHS[i] === m));
      rovingRadios(length);
      tiles.update();
    } }));
  const length = h("div", { class: "seg", role: "radiogroup", "aria-label": "Length" }, lengths);
  rovingRadios(length);
  const start = async pattern => {
    const r = await callRaw("start_breathe", pattern, minutes, color.value, place.value);
    if (!r || r.ok === false) return (r && r.error) || "Couldn't start";
    closeModal();
    toast(`Breathing exercise started: ${plainMinutes(minutes)}`);
    refresh(true);
    return true;
  };
  const tiles = timeTiles(BREATHE_PATTERNS.map(([id, name, rhythm]) => ({
    name, when: () => rhythm, say: () => `Start ${name} breathing, ${rhythm}, for ${plainMinutes(minutes)}`, run: () => start(id) })));
  const line = runningLine(() => S.data.breathe && S.data.breathe.phase !== "done" && S.data.breathe.pattern ? `Running: ${S.data.breathe.text}.` : "",
    "Stop the breathing exercise", stopBreathe, () => tiles.first.focus());
  openTimerWindow("Breathe",
    h("div", { class: "time-body" }, line.node,
      h("p", { class: "hint", text: "Your lights brighten as you breathe in and dim as you breathe out." }),
      tiles.node,
      h("div", { class: "time-row" }, h("span", { class: "field-label", "aria-hidden": "true", text: "Length" }), length),
      foldable("breathe-more", [h("span", { class: "sr-only", text: "Color and lights: " }), words],
        h("div", { class: "focus-grid" }, colorLabel, color, placeLabel, place))),
    tiles.first, line.update);
}

const plainMinutes = n => `${n} minute${n === 1 ? "" : "s"}`;

async function stopBreathe() {
  const done = await callDone("stop_breathe");
  if (done) toast("Breathing exercise stopped: your lights are back");
  refresh(true);
  return done;
}

async function skipFocus() {
  await call("skip_focus"); refresh(true);
}

async function stopFocus() {
  const done = await callDone("stop_focus");
  if (done) toast("Focus timer stopped");
  refresh(true);
  return done;
}

function renderChrome() {
  for (const b of document.querySelectorAll(".nav-item[data-page]")) {
    if (b.dataset.page === S.page) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  const about = S.data.about || {};
  $("#support").hidden = !about.repo;
  $("#version").textContent = about.version ? `Version ${about.version}` : "";
  $("#nav-live").hidden = !S.data.show;
  $("#nav-live").parentElement.setAttribute("aria-label", S.data.show ? "Light show, playing now" : "Light show");
  $("#hue-scenes").hidden = !(S.data.hubs || []).some(x => x.kind === "hue");     // (only with a Hue bridge: Import Hue scenes)
  const need = setupNeeds();
  $("#nav-badge").hidden = !need;
  for (const el of [$("#nav-badge"), $("#nav-badge").parentElement]) {     // (the dot and the Setup button both say what needs you)
    if (el.id === "nav-badge") { el.setAttribute("aria-label", need ? need.text : "Needs attention"); el.title = need ? need.text : "Needs attention"; }
    else el.setAttribute("aria-label", need ? `Setup, ${need.text}` : "Setup");
  }
}

/** What is switched on and silently does nothing because its preset or group was deleted: the times of Schedule (`times`: each with
 *  its place `i` and what is gone), While you're away when all its groups are (`away`), and the automatic looks (`looks`: their words
 *  and where they are). A wake-up whose "then" preset is gone still works, and a time that is switched off or over doesn't count. */
function brokenUses(d) {
  const presets = (d.presets || []).map(p => p.name), groups = (d.groups || []).map(g => g.name.toLowerCase());
  const s = d.settings || {}, now = new Date(), p2 = n => String(n).padStart(2, "0");
  const today = `${now.getFullYear()}-${p2(now.getMonth() + 1)}-${p2(now.getDate())}`;
  const gone = v => typeof v === "string" && v.startsWith("preset:") && !presets.includes(v.slice(7));
  const noGroup = n => !groups.includes(String(n).toLowerCase());
  const times = [];
  (d.schedules || []).forEach((t, i) => {
    const date = String(t.date || "");
    if (t.enabled === false || (date.length === 10 && (t.ran || date < today))) return;
    const lights = String(t.lights || "all");
    if (gone(t.action)) times.push({ i, time: t.time, what: "preset" });
    else if ((t.action === "on" || t.action === "off") && lights.startsWith("group:") && noGroup(lights.slice(6))) times.push({ i, time: t.time, what: "group" });
  });
  const here = d.presence || {};
  const away = !!here.on && here.lights === "groups" && !!(here.groups || []).length && here.groups.every(noGroup);
  const looks = [], obs = !!(d.obs || {}).on;
  for (const [key, words] of [["auto_game", "A game is full screen"], ["auto_video", "A video is full screen"], ["auto_call", "You're in a call"], ["auto_live", "You're on air"]])
    if (gone(s[key]) && (key !== "auto_live" || obs))
      looks.push({ words, find: key === "auto_live" ? "[data-find=\"auto_live\"] select" : `[data-find="${key}"] select` });
  for (const a of d.appLooks || []) if (gone(a.action)) looks.push({ words: `${a.name} is open`, find: "[data-find=\"app-looks\"]", label: `Look while ${a.name} is open` });
  if (obs) for (const [scene, look] of Object.entries(s.obs_scenes || {}))
    if (gone(look)) looks.push({ words: `The OBS scene ${scene}`, find: "[data-find=\"obs\"]", label: `Look for the scene ${scene}` });
  return { times, away, looks };
}

/** What needs you in Setup, for the orange dot: its words ("Floor lamp isn't paired yet", "2 lights need pairing"), and where a click on
 *  Setup lands (the first light that isn't paired, else the first hub, else Glowstage Service, else the first time or automatic look
 *  whose preset or group is gone); `tabs` says per Setup tab what needs you there (each tab in it gets the dot). null when nothing does. */
function setupNeeds() {
  const d = S.data;
  const lights = (d.devices || []).filter(x => x.paired === false && !x.hidden);
  const hubs = (d.hubs || []).filter(x => x.paired === false);
  const sv = d.service || {};
  const service = !!sv.installed && (sv.running === false || sv.reachable === false);
  const hubName = hb => hb.name || ((typeof driverOf === "function" && driverOf(hb.kind)) || {}).title || hb.kind;
  const pairing = lights.length + hubs.length;
  const broken = brokenUses(d), dead = broken.times.length + (broken.away ? 1 : 0), looks = broken.looks.length;
  if (!pairing && !service && !dead && !looks) return null;
  const serviceText = !service ? "" : sv.running === false ? "Glowstage Service isn't running" : "Glowstage Service doesn't answer";
  let pairText = "";
  if (pairing === 1) pairText = `${lights.length ? lights[0].name : hubName(hubs[0])} isn't paired yet`;
  else if (pairing === 2) pairText = `${[...lights.map(x => x.name), ...hubs.map(hubName)].join(" and ")} need pairing`;   // ("Floor lamp and Hue bridge need pairing")
  else if (pairing) pairText = `${pairing} ${hubs.length && !lights.length ? "bridges" : hubs.length ? "lights and bridges" : "lights"} need pairing`;
  const first = broken.times[0];
  const timeText = !dead ? "" : dead > 1 ? `${dead} ${broken.away ? "things" : "times"} in your schedule do nothing`
    : first ? `The ${/^\d/.test(first.time) ? `time ${first.time}` : `${first.time} time`} uses a ${first.what} you removed`
    : "While you're away uses only groups you removed";
  const lookText = !looks ? "" : looks > 1 ? `${looks} automatic looks do nothing` : `“${broken.looks[0].words}” uses a preset you removed`;
  let text = pairing && service ? `${pairing + 1} things need you in Setup` : pairText || serviceText;
  if (dead || looks) {
    const kinds = [pairing ? (pairing === 1 ? `${lights.length ? lights[0].name : hubName(hubs[0])} needs pairing` : `${pairing} need pairing`) : "",
      service ? "Glowstage Service is off" : "",
      dead ? (dead > 1 ? `${dead} ${broken.away ? "things" : "times"} in your schedule do nothing` : first ? "1 time does nothing" : "While you're away does nothing") : "",
      looks ? (looks > 1 ? `${looks} automatic looks do nothing` : "1 automatic look does nothing") : ""].filter(Boolean);
    text = kinds.length > 1 ? `${kinds.slice(0, -1).join(", ")} and ${kinds[kinds.length - 1]}` : timeText || lookText;
  }
  const tabs = {};
  if (pairing) tabs.lights = pairText;
  if (service) tabs.app = serviceText;
  if (dead) tabs.schedule = timeText;
  if (looks) tabs.automatic = lookText;
  const target = lights.length ? { tab: "lights", label: `Pair ${lights[0].name}` }
    : hubs.length ? { tab: "lights", label: `Pair ${hubName(hubs[0])}` }
    : service ? { tab: "app", find: "[data-service]" }
    : first ? { tab: "schedule", find: `.sched-row[data-i="${first.i}"] ${first.what === "preset" ? ".sched-action" : ".sched-lights"}` }
    : broken.away ? { tab: "schedule", find: ".away-part select" }
    : { tab: "automatic", find: broken.looks[0].find, label: broken.looks[0].label };
  return { text, target, tabs };
}

/** A click on Setup while the orange dot shows: the Lights tab at the first thing that needs you (the app tab's service row for the service). */
function landOnSetupNeed(need) {
  if (!need || typeof showSetupTab !== "function") return false;
  showSetupTab(need.target.tab);
  const body = $("#settings-body");
  const { label, find } = need.target;
  // (a named control, else the place; an OBS scene that isn't listed now lands on its line)
  const el = (label ? [...body.querySelectorAll("button, select")].find(b => b.getAttribute("aria-label") === label) : null)
    || (find ? body.querySelector(find) : null);
  if (!el) return false;
  const control = el.matches("button, select") ? el : null;
  // (a time's form and a line's settings are folded away inside the row: open around the control itself)
  if (control && typeof unfoldTo === "function") unfoldTo(control);
  return landOn(el.closest(".dev-row, .conn-row, .toggle-row, .sched-row, .night-part, .game-card") || el, control);
}

/* ============================== how a light looks ============================== */

const RAINBOW = "linear-gradient(90deg, #ff3b5c, #ffb03b, #f6ff3b, #3bff8a, #3bc8ff, #6e5bff, #ff3bd2)";
const FX_LOOK = {
  rainbow: RAINBOW, spectrum: RAINBOW, music_party: RAINBOW, music_spectrum: RAINBOW, music_ripple: RAINBOW,
  music_sparkle: RAINBOW, music_meteor: RAINBOW,
  fire: "linear-gradient(90deg, #7a1000, #ff5a00, #ffb000, #ffd25a)", music_fire: "linear-gradient(90deg, #7a1000, #ff5a00, #ffb000, #ffd25a)",
  aurora: "linear-gradient(90deg, #2bff9a, #2bd3ff, #8a4bff)", music_aurora: "linear-gradient(90deg, #2bff9a, #2bd3ff, #8a4bff)",
  screen: "linear-gradient(90deg, #3a6bff, #ff8a3a, #2bd3c4)",
  screen_sound: "linear-gradient(90deg, #fff0dc, #3a6bff 30%, #2bd3c4 70%, #ff8a3a)",
  daylight: "linear-gradient(90deg, #ff9a45, #ffe0c7, #ffb06a)",
  weather: "linear-gradient(90deg, #ffd68c, #ffe6b4 30%, #8a9fc0 55%, #6f86b0 70%, #c8ced8)",
  app_color: "linear-gradient(90deg, #5865f2, #1db954 35%, #2f80ed 65%, #ff7139)",
  album_colors: "linear-gradient(90deg, #c98a4b, #b0647a 50%, #e8cfa8)",
  follow: "linear-gradient(90deg, #00e5ff, #7c4dff 50%, #ff3bd2)",
  windows_accent: "linear-gradient(90deg, #0078d4, #4cc2ff 50%, #0078d4)",
  candle: "linear-gradient(90deg, #6b2200, #ff7a10, #ffc13a, #ff8a14, #7a2800)",
  ocean: "linear-gradient(90deg, #00125a, #0046a0, #0096a5, #d2f6fa 52%, #0096a5, #00125a)",
  lava: "linear-gradient(90deg, #1a0406, #aa0818, #ff6908 35%, #e11478 62%, #aa0818 80%, #1a0406)",
  storm: "linear-gradient(90deg, #1a2236, #3a4663, #1a2236 55%, #f2f6ff 62%, #3a4663 70%, #1a2236)",
  snow: "linear-gradient(90deg, #07103a, #07103a 20%, #dbe8ff 26%, #07103a 33%, #101e50 55%, #c4d6ff 62%, #07103a 70%, #07103a)",
  string_lights: "linear-gradient(90deg, #f01810, #f01810 12%, #0b0b0b 17%, #18be34 22%, #18be34 33%, #0b0b0b 38%, #ffa018 43%, #ffa018 54%, #0b0b0b 59%, #1846ff 64%, #1846ff 75%, #0b0b0b 80%, #f01810 85%)",
  candy_cane: "repeating-linear-gradient(115deg, #de1224 0 10px, #fff6ee 10px 20px)",
  fireworks: "linear-gradient(90deg, #030510, #030510 14%, #ffbe64 20%, #030510 26%, #030510 36%, #fff4e2 42%, #ff3828 50%, #ffbc28 58%, #38e660 66%, #030510 76%, #030510 84%, #3874ff 90%, #030510)",
  fireflies: "linear-gradient(90deg, #031a20, #031a20 18%, #4a6a1e 24%, #b0dc34 28%, #4a6a1e 33%, #031a20 40%, #052630 58%, #7a9a28 66%, #031a20 74%, #031a20)",
  rain: "linear-gradient(90deg, #0d1526, #0d1526 15%, #324a78 30%, #96beff 34%, #0d1526 40%, #0d1526 58%, #2a4068 72%, #96beff 76%, #0d1526 84%, #0d1526)",
  matrix: "linear-gradient(90deg, #010403, #010403 12%, #cdffd7 17%, #00e641 21%, #006a1c 31%, #020b05 44%, #010403 54%, #cdffd7 66%, #00e641 70%, #006a1c 80%, #020b05 92%)",
  starfield: "linear-gradient(90deg, #ecf2ff, #6a8ae0 5%, #020414 12%, #020414 25%, #5a78d0 32%, #020414 40%, #0a1440 50%, #020414 60%, #5a78d0 68%, #020414 75%, #020414 88%, #6a8ae0 95%, #ecf2ff)",
  disco_ball: "linear-gradient(90deg, #05050c, #05050c 10%, #fffaf0 15%, #05050c 21%, #05050c 38%, #c8c4bc 44%, #05050c 50%, #05050c 64%, #fffaf0 70%, #05050c 76%, #05050c 90%, #aaa8a0 95%, #05050c)",
  plasma: "linear-gradient(90deg, #ff1ea8, #6a3cff 32%, #00d7ff 55%, #8a40ff 78%, #ff1ea8)",
  sunset: "linear-gradient(90deg, #ffa21e, #e84604 14%, #ee388a 50%, #3e2ed0)",
  typing: "linear-gradient(90deg, #1b1430, #00e5ff 28%, #1b1430 48%, #7c4dff 72%, #1b1430)",
  key_heat: "linear-gradient(90deg, #06103a, #06103a 8%, #008296 22%, #ffcd28 40%, #ff3e0a 50%, #ffcd28 60%, #008296 74%, #06103a 90%)",
  pc_load: "linear-gradient(90deg, #2bff6a 0%, #ffd23a 35%, #ff3a2a 70%, #1b2a20 70%)",
  music_organ: "linear-gradient(90deg, #ff2a2a, #2aff5a, #2a6bff)",
  music_show: "linear-gradient(90deg, #00e5ff, #2a4bff, #ff00c8, #ff0040)",
};
/** A color at full strength (brightness is the slider's job, not the fill's). */
function vivid(rgb) {
  const m = Math.max(...rgb);
  return m < 8 ? [48, 48, 54] : rgb.map(v => v * 255 / m);
}
const liveOf = d => (typeof ST !== "undefined" && ST.live[d.id]) || null;

/** The colors a light shows right now, for its card: live frames when an app effect runs. */
function lightColors(d) {
  const live = liveOf(d);
  if (live && live.length) {
    const step = Math.max(1, Math.floor(live.length / 10));
    return live.filter((_, i) => i % step === 0).map(c => rgbToHex(vivid(hexToRgb(c) || [0, 0, 0])));
  }
  return null;
}
function fillFor(d) {
  const st = d.state, live = lightColors(d);
  if (live) return live.length > 1 ? `linear-gradient(90deg, ${live.join(", ")})` : live[0];
  const mineFill = fxMineColors(st);
  if (mineFill) return `linear-gradient(90deg in oklch, ${mineFill.join(", ")})`;      // (a look in your own colors)
  if (st.mode === "effect" && st.effect === "my_keyboard") {      // (the painted keys, side by side)
    const painted = [...new Set(Object.values(st.paint || {}).filter(c => hexToRgb(c)))].slice(0, 8);
    if (painted.length > 1) return `linear-gradient(90deg, ${painted.join(", ")})`;
    return painted[0] || (hexToRgb(st.paint_base) ? st.paint_base : "#505050");
  }
  if (st.mode === "effect" && FX_LOOK[st.effect]) return FX_LOOK[st.effect];
  // (the Gradient look blends through the hues between its colors, as CSS does in oklch)
  if (st.mode === "effect" && st.effect === "gradient") return `linear-gradient(90deg in oklch, ${st.color}, ${st.color2 || st.color})`;
  if (st.mode === "effect" || st.mode === "native") return `linear-gradient(90deg, ${st.color}, ${st.color2 || st.color})`;
  return hexToRgb(st.color) ? st.color : "#ffffff";
}
function glowColor(d) {
  const live = lightColors(d);
  if (live) return rgbToHex(vivid(average(live.map(hexToRgb))));
  return hexToRgb(d.state.color) ? d.state.color : "#8a6bff";
}

function typeIcon(d) {
  const text = `${d.name} ${d.label || ""}`.toLowerCase();
  if (d.kind === "nanoleaf") return "panels";
  if (d.kind === "qmk" || /keyboard/.test(text)) return "keyboard";
  if (d.kind === "asrock_gpu" || /\bgpu\b|graphics|radeon|geforce/.test(text)) return "gpu";
  if (d.group === "pc") return /mouse|mat\b|mousemat|pad|cloth|strip/.test(text) ? "strip" : "fan";
  if ((d.pixels || 0) <= 1) return "bulb";
  return "strip";
}

/* "Pulse with the music" (glowstage/pulse.py) works on the everyday looks and on a plain color; the music looks and the
   light show already move to the sound, and a light's built-in effect runs on the light itself. */
function pulsesWithMusic(st) {
  if (!st || !(st.pulse > 0) || !st.on || st.mode === "native") return false;
  const fx = st.mode === "effect" && S.data && S.data.effects.find(e => e.id === st.effect);
  return !(fx && (fx.group === "music" || fx.id === "screen_sound"));
}

function stripMeta(d) {
  if (d.paired === false) return { text: "Not paired", warn: true };
  if (!d.online) return { text: d.error || "Offline", warn: true };
  if (!d.state.on) return { text: "Off" };
  let what = "Color";
  if (d.state.mode === "effect") {
    const fx = S.data.effects.find(e => e.id === d.state.effect);
    what = fx ? fx.name : "Effect";
  } else if (d.state.mode === "native") {
    const list = S.native[d.id] && S.native[d.id].effects;
    const fx = list && list.find(e => String(e.id) === String(d.state.native));
    what = fx ? fx.name : "Built-in effect";
  }
  return { text: `${what} · ${d.state.brightness}%${pulsesWithMusic(d.state) ? " · pulses with the music" : ""}` };
}

/* ============================== sliders ============================== */

function setSlider(el, v, fillCss, off) {
  el.style.setProperty("--v", (v / 100).toFixed(3));
  el.setAttribute("aria-valuenow", v);
  if (!el.hasAttribute("data-own-valuetext")) el.setAttribute("aria-valuetext", `${v} percent`);    // (the number alone does not say what it is a number of)
  if (fillCss) el.style.setProperty("--fill", fillCss);
  el.classList.toggle("is-off", !!off);
}

/** A plain range input (speed, pulse strength): its value with what it is a number of, for a screen reader. */
function rangeText(el) { el.setAttribute("aria-valuetext", `${el.value} percent`); }

/** A horizontal pill slider: drag, click or arrow keys. */
function bindSlider(el, key, onValue, min = 0) {
  // (a share of the slider's own width: both numbers are on the screen's scale, so "Text and control size" changes nothing here)
  const at = e => { const r = el.getBoundingClientRect(); return Math.round(clamp((e.clientX - r.left) / r.width, 0, 1) * 100); };
  const set = v => { v = clamp(Math.round(v), min, 100); setSlider(el, v); onValue(v); };
  el.addEventListener("pointerdown", e => {
    e.stopPropagation();
    el.setPointerCapture(e.pointerId);
    S.dragging = key;
    el.classList.add("is-dragging");
    set(at(e));
  });
  el.addEventListener("pointermove", e => { if (el.hasPointerCapture(e.pointerId)) set(at(e)); });
  const end = () => { S.dragging = null; el.classList.remove("is-dragging"); S.quietUntil = Date.now() + 900; };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  el.addEventListener("lostpointercapture", () => { if (S.dragging === key) end(); });     // (capture lost without an up: the drag must still end)
  el.addEventListener("click", e => e.stopPropagation());
  el.addEventListener("keydown", e => {
    const cur = Number(el.getAttribute("aria-valuenow")) || 0;
    const step = { ArrowUp: 5, ArrowRight: 5, ArrowDown: -5, ArrowLeft: -5, PageUp: 20, PageDown: -20 }[e.key];
    if (step) { e.preventDefault(); set(cur + step); }
    if (e.key === "Home") set(min);
    if (e.key === "End") set(100);
  });
}

/* ============================== home ============================== */

function renderHome() {
  const devs = visible();
  const on = devs.filter(d => d.online && d.state.on);
  // (the count says how it is; the switch and the slider go by the lights they reach, not the ones you leave alone)
  const free = devs.filter(d => !isLocked(d.id));
  const freeOn = free.filter(d => d.online && d.state.on);
  const anyOn = freeOn.length > 0;
  const left = devs.length - free.length;
  // (one status line: the count, then the parts that lead somewhere; the light show part is its own button)
  const count = homeCount(on.length, devs.length, left, false);
  setText($("#home-count"), count);
  $("#home-sub").classList.toggle("has-count", !!count);
  $("#home-sub").hidden = !S.data.devices.length;     // (the status line is about lights)
  $("#show-line").hidden = !(devs.length && S.data.show);
  $("#home-empty").hidden = devs.length > 0;
  if (!devs.length) { renderNoLights($("#home-empty")); renderStart(); }
  else findDone("");
  // (with no lights these would do nothing: only the empty state and what it points to is left)
  for (const id of ["#home-actions", "#home-presets-head", "#quick-presets"]) $(id).hidden = !devs.length;
  renderLastChange();
  renderAutomaticLine();
  renderHomeNotes();
  renderTimersButton();
  renderUpcoming();
  upcomingMaybeStale();
  $("#master").hidden = !devs.length;
  const power = $("#all-power");
  power.querySelector("span").textContent = anyOn ? "All off" : "All on";
  power.classList.toggle("btn-primary", !anyOn);
  const avg = free.length ? Math.round(free.reduce((a, d) => a + d.state.brightness, 0) / free.length) : 100;
  if (S.dragging !== "__all") {
    const colors = freeOn.slice(0, 8).map(glowColor);
    setSlider($("#master-slider"), avg, colors.length > 1 ? `linear-gradient(90deg, ${colors.join(", ")})` : colors[0] || "var(--text)", !anyOn);
  }
  $("#master-value").textContent = !free.length ? "Every light is left alone" : anyOn ? `${avg}% brightness` : "Off";
  renderQuickPresets();
  renderTiles();
}

function makeTile(id) {
  // (a group of controls, not one big button around them: the name and the details are the button that opens the panel)
  const tile = h("div", { class: "tile", "data-id": id, role: "group" });
  const power = h("button", { class: "tile-power", type: "button" }, icon("power"));
  const pair = h("button", { class: "tile-pair", type: "button", text: "Pair" });
  const slider = h("div", { class: "slider", role: "slider", tabindex: "0", "aria-valuemin": "0", "aria-valuemax": "100" },
    h("div", { class: "slider-fill" }));
  // (a light that is left alone shows a padlock button: the marker, and the way back; it is only there while that is so,
  // so the status line gets the room. Leaving a light alone is done in its own panel and in Setup → Lights)
  const lock = h("button", { class: "tile-lock", type: "button", hidden: true }, icon("lock"));
  tile.append(
    h("div", { class: "tile-top" },
      h("span", { class: "tile-icon" }),
      h("button", { class: "tile-text tile-open", type: "button" },
        h("span", { class: "tile-name" }),
        h("span", { class: "tile-meta" })),
      pair, lock, power),
    slider);
  tile.addEventListener("click", e => {
    if (e.target.closest(".tile-power, .tile-pair, .tile-lock")) return;
    selectStrip(id, e.ctrlKey || e.shiftKey || e.metaKey);
  });
  power.addEventListener("click", () => toggleStrip(id));
  lock.addEventListener("click", () => toggleLock(id));
  pair.addEventListener("click", () => openPairDialog(byId(id)));
  bindSlider(slider, id, v => send([id], { brightness: v }, "bri:" + id, true));
  return tile;
}

/** Leave a light alone (or let Glowstage change it again). */
async function toggleLock(id) {
  const d = byId(id);
  if (!d) return;
  const want = !isLocked(id), now = S.data.locked || [];
  S.data.locked = want ? [...now, id] : now.filter(x => x !== id);
  S.quietUntil = Date.now() + 900;
  render();
  const r = await callRaw("set_locked", id, want);
  S.quietUntil = 0;
  refresh(true);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
  toast(want ? `${d.name} is left alone` : `Glowstage can change ${d.name} again`);
}

/** The padlock on a tile: there only while the light is left alone, and then it says so and lets Glowstage change the light again. */
function paintLock(btn, d) {
  const on = isLocked(d.id);
  btn.hidden = !on;
  btn.setAttribute("aria-pressed", "true");
  btn.setAttribute("aria-label", `${d.name} is left alone: click to let Glowstage change it`);
  btn.title = "Left alone: click to let Glowstage change it";
}

/** The "Leave alone" button in the light's own panel (one light picked). */
function paintSheetLock(btn, d) {
  const on = isLocked(d.id);
  btn.hidden = !d;
  btn.setAttribute("aria-pressed", String(on));
  btn.setAttribute("aria-label", on ? `Let Glowstage change ${d.name} again` : `Leave ${d.name} alone`);
  btn.title = on ? "Let Glowstage change this light again" : "All lights, groups, presets and everything automatic skip this light";
  btn.classList.toggle("is-on", on);
  btn.querySelector("use").setAttribute("href", on ? "#i-lock" : "#i-unlock");
}

function updateTile(node, d) {
  const st = d.state, on = st.on && d.online;
  node.classList.toggle("is-off", !st.on);
  node.classList.toggle("is-offline", !d.online);
  node.classList.toggle("is-selected", !!S.selected && S.selected.includes(d.id));
  node.style.setProperty("--c", glowColor(d));
  node.style.setProperty("--lit", on ? (0.35 + 0.65 * st.brightness / 100).toFixed(2) : 0);
  const ic = typeIcon(d), box = $(".tile-icon", node);
  if (box.dataset.icon !== ic) { box.dataset.icon = ic; fill(box, icon(ic)); }
  $(".tile-name", node).textContent = d.name;
  node.setAttribute("aria-label", d.name);
  const open = $(".tile-open", node);
  open.title = d.name;      // (a long name wraps to two lines and is cut after that: the whole name is in the tooltip)
  open.setAttribute("aria-label", `${d.name}${isLocked(d.id) ? ", left alone" : ""}, open color and effects`);
  open.setAttribute("aria-pressed", String(!!S.selected && S.selected.includes(d.id)));
  const meta = stripMeta(d), metaEl = $(".tile-meta", node);
  metaEl.textContent = meta.text;
  metaEl.title = meta.text;
  metaEl.classList.toggle("is-warn", !!meta.warn);
  const needsPair = d.paired === false;
  $(".tile-pair", node).hidden = !needsPair;
  paintLock($(".tile-lock", node), d);
  node.classList.toggle("is-locked", isLocked(d.id));
  const power = $(".tile-power", node);
  power.hidden = needsPair;
  power.classList.toggle("is-on", on);      // (a light that doesn't answer lights nothing, whatever it was last told)
  power.setAttribute("aria-label", st.on ? `Turn ${d.name} off` : `Turn ${d.name} on`);
  power.title = st.on ? "Turn off" : "Turn on";
  const slider = $(".slider", node);
  slider.setAttribute("aria-label", `Brightness, ${d.name}`);
  if (S.dragging !== d.id) setSlider(slider, st.brightness, fillFor(d), !on);
}

function renderTiles() {
  const host = $("#light-groups");
  renderMyGroups(host);
  if (!S.groups) {
    S.groups = {};
    for (const [key, title] of [["pc", "In your PC"], ["room", "In your room"]]) {
      const grid = h("div", { class: "tiles" }), count = h("span", { class: "count" });
      const where = key === "pc" ? "in your PC" : "in your room";
      const slider = h("div", { class: "slider", role: "slider", tabindex: "0", "aria-valuemin": "0", "aria-valuemax": "100", "aria-label": `Brightness, lights ${where}` },
        h("div", { class: "slider-fill" }));
      const power = h("button", { class: "tile-power", type: "button" }, icon("power"));
      // (the title is the button that opens the panel for these lights, with an arrow after it like the rows of "What's switched on")
      const open = h("button", { class: "section-open", type: "button", "aria-label": `Color and effects for the lights ${where}`, title: "Color & effects for these lights" },
        h("span", { class: "section-title", text: title }), count, h("span", { class: "section-arrow", "aria-hidden": "true", text: "\u203a" }));
      const tools = h("div", { class: "group-tools" }, slider, power);
      const sec = h("section", { class: "light-group" }, h("div", { class: "section-head" }, h("h2", {}, open), tools), grid);
      S.groups[key] = { sec, grid, count, slider, power, where };
      bindSlider(slider, "__" + key, v => send(groupIds(key), { brightness: v }, "bri:__" + key));
      power.addEventListener("click", () => toggleGroup(key));
      open.addEventListener("click", () => {
        const ids = unlocked(groupIds(key));       // (a group's look skips the lights you leave alone: pick one of those to change it)
        if (!ids.length) return toast("Every light here is left alone. Pick one to change it.");
        S.selected = ids; S.targetName = ""; openSheet();
      });
      host.append(sec);
    }
  }
  const devs = visible();
  for (const [key, g] of Object.entries(S.groups)) {
    const members = devs.filter(d => (d.group === "pc" ? "pc" : "room") === key);
    g.sec.hidden = !members.length;
    g.count.textContent = members.length;
    // The group's own controls: average brightness of the lights that are on, and one power button.
    // (the switch and the slider go by the lights they reach: not the ones you leave alone)
    const reach = members.filter(d => !isLocked(d.id));
    const lit = reach.filter(d => d.online && d.state.on);
    const base = lit.length ? lit : reach;
    const avg = base.length ? Math.round(base.reduce((a, d) => a + d.state.brightness, 0) / base.length) : 100;
    if (S.dragging !== "__" + key) {
      const colors = lit.slice(0, 8).map(glowColor);
      setSlider(g.slider, avg, colors.length > 1 ? `linear-gradient(90deg, ${colors.join(", ")})` : colors[0] || "var(--text)", !lit.length);
    }
    g.power.classList.toggle("is-on", lit.length > 0);
    g.power.style.setProperty("--c", lit.length ? glowColor(lit[0]) : "#888");
    g.power.setAttribute("aria-label", `Turn the lights ${g.where} ${lit.length ? "off" : "on"}`);
    g.power.title = lit.length ? "Turn off" : "Turn on";
    for (const d of members) if (!S.tiles.has(d.id)) S.tiles.set(d.id, makeTile(d.id));
    const order = members.map(d => d.id);
    if ([...g.grid.children].map(n => n.dataset.id).join("|") !== order.join("|")) fill(g.grid, order.map(id => S.tiles.get(id)));
  }
  for (const [id, node] of S.tiles) if (!devs.some(d => d.id === id)) { node.remove(); S.tiles.delete(id); }
  for (const d of devs) updateTile(S.tiles.get(d.id), d);
}

/* Live colors: while app effects run, the cards follow the lights about 10 times a second. */
let tilesFrame = 0;
function liveTiles(ts) {
  requestAnimationFrame(liveTiles);
  if (S.page !== "home" || !S.data || ts - tilesFrame < (STILL.matches ? 400 : 100) || typeof ST === "undefined" || !Object.keys(ST.live).length) return;
  tilesFrame = ts;
  for (const d of visible()) {
    if (!liveOf(d)) continue;
    const node = S.tiles.get(d.id);
    if (!node) continue;
    node.style.setProperty("--c", glowColor(d));
    if (S.dragging !== d.id) $(".slider", node).style.setProperty("--fill", fillFor(d));
  }
}

function selectStrip(id, additive) {
  S.targetName = "";
  if (id === "__all") S.selected = null;
  else if (additive) {
    const cur = new Set(S.selected || []);
    cur.has(id) ? cur.delete(id) : cur.add(id);
    S.selected = cur.size ? [...cur] : null;
  } else S.selected = [id];
  if (id !== "__all") openSheet();
  else render();
}

function toggleStrip(id) {
  if (id === "__all") {
    if (!visible().length) return noLights();
    const reach = visible().filter(d => !isLocked(d.id));
    if (!reach.length) return toast("Every light is left alone");
    const anyOn = reach.some(d => d.state.on && d.online);
    const left = visible().length - reach.length;
    applyNow(null, { on: !anyOn }).then(done => {
      if (done && anyOn) undoable(`All lights are off${left ? ` · ${left} left alone` : ""}`);
      else if (done && !reach.some(d => d.online)) toast("No light is answering right now, so nothing lit up. Check that they have power and are on your network.");
    });
    return;
  }
  const d = byId(id);
  if (!d) return;
  if (d.paired === false) return openPairDialog(d);
  send([id], { on: !d.state.on }, "on:" + id, true);
}

/* ---- your own groups on Home: a compact card each, above the PC and room sections ---- */

/** The lights of one of your groups that are here now (the group's ids can hold lights that are gone). */
const myGroupIds = g => g.ids.filter(id => { const d = byId(id); return d && !d.hidden; });
const myGroup = name => ((S.data && S.data.groups) || []).find(g => g.name === name);

function makeGroupCard(name) {
  const power = h("button", { class: "tile-power", type: "button" }, icon("power"));
  const slider = h("div", { class: "slider", role: "slider", tabindex: "0", "aria-valuemin": "0", "aria-valuemax": "100", "aria-label": `Brightness, ${name}` },
    h("div", { class: "slider-fill" }));
  // (built like a light's tile: a group of controls, in which the name and the details are the button that opens the panel)
  const open = h("button", { class: "tile-text tile-open", type: "button", title: name }, h("span", { class: "tile-name", text: name }), h("span", { class: "tile-meta" }));
  const card = h("div", { class: "tile group-card", "data-name": name, role: "group", "aria-label": name },
    h("div", { class: "tile-top" },
      h("span", { class: "tile-icon" }, icon("presets")),
      open, power),
    slider);
  const ids = () => { const g = myGroup(name); return g ? myGroupIds(g) : []; };
  bindSlider(slider, "__g:" + name, v => send(ids(), { brightness: v }, "bri:__g:" + name));
  power.addEventListener("click", () => toggleMyGroup(name));
  card.addEventListener("click", e => {
    if (e.target.closest(".tile-power, .slider")) return;
    const here = ids();
    if (!here.length) return;          // (all its lights are gone: there is nothing to open)
    const free = unlocked(here);
    if (!free.length) return toast("Every light in this group is left alone. Pick one to change it.");
    if (!e.target.closest(".tile-open")) open.focus({ preventScroll: true });      // (a click beside the name: the panel still keeps this tile in place, and gives the focus back to it)
    S.selected = free; S.targetName = name; openSheet();
  });
  return { card, power, slider, open };
}

function renderMyGroups(host) {
  const list = (S.data && S.data.groups) || [];
  if (!S.mine) {
    const grid = h("div", { class: "group-cards" }), count = h("span", { class: "count" });
    const sec = h("section", { class: "light-group my-groups", hidden: true }, h("div", { class: "section-head" }, h("h2", {}, "Your groups", count)), grid);
    S.mine = { sec, grid, count, cards: new Map() };
    host.prepend(sec);
  }
  const mine = S.mine;
  mine.sec.hidden = !list.length;
  mine.count.textContent = list.length;
  for (const g of list) if (!mine.cards.has(g.name)) mine.cards.set(g.name, makeGroupCard(g.name));
  for (const [name, c] of mine.cards) if (!list.some(g => g.name === name)) { c.card.remove(); mine.cards.delete(name); }
  const order = list.map(g => g.name);
  if ([...mine.grid.children].map(n => n.dataset.name).join("\n") !== order.join("\n")) fill(mine.grid, order.map(n => mine.cards.get(n).card));
  for (const g of list) {
    const c = mine.cards.get(g.name), members = myGroupIds(g).map(byId);
    // ("N of M on" says how it is, locked lights included; the switch and the slider go by the lights they reach)
    const shown = members.filter(d => d.online && d.state.on);
    const reach = members.filter(d => !isLocked(d.id));
    const lit = reach.filter(d => d.online && d.state.on);
    const base = lit.length ? lit : reach;
    const avg = base.length ? Math.round(base.reduce((a, d) => a + d.state.brightness, 0) / base.length) : 100;
    const left = members.length - reach.length;
    c.card.classList.toggle("is-off", !shown.length);
    c.card.classList.toggle("is-offline", !members.length);
    c.card.style.setProperty("--c", lit.length ? glowColor(lit[0]) : shown.length ? glowColor(shown[0]) : "#888");
    c.card.style.setProperty("--lit", shown.length ? (0.35 + 0.65 * avg / 100).toFixed(2) : 0);
    const meta = !members.length ? "No lights right now" : `${shown.length} of ${members.length} on${left ? ` · ${left} left alone` : ""}`;
    $(".tile-meta", c.card).textContent = meta;
    const picked = !!S.selected && S.targetName === g.name;      // (the panel is open for this group)
    c.card.classList.toggle("is-selected", picked);
    c.open.setAttribute("aria-label", members.length ? `${g.name}, ${meta}, open color and effects` : `${g.name}, ${meta.toLowerCase()}`);
    c.open.setAttribute("aria-pressed", String(picked));
    c.open.disabled = !members.length;
    c.power.hidden = c.slider.hidden = !members.length;
    c.power.classList.toggle("is-on", lit.length > 0);
    c.power.setAttribute("aria-label", `Turn ${g.name} ${lit.length ? "off" : "on"}`);
    c.power.title = lit.length ? "Turn off" : "Turn on";
    if (S.dragging !== "__g:" + g.name) {
      const colors = lit.slice(0, 8).map(glowColor);
      setSlider(c.slider, avg, colors.length > 1 ? `linear-gradient(90deg, ${colors.join(", ")})` : colors[0] || "var(--text)", !lit.length);
    }
  }
}

/* A group's power button: off if any of its lights is on, else on. The app remembers the lights
   first (even for a group of one light), so Undo works after it. */
async function toggleMyGroup(name) {
  const g = myGroup(name);
  const all = g ? myGroupIds(g) : [];
  if (!all.length) return;
  const ids = unlocked(all);          // (a light you leave alone stays as it is, and doesn't decide which way the switch goes)
  if (!ids.length) return toast("Every light in this group is left alone");
  const anyOn = ids.some(id => { const d = byId(id); return d.online && d.state.on; });
  for (const id of ids) byId(id).state.on = !anyOn;
  S.quietUntil = Date.now() + 900;
  render();
  const r = await callRaw("group_power", name, !anyOn);
  S.quietUntil = 0;
  refresh(true);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
  const left = all.length - ids.length;
  if (anyOn) undoable(`${name} is off${left ? ` · ${left} left alone` : ""}`);
  else if (left) toast(`${name} is on · ${left} left alone`);
}

/* The lights of one group on Home ("pc" or "room"), as their ids. */
const groupIds = key => visible().filter(d => (d.group === "pc" ? "pc" : "room") === key).map(d => d.id);

/* A group's power button: off if any of its lights is on, else on. Off offers Undo, like All off
   (the app remembers the lights before a group switches). */
function toggleGroup(key) {
  const all = groupIds(key), ids = unlocked(all);
  if (!ids.length) return toast("Every light here is left alone");
  const anyOn = ids.some(id => { const d = byId(id); return d.online && d.state.on; });
  send(all, { on: !anyOn }, "on:__" + key);      // (all of them: the app leaves the locked ones out, and remembers for Undo as before)
  const left = all.length - ids.length;
  if (anyOn) undoable((key === "pc" ? "The lights in your PC are off" : "The lights in your room are off") + (left ? ` · ${left} left alone` : ""));
}

/* ============================== presets ============================== */

const isMusicPreset = p => (p.effects || []).some(e => e.startsWith("music_"));
const PRESET_PALETTES = {
  rainbow: ["#ff3b5c", "#ffb03b", "#3bff8a", "#3bc8ff", "#8a5bff"], spectrum: ["#ff3b5c", "#3bff8a", "#3bc8ff", "#ff3bd2"],
  music_party: ["#ff2f92", "#ffb03b", "#3bc8ff", "#8a5bff"], music_spectrum: ["#3bff8a", "#3bc8ff", "#ff3bd2"],
  music_ripple: ["#2b6bff", "#00e5ff", "#ff2f92"], music_sparkle: ["#ffd23b", "#ff3bd2", "#3bc8ff"],
  music_meteor: ["#ff5f3b", "#ffd23b", "#3b6bff"], screen: ["#3a6bff", "#ff8a3a", "#2bd3c4"],
  daylight: ["#ffe6cc", "#ff8a3a", "#ffc27a", "#c2541a"],
  weather: ["#ffd68c", "#8a9fc0", "#6f86b0", "#c8ced8"],
  app_color: ["#5865f2", "#1db954", "#2f80ed", "#ff7139"],
  album_colors: ["#c98a4b", "#b0647a", "#e8cfa8"],
  follow: ["#00e5ff", "#7c4dff", "#ff3bd2"],
  windows_accent: ["#0078d4", "#4cc2ff", "#005a9e"],
  fire: ["#ffd25a", "#ff5a00", "#8a1500"], music_fire: ["#ffd25a", "#ff5a00", "#8a1500"],
  aurora: ["#2bff9a", "#2bd3ff", "#8a4bff"], music_aurora: ["#2bff9a", "#2bd3ff", "#8a4bff"],
  music_organ: ["#ff2a2a", "#2aff5a", "#2a6bff"], music_show: ["#00e5ff", "#ff00c8", "#2a4bff", "#ff0040"],
};
const shade = (hex, f) => rgbToHex((hexToRgb(hex) || [128, 128, 128]).map(v => f >= 0 ? v + (255 - v) * f : v * (1 + f)));

/** The art on a preset's card: a soft blend of its colors, like light falling on a wall. */
function presetArt(p) {
  if (p.off) return "linear-gradient(135deg, #24252b, #141418)";
  const fx = (p.effects || []).find(e => PRESET_PALETTES[e]);
  const c = fx ? PRESET_PALETTES[fx] : (p.colors || []).filter(hexToRgb);
  if (!c.length) return "linear-gradient(135deg, #3a3b44, #1a1b20)";
  if (c.length === 1) {
    return `radial-gradient(120% 130% at 20% 0%, ${shade(c[0], 0.35)}, ${c[0]} 45%, ${shade(c[0], -0.55)} 100%)`;
  }
  const spots = [["0% 0%", 0], ["100% 10%", 1], ["30% 110%", 2], ["100% 100%", 3]];
  return spots.slice(0, Math.max(2, Math.min(4, c.length)))
    .map(([at, i]) => `radial-gradient(90% 110% at ${at}, ${c[i % c.length]} 0%, transparent 70%)`).join(", ")
    + `, linear-gradient(135deg, ${shade(c[0], -0.4)}, ${shade(c[1 % c.length], -0.4)})`;
}

/* Drag a preset onto another to give it that one's place: the tray menu, Home and hotkeys 1-9
   follow the order. (Keyboard: Move earlier / later / to the top in its menu.) */
function presetDrag(card, p) {
  const clear = () => card.classList.remove("drop-before", "drop-after");
  card.draggable = true;
  card.addEventListener("dragstart", e => {
    S.dragPreset = p.name;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", p.name);
    card.classList.add("is-dragging");
  });
  card.addEventListener("dragend", () => {
    S.dragPreset = null;
    document.querySelectorAll(".preset.is-dragging, .preset.drop-before, .preset.drop-after")
      .forEach(el => el.classList.remove("is-dragging", "drop-before", "drop-after"));
  });
  card.addEventListener("dragover", e => {
    const from = S.dragPreset;
    if (!from || from === p.name) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    const names = S.data.presets.map(x => x.name);
    const later = names.indexOf(from) < names.indexOf(p.name);    // (it lands after this one)
    card.classList.toggle("drop-after", later);
    card.classList.toggle("drop-before", !later);
  });
  card.addEventListener("dragleave", e => { if (!card.contains(e.relatedTarget)) clear(); });
  card.addEventListener("drop", async e => {
    e.preventDefault();
    clear();
    const from = S.dragPreset;
    if (!from || from === p.name) return;
    const names = S.data.presets.map(x => x.name);
    const to = names.indexOf(p.name);
    const r = await callRaw("move_preset", from, to - names.indexOf(from));
    if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
    refresh(true);
    toast(`${from} is now number ${to + 1}`);
  });
  return card;
}

function presetCard(p, opts) {
  const active = S.data && S.data.activePreset === p.name;
  // (opts.noDrag: while the Presets page is filtered, dragging to reorder is off: the order on screen is not the real order)
  const drag = opts && opts.noDrag === true ? (c => c) : (c => presetDrag(c, p));
  // (two real buttons side by side, not one inside the other: the card applies it, the dots open its menu)
  return drag(h("div", { class: "preset" + (active ? " is-active" : "") },
    h("button", {
      class: "preset-main", type: "button", "aria-pressed": active ? "true" : "false",
      "aria-label": p.name + (p.lights ? `, sets ${p.lights} of ${nLights(visible().length)}` : "") + (isMusicPreset(p) ? ", moves to the music" : ""),
      title: `Apply ${p.name}` + (p.split ? " (one look for your PC, another for your room)" : ""),
      onclick: () => applyPreset(p),
    },
      h("span", { class: "preset-art", style: `background:${presetArt(p)}` }),
      active ? h("span", { class: "preset-on", text: "On" }) : null,
      h("span", { class: "preset-name", text: p.name }),
      isMusicPreset(p) ? h("span", { class: "preset-kind", title: "Moves to the music" }, icon("music")) : null,
      p.lights ? h("span", { class: "preset-some" + (isMusicPreset(p) ? " with-kind" : ""), text: String(p.lights),
        title: `Sets ${p.lights} of ${nLights(visible().length)}` }) : null),
    h("button", {
      class: "preset-x", type: "button", "aria-label": `More for ${p.name}: rename, update, move, delete`,
      title: "Rename, update, move or delete",
      onclick: () => openPresetMenu(p),
    }, icon("more"))));
}

/** Which lights a preset sets, in words ("Sets 3 lights: Bureau, Monitor, Shapes"). */
function presetSets(p) {
  if (p.builtIn) return p.split ? "Sets every light (your PC and your room each their own way)" : "Sets every light";
  if (!p.ids) return "Sets every light";
  const names = p.ids.map(id => (byId(id) || {}).name).filter(Boolean);
  const n = names.length;
  if (!n) return "Sets no light that's still here";
  const list = n > 4 ? `${names.slice(0, 2).join(", ")} and ${n - 2} more` : n > 1 ? `${names.slice(0, -1).join(", ")}, ${names[n - 1]}` : names[0];
  return `Sets ${n} ${n === 1 ? "light" : "lights"}: ${list}`;
}

/** A preset's own menu: its name, then what you can do with it (most used first), Delete apart at the bottom.
 *  A name typed but not yet saved goes first with whatever you choose, so it is never dropped without a word. */
function openPresetMenu(p) {
  let name = p.name, renaming = null, moving = false;
  const current = () => S.data.presets.find(x => x.name === name) || p;
  // (earlier and later go past the neighbour you see, in the preset's own group: its place in your list is that one's)
  const places = () => {
    const names = S.data.presets.map(x => x.name), at = names.indexOf(name);
    const group = presetSections(S.data.presets).map(([, , list]) => list.map(x => x.name)).find(list => list.includes(name)) || [];
    return { at, total: names.length, before: names.indexOf(group[group.indexOf(name) - 1]), after: names.indexOf(group[group.indexOf(name) + 1]) };
  };
  // (what it sets, and its key only when pressing it would work: hotkeys on, and no other program has it)
  const about = () => {
    const key = presetKey(name, places().at);
    const works = key && (S.data.settings || {}).hotkeys && !(S.data.hotkeysTaken || []).some(t => t.key === key);
    return presetSets(current()) + (works ? ` · ${key} switches it on` : "");
  };
  const complain = text => { const el = $("#modal-error"); el.textContent = text; el.hidden = !text; };
  const changed = () => input.value.trim() !== name;
  // (the app's answer can be a moment behind: ask until the list shows what was done)
  const fresh = async done => { for (let i = 0; i < 10; i++) { await refresh(true); if (done()) return; } };
  const act = async (fn, ...args) => {
    const r = await callRaw(fn, ...args);
    if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return false; }
    refresh(true);
    return true;
  };
  /** Saves the typed name if it is another one: "" when done (or nothing to do), else what is wrong. */
  const commit = () => renaming || (renaming = (async () => {
    const to = input.value.trim();
    if (to === name) return "";
    if (!to) return "Give the preset a name.";
    const r = await callRaw("rename_preset", name, to);
    if (!r || r.ok === false) return (r && r.error) || "That didn't work";
    name = to;
    input.value = to;
    $("#modal-title").textContent = to;
    toast(`Renamed to ${to}`);
    await fresh(() => S.data.presets.some(x => x.name === to));
    return "";
  })().finally(() => { renaming = null; }));
  /** commit() before a row does its thing: false (and the reason in view) when the name can't be saved. */
  const ready = async () => {
    const err = await commit();
    complain(err);
    if (!err) paint();
    return !err;
  };
  const rename = async () => {
    if (!changed() || !await ready()) return;
    if (document.activeElement === renameButton) input.focus();      // (the button is off now)
  };

  const input = h("input", { class: "text-input preset-name-input", value: p.name, maxlength: "40", "aria-label": "Name",
    oninput: () => { complain(""); renameButton.disabled = !changed(); },
    onkeydown: e => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); rename(); }
      else if (e.key === "Escape" && changed()) {      // (the first Escape puts the old name back; the next one closes)
        e.preventDefault(); e.stopPropagation();
        input.value = name; complain(""); renameButton.disabled = true;
      }
    } });
  const renameButton = h("button", { class: "btn", type: "button", text: "Rename", onclick: rename });
  const aboutLine = h("p", { class: "hint preset-about" });
  const placeLine = h("span", { class: "preset-row-sub", role: "status" });
  const saveLine = h("span", { class: "preset-row-sub" });
  const row = (label, sub, run) => h("button", { class: "preset-row", type: "button", onclick: run },
    h("span", { class: "preset-row-label", text: label }),
    typeof sub === "string" ? h("span", { class: "preset-row-sub", text: sub }) : sub);

  const move = async (button, where) => {
    if (moving) return;
    moving = true;
    try {
      if (!await ready()) return;
      const now = places(), to = where === "top" ? 0 : where === "earlier" ? now.before : now.after;
      if (to < 0 || to === now.at) return;
      const held = document.activeElement === button;
      if (!await act("move_preset", name, to - now.at)) return;
      await fresh(() => S.data.presets.findIndex(x => x.name === name) === to);
      paint();      // (its line says the new number, also to a screen reader)
      // (a button that can go no further switches off: the focus goes to the one beside it)
      if (held && button.disabled) {
        const i = moves.indexOf(button);
        const next = [i - 1, i + 1, i - 2, i + 2].map(n => moves[n]).find(b => b && !b.disabled);
        (next || input).focus();
      } else if (held) button.focus();
    } finally { moving = false; }
  };
  const moveButton = (text, label, where) => {
    const b = h("button", { class: "btn btn-sm", type: "button", text, "aria-label": label, onclick: () => move(b, where) });
    return b;
  };
  const moves = [moveButton("To the top", "Move to the top", "top"), moveButton("Earlier", "Move earlier", "earlier"), moveButton("Later", "Move later", "later")];
  /** Everything that follows from the name and the place, written into the dialog that is there (the buttons stay, so does the focus). */
  function paint() {
    const now = places();
    setText(aboutLine, about());
    setText(placeLine, `Number ${now.at + 1} of ${now.total}`);
    setText(saveLine, current().ids ? "Its lights get their color as they are now" : "It gets your lights as they are now");
    moves[0].disabled = now.at === 0;
    moves[1].disabled = now.before < 0;
    moves[2].disabled = now.after < 0;
    renameButton.disabled = !changed();
  }
  paint();

  openModal({
    title: p.name,
    body: h("div", { class: "preset-menu" },
      h("label", { class: "field-label", text: "Name" }),
      h("div", { class: "preset-name-row" }, input, renameButton),
      aboutLine,
      h("div", { class: "preset-rows" },
        row("Save my lights into it", saveLine, async () => {
          if (await ready() && await act("save_preset", name)) { closeModal(); presetGone(current().ids ? `${name} now has its lights as they are` : `${name} now has your lights as they are`); }
        }),
        row("Make a copy", "A copy right after it, to change without losing this one", async () => {
          if (!await ready()) return;
          const r = await callRaw("duplicate_preset", name);
          if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
          await fresh(() => S.data.presets.some(x => x.name === r.result));
          const copy = S.data.presets.find(x => x.name === r.result);
          if (copy) openPresetMenu(copy);                 // (to name it right away)
          toast(`Made ${r.result}`);
        }),
        h("div", { class: "preset-row preset-move", role: "group", "aria-label": "Move" },
          h("span", { class: "preset-row-text" }, h("span", { class: "preset-row-label", text: "Move" }), placeLine),
          h("span", { class: "preset-move-buttons" }, moves)),
        h("details", { class: "fold preset-share" },
          h("summary", { text: "Share or start it from elsewhere" }),
          h("div", { class: "fold-body preset-rows" },
            row("Copy as a code", "A short text to paste on Reddit or Discord: it holds the looks, never your light names",
              async () => { if (await ready()) copyPresetCode(current()); }),
            row("Desktop shortcut", "A shortcut on your Desktop that switches this preset on", async () => {
              if (!await ready()) return;
              const r = await callRaw("preset_shortcut", name);
              if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
              closeModal();
              toast(`“${r.result}” is on your desktop`);
            }),
            row("Copy command", "The command line for a Stream Deck, AutoHotkey or a script",
              async () => { if (await ready()) copyPresetCommand(current()); }))))),
    aside: h("button", { class: "btn btn-quiet preset-delete", type: "button", text: "Delete…",
      onclick: async () => { if (await ready()) { closeModal(); confirmDeletePreset(name); } } }),
    cancel: false,
    ok: "Done",
    onOk: async () => (await commit()) || true,
    // (closed with Escape or by something else while a name was typed and not saved: say so)
    onClose: () => { if (changed() && !renaming) toast(`Not renamed: it's still ${name}`); },
  });
}

/** Put text on the clipboard: the browser's way first, then a hidden text box (older web views).
 *  True when it worked. */
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* the fallback below */ }
  const box = h("textarea", { style: "position:fixed;left:-9999px;top:0", "aria-hidden": "true", tabindex: "-1" });
  box.value = text;
  document.body.append(box);
  box.select();
  let done = false;
  try { done = document.execCommand("copy"); } catch { done = false; }
  box.remove();
  return done;
}

/** A preset's menu → Copy as a code. If the clipboard won't take it, the code is shown to copy by hand. */
async function copyPresetCode(p) {
  const r = await callRaw("preset_code", p.name);
  if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
  closeModal();
  if (await copyText(r.result)) { toast("Copied: paste it anywhere to share"); return; }
  const box = h("textarea", { class: "code-box", readonly: true, "aria-label": "The preset code" });
  box.value = r.result;
  openModal({ title: `Code for ${p.name}`, body: h("div", {}, h("p", { class: "hint", style: "margin-bottom:10px", text: "Select it, copy it and paste it anywhere to share." }), box),
    ok: "Done", cancel: false, onOk: () => true });
  setTimeout(() => { box.focus(); box.select(); }, 30);
}

/** A preset's menu → Copy command. If the clipboard won't take it, the command is shown to copy by hand. */
async function copyPresetCommand(p) {
  const r = await callRaw("preset_command", p.name);
  if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
  closeModal();
  if (await copyText(r.result)) { toast("Copied"); return; }
  const box = h("textarea", { class: "code-box", readonly: true, "aria-label": "The command" });
  box.value = r.result;
  openModal({ title: `Command for ${p.name}`, body: h("div", {}, h("p", { class: "hint", style: "margin-bottom:10px", text: "Select it and copy it." }), box),
    ok: "Done", cancel: false, onOk: () => true });
  setTimeout(() => { box.focus(); box.select(); }, 30);
}

/** One group's look as a thin strip: its runs side by side, as wide as the lights they cover. */
function codeStrip(runs) {
  const paint = r => {
    if (r.off) return "var(--card)";
    const fx = r.mode === "effect" ? PRESET_PALETTES[r.effect] : null;
    if (fx) return `linear-gradient(90deg, ${fx.join(", ")})`;
    return r.mode === "effect" ? `linear-gradient(90deg, ${r.color}, ${r.color2})` : r.color;
  };
  return h("div", { class: "code-strip", role: "img",
    "aria-label": runs.map(r => r.off ? "off" : r.mode === "effect" ? r.effect : r.color).join(", ") },
    runs.map(r => h("span", { class: "code-run", style: `flex:${r.w} 1 0;background:${paint(r)}` })));
}

/** Presets page → Add from a code: paste, see what it holds and where it lands, name it, add it. */
function openFromCode() {
  const box = h("textarea", { class: "code-box", id: "code-input", placeholder: "GLOWSTAGE1:…", spellcheck: "false", "aria-label": "Preset code" });
  const name = h("input", { class: "text-input", style: "width:100%", maxlength: "40", "aria-label": "Preset name" });
  const preview = h("div", { class: "code-preview", hidden: true });
  const problem = h("p", { class: "hint", id: "code-problem", role: "alert", hidden: true });
  let code = "", seq = 0;
  const show = ok => { $("#modal-ok").disabled = !ok; preview.hidden = !ok; };
  const check = async () => {
    const text = box.value.trim(), mine = ++seq;
    problem.hidden = true;
    if (!text) { code = ""; show(false); return; }
    const r = await callRaw("preview_code", text);
    if (mine !== seq) return;                                   // (the box changed while the app was reading it)
    if (!r || r.ok === false) {
      code = ""; show(false);
      problem.textContent = (r && r.error) || "That didn't work"; problem.hidden = false;
      return;
    }
    const v = r.result, first = code === "";
    code = text;
    if (first || !name.value.trim()) name.value = v.name;
    const titles = { pc: "In your PC", room: "In your room" };
    fill(preview,
      Object.entries(v.groups).map(([key, runs]) => h("div", { class: "code-group" },
        h("span", { class: "field-label", text: titles[key] || key }), codeStrip(runs))),
      h("p", { class: "hint code-note", text: v.lights
        ? `It sets ${v.lights} of your ${nLights(v.of)}, left to right as they stand.` + (v.fallback ? " Some effects aren't in this Glowstage: those lights get their color." : "")
        : v.of ? "It has nothing for the lights you have here." : "You have no lights yet, so there is nothing for it to set. Find your lights in Setup, then add it." }),
      h("label", { class: "field-label", style: "display:block;width:auto;margin-top:12px", text: "Preset name" }), name);
    show(v.lights > 0);
  };
  let timer = null;
  box.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(check, 150); });
  openModal({
    title: "Add from a code",
    body: h("div", {}, h("p", { class: "hint", style: "margin-bottom:10px", text: "Paste a preset code someone shared." }),
      box, problem, preview),
    ok: "Add preset",
    onOk: async () => {
      if (!code) return "Paste a preset code first.";
      const r = await callRaw("add_preset_from_code", code, name.value.trim());
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      refresh(true);
      toast(`Added ${r.result}`);
      return true;
    },
  });
  show(false);
  setTimeout(() => box.focus(), 30);
}

/** Presets page → Import Hue scenes: the scenes on your Hue bridge (made in the Hue app) to tick; each becomes a
 *  preset that sets only the lights the scene has. Only your own bridge is asked (huescenes.py). */
async function openHueScenes() {
  const bridges = (S.data.hubs || []).filter(x => x.kind === "hue");
  if (!bridges.length) return toast("Add your Hue bridge in Setup first.", false, { label: "Setup", run: () => go("setup") });
  if (!bridges.some(x => x.paired)) return toast("Pair your Hue bridge first: press its link button, then Pair in Setup.", false, { label: "Setup", run: () => go("setup") });
  const boxes = new Map();
  let scenes = [];
  const body = h("div", { class: "hue-scenes" }, h("p", { class: "hint", role: "status", text: "Asking your Hue bridge for its scenes…" }));
  openModal({
    title: "Import Hue scenes",
    body, ok: "Import",
    onOk: async () => {
      const ids = scenes.map(s => s.id).filter(id => boxes.has(id) && boxes.get(id).checked);
      if (!ids.length) return "Tick at least one scene.";
      const r = await callRaw("import_hue_scenes", ids);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      const names = r.result.names;
      refresh(true);
      toast(names.length === 1 ? `Added the preset ${names[0]}` : `Added ${names.length} presets: ${names.slice(0, 2).join(", ")}${names.length > 2 ? ` and ${names.length - 2} more` : ""}`);
      return true;
    },
  });
  $("#modal-ok").disabled = true;
  const seq = modalSeq;
  const r = await callRaw("hue_scenes");
  if (seq !== modalSeq) return;                                // (closed, or another window opened, while the bridge answered)
  if (!r || r.ok === false) {
    fill(body, h("p", { class: "hint", role: "alert", text: (r && r.error) || "That didn't work" }));
    $("#modal-cancel").focus();                                // (Import stays off: the focus goes to the one button that works)
    return;
  }
  scenes = r.result.scenes;
  const sync = () => {
    const n = [...boxes.values()].filter(b => b.checked).length;
    $("#modal-ok").disabled = n === 0;
    $("#hue-count").textContent = n ? `${n} ${n === 1 ? "scene" : "scenes"} ticked.` : "Tick the scenes you want.";
  };
  const setAll = on => { for (const box of boxes.values()) if (!box.disabled) box.checked = on; sync(); };
  const row = s => {
    const here = s.lights > 0;
    const label = s.room ? `${s.name}, ${s.room}` : s.name;
    const box = h("input", { type: "checkbox", "aria-label": label, "aria-describedby": `hue-where-${boxes.size}`, disabled: !here, onchange: sync });
    boxes.set(s.id, box);
    const where = [s.room, s.bridge, here ? nLights(s.lights) : "none of its lights are in Glowstage", s.off ? "switches them off" : ""].filter(Boolean).join(" · ");
    return h("label", { class: "check-row scene-row" }, box, h("span", { class: "check-text" },
      h("span", { class: "check-name", text: s.name, title: s.name }),
      s.colors.length ? codeStrip(s.colors.map(color => ({ w: 1, off: false, mode: "color", color }))) : null,
      h("span", { class: "muted", id: `hue-where-${boxes.size - 1}`, text: where }),
      s.skipped.length ? h("span", { class: "muted", text: `Left out, not in Glowstage: ${s.skipped.slice(0, 3).join(", ")}${s.skipped.length > 3 ? ` and ${s.skipped.length - 3} more` : ""}` }) : null,
      s.renamed && here ? h("span", { class: "muted", text: `Saved as ${s.preset}: you have a preset with that name` }) : null));
  };
  const extra = (r.result.problems || []).map(p => h("p", { class: "hint", role: "status", text: p }));
  if (!scenes.length) {
    fill(body, h("p", { class: "hint", text: "Your Hue bridge has no scenes yet. Make some in the Hue app, then come back." }), extra);
    $("#modal-cancel").focus();
    return;
  }
  fill(body,
    h("p", { class: "hint", text: "Each scene you tick becomes a preset that sets just the lights it has. Nothing you have is saved over." }),
    h("div", { class: "pick-group" }, h("span", { class: "field-label", text: "Scenes" }),
      h("span", { class: "pick-all" },
        h("button", { class: "btn btn-quiet", type: "button", text: "All", "aria-label": "All: tick every scene", onclick: () => setAll(true) }),
        h("button", { class: "btn btn-quiet", type: "button", text: "None", "aria-label": "None: tick no scene", onclick: () => setAll(false) }))),
    h("div", { class: "cycle-list" }, h("div", { class: "check-list" }, scenes.map(row))),
    h("p", { class: "hint", id: "hue-count", role: "status", style: "margin-top:12px" }),
    extra);
  sync();
  setTimeout(() => { const first = [...boxes.values()].find(b => !b.disabled); if (first) first.focus(); }, 30);
}

/* ===== Home's presets: the ones you used last come first ===== */
/** Their names in Home's order: used last (newest first), then the rest as your list has them. */
function quickOrder(presets, recent) {
  const names = presets.map(p => p.name);
  const used = [...new Set(recent || [])].filter(n => names.includes(n));
  return used.concat(names.filter(n => !used.includes(n)));
}
/* The order is kept in S.quickOrder, so a card doesn't move from under the pointer when you click it. It is worked out
   anew when Home is opened (go), when the window comes back (windowShownAgain) and when a name is added or gone. */
function renderQuickPresets() {
  const host = $("#quick-presets");
  const names = JSON.stringify(S.data.presets.map(p => p.name).sort());
  if (!S.quickOrder || S.quickNames !== names) {
    S.quickNames = names;
    S.quickOrder = quickOrder(S.data.presets, (S.data.settings || {}).recent_presets);
  }
  const sig = JSON.stringify([S.data.presets, S.data.activePreset, S.quickOrder]);
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  // (the cards are drawn anew: the one that had the keyboard's focus gets it back, wherever it stands now)
  const held = document.activeElement;
  const at = Array.from(host.children).findIndex(c => c.contains(held));
  const name = at < 0 ? null : JSON.parse(host.dataset.order)[at];
  const part = at >= 0 && held.classList.contains("preset-x") ? ".preset-x" : ".preset-main";
  host.dataset.order = JSON.stringify(S.quickOrder);
  // (no dragging here: this is not the order of your list)
  fill(host, S.quickOrder.map(n => presetCard(S.data.presets.find(p => p.name === n), { noDrag: true })));
  if (at >= 0 && S.quickOrder.length) {
    const now = S.quickOrder.indexOf(name);
    host.children[now < 0 ? Math.min(at, S.quickOrder.length - 1) : now].querySelector(part).focus();
  }
  $("#see-presets").firstChild.textContent = seePresetsText(S.data.presets.length);
}
/** The window is back (from the tray, or restored): what was used meanwhile comes first. */
async function windowShownAgain() {
  if (document.hidden) return;
  await refresh(true);
  S.quickOrder = null;
  render();
}
/* ===== end of Home's presets ===== */
/** The link above the presets on Home: how many there are, or where to save the first one. */
function seePresetsText(n) {
  return n ? `All ${n} preset${n === 1 ? "" : "s"}` : "Save your first preset";
}

/* ===== find a preset ===== */
const PRESET_FIND_MIN = 9;                 // (the field shows with more than 8 presets)

/** A preset shows when every word typed is somewhere in its name (any order, any case: "warm ev" finds "Warm evening"). */
function presetNameMatches(name, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  const low = String(name || "").toLowerCase();
  return words.every(w => low.includes(w));
}
/** The text filtering the page now: none when there are too few presets for the field to show. */
function presetFindQuery() {
  const n = S.data && S.data.presets ? S.data.presets.length : 0;
  return n >= PRESET_FIND_MIN ? String(S.presetQuery || "").trim() : "";
}
/** The Presets page's groups, in page order: the ones you made or changed, then the app's own lighting looks and its
 *  music looks. Each preset is in one group; each group keeps the order of your list. */
function presetSections(presets) {
  return [["Yours", "spark", presets.filter(p => p.yours)],
    ["Lighting", "palette", presets.filter(p => !p.yours && !isMusicPreset(p))],
    ["Moves to the music", "music", presets.filter(p => !p.yours && isMusicPreset(p))]];
}
/** The cards the page shows now, in page order (yours, lighting, music). */
function presetsShown() {
  const q = presetFindQuery();
  const all = presetSections(S.data.presets).flatMap(([, , list]) => list);
  return q ? all.filter(p => presetNameMatches(p.name, q)) : all;
}
/** The field: shown or not, its text, and the count for screen readers (only touched when it changes). */
function syncPresetFind() {
  const box = $("#preset-find"), input = $("#preset-find-input"), status = $("#preset-find-status");
  const on = S.data.presets.length >= PRESET_FIND_MIN;
  if (box.hidden === on) box.hidden = !on;
  const q = presetFindQuery();
  if (input.value !== (S.presetQuery || "") && document.activeElement !== input) input.value = S.presetQuery || "";
  const n = presetsShown().length;
  const text = q ? `${n} preset${n === 1 ? "" : "s"}` : "";
  if (status.textContent !== text) status.textContent = text;
}
function setPresetQuery(v) {
  S.presetQuery = v;
  renderPresetPage();                       // (the field itself is not redrawn, so the focus and the caret stay)
}
function bindPresetFind() {
  const input = $("#preset-find-input");
  input.addEventListener("input", () => setPresetQuery(input.value));
  input.addEventListener("keydown", e => {
    if (e.isComposing) return;
    if (e.key === "Escape" && (input.value || S.presetQuery)) {
      e.preventDefault(); e.stopPropagation();
      input.value = ""; setPresetQuery("");
    } else if (e.key === "ArrowDown") {
      const first = $("#preset-list .preset-main");
      if (first) { e.preventDefault(); first.focus(); }
    } else if (e.key === "Enter") {
      const shown = presetsShown();
      if (presetFindQuery() && shown.length === 1) { e.preventDefault(); applyPreset(shown[0]); }
    }
  });
}
/* ===== end of find a preset ===== */

function renderPresetPage() {
  const host = $("#preset-list");
  syncPresetFind();
  const q = presetFindQuery();
  const sig = JSON.stringify([S.data.presets, S.data.activePreset, q]);
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  if (!S.data.presets.length) {            // (every preset deleted: say what a preset is, and offer the first one)
    fill(host, h("div", { class: "empty-state" },
      h("p", { class: "empty-title", text: "No presets yet" }),
      h("p", { text: "A preset remembers how your lights look right now, so one click brings it back." }),
      h("div", { class: "empty-actions" }, h("button", { class: "btn btn-primary", type: "button", text: "Save your first preset", onclick: openSavePreset }))));
    return;
  }
  const group = (title, ic, list) => [
    h("h2", { class: "preset-group-title" }, icon(ic), title, h("span", { class: "count", text: list.length })),
    h("div", { class: "preset-grid" }, list.map(p => presetCard(p, { noDrag: !!q })))];
  const groups = presetSections(q ? S.data.presets.filter(p => presetNameMatches(p.name, q)) : S.data.presets)
    .filter(([, , list]) => list.length);
  if (q) {                                 // (filtering: only the groups with a match, no drag)
    if (!groups.length) {
      fill(host, h("p", { class: "hint preset-find-empty" }, "No preset is called that",
        h("button", { class: "btn btn-quiet", type: "button", text: "Clear", "aria-label": "Clear the filter",
          onclick: () => { $("#preset-find-input").value = ""; setPresetQuery(""); $("#preset-find-input").focus(); } })));
      return;
    }
  }
  fill(host, groups.map(([title, ic, list]) => group(title, ic, list)));
}

/** A preset was saved over or deleted: say so, with the way back (manager.undo_preset). */
function presetGone(words) {
  toast(words, false, { label: "Undo", run: async () => {
    const r = await callRaw("undo_preset");
    if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
    toast(`${r.result} is back as it was`);
    refresh(true);
  } });
}

/** The line of a delete window that says what else uses the preset or group (manager.preset_uses, group_uses): empty when nothing
 *  does. It comes in a moment after the window, which then grows upward so its buttons stay under the pointer. */
function usedByLine(method, name) {
  const line = h("p", { class: "hint used-by", role: "status" });
  Promise.resolve(callRaw(method, name)).then(r => {
    const got = r && r.ok !== false ? r.result : null;
    if (!got || !got.uses || !got.uses.length || line.isConnected === false) return;
    const card = line.closest && line.closest(".modal-card"), before = card ? card.offsetHeight : 0;
    setText(line, usedByWords(got));
    if (!card) return;
    // (the window is centered: as much room below it as it grew keeps its bottom where it was, as far as the screen has room above)
    const grown = card.offsetHeight - before;
    card.style.marginBottom = Math.max(0, Math.min(grown, 2 * (card.offsetTop - 8))) + "px";
  });
  return line;
}

/** "Also used by: A, B, C, D and 3 more. Those will do nothing without it." */
function usedByWords({ uses, after }) {
  const shown = uses.slice(0, 4), more = uses.length - shown.length;
  const list = shown.join(shown.some(u => u.includes(",")) ? "; " : ", ") + (more ? ` and ${more} more` : "");
  return `Also used by: ${list}. ${after}`;
}

/** A delete window has closed: the room usedByLine made under it goes. */
const usedByGone = () => { const card = $(".modal-card"); if (card && card.style) card.style.marginBottom = ""; };

function confirmDeletePreset(name) {
  openModal({
    title: `Delete “${name}”?`,
    body: h("div", {}, h("p", { class: "hint", text: "The preset is removed from the app and the tray menu. Your lights don't change." }),
      usedByLine("preset_uses", name)),
    onClose: usedByGone,
    ok: "Delete preset",
    onOk: async () => {
      const r = await callRaw("delete_preset", name);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      presetGone(`Deleted ${name}`);
      refresh(true);
      return true;
    },
  });
}

/** The lights to tick in a dialog: a row of quick choices, a line that counts, and the lights in two parts (PC and room).
 *  `lights` is also the order ids() answers in. `note(d)` adds words to a row; `onChange(n)` follows every change
 *  (call sync() once the window is open: openModal() switches its button on). */
function lightPicker(lights, { ticked = () => false, note = () => "", none = "No lights yet: tick at least one", onChange = () => {} } = {}) {
  const boxes = new Map();
  const ids = () => lights.filter(d => boxes.get(d.id).checked).map(d => d.id);
  const count = h("p", { class: "hint pick-count", "aria-live": "polite" });
  const sync = () => {
    const n = ids().length;
    setText(count, !n ? none : n < lights.length ? `${n} of ${nLights(lights.length)}` : n === 1 ? "1 light" : `All ${n} lights`);
    onChange(n);
  };
  const row = d => {
    const dark = !d.online ? "offline" : !d.state.on ? "off" : "";
    const words = note(d) || dark;
    const id = words ? `pick-note-${boxes.size}` : null;
    const box = h("input", { type: "checkbox", checked: ticked(d), "aria-label": d.name, "aria-describedby": id, onchange: sync });
    boxes.set(d.id, box);
    return h("label", { class: "pick-row", title: d.name }, box,
      h("span", { class: "pick-dot" + (dark ? " is-dark" : ""), style: dark ? null : `background:${fillFor(d)}`, "aria-hidden": "true" }),
      h("span", { class: "pick-text" }, h("span", { class: "check-name", text: d.name }), words ? h("span", { class: "pick-note", id, text: words }) : null));
  };
  const parts = [["In your PC", lights.filter(d => d.group === "pc")], ["In your room", lights.filter(d => d.group !== "pc")]]
    .filter(([, list]) => list.length);
  const list = h("div", { class: "pick-list" }, parts.map(([title, some]) => h("div", { role: "group", "aria-label": title },
    h("span", { class: "field-label pick-title", text: title }), h("div", { class: "pick-cols" }, some.map(row)))));
  // (a quick choice ticks exactly its lights: it replaces what was ticked)
  const choose = (text, label, some) => h("button", { class: "btn btn-sm", type: "button", text, "aria-label": label,
    onclick: () => { for (const [id, box] of boxes) box.checked = some.some(d => d.id === id); sync(); } });
  const mine = (S.data.groups || []).map(g => [g.name, lights.filter(d => g.ids.includes(d.id))]).filter(([, some]) => some.length);
  const quick = h("div", { class: "pick-quick", role: "group", "aria-label": "Quick choices" },
    choose("All", "All: tick every light", lights), choose("None", "None: tick no light", []),
    parts.map(([title, some]) => choose(title, `${title}: tick only these lights`, some)),
    mine.map(([name, some]) => choose(name, `${name}: tick only the lights in this group`, some)));
  return { quick, count, list, ids, sync };
}

/** Your lights with the ones in your PC first: the order a preset or a group gets them in. */
const pcFirst = lights => [...lights.filter(d => d.group === "pc"), ...lights.filter(d => d.group !== "pc")];

/** Saving under a name that a preset has already: the first press asks (its button says "Replace preset"), another name
 *  takes that back, and afterwards the message has the way back. */
function replaceGuard(input, okText) {
  let sure = "";
  input.addEventListener("input", () => { sure = ""; $("#modal-ok").textContent = okText; });
  return {
    ask: name => {
      if (sure === name || !S.data.presets.some(p => p.name === name)) return "";
      sure = name;
      $("#modal-ok").textContent = "Replace preset";
      return `There is a preset called ${name} already. Choose Replace preset to save over it.`;
    },
    saved: name => { if (sure === name) presetGone(`Replaced ${name}`); else toast(`Saved ${name}`); },
  };
}

function openSavePreset() {
  if (!visible().length) return toast("A preset saves how your lights look, and there are no lights yet. Find lights in Setup first.", false, { label: "Setup", run: () => go("setup") });
  const input = h("input", { class: "text-input", style: "width:100%", placeholder: "e.g. Late night", maxlength: "40", "aria-label": "Preset name" });
  // Which lights it holds: all of them to start with, and most people leave it so: the list is behind "Choose lights".
  const pick = lightPicker(pcFirst(visible()), { ticked: () => true, onChange: n => { $("#modal-ok").disabled = !n; } });
  const more = h("div", { id: "save-lights", hidden: true }, pick.quick, pick.list);
  const toggle = h("button", { class: "btn btn-sm", type: "button", text: "Choose lights", "aria-expanded": "false", "aria-controls": "save-lights",
    onclick: () => { more.hidden = !more.hidden; toggle.setAttribute("aria-expanded", String(!more.hidden)); } });
  const guard = replaceGuard(input, "Save preset");
  openModal({
    title: "Save as preset",
    body: h("div", {}, input, h("div", { class: "pick-line" }, pick.count, toggle), more),
    ok: "Save preset",
    onOk: async () => {
      const preset = input.value.trim();
      if (!preset) return "Give the preset a name.";
      const ids = pick.ids();
      if (!ids.length) return "Choose at least one light.";
      const wait = guard.ask(preset);
      if (wait) return wait;
      const r = await callRaw("save_preset", preset, ids);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      guard.saved(preset);
      refresh(true);
      return true;
    },
  });
  pick.sync();
  setTimeout(() => input.focus(), 30);
  input.addEventListener("keydown", e => { if (e.key === "Enter") $("#modal-ok").click(); });
}

/** "Use this look on…": one light's look (and its brightness, if you tick that) on all lights, your PC or room,
 *  one of your groups or a few lights you pick, as one change that Undo takes back. */
function openUseLook(srcId) {
  const src = byId(srcId);
  if (!src) return;
  const others = visible().filter(d => d.id !== srcId);
  if (!others.length) return toast("There are no other lights to copy this look to yet. Find lights in Setup.", false, { label: "Setup", run: () => go("setup") });
  const options = [["all", "All lights"]];
  if (others.some(d => d.group === "pc")) options.push(["pc", "The lights in your PC"]);
  if (others.some(d => d.group !== "pc")) options.push(["room", "The lights in your room"]);
  for (const g of (S.data.groups || [])) if (myGroupIds(g).some(id => id !== srcId)) options.push(["group:" + g.name, g.name]);
  options.push(["lights", "Pick lights…"]);
  const where = h("select", { id: "use-where", "aria-label": "Where to copy this look" }, options.map(([v, t]) => h("option", { value: v, text: t })));
  const gate = () => { $("#modal-ok").disabled = where.value === "lights" && !pick.ids().length; };
  const pick = lightPicker(others, { note: d => (d.online && isLocked(d.id) ? "left alone: changes because you pick it" : ""), onChange: gate });
  const list = h("div", { class: "use-lights", hidden: true }, pick.quick, pick.count, pick.list);
  where.addEventListener("change", () => { list.hidden = where.value !== "lights"; gate(); });
  const bright = h("input", { type: "checkbox", class: "switch", id: "use-brightness", "aria-label": `Brightness too, ${src.state.brightness}%` });
  openModal({
    title: `Copy the look of ${src.name}`,
    body: h("div", {},
      h("p", { class: "hint", style: "margin-bottom:12px", text: "Copies this light's look to other lights. Offline lights and lights you leave alone are skipped." }),
      h("label", { class: "field-label", for: "use-where", text: "Copy it to" }), where, list,
      h("label", { class: "check-row" }, h("span", { class: "check-text" }, h("span", { class: "check-name", text: "Brightness too" }),
        h("span", { class: "muted", text: `Also set them to ${src.state.brightness}%.` })), bright)),
    ok: "Copy look",
    onOk: async () => {
      const v = where.value;
      const target = v === "lights" ? { kind: "lights", ids: pick.ids() }
        : v.startsWith("group:") ? { kind: "group", name: v.slice(6) } : { kind: v };
      if (target.kind === "lights" && !target.ids.length) return "Choose at least one light.";
      const r = await callRaw("use_look_on", srcId, target, bright.checked);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      S.quietUntil = 0;
      refresh(true);
      undoable(useLookWords(r.result));
      return true;
    },
  });
  pick.sync();
}

/** What the toast after "Use this look on…" says: what was done, which lights were left out and why, which got the nearest color. */
function useLookWords(r) {
  const bits = [r.words];
  if ((r.left || []).length) {
    const shown = r.left.slice(0, 2).map(x => `${x.name} (${x.why})`);
    bits.push(`left out: ${shown.join(", ")}${r.left.length > 2 ? ` and ${r.left.length - 2} more` : ""}`);
  }
  if ((r.near || []).length) bits.push(`${r.near.length === 1 ? r.near[0].name : nLights(r.near.length)} got the nearest color`);
  return bits.join(" · ");
}

/** "From a picture": a photo is chosen, the lights take its main colors (left to right as they stand
 *  on the stage) and a window shows what was found. Closing keeps the colors, with Undo. */
function fromPicture() {
  if ($("#from-picture").disabled) return;
  if (!visible().length) return noLights();
  openModal({
    title: "Colors from a picture",
    body: h("div", {},
      h("p", { class: "hint", text: "Your lights take the main colors of a picture, left to right as they stand." }),
      h("p", { class: "hint", text: "Or use your desktop picture." }),
      h("button", { class: "btn", type: "button", id: "use-wallpaper", text: "Use my wallpaper",
        onclick: () => { closeModal(); fromWallpaper(); } }),
      h("p", { class: "hint", style: "margin-top:14px", text: "Or paste colors, like a palette from coolors.co." }),
      h("button", { class: "btn", type: "button", id: "paste-picture-colors", text: "Paste colors",
        onclick: () => { closeModal(); pastePictureColors(); } })),
    ok: "Choose a picture…",
    onOk: () => { setTimeout(pickPicture, 0); return true; },
  });
}

/** Run a read of colors with the button showing it is busy (the same for a file and the wallpaper). */
async function readingColors(busyText, work) {
  const btn = $("#from-picture"), label = btn.lastChild;
  const more = $("#presets-more"), moreLabel = more.lastChild;       // (that button is not seen: the More button shows it)
  const idle = label.textContent, moreIdle = moreLabel.textContent;
  btn.disabled = true; btn.setAttribute("aria-busy", "true"); label.textContent = busyText;
  more.setAttribute("aria-busy", "true"); moreLabel.textContent = busyText;
  const r = await work();
  btn.disabled = false; btn.removeAttribute("aria-busy"); label.textContent = idle;
  more.removeAttribute("aria-busy"); moreLabel.textContent = moreIdle;
  if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
  S.quietUntil = 0; refresh(true);
  return r.result;
}

async function pickPicture() {
  const picked = await callRaw("pick_picture");
  if (!picked || picked.ok === false) { toast((picked && picked.error) || "That didn't work", true); return; }
  if (!picked.result) return;                              // (cancelled)
  const found = await readingColors("Reading the picture…", () => callRaw("colors_from_picture", picked.result));
  if (found) showPictureColors(found, false);
}

async function fromWallpaper() {
  if (!visible().length) return noLights();
  const found = await readingColors("Reading your wallpaper…", () => callRaw("colors_from_wallpaper"));
  if (found) showPictureColors(found, true);
}

/** From a picture → Paste colors: the lights take the pasted colors the way they take a picture's (up to 5, left to right). */
function pastePictureColors() {
  if (!visible().length) return noLights();
  openPasteColors({
    title: "Paste colors",
    hint: "Paste hex codes, rgb() colors or a coolors.co link. Up to 5, left to right.",
    limit: 5, least: 1,
    use: (colors, text) => {
      setTimeout(async () => {                            // (this window closes first, then the one that shows what was found)
        const r = await callRaw("colors_from_text", text);
        S.quietUntil = 0; refresh(true);
        if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
        showPictureColors(r.result, false);
      }, 0);
      return true;
    },
  });
}

/** What was found, in a window. For the wallpaper it offers to keep following it (wallpaper.py). Pasted colors have no picture. */
function showPictureColors({ colors, name, thumb }, isWallpaper) {
  const pasted = !thumb && !isWallpaper;
  const what = isWallpaper ? "your wallpaper" : pasted ? "the pasted colors" : name;
  let following = false;
  const follow = isWallpaper ? h("input", { type: "checkbox", class: "switch", id: "follow-wallpaper", checked: false,
    "aria-label": "Keep following my wallpaper",
    onchange: async e => {
      const box = e.target;
      const r = await callRaw(box.checked ? "start_wallpaper_follow" : "stop_wallpaper_follow");
      if (!r || r.ok === false) { box.checked = !box.checked; toast((r && r.error) || "That didn't work", true); return; }
      following = box.checked; refresh(true);
    } }) : null;
  const input = h("input", { class: "text-input", style: "width:100%", value: name, maxlength: "40", "aria-label": "Preset name" });
  let saved = false;
  const guard = replaceGuard(input, "Save as preset");
  openModal({
    title: isWallpaper ? "Colors from your wallpaper" : pasted ? "Your pasted colors" : "Colors from your picture",
    body: h("div", { class: "picture-colors" },
      h("div", { class: "pic-top" },
        pasted ? null : h("img", { class: "pic-thumb", src: thumb, alt: isWallpaper ? "Your wallpaper" : "Your picture" }),
        h("div", { class: "pic-found" },
          h("div", { class: "pic-swatches" }, colors.map(c => h("span", { class: "pic-swatch", style: `background:${c}`, title: c, role: "img", "aria-label": c }))),
          h("p", { class: "hint", text: "Your lights show these colors now, left to right as they stand." }))),
      follow ? h("label", { class: "check-row follow-row", for: "follow-wallpaper" },
        h("span", { class: "check-text" }, h("span", { class: "check-name", text: "Keep following my wallpaper" }),
          h("span", { class: "muted", text: "Your lights take its new colors when it changes. Changing a light yourself stops it." })),
        follow) : null,
      h("label", { class: "field-label", text: "Preset name" }), input),
    ok: "Save as preset",
    cancelText: "Close",
    onOk: async () => {
      const preset = input.value.trim();
      if (!preset) return "Give the preset a name.";
      const wait = guard.ask(preset);
      if (wait) return wait;
      const s = await callRaw("save_preset", preset);
      if (!s || s.ok === false) return (s && s.error) || "That didn't work";
      saved = true;
      if (following) await callRaw("start_wallpaper_follow");     // (saving makes the preset the one that is on: follow from there)
      guard.saved(preset);
      refresh(true);
      return true;
    },
    onClose: () => { if (!saved) undoable(`Your lights show the colors of ${what}`); },
  });
  setTimeout(() => input.focus(), 30);
  input.addEventListener("keydown", e => { if (e.key === "Enter") $("#modal-ok").click(); });
}

/* ============================== the panel ============================== */

let sheetFrom = null;      // what had the focus before the panel opened: it gets it back
function openSheet() {
  if (!S.selected && !visible().length) return noLights();
  const opening = !S.sheetOpen;
  if (opening) { sheetFrom = document.activeElement; S.tabFor = null; S.fxUsed = null; S.fxQuery = ""; $("#fx-find-input").value = ""; S.tabsAnew = new Set(["color", "effects", "native"]); }    // (a panel opened anew starts at the top of each tab, see syncTabs, and with every look: a left-over filter would hide what you came for)
  S.sheetOpen = true;
  const show = () => { $("#sheet").hidden = false; render(); };
  const from = opening && document.activeElement;
  if (from && from.closest(".light-group")) keepInPlace(from, show); else show();      // (not for the buttons in the page's head: the title stays whole)
  if (opening) $("#sheet-close").focus({ preventScroll: true });   // (the panel sits after the page: keys start in it)
}
/** The panel takes a part of the page's width, so the tiles beside it wrap and move down: the light you just clicked could end up
    out of sight. The page scrolls along, so that `el` stays at the height where it was (and back again when the panel closes). */
function keepInPlace(el, change) {
  const page = $(".main"), seen = r => r.bottom > 0 && r.top < page.getBoundingClientRect().bottom;
  const before = el && el !== page && page.contains(el) ? el.getBoundingClientRect() : null;
  change();
  if (!before || !seen(before) || !el.isConnected) return;
  page.scrollTop += (el.getBoundingClientRect().top - before.top) / uiZoom();     // (scrolling counts in the page's own size)
}
function closeSheet() {
  const was = S.sheetOpen, back = sheetFrom;
  // (what stays in place: the tile of the light you were busy with, else what opened the panel)
  const tile = S.selected && S.selected.length === 1 ? S.tiles.get(S.selected[0]) : null;
  sheetFrom = null;
  S.sheetOpen = false;
  S.selected = null;
  S.targetName = "";
  const hide = () => { $("#sheet").hidden = true; render(); };
  const by = tile || (back && back.closest(".light-group") ? back : null);
  if (was && by) keepInPlace(by, hide); else hide();
  const lost = document.activeElement === document.body || $("#sheet").contains(document.activeElement);
  if (was && lost && back && back.isConnected && typeof back.focus === "function") back.focus({ preventScroll: true });
}

/** Who of several lights can't be reached, in a few words for one line: "Floor lamp isn't answering", "2 aren't answering · 1 not paired". */
function quietWords(devs) {
  const silent = devs.filter(d => !d.online && d.paired !== false), unpaired = devs.filter(d => d.paired === false);
  if (silent.length + unpaired.length === 1) return silent.length ? `${silent[0].name} isn't answering` : `${unpaired[0].name} isn't paired`;
  return [silent.length ? `${silent.length} ${silent.length === 1 ? "isn't" : "aren't"} answering` : "",
    unpaired.length ? `${unpaired.length} not paired` : ""].filter(Boolean).join(" \u00b7 ");
}

/** The one light the panel is about, if it is about one. */
const sheetLight = () => (S.selected && S.selected.length === 1 ? byId(S.selected[0]) : null) || null;
/* "Try again" helps for lights Glowstage reaches over the network, and a keyboard that was plugged in again. The others
   (OpenRGB, Razer, SteelSeries, the graphics card) reconnect by themselves. */
const canRetry = d => d.kind === "qmk" || !!driverOf(d.kind);

/** The box at the top of the panel of one light that doesn't answer, or isn't paired yet: what is wrong, what to do, and
 *  what happens with what you pick meanwhile (it is kept, and sent when the light connects: manager.py, _came_online). */
function renderSheetOffline(d) {
  const box = $("#sheet-offline"), retry = $("#sheet-retry"), fix = $("#sheet-fix");
  const unpaired = !!d && d.paired === false, silent = !!d && !unpaired && !d.online;
  const active = document.activeElement, held = box.contains(active);
  box.hidden = !(unpaired || silent);
  if (!box.hidden) {
    setText($("#sheet-offline-title"), unpaired ? `${d.name} isn't paired yet` : `${d.name} isn't answering`);
    setText($("#sheet-offline-tip"), unpaired ? "Glowstage can't change it until it is paired." : offlineTip(d));
    setText($("#sheet-offline-later"), unpaired ? "What you pick here shows once it is paired." : "What you pick here shows when it answers again.");
    retry.hidden = unpaired || !canRetry(d);
    const checking = S.sheetRetry === d.id;
    setText(retry, checking ? "Checking\u2026" : "Try again");
    retry.setAttribute("aria-disabled", String(checking));      // (not disabled: it keeps the focus)
    setText(fix, unpaired ? "Pair" : "Show in Setup");
    fix.classList.toggle("btn-primary", unpaired);
    fix.setAttribute("aria-label", unpaired ? `Pair ${d.name}` : `Show ${d.name} in Setup`);
  }
  // (the light answers again while you are in the box: the focus goes on to the panel's tab, never to nothing)
  const tab = $(`#tabbtn-${S.tab}`);
  if (held && (box.hidden || active.hidden)) tab.focus({ preventScroll: true });
  if (box.hidden && modalFrom && box.contains(modalFrom)) modalFrom = tab;      // (paired from here: the window closes onto the tab)
}

async function retrySheetLight() {
  const d = sheetLight();
  if (!d || S.sheetRetry === d.id) return;
  S.sheetRetry = d.id;
  renderTarget();
  try { await call("retry_lights", [d.id]); } finally { if (S.sheetRetry === d.id) S.sheetRetry = null; }
  refresh(true);
}

/** The panel's second button: pair the light, or go to its row in Setup. */
function fixSheetLight() {
  const d = sheetLight();
  if (!d) return;
  if (d.paired === false) return openPairDialog(d);
  closeSheet();
  go("setup");
  showSetupTab("lights");
  const row = [...$("#settings-body").querySelectorAll(".dev-row")].find(r => { const n = r.querySelector(".dev-name"); return n && n.textContent === d.name; });
  if (row) landOn(row, row.querySelector("summary"));      // (its line opens: landOn does, through unfoldTo)
}

function renderTarget() {
  const ids = targetIds(), devs = ids.map(byId).filter(Boolean);
  const one = S.selected && devs.length === 1 ? devs[0] : null;
  const named = S.selected && !one && S.targetName && myGroup(S.targetName) ? S.targetName : "";   // (one of your groups)
  $("#target-name").textContent = !S.selected ? "All lights" : one ? one.name : named || nLights(devs.length);
  const quiet = one ? "" : quietWords(devs), meta = $("#target-meta");
  setText(meta, !S.selected || named ? [nLights(devs.length), quiet].filter(Boolean).join(" · ")
    : one ? [kindTitle(one), stripMeta(one).text].filter(Boolean).join(" · ")
    : [quiet, devs.map(d => d.name).join(", ")].filter(Boolean).join(" · "));     // (the trouble first: the end of the line is what is cut off)
  meta.title = meta.textContent;
  renderSheetOffline(one);
  // (one light: "Leave alone" always, "Copy to other lights…" when there are other lights: one light's look on others)
  $("#sheet-use").hidden = !one;
  $("#use-look").hidden = !(one && visible().length > 1);
  if (one) paintSheetLock($("#sheet-lock"), one);
  const box = $("#target-icon"), ic = one ? typeIcon(one) : "presets";
  if (box.dataset.icon !== ic) { box.dataset.icon = ic; fill(box, icon(ic)); }
  $(".sheet-target").style.setProperty("--c", one ? glowColor(one) : "var(--text)");
  const anyOn = devs.some(d => d.state.on && d.online);
  const power = $("#sheet-power");
  power.classList.toggle("is-on", anyOn);
  power.title = anyOn ? "Turn off" : "Turn on";
  power.setAttribute("aria-label", `Turn ${$("#target-name").textContent} ${anyOn ? "off" : "on"}`);     // (like the power button of a tile: it says what it will do, and to what)
  if (S.dragging !== "__sheet") {
    const avg = devs.length ? Math.round(devs.reduce((a, d) => a + d.state.brightness, 0) / devs.length) : 100;
    const cols = devs.filter(d => d.state.on && d.online).slice(0, 8).map(glowColor);
    setSlider($("#sheet-slider"), avg, cols.length > 1 ? `linear-gradient(90deg, ${cols.join(", ")})` : cols[0] || "var(--text)", !anyOn);
  }
}

/* ---- color tab ---- */

const SWATCHES = [
  ["Red", "#ff1a1a"], ["Amber", "#ff7a00"], ["Gold", "#ffc400"], ["Lime", "#8cff00"], ["Green", "#00e05a"],
  ["Teal", "#00e0c0"], ["Cyan", "#00c8ff"], ["Blue", "#1f4bff"], ["Violet", "#7c3dff"], ["Magenta", "#ff00c8"],
  ["Pink", "#ff5c8a"], ["Warm white", "#ffb46b"], ["Daylight", "#f2f5ff"],
];

function drawWheel() {
  const cv = $("#wheel"), ctx = cv.getContext("2d");
  const size = cv.width, R = size / 2, img = ctx.createImageData(size, size);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const dx = x - R + 0.5, dy = y - R + 0.5, r = Math.hypot(dx, dy) / R;
      if (r > 1.004) continue;
      const [cr, cg, cb] = hsvToRgb(Math.atan2(dy, dx) / (2 * Math.PI), Math.min(1, r), 1);
      const i = (y * size + x) * 4;
      img.data[i] = cr; img.data[i + 1] = cg; img.data[i + 2] = cb;
      img.data[i + 3] = r > 0.996 ? Math.round(255 * (1.004 - r) / 0.008) : 255;
    }
  }
  ctx.putImageData(img, 0, 0);
}

function bindWheel() {
  const wrap = $(".wheel-wrap");
  const pick = e => {
    const r = wrap.getBoundingClientRect();         // (the pointer and this box are both on the screen's scale: the share of the radius is the same at any "Text and control size")
    const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
    const sat = Math.min(1, Math.hypot(dx, dy) / (r.width / 2));
    handColor = rgbToHex(hsvToRgb(Math.atan2(dy, dx) / (2 * Math.PI), sat, 1));
    sendTargets({ mode: "color", on: true, color: handColor }, "color");
  };
  const done = () => { if (handColor) rememberColor(handColor); handColor = null; };
  wrap.addEventListener("pointerdown", e => { wrap.setPointerCapture(e.pointerId); pick(e); });
  wrap.addEventListener("pointermove", e => { if (wrap.hasPointerCapture(e.pointerId)) pick(e); });
  wrap.addEventListener("pointerup", done);
  wrap.addEventListener("pointercancel", done);
  // The keyboard: left and right turn the hue, up and down change the saturation (Shift: small steps).
  const KEYS = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "PageUp", "PageDown"];
  wrap.addEventListener("keydown", e => {
    if (!KEYS.includes(e.key) || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const p = primary();
    const [hh, s] = rgbToHsv(hexToRgb(p && hexToRgb(p.state.color) ? p.state.color : "#ffffff"));
    const big = e.shiftKey ? 1 : 5;
    let nh = hh, ns = s;
    if (e.key === "ArrowRight") nh += big / 360;
    else if (e.key === "ArrowLeft") nh -= big / 360;
    else if (e.key === "ArrowUp" || e.key === "PageUp") ns = clamp(s + big * (e.key === "PageUp" ? 4 : 1) / 100, 0, 1);
    else ns = clamp(s - big * (e.key === "PageDown" ? 4 : 1) / 100, 0, 1);
    handColor = rgbToHex(hsvToRgb(nh, ns, 1));
    sendTargets({ mode: "color", on: true, color: handColor }, "color");
  });
  wrap.addEventListener("keyup", e => { if (KEYS.includes(e.key)) done(); });
}

/** A color set by hand goes to the front of the recent colors (kept by the app; once per pick, not per drag step). */
let handColor = null;
function rememberColor(c) {
  c = c.toLowerCase();
  const s = S.data && S.data.settings;
  if (s) s.recent_colors = [c, ...(s.recent_colors || []).filter(x => x !== c)].slice(0, 8);
  call("remember_color", c);
  renderRecent();
}

function renderRecent() {
  const list = (S.data && S.data.settings && S.data.settings.recent_colors) || [];
  $("#recent-row").hidden = !list.length;
  const box = $("#recent");
  const key = list.join(",");
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    fill(box, ...list.map(c => h("button", {
      class: "swatch", type: "button", title: c, "aria-label": `Recent color ${c}`, "data-color": c, style: `background:${c}`,
      onclick: () => sendTargets({ mode: "color", on: true, color: c }, "color"),
    })));
  }
}

const whiteName = k => k < 2600 ? "candle" : k < 3500 ? "warm" : k < 4800 ? "neutral" : k < 6000 ? "cool" : "daylight";

function bindKelvin() {
  const track = $("#kelvin");
  const stops = [];
  for (let k = 2200; k <= 6500; k += 430) stops.push(rgbToHex(kelvinToRgb(k)));
  track.style.background = `linear-gradient(90deg, ${stops.join(", ")})`;
  const pickK = k => {
    S.kelvin = clamp(Math.round(k / 100) * 100, 2200, 6500);
    showKelvin();
    sendTargets({ mode: "color", on: true, color: rgbToHex(kelvinToRgb(S.kelvin)) }, "color");
  };
  const keep = () => rememberColor(rgbToHex(kelvinToRgb(S.kelvin)));
  const at = e => { const r = track.getBoundingClientRect(); return 2200 + clamp((e.clientX - r.left) / r.width, 0, 1) * 4300; };
  track.addEventListener("pointerdown", e => { track.setPointerCapture(e.pointerId); pickK(at(e)); });
  track.addEventListener("pointermove", e => { if (track.hasPointerCapture(e.pointerId)) pickK(at(e)); });
  track.addEventListener("pointerup", keep);
  track.addEventListener("keydown", e => {
    const cur = S.kelvin || 4000;
    const step = { ArrowRight: 100, ArrowUp: 100, ArrowLeft: -100, ArrowDown: -100, PageUp: 500, PageDown: -500 }[e.key];
    if (step) { e.preventDefault(); pickK(cur + step); }
    else if (e.key === "Home") { e.preventDefault(); pickK(2200); }
    else if (e.key === "End") { e.preventDefault(); pickK(6500); }
  });
  track.addEventListener("keyup", e => {
    if (["ArrowRight", "ArrowUp", "ArrowLeft", "ArrowDown", "PageUp", "PageDown", "Home", "End"].includes(e.key)) keep();
  });
  showKelvin();
}

/** The white slider's value for screen readers and the short readout next to it. */
function showKelvin() {
  const k = S.kelvin || 4000, text = `${k} K · ${whiteName(k)}`;
  const track = $("#kelvin");
  track.setAttribute("aria-valuenow", k);
  track.setAttribute("aria-valuetext", text);
  $("#kelvin-val").textContent = S.kelvin ? text : "";
}

/** Does this light's look move to the sound by itself? */
function movesAlready(st) {
  const fx = st.mode === "effect" && S.data && S.data.effects.find(e => e.id === st.effect);
  return !!fx && (fx.group === "music" || fx.id === "screen_sound");
}

/** Can "Pulse with the music" do something for this light as it shows now? Not for a look that moves to the sound by itself,
    not for a light's built-in effect, and never on the ASRock card (it only holds still frames: devices/asrock_gpu.py). */
const pulseWorks = d => d.kind !== "asrock_gpu" && d.state.mode !== "native" && !movesAlready(d.state);
/** The few words in the switch's row: which of the lights it works for, or when it starts to count. "" when it works for all. */
function pulseFor(lights, works) {
  if (works.length === lights.length) return "";
  if (works.length === 1) return `Only for ${works[0].name}`;
  if (works.length) return `For ${works.length} of ${lights.length} lights`;
  if (lights.every(d => d.kind === "asrock_gpu")) return lights.length === 1 ? "This light can't pulse" : "These lights can't pulse";
  return "Starts when you pick a color";
}

/** The "Pulse with the music" switch and its strength, in both Color and Effects. */
const PULSE_DEFAULT = 40;
function renderPulse() {
  // (the lights the switch is sent to: for all lights, the ones left alone are not among them)
  const lights = targetIds().filter(id => S.selected || !isLocked(id)).map(byId).filter(Boolean);
  const works = lights.filter(pulseWorks);
  const st = works.length ? works[0].state : currentFxState();     // (the switch shows a light it does something for)
  const on = (st.pulse || 0) > 0;
  const whom = pulseFor(lights, works);
  for (const box of document.querySelectorAll("[data-pulse]")) {
    // (in Effects a switch that does nothing for these lights is not there; Color keeps it, and says when it starts)
    box.hidden = lights.length > 0 && !works.length && box.closest(".tab-panel").id === "tab-effects";
    $(".pulse-on", box).checked = on;
    const row = $(".pulse-strength", box), range = $(".pulse-range", box);
    row.hidden = !on;
    if (document.activeElement !== range) range.value = st.pulse || PULSE_DEFAULT;
    rangeText(range);
    $(".pulse-val", box).textContent = st.pulse || PULSE_DEFAULT;
    const said = $(".pulse-for", box);
    setText(said, whom);
    said.hidden = !whom;
    const note = $(".pulse-note", box);
    note.textContent = on && works.length ? "The light swells on each beat." : "";
    note.hidden = !note.textContent;
    $(".pulse-about", box).hidden = !note.textContent;
    // (the rest under How it works; each tab has its own, so its key names the tab)
    setNoteMore($(".pulse-more", box), "pulse-" + box.closest(".tab-panel").id,
      note.textContent ? "The light eases back after each beat. In silence it keeps its own brightness. Slow lights (like Hue) get a gentler version." : "");
  }
}

function renderColor() {
  renderPulse();
  renderColorNow();
  const p = primary();
  const color = p && hexToRgb(p.state.color) ? p.state.color : "#ffffff";
  const [hh, s] = rgbToHsv(hexToRgb(color));
  const handle = $("#wheel-handle");
  handle.style.left = `${50 + Math.cos(hh * 2 * Math.PI) * s * 50}%`;
  handle.style.top = `${50 + Math.sin(hh * 2 * Math.PI) * s * 50}%`;
  const wheel = $(".wheel-wrap"), deg = Math.round(hh * 360) % 360;
  wheel.setAttribute("aria-valuenow", String(deg));
  wheel.setAttribute("aria-valuetext", `${color.toUpperCase()}, hue ${deg} degrees, saturation ${Math.round(s * 100)} percent`);
  const hex = $("#hex");
  if (document.activeElement !== hex) hex.value = color.toUpperCase();
  const active = p && p.state.mode === "color" ? color.toLowerCase() : "";
  for (const b of $("#swatches").children) b.setAttribute("aria-pressed", String(b.dataset.color === active));
  renderRecent();
  // When the lights show one of the whites, the slider moves to it; otherwise it stays where it was.
  if (active) for (let k = 2200; k <= 6500; k += 100) if (rgbToHex(kelvinToRgb(k)) === active) { S.kelvin = k; break; }
  showKelvin();
  const thumb = $(".kelvin-thumb");
  const showK = S.kelvin && active === rgbToHex(kelvinToRgb(S.kelvin));
  thumb.style.display = showK ? "block" : "none";
  if (showK) thumb.style.left = `${(S.kelvin - 2200) / 43}%`;
}

/* ---- synced effects tab ---- */

const rate = s => 0.03 * Math.pow(100, s / 100);
function hash01(i, seed) {
  let x = (Math.imul(i, 374761393) + Math.imul(seed, 668265263)) >>> 0;
  x = Math.imul(x ^ (x >>> 13), 1274126177) >>> 0;
  return ((x ^ (x >>> 16)) >>> 0) / 4294967295;
}
function noise(x, seed) {
  const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f);
  const a = hash01(i, seed), b = hash01(i + 1, seed);
  return a + (b - a) * u;
}
const FIRE = [[0, 0, 0], [120, 8, 0], [255, 50, 0], [255, 130, 10], [255, 210, 80]];
const SCREEN_DEMO = [[40, 90, 255], [255, 130, 50], [30, 200, 190], [200, 60, 120]];
/* A day in eight seconds, as glowstage/sun.py lights it: night, dawn, sunrise, day, sunset, evening. */
const SUN_DAY = [[51, 26, 0], [158, 98, 43], [194, 114, 54], [255, 224, 199], [255, 224, 199], [198, 118, 56], [158, 98, 43], [104, 59, 15]];

/* Same math as glowstage/effects.py, so the previews match what the lights do. */
/** The Gradient look's colors from a to b (as effects.py blend): through the hues between them
 *  in OKLab, lightness and colorfulness changing evenly. */
const OK_LMS = [[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]];
const OK_LAB = [[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099], [0.0259040371, 0.7827717662, -0.8086757660]];
const OK_LAB_INV = [[1, 0.3963377774, 0.2158037573], [1, -0.1055613458, -0.0638541728], [1, -0.0894841775, -1.2914855480]];
const OK_LMS_INV = [[4.0767416621, -3.3077115913, 0.2309699292], [-1.2684380046, 2.6097574011, -0.3413193965], [-0.0041960863, -0.7034186147, 1.7076147010]];
const mulM = (m, v) => m.map(r => r[0] * v[0] + r[1] * v[1] + r[2] * v[2]);
function oklch(rgb) {
  const lin = rgb.map(c => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
  const [l, a, b] = mulM(OK_LAB, mulM(OK_LMS, lin).map(Math.cbrt));
  return [l, Math.hypot(a, b), Math.atan2(b, a)];
}
function blendOk(a, b, u) {
  let [la, ca, ha] = oklch(a), [lb, cb, hb] = oklch(b);
  if (ca < 0.02) ha = hb;
  if (cb < 0.02) hb = ha;
  const dh = ((hb - ha + Math.PI) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) - Math.PI;
  const l = la + (lb - la) * u, c = ca + (cb - ca) * u, h = ha + dh * u;
  const lin = mulM(OK_LMS_INV, mulM(OK_LAB_INV, [l, c * Math.cos(h), c * Math.sin(h)]).map(v => v ** 3));
  return lin.map(v => { v = clamp(v, 0, 1); return Math.round(255 * (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055)); });
}
/** Your own colors for a look (st.my_colors: 2 to 5), made for LEDs as the app does (show.led_color):
 *  a grey becomes a soft white and a dark pick is brightened. null: the look's own colors. */
function ledColor(hex) {
  const [r, g, b] = hexToRgb(hex).map(v => v / 255), v = Math.max(r, g, b), sat = v ? (v - Math.min(r, g, b)) / v : 0;
  if (sat < 0.12) return v >= 0.85 ? [255, 255, 255] : [255, 214, 170].map(c => c * Math.max(v, 0.6));
  const k = v < 0.65 ? 0.65 / v : 1;
  return [r, g, b].map(c => Math.min(255, c * k * 255));
}
function ownColors(st) {
  const list = (st.my_colors || []).filter(c => hexToRgb(c));
  return list.length >= 2 ? list.map(ledColor) : null;
}
/** The colors in order, blended as Gradient does, at u (0..1): first to last, or round (cyclic) back to the first. */
function throughColors(colors, u, cyclic) {
  const count = colors.length, parts = cyclic ? count : count - 1, pos = clamp(u, 0, 1) * parts;
  const k = Math.min(Math.floor(pos), parts - 1);
  return blendOk(colors[k], colors[(k + 1) % count], pos - k);
}
const smoothStep = (lo, hi, x) => { const k = clamp((x - lo) / (hi - lo), 0, 1); return k * k * (3 - 2 * k); };
const wrap1 = x => ((x % 1) + 1) % 1;
const PREVIEW = {
  rainbow: (t, n, st) => {
    const own = ownColors(st);
    return Array.from({ length: n }, (_, i) => own ? throughColors(own, wrap1(i / n - t * rate(st.speed) * 0.5), true) : hsvToRgb(i / n - t * rate(st.speed) * 0.5, 1, 1));
  },
  spectrum: (t, n, st) => {
    const own = ownColors(st), at = t * rate(st.speed) * 0.25;
    return Array(n).fill(own ? throughColors(own, wrap1(at), true) : hsvToRgb(at, 1, 1));
  },
  breathing: (t, n, st) => {
    const own = ownColors(st);
    const ph = t * rate(st.speed) * 0.5, lvl = Math.pow((1 - Math.cos(2 * Math.PI * ph)) / 2, 1.5);
    const base = own ? own[Math.floor(ph) % own.length] : hexToRgb(Math.floor(ph) % 2 ? st.color2 : st.color);
    return Array(n).fill(scaleRgb(base, 0.04 + 0.96 * lvl));
  },
  wave: (t, n, st) => {
    const own = ownColors(st);
    const a = hexToRgb(st.color), b = hexToRgb(st.color2), sh = t * rate(st.speed) * 0.5;
    return Array.from({ length: n }, (_, i) => {
      const m = (Math.sin(2 * Math.PI * (i / n - sh)) + 1) / 2;
      return own ? throughColors(own, m, false) : lerp(a, b, m);
    });
  },
  gradient: (t, n, st) => {
    const own = ownColors(st);
    const a = hexToRgb(st.color), b = hexToRgb(st.color2);
    return Array.from({ length: n }, (_, i) => own ? throughColors(own, n > 1 ? i / (n - 1) : 0, false) : blendOk(a, b, n > 1 ? i / (n - 1) : 0));
  },
  comet: (t, n, st) => {
    const own = ownColors(st);
    const head = (t * rate(st.speed) * 0.5 % 1) * n, tail = Math.max(2, n * 0.3);
    if (own) {   /* each pass its own color: an LED keeps the color of the head that lit it */
      const passes = t * rate(st.speed) * 0.5;
      return Array.from({ length: n }, (_, i) => {
        const behind = (((head - i) % n) + n) % n;
        const c = own[(((Math.floor(passes - behind / n)) % own.length) + own.length) % own.length];
        return scaleRgb(c, 0.06 + 0.94 * Math.pow(Math.max(0, 1 - behind / tail), 2));
      });
    }
    const c = hexToRgb(st.color), bg = scaleRgb(hexToRgb(st.color2), 0.06);
    return Array.from({ length: n }, (_, i) => lerp(bg, c, Math.pow(Math.max(0, 1 - (((head - i) % n) + n) % n / tail), 2)));
  },
  twinkle: (t, n, st) => {
    const own = ownColors(st);
    const c = hexToRgb(st.color), bg = scaleRgb(hexToRgb(st.color2), 0.12), r = rate(st.speed);
    if (own) {   /* every star in one of your colors, a new pick each twinkle */
      return Array.from({ length: n }, (_, i) => {
        const x = t * r * (0.5 + hash01(i, 11)) + hash01(i, 12);
        const pick = own[Math.floor(hash01(i, Math.floor(x + 0.25) + 100) * own.length) % own.length];
        return scaleRgb(pick, 0.1 + 0.9 * Math.pow(Math.max(0, Math.sin(2 * Math.PI * x)), 6));
      });
    }
    return Array.from({ length: n }, (_, i) => {
      const k = 0.5 + hash01(i, 11), p = hash01(i, 12);
      return lerp(bg, c, Math.pow(Math.max(0, Math.sin(2 * Math.PI * (t * r * k + p))), 6));
    });
  },
  fire: (t, n, st) => {
    const r = rate(st.speed) * 4;
    return Array.from({ length: n }, (_, i) => {
      const heat = 0.35 + 0.65 * (0.6 * noise(t * r + i * 3.7, 1) + 0.4 * noise(t * r * 2.3 + i * 5.1, 2));
      const pos = heat * (FIRE.length - 1), k = Math.min(Math.floor(pos), FIRE.length - 2);
      return lerp(FIRE[k], FIRE[k + 1], pos - k);
    });
  },
  aurora: (t, n, st) => {
    const r = rate(st.speed);
    return Array.from({ length: n }, (_, i) => {
      const x = i / n * 3;
      return hsvToRgb(0.33 + 0.42 * noise(x + t * r, 3), 0.85, 0.25 + 0.75 * noise(x * 1.7 - t * r * 1.3, 4));
    });
  },
  candle: (t, n, st) => {
    const k = st.speed / 100, x = t * (1.2 + 4 * k), period = 7 - 4 * k, slot = Math.floor(t / period);
    const stops = [[60, 12, 0], [235, 100, 6], [255, 190, 60]];
    return Array.from({ length: n }, (_, i) => {
      const off = i * 97.13, flame = 0.5 * noise(x + off, 11) + 0.3 * noise(x * 2.7 + off * 1.3, 12) + 0.2 * noise(x * 6.1 + off * 0.7, 13);
      let dip = 0;
      for (const s of [slot - 1, slot]) {   /* a gust now and then: a quick dip, a slow recovery */
        const d = t - ((s + 0.15 + 0.7 * hash01(s, 21)) * period + i / n * 0.25);
        const depth = hash01(i * 131 + s, 23) > 0.2 ? 0.35 + 0.5 * hash01(i * 131 + s, 22) : 0;
        dip = Math.max(dip, d < 0 ? 0 : depth * (d < 0.12 ? d / 0.12 : Math.exp(-(d - 0.12) / 0.7)));
      }
      const v = clamp((0.68 + (flame - 0.5) * (0.9 + 0.9 * k)) * (1 - dip), 0, 1) * 2;
      return v < 1 ? lerp(stops[0], stops[1], v) : lerp(stops[1], stops[2], v - 1);
    });
  },
  ocean: (t, n, st) => {
    const r = rate(st.speed) * 0.6, tau = 2 * Math.PI, deep = [0, 18, 85], blue = [0, 70, 160], teal = [0, 150, 165];
    return Array.from({ length: n }, (_, i) => {
      const u = i / n;
      const w = 0.5 + 0.5 * (0.55 * Math.sin(tau * (u * 1.6 - t * r * 0.5)) + 0.3 * Math.sin(tau * (u * 2.9 + t * r * 0.35 + 0.3))
        + 0.15 * Math.sin(tau * (u * 5.3 - t * r * 0.8)));
      const v = clamp(w * (0.7 + 0.5 * noise(u * 1.2 - t * r * 0.2, 31)), 0, 1);
      const base = v < 0.4 ? lerp(deep, blue, v / 0.4) : lerp(blue, teal, (v - 0.4) / 0.35);
      const f = clamp((v - 0.8) / 0.2, 0, 1);
      return lerp(base, [190, 240, 250], f * f * (3 - 2 * f) * 0.85);
    });
  },
  lava: (t, n, st) => {
    const r = rate(st.speed) * 0.3, bg = [58, 8, 8], red = [170, 8, 24], orange = [255, 105, 8], magenta = [225, 20, 120];
    const sm = (lo, hi, x) => { const k = clamp((x - lo) / (hi - lo), 0, 1); return k * k * (3 - 2 * k); };
    return Array.from({ length: n }, (_, i) => {
      const u = i / n, field = 0.55 * noise(u * 2.4 + t * r, 5) + 0.45 * noise(u * 1.5 - t * r * 0.7 + 7, 6);
      const out = lerp(bg, red, sm(0.38, 0.6, field));
      return lerp(out, lerp(orange, magenta, noise(u * 0.8 + t * r * 0.3, 8)), sm(0.48, 0.7, field));
    });
  },
  storm: (t, n, st) => {   /* a strike every ~6 s: two or three quick flashes, never more than three a second */
    const cloud = [26, 34, 54], bolt = [225, 235, 255], k = Math.floor(t / 6), d = t - (k * 6 + 1 + 3 * hash01(k, 51));
    const offs = hash01(k, 52) < 0.4 ? [0, 0.15] : [0, 0.15, 0.3], place = hash01(k, 53);
    let level = 0;
    offs.forEach((o, j) => { if (d >= o) level = Math.max(level, [1, 0.6, 0.8][j] * Math.exp(-(d - o) / 0.07)); });
    return Array.from({ length: n }, (_, i) => {
      const u = i / n, c = 0.55 * noise(u * 1.8 + t * 0.05, 41) + 0.45 * noise(u * 4.1 - t * 0.08, 42);
      const w = 0.15 + 0.85 * Math.exp(-(((u - place) / 0.22) ** 2));
      return lerp(cloud.map(v => v * (0.3 + 0.7 * c)), bolt, level * w);
    });
  },
  snow: (t, n, st) => {   /* the same flakes as effects.py's Snow, from a fixed seed */
    const seed = 7, night = [7, 16, 52], icy = [38, 78, 150], flake = [206, 226, 255], sp = Math.pow(rate(st.speed) / 0.3, 0.3);
    const bulb = n === 1, space = n > 1 ? 1 / n : 0.1;
    const fl = Array.from({ length: bulb ? 6 : 8 }, (_, k) => {
      const depth = hash01(k, seed + 2), phase = (t / (7 + 8 * hash01(k, seed + 6)) + hash01(k, seed + 7)) % 1;
      const glint = hash01(k, seed + 5) < 0.6 ? Math.sin(Math.PI * clamp(phase / 0.07, 0, 1)) ** 2 : 0;
      const amp = 0.5 + 0.45 * depth;
      return { pos: ((hash01(k, seed + 1) - (0.025 + 0.035 * depth) * sp * t) % 1 + 1) % 1,
        sigma: Math.max(0.008 + 0.014 * depth, 0.8 * space), amp: amp + (1 - amp) * glint, glint };
    });
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      let clear = 1, shine = 0;
      for (const f of fl) {
        const d = ((u - f.pos + 0.5) % 1 + 1) % 1 - 0.5, g = Math.exp(-0.5 * (d / f.sigma) ** 2);
        clear *= 1 - f.amp * g;
        shine += f.glint * g;
      }
      const sky = scaleRgb(bulb ? icy : night, 0.85 + 0.3 * noise(u * 2.2 + t * 0.03, 51));
      return lerp(lerp(sky, flake, 1 - clear), [255, 255, 255], Math.min(1, shine) * 0.55);
    });
  },
  string_lights: (t, n, st) => {   /* red, green, gold and blue bulbs, each dimming and brightening on its own */
    const bulbs = ownColors(st) || [[240, 24, 16], [24, 190, 52], [255, 160, 24], [24, 70, 255]], seed = 7;
    const sp = Math.pow(rate(st.speed) / 0.3, 0.5), depth = 0.15 + 0.35 * st.speed / 100;
    if (n === 1) {
      const pos = t * rate(st.speed) * 0.5, i = Math.floor(pos), k = clamp((pos - i - 0.55) / 0.45, 0, 1);
      const wave = Math.sin(2 * Math.PI * (t * (0.08 + 0.2 * hash01(0, seed + 1)) * sp + hash01(0, seed + 2)));
      return [scaleRgb(lerp(bulbs[i % bulbs.length], bulbs[(i + 1) % bulbs.length], k * k * (3 - 2 * k)), 1 - depth * (0.5 + 0.5 * wave) * 0.6)];
    }
    const pitch = n >= 24 ? 6 : n >= 10 ? 3 : 1;
    const ss = (lo, hi, x) => { const k = clamp((x - lo) / (hi - lo), 0, 1); return k * k * (3 - 2 * k); };
    return Array.from({ length: n }, (_, i) => {
      const x = (i + 0.5) / pitch, bulb = Math.floor(x), f = x - bulb;
      const shape = pitch === 1 ? 1 : ss(0, 0.14, f) * (1 - ss(0.54, 0.68, f));
      const wave = Math.sin(2 * Math.PI * (t * (0.08 + 0.2 * hash01(bulb, seed + 1)) * sp + hash01(bulb, seed + 2)));
      return scaleRgb(bulbs[bulb % bulbs.length], shape * (1 - depth * (0.5 + 0.5 * wave)));
    });
  },
  candy_cane: (t, n, st) => {   /* stripes of the two colors (red and white while they are still the app's violet and cyan) */
    const stock = st.color.toLowerCase() === "#7c4dff" && st.color2.toLowerCase() === "#00e5ff";
    const a = stock ? [222, 18, 36] : hexToRgb(st.color), b = stock ? [255, 246, 238] : hexToRgb(st.color2);
    const pairs = clamp(n / 16, 1, 24), own = ownColors(st);
    if (own) {   /* one stripe per color of yours, in order, with soft edges */
      return Array.from({ length: n }, (_, i) => {
        const x = wrap1(((i + 0.5) / n * pairs - t * rate(st.speed) * 0.35) * 2 / own.length);
        if (n === 1) return throughColors(own, x, true);
        const pos = x * own.length, at = Math.min(Math.floor(pos), own.length - 1);
        return lerp(own[at], own[(at + 1) % own.length], smoothStep(0.65, 1, pos - at));
      });
    }
    return Array.from({ length: n }, (_, i) => {
      const w = Math.cos(2 * Math.PI * ((i + 0.5) / n * pairs - t * rate(st.speed) * 0.35));
      let m = 0.5 + 0.5 * (n === 1 ? w : clamp(1.8 * w, -1, 1));
      if (n > 1) m = m * m * (3 - 2 * m);
      return lerp(a, b, m);
    });
  },
  fireworks: (t, n, st) => {   /* the same rockets and bursts as effects.py's Fireworks, from a fixed seed */
    const seed = 7, night = [3, 5, 16], rocket = [255, 190, 100], hot = [255, 244, 226], emberRgb = [255, 168, 58];
    const festive = [[255, 48, 40], [255, 188, 40], [48, 230, 96], [56, 116, 255], [255, 52, 200], [60, 220, 255]];
    const own = ownColors(st), colors = own || festive, space = n > 1 ? 1 / n : 0.1;
    const period = Math.max(2, 3.2 / Math.pow(rate(st.speed) / 0.3, 0.25)), jitter = period - 1.95, offs = [0, 0.65, 1.3];
    const bursts = [];
    for (let s = Math.max(0, Math.floor((t - 0.9 - jitter - 1.3 - 3.4) / period)); s <= Math.floor(t / period); s++) {
      const start = s * period + 0.9 + jitter * hash01(s, seed + 11), pick = hash01(s, seed + 12);
      const size = pick < 0.55 ? 1 : (pick < 0.88 || period < 3) ? 2 : 3;
      for (let j = 0; j < size; j++) {
        const k = s * 3 + j, at = start + offs[j];
        if (at - 0.9 <= t && t <= at + 3.4) bursts.push({ k, at, place: 0.3 + 0.6 * hash01(k, seed + 13), pick: hash01(k, seed + 14) });
      }
    }
    const out = Array.from({ length: n }, (_, i) => scaleRgb(night, 0.8 + 0.4 * noise((i + 0.5) / n * 2.4 + t * 0.02, 71)));
    for (const b of bursts) {
      const age = t - b.at, color = own ? colors[(b.k + seed) % colors.length] : colors[Math.floor(b.pick * colors.length) % colors.length];
      if (age < 0) {   /* the rocket: a warm spark climbing, with a short tail */
        const p = (age + 0.9) / 0.9, fade = (1 - smoothStep(0.9, 1, p)) * smoothStep(0, 0.15, p);
        const head = b.place - 0.35 * (1 - p) ** 2, tail = Math.max(0.06, 3 * space), sig = Math.max(0.015, 1.2 * space);
        for (let i = 0; i < n; i++) {
          const d = (i + 0.5) / n - head;
          out[i] = out[i].map((v, c) => v + rocket[c] * 0.85 * fade * (d <= 0 ? Math.exp(d / tail) : Math.exp(-0.5 * (d / sig) ** 2)));
        }
        continue;
      }
      const env = smoothStep(0, 0.14, age) * Math.exp(-age / 0.9), reach = 0.035 + 0.24 * (1 - Math.exp(-age / 0.45));
      const shade = scaleRgb(lerp(hot, color, smoothStep(0, 0.5, age)), 1 - 0.3 * smoothStep(0.6, 3, age));
      const ember = emberRgb.map((v, c) => v * 0.55 + color[c] * 0.45), gentle = 0.8 - 0.45 * clamp((space - 0.02) / 0.08, 0, 1);
      for (let i = 0; i < n; i++) {
        const u = (i + 0.5) / n;
        let add = shade.map(v => v * env * Math.exp(-0.5 * ((u - b.place) / Math.max(reach, 0.8 * space)) ** 2));
        let glow = 0;
        for (let e = 0; e < 7; e++) {
          const ke = b.k * 31 + e, delay = 0.15 + 0.7 * hash01(ke, seed + 21), life = 0.9 + 1.4 * hash01(ke, seed + 22);
          const q = clamp((age - delay) / life, 0, 1), lit = Math.sin(Math.PI * q) ** 2 * (0.65 + 0.35 * Math.sin(2 * Math.PI * (age * 2 + hash01(ke, seed + 23))));
          const pos = b.place + (hash01(ke, seed + 24) - 0.5) * 0.5 - 0.04 * (age - delay), sig = Math.max(0.006 + 0.006 * hash01(ke, seed + 25), 0.7 * space);
          glow += lit * Math.exp(-0.5 * ((u - pos) / sig) ** 2);
        }
        add = add.map((v, c) => v + ember[c] * gentle * Math.min(glow, 1));
        out[i] = out[i].map((v, c) => v + add[c]);
      }
    }
    return out.map(c => c.map(v => Math.max(0, Math.min(255, v))));
  },
  fireflies: (t, n, st) => {   /* the same fireflies as effects.py's Fireflies, from a fixed seed */
    const seed = 7, dusk = [3, 20, 27], glow = [176, 220, 52], pace = Math.pow(rate(st.speed) / 0.3, 0.35);
    const bulb = n === 1, space = n > 1 ? 1 / n : 0.1;
    const fl = Array.from({ length: bulb ? 2 : 7 }, (_, k) => {
      const duty = 0.5 + 0.15 * hash01(k, seed + 3), phase = t * pace / (9 + 8 * hash01(k, seed + 1)) + hash01(k, seed + 2);
      const cycle = Math.floor(phase), x = (phase - cycle) / duty, cell = k * 7919 + cycle;
      return { amp: (0.6 + 0.4 * hash01(cell, seed + 7)) * (bulb && hash01(cell, seed + 9) >= 0.55 ? 0 : 1) * Math.sin(Math.PI * clamp(x, 0, 1)) ** 2,
        pos: 0.05 + 0.9 * hash01(cell, seed + 6) + (hash01(k, seed + 5) - 0.5) * 0.12 * (x - 0.5),
        sigma: Math.max(0.02 + 0.015 * hash01(k, seed + 4), 0.8 * space) };
    });
    if (bulb) return [lerp([5, 28, 36], glow, 1 - fl.reduce((c, f) => c * (1 - 0.8 * f.amp), 1))];
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      const clear = fl.reduce((c, f) => c * (1 - f.amp * Math.exp(-0.5 * ((u - f.pos) / f.sigma) ** 2)), 1);
      return lerp(scaleRgb(dusk, 0.8 + 0.4 * noise(u * 2 + t * 0.02, 61)), glow, 1 - clear);
    });
  },
  rain: (t, n, st) => {   /* the same drops as effects.py's Rain, from a fixed seed: thin, running towards the start */
    const seed = 7, sky = [13, 21, 38], drop = [150, 190, 250], splash = [190, 222, 255], sp = Math.pow(rate(st.speed) / 0.3, 0.25);
    const ss = (lo, hi, x) => { const k = clamp((x - lo) / (hi - lo), 0, 1); return k * k * (3 - 2 * k); };
    if (n === 1) {
      let level = 0.3 * noise(t * 0.08, seed + 3);
      for (let k = 0; k < 4; k++) {
        const ph = (t * sp / (6 + 5 * hash01(k, seed + 7)) + hash01(k, seed + 8)) % 1;
        level += (0.45 + 0.35 * hash01(k, seed + 2)) * 0.55 * Math.sin(Math.PI * clamp(ph / 0.3, 0, 1)) ** 2;
      }
      return [lerp([22, 38, 70], [110, 158, 235], level)];
    }
    const space = 1 / n, count = clamp(Math.trunc(0.28 / (4.5 * space)), 2, 9);
    const ds = Array.from({ length: count }, (_, k) => {
      const depth = hash01(k, seed + 2), pace = (0.07 + 0.07 * depth) * sp, pos = (((hash01(k, seed + 1) - pace * t) % 1) + 1) % 1;
      const age = (1 - pos) / Math.max(pace, 1e-6);
      return { pos, amp: (0.45 + 0.35 * depth) * ss(0, 0.05, pos) * (1 - ss(0.95, 1, pos)),
        sigma: Math.max(0.013 + 0.006 * depth, 2 * space), tail: Math.max(0.025 + 0.03 * depth, 3 * space),
        glow: (hash01(k, seed + 5) < 0.3 ? 0.5 + 0.4 * hash01(k, seed + 6) : 0) * ss(0, 0.15, age) * Math.exp(-age / 0.45) * (age < 2.5 ? 1 : 0),
        spread: Math.max(0.015 + 0.03 * Math.min(age, 1.5), space) };
    });
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      let clear = 1, dry = 1;
      for (const f of ds) {
        const d = u - f.pos, head = Math.exp(-0.5 * (d / f.sigma) ** 2);
        clear *= 1 - f.amp * (d < 0 ? head : Math.exp(-d / f.tail) * (0.3 + 0.7 * head));
        dry *= 1 - f.glow * Math.exp(-0.5 * (Math.max(u - 0.01, 0) / f.spread) ** 2);
      }
      const out = lerp(scaleRgb(sky, 0.8 + 0.4 * noise(u * 2 + t * 0.04, 71)), drop, 1 - clear);
      return lerp(out, splash, (1 - dry) * 0.6);
    });
  },
  matrix: (t, n, st) => {   /* the same falling code as effects.py's Matrix, from a fixed seed: bright heads, green tails, running towards the start */
    const seed = 7, own = ownColors(st), code = own || [[0, 255, 70]], headRgb = [205, 255, 215];
    const pace = Math.pow(rate(st.speed) / 0.3, 0.3), space = n > 1 ? 1 / n : 0.1, count = clamp(Math.trunc(0.28 / (4.5 * space)), 2, 5);
    const out = Array.from({ length: n }, (_, i) => {
      const drift = noise((i + 0.5) / n * 2.6 - t * 0.04 * pace, seed + 57);
      return own ? scaleRgb(code[0], 0.012 + 0.05 * drift) : [0, 4 + 14 * drift, 1 + 5 * drift];
    });
    for (let k = 0; k < count; k++) {
      const run = (0.08 + 0.12 * hash01(k, seed + 52)) * pace, tail = Math.max(0.04 + 0.07 * hash01(k, seed + 53), 3 * space, 8 * run / 30);
      const sigma = Math.max(0.012 + 0.008 * hash01(k, seed + 54), 1.5 * space, 8 * run / 30);
      const length = 1 + 5 * tail + 3 * sigma, x = hash01(k, seed + 51) * length - run * t, cycle = Math.floor(x / length);
      const h = x - cycle * length - 5 * tail, amp = (0.6 + 0.4 * hash01(k, seed + 55)) * (1 - smoothStep(1 + sigma, 1 + 3 * sigma, h));
      const tint = code[(((k + seed + cycle) % code.length) + code.length) % code.length], hot = lerp(tint, headRgb, 0.75);
      for (let i = 0; i < n; i++) {
        const u = (i + 0.5) / n, d = u - h, tip = Math.exp(-0.5 * (d / sigma) ** 2), cell = Math.floor(u * 96);
        const flick = 1 - 0.35 * (0.5 + 0.5 * Math.sin(2 * Math.PI * (t * (0.5 + 0.8 * hash01(cell, seed + 61)) + hash01(cell, seed + 62))));
        const shape = (d < 0 ? tip : Math.exp(-d / tail) * (0.25 + 0.75 * tip) * (1 - (1 - flick) * smoothStep(0, 2, d / sigma))) * amp;
        out[i] = out[i].map((v, c) => v + Math.min(255, tint[c] * shape + (hot[c] - tint[c]) * (tip * amp) ** 2));
      }
    }
    return out.map(c => c.map(v => Math.max(0, Math.min(255, v))));
  },
  starfield: (t, n, st) => {   /* the same flight as effects.py's Starfield, from a fixed seed: stars born in the middle, rushing out to both ends */
    const seed = 7, own = ownColors(st), far = [120, 160, 255], near = [236, 242, 255], sky = [2, 4, 20], haze = [6, 14, 52], life = 0.7;
    const pace = Math.pow(rate(st.speed) / 0.3, 0.3), bulb = n === 1, space = n > 1 ? 1 / n : 0.1;
    const stars = Array.from({ length: bulb ? 3 : 8 }, (_, k) => {
      const period = 3.5 + 4 * hash01(k, seed + 71), phase = t * pace * (bulb ? 0.5 : 1) / period + hash01(k, seed + 72);
      const cycle = Math.floor(phase), p = Math.min((phase - cycle) / life, 1), cell = k * 7919 + cycle;
      const side = hash01(cell, seed + 74) < 0.5 ? -1 : 1, bright = 0.65 + 0.35 * hash01(k, seed + 73);
      const env = smoothStep(0, 0.2, p) * (0.08 + 0.92 * p ** 1.5) * (1 - smoothStep(0.66, 1, p));
      const tint = own ? own[(((k + seed + cycle) % own.length) + own.length) % own.length].map((v, c) => v * 0.5 + near[c] * 0.5) : lerp(far, near, p ** 0.6);
      const moves = 0.9 * 2.2 * p ** 1.2 * pace / (period * life);
      return { p, side, bright, env, tint, pos: 0.5 + (hash01(cell, seed + 76) - 0.5) * 0.03 + side * 0.9 * p ** 2.2,
        sigma: Math.max(0.007 + 0.012 * p, 1.5 * space, 6 * moves / 30), streak: Math.max(0.02 + 0.07 * p, 2 * space, 6 * moves / 30) };
    });
    if (bulb) {
      const add = [0, 0, 0];
      for (const s of stars) { const w = s.bright * 0.7 * Math.sin(Math.PI * s.p) ** 2; s.tint.forEach((v, c) => { add[c] += w * v; }); }
      return [sky.map((v, c) => Math.min(255, v * 1.6 + add[c]))];
    }
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n, out = scaleRgb(sky, 0.8 + 0.4 * noise(u * 2.2 + t * 0.02, seed + 75)).map((v, c) => v + haze[c] * 0.35 * Math.exp(-0.5 * ((u - 0.5) / 0.18) ** 2));
      for (const s of stars) {
        const d = (u - s.pos) * s.side, tip = Math.exp(-0.5 * (d / s.sigma) ** 2);
        const shape = (d > 0 ? tip : Math.exp(d / s.streak) * (0.3 + 0.7 * tip)) * s.env * s.bright;
        s.tint.forEach((v, c) => { out[c] += Math.min(255, v * shape); });
      }
      return out.map(v => Math.max(0, Math.min(255, v)));
    });
  },
  disco_ball: (t, n, st) => {   /* the same spots as effects.py's Disco ball, from a fixed seed: small spots sweeping across, all the same way */
    const seed = 7, own = ownColors(st), spot = [255, 250, 240], space = n > 1 ? 1 / n : 0.1, pace = Math.pow(rate(st.speed) / 0.3, 0.4);
    const margin = 0.25, length = 1 + 2 * margin, count = clamp(Math.trunc(0.8 / (3 * space)), 3, 9);
    const spots = Array.from({ length: count }, (_, k) => {
      const run = (0.05 + 0.08 * hash01(k, seed + 82)) * pace, x = hash01(k, seed + 81) * length + run * t, cycle = Math.floor(x / length);
      const pos = x - cycle * length - margin, gate = smoothStep(-margin, -margin / 5, pos) * (1 - smoothStep(1 + margin / 5, 1 + margin, pos));
      const swell = 0.3 + 0.7 * (0.5 + 0.5 * Math.sin(2 * Math.PI * (t / (3.5 + 4 * hash01(k, seed + 84)) + hash01(k, seed + 85))));
      const tint = own ? own[(((k + seed + cycle) % own.length) + own.length) % own.length].map((v, c) => v * 0.8 + spot[c] * 0.2) : spot;
      return { pos, tint, amp: 0.9 * swell * gate, sigma: Math.max(0.008 + 0.01 * hash01(k, seed + 83), Math.min(1.5 * space, 0.18), 8 * run / 30) };
    });
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n, wash = 0.8 + 0.4 * noise(u * 2 + t * 0.02, seed + 86);
      const out = own ? scaleRgb(own[0], 0.03 * wash) : scaleRgb([5, 5, 12], wash);
      for (const s of spots) {
        const w = Math.exp(-0.5 * ((u - s.pos) / s.sigma) ** 2) * s.amp;
        s.tint.forEach((v, c) => { out[c] += Math.min(255, v * w); });
      }
      return out.map(v => Math.max(0, Math.min(255, v)));
    });
  },
  plasma: (t, n, st) => {   /* three slow sine fields mixed, between the two colors (magenta and cyan while they are still the app's violet and cyan) */
    const stock = st.color.toLowerCase() === "#7c4dff" && st.color2.toLowerCase() === "#00e5ff";
    const a = stock ? [255, 30, 170] : hexToRgb(st.color), b = stock ? [0, 215, 255] : hexToRgb(st.color2);
    const own = ownColors(st);
    const seed = 7, r = rate(st.speed) * 0.35, tau = 2 * Math.PI, p = Array.from({ length: 6 }, (_, i) => hash01(i, seed + 8));
    const ss = (lo, hi, x) => { const k = clamp((x - lo) / (hi - lo), 0, 1); return k * k * (3 - 2 * k); };
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      const s = 0.4 * Math.sin(tau * (u * 1.3 + t * r * 0.6 + p[0])) + 0.35 * Math.sin(tau * (u * 2.1 - t * r * 0.45 + p[1]))
        + 0.25 * Math.sin(tau * (u * 0.7 + 0.35 * Math.sin(tau * (t * r * 0.3 + p[2])) + t * r * 0.2 + p[3]));
      const glow = 0.78 + 0.22 * (0.5 + 0.5 * Math.sin(tau * (u * 1.7 - t * r * 0.35 + p[4])));
      const mix = ss(0.1, 0.9, 0.5 + 0.5 * clamp(1.35 * s, -1, 1));
      return scaleRgb(own ? throughColors(own, mix, false) : blendOk(a, b, mix), glow);
    });
  },
  sunset: (t, n, st) => {   /* orange to pink to violet-blue, sliding very slowly, with the sun low at the orange end */
    const seed = 7, p = rate(st.speed) * 0.25, tau = 2 * Math.PI, ph = [0, 1, 2].map(i => hash01(i, seed + 9));
    const stops = [[232, 70, 4], [238, 56, 138], [62, 46, 208]], sun = [255, 150, 30];
    const ramp = x => x < 0.5 ? lerp(stops[0], stops[1], x / 0.5) : lerp(stops[1], stops[2], (x - 0.5) / 0.5);
    if (n === 1) {
      const x = 0.5 - 0.5 * Math.cos(tau * (t * p * 0.5 + ph[0]));
      return [lerp(ramp(x), sun, 0.35 * (1 - x) ** 2)];
    }
    const at = 0.16 + 0.06 * Math.sin(tau * (t * p * 0.35 + ph[1]));
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      const x = clamp(0.07 + 0.86 * u + 0.06 * Math.sin(tau * (t * p * 0.5 + ph[0])) + 0.05 * (noise(u * 1.5 + t * p * 0.3, seed + 4) - 0.5), 0, 1);
      return lerp(scaleRgb(ramp(x), 0.85 + 0.15 * noise(u * 2.5 - t * p * 0.2, seed + 5)), sun, 0.55 * Math.exp(-0.5 * ((u - at) / 0.14) ** 2));
    });
  },
  my_keyboard: (t, n, st) => {   /* the painted keys in a row (a few made-up ones before anything is painted) */
    const own = Object.entries(st.paint || {}).sort((a, b) => a[0] - b[0]).map(e => hexToRgb(e[1])).filter(Boolean);
    const list = own.length ? own : ["#ff3b5c", "#ffb03b", "#3bff8a", "#3bc8ff", "#8a5bff"].map(hexToRgb);
    return Array.from({ length: n }, (_, i) => list[Math.floor(i / n * list.length)]);
  },
  typing: (t, n, st) => {   /* someone typing: a key every 0.17 s, with pauses between words */
    const c = hexToRgb(st.color), bg = scaleRgb(hexToRgb(st.color2), 0.08), tau = 1.6 * Math.pow(0.12, st.speed / 100);
    const level = new Array(n).fill(0), step = 0.17, last = Math.floor(t / step);
    for (let k = last; k >= Math.max(0, last - Math.ceil(3 / step)); k--) {
      if (hash01(k, 21) < 0.22) continue;
      const age = t - k * step, x = hash01(k, 22) * 10;
      for (let i = 0; i < n; i++) {
        const d = Math.abs((i + 0.5) / n * 10 - x);
        level[i] += Math.exp(-((d / 0.6) ** 2)) * Math.exp(-age / tau)
          + 0.6 * Math.exp(-(((d - 6 * age / tau) / 1.0) ** 2)) * Math.exp(-age / (1.2 * tau));
      }
    }
    return level.map(v => lerp(bg, c, Math.min(1, v)));
  },
  key_heat: (t, n, st) => {   /* a made-up typist: a few favorite keys that stay warm and come and go, from deep blue through teal and yellow to orange-red */
    const own = ownColors(st), stops = [[0, [6, 12, 58]], [0.35, [0, 130, 150]], [0.68, [255, 205, 40]], [1, [255, 62, 10]]];
    const at = v => { for (let k = 1; k < stops.length; k++) if (v <= stops[k][0]) return lerp(stops[k - 1][1], stops[k][1], (v - stops[k - 1][0]) / (stops[k][0] - stops[k - 1][0])); return stops[3][1]; };
    const spots = Array.from({ length: 9 }, (_, k) => ({ x: hash01(k, 31), w: 0.3 + 0.7 * hash01(k, 32), p: hash01(k, 33) }));
    return Array.from({ length: n }, (_, i) => {
      const u = (i + 0.5) / n;
      let v = 0;
      for (const s of spots) v = Math.max(v, s.w * (0.75 + 0.25 * Math.sin(2 * Math.PI * (t / 14 + s.p))) * Math.exp(-(((u - s.x) / (n > 2 ? 0.06 : 1)) ** 2)));
      if (n <= 2) v = 0.5 + 0.2 * Math.sin(t / 5);
      return own ? scaleRgb(throughColors(own, v, false), 0.2 + 0.8 * v) : at(v);
    });
  },
  pc_load: (t, n, st) => {   /* a made-up load that swells and settles, with a busy burst now and then */
    const load = clamp(0.3 + 0.2 * Math.sin(t * 0.7) + 0.5 * Math.max(0, Math.sin(t * 0.35)) ** 3, 0, 1);
    const idle = hexToRgb(st.color), busy = hexToRgb(st.color2), fill = lerp(idle, busy, load), dim = scaleRgb(idle, 0.12);
    return Array.from({ length: n }, (_, i) => lerp(dim, fill, load * n - i));
  },
  weather: (t, n, st) => {   /* the weather outside (the real one when known, else a round of them): warm sun, drifting shade, grey-blue, rain, snow, storm, fog */
    const known = S.data && S.data.weather && S.data.weather.kind;
    const kinds = ["sunny", "clouds", "overcast", "rain", "snow", "storm", "fog"], kind = known || kinds[Math.floor(t / 5) % kinds.length];
    if (kind === "rain" || kind === "snow" || kind === "storm") return PREVIEW[kind](t, n, st);
    const u = i => (i + 0.5) / n, sunny = [255, 214, 140];
    return Array.from({ length: n }, (_, i) => kind === "sunny" ? sunny
      : kind === "clouds" ? scaleRgb(sunny, 0.5 + 0.5 * clamp((noise(u(i) * 1.4 + t * 0.02, 91) - 0.25) * 2, 0, 1))
      : kind === "overcast" ? scaleRgb([112, 134, 166], 0.88 + 0.2 * noise(u(i) * 1.4 + t * 0.02, 91))
      : [140, 144, 151]);
  },
  windows_accent: (t, n) => Array(n).fill(lerp([0, 120, 212], [76, 194, 255], 0.5 + 0.5 * Math.sin(t * 0.6))),   /* (Windows' blue: the real one shows on the lights) */
  app_color: (t, n) => {   /* the program in front: its color when known, else a slow round of well-known ones */
    const now = S.data && S.data.appColor && S.data.appColor.color, own = ["#5865f2", "#1db954", "#2f80ed", "#ff7139"];
    const k = (t / 3) % own.length, i = Math.floor(k);
    return Array(n).fill(now ? hexToRgb(now) : lerp(hexToRgb(own[i]), hexToRgb(own[(i + 1) % own.length]), clamp(k - i - 0.7, 0, 0.3) / 0.3));
  },
  follow: (t, n) => {   /* one light's look carried over to another: a soft blend that drifts, as if it were taken from somewhere */
    const ring = [[0, 229, 255], [124, 77, 255], [255, 59, 210]];
    return Array.from({ length: n }, (_, i) => {
      const x = wrap1(i / n - t * 0.08) * ring.length, k = Math.floor(x);
      return lerp(ring[k], ring[(k + 1) % ring.length], x - k);
    });
  },
  album_colors: (t, n) => {   /* the cover's colors when known, else the quiet warm ones: a slow drift along the light */
    const have = S.data && S.data.album && S.data.album.colors && S.data.album.colors.length ? S.data.album.colors : ["#c98a4b", "#b0647a", "#e8cfa8"];
    const cols = have.map(hexToRgb).filter(Boolean);
    return Array.from({ length: n }, (_, i) => {
      const k = ((((i + 0.5) / n) * 0.7 + t * 0.03) % 1) * cols.length, j = Math.floor(k);
      return lerp(cols[j % cols.length], cols[(j + 1) % cols.length], k - j);
    });
  },
  daylight: (t, n) => {
    const k = (t * 1.0) % SUN_DAY.length, i = Math.floor(k);
    return Array(n).fill(lerp(SUN_DAY[i], SUN_DAY[(i + 1) % SUN_DAY.length], k - i));
  },
  screen_sound: (t, n, st) => {   /* the screen, and a shot every ~1.3 s, left or right */
    const base = PREVIEW.screen(t, n, st), shot = Math.floor(t / 1.3), age = t - shot * 1.3;
    const x = hash01(shot, 31) < 0.5 ? 0.2 : 0.8, k = Math.exp(-age / 0.09);
    return base.map((c, i) => lerp(c, [255, 236, 210], Math.min(1, k * (0.2 + 0.8 * Math.exp(-((((i + 0.5) / n - x) / 0.3) ** 2))))));
  },
  screen: (t, n) => {
    const k = (t * 0.25) % SCREEN_DEMO.length, i = Math.floor(k);
    return Array(n).fill(lerp(SCREEN_DEMO[i], SCREEN_DEMO[(i + 1) % SCREEN_DEMO.length], k - i));
  },
  /* Music previews run on a made-up 118 BPM track (see fakeAudio); the lights use real audio. */
  music_pulse: (t, n, st) => {
    const a = fakeAudio(t), base = hexToRgb(a.beat_count % 2 ? st.color2 : st.color);
    const flash = Math.exp(-a.since_beat / (0.08 + 0.45 * (1 - st.speed / 100)));
    return Array(n).fill(scaleRgb(base, Math.max(0.12 + 0.35 * a.level, flash)));
  },
  music_spectrum: (t, n) => {
    const b = fakeAudio(t).bands;
    return Array.from({ length: n }, (_, i) => {
      const p = i / (n - 1), f = p * (b.length - 1), k = Math.min(Math.floor(f), b.length - 2);
      return hsvToRgb(p * 0.78, 1, 0.05 + 0.95 * (b[k] + (b[k + 1] - b[k]) * (f - k)));
    });
  },
  music_show: (t, n) => {  // a few of the show's looks in turn: chase, alternate, center-out
    const a = fakeAudio(t), beat = t / (60 / 118), k = Math.floor(beat), look = Math.floor(beat / 8) % 3;
    const pal = [[0, 229, 255], [42, 75, 255], [255, 0, 200], [255, 255, 255]], c = pal[k % pal.length];
    if (look === 2 && beat % 8 > 7.6) return Array(n).fill([255, 255, 255]);  // a strobe hit into the next look
    const kick = Math.exp(-a.since_beat / 0.11);
    return Array.from({ length: n }, (_, i) => {
      const x = (i + 0.5) / n;
      if (look === 0) {
        const pos = Math.floor(k / 4) % 2 ? 1 - beat % 1 : beat % 1;
        return scaleRgb(c, 0.08 + 0.92 * Math.max(0, 1 - Math.abs(x - pos) / 0.25) ** 2);
      }
      if (look === 1) return (Math.floor(x * 6) + k) % 2 ? scaleRgb(pal[(k + 1) % pal.length], 0.08) : scaleRgb(c, 0.4 + 0.6 * kick);
      return scaleRgb(c, 0.06 + 0.94 * Math.exp(-(((Math.abs(x - 0.5) * 2 - beat % 1) / 0.2) ** 2)));
    });
  },
  music_party: (t, n, st) => {
    const a = fakeAudio(t), punch = st.speed / 100, step = 0.05 + 0.07 * punch;
    const hue = (a.beat_count - 1 + 1 - Math.exp(-a.since_beat / (0.6 - 0.4 * punch))) * step;
    const swell = Math.exp(-a.since_beat / (0.25 + 0.35 * (1 - punch)));
    const v = Math.min(1, 0.4 + 0.35 * a.level + (0.15 + 0.15 * punch) * swell);
    return Array.from({ length: n }, (_, i) => hsvToRgb(hue + 0.1 * i / n, 1, v));
  },
  music_ripple: (t, n, st) => {
    const a = fakeAudio(t), travel = 0.6 + 1.6 * st.speed / 100;
    return Array.from({ length: n }, (_, i) => {
      const x = i / (n - 1);
      let v = 0.05 + 0.18 * a.level;
      for (const age of a.beats_ago) { const d = Math.abs(x - age * travel); if (d < 0.12) v += (1 - d / 0.12) * Math.exp(-age * 1.2); }
      return hsvToRgb(t * 0.04 + x * 0.35, 1, Math.min(1, v));
    });
  },
  music_vu: (t, n, st) => {
    const a = fakeAudio(t), lo = hexToRgb(st.color), hi = hexToRgb(st.color2), lit = a.level * n;
    return Array.from({ length: n }, (_, i) => (i < lit ? lerp(lo, hi, i / (n - 1)) : scaleRgb(lo, 0.04)));
  },
  music_romantic: (t, n, st) => {
    const a = fakeAudio(t), c1 = hexToRgb(st.color), c2 = hexToRgb(st.color2), r = rate(st.speed) * 0.25;
    const env = 0.35 + 0.4 * Math.exp(-a.since_beat / 0.5);
    return Array.from({ length: n }, (_, i) => {
      const x = i / (n - 1), mix = clamp(0.5 + 0.35 * Math.sin(2 * Math.PI * (x * 1.2 - t * r)), 0, 1);
      let swell = 0;
      for (const age of a.beats_ago) {
        const d = Math.abs(Math.abs(x - 0.5) * 2 - age * 0.9);
        if (d < 0.35) swell += (1 - d / 0.35) * Math.exp(-age * 1.4) * 0.35;
      }
      return scaleRgb(lerp(c1, c2, mix), Math.min(1, 0.12 + 0.88 * env + swell));
    });
  },
  music_organ: (t, n) => {
    const a = fakeAudio(t), avg = (s, e) => a.bands.slice(s, e).reduce((x, y) => x + y, 0) / (e - s);
    const b = avg(0, 4), m = avg(4, 10), h = avg(10, 16);
    return Array.from({ length: n }, (_, i) => {
      const x = i / (n - 1);
      return [b * (0.55 + 0.45 * (1 - x)), m * (0.55 + 0.45 * (1 - Math.abs(x - 0.5) * 2)), h * (0.55 + 0.45 * x)].map(v => Math.min(1, v) * 255);
    });
  },
  music_bloom: (t, n, st) => {
    const a = fakeAudio(t), c1 = hexToRgb(st.color), c2 = hexToRgb(st.color2);
    const size = Math.min(1, 0.75 * a.level + 0.35 * Math.exp(-a.since_beat / 0.25) * 0.8);
    return Array.from({ length: n }, (_, i) => {
      const d = Math.abs(i / (n - 1) - 0.5) * 2;
      return d <= size ? lerp(c1, c2, d) : scaleRgb(c1, 0.04);
    });
  },
  music_sparkle: (t, n, st) => {
    const a = fakeAudio(t), decay = 0.25 + 0.6 * (1 - st.speed / 100);
    return Array.from({ length: n }, (_, i) => {
      const lit = hash01(i * 31 + a.beat_count * 131, 5) < 0.22;
      const v = lit ? Math.exp(-a.since_beat / decay) : 0;
      const glitter = hash01(i * 17 + Math.floor(t * 12), 6) < 0.05 ? 0.8 : 0;
      return v >= glitter ? hsvToRgb(hash01(i + a.beat_count * 7, 8), 1, Math.max(0.04, v)) : hsvToRgb(0, 0, glitter);
    });
  },
  music_meteor: (t, n, st) => {
    const a = fakeAudio(t), travel = 0.9 + 1.8 * st.speed / 100, tail = 0.28, first = a.beat_count - a.beats_ago.length + 1;
    const out = Array.from({ length: n }, () => [0, 0, 0]);
    a.beats_ago.slice().reverse().forEach((age, j) => {
      const index = a.beat_count - j, head = age * travel, color = hsvToRgb(hash01(index, 11), 0.9, 1);
      for (let i = 0; i < n; i++) {
        const x = i / (n - 1), d = head - (index % 2 === 0 ? x : 1 - x);
        if (d >= 0 && d < tail) {
          const c = scaleRgb(color, Math.pow(1 - d / tail, 2) * Math.exp(-age * 0.6));
          out[i] = out[i].map((p, k) => Math.max(p, c[k]));
        }
      }
    });
    return out;
  },
  music_fire: (t, n, st) => {
    const a = fakeAudio(t), phase = t * rate(st.speed) * (1.5 + 6 * a.level * 0.7), glow = 0.35 + 0.65 * a.level;
    return Array.from({ length: n }, (_, i) => {
      const heat = Math.min(1, 0.15 + (0.45 + 0.4 * a.level) * (0.6 * noise(phase + i * 3.7, 1) + 0.4 * noise(phase * 2.3 + i * 5.1, 2)));
      const pos = heat * (FIRE.length - 1), k = Math.min(Math.floor(pos), FIRE.length - 2);
      return scaleRgb(lerp(FIRE[k], FIRE[k + 1], pos - k), glow);
    });
  },
  music_aurora: (t, n, st) => {
    const a = fakeAudio(t), phase = t * rate(st.speed) * (0.3 + 2.5 * a.level * 0.6);
    return Array.from({ length: n }, (_, i) => {
      const x = i / n * 3;
      return hsvToRgb(0.33 + 0.42 * noise(x + phase, 3), 0.85, Math.min(1, (0.2 + 0.6 * a.level) * (0.35 + 0.65 * noise(x * 1.7 - phase * 1.3, 4))));
    });
  },
  music_heart: (t, n, st) => {
    const a = fakeAudio(t), c1 = hexToRgb(st.color), c2 = hexToRgb(st.color2), w = 0.05 + 0.05 * (1 - st.speed / 100);
    const s = a.since_beat, v = Math.max(Math.exp(-(((s - 0.04) / w) ** 2)), 0.65 * Math.exp(-(((s - 0.04 - 3.2 * w) / w) ** 2)));
    const rest = 0.1 + 0.15 * a.level;
    return Array(n).fill(scaleRgb(lerp(c2, c1, v), rest + (1 - rest) * v));
  },
};
function fakeAudio(t) {
  const period = 60 / 118, beat = Math.floor(t / period), since = t - beat * period;
  const kick = Math.exp(-since / 0.2);
  return {
    level: Math.min(1, 0.45 + 0.4 * kick), beat_count: beat, since_beat: since,
    beats_ago: [0, 1, 2, 3].map(k => since + k * period),
    bands: Array.from({ length: 16 }, (_, i) => clamp((i < 4 ? 0.35 + 0.6 * kick : 0.2) + 0.55 * noise(t * 2.5 + i * 0.9, 9) - 0.15, 0, 1)),
  };
}

/* The looks that follow something else: the PC, the screen, the weather, the sun or another light (the music looks
   are their own group). Every other look is an animation. */
const FX_FOLLOWS = new Set(["typing", "key_heat", "pc_load", "daylight", "weather", "app_color", "album_colors", "follow",
  "windows_accent", "screen", "screen_sound"]);
const FX_USED_SHOWN = 4;
/** "Used last": the looks picked by hand (kept by the app). Read once when the tab opens, or for other lights, so the
 *  cards don't move under the mouse. */
function fxUsedIds() {
  const key = JSON.stringify(S.selected);
  if (!S.fxUsed || S.fxUsed.key !== key) {
    const list = (S.data.settings || {}).recent_looks;
    S.fxUsed = { key, ids: [...new Set(Array.isArray(list) ? list : [])] };
  }
  return S.fxUsed.ids;
}

function buildEffects() {
  const picks = S.data.effects.filter(e => e.group !== "game" && e.group !== "timer");
  const used = fxUsedIds().map(id => picks.find(e => e.id === id)).filter(Boolean);
  const sig = S.data.effects.map(e => e.id).join() + "|" + used.map(e => e.id).join();
  if (S.fxBuilt === sig) return;
  S.fxBuilt = sig;
  const card = (e, group) => h("button", {
    class: "fx-card" + (e.group === "music" ? " fx-music" : ""), type: "button", "data-fx": e.id, "data-fxgroup": group,
    "aria-label": group === "used" ? `${e.name}, used last` : null,      // (its twin below has the same name)
    onclick: () => e.id === PAINT_ID      // (My keyboard goes to the keyboards only)
      ? send(paintKeyboards().map(d => d.id), { mode: "effect", on: true, effect: e.id }, "fx", !!S.selected)
      : e.id === FOLLOW_ID ? startFollow()      // ("Same as another light" starts with a light to follow)
      : sendTargets({ mode: "effect", on: true, effect: e.id }, "fx"),
  }, h("canvas", { height: "14", "aria-hidden": "true" }), h("span", { class: "fx-name", text: e.name, title: e.name }),
    h("span", { class: "fx-on", "aria-hidden": "true", text: "On" }));
  const anim = picks.filter(e => e.group !== "music" && !FX_FOLLOWS.has(e.id));
  const pc = picks.filter(e => e.group !== "music" && FX_FOLLOWS.has(e.id));
  const music = picks.filter(e => e.group === "music");
  const title = (group, ...kids) => h("div", { class: "fx-group", "data-fxgroup": group, role: "heading", "aria-level": "3", tabindex: "-1" }, ...kids);
  fill($("#fx-grid"), 
    used.length ? title("used", icon("spark"), "Used last") : null,
    ...used.map(e => card(e, "used")),
    title("anim", icon("spark"), "Animations"),
    ...anim.map(e => card(e, "anim")),
    pc.length ? title("pc", icon("spark"), "Follows your PC and screen") : null,
    ...pc.map(e => card(e, "pc")),
    music.length ? title("music", icon("music"), "Moves to the music",
      h("span", { class: "fx-group-hint", text: "Follows what your PC plays" })) : null,
    ...music.map(e => card(e, "music")));
}

/* ---- the jumps under "Find a look": one for each group of looks that shows now ---- */
const FX_JUMPS = { used: "Used last", anim: "Animations", pc: "Your PC", music: "Music" };
const fxTitles = () => [...document.querySelectorAll("#fx-grid .fx-group")].filter(g => !g.hasAttribute("data-fx-off"));
function syncFxJumps() {
  const row = $("#fx-jumps"), groups = fxTitles().map(g => g.dataset.fxgroup);
  row.hidden = groups.length < 2;
  if (row.dataset.sig !== groups.join()) {       // (only when the groups change: the buttons keep the focus)
    row.dataset.sig = groups.join();
    fill(row, ...groups.map(g => h("button", { type: "button", "data-fxjump": g, text: FX_JUMPS[g], onclick: () => jumpToGroup(g) })));
  }
  markFxJump();
}
/** Marks the jump of the group you are looking at: the last title that has reached the top of the list. */
function markFxJump() {
  placeFxBar();
  const panel = $("#tab-effects"), head = $("#fx-head"), bar = $("#fx-bar"), titles = fxTitles();
  if (!titles.length) return;
  const line = (S.fxBar && !bar.hidden ? bar : head).getBoundingClientRect().bottom + 24;     // (the list shows from under the bar)
  let at = titles.filter(g => g.getBoundingClientRect().top <= line).pop() || titles[0];
  if (panel.scrollTop > 0 && panel.scrollTop + panel.clientHeight >= panel.scrollHeight - 2) at = titles[titles.length - 1];
  for (const b of $("#fx-jumps").children) {
    if (b.dataset.fxjump === at.dataset.fxgroup) b.setAttribute("aria-current", "true");
    else b.removeAttribute("aria-current");
  }
}
function jumpToGroup(group) {
  const title = fxTitles().find(g => g.dataset.fxgroup === group);
  if (!title) return;
  title.scrollIntoView({ block: "start", behavior: smoothScroll() });
  title.focus({ preventScroll: true });          // (Tab goes on into the group, and a screen reader says where you are)
}

/* ---- the bar under the sticky head: the look that is on, once its settings have scrolled away ----
   It lies over the list (style.css .fx-bar), so nothing moves when it comes or goes. S.fxBar: {name, speed} or null (fxBarFor). */
const FX_BAR_HIGH = 40;      // (the height of .fx-bar)
function placeFxBar() {
  const panel = $("#tab-effects"), head = $("#fx-head"), bar = $("#fx-bar"), what = S.fxBar;
  // (what is scrolled to, or focused, is not under the sticky part; the bar counts before it shows: it is there once you arrive)
  panel.style.scrollPaddingTop = `${head.offsetHeight + 4 + (what ? FX_BAR_HIGH : 0)}px`;
  let show = false;
  if (what && panel.scrollTop > 0) {
    const last = what.speed ? $("#fx-speed-row") : $("#fx-now");       // (gone under the head: then the bar takes over)
    show = last.getBoundingClientRect().bottom <= head.getBoundingClientRect().bottom;
  }
  if (what) {
    setText($("#fx-bar-name"), what.name);
    $("#fx-bar-name").title = what.name;
    $("#fx-bar-speed").hidden = $("#fx-bar-word").hidden = !what.speed;
    $("#fx-bar-settings").setAttribute("aria-label", `Settings of ${what.name}`);
  }
  // (the bar goes, or its slider does, while the keyboard is on it: the focus goes to the same thing above, never to nothing)
  const held = bar.hidden ? null : document.activeElement;
  if (held && held === $("#fx-bar-speed") && (!show || !what.speed)) (what && what.speed ? $("#fx-speed") : show ? $("#fx-bar-settings") : $("#fx-now")).focus({ preventScroll: true });
  else if (held && held === $("#fx-bar-settings") && !show) $("#fx-now").focus({ preventScroll: true });
  bar.hidden = !show;
}
/** What the bar says for the lights the panel is for: null without a look of Glowstage's, or with one that has nothing to set. */
function fxBarFor(now, st) {
  if (now.kind !== "look" || st.mode !== "effect") return null;
  const speed = $("#fx-speed-row").style.display !== "none";
  const more = ["#fx-mine", "#fx-flow", "#fx-screen", "#fx-weather", "#fx-appcolor", "#fx-follow", "#fx-paint", "#tab-effects .pulse"];
  return speed || $("#fx-colors").style.display !== "none" || more.some(sel => !$(sel).hidden) ? { name: now.name, speed } : null;
}
/** "Settings" in the bar: back to the top part, with the keyboard on its "Now" line (Tab goes on to the settings). */
function toFxSettings() {
  $("#fx-now").focus({ preventScroll: true });
  $("#tab-effects").scrollTo({ top: 0, behavior: smoothScroll() });
}
/** The speed slider of the tab and the one in the bar are one setting: the other one moves along. */
function fxSpeedInput(e) {
  for (const s of [$("#fx-speed"), $("#fx-bar-speed")]) { if (s !== e.target) s.value = e.target.value; rangeText(s); }
  $("#fx-speed-val").textContent = e.target.value;
  sendTargets({ speed: Number(e.target.value) }, "speed");
}

/* ===== find a look (the Effects tab of the panel) ===== */
/* A look shows when every word typed is in its name or in its group's name ("music" finds the music looks): the
   backend's looks have no other words. The cards are only marked (data-fx-off), never rebuilt, so the clicks, the
   ids, the cards that hide for the target (card.hidden) and the keyboard stay as they are. */
const FX_GROUP_WORDS = { anim: "animations", pc: "animations", music: "moves to the music" };
function lookMatches(card, query) {
  const fx = S.data.effects.find(e => e.id === card.dataset.fx);
  return presetNameMatches(`${fx ? fx.name : ""} ${FX_GROUP_WORDS[card.dataset.fxgroup] || ""}`, query);
}
/** The cards a person can pick now: not hidden for the target, not filtered away. */
function looksShown() {
  return [...document.querySelectorAll("#fx-grid .fx-card")].filter(c => !c.hidden && !c.hasAttribute("data-fx-off"));
}
/** The field's text, the cards and group titles it hides, the empty line, and the count for screen readers. */
function syncLookFind() {
  const input = $("#fx-find-input"), status = $("#fx-find-status"), empty = $("#fx-find-empty");
  const q = String(S.fxQuery || "").trim();
  if (input.value !== (S.fxQuery || "") && document.activeElement !== input) input.value = S.fxQuery || "";
  const cards = [...document.querySelectorAll("#fx-grid .fx-card")];
  let used = 0;
  for (const c of cards) {
    // ("Used last" only without a search, and the first few of it that these lights can show)
    const off = c.dataset.fxgroup === "used" ? !!q || (!c.hidden && ++used > FX_USED_SHOWN) : !!q && !lookMatches(c, q);
    if (c.hasAttribute("data-fx-off") !== off) c.toggleAttribute("data-fx-off", off);
  }
  for (const g of document.querySelectorAll("#fx-grid .fx-group")) {
    const off = !cards.some(c => c.dataset.fxgroup === g.dataset.fxgroup && !c.hidden && !c.hasAttribute("data-fx-off"));
    if (g.hasAttribute("data-fx-off") !== off) g.toggleAttribute("data-fx-off", off);
  }
  const n = looksShown().length;
  if (empty.hidden !== !(q && !n)) empty.hidden = !(q && !n);
  const text = q ? `${n} look${n === 1 ? "" : "s"}` : "";
  if (status.textContent !== text) status.textContent = text;
  syncFxJumps();
}
function setLookQuery(v) {
  S.fxQuery = v;
  syncLookFind();                           // (the field itself is not redrawn, so the focus and the caret stay)
}
function bindLookFind() {
  const input = $("#fx-find-input");
  input.addEventListener("input", () => setLookQuery(input.value));
  input.addEventListener("keydown", e => {
    if (e.isComposing) return;
    if (e.key === "Escape" && (input.value || S.fxQuery)) {
      e.preventDefault(); e.stopPropagation();
      input.value = ""; setLookQuery("");
    } else if (e.key === "ArrowDown") {
      const first = looksShown()[0];
      if (first) { e.preventDefault(); first.focus(); }
    } else if (e.key === "Enter") {
      const shown = looksShown();
      if (String(S.fxQuery || "").trim() && shown.length === 1) { e.preventDefault(); shown[0].click(); }
    }
  });
  $("#fx-find-clear").addEventListener("click", () => { input.value = ""; setLookQuery(""); input.focus(); });
  $("#tab-effects").addEventListener("scroll", markFxJump, { passive: true });
}
/* ===== end of find a look ===== */

function currentFxState() {
  const p = primary();
  return p ? p.state : { speed: 50, color: "#7c4dff", color2: "#00e5ff", effect: "rainbow", mode: "color" };
}

/* Your own colors for a look: "The look's own" (none saved) or "My colors" (2 to 5), for the looks that take them
   (the effect's "palette" use). They replace the first and second color while they are on. */
const FX_MINE_MIN = 2, FX_MINE_MAX = 5;
const fxMineList = st => (st.my_colors || []).filter(c => hexToRgb(c));
const fxTakesMine = fx => !!fx && fx.uses.includes("palette");
const FX_MINE_NOTE = {
  rainbow: "Your colors flow along the lights, each one blending into the next and the last into the first.",
  spectrum: "The whole light changes through your colors, one after another.",
  breathing: "Each breath is the next of your colors.",
  wave: "A wave swings from your first color to your last and back, through the ones between.",
  gradient: "A still blend through your colors, in the order you put them.",
  comet: "Each pass of the comet takes the next of your colors.",
  twinkle: "Every star twinkles in one of your colors, a new pick each time.",
  string_lights: "Your colors take the place of red, green, gold and blue: a bulb for each, in turn.",
  candy_cane: "One stripe for each of your colors, in order.",
  fireworks: "Each burst takes the next of your colors.",
  matrix: "Each stream of code takes the next of your colors.",
  starfield: "Each star is tinted by the next of your colors.",
  disco_ball: "Each spot of light takes the next of your colors.",
  plasma: "The fields blend through all your colors, from the first to the last.",
  key_heat: "Cold is your first color and hot your last, with the ones between in order.",
};
/** The colors a light in "My colors" shows on its card, or null when it isn't. */
function fxMineColors(st) {
  const fx = st.mode === "effect" && S.data && S.data.effects.find(e => e.id === st.effect);
  const list = fxMineList(st);
  return fxTakesMine(fx) && list.length >= FX_MINE_MIN ? list : null;
}

function renderFxMine(st, fx) {
  const row = $("#fx-mine"), taking = fxTakesMine(fx);
  row.hidden = !taking;
  if (!taking) return false;
  const list = fxMineList(st), mine = list.length >= FX_MINE_MIN;
  $("#fx-mine-own").setAttribute("aria-checked", String(!mine));
  $("#fx-mine-mine").setAttribute("aria-checked", String(mine));
  rovingRadios($("#fx-mine-own").parentElement);
  $("#fx-mine-box").hidden = !mine;
  if (!mine) { $("#fx-mine-tray").hidden = true; return false; }
  const tray = $("#fx-mine-tray");
  if (list.length >= FX_MINE_MAX) tray.hidden = true;
  const recent = ((S.data.settings.recent_colors) || []).filter(c => !list.includes(c));
  const sig = JSON.stringify([list, tray.hidden, recent]);
  const chips = $("#fx-mine-chips");
  const keep = holdFocus($("#fx-mine-box"));
  if (chips.dataset.sig !== sig) {
    chips.dataset.sig = sig;
    const made = list.map((c, i) => h("span", { style: "position:relative;display:inline-block" },
      h("span", { class: "chip", role: "img", "aria-label": `Color ${i + 1}: ${c}`, title: c, style: `background:${c};display:block` }),
      list.length > FX_MINE_MIN ? h("button", { class: "chip-x", type: "button", "aria-label": `Remove ${c}`, title: "Remove", text: "×",
        onclick: () => setFxMine(list.filter((_, j) => j !== i)) }) : null));
    const add = list.length < FX_MINE_MAX
      ? h("button", { class: "chip-add", type: "button", text: "Add a color", "aria-expanded": String(!tray.hidden),
          onclick: () => { tray.hidden = !tray.hidden; renderEffects(); } })
      : h("span", { class: "muted", text: `That's ${FX_MINE_MAX}, the most a look uses` });
    fill(chips, made, add);
    const box = $("#fx-mine-recent");
    fill(box, ...recent.map(c => h("button", {
      class: "swatch", type: "button", title: c, "aria-label": `Add ${c}`, style: `background:${c}`, onclick: () => addFxMine(c),
    })));
    box.hidden = !recent.length;
  }
  keep();
  return true;
}

/** A row of color chips is drawn anew when a color is added or removed, and the button you pressed goes with it:
 *  call this before, and the function it gives after, so the keyboard stays in the row (on the next chip's ×, the
 *  Add a color button, or failing both the choice of colors above) instead of dropping to the top of the page. */
function holdFocus(box) {
  const was = document.activeElement;
  if (!was || !box.contains(was)) return () => {};
  const at = was.classList.contains("chip-x") ? [...box.querySelectorAll(".chip-x")].indexOf(was) : -1;
  return () => {
    if (was.isConnected) return;
    const xs = [...box.querySelectorAll(".chip-x")];
    const next = (at >= 0 && xs[Math.min(at, xs.length - 1)]) || box.querySelector(".chip-add") || xs[0]
      || box.parentElement.querySelector('[role="radio"][aria-checked="true"]');
    if (next) next.focus({ preventScroll: true });
  };
}

/** Your colors go to the lights the panel is for: one light, a group or all of them. */
function setFxMine(list) { sendTargets({ my_colors: list }, "mine"); }

/** "Paste colors": text from a site or a design file (hex codes, rgb(), a coolors.co link) is read by the app
 *  (palette_text.py, nothing is opened or fetched), and the colors it finds show as you type. `use(colors, text)`
 *  gets them on Use and answers true, or the problem to show in the window. */
function openPasteColors({ title, hint, limit, least, use }) {
  const box = h("textarea", { class: "code-box", id: "paste-colors-input", spellcheck: "false", maxlength: "10000",
    placeholder: "#264653  #2a9d8f  #e9c46a\nor a link like coolors.co/264653-2a9d8f-e9c46a", "aria-label": "Colors to paste", "aria-describedby": "paste-colors-say" });
  const swatches = h("div", { class: "pic-swatches", id: "paste-colors-found" });
  const say = h("p", { class: "hint", id: "paste-colors-say", role: "status" });
  let colors = [], text = "", seq = 0, timer = null;
  const check = async () => {
    const typed = box.value, mine = ++seq;
    if (!typed.trim()) { colors = []; fill(swatches); say.textContent = ""; $("#modal-ok").disabled = true; return; }
    const r = await callRaw("read_palette_text", typed, limit, least);
    if (mine !== seq) return;                                       // (the box changed while the app was reading it)
    if (!r || r.ok === false) { colors = []; fill(swatches); say.textContent = (r && r.error) || "That didn't work"; $("#modal-ok").disabled = true; return; }
    const v = r.result;
    colors = v.problem ? [] : v.colors; text = typed;
    fill(swatches, v.colors.map(c => h("span", { class: "pic-swatch", style: `background:${c}`, title: c, role: "img", "aria-label": c })));
    say.textContent = v.problem || [v.colors.length === 1 ? "1 color found." : `${v.colors.length} colors found.`, v.note].filter(Boolean).join(" ");
    $("#modal-ok").disabled = !colors.length;
  };
  box.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(check, 120); });
  openModal({
    title,
    body: h("div", { class: "paste-colors" },
      h("p", { class: "hint", style: "margin-bottom:10px", text: hint }),
      box, swatches, say),
    ok: "Use",
    onOk: async () => {
      if (!colors.length) return "Paste some colors first.";
      return use(colors, text);
    },
  });
  $("#modal-ok").disabled = true;
  setTimeout(() => box.focus(), 30);
}

/** Paste colors for your colors of a look (the lights the panel is for). */
function pasteFxMine() {
  openPasteColors({
    title: "Paste colors",
    hint: `Paste hex codes, rgb() colors or a coolors.co link. Up to ${FX_MINE_MAX}, in this order.`,
    limit: FX_MINE_MAX, least: FX_MINE_MIN,
    use: colors => { setFxMine(colors); return true; },
  });
}

function addFxMine(c) {
  c = c.toLowerCase();
  const list = fxMineList(currentFxState());
  if (list.includes(c)) { toast("That color is in the look already"); return; }
  if (list.length >= FX_MINE_MAX) return;
  setFxMine([...list, c]);
}

/** "My colors" starts from the colors you see now (the pair, where the look has one) or your recent colors, so the look has something to use at once. */
function startFxMine() {
  const st = currentFxState(), fx = S.data.effects.find(e => e.id === st.effect);
  const now = fx && fx.uses.includes("color") ? [st.color, st.color2] : [];
  const seed = [...now, ...((S.data.settings.recent_colors) || []), "#ff8800", "#2d9cff"]
    .map(c => String(c).toLowerCase()).filter((c, i, a) => hexToRgb(c) && a.indexOf(c) === i).slice(0, FX_MINE_MIN);
  setFxMine(seed);
}

/* What the Effects tab says about a look: [one short line, the rest]. The rest sits under "How it works" (setNoteMore). One line per look:
   tests read them by their key. */
const FX_NOTES = {
  screen: ["Follows the main colors on your screen.", "Every light takes the part of the screen where it sits. Great for the monitor strip during games and films."],
  weather: ["Your room shows the weather outside.", "Warm light when it's sunny, soft shade drifting when it's partly cloudy, grey-blue when overcast, rain, snow or a thunderstorm when it comes, and pale white in fog. Dimmer and bluer at night, a touch bluer in the cold and warmer in the heat."],
  windows_accent: ["Your lights take Windows' accent color.", "The one of the Start menu and the taskbar. Change it in Windows (Settings, Personalization, Colors), or let Windows pick it from your wallpaper, and your lights glide over to the new one within a few seconds."],
  app_color: ["Your lights take the color of the program you're in.", "Discord's blurple while you chat, Spotify's green, VS Code's blue. Other programs show the main color of their own icon. When you switch programs the color glides over, and nothing flashes. Glowstage looks at which program is in front a few times a second while this runs, and keeps and sends nothing."],
  album_colors: ["Your lights take the colors of the cover that is playing.", "Whether it's Spotify, YouTube in a browser, Apple Music or anything else that shows up in Windows' media flyout. The colors drift slowly along the light, and when the song changes they glide over to the new cover's over about two seconds. With nothing playing the last cover's colors stay. Glowstage only reads what that flyout already shows, sends nothing anywhere, and keeps the cover in one file in its data folder that is overwritten for each song. It only looks while a light shows this look."],
  follow: ["This light shows what another light shows, live.", "Its color when that light shows a plain color, the colors of its look when it runs one, its brightness, and dark when it is off. Only the look is taken, not what the other light shows on top of it, like the lights for Caps Lock, the muted microphone or busy. A strip shows a bulb's color, a bulb shows the average of a strip, and strips of different lengths are stretched or squeezed to fit. This light's own brightness, the night limit and the battery limit still apply to it alone. If the other light goes offline this one keeps its last colors; if it is removed, this one shows a calm warm white until you pick another light."],
  gradient: ["A still blend from the first color to the second.", "It runs along each light, through the colors between them. With Flow on, one blend runs across your whole setup and every light takes the part where it stands."],
  key_heat: ["Your keyboard as a heat map of your typing.", "Every key you press warms its spot a little, the keys you use most glow warm, and the heat cools slowly, about a minute. It runs from deep blue through teal and yellow to orange-red; your other lights show the board left to right. Speed sets how fast it cools. Glowstage only keeps where your keys sit, in memory while this runs, and saves and sends nothing."],
  typing: ["Every key you press lights up and sends a ripple across your keyboard.", "Your other lights glow where the key sits, left to right. Speed sets how quickly it fades. Glowstage only looks at which key is down while this runs, keeps that for three seconds, and saves and sends nothing."],
  my_keyboard: ["Your keyboard shows the colors you paint on its keys.", "The keys you don't paint show the color you choose for them. Brightness, the night limit and the lights for Caps Lock, the volume and your timers work as always."],
  candle: ["A candle flame on every light, each one flickering on its own.", "A gust now and then makes it dip and recover. Speed sets how lively the flame is."],
  ocean: ["Slow waves of deep blue and teal roll along your lights.", "A little foam sits on the crests. With Flow on, the waves roll across your whole setup."],
  lava: ["Warm blobs of red, orange and magenta drift, merge and part.", "They move on a dark background and use their own colors. With Flow on, the blobs wander across your whole setup."],
  storm: ["Clouds drift over your lights and now and then lightning strikes.", "Never more than three flashes a second. Speed sets how often it strikes. With Flow on, a strike lights up one part of your setup most. Lights that update slowly hold the flash a little longer."],
  snow: ["Soft white flakes drift down through a winter-night blue.", "Now and then one catches the light. Flakes move towards the start of a strip, and a bulb brightens softly as one passes. Speed sets how fast it snows. With Flow on, the flakes drift across your whole setup."],
  string_lights: ["A string of red, green, gold and blue bulbs, each twinkling on its own.", "Each bulb dims and brightens slowly, with a dark gap between them, and takes the four colors in turn. Speed sets how lively the twinkle is. With Flow on, the string runs on across your whole setup."],
  candy_cane: ["Red and white stripes move slowly along your lights, like a candy cane.", "Pick two other colors for green and white, or anything you like. A bulb fades between the two. With Flow on, the stripes run across your whole setup."],
  fireworks: ["Rockets climb along your lights as a warm spark, then burst.", "A soft bloom of color spreads to the lights around it and fades, with a few embers that glow and go out. With My colors on, each burst takes the next of your colors. Never more than two bursts a second, and Soften flashes makes each one a soft swell. Lights that update slowly get one calm swell at a time. Speed sets how often rockets go up. With Flow on, the rockets cross your whole setup. To see it at midnight on New Year's Eve, switch on the countdown under Setup, Schedule."],
  fireflies: ["A summer night with soft glows that light up, drift and fade.", "A deep green-blue with a handful of soft yellow-green glows, each on its own rhythm. A bulb glows softly now and then. Speed sets how quick the rhythms are. With Flow on, the fireflies roam across your whole setup."],
  rain: ["Thin drops run down through a dark slate-blue, some ending in a splash.", "Each has a bright head and a fading tail. Drops run towards the start of a strip, like Snowfall, and a bulb brightens softly as one passes. Speed sets how hard it rains. With Flow on, the drops run across your whole setup."],
  matrix: ["Streams of code fall along your lights.", "A bright head with a green tail that fades and flickers behind it, at different speeds, a few at a time, over a near-black with a faint green. Streams run towards the start of a strip, like Rain. With My colors on, each stream takes the next of your colors. Lights that update slowly get a calm shimmer of greens instead. Speed sets how fast the streams run. With Flow on, the streams run across your whole setup."],
  starfield: ["A flight through space: stars rush out from the middle to both ends.", "Points of blue-white light come faster and brighter over a deep dark blue. With My colors on, each star is tinted by the next of your colors. A single bulb twinkles gently, and lights that update slowly fly slower with fewer stars. Speed sets how fast you fly. With Flow on, the stars start in the middle of your whole setup."],
  disco_ball: ["Small bright spots of light sweep across your lights like a mirror ball.", "They turn slowly over a dark room, white or the next of your colors with My colors on. A single bulb sees the spots go by as soft swells, and lights that update slowly get fewer, softer spots. Nothing flashes. Speed sets how fast the ball turns. With Flow on, the spots travel across your whole setup."],
  plasma: ["Smooth flowing fields of color, like an old plasma screensaver.", "Vivid but slow. It uses the two colors you pick, magenta, violet and cyan while they are still the usual violet and cyan. Speed sets how fast the fields move. With Flow on, one plasma covers your whole setup."],
  sunset: ["A slow gradient from deep orange through pink to violet-blue.", "It drifts very slowly, with a soft glow where the sun sits low. A bulb slowly breathes through the same colors. Speed sets how slowly it drifts. With Flow on, one sunset spans your whole setup."],
  pc_load: ["Your lights fill up as your PC gets busy.", "From the first color when it's idle to the second when it's working hard. The graphics card shows its own load. Glowstage asks Windows twice a second while this runs and keeps nothing."],
};
/** The short line and the rest for the look (a look with a note that tells what is happening now builds its own). */
function fxNote(fx, audio, mineOn) {
  const ear = `Listening to ${audio.device || "your PC's sound output"}`;
  if (!fx) return ["Pick an effect to start it.", ""];
  if (mineOn && FX_MINE_NOTE[fx.id]) return [FX_MINE_NOTE[fx.id], "Dark and grey picks are brightened for LEDs."];
  if (fx.id === "screen_sound") return [`Follows your screen · ${ear.toLowerCase()}.`, "Every shot or explosion in the game flashes the lights on the side it came from."];
  if (fx.id === "daylight") return sunNote(S.data.sun);
  if (fx.id === "music_show") return showNote(S.data.show, audio);
  if (FX_NOTES[fx.id]) return FX_NOTES[fx.id];
  if (fx.group === "music") return [`${ear}.`, "Speed sets how punchy it is. When the music stops, the lights glow softly."];
  return [fx.uses.includes("color") || fx.uses.includes("palette") ? "" : "This effect uses its own colors.", ""];
}
/** Puts `more` under "How it works" in `host` (an empty one hides); drawn again only when the words change, so an open fold stays open. */
function setNoteMore(host, key, more) {
  host.hidden = !more;
  const sig = key + "|" + more;
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  fill(host, more ? moreInfo(key, more) : null);
}

/** What the lights the panel is for show now: a look ({kind: "look", name, icon}), a plain color, different looks (a group
 *  whose lights differ) or nothing to say. The name is the one the panel's header and the tiles use (stripMeta). */
function nowShowing() {
  const devs = targetIds().map(byId).filter(Boolean);
  if (!devs.length) return { kind: "none" };
  const key = d => d.state.mode === "effect" ? `fx:${d.state.effect}:${d.state.effect === FOLLOW_ID ? d.state.follow || "" : ""}`
    : d.state.mode === "native" ? `native:${d.state.native}` : "color";
  if (new Set(devs.map(key)).size > 1) return { kind: "mixed" };
  const d = devs[0], st = d.state;
  if (st.mode === "effect") {
    const fx = S.data.effects.find(e => e.id === st.effect), other = st.effect === FOLLOW_ID && byId(st.follow);
    return { kind: "look", name: other ? `Same as ${other.name}` : fx ? fx.name : "Effect", icon: fx && fx.group === "music" ? "music" : "spark" };
  }
  if (st.mode === "native") {
    const list = S.native[d.id] && S.native[d.id].effects, fx = list && list.find(e => String(e.id) === String(st.native));
    return { kind: "look", name: fx ? fx.name : "Built-in effect", icon: "spark" };
  }
  return { kind: "color" };
}

/** The "Now" line at the top of the Effects tab (and below it, the one on the Color tab when a look would be replaced).
    `live` is a short line under the name for a look that tells what it is doing (the light show). */
function renderNow(now, live = "") {
  const line = $("#fx-now");
  line.hidden = now.kind === "none";
  const sig = `${now.kind}|${now.name || ""}|${now.icon || ""}|${live ? "live" : ""}`;
  if (line.dataset.sig !== sig) {
    line.dataset.sig = sig;
    fill(line, ...(now.kind === "look"
      ? [icon(now.icon), h("span", { class: "fx-now-text" },
          h("span", {}, "Now: ", h("span", { class: "fx-now-name", text: now.name })),
          live ? h("span", { class: "fx-now-live" }) : null)]
      : now.kind === "mixed" ? ["Now: different looks"]
      : now.kind === "color" ? ["Now: a color. Pick a look below."] : []));
  }
  if (live && now.kind === "look") setText(line.querySelector(".fx-now-live"), live);     // (only the words change while it runs)
}
/** Puts the full words of what a look is doing at the top of its "How it works" ("" takes them out). Only the words are
    written again, so an open fold stays open and keeps the focus. */
function setHeard(host, text) {
  const body = host.querySelector(".fold-body");
  if (!body) return;
  let line = body.querySelector(".fx-heard");
  if (!text) { if (line) line.remove(); return; }
  if (!line) { line = h("p", { class: "hint fx-heard" }); body.prepend(line); }
  setText(line, text);
}
function renderColorNow() {
  const now = nowShowing(), warn = $("#color-now"), words = now.kind === "look" ? `Now: ${now.name}. Picking a color replaces it.`
    : now.kind === "mixed" ? "Now: different looks. Picking a color replaces them." : "";
  setText(warn, words);
  warn.hidden = !words;
}

function renderEffects() {
  buildEffects();
  renderPulse();
  const now = nowShowing();
  const st = currentFxState();
  for (const card of document.querySelectorAll("#fx-grid .fx-card")) {
    card.setAttribute("aria-pressed", String(st.mode === "effect" && st.effect === card.dataset.fx));
  }
  const speed = $("#fx-speed"), sliders = [speed, $("#fx-bar-speed")];
  const held = sliders.find(s => document.activeElement === s);       // (a slider you are on is never moved under you)
  for (const s of sliders) { if (s !== held) s.value = held ? held.value : st.speed; rangeText(s); }
  $("#fx-speed-val").textContent = held ? held.value : st.speed;
  if (document.activeElement !== $("#fx-c1")) $("#fx-c1").value = hexToRgb(st.color) ? st.color : "#7c4dff";
  if (document.activeElement !== $("#fx-c2")) $("#fx-c2").value = hexToRgb(st.color2) ? st.color2 : "#00e5ff";
  const fx = st.mode === "effect" && S.data.effects.find(e => e.id === st.effect);
  const mineOn = renderFxMine(st, fx);
  const usesColor = (!fx || fx.uses.includes("color")) && !mineOn;      // (with My colors on, they take the place of the pair)
  $("#fx-colors").style.display = usesColor ? "" : "none";
  $("#fx-colors .field-label").textContent = fxTakesMine(fx) ? "Pair" : "Colors";
  speed.closest(".field-row").style.display = fx ? (fx.uses.includes("speed") ? "" : "none") : now.kind === "color" ? "none" : "";    // (a plain color has no speed)
  $("#fx-flow").hidden = !(fx && fx.flows);
  $("#fx-flow-on").checked = !!(S.data.settings || {}).flow;
  const audio = S.data.audio || {};
  const [say, more] = fxNote(fx, audio, mineOn);
  // (the light show: one short line under its name, the genres, mood, chords and colors under How it works)
  const isShow = !!fx && fx.id === "music_show";
  renderNow(now, isShow && now.kind === "look" ? showLive(S.data.show) : "");
  const quiet = isShow || (!fx && now.kind === "color");      // (a color: the Now line already says to pick a look)
  $("#fx-note").textContent = quiet ? "" : say;
  $("#fx-note").hidden = quiet || !say;
  setNoteMore($("#fx-note-more"), "fx:" + (fx ? fx.id : "none") + (mineOn ? ":mine" : ""), more);
  setHeard($("#fx-note-more"), isShow ? say : "");
  renderScreenPick(fx);
  renderWeatherPick(fx);
  renderAppColorPick(fx);
  renderAlbumPick(fx);
  renderFollowCard();
  renderFollowPick(fx);
  renderPaintCard();
  syncLookFind();                          // (after the cards that hide for the target: those stay hidden whatever is typed)
  renderPaintRow();
  S.fxBar = fxBarFor(now, st);             // (last: it looks at which settings show)
  markFxJump();
}

/* ---- Same as another light (glowstage/follow.py) ----
   The look takes one light for its option: the light's id is in the state of the light that follows (follow). It is for one light at
   a time: its card shows only while the panel is for a single light that has another light to follow. The app refuses a light that
   would follow itself, straight or through others, and says so; the list here shows those lights grayed out so you see why. */

const FOLLOW_ID = "follow";
const followOf = d => (d && d.state.mode === "effect" && d.state.effect === FOLLOW_ID ? d.state.follow || "" : "");
/** Would `light` following `target` come back round to `light`? (The target is the light, or follows it, straight or through other lights.) */
function followCloses(light, target) {
  for (let cur = target, seen = new Set(); cur && !seen.has(cur); cur = followOf(byId(cur))) {
    if (cur === light) return true;
    seen.add(cur);
  }
  return false;
}
/** The lights a light can follow: the other lights in the list (the one it follows now too, when that one is hidden). */
function followCandidates(me) {
  const keep = (byId(me) || { state: {} }).state.follow;
  return (S.data ? S.data.devices : []).filter(d => d.id !== me && (!d.hidden || d.id === keep));
}
/** Pick the look: the light it followed before when that is still fine, else the first light that doesn't follow this one. */
function startFollow() {
  const ids = targetIds();
  if (ids.length !== 1) return;
  const me = ids[0], list = followCandidates(me), before = (byId(me).state.follow || "");
  const pick = list.find(d => d.id === before && !followCloses(me, d.id)) || list.find(d => !followCloses(me, d.id));
  if (!pick) { toast("There's no other light for this light to follow", true); return; }
  sendTargets({ mode: "effect", on: true, effect: FOLLOW_ID, follow: pick.id }, "fx");
}

/** The card shows only for one light that has another light to follow. */
function renderFollowCard() {
  const ids = targetIds();
  for (const card of document.querySelectorAll(`#fx-grid [data-fx="${FOLLOW_ID}"]`))     // (its "Used last" card too)
    card.hidden = !(ids.length === 1 && followCandidates(ids[0]).length);
}

/** The light to follow, for the one light that runs the look. A light that was removed is still named, as "(light removed)". */
function renderFollowPick(fx) {
  const box = $("#fx-follow"), ids = targetIds(), wanted = !!fx && fx.id === FOLLOW_ID && ids.length === 1;
  box.hidden = !wanted;
  if (!wanted) return;
  const me = ids[0], now = byId(me).state.follow || "", pick = $("#fx-follow-pick");
  const options = followCandidates(me).map(d => {
    const circle = followCloses(me, d.id);
    return { id: d.id, text: d.name + (circle ? " (already follows this light)" : !d.online ? " (offline)" : ""), disabled: circle };
  });
  if (now && !options.some(o => o.id === now)) options.push({ id: now, text: "(light removed)", disabled: false });
  const sig = JSON.stringify([now, options]);
  if (pick.dataset.sig === sig || document.activeElement === pick) return;
  pick.dataset.sig = sig;
  fill(pick, ...(now ? [] : [h("option", { value: "", text: "Choose a light", disabled: true, selected: true })]),
    ...options.map(o => h("option", { value: o.id, text: o.text, disabled: o.disabled, selected: o.id === now })));
  if (now) pick.value = now;
}

/** The cover's colors as dots. Redrawn only when the colors change (not on every refresh), so a screen reader isn't told again each time. */
function albumDots(host, colors) {
  const sig = colors.join("|");
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  fill(host, colors.map(c => h("span", { class: "fx-dot", role: "img", "aria-label": `A color of the cover: ${c}`, style: `background:${c}` })));
}

/* Album colors: what plays now (the song and artist Windows shows) and the cover's colors. */
function renderAlbumPick(fx) {
  const box = $("#fx-album"), wanted = !!fx && fx.id === "album_colors";
  box.hidden = !wanted;
  if (!wanted) return;
  const a = (S.data && S.data.album) || {}, colors = (a.colors || []).filter(c => hexToRgb(c));
  setText($("#fx-album-now"), a.playing && a.text ? `Now: ${a.text}` : "Nothing playing right now");
  albumDots($("#fx-album-dots"), colors);
}

/* The app you're in: the program in front and its color, and what other programs get. */
function renderAppColorPick(fx) {
  const box = $("#fx-appcolor"), wanted = !!fx && fx.id === "app_color";
  box.hidden = !wanted;
  if (!wanted) return;
  const a = (S.data && S.data.appColor) || {}, other = $("#fx-appcolor-other"), pick = $("#fx-appcolor-pick");
  setText($("#fx-appcolor-name"), a.name || "nothing yet");
  $("#fx-appcolor-dot").style.background = a.color || "transparent";
  $("#fx-appcolor-dot").setAttribute("aria-label", a.color ? `Its color: ${a.color}` : "No color yet");     // (the dot alone is only seen)
  if (document.activeElement !== other) other.value = a.other || "icon";
  pick.hidden = a.other !== "color";
  if (document.activeElement !== pick && a.pick) pick.value = a.pick;
}

/* ---- My keyboard: paint the keys of a per-key keyboard (glowstage/paintkeys.py) ----
   The look "My keyboard" is offered for lights the app knows the keys of (their snapshot says keys: true). The painted colors
   are the light's own state: paint ({"pixel": "#rrggbb"}) and paint_base (the color of the keys nobody painted). */

const PAINT_ID = "my_keyboard";
const PAINT_SHORT = { "Print Screen": "PrtSc", "Scroll Lock": "ScrLk", Backspace: "Bksp", Insert: "Ins", Delete: "Del", "Page Up": "PgUp",
  "Page Down": "PgDn", "Caps Lock": "Caps", "Left Shift": "Shift", "Right Shift": "Shift", "Left Ctrl": "Ctrl", "Right Ctrl": "Ctrl",
  "Left Win": "Win", "Right Win": "Win", "Left Alt": "Alt", "Right Alt": "Alt", Up: "↑", Down: "↓", Left: "←", Right: "→" };
const paintShort = label => /^Extra light/.test(label) ? "•" : PAINT_SHORT[label] || label;
/** The lights the panel is for that have keys. */
const paintKeyboards = () => targetIds().map(byId).filter(d => d && d.keys);
/** ... and run "My keyboard" now (they are the ones to paint). */
const paintRunners = () => paintKeyboards().filter(d => d.state.mode === "effect" && d.state.effect === PAINT_ID);
/** Black or white writing for a key of this color. */
const paintInk = hex => { const c = hexToRgb(hex) || [0, 0, 0]; return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] > 140 ? "#111" : "#fff"; };

/** The card of the look shows only while a light that has keys is among the lights the panel is for. */
function renderPaintCard() {
  const off = !paintKeyboards().length;
  for (const card of document.querySelectorAll(`#fx-grid [data-fx="${PAINT_ID}"]`)) card.hidden = off;
}

/** The button that opens the keys, for each keyboard that runs the look. */
function renderPaintRow() {
  const list = paintRunners(), box = $("#fx-paint"), holder = $("#fx-paint-list");
  box.hidden = !list.length;
  if (!list.length) return;
  const sig = JSON.stringify(list.map(d => [d.id, d.name]));
  if (holder.dataset.sig === sig) return;
  holder.dataset.sig = sig;
  fill(holder, list.map(d => h("button", { class: "btn", type: "button", text: list.length > 1 ? `Paint ${d.name}…` : "Paint the keys…",
    onclick: () => openPaintKeys(d.id) })));
}

/** The key to move to from `cur` with an arrow key (the next in that row, or the nearest in the row above or below); null at the edge. */
function paintNeighbour(keys, cur, dx, dy) {
  const mid = k => [k.x + k.w / 2, k.y + k.h / 2], [cx, cy] = mid(cur);
  let best = null, bestScore = Infinity;
  for (const k of keys) {
    if (k === cur) continue;
    const [x, y] = mid(k), ox = (x - cx) * dx, oy = (y - cy) * dy;
    if (dx ? !(ox > 0.2 && Math.abs(y - cy) < 0.6) : !(oy > 0.3)) continue;
    const score = dx ? ox : oy * 4 + Math.abs(x - cx);
    if (score < bestScore) { best = k; bestScore = score; }
  }
  return best;
}

// (`begin` runs once, right before the first change is sent: Setup → Keyboard switches the look then, so only looking changes nothing)
async function openPaintKeys(id, begin = null) {
  const dev = byId(id);
  if (!dev) return;
  const r = await callRaw("paint_keys", id);
  if (!r || r.ok === false) { toast((r && r.error) || "Couldn't read the keys of that keyboard", true); return; }
  const map = r.result;
  const own = { ...(dev.state.paint || {}) };          // the painted keys: pixel number -> #rrggbb
  const view = { color: S.paintColor || ((S.data.settings || {}).recent_colors || [])[0] || "#ff3b5c", tool: "paint", down: false, last: null,
    base: hexToRgb(dev.state.paint_base) ? dev.state.paint_base : "#505050", focus: map.keys.length ? map.keys[0].pixel : null };
  const els = new Map(), byPixel = new Map(map.keys.map(k => [k.pixel, k]));
  const status = h("p", { class: "hint paint-status", role: "status" });
  const say = text => { status.textContent = text; };
  const colorOf = pixel => own[pixel] || view.base;
  const change = (patch, key) => { const first = begin; begin = null; if (first) first(); send([id], patch, key + id, true); };
  const commit = () => change({ paint: { ...own } }, "paint:");       // (while you paint: a few times a second, the keyboard follows)
  const draw = pixel => {
    const el = els.get(pixel);
    if (!el) return;
    const c = colorOf(pixel);
    el.style.background = c;
    el.style.color = paintInk(c);
    el.title = `${byPixel.get(pixel).label}: ${own[pixel] ? c : "not painted, " + c}`;
  };
  const drawAll = () => { for (const k of map.keys) draw(k.pixel); };

  const colorInput = h("input", { type: "color", value: view.color, "aria-label": "Color to paint with" });
  colorInput.addEventListener("input", () => { view.color = colorInput.value; S.paintColor = view.color; });
  colorInput.addEventListener("change", () => { rememberColor(colorInput.value); drawRecent(); });
  const tools = [["paint", "Paint"], ["erase", "Erase"], ["pick", "Pick from a key"]];
  const toolButtons = new Map(tools.map(([key, name]) => [key, h("button", { type: "button", role: "radio", "aria-checked": String(key === view.tool), text: name,
    onclick: () => setTool(key) })]));
  const toolBox = h("div", { class: "seg paint-tools", role: "radiogroup", "aria-label": "What a click on a key does" }, [...toolButtons.values()]);
  function setTool(key) {
    view.tool = key;
    for (const [k, b] of toolButtons) b.setAttribute("aria-checked", String(k === key));
    rovingRadios(toolBox);
  }
  rovingRadios(toolBox);

  const touch = pixel => {                             // one key, with the tool in hand; whether anything changed
    if (view.tool === "pick") {
      view.color = colorOf(pixel); colorInput.value = view.color; S.paintColor = view.color; setTool("paint");
      say(`Picked ${view.color} from ${byPixel.get(pixel).label}`);
      return false;
    }
    if (view.tool === "erase") { if (!(pixel in own)) return false; delete own[pixel]; }
    else { if (own[pixel] === view.color) return false; own[pixel] = view.color; }
    draw(pixel);
    return true;
  };
  const touchMany = (pixels, what) => {
    if (view.tool === "pick") { say("Choose Paint or Erase first"); return; }
    let changed = false;
    for (const p of pixels) changed = touch(p) || changed;
    if (changed) { commit(); say(`${view.tool === "erase" ? "Cleared" : "Painted"} ${what}`); }
  };

  const recent = h("div", { class: "paint-recent" });
  function drawRecent() {
    fill(recent, ...((S.data.settings || {}).recent_colors || []).map(c => h("button", {
      class: "swatch", type: "button", title: c, "aria-label": `Paint with ${c}`, style: `background:${c}`,
      onclick: () => { view.color = c; colorInput.value = c; S.paintColor = c; setTool("paint"); say(`Painting with ${c}`); } })));
    recent.hidden = !recent.children.length;
  }
  drawRecent();
  const pipette = "EyeDropper" in window ? h("button", { class: "btn btn-sm", type: "button", text: "Pick from screen", onclick: async () => {
    let picked;
    try { picked = (await new EyeDropper().open()).sRGBHex; } catch { return; }
    const rgb = hexToRgb(picked) || (String(picked).match(/\d+/g) || []).slice(0, 3).map(Number);
    if (rgb.length !== 3) return;
    view.color = rgbToHex(rgb); colorInput.value = view.color; S.paintColor = view.color; rememberColor(view.color); drawRecent(); setTool("paint");
  } }) : null;

  const everyKey = map.keys.map(k => k.pixel);
  const groupRow = h("div", { class: "paint-groups", role: "group", "aria-label": "Groups of keys" },
    map.groups.map(g => h("button", { class: "btn btn-sm", type: "button", text: g.name, "aria-label": `${g.name}: paint these keys`,
      onclick: () => touchMany(g.pixels, g.name.toLowerCase()) })),
    h("button", { class: "btn btn-sm", type: "button", text: "Fill all", "aria-label": "Fill all keys with the chosen color",
      onclick: () => touchMany(everyKey, "all keys") }),
    h("button", { class: "btn btn-sm btn-quiet", type: "button", text: "Clear all", "aria-label": "Clear all painted keys",
      onclick: () => { if (!Object.keys(own).length) return; for (const k of Object.keys(own)) delete own[k]; drawAll(); commit(); say("Every key is back to the base color"); } }));

  const board = h("div", { class: "paint-board", role: "group", "aria-label": "Keyboard, a button for each key. Arrow keys move, Space paints",
    style: `aspect-ratio: ${map.width} / ${map.height}` });
  for (const k of map.keys) {
    const el = h("button", { class: "paint-key", type: "button", "data-pixel": String(k.pixel), "aria-label": k.label,
      tabindex: k.pixel === view.focus ? "0" : "-1",
      style: `left:${k.x / map.width * 100}%;top:${k.y / map.height * 100}%;width:${k.w / map.width * 100}%;height:${k.h / map.height * 100}%` },
      h("span", { class: "paint-key-text", "aria-hidden": "true", text: paintShort(k.label) }));
    els.set(k.pixel, el);
    board.append(el);
  }
  drawAll();
  const focusKey = pixel => {                          // one tab stop for the whole board: the key that has the focus
    const was = els.get(view.focus), el = els.get(pixel);
    if (was) was.tabIndex = -1;
    view.focus = pixel;
    el.tabIndex = 0;
    el.focus();
  };
  const keyAt = (x, y) => {                          // (the pointer's own position, as elementFromPoint wants it, whatever the "Text and control size")
    const el = document.elementFromPoint(x, y), key = el && el.closest && el.closest(".paint-key");
    return key && board.contains(key) ? Number(key.dataset.pixel) : null;
  };
  const stroke = e => {                                // (a fast drag skips between two moves: the keys on the way are painted too)
    const from = view.at, to = [e.clientX, e.clientY];
    view.at = to;
    const steps = from ? Math.max(1, Math.ceil(Math.hypot(to[0] - from[0], to[1] - from[1]) / 6)) : 1;
    let changed = false;
    for (let i = 1; i <= steps; i++) {
      const pixel = from ? keyAt(from[0] + (to[0] - from[0]) * i / steps, from[1] + (to[1] - from[1]) * i / steps) : keyAt(to[0], to[1]);
      if (pixel == null || pixel === view.last) continue;
      view.last = pixel;
      changed = touch(pixel) || changed;
    }
    if (changed) commit();
  };
  board.addEventListener("pointerdown", e => {
    if (e.button !== 0) return;
    const pixel = keyAt(e.clientX, e.clientY);
    if (pixel == null) return;
    e.preventDefault();                                // (no text selection, no drag of a button)
    view.down = true; view.last = null; view.at = null;
    focusKey(pixel);
    stroke(e);
  });
  board.addEventListener("pointermove", e => { if (view.down) stroke(e); });
  const end = () => { view.down = false; view.last = null; view.at = null; };
  window.addEventListener("pointerup", end);
  window.addEventListener("pointercancel", end);
  board.addEventListener("click", e => {               // (Space or Enter on a key; a mouse click was painted on pointerdown)
    const key = e.target.closest(".paint-key");
    if (!key || e.detail !== 0) return;
    const pixel = Number(key.dataset.pixel);
    if (touch(pixel)) { commit(); say(`${view.tool === "erase" ? "Cleared" : "Painted"} ${byPixel.get(pixel).label}`); }
  });
  board.addEventListener("keydown", e => {
    const move = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[e.key];
    const key = e.target.closest(".paint-key");
    if (!move || !key || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const next = paintNeighbour(map.keys, byPixel.get(Number(key.dataset.pixel)), move[0], move[1]);
    if (next) focusKey(next.pixel);
  });

  const baseInput = h("input", { type: "color", value: view.base, "aria-label": "Color of the keys you don't paint" });
  baseInput.addEventListener("input", () => { view.base = baseInput.value; drawAll(); change({ paint_base: view.base }, "paintbase:"); });

  openModal({
    title: "Paint your keyboard", wide: true, ok: "Done", cancel: false,
    body: h("div", { class: "paint" },
      h("p", { class: "hint", text: "Pick a color, then click or drag over the keys. The keyboard follows as you paint." }),
      h("div", { class: "paint-bar" },
        h("label", { class: "color-well" }, colorInput, h("span", { text: "Color" })), pipette, toolBox),
      recent, groupRow, board,
      h("div", { class: "paint-bar" }, h("label", { class: "color-well" }, baseInput, h("span", { text: "Keys you don't paint" }))),
      status),
    onClose: () => { window.removeEventListener("pointerup", end); window.removeEventListener("pointercancel", end); S.quietUntil = 0; refresh(true); },
  });
  setTimeout(() => { const el = els.get(view.focus); if (el) el.focus(); }, 40);
}

/* Weather outside: what it asks and where, the weather now, and a town to look up. The matches live only
   here until one is picked (saved with set_weather_place); typing is never sent anywhere until Search. */
function renderWeatherPick(fx) {
  const box = $("#fx-weather"), wanted = !!fx && fx.id === "weather";
  box.hidden = !wanted;
  if (!wanted) return;
  const w = (S.data && S.data.weather) || {};
  setText($("#fx-weather-now"), `${w.place || "Your country"}: ` + (w.text ? `${w.text}.` : "no weather yet."));
  setNoteMore($("#fx-weather-more"), "fx-weather", "Asks Open-Meteo for the weather every 15 minutes while this look is on. Nothing else is sent.");
}

function weatherNote(text, bad) {
  const note = $("#fx-weather-note");
  note.textContent = text;
  note.hidden = !text;
  note.classList.toggle("bad", !!bad);
}

async function weatherSearch(e) {
  e.preventDefault();
  const q = $("#fx-weather-town").value.trim(), box = $("#fx-weather-matches");
  fill(box);
  if (q.length < 2) { weatherNote("Type the name of a town", true); return; }
  weatherNote("Searching…");
  const r = await callRaw("weather_search", q);
  if (!r || r.ok === false) { weatherNote((r && r.error) || "Couldn't search", true); return; }
  const found = r.result || [];
  weatherNote(found.length ? "Pick your town" : "No town found with that name", !found.length);
  fill(box, ...found.map(m => h("button", { class: "btn", type: "button", text: m.label, onclick: () => weatherPick(m) })));
}

async function weatherPick(m) {
  const r = await callRaw("set_weather_place", { name: m.name, lat: m.lat, lon: m.lon });
  if (!r || r.ok === false) { weatherNote((r && r.error) || "Couldn't save that town", true); return; }
  fill($("#fx-weather-matches"));
  $("#fx-weather-town").value = "";
  weatherNote(`Now using ${m.label}`);
  refresh(true);
}

/* Screen sync and Screen + sound: which display to follow. Only worth showing with two or more displays;
   the list is asked for now and then (displays get plugged in and out), not on every render. */
function renderScreenPick(fx) {
  const box = $("#fx-screen"), note = $("#fx-screen-note"), pick = $("#fx-screen-pick");
  const wanted = !!fx && (fx.id === "screen" || fx.id === "screen_sound");
  if (wanted && Date.now() - (S.displaysAt || 0) > 5000) loadDisplays();
  const d = wanted && S.displays && S.displays.count > 1 ? S.displays : null;
  box.hidden = !wanted;
  $("#fx-screen-row").hidden = !d;
  if (wanted) $("#fx-screen-bars").checked = ((S.data && S.data.settings) || {}).screen_bars !== false;
  note.hidden = true;
  if (!d) return;
  const sig = JSON.stringify([d.options, d.current]);
  if (pick.dataset.sig !== sig && document.activeElement !== pick) {
    pick.dataset.sig = sig;
    fill(pick, ...d.options.map(o => h("option", { value: o.id, text: o.name, selected: o.id === d.current })));
    pick.value = d.current;
  }
  const where = d.using ? d.using.name.split(" · ")[0] : "";     // "Right display · 2560 × 1440" -> "the right display"
  const text = d.note || (d.current === "auto" && where ? `Following the ${where.charAt(0).toLowerCase() + where.slice(1)} now` : "");
  setText(note, text);
  note.hidden = !text;
}

async function loadDisplays() {
  if (S.displaysBusy) return;
  S.displaysBusy = true;
  S.displaysAt = Date.now();   // (also after a failed try: don't ask again every second)
  try {
    const r = await callRaw("list_displays");
    if (r && r.ok !== false) { S.displays = r.result; if (S.data) renderScreenPick(currentFxEffect()); }
  } finally {
    S.displaysBusy = false;
  }
}

function currentFxEffect() {
  const st = currentFxState();
  return st.mode === "effect" && S.data.effects.find(e => e.id === st.effect);
}

/** [what the sun does now, how the look goes] */
function sunNote(sun) {
  const how = "Cool and bright by day, golden as the sun sets, warm in the evening and a low amber glow at night.";
  if (!sun) return ["Follows the sun through the day.", how];
  const times = sun.sunrise && sun.sunset ? `: sunrise ${sun.sunrise}, sunset ${sun.sunset}` : "";
  return [`Follows the sun in ${sun.place}${times}. Now: ${sun.phase}, ${sun.kelvin} K.`, how];
}

const SHOW_SECTIONS = { groove: "groove", break: "break", build: "build-up", gap: "about to drop", drop: "drop",
  calm: "calm part", silent: "waiting for music" };

/** The light show on one short line: the style, the part of the song, the tempo. The rest is under How it works. */
function showLive(show) {
  if (!show || show.section === "silent") return "Waiting for music";
  const part = SHOW_SECTIONS[show.section] || show.section || "";
  const text = [show.style, part, show.bpm ? `${Math.round(show.bpm)} BPM` : ""].filter(Boolean).join(" · ");
  return text ? text[0].toUpperCase() + text.slice(1) : "Listening to your music";
}

/** [what the show hears now, how it works] (the light show look's words in the Effects tab) */
function showNote(show, audio) {
  const ear = `Listening to ${audio.device || "your PC's sound output"}.`;
  const more = "A festival-style show across all your lights, styled by the genre the AI hears. Speed sets how wild it gets.";
  if (!show) return [ear, more];
  const genre = show.ai
    ? `AI hears ${show.style}${show.genres.length ? ` (${show.genres.slice(0, 2).join(", ")})` : ""}${show.mood ? `, ${show.mood.toLowerCase()}` : ""}`
    : show.aiError ? `${show.aiError}; style from the tempo: ${show.style}` : `Style: ${show.style} (the AI is still listening)`;
  const tempo = show.bpm ? ` · ${show.bpm} BPM${show.half ? " (half time)" : ""}` : "";
  const chord = show.chord ? ` · colors follow the chords (${show.chord})` : "";
  const mine = show.mine ? (showSource() === "album" ? " · in the colors of the album cover" : " · in your colors") : "";
  return [`${genre} · ${SHOW_SECTIONS[show.section] || show.section}${tempo}${chord}${mine}.`, more];
}

/* ---- light show page ---- */

const inShow = d => !(S.data.showExcluded || []).includes(d.id);
const showLights = () => visible().filter(d => d.online && inShow(d));
const runningShow = () => visible().filter(d => d.state.on && d.state.mode === "effect" && d.state.effect === "music_show");

/** Why Start the show can't do anything right now ("" when it can): none answering, or every light sits it out (no lights at all is noLights()). */
function showStartProblem() {
  const lights = showLights();
  if (!visible().length || lights.some(d => !isLocked(d.id))) return "";
  if (lights.length) return "Every light that would join is left alone. Use the padlock on Home to let Glowstage change one.";
  return visible().some(d => d.online) ? "Every light sits this show out. Press Choose next to Lights in the show to bring some back."
    : "No light is answering right now, so the show has nothing to run on.";
}
/** The Start the show button: stops the show when it runs, otherwise starts it on the lights that join (or says why it can't). */
function toggleShow() {
  const running = runningShow();
  if (running.length) return send(running.map(d => d.id), { mode: "color" }, "fx:show");
  if (!visible().length) return noLights();
  const problem = showStartProblem();
  if (problem) return toast(problem);      // (an empty list would mean every light to the app, also the ones that sit the show out)
  send(showLights().map(d => d.id), { mode: "effect", on: true, effect: "music_show" }, "fx:show");
}
/** Every visible light under one word for the Light show page. Each is in one list only, so the row's parts add up to the
 *  total in the line under the title. With no show running, the ones that would join are in `join`; with one, `moving` runs it
 *  and `own` (a color or look of its own) and `off` (switched off) are the ones "Add them" brings in. */
function showParts() {
  const running = new Set(runningShow().map(d => d.id));
  const p = { moving: [], own: [], off: [], out: [], left: [], gone: [], join: [] };
  for (const d of visible()) {
    p[!d.online ? "gone" : running.has(d.id) ? "moving" : isLocked(d.id) ? "left" : !inShow(d) ? "out"
      : !running.size ? "join" : d.state.on ? "own" : "off"].push(d);
  }
  return p;
}
/** What the "Lights in the show" row says: how many join ("6 of 8 · 2 sit it out"), or what each is doing while it runs. */
function showLightsValue() {
  const total = visible().length;
  if (!total) return "No lights yet";
  const p = showParts(), n = p.moving.length;
  const first = !runningShow().length ? `${p.join.length} of ${total}`
    : n === total ? (total === 1 ? "Your light is moving" : `All ${total} moving`) : n ? `${n} moving` : "None moving";
  const said = (list, one, many) => !list.length ? "" : list.length === 1 ? `${list[0].name} ${one}` : `${list.length} ${many}`;
  const what = p.own.every(d => d.state.mode === "color") ? "color" : "look";
  return [first, said(p.own, `has its own ${what}`, `have their own ${what}`), said(p.off, "is off", "are off"),
    said(p.out, "sits it out", "sit it out"), said(p.left, "is left alone", "left alone"),
    quietWords(p.gone)].filter(Boolean).join(" · ");
}
/** The lights "Add them" starts the show on: in the show and answering, but showing something else while it runs. */
function showAddList() {
  if (!runningShow().length) return [];
  const p = showParts(), wanted = new Set([...p.own, ...p.off]);
  return visible().filter(d => wanted.has(d));
}
/** Start the show on those lights only, as Start the show does, with an Undo. */
async function addToShow() {
  const lights = showAddList();
  if (!lights.length) return;
  const done = await applyNow(lights.map(d => d.id), { mode: "effect", on: true, effect: "music_show" });
  if (done) undoable(lights.length === 1 ? `${lights[0].name} joined the show` : `${lights.length} lights joined the show`);
}
/** The line under "Light show": what the show uses (or runs on). out: lights that sit it out, left: ones you leave alone,
 *  others: with a show that nothing answering runs, how many other lights do answer. */
function showCount(running, all, out, total, answering = running, left = 0, others = 0) {
  if (running && !answering) return others ? "Set to run, but the lights running it aren't answering" : "Set to run, but no light is answering right now";
  if (running) return `Running on ${answering} of ${nLights(Math.max(all, answering))}`;
  if (!total) return "No lights yet";
  if (!all) return out === total ? "Every light sits the show out" : left === total ? "Every light is left alone"
    : out || left ? "No light can join the show right now" : "No light is answering right now";
  if (all === total) return all === 1 ? "Uses your light" : `Uses all ${all} lights`;
  if (total - all === out) return `Uses ${nLights(all)}, ${out} sit${out === 1 ? "s" : ""} it out`;
  return `Uses ${all} of ${nLights(total)}`;
}

/* Which lights join the show: the rest keep their own look while it runs. */
function openShowLights() {
  if (!visible().length) return noLights();
  const lights = visible().filter(d => d.online || inShow(d));
  const pick = lightPicker(lights, { ticked: inShow, none: "No lights ticked" });
  openModal({
    title: "Lights in the show",
    body: [h("p", { class: "hint", text: "Lights you untick keep their own look during the show." }), pick.quick, pick.count, pick.list],
    ok: "Save",
    onOk: async () => {
      const ticked = new Set(pick.ids());
      const excluded = lights.filter(d => !ticked.has(d.id)).map(d => d.id);
      const r = await callRaw("set_show_excluded", excluded);
      if (!r || r.ok === false) return (r && r.error) || "Couldn't save";
      // A light taken out while the show runs goes back to its color right away.
      const leaving = runningShow().filter(d => excluded.includes(d.id)).map(d => d.id);
      if (leaving.length) send(leaving, { mode: "color" }, "fx:show-out");
      refresh(true);
      return true;
    },
  });
  pick.sync();
}

/** Quiet hours from the Light show page: the two times, saved and switched on; the rest of the setting stays as it is
 *  (Setup → Schedule has it all). The app checks the times and says what is wrong. */
function openShowQuiet() {
  const q = S.data.quietHours || { from: "23:00", to: "07:00", baby: true, scripts: false, same_as_night: false, nightOn: false };
  const same = !!(q.same_as_night && q.nightOn), hours = same ? q.nightHours : [q.from, q.to];
  const time = (label, value) => h("input", { type: "time", class: "text-input night-time", value, disabled: same, "aria-label": label });
  const from = time("Quiet from", hours[0]), to = time("Quiet until", hours[1]);
  openModal({
    title: "Quiet hours",
    body: [h("p", { class: "hint", text: "In these hours the show plays calmer, and nothing else flashes your lights by itself." }),
      h("div", { class: "night-row" }, h("span", { text: "From" }), from, h("span", { text: "until" }), to),
      same ? h("p", { class: "hint", text: "These are the night limit's hours." }) : null],
    ok: "Save",
    onOk: async () => {
      const r = await callRaw("set_quiet_hours", true, same ? q.from : from.value, same ? q.to : to.value, q.baby, q.scripts, q.same_as_night);
      if (!r || r.ok === false) return (r && r.error) || "Couldn't save the quiet hours";
      S.settingsSig = "";
      await refresh(true);
      setTimeout(() => $("#show-calm").focus(), 0);      // ("Set them" is gone now: the focus goes to the switch it was for)
      return true;
    },
  });
}

function renderShow() {
  const running = runningShow(), parts = showParts(), total = visible().length;
  const btn = $("#show-start");
  btn.textContent = running.length ? "Stop the show" : "Start the show";
  btn.classList.toggle("btn-primary", !running.length);
  btn.classList.toggle("is-running", !!running.length);
  const audio = S.data.audio || {};
  $("#show-sub").textContent = (running.length && S.data.auto === "music"
      ? `Started by itself for the music · back to your lights after 30 s of quiet`
      : running.length ? showCount(running.length, total, 0, total, parts.moving.length, 0, total - parts.gone.length)
      : showCount(0, parts.join.length, parts.out.length, total, 0, parts.left.length))
    + (!visible().length ? "" : audio.app ? (audio.app.state === "not_running" ? ` · ${audio.app.name} isn't running`
                    : audio.app.state === "fallback" ? ` · listening to ${audio.device || "your PC's sound output"} (${audio.app.name} can't be heard alone)`
                    : ` · listening to ${audio.app.name} only`)
      : audio.source ? (audio.missing ? " · The microphone isn't there" : ` · listening to ${audio.device || "your microphone"}`)
                    : ` · listening to ${audio.device || "your PC's sound output"}`);
  const p = running[0] || showLights()[0];
  if (S.dragging !== "__intensity") {
    const v = p ? p.state.speed : 70;
    setSlider($("#show-intensity"), v, null, false);
    $("#show-int-val").textContent = `${v}%`;
  }
  const soft = !!S.data.settings.soft_flashes;      // (Soften flashes leaves the strobes out: say so here)
  $("#show-strobe").checked = S.data.settings.show_strobe !== false && !soft;
  $("#show-strobe").disabled = soft;
  const calm = S.data.showCalm || { on: true, quietOn: false, active: false, until: "" };      // (Calmer at night: it follows quiet hours, showcalm.py)
  $("#show-strobe-where").hidden = !soft;
  $("#show-strobe-sub").textContent = soft ? "Off: flashes are softened"
    : calm.active && $("#show-strobe").checked ? "Off tonight: the show is calmer in quiet hours" : "On the big moments";
  $("#show-calm").checked = S.data.settings.show_calmer_night !== false;
  const quiet = S.data.quietHours || {}, hours = quiet.hours || [quiet.from, quiet.to];
  $("#show-calm-sub").textContent = quiet.on ? `In quiet hours, ${hours[0]} to ${hours[1]}` : "Needs quiet hours";
  $("#show-calm-set").hidden = !!quiet.on;
  $("#show-calm-note").hidden = !calm.active;
  $("#show-calm-note").textContent = calm.active ? `Calmer now: quiet hours until ${calm.until}` : "";
  $("#show-auto").checked = !!S.data.settings.auto_show;
  const said = showLightsValue(), row = $("#show-lights-val");
  setText(row, said);
  row.title = said;      // (two lines are reserved for it; a longer one can be read here)
  const add = $("#show-lights-add"), join = showAddList();
  // (the button leaves once its lights have joined: the focus goes to its neighbour, not to nothing)
  if (!join.length && document.activeElement === add) $("#show-lights-pick").focus();
  add.hidden = !join.length;
  setText(add, join.length === 1 ? "Add it" : "Add them");
  add.setAttribute("aria-label", `${join.length === 1 ? "Add it" : "Add them"} to the show: ${join.map(d => d.name).join(", ")}`);
  renderShowColors();
  const g = S.data.genreAi;
  const hears = audio.app ? `Listens to the sound of ${audio.app.name} only (the sound is analyzed on this PC as it plays and thrown away: nothing is recorded, saved or sent)`
              : audio.source ? "Listens to your microphone on this PC only (the sound is analyzed as it comes in and thrown away: nothing is recorded, saved or sent)"
                             : "Listens to what your PC plays (no microphone)";
  $("#show-how").textContent = g && g.installed
    ? `${hears}, hears which of 400 music styles it is with the enhanced genre AI on this PC, and follows the beat, build-ups and drops.`
    : `${hears}, hears the genre with a small AI model on this PC, and follows the beat, build-ups and drops.`;
  renderGenre(g);
  renderListen(audio);
  renderSync(audio);
}

/* Music styles: how many the show can tell apart. The AI that comes with Glowstage knows about 50 broad genres; the enhanced one
   (MTG's Discogs-EffNet) knows 400 and is fetched from its makers when the user asks: its license is non-commercial, so it isn't
   shipped. After Remove the built-in one takes over again. */
function genreValue(g) {
  if (g.state === "downloading") return `Getting 400, ${Math.round((g.progress || 0) * 100)}%`;
  if (g.installed) return "Knows 400";
  return g.state === "failed" ? "Couldn't get the 400" : "Knows about 50";
}

function genreBody(g) {
  const busy = g.state === "downloading", on = g.installed;
  const quiet = (text, onclick) => h("button", { class: "btn btn-quiet", type: "button", text, onclick });
  return [
    h("p", { class: "hint", text: on ? "The show picks its style from 400 music styles, on this PC, offline."
      : "The enhanced AI knows 400 music styles and gets house, trap and reggaeton right far more often." }),
    busy ? h("div", { class: "progress" }, h("span", { style: `width:${Math.round((g.progress || 0) * 100)}%` })) : null,
    g.message && g.state !== "idle" && !(on && g.state === "done") ? h("p", { class: "hint", text: g.message }) : null,
    busy ? null : h("div", { class: "form-actions", style: "margin:0" },
      on ? h("button", { class: "btn", type: "button", text: "Remove", onclick: async () => { if (await callDone("genre_ai_remove")) toast("Back to the built-in genre AI"); refresh(true); } })
        : h("button", { class: "btn btn-primary", type: "button", text: g.state === "failed" ? "Try again" : `Get the enhanced AI · ${g.mb} MB`,
          onclick: async () => { await call("genre_ai_install"); refresh(true); } })),
    moreInfo("genre",
      "The built-in AI often hears afro, melodic and tech house as jazz or folk, so those songs get a soft show without drops. The enhanced one knows the 400 styles record shops file music under, like deep house, tech house, tribal house, trap and reggaeton.",
      `${g.name} by the ${g.maker}, free for non-commercial use (${g.license}).`
        + (on ? " It runs on this PC, offline." : ` Glowstage gets it from its makers (essentia.upf.edu, ${g.mb} MB) and checks it before using it.`),
      h("div", { class: "form-actions", style: "margin:8px 0 0" },
        quiet("License", () => call("open_link", g.licenseUrl)),
        quiet("About the model", () => call("open_link", g.aboutUrl)))),
  ];
}

function renderGenre(g) {
  $("#show-genre-row").hidden = !g;
  if (!g) return;
  $("#show-genre-val").textContent = genreValue(g);
  const sig = JSON.stringify([g.state, g.installed, g.message, Math.round((g.progress || 0) * 20)]);      // (the bar moves in steps of 5 %)
  if (S.genreSig === sig) return;
  S.genreSig = sig;
  const box = $("#show-genre"), had = box.contains(document.activeElement);
  fill(box, ...genreBody(g));
  if (had) $("#show-genre-line").focus({ preventScroll: true });      // (the button that was used is another one now)
}

/** Says so, on any page, when the enhanced AI you asked for has arrived. */
function genreArrived(g) {
  if (!g) return;
  if (S.genreWas === "downloading" && g.state === "done") toast("Enhanced genre AI is on: the show now knows 400 music styles");
  S.genreWas = g.state;
}

/* Listen to: what this PC plays (the default), one program (only its sound moves the lights), or a
   microphone, for music that doesn't come from the PC. The lists of microphones and programs are asked
   for only once one of them is chosen; listing them opens none. */
/* (a short line under the pick, the rest under How it works: [line, rest]) */
const MIC_NOTE = ["Heard on this PC and thrown away: nothing is recorded, saved or sent.",
  "Windows shows its microphone icon in the taskbar while the show or a music look is running, and the microphone is let go when it stops. Start by itself still follows the PC's own sound, never the room."];
const APP_NOTE = ["Heard on this PC and thrown away: nothing is recorded, saved or sent.",
  "Only this program's sound is analyzed, as it plays. When it plays nothing, the lights stay quiet. Start by itself still follows the PC's own sound."];
let micsLoading = false;

async function loadMics() {
  if (micsLoading) return;
  micsLoading = true;
  const r = await callRaw("show_inputs");
  micsLoading = false;
  S.mics = r && r.ok !== false && r.result ? r.result.inputs : (S.mics || []);
  S.apps = r && r.ok !== false && r.result ? (r.result.apps || []) : (S.apps || []);
  if (!r || r.ok === false) toast((r && r.error) || "Couldn't list the microphones and programs", true);
  if (S.data) renderListen(S.data.audio || {});
}

function renderApps(audio) {
  const apps = S.apps || [];
  const chosen = audio.app ? audio.app.exe : "";
  const key = JSON.stringify([chosen, apps]);
  const pick = $("#show-app-pick");
  if (S.appKey !== key) {      // (not rebuilt every second: that would close the open list)
    S.appKey = key;
    const options = [...(chosen ? [] : [["", "Choose a program"]]),
      ...apps.map(a => [`app:${a.exe}`, a.playing ? a.name : `${a.name} (not playing now)`])];
    if (chosen && !apps.some(a => a.exe === chosen)) options.push([`app:${chosen}`, audio.app.name]);
    fill(pick, options.map(([v, t]) => h("option", { value: v, text: t, selected: v === (chosen ? `app:${chosen}` : "") })));
    pick.value = chosen ? `app:${chosen}` : "";
  }
  const note = $("#show-app-note"), state = audio.app && audio.app.state;
  const warn = state === "not_running" || state === "fallback";
  note.classList.toggle("is-warn", warn);
  const [say, more] = state === "not_running" ? [`${audio.app.name} isn't running. The show listens again when it starts.`, ""]
    : state === "fallback" ? ["Can't listen to just this program right now: the show hears everything the PC plays.", ""]
    : !chosen && !apps.length ? ["No program is playing sound right now. Play something, then pick it here.", ""]
    : APP_NOTE;
  note.textContent = say;
  listenMore("app", more);
}

/** The rest of what the Listen to card says, under How it works (nothing hides it). */
function listenMore(which, more) { setNoteMore($("#show-listen-more"), "show-listen-" + which, more); }

function renderListen(audio) {
  const app = !!audio.app || !!S.appPending, mic = !!audio.source && !audio.app && !S.appPending;
  const pc = !app && !mic;
  $("#show-listen-pc").setAttribute("aria-checked", String(pc));
  $("#show-listen-app").setAttribute("aria-checked", String(app));
  $("#show-listen-mic").setAttribute("aria-checked", String(mic));
  $("#show-listen-app").hidden = audio.appsOk === false && !app;      // (not on a Windows without it)
  rovingRadios($("#show-listen-pc").parentElement);
  $("#show-listen-val").textContent = app ? (audio.app ? audio.app.name : "One program") : mic ? "A microphone" : "What this PC plays";      // (the row's value; the choices are in its fold)
  $("#show-listen-sub").textContent = app
    ? (audio.app ? `Only ${audio.app.name}: other sounds don't move the lights` : "Only the program you pick: other sounds don't move the lights")
    : mic ? "Hears the room: for a record player, a party or a band."
    : "The sound this PC plays. No microphone.";
  $("#show-app-box").hidden = !app;
  $("#show-mic-box").hidden = !mic;
  if (pc) listenMore("pc", "");
  if (app) {
    if (!S.apps && !micsLoading) loadMics();
    renderApps(audio);
  }
  if (!mic) return;
  if (!S.mics && !micsLoading) loadMics();
  const mics = S.mics || [];
  const chosen = audio.source;
  const gone = chosen !== "default" && !mics.some(m => m.id === chosen);
  const key = JSON.stringify([chosen, mics, gone && audio.device]);
  const pick = $("#show-mic-pick");
  if (S.micKey !== key) {      // (not rebuilt every second: that would close the open list)
    S.micKey = key;
    const def = mics.find(m => m.default);
    const options = [["default", def ? `The default microphone (${def.name})` : "The default microphone"],
      ...mics.map(m => [m.id, m.default ? `${m.name} · default` : m.name])];
    if (gone && S.mics) options.push([chosen, `${audio.device || "Your microphone"} (not connected)`]);
    fill(pick, options.map(([v, t]) => h("option", { value: v, text: t, selected: v === chosen })));
    pick.value = chosen;
  }
  const note = $("#show-mic-note");
  note.classList.toggle("is-warn", !!audio.missing);
  note.textContent = audio.missing ? "The microphone isn't there. The show uses it again when it's back." : MIC_NOTE[0];
  listenMore("mic", MIC_NOTE[1]);
}

/* Colors of the show: "Follow the music" (none saved), "My colors" (2 to 5 of your own) or "From the album cover". */
const SHOW_COLORS_MIN = 2, SHOW_COLORS_MAX = 5;
const showColors = () => (S.data.settings.show_colors || []).filter(c => hexToRgb(c));
/** Where the colors come from: the album cover when chosen, otherwise your own colors when there are some (as the app has always done). */
const showSource = () => S.data.settings.show_colors_source === "album" ? "album" : showColors().length >= SHOW_COLORS_MIN ? "mine" : "music";

function renderShowColors() {
  const list = showColors(), source = showSource(), mine = source === "mine", album = source === "album";
  $("#show-colors-music").setAttribute("aria-checked", String(source === "music"));
  $("#show-colors-mine").setAttribute("aria-checked", String(mine));
  $("#show-colors-album").setAttribute("aria-checked", String(album));
  rovingRadios($("#show-colors-music").parentElement);
  const a = (S.data && S.data.album) || {}, covers = (a.colors || []).filter(c => hexToRgb(c));
  $("#show-colors-val").textContent = album ? "From the album cover" : mine ? `My colors (${list.length})` : "Follow the music";      // (the row's value; the choices are in its fold)
  $("#show-colors-sub").textContent = album
    ? (covers.length ? "The cover's colors, changing with each song." : "No cover yet: the music's own colors until one plays.")
    : mine ? "Every color comes from yours; the moves stay the same."
    : "The music picks them, following the chords.";
  // (the rest under How it works)
  setNoteMore($("#show-colors-more"), "show-colors-" + source,
    album ? "Glowstage only reads what Windows' media flyout shows." : mine ? "Dark and grey picks are brightened for LEDs." : "");
  $("#show-colors-album-box").hidden = !album;
  if (album) {
    setText($("#show-album-now"), a.playing && a.text ? `Now: ${a.text}` : covers.length ? "Nothing playing right now, the last cover's colors stay" : "Nothing playing right now");
    albumDots($("#show-album-dots"), covers);
  }
  $("#show-colors-box").hidden = !mine;
  const row = $("#show-colors");
  if (!mine) { $("#show-colors-tray").hidden = true; row.dataset.key = ""; return; }
  if (list.length >= SHOW_COLORS_MAX) $("#show-colors-tray").hidden = true;
  const keep = holdFocus($("#show-colors-box"));
  const sig = list.join(",") + "|" + ($("#show-colors-tray").hidden ? "0" : "1");     // (the chips are drawn anew only when they differ: a poll must not rebuild what you may be pressing)
  if (row.dataset.key !== sig) {
    row.dataset.key = sig;
    const chips = list.map((c, i) => h("span", { style: "position:relative;display:inline-block" },
      h("span", { class: "chip", role: "img", "aria-label": `Color ${i + 1}: ${c}`, title: c, style: `background:${c};display:block` }),
      list.length > SHOW_COLORS_MIN ? h("button", { class: "chip-x", type: "button", "aria-label": `Remove ${c}`, title: "Remove", text: "×",
        onclick: () => setShowColors(list.filter((_, j) => j !== i)) }) : null));
    const add = list.length < SHOW_COLORS_MAX
      ? h("button", { class: "chip-add", type: "button", text: "Add a color", "aria-expanded": String(!$("#show-colors-tray").hidden),
          onclick: () => { const t = $("#show-colors-tray"); t.hidden = !t.hidden; renderShowColors(); } })
      : h("span", { class: "muted", text: `That's ${SHOW_COLORS_MAX}, the most the show uses` });
    fill(row, chips, add);
  }
  const recent = ((S.data.settings.recent_colors) || []).filter(c => !list.includes(c));
  const box = $("#show-colors-recent");
  const key = recent.join(",");
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    fill(box, ...recent.map(c => h("button", {
      class: "swatch", type: "button", title: c, "aria-label": `Add ${c}`, style: `background:${c}`, onclick: () => addShowColor(c),
    })));
  }
  box.hidden = !recent.length;
  keep();
}

async function setShowColors(list) {
  const r = await callRaw("set_show_colors", list);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
  S.data.settings.show_colors = list;     // (shown at once; the next refresh confirms it)
  S.data.settings.show_colors_source = list.length ? "mine" : "music";
  renderShowColors();
  refresh(true);
}

function addShowColor(c) {
  c = c.toLowerCase();
  const list = showColors();
  if (list.includes(c)) { toast("That color is in the show already"); return; }
  if (list.length >= SHOW_COLORS_MAX) return;
  setShowColors([...list, c]);
}

/** Paste colors for the light show: Use turns "My colors" on with what was pasted (2 to 5). */
function pasteShowColors() {
  openPasteColors({
    title: "Paste colors",
    hint: `Paste hex codes, rgb() colors or a coolors.co link. Up to ${SHOW_COLORS_MAX}, in this order.`,
    limit: SHOW_COLORS_MAX, least: SHOW_COLORS_MIN,
    use: async colors => {
      const r = await callRaw("set_show_colors", colors);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work";
      S.data.settings.show_colors = colors;
      S.data.settings.show_colors_source = "mine";
      renderShowColors();
      refresh(true);
      toast(`The light show uses ${colors.length} colors`);
      return true;
    },
  });
}

/** "From the album cover" (or back to "My colors" with the colors you picked before): the show takes the colors of the cover. */
async function setShowSource(source) {
  const r = await callRaw("set_show_colors_source", source);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
  S.data.settings.show_colors_source = source;
  renderShowColors();
  refresh(true);
}

/** "My colors" starts from your recent colors (or two festival ones) so the show has something to use at once. */
function startMyColors() {
  const recent = ((S.data.settings.recent_colors) || []).slice(0, SHOW_COLORS_MIN);
  const seed = [...recent, "#ff8800", "#2d9cff"].filter((c, i, a) => a.indexOf(c) === i).slice(0, SHOW_COLORS_MIN);
  setShowColors(seed);
}

/* Sync: the slider runs from 100 ms earlier to 400 ms later, in steps of 5 ms (0 sits at 20%). */
const SYNC_MIN = -100, SYNC_STEP = 5;
const syncToSlider = ms => Math.round((ms - SYNC_MIN) / SYNC_STEP);
const sliderToSync = v => SYNC_MIN + v * SYNC_STEP;
const syncText = ms => ms === 0 ? "0 ms" : `${ms > 0 ? "+" : "−"}${Math.abs(ms)} ms`;
/** The Sync row's value, read without opening it: a delay you set, the wait for Bluetooth, else Automatic. */
function syncRowText(sync, audio) {
  if (!sync.auto) return `${syncText(sync.ms)}, set by you`;
  if (audio.kind === "bluetooth" && !(audio.source && !audio.app)) return `${syncText(sync.ms)}, for Bluetooth`;
  return sync.ms ? `Automatic, ${syncText(sync.ms)}` : "Automatic";
}

function renderSync(audio) {
  const sync = audio.sync || { ms: 0, auto: true };
  const el = $("#show-sync");
  el.style.setProperty("--zero", (syncToSlider(0) / 100).toFixed(3));
  if (S.dragging !== "__sync") {
    setSlider(el, syncToSlider(sync.ms), null, false);
    el.setAttribute("aria-valuetext", syncText(sync.ms));
    $("#show-sync-val").textContent = syncRowText(sync, audio);
  }
  const out = audio.device ? audio.device.replace(/^\w+ \((?:\d+- )?(.+)\)$/, "$1") : "";
  const mic = audio.source && !audio.app;
  $("#show-sync-hint").textContent = !sync.auto
    ? `Set for ${out || (mic ? "this microphone" : "every sound output")}.`
    : mic ? "A microphone needs no wait."
    : audio.kind === "bluetooth" ? "Bluetooth delays the sound: the lights wait."
    : audio.kind === "remote" ? "Remote Desktop delays the sound."
    : "Lights ahead of the music? Slide right. Behind it? Slide left.";
  // (the why, under How it works)
  setNoteMore($("#show-sync-more"), "show-sync",
    !sync.auto ? "" : mic ? "A microphone hears the music as it plays, so the lights don't wait. Lights ahead of the music? Slide right."
    : audio.kind === "bluetooth" ? "Bluetooth plays the sound about 0.2 s late, so the lights wait for it. Lights ahead of the music? Slide right. Behind it? Slide left."
    : audio.kind === "remote" ? "Remote Desktop delays the sound. Lights ahead of the music? Slide right. Behind it? Slide left."
    : "");
  $("#show-sync-auto").hidden = !!sync.auto;
  // (Remote Desktop is the one delay Glowstage doesn't wait for by itself: said on the row, so nobody has to open it to know)
  const note = $("#show-sync-note"), late = sync.auto && !mic && audio.kind === "remote";
  note.hidden = !late;
  setText(note, late ? "Remote Desktop delays the sound. Lights ahead of the music? Open Sync and slide right." : "");
}

/* Windows' "Show animations" off (prefers-reduced-motion): the previews hold still, and the live
   cards and the stage follow the lights a few times a second instead of smoothly. */
const STILL = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

const smoothScroll = () => STILL.matches ? "auto" : "smooth";   // (no gliding when animations are off)
let fxFrame = 0;
function animatePreviews(ts) {
  requestAnimationFrame(animatePreviews);
  if (!S.sheetOpen || S.tab !== "effects" || !S.data || ts - fxFrame < (STILL.matches ? 500 : 33)) return;
  fxFrame = ts;
  const st = currentFxState(), t = STILL.matches ? 2.5 : ts / 1000, dpr = (window.devicePixelRatio || 1) * uiZoom();   // (a card is drawn bigger at 130%: the canvas needs that many more dots to stay sharp)
  for (const card of document.querySelectorAll("#fx-grid .fx-card")) {
    const cv = card.firstChild, w = Math.round(cv.clientWidth * dpr), hgt = Math.round(14 * dpr);
    if (!w) continue;
    if (cv.width !== w || cv.height !== hgt) { cv.width = w; cv.height = hgt; }
    const ctx = cv.getContext("2d");
    const n = Math.max(8, Math.floor(cv.clientWidth / 9));
    const colors = PREVIEW[card.dataset.fx] ? PREVIEW[card.dataset.fx](t, n, st) : [];
    ctx.clearRect(0, 0, w, hgt);
    const step = w / n, rad = Math.min(step * 0.34, hgt * 0.32);
    colors.forEach((c, i) => {
      const css = `rgb(${c.map(Math.round).join(",")})`;
      ctx.beginPath();
      ctx.fillStyle = css;
      ctx.shadowColor = css;
      ctx.shadowBlur = 6 * dpr;
      ctx.arc(step * (i + 0.5), hgt / 2, rad, 0, Math.PI * 2);
      ctx.fill();
    });
  }
}

/* ---- built-in effects tab ---- */

function nativeDevice() {
  if (!S.selected || S.selected.length !== 1) return null;
  const d = byId(S.selected[0]);
  return d && d.hasNative ? d : null;
}

/* A light's built-in effects are a tab only for one light that has them. Offline, a light of these kinds may not have told
   what it has: it keeps the tab, which says it is offline. */
const OWN_EFFECT_KINDS = ["wled", "nanoleaf", "wiz"];
function ownEffectsLight() {
  if (!S.selected || S.selected.length !== 1) return null;
  const d = byId(S.selected[0]);
  return d && (d.hasNative || (!d.online && OWN_EFFECT_KINDS.includes(d.kind))) ? d : null;
}

const nativeAsk = {};                          // device id -> {busy, failedAt, told}: asking for a light's own effects
const NATIVE_RETRY_MS = 10000;
async function renderNative() {
  const own = ownEffectsLight();
  if (!own) return;                                       // (no tab for it: syncTabs)
  const d = own.online ? nativeDevice() : null;
  $("#native-empty").hidden = !!d;
  $("#native-body").hidden = !d;
  if (!d) {
    $("#native-empty").querySelector(".empty-title").textContent = `${own.name} is offline`;
    return;
  }
  if (!S.native[d.id]) {
    const ask = nativeAsk[d.id] || (nativeAsk[d.id] = { busy: false, failedAt: 0, told: false });
    if (ask.busy || Date.now() - ask.failedAt < NATIVE_RETRY_MS) return;      // (one question at a time, and no new one right after a failed one)
    ask.busy = true;
    let r;
    try { r = await callRaw("native_options", d.id); } finally { ask.busy = false; }
    if (!r || r.ok === false || !r.result) {
      ask.failedAt = Date.now();
      if (!ask.told) { ask.told = true; toast((r && r.error) || "Couldn't get that light's own effects", true); }     // (said once; the poll that comes again stays quiet)
      return;
    }
    ask.told = false;
    S.native[d.id] = r.result;
  }
  const opts = S.native[d.id];
  const query = $("#native-search").value.trim().toLowerCase();
  const sig = d.id + "|" + query;
  const list = $("#native-list");
  const fresh = S.nativeBuiltFor !== sig, stood = list.offsetTop;
  if (fresh) {
    S.nativeBuiltFor = sig;
    const items = opts.effects.filter(e => !query || e.name.toLowerCase().includes(query));
    fill(list, ...items.map(e => h("button", {
      class: "native-item", type: "button", "data-id": e.id, title: e.name,
      onclick: () => send([d.id], { mode: "native", native: e.id, on: true }, "native:" + d.id, true),
    }, h("span", { class: "native-name", text: e.name }), h("span", { class: "fx-on", "aria-hidden": "true", text: "On" }))));
    if (!items.length) list.append(h("p", { class: "hint", text: `No effects match “${query}”.` }));
    const pal = $("#native-palette");
    fill(pal, h("option", { value: "", text: "Effect default" }),
      ...opts.palettes.map(p => h("option", { value: String(p.id), text: p.name })));
  }
  const cur = d.state.mode === "native" ? String(d.state.native) : null;
  for (const b of list.children) if (b.dataset) b.setAttribute("aria-pressed", String(b.dataset.id === cur));
  renderNativeNow(cur, opts.effects);
  // (speed and palette only do something to one of these effects, so they show while one runs)
  const speedOn = cur !== null && d.kind !== "nanoleaf" && d.kind !== "qmk", palOn = cur !== null && !!opts.palettes.length;
  const active = document.activeElement;
  if ((!speedOn && active === $("#native-speed")) || (!palOn && active === $("#native-palette"))) $("#native-search").focus({ preventScroll: true });
  $("#native-palette-wrap").hidden = !palOn;
  $("#native-speed-wrap").hidden = !speedOn;
  $(".native-tools").hidden = !palOn && !speedOn;
  // (they come and go above the list you are clicking in: the list stays where it is under the pointer)
  if (!fresh && list.offsetTop !== stood) $("#tab-native").scrollTop += list.offsetTop - stood;
  const pal = $("#native-palette");
  if (document.activeElement !== pal) pal.value = d.state.palette == null ? "" : String(d.state.palette);
  const sp = $("#native-speed");
  if (document.activeElement !== sp) sp.value = d.state.speed;
  rangeText(sp);
  if (S.nativeShow) {
    S.nativeShow = false;
    const on = cur === null ? null : [...list.children].find(b => b.dataset && b.dataset.id === cur);
    if (on) on.scrollIntoView({ block: "nearest" });
  }
}

/** The "Now" line of the Built-in effects tab: the effect that runs, or what these are. Written only when it changes. */
function renderNativeNow(cur, effects) {
  const line = $("#native-now"), fx = cur === null ? null : effects.find(e => String(e.id) === cur);
  const name = cur === null ? "" : fx ? fx.name : "Built-in effect";
  if (line.dataset.sig === "now:" + name) return;
  line.dataset.sig = "now:" + name;
  line.classList.toggle("muted", !name);
  fill(line, ...(name
    ? [icon("spark"), h("span", { class: "fx-now-text" }, h("span", {}, "Now: ", h("span", { class: "fx-now-name", text: name })))]
    : ["Effects the light runs by itself."]));
}

/* ============================== modal and toasts ============================== */

let modalOk = null;
let modalClosed = null;    // called once when the window closes, however it closes
let modalFrom = null;      // what had the focus before the window opened: it gets it back
let modalBack = null;      // where to find it again when the page was drawn anew behind the window (Setup does that after a Save)
let modalSeq = 0;          // counts the windows opened and closed: a slow OK that answers after its window is gone must not touch the next one
function openModal({ title, body, ok, onOk, wide = false, cancel = true, cancelText = "Cancel", onClose = null, aside = null, top = false }) {
  // (a window opened over a window: the first one closes properly first, so its own clean-up runs once and the
  // focus still goes back to what opened the first, not to a button inside a window that is gone)
  if (!$("#modal").hidden) {
    const closed = modalClosed;
    modalClosed = null;
    if (closed) closed();
  } else {
    modalFrom = document.activeElement;
    modalBack = modalFrom && modalFrom.closest && modalFrom.closest("#settings-body") && typeof focusLocator === "function" ? focusLocator(modalFrom) : null;
  }
  $("#modal-title").textContent = title;
  $("#modal-cancel").textContent = cancelText;
  $("#modal-cancel").hidden = !cancel;     // (a window with only information needs just its one button)
  $(".modal-card").classList.toggle("is-wide", wide);
  fill($("#modal-body"), body);
  // (`aside`: one button of this window alone, at the left of the bottom row, apart from the others)
  const old = $(".modal-aside");
  if (old) old.remove();
  if (aside) { aside.classList.add("modal-aside"); $(".modal-actions").prepend(aside); }
  $("#modal-ok").textContent = ok;
  $("#modal-ok").disabled = false;
  $("#modal-error").hidden = true;
  modalSeq++;
  modalOk = onOk;
  modalClosed = onClose;
  $("#modal").hidden = false;
  // (`top`: a long window is read from its first line, so giving its button the focus must not scroll down to it)
  setTimeout(() => {
    $("#modal-ok").focus(top ? { preventScroll: true } : undefined);
    if (top) $(".modal-card").scrollTop = 0;
  }, 20);
}
function closeModal() {
  const wasOpen = !$("#modal").hidden;
  $("#modal").hidden = true;
  modalOk = null;
  modalSeq++;
  const closed = modalClosed;
  modalClosed = null;
  if (closed) closed();
  if (wasOpen) giveFocusBack(modalFrom, modalBack);
  modalFrom = null;
  modalBack = null;
}

/** The focus after a window closes: on what opened it; if the page was redrawn meanwhile, on the same control
 *  in the new page; failing that on the page's title, never on nothing (a keyboard user would start at the top). */
function giveFocusBack(from, back) {
  if (from && from.isConnected && typeof from.focus === "function") { from.focus(); return; }
  const settings = $("#settings-body");
  if (back && settings && typeof refocus === "function" && refocus(settings, back)) return;
  const title = $(`#page-${S.page} h1`) || $("h1");
  if (title) { if (!title.hasAttribute("tabindex")) title.setAttribute("tabindex", "-1"); title.focus({ preventScroll: true }); }
}

/** Tab and Shift+Tab stay inside an open window (it covers the page). */
function trapFocus(e) {
  if (e.key !== "Tab" || QS.open) return;
  // a window in front (the welcome tour is one too, until a window opens above it)
  const card = !$("#modal").hidden ? $(".modal-card") : !$("#wizard").hidden ? $(".wizard-card") : null;
  if (!card) return;
  const all = [...card.querySelectorAll("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])")]
    .filter(el => !el.disabled && !el.hidden && el.offsetParent !== null);
  if (!all.length) return;
  const first = all[0], last = all[all.length - 1];
  if (e.shiftKey && (document.activeElement === first || !card.contains(document.activeElement))) {
    e.preventDefault(); last.focus();
  } else if (!e.shiftKey && (document.activeElement === last || !card.contains(document.activeElement))) {
    e.preventDefault(); first.focus();
  }
}

function toast(msg, isError = false, action = null) {
  const actions = [].concat(action || []);        // (one button, or a few: Undo and History)
  const t = h("div", { class: "toast" + (isError ? " is-error" : ""), role: isError ? "alert" : "status" },
    h("span", { text: msg }),
    ...actions.map(a => h("button", { class: "toast-action", type: "button", text: a.label,
      onclick: () => { t.remove(); a.run(); } })));
  $("#toasts").append(t);
  // (a toast you point at or tab into stays until you leave it: there is time to reach Undo)
  const wait = isError ? 6000 : actions.length ? 6000 : 2600;
  let timer = setTimeout(() => t.remove(), wait);
  const hold = () => { clearTimeout(timer); timer = 0; };
  const release = () => { if (!timer && t.isConnected && !t.matches(":hover") && !t.contains(document.activeElement)) timer = setTimeout(() => t.remove(), wait); };
  t.addEventListener("mouseenter", hold);
  t.addEventListener("mouseleave", release);
  t.addEventListener("focusin", hold);
  t.addEventListener("focusout", () => setTimeout(release, 0));
}

/* ===== Undo: back through the last ten big changes, one at a time ===== */

/** The history the app keeps: {steps: newest first, redo: what Redo brings back, next first}. */
const undoHistory = () => (S.data && S.data.history) || { steps: [], redo: [] };
const stepTime = at => new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** One step back (again: one further). The toast then offers Undo again, Redo and the history. */
const undoNow = async () => {
  S.undoReady = false;
  const done = await callDone("undo");
  S.quietUntil = 0;
  await refresh(true);
  if (!done) return;
  const hist = undoHistory(), more = [];
  if (hist.steps.length) more.push({ label: "Undo again", run: undoNow });
  if (hist.redo.length) more.push({ label: "Redo", run: redoNow });
  if (hist.steps.length || hist.redo.length) more.push({ label: "History", run: openChanges });
  toast("Your lights are back as they were", false, more);
};
const redoNow = async () => {
  const done = await callDone("redo");
  S.quietUntil = 0;
  await refresh(true);
  if (done) toast("Your lights are as they were after it", false, undoHistory().steps.length ? { label: "Undo", run: undoNow } : null);
};
/** Back to just before one step of the history, which takes back every step after it too. */
const undoTo = async step => {
  const done = await callDone("undo_to", step.id);
  S.quietUntil = 0;
  await refresh(true);
  if (done) toast(`Your lights are back as they were before “${step.what}”`);
};
const undoable = msg => {
  S.undoReady = true;
  const actions = [{ label: "Undo", run: undoNow }];
  if (undoHistory().steps.length) actions.push({ label: "History", run: openChanges });   // (this change makes two)
  toast(msg, false, actions);
};

/* ===== The two windows that belong together: what's switched on, and what changed (with the way back) ===== */

/** The tabs at the top of the two. Choosing one swaps what the window holds (it stays open). */
function whyBody(current, content) {
  const tabs = [["automatic", "Switched on", openAutomatic], ["changes", "What changed", openChanges]];
  return h("div", {},
    h("div", { class: "tabs why-tabs", role: "tablist", "aria-label": "Switched on and what changed" }, ...tabs.map(([id, label, open]) =>
      h("button", { type: "button", role: "tab", id: `why-tab-${id}`, "aria-selected": id === current ? "true" : "false", "aria-controls": "why-panel",
        tabindex: id === current ? "0" : "-1", text: label, onclick: () => { if (id !== current) open({ tab: true }); } }))),
    h("div", { id: "why-panel", role: "tabpanel", "aria-labelledby": `why-tab-${current}` }, content));
}

/** After a tab was chosen the focus stays on it (the window itself puts it on its button). */
const whyFocus = (current, o) => { if (o && o.tab === true) setTimeout(() => { const tab = $(`#why-tab-${current}`); if (tab) tab.focus(); }, 40); };
/** A tab was chosen, but the window was closed before the answer came: it stays closed. (The argument is also the click itself, from Home.) */
const whyClosed = o => !!o && o.tab === true && $("#modal").hidden;

/* ===== end of Undo ===== */

/* ===== Why did my lights change? The last 30 changes and what did each one ===== */

/** One change in a line: "Look Candle · Schedule 19:00 · 19:04". */
const changeLine = c => `${c.what} · ${c.by} · ${stepTime(c.at)}`;

/** A pulse or a signal (a program's flash, a countdown ringing, no internet) is told in the list but is no change you can undo. */
const kindWord = c => c.kind === "signal" ? "Signal" : c.kind === "pulse" ? "Pulse" : "";

/** The last part of Home's status line: the newest change, or a pulse or signal when that is newer and just happened
 *  (the state carries only that one; the list is asked for when it opens). The words of it are its title and the top
 *  of What's switched on; it opens the whole list. */
function renderLastChange() {
  const b = $("#last-change"), c = S.data && S.data.lastChange;
  const head = c ? `Last ${kindWord(c).toLowerCase() || "change"}` : "";
  b.hidden = !c;
  setText(b, head);
  b.title = c ? `${head}: ${changeLine(c)}. Why did my lights change?` : "";
}

/** Where the setting is of what made a change, by the words the app logs it with (`by`): the key jumpToAutomatic
 *  takes, or "" when the words don't say it for certain. */
function causeSetting(by) {
  const what = String(by || "").replace(/ is over$/, "");
  const exact = {
    "Phone": "phone", "Link or Stream Deck": "phone-links", "Home Assistant": "mqtt", "Hotkey": "hotkeys", "Night limit": "night-limit",
    "OK to wake": "ok-to-wake", "Wake-up": "schedules", "Someone's home": "presence", "Someone's home ended": "presence", "New year countdown": "newyear",
    "Break reminders": "break-reminders", "Sound alerts": "sound-alerts", "Clap": "clap", "Program flash": "attention", "Battery": "battery", "Busy": "busy",
    "Internet watch": "net-watch", "Rain watch": "rain-watch", "Air watch": "air-watch", "Dim when idle": "idle_dim", "Mute": "mic-mute",
    "Countdown": "home:#countdown", "Sleep timer": "home:#sleep-timer", "Focus timer": "home:#focus-timer", "Breathing exercise": "home:#breathe",
    "Presets in turn": "presets:#take-turns",
    "Game: Counter-Strike 2": "game-cs2", "Game: League of Legends": "game-lol", "Game: Dota 2": "game-dota", "Game: Rocket League": "game-rl",
    "Game: a racing game": "game-racing", "Game: Elite Dangerous": "game-elite", "Game: War Thunder": "game-wt",
    "Full-screen game": "auto_game", "Full-screen video": "auto_video", "Call": "auto_call", "OBS streaming or recording": "auto_live", "Music": "auto_show",
  };
  if (Object.prototype.hasOwnProperty.call(exact, what)) return exact[what];
  if (/^Schedule( |$)/.test(what)) return "schedules";
  if (what.startsWith("App: ")) return "app-looks";
  if (/^OBS scene( |$)/.test(what)) return "obs-scenes";
  if (what.startsWith("Touch on ")) return "nanoleaf_touch";
  return "";
}

/** The day of a change, as a small heading: "Today", "Yesterday" or the date. `now` in milliseconds. */
function dayWord(at, now) {
  const day = new Date(at * 1000), today = new Date(now), yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (day.toDateString() === today.toDateString()) return "Today";
  if (day.toDateString() === yesterday.toDateString()) return "Yesterday";
  return day.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
}

async function openChanges(o) {
  await refresh(true);      // (the steps Undo can use and what Redo brings back)
  const list = await call("change_log");
  if (!list || whyClosed(o)) return;
  const now = (o && o.now) || Date.now(), hist = undoHistory();
  // one list: every change, with its Undo step where it has one; a step no change tells of has a row of its own
  const open = new Map(hist.steps.map(st => [st.id, st]));
  const items = list.map(c => {
    const step = open.get(c.step);
    if (step) open.delete(c.step);
    return { ...c, step };
  }).concat([...open.values()].map(st => ({ at: st.at, what: st.what, step: st }))).sort((a, b) => b.at - a.at);
  /** A button that closes the window and puts the lights back. */
  const back = (label, name, run, title) => h("button", { class: "btn btn-sm history-act" + (label === "Go back" ? " btn-quiet" : ""), type: "button", text: label,
    title, "aria-label": name, onclick: () => { closeModal(); run(); } });
  const way = c => {
    const newest = c.step.id === hist.steps[0].id;
    const does = `Put your lights back as they were before: ${c.what}` + (newest ? "" : ". The changes after it are taken back too");
    return back(newest ? "Undo" : "Go back", `${newest ? "Undo" : "Go back"}: ${does[0].toLowerCase()}${does.slice(1)}`, () => undoTo(c.step), does);
  };
  /** What did it: the way to its setting, where the words say which one that is. */
  const cause = by => {
    const go = causeSetting(by);
    if (!go) return h("span", { class: "history-by", text: by });
    const does = /^(home|presets):/.test(go) ? "open it" : "open its setting";
    return h("button", { class: "history-by history-cause", type: "button", "aria-label": `${by}: ${does}`, title: does === "open it" ? "Open it" : "Open its setting",
      onclick: () => { closeModal(); jumpToAutomatic(go); } }, by, h("span", { class: "automatic-arrow", "aria-hidden": "true", text: "\u203a" }));
  };
  const row = c => h("div", { class: "history-row change-row" + (c.kind ? " change-" + c.kind : ""), role: "listitem" },
    h("span", { class: "history-time", text: stepTime(c.at) }),
    h("span", { class: "history-text" },
      h("span", { class: "history-what" },
        c.kind ? h("span", { class: "change-kind", text: kindWord(c), title: "Not a change you can undo" }) : null, c.what),
      c.by ? cause(c.by) : null),
    c.step ? way(c) : null);
  const undone = hist.redo[0];
  const days = [];      // ([the word, its changes]: the list is newest first)
  for (const c of items) {
    const day = dayWord(c.at, now);
    if (!days.length || days[days.length - 1][0] !== day) days.push([day, []]);
    days[days.length - 1][1].push(c);
  }
  // (under what you undid even "Today" is said, so the two lists stay apart)
  const headed = !!undone || days.length > 1 || (days.length === 1 && days[0][0] !== "Today");
  const content = !items.length && !undone
    ? h("p", { class: "hint", text: "Nothing has changed your lights since Glowstage started." })
    : h("div", {},
      undone ? h("div", {},
        h("h3", { class: "why-head", text: "Undone" }),
        h("div", { class: "history-list", role: "list", "aria-label": "Undone" },
          h("div", { class: "history-row", role: "listitem" },
            h("span", { class: "history-time", text: stepTime(undone.at) }),
            h("span", { class: "history-text" }, h("span", { class: "history-what", text: undone.what })),
            back("Redo it", `Redo it: ${undone.what}`, redoNow))),
        hist.redo.length > 1 ? h("p", { class: "hint", text: `${hist.redo.length - 1} more after it: redo again for the next one.` }) : null) : null,
      items.length ? h("p", { class: "hint why-intro", text: items.some(c => c.kind) ? "Newest first. A pulse or signal only shows for a moment: nothing to undo." : "Newest first." }) : null,
      ...days.map(([day, changes]) => h("div", {},
        headed ? h("h3", { class: "why-head", text: day }) : null,
        h("div", { class: "history-list", role: "list", "aria-label": headed ? `Changes to your lights, ${day}` : "Changes to your lights" }, ...changes.map(row)))));
  openModal({ title: "Why did my lights change?", body: whyBody("changes", content), ok: "Close", cancel: false, onOk: () => true, wide: true, top: true });
  whyFocus("changes", o);
}
/* ===== end of Why did my lights change? ===== */

/* ===== What's switched on: everything automatic that is on, each with a link to its setting (overview.py) ===== */

/** A part of Home's status line: how many automatic things are on (it opens the list). */
function renderAutomaticLine() {
  const b = $("#automatic-line"), n = S.data && S.data.automaticCount;
  b.hidden = typeof n !== "number";
  if (b.hidden) return;
  setText(b, n ? `${n} automatic` : "Nothing automatic");
  b.title = "What's switched on";
  b.setAttribute("aria-label", n ? `${n} automatic ${n === 1 ? "thing" : "things"} on. What's switched on` : "Nothing automatic is on. What's switched on");
}

/** Where a "Change" link goes: a Setup row (the key of its data-find, as in Ctrl+K), or a button on Home or Presets, or the Light show page. */
function jumpToAutomatic(where) {
  if (where === "page:show") return go("show");
  const on = where.match(/^(home|presets):(#.+)$/);
  if (!on) return findSetting(where);
  go(on[1]);
  // (a timer's own button is not seen: its place is the Timers button; the same for the ways in the More menu on Presets)
  setTimeout(() => { let el = $(on[2]); if (el && el.closest("#timer-buttons")) el = $("#timers"); else if (el && el.closest("#preset-more-buttons")) el = $("#presets-more"); if (el && !el.closest("[hidden]") && !el.hidden) landOn(el); }, 120);
}

/** One row of "What's switched on": the name (to its setting), a line, and on the right its switch or Stop. `entry` is
 *  {it, off, at}: the item, whether it was switched off or stopped here, and where it stands in the list. The row's
 *  `show()` puts the entry on the page again, without building it anew (the focus stays where it is). */
function automaticRow(entry, n, act) {
  const it = () => entry.it, detailId = `why-detail-${n}`;
  const settings = () => { closeModal(); jumpToAutomatic(it().go); };
  const switches = !!it().off, stops = !!it().stop;
  const name = switches || stops
    ? h("button", { class: "automatic-name", type: "button", "aria-label": `${it().title}: open its setting`, title: "Open its setting", onclick: settings },
      h("span", { class: "history-what", text: it().title }), h("span", { class: "automatic-arrow", "aria-hidden": "true", text: "\u203a" }))
    : h("span", { class: "history-what", text: it().title });
  const detail = h("span", { class: "automatic-detail", id: detailId });
  // (the next schedule that really runs can be skipped from here: just that one time, Setup → Schedule has the Undo)
  const skip = it().id === "schedules" ? h("button", { class: "btn btn-sm btn-quiet", type: "button", text: "Skip the next one", "aria-label": "Skip the next one",
    onclick: () => act.skip(it()) }) : null;
  const stop = stops ? h("button", { class: "btn btn-sm", type: "button", text: it().stop, "aria-label": `${it().stop}: ${it().title}`,
    onclick: () => act.stop(entry, name) }) : null;
  const box = switches ? h("input", { type: "checkbox", class: "switch", checked: true, "aria-label": it().title, "aria-describedby": detailId,
    onchange: () => act.toggle(entry, box) }) : null;
  const change = switches || stops ? null : h("button", { class: "btn btn-sm", type: "button", text: "Settings", "aria-label": `Settings: ${it().title}`, onclick: settings });
  const node = h("div", { class: "automatic-row", role: "listitem" },
    h("div", { class: "automatic-text" }, name, detail),
    h("div", { class: "automatic-buttons" }, skip, stop, box, change));
  const show = () => {
    detail.textContent = entry.off ? (it().stop ? (it().id === "paused" ? "Resumed" : "Stopped") : "Off") : it().detail;
    node.className = "automatic-row" + (entry.off ? " is-off" : "");
    if (box) box.checked = !entry.off;
    if (stop) stop.hidden = entry.off;
    if (skip) {
      skip.hidden = entry.off || !it().skip;
      if (it().skip) skip.setAttribute("aria-label", `Skip the next one: ${it().skip.label}`);
    }
  };
  show();
  return { node, show, entry };
}

async function openAutomatic(o) {
  const list = await call("automatic_overview");
  if (!list || whyClosed(o)) return;
  // (what you switched off here stays in its place as long as the app is open, so it can be put straight back;
  // something you stopped can't be started from here, so its row goes when the window closes)
  const keep = S.switchedOff || (S.switchedOff = new Map());
  if (!o || o.tab !== true) for (const [id, was] of [...keep]) if (was.it.stop) keep.delete(id);
  const entries = list.map((it, at) => ({ it, at, off: false }));
  for (const [id, was] of [...keep].sort((a, b) => a[1].at - b[1].at)) {
    if (entries.some(e => e.it.id === id)) keep.delete(id);      // (on again, from somewhere else)
    else entries.splice(Math.min(was.at, entries.length), 0, was);
  }
  entries.forEach((e, at) => { e.at = at; });
  let rows = [], busy = false;
  /** The list as the app has it now: every row says whether its own thing is still on (one switch can take another along). */
  const sync = (now, chosen) => {
    for (const row of rows) {
      const e = row.entry, fresh = now.find(x => x.id === e.it.id);
      if (fresh) e.it = fresh;
      if (e === chosen.entry) e.off = !chosen.on;
      else if (e.it.off || e.it.stop) e.off = !fresh;
      if (e.off) keep.set(e.it.id, e); else keep.delete(e.it.id);
      row.show();
    }
    S.settingsSig = "";
    refresh(true);
  };
  const send = async (entry, on) => {
    busy = true;
    const r = await callRaw("automatic_switch", entry.it.id, on);
    busy = false;
    if (!r || r.ok === false) { toast((r && r.error) || "Couldn't switch it", true); return false; }
    sync(r.result || [], { entry, on });
    return true;
  };
  const act = {
    toggle: async (entry, box) => {
      const on = box.checked;
      if (busy || !await send(entry, on)) box.checked = !entry.off;
    },
    stop: async (entry, name) => {
      if (!busy && await send(entry, false)) name.focus();      // (its button is gone)
    },
    skip: async it => {
      const r = await callRaw("skip_next_schedule", it.skip.index, it.skip.entry);
      if (!r || r.ok === false) { toast((r && r.error) || "Couldn't skip it", true); return; }
      toast(`Skipped: ${it.skip.label}.`);
      S.settingsSig = "";
      refresh(true);
      openAutomatic({ tab: true });
    },
  };
  rows = entries.map((entry, n) => automaticRow(entry, n, act));
  const content = !rows.length
    ? h("p", { class: "hint", text: "Nothing automatic is on. Your lights change only when you change them." })
    : h("div", {},
      h("div", { class: "automatic-list", role: "list", "aria-label": "Everything automatic that is on" }, ...rows.map(r => r.node)));
  openModal({ title: "What's switched on", body: whyBody("automatic", content), ok: "Close", cancel: false, onOk: () => true, wide: true, top: true });
  whyFocus("automatic", o);
}
/* ===== end of What's switched on ===== */

/* ===== Coming up: what the lights will still do in the next 24 hours, the first few on Home (upcoming.py) ===== */

/** One row of the card, as a list item: a button that opens its setting (when, what, where it comes from) and, for a
    schedule, "Skip" (its next time doesn't run) or "Skipped" with "Undo". `on` has open, skip and undo, each given the item. */
function upcomingRow(it, on = {}, lead = false) {
  const key = `${it.kind}|${it.at}|${it.what}`, said = `${it.what}, ${it.when}`;
  // (where it comes from is written in the list only when the line doesn't say it yet: not "Schedule: 21:30" beside 21:30,
  // or beside "ready at 07:00", and not "Night limit" under "Night limit ends")
  const own = /^Schedule: (\d\d:\d\d)$/.exec(it.source);
  const adds = !(own && (it.when.endsWith(own[1]) || it.what.includes(`ready at ${own[1]}`))) && !it.what.toLowerCase().startsWith(it.source.toLowerCase());
  const open = h("button", { class: "upcoming-open", type: "button", "data-row": key, "data-act": "open",
    "aria-label": `${said}${it.skipped ? ", skipped" : ""}, ${it.source}. Open its setting`, title: `${it.what} \u00b7 ${it.source}. Open its setting`,
    onclick: () => on.open && on.open(it) },
    // (the lead is the one line on Home: "Next: Today 17:00 · Focus preset"; where it comes from is in its title)
    ...(lead ? [h("span", { class: "upcoming-text" },
      h("span", { class: "upcoming-what" }, h("span", { class: "upcoming-lead-label", text: "Next: " }), `${it.when} · ${it.what}`))] : [
      h("span", { class: "upcoming-time num", text: it.when }),
      h("span", { class: "upcoming-text" },
        h("span", { class: "upcoming-what", text: it.what }),
        adds ? h("span", { class: "upcoming-source", text: it.source }) : null)]));
  const tail = it.skipped
    ? h("span", { class: "upcoming-tail" },
      h("span", { class: "upcoming-skipped", text: "Skipped" }),
      h("button", { class: "btn btn-sm", type: "button", text: "Undo", "data-row": key, "data-act": "undo", "aria-label": `Undo skip: ${said}`,
        onclick: () => on.undo && on.undo(it) }))
    : it.canSkip
      ? h("span", { class: "upcoming-tail" },
        h("button", { class: "btn btn-sm", type: "button", text: "Skip", "data-row": key, "data-act": "skip", "aria-label": `Skip: ${said}`,
          title: "This time doesn't run, the next one does", onclick: () => on.skip && on.skip(it) }))
      : null;
  return h("li", { class: "upcoming-row" + (lead ? " upcoming-lead" : "") + (it.skipped ? " is-skipped" : "") }, open, tail);
}

/** The card: the next one in a line (with its Skip) and "N more" for the rest, or nothing when nothing is coming up.
    Drawn again only when what it shows changed (Home is drawn every second; a row you are on keeps its focus). */
function renderUpcoming() {
  const card = $("#home-upcoming"), list = S.upcoming;
  card.hidden = !Array.isArray(list) || !list.length || !visible().length;
  if (card.hidden) return;
  const rest = list.slice(1), lead = $("#upcoming-next"), box = $("#upcoming-list"), fold = $("#upcoming-fold");
  fold.hidden = !rest.length;
  setText($("#upcoming-more"), rest.length ? `${rest.length} more` : "");
  $("#upcoming-more").title = rest.length ? `${rest.length} more in the next 24 hours` : "";
  const sig = JSON.stringify(list);
  if (lead.dataset.sig === sig) return;
  lead.dataset.sig = sig;
  const was = [lead, box].some(b => b.contains(document.activeElement)) ? document.activeElement : null;
  const wasRow = was && was.getAttribute("data-row"), wasAct = was && was.getAttribute("data-act");
  const on = { open: it => jumpToAutomatic(it.ref), skip: skipUpcoming, undo: unskipUpcoming };
  fill(lead, upcomingRow(list[0], on, true));
  fill(box, rest.map(it => upcomingRow(it, on)));
  if (wasRow) {       // (the button you were on is gone or changed into another: its row's, or the first)
    const all = [...lead.querySelectorAll("button"), ...box.querySelectorAll("button")];
    const mine = all.filter(b => b.getAttribute("data-row") === wasRow);
    const again = mine.find(b => b.getAttribute("data-act") === wasAct) || mine[0] || all[0];
    if (again) again.focus({ preventScroll: true });
  }
}

/** Ask for the list (quietly: a failed ask keeps what is shown, the next minute asks again). */
async function loadUpcoming() {
  if (!S.data) return;
  if (S.upcomingBusy) { S.upcomingAgain = true; return S.upcomingBusy; }
  S.upcomingBusy = askUpcoming();
  try { await S.upcomingBusy; } finally {
    S.upcomingBusy = null;
    if (S.upcomingAgain) { S.upcomingAgain = false; loadUpcoming(); }
  }
}

async function askUpcoming() {
  S.upcomingRev = S.data.revision;
  const times = JSON.stringify(S.data.schedules || []);
  const r = await callRaw("upcoming");
  if (r && r.ok !== false && Array.isArray(r.result)) {
    S.upcoming = r.result;
    S.upcomingFor = times;            // (the times it is about: Setup → Schedule marks the next one with it)
    if (S.page === "home") renderUpcoming();
  }
}

/** After a setting changed (the revision moved on): ask again once things have settled (a slider sends a change every moment). */
function upcomingMaybeStale() {
  if (!S.data || S.data.revision === S.upcomingRev) return;
  clearTimeout(S.upcomingTimer);
  S.upcomingTimer = setTimeout(loadUpcoming, 500);
}

async function skipUpcoming(it) {
  const r = await callRaw("skip_next_schedule", it.index, it.entry);
  if (!r || r.ok === false) toast((r && r.error) || "Couldn't skip it", true);
  else toast(`Skipped: ${it.what}, ${it.when.charAt(0).toLowerCase()}${it.when.slice(1)}.`, false, { label: "Undo", run: () => unskipUpcoming(it) });
  S.settingsSig = "";
  await loadUpcoming();
  refresh(true);
}

async function unskipUpcoming(it) {
  const r = await callRaw("unskip_schedule", it.index, it.entry);
  if (!r || r.ok === false) toast((r && r.error) || "Couldn't take the skip back", true);
  S.settingsSig = "";
  await loadUpcoming();
  refresh(true);
}
/* ===== end of Coming up ===== */


/* ============================== wiring ============================== */

/** One tab stop for a group of choices: the one that's picked (or the first). */
function rovingRadios(group) {
  const all = [...group.querySelectorAll('[role="radio"]')];
  const on = all.find(b => b.getAttribute("aria-checked") === "true") || all[0];
  for (const b of all) b.tabIndex = b === on ? 0 : -1;
}

/** Arrow keys in a row of tabs or a group of choices move to the next one and pick it (Home and End: first and last). */
function bindRovingKeys() {
  document.addEventListener("keydown", e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const item = e.target.closest && e.target.closest('[role="tab"], [role="radio"]');
    const group = item && item.closest('[role="tablist"], [role="radiogroup"]');
    if (!group) return;
    const all = [...group.querySelectorAll(`[role="${item.getAttribute("role")}"]`)].filter(x => !x.disabled && !x.hidden);
    const at = all.indexOf(item);
    const to = { ArrowRight: at + 1, ArrowDown: at + 1, ArrowLeft: at - 1, ArrowUp: at - 1, Home: 0, End: all.length - 1 }[e.key];
    if (to == null || at < 0) return;
    e.preventDefault();
    const next = all[(to + all.length) % all.length];
    next.focus();
    next.click();
  });
}

/** Which tabs the panel has and which one shows. The tab only changes by itself when you pick other lights (the one you
 *  chose last, where they have it) or when the built-in effects tab goes away (Effects then): a poll never moves you. */
function syncTabs() {
  const has = !!ownEffectsLight(), key = JSON.stringify(S.selected);
  if (key !== S.tabFor) { S.tabFor = key; S.tab = S.tabWanted; S.nativeShow = true; }
  if (S.tab === "native" && !has) S.tab = "effects";
  const third = $("#tabbtn-native");
  const lost = !has && (document.activeElement === third || $("#tab-native").contains(document.activeElement));
  third.hidden = !has;
  for (const b of document.querySelectorAll(".tabs button")) {
    b.setAttribute("aria-selected", String(b.dataset.tab === S.tab));
    b.tabIndex = b.dataset.tab === S.tab ? 0 : -1;      // (one stop in the row; the arrow keys move between the tabs)
  }
  if (S.tab === "native" && $("#tab-native").hidden) S.nativeShow = true;
  for (const id of ["color", "effects", "native"]) $(`#tab-${id}`).hidden = id !== S.tab;
  if (S.sheetOpen && S.tabsAnew && S.tabsAnew.delete(S.tab)) $(`#tab-${S.tab}`).scrollTop = 0;      // (once it shows: a hidden tab keeps its place whatever you set)
  if (lost) $(`#tabbtn-${S.tab}`).focus({ preventScroll: true });
}

function switchTab(tab) {
  S.fxUsed = null;                                // (a tab opened anew reads "Used last" again)
  S.tab = S.tabWanted = tab;
  S.tabFor = JSON.stringify(S.selected);
  syncTabs();
  render();
}

function bindStatic() {
  for (const b of document.querySelectorAll(".nav-item[data-page]")) b.addEventListener("click", () => {
    const need = b.dataset.page === "setup" && !$("#nav-badge").hidden ? setupNeeds() : null;
    go(b.dataset.page);
    if (need) landOnSetupNeed(need);
  });
  $("#support").addEventListener("click", openSupport);
  $("#see-presets").addEventListener("click", () => go("presets"));
  $("#last-change").addEventListener("click", openChanges);
  $("#automatic-line").addEventListener("click", openAutomatic);
  $("#show-line").addEventListener("click", () => go("show"));
  $("#home-setup").addEventListener("click", () => go("setup"));
  $("#home-pc").addEventListener("click", () => showNew("setup:pc"));
  $("#start-find").addEventListener("click", findLights);
  $("#start-pc").addEventListener("click", () => showNew("setup:pc"));
  $("#start-address").addEventListener("click", addByAddress);
  $("#start-tour").addEventListener("click", openWizard);
  $("#all-color").addEventListener("click", () => { S.selected = null; openSheet(); });
  $("#all-power").addEventListener("click", () => toggleStrip("__all"));
  $("#timers").addEventListener("click", toggleTimersMenu);
  $("#timers").addEventListener("keydown", e => { if (e.key === "ArrowDown") { e.preventDefault(); if (!(actionMenu && actionMenu.anchor === $("#timers"))) toggleTimersMenu(); } });
  $("#sleep-timer").addEventListener("click", openSleepTimer);
  $("#focus-timer").addEventListener("click", openFocus);
  $("#countdown").addEventListener("click", openCountdown);
  $("#breathe").addEventListener("click", openBreathe);
  bindSlider($("#master-slider"), "__all", v => send(null, { brightness: v }, "bri:all"));
  $("#sheet-close").addEventListener("click", closeSheet);
  $("#use-look").addEventListener("click", () => { if (S.selected && S.selected.length === 1) openUseLook(S.selected[0]); });
  $("#sheet-lock").addEventListener("click", () => { if (S.selected && S.selected.length === 1) toggleLock(S.selected[0]); });
  $("#sheet-retry").addEventListener("click", retrySheetLight);
  $("#sheet-fix").addEventListener("click", fixSheetLight);
  $("#sheet-power").addEventListener("click", () => {
    const anyOn = targetIds().map(byId).some(d => d && d.state.on && d.online);
    sendTargets({ on: !anyOn }, "on:sheet");
  });
  bindSlider($("#sheet-slider"), "__sheet", v => sendTargets({ brightness: v }, "bri:sheet"));

  for (const b of document.querySelectorAll(".tabs button")) b.addEventListener("click", () => switchTab(b.dataset.tab));
  bindRovingKeys();
  $("#tab-native").addEventListener("input", e => { if (e.target.id === "native-search") renderNative(); });

  drawWheel();
  bindWheel();
  bindKelvin();
  fill($("#swatches"), ...SWATCHES.map(([name, c]) => h("button", {
    class: "swatch", type: "button", title: name, "aria-label": name, "data-color": c, style: `background:${c}`,
    onclick: () => sendTargets({ mode: "color", on: true, color: c }, "color"),
  })));
  const hex = $("#hex");
  const commitHex = () => {
    const rgb = hexToRgb(hex.value);
    if (rgb) { sendTargets({ mode: "color", on: true, color: rgbToHex(rgb) }, "color"); rememberColor(rgbToHex(rgb)); }
    else { toast("Use a hex color like #FF8800.", true); render(); }
  };
  let enterNow = false;                       // (Enter commits, and the blur it causes fires "change" at once: that one is skipped)
  hex.addEventListener("keydown", e => { if (e.key === "Enter") { commitHex(); enterNow = true; hex.blur(); enterNow = false; } });
  hex.addEventListener("change", () => { if (!enterNow) commitHex(); });
  // The pipette: take a color from anywhere on the screen (a photo, a game, a wallpaper).
  const pipette = $("#eyedropper");
  if ("EyeDropper" in window) {
    pipette.hidden = false;
    pipette.addEventListener("click", async () => {
      let picked;
      try { picked = (await new EyeDropper().open()).sRGBHex; } catch { return; }   // (Esc: nothing picked)
      const rgb = hexToRgb(picked) || (String(picked).match(/\d+/g) || []).slice(0, 3).map(Number);
      if (rgb.length !== 3) return;
      const c = rgbToHex(rgb);
      sendTargets({ mode: "color", on: true, color: c }, "color");
      rememberColor(c);
    });
  }

  for (const r of document.querySelectorAll("#fx-speed, #native-speed, .pulse-range")) r.addEventListener("input", () => rangeText(r));
  for (const id of ["#fx-speed", "#fx-bar-speed"]) $(id).addEventListener("input", fxSpeedInput);
  $("#fx-bar-settings").addEventListener("click", toFxSettings);
  for (const box of document.querySelectorAll("[data-pulse]")) {      // (the same switch in Color and in Effects)
    $(".pulse-on", box).addEventListener("change", e => sendTargets({ pulse: e.target.checked ? PULSE_DEFAULT : 0 }, "pulse"));
    $(".pulse-range", box).addEventListener("input", e => sendTargets({ pulse: Number(e.target.value) }, "pulse"));
  }
  $("#fx-flow-on").addEventListener("change", async e => {
    const on = e.target.checked;
    if (await callDone("set_setting", "flow", on)) toast(on ? "Your animations now run from light to light. Light show → Arrange sets where each light is"
      : "Each light runs its own animation again");
    refresh(true);
  });
  $("#fx-screen-pick").addEventListener("change", async e => {   // saved right away; the list is asked for again
    await call("set_setting", "screen_display", e.target.value);
    S.displaysAt = 0;
    refresh(true);
  });
  $("#fx-screen-bars").addEventListener("change", async e => {   // saved right away
    await call("set_setting", "screen_bars", e.target.checked);
  });
  $("#fx-weather-form").addEventListener("submit", weatherSearch);
  $("#fx-appcolor-other").addEventListener("change", async e => { await call("set_setting", "app_color_other", e.target.value); refresh(true); });
  $("#fx-appcolor-pick").addEventListener("change", async e => { await call("set_setting", "app_color_pick", e.target.value); refresh(true); });
  $("#fx-follow-pick").addEventListener("change", e => { if (e.target.value) sendTargets({ follow: e.target.value }, "follow"); });
  $("#fx-c1").addEventListener("input", e => sendTargets({ color: e.target.value }, "c1"));
  $("#fx-c2").addEventListener("input", e => sendTargets({ color2: e.target.value }, "c2"));
  $("#fx-mine-own").addEventListener("click", () => { if (fxMineList(currentFxState()).length) setFxMine([]); });
  $("#fx-mine-mine").addEventListener("click", () => { if (fxMineList(currentFxState()).length < FX_MINE_MIN) startFxMine(); });
  $("#fx-mine-pick").addEventListener("change", e => { addFxMine(e.target.value); rememberColor(e.target.value); });
  $("#native-speed").addEventListener("input", e => { const d = nativeDevice(); if (d) send([d.id], { speed: Number(e.target.value) }, "nspeed", true); });
  $("#native-palette").addEventListener("change", e => {
    const d = nativeDevice();
    if (d) send([d.id], { palette: e.target.value === "" ? null : Number(e.target.value) }, "npal", true);
  });

  $("#presets-more").addEventListener("click", togglePresetsMenu);
  $("#presets-more").addEventListener("keydown", e => { if (e.key === "ArrowDown") { e.preventDefault(); if (!(actionMenu && actionMenu.anchor === $("#presets-more"))) togglePresetsMenu(); } });
  $("#save-preset").addEventListener("click", openSavePreset);
  document.addEventListener("visibilitychange", windowShownAgain);
  $("#from-code").addEventListener("click", openFromCode);
  $("#take-turns").addEventListener("click", openCycle);
  $("#from-picture").addEventListener("click", fromPicture);
  $("#hue-scenes").addEventListener("click", openHueScenes);
  $("#show-start").addEventListener("click", toggleShow);
  $("#show-lights-pick").addEventListener("click", openShowLights);
  $("#show-lights-add").addEventListener("click", addToShow);
  $("#show-calm-set").addEventListener("click", openShowQuiet);
  $("#show-strobe-where").addEventListener("click", () => findSetting("soft_flashes"));
  bindSlider($("#show-intensity"), "__intensity", v => {
    $("#show-int-val").textContent = `${v}%`;
    const running = runningShow();
    send(running.length ? running.map(d => d.id) : null, { speed: v }, "speed:show");
  }, 1);
  $("#show-strobe").addEventListener("change", async e => { await call("set_setting", "show_strobe", e.target.checked); refresh(true); });
  $("#show-calm").addEventListener("change", async e => { await call("set_setting", "show_calmer_night", e.target.checked); refresh(true); });
  $("#show-colors-music").addEventListener("click", () => { if (showSource() !== "music") setShowColors([]); });
  $("#show-colors-mine").addEventListener("click", () => {
    if (showSource() === "mine") return;
    if (showColors().length < SHOW_COLORS_MIN) startMyColors(); else setShowSource("mine");     // (the colors you picked before the cover are still there)
  });
  $("#show-colors-album").addEventListener("click", () => { if (showSource() !== "album") setShowSource("album"); });
  $("#show-colors-paste").addEventListener("click", pasteShowColors);
  $("#fx-mine-paste").addEventListener("click", pasteFxMine);
  $("#show-colors-pick").addEventListener("change", e => { addShowColor(e.target.value); rememberColor(e.target.value); });
  const listen = async value => {
    const r = await callRaw("set_show_input", value);
    if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
    S.mics = S.apps = null;
    S.micKey = S.appKey = "";
    S.appPending = false;
    refresh(true);
  };
  const micChosen = () => !!S.data.audio.source && !S.data.audio.app;
  $("#show-listen-pc").addEventListener("click", () => { if (S.data.audio.source || S.appPending) listen(""); });
  $("#show-listen-app").addEventListener("click", () => {
    if (S.data.audio.app || S.appPending) return;
    S.appPending = true;      // (the choice is made in the list: until then the show keeps listening as it did)
    S.apps = null;
    renderListen(S.data.audio);
  });
  $("#show-listen-mic").addEventListener("click", () => { if (!micChosen()) listen("default"); });
  $("#show-mic-pick").addEventListener("change", e => listen(e.target.value));
  $("#show-mic-pick").addEventListener("focus", () => { if (micChosen()) loadMics(); });   // (a microphone plugged in since)
  $("#show-app-pick").addEventListener("change", e => { if (e.target.value) listen(e.target.value); });
  $("#show-app-pick").addEventListener("focus", () => loadMics());   // (a program that started playing since)
  $("#show-auto").addEventListener("change", async e => {
    await call("set_setting", "auto_show", e.target.checked);
    if (e.target.checked) toast("The show starts by itself when music plays");
    refresh(true);
  });
  let syncTimer = 0;
  bindSlider($("#show-sync"), "__sync", v => {
    const ms = sliderToSync(v);
    $("#show-sync-val").textContent = syncRowText({ ms, auto: false }, S.data.audio || {});
    $("#show-sync").setAttribute("aria-valuetext", syncText(ms));
    clearTimeout(syncTimer);   // (sent once the slider rests for 80 ms, not once per pixel dragged)
    syncTimer = setTimeout(() => call("set_show_sync", ms), 80);
  });
  $("#show-sync-auto").addEventListener("click", async () => { await call("set_show_sync", null); refresh(true); });
  bindSetup();
  bindSearch();
  bindSetupFind();
  bindPresetFind();
  bindLookFind();
  bindKeys();
  $("#modal-cancel").addEventListener("click", closeModal);
  $("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });
  $("#modal-ok").addEventListener("click", async () => {
    if (!modalOk) return closeModal();
    const mine = modalSeq;
    $("#modal-ok").disabled = true;
    let res;
    try { res = await modalOk(); }
    catch { res = "That didn't work."; }
    finally { if (mine === modalSeq) $("#modal-ok").disabled = false; }
    if (mine !== modalSeq) return;                         // (the window was closed, or another one opened, while it ran)
    if (res === true) closeModal();
    else { $("#modal-error").textContent = res || "That didn't work."; $("#modal-error").hidden = false; }
  });
  document.addEventListener("keydown", e => {
    trapFocus(e);
    if (e.key !== "Escape") return;
    if (!$("#modal").hidden) closeModal();
    else if (S.wiz && S.wiz.open) finishWizard();         // (the same as "Skip the tour")
    else if (S.arrange) { S.arrange = false; renderStage(); }
    else if (S.sheetOpen) closeSheet();
  });
}

/* ===== quick search ===== */
/* Ctrl+K (or the Search button): a small box over the page. Type a few letters, pick a preset, light,
   effect, place or action, press Enter. */

/** What a click on a preset's card does: switch it on, and offer Undo. */
async function applyPreset(p) {
  if (!visible().length) return noLights();
  const done = await callDone("apply_preset", p.name);
  S.quietUntil = 0; refresh(true);
  if (done) undoable(`${p.name} is on`);
}

const QS = { open: false, items: [], shown: [], active: 0, from: null, root: null, input: null, list: null, empty: null };
const QS_KINDS = ["Action", "Preset", "Light", "Effect", "Page", "Action", "Setting"];   // (what a row says it is; the numbers are also the order ties keep)

/** Everything the box can run right now, in group order: actions, presets, lights, effects, places. */
function searchItems() {
  const d = S.data;
  if (!d) return [];
  const items = [];
  const add = (kind, name, run, words) => { const it = { kind, name, run, words, id: "qs-opt-" + items.length }; items.push(it); return it; };
  const anyOn = visible().some(x => x.state.on && x.online);
  add(0, "All lights on", () => visible().length ? send(null, { on: true }, "on:all") : noLights());
  add(0, "All lights off", () => { if (!visible().length) noLights(); else if (anyOn) toggleStrip("__all"); else toast("Your lights are already off"); });
  add(0, "Sleep timer", openSleepTimer, "bedtime night fall asleep timer switch off lights fade");
  add(0, "Presets in turn", openCycle);
  if (d.cycle) add(0, "Stop presets in turn", stopCycle);
  add(0, "Start a focus timer", openFocus, "pomodoro work study break concentrate timer");
  if (d.focus) add(0, "Stop the focus timer", stopFocus);
  add(0, "Countdown", openCountdown, "kitchen timer tea pizza oven laundry minutes alarm egg cooking");
  const timers = (d.countdown && d.countdown.items) || [];
  if (timers.some(c => c.state === "ringing")) add(0, "Done: stop the countdown ringing", () => doneCountdown());
  if (timers.some(c => c.state === "running")) add(0, "Stop the countdown", () => stopCountdown(null, ""));
  add(0, "I'm busy", () => sayBusy(null), "busy do not disturb door light red meeting work focus office home");
  add(0, "Busy for 30 minutes", () => sayBusy(30), "busy do not disturb door light red meeting work");
  add(0, "Busy for an hour", () => sayBusy(60), "busy do not disturb door light red meeting work");
  add(0, "I'm free", sayFree, "free not busy available door light green");
  add(0, "Breathe with your lights", openBreathe, "breathe breathing calm relax box 4-7-8 478 meditation exercise anxiety");
  if (d.breathe && d.breathe.phase !== "done") add(0, "Stop the breathing exercise", stopBreathe);
  if (d.autoPaused) add(0, "Resume automatic looks", resumeAutomatic);
  else {
    add(0, "Pause automatic looks for an hour", () => pauseAutomatic(60));
    add(0, "Pause automatic looks until tomorrow", () => pauseAutomatic("tomorrow"));
  }
  if (d.wallpaper) add(0, "Stop following my wallpaper", stopWallpaperFollow);
  add(0, "Colors from a picture", fromPicture);
  add(0, "Add a preset from a code", openFromCode);
  add(0, "Colors from my wallpaper", fromWallpaper);
  add(0, runningShow().length ? "Stop the light show" : "Start the light show", () => $("#show-start").click());
  // (the window can't ask the app whether there is something to undo: it knows what it just offered Undo for)
  if (d.canUndo === undefined ? S.undoReady : d.canUndo) add(0, "Undo", undoNow);
  if ((d.history || {}).redo && d.history.redo.length) add(0, "Redo", redoNow);
  if (undoHistory().steps.length || undoHistory().redo.length) add(0, "Undo history", openChanges, "steps back earlier changes undone redo list");
  for (const g of d.groups || []) {       // (only found when you type: 24 more lines would crowd the first view)
    if (!myGroupIds(g).length) continue;
    add(0, `${g.name} on`, () => switchMyGroup(g.name, true)).quiet = true;
    add(0, `${g.name} off`, () => switchMyGroup(g.name, false)).quiet = true;
  }
  if (visible().length > 1) {
    const here = S.sheetOpen && S.selected && S.selected.length === 1 ? byId(S.selected[0]) : null;
    if (here) add(0, "Copy this look to other lights", () => openUseLook(here.id), "use this look on other lights copy same look apply color effect");
    for (const l of visible()) add(0, `Copy the look of ${l.name} to other lights`, () => openUseLook(l.id), "use the look of on other lights copy same apply").quiet = true;   // (found when you type)
  }
  add(0, "Why did my lights change?", openChanges, "last changes log history what changed by itself automatic schedule who did it cause");
  add(0, "What's switched on", openAutomatic, "automatic things on list by itself schedules looks timers pulses hotkeys what is on why forgot overview");
  add(0, "Report a problem", openReport);
  add(0, "Keyboard shortcuts", openKeys, "keys hotkeys help list ?");
  for (const p of d.presets || []) add(1, p.name, () => applyPreset(p));
  const brands = new Map((d.drivers || []).map(x => [x.kind, x.title]));
  for (const l of visible()) add(2, l.name, () => selectStrip(l.id, false), brands.get(l.kind));      // (a light is also found by its brand)
  for (const e of (d.effects || []).filter(e => e.group !== "timer" && (e.id !== PAINT_ID || visible().some(l => l.keys)))) add(3, e.name, () => {   // (the breathing look only runs from its exercise; My keyboard only with a keyboard)
    if (!visible().length) return noLights();
    S.selected = null;                                  // (every light, as with all lights chosen in Color & effects)
    sendTargets({ mode: "effect", on: true, effect: e.id }, "fx");
    toast(e.id === PAINT_ID ? `${e.name} is on` : `${e.name} is on for all lights`);
  });
  for (const [name, page] of [["Home", "home"], ["Presets", "presets"], ["Light show", "show"], ["Setup", "setup"]]) {
    add(4, name, () => go(page));
  }
  for (const [name, id] of [["Setup: Lights", "set-lights"], ["Setup: Add a light", "add-section"], ["Setup: PC lighting", "set-pc"],
    ["Setup: Games", "set-games"], ["Setup: Automatic", "set-automatic"],
    ["Setup: Schedule", "set-schedule"], ["Setup: Phone remote", "set-phone"], ["Setup: Backups", "set-backups"],
    ["Setup: Keyboard", "set-keyboard"], ["Setup: App", "set-app"]]) {
    add(4, name, () => id.startsWith("set-") ? showNew("setup:" + id.slice(4)) : id === "add-section" ? addByAddress() : goToSection(id),
      id === "add-section" ? [...brands.values(), "brand bulb lamp strip panel ip address connect find new"].join(" ")
        : id === "set-pc" ? "openrgb razer chroma synapse steelseries gg ram memory fan fans cooler motherboard graphics card gpu mouse headset" : undefined);
  }
  // (settings: each is found by its name or the words people type for it, and the window jumps to its row)
  for (const s of Commands.SETTINGS) if (!s.setup) Object.assign(add(6, s.name, () => findSetting(s.go), s.words), { tag: s.where, tech: s.tech });
  return items;
}

/* ---- commands: what you type, read as an instruction (commands.js) ---- */

/** What the command reader needs to know right now: the names it can match and what is running. */
function commandContext() {
  const d = S.data, last = (d.settings || {}).focus_last || {};
  return {
    presets: (d.presets || []).map(p => p.name),
    groups: (d.groups || []).filter(g => myGroupIds(g).length).map(g => ({ name: g.name })),
    lights: visible().map(l => ({ id: l.id, name: l.name, group: l.group === "pc" ? "pc" : "room" })),
    effects: (d.effects || []).filter(e => e.group !== "timer" && (e.id !== PAINT_ID || visible().some(l => l.keys))).map(e => ({ id: e.id, name: e.name, group: e.group })),
    anyOn: visible().some(l => l.state.on && l.online),
    showOn: runningShow().length > 0,
    focus: { lastWork: last.work, lastRest: last.rest },
  };
}

/** The top results for what is typed when it reads as an instruction, or starts one (none when it doesn't). */
function commandItems(query) {
  if (!query.trim() || typeof Commands === "undefined" || !S.data) return [];
  return Commands.offer(query, Commands.parse(query, commandContext()), commandContext()).map((c, i) =>
    ({ kind: 5, name: c.label, tag: c.action.type !== "later" ? "" : c.action.problem ? "Not possible" : "Schedule",
      id: "qs-cmd-" + i, run: () => runCommand(c.action, c.label) }));
}

/** The lights a command names, as they are now. With no light named: the ones that are on (all of them, when asked and none is).
    Only a command that names one light reaches a light you leave alone; a group, "every light" or a place skips it. */
function commandIds(target, orAll) {
  if (target.kind === "light") { const d = byId(target.id); return d && !d.hidden ? [d.id] : []; }
  if (target.kind === "group") { const g = myGroup(target.name); return g ? unlocked(myGroupIds(g)) : []; }
  if (target.kind === "scope") return unlocked(groupIds(target.scope));
  const free = unlocked(visible().map(d => d.id));
  const on = free.filter(id => { const d = byId(id); return d.online && d.state.on; });
  return on.length || !orAll ? on : free;
}

/** Change lights now and wait for the app (the commands go one after the other, not through the slider's throttle).
    named: the command names one light itself, so it changes even when you leave that light alone. */
async function applyNow(ids, patch, named = false) {
  for (const id of (ids || visible().map(d => d.id))) { const d = byId(id); if (d && (named || !isLocked(id))) Object.assign(d.state, patch); }
  S.quietUntil = Date.now() + 900;
  render();
  const r = await callRaw("update", ids, patch, named);
  S.quietUntil = 0;
  refresh(true);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return false; }
  return true;
}

/** Carry out what commands.js described. `label` is what the result said: it is also the confirmation. */
async function runCommand(a, label) {
  const last = (S.data.settings || {}).focus_last || {};
  const none = () => visible().length ? toast("There are no lights there right now") : noLights();
  switch (a.type) {
    case "color": {
      const ids = commandIds(a.target, true);
      if (!ids.length) return none();
      const hex = a.hex || rgbToHex(kelvinToRgb(a.kelvin));
      if (await applyNow(ids, { mode: "color", on: true, color: hex }, a.target.kind === "light")) undoable(label);
      return;
    }
    case "effect": {
      const ids = commandIds(a.target, true);
      if (!ids.length) return none();
      if (await applyNow(ids, { mode: "effect", on: true, effect: a.effect }, a.target.kind === "light")) undoable(label);
      return;
    }
    case "brightness": {
      const ids = commandIds(a.target, false);
      if (!ids.length) return a.target.kind === "every" && visible().length ? toast("Your lights are off") : none();
      if (await applyNow(ids, a.target.kind === "every" ? { brightness: a.value } : { brightness: a.value, on: true }, a.target.kind === "light")) toast(label);
      return;
    }
    case "relative": {
      const ids = commandIds(a.target, false);
      if (!ids.length) return a.target.kind === "every" && visible().length ? toast("Your lights are off") : none();
      if (a.target.kind === "every") {
        const done = await callDone("nudge_brightness", a.delta);
        refresh(true);
        return done ? toast(label) : undefined;
      }
      await Promise.all(ids.map(id => applyNow([id], { brightness: clamp(byId(id).state.brightness + a.delta, 1, 100) }, a.target.kind === "light")));
      return toast(label);
    }
    case "power": {
      const t = a.target;
      if (t.kind === "group") return switchMyGroup(t.name, a.on);
      if (t.kind === "every") {
        const all = unlocked(visible().map(d => d.id));      // (every light, but the ones you leave alone)
        if (!visible().length) return noLights();
        if (!all.length) return toast("Every light is left alone");
        if (!a.on && !commandIds(t, false).length) return toast("Your lights are already off");
        if (!await applyNow(all, { on: a.on })) return;
        return a.on || all.length < 2 ? toast(label) : undoable("All lights are off");
      }
      const all = commandIds(t, true);
      if (!all.length) return none();
      if (!await applyNow(all, { on: a.on }, t.kind === "light")) return;
      return !a.on && all.length > 1 ? undoable(label) : toast(label);
    }
    case "show": {
      const running = runningShow().length > 0;
      if (a.want === "on" && running) return toast("The light show is already on");
      if (a.want === "off" && !running) return toast("The light show isn't on");
      return $("#show-start").click();
    }
    case "sleep": {
      if (!visible().length) return noLights();
      const r = await callRaw("start_sleep_timer", a.minutes);
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't start the timer", true);
      refresh(true);
      return toast(`Your lights fade out and switch off in ${Commands.minutesText(a.minutes)}`);
    }
    case "sleepStop": {
      if (!S.data.sleep) return toast("No sleep timer is running");
      const done = await callDone("cancel_sleep_timer"); refresh(true);
      return done ? toast("Sleep timer cancelled: your lights stay as they are") : undefined;
    }
    case "focus": {
      if (!visible().length) return noLights();
      const rest = a.rest !== null ? a.rest : [5, 10, 15].includes(last.rest) ? last.rest : 5;
      const have = new Set((S.data.presets || []).map(p => p.name));
      const wanted = last.look !== undefined ? last.look : have.has("Focus") ? "Focus" : "";
      const r = await callRaw("start_focus", a.work, rest, last.rounds || 4, have.has(wanted) ? wanted : "");
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't start", true);
      refresh(true);
      return toast(`Focus timer started: ${a.work} minutes of work, then a break`);
    }
    case "focusStop":
      return S.data.focus ? stopFocus() : toast("No focus timer is running");
    case "breathe": {
      if (!visible().length) return noLights();
      const b = (S.data.settings || {}).breathe_last || {};
      const pattern = a.pattern || b.pattern || "calm", minutes = a.minutes || b.minutes || 3;
      const r = await callRaw("start_breathe", pattern, minutes, b.color || "", b.group || "");
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't start", true);
      refresh(true);
      return toast(`Breathing exercise started: ${plainMinutes(minutes)}`);
    }
    case "countdown": {
      const r = await callRaw("start_countdown", a.minutes, a.label || "");
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't start the countdown", true);
      refresh(true);
      return toast(`Countdown started: ${a.label ? a.label + ", " : ""}${Commands.minutesText(a.minutes)}`);
    }
    case "later": {
      if (a.problem) return toast(a.problem, true);        // (the row said why it can't be done)
      const r = await callRaw("schedule_once", a.when, a.schedule, a.lights || "all");
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't schedule that", true);
      S.settingsSig = "";                                  // (Setup -> Schedule shows it as a once entry)
      refresh(true);
      const entry = r.result.entry;
      return toast(a.done, false, { label: "Undo", run: async () => {
        const u = await callRaw("unschedule_once", entry);
        S.settingsSig = "";
        refresh(true);
        toast(u && u.ok !== false ? "Schedule removed" : (u && u.error) || "Couldn't remove it", !(u && u.ok !== false));
      } });
    }
    case "busy":
      return sayBusy(a.minutes);
    case "free":
      return sayFree();
    case "countdownStop": {
      const items = (S.data.countdown && S.data.countdown.items) || [];
      if (!items.length) return toast("No countdown is running");
      if (items.some(c => c.state === "ringing")) { await callDone("done_countdown", null); refresh(true); return; }
      const done = await callDone("stop_countdown", null); refresh(true);
      return done ? toast("Countdown stopped") : undefined;
    }
    case "breatheStop":
      return S.data.breathe && S.data.breathe.phase !== "done" ? stopBreathe() : toast("No breathing exercise is running");
    case "nextPreset": {
      const r = await callRaw("next_preset");
      if (!r || r.ok === false) return toast((r && r.error) || "Couldn't change the preset", true);
      refresh(true);
      return undoable(label);
    }
    case "pause":
      return pauseAutomatic(a.minutes);
    case "resume":
      return S.data.autoPaused ? resumeAutomatic() : toast("Automatic looks aren't paused");
  }
}

/** One of your groups on or off from the search box (off offers Undo, like the power button). */
async function switchMyGroup(name, on) {
  const r = await callRaw("group_power", name, on);
  S.quietUntil = 0; refresh(true);
  if (!r || r.ok === false) { toast((r && r.error) || "Something went wrong", true); return; }
  on ? toast(`${name} is on`) : undoable(`${name} is off`);
}

/** Setup, scrolled to one section (the sections that have no "set-" name). */
function goToSection(id) {
  showSetupSection(id);                                    // (its tab first: a section of another tab is hidden)
  go("setup");
  setTimeout(() => { const s = showSetupSection(id); if (s) s.scrollIntoView({ block: "start", behavior: smoothScroll() }); }, 60);
}

/* ---- settings: a jump to the row, with a short highlight ---- */

/** What a jump landed on shows for a moment (style.css: .is-found). */
function foundFlash(el) {
  el.classList.remove("is-found");
  void el.offsetWidth;                                    // (so a second jump to the same row starts the highlight again)
  el.classList.add("is-found");
  setTimeout(() => el.classList.remove("is-found"), 1900);
}

/** Scroll to it, put the keyboard focus on its control (or on it) and highlight it. */
function landOn(el, control) {
  if (!el) return false;
  // (a setting folded away on Setup opens first; a button that is on the row itself, like Pair, needs nothing opened)
  if (el.closest("#settings-body") && typeof unfoldTo === "function") unfoldTo(control && !control.closest("details") && el.contains(control) ? control : el);
  el.scrollIntoView({ block: "center", behavior: smoothScroll() });
  const focus = control || (typeof gameFocus === "function" && gameFocus(el)) || (el.matches("input, select, button, textarea, [tabindex]") ? el
    : el.querySelector("input:not([type=hidden]):not(:disabled), select:not(:disabled), button:not(:disabled), textarea:not(:disabled)"));
  if (focus) focus.focus({ preventScroll: true });
  foundFlash(el);
  return true;
}

/** The look's own setting when its look is the one chosen (the town, the black bars), else the look's card to pick it. */
const FX_SETTING = { weather: "#fx-weather-town", screen: "#fx-screen-bars", app_color: "#fx-appcolor-other", follow: "#fx-follow-pick" };
function jumpToEffect(id) {
  $("#all-color").click();
  S.fxQuery = ""; $("#fx-find-input").value = ""; if (S.data) syncLookFind();       // (a filter that hides the look goes)
  switchTab("effects");
  setTimeout(() => {
    const own = FX_SETTING[id] && $(FX_SETTING[id]);
    if (own && !own.closest("[hidden]")) landOn(own.closest(".field-row") || own, own);
    else {
      const card = document.querySelector(`#fx-grid [data-fx="${id}"]:not([data-fxgroup="used"])`);
      if (card && card.hidden) toast("Open Color & effects for one light to pick this look");     // (a look that is for one light at a time: "Same as another light")
      else landOn(card);
    }
  }, 140);
}

const KEYBOARD_ONLY = ["paint-keys", "lock-keys", "signal-keys", "volume-keys", "timer-keys", "game-keys"];

/** Where a setting found by Ctrl+K lives (the "go" of commands.js's SETTINGS). */
function findSetting(where) {
  S.findKey = null;
  if (typeof SETUP_SAME_ROW !== "undefined") where = SETUP_SAME_ROW[where] || where;     // (setup.js: two settings, one row)
  if (where === "command-line") return openCommandLine();   // (its own window)
  if (where === "pulse") {                                 // (Color & effects for all lights, at the "Pulse with the music" switch)
    $("#all-color").click();
    switchTab("effects");
    return setTimeout(() => { let sw = document.querySelector("#tab-effects .pulse-on");
      if (sw && sw.closest("[data-pulse]").hidden) { switchTab("color"); sw = document.querySelector("#tab-color .pulse-on"); } if (sw) landOn(sw.closest("label") || sw, sw); }, 140);
  }
  if (where.startsWith("fx:")) return jumpToEffect(where.slice(3));
  if (S.sheetOpen) closeSheet();                           // (a page opens under the panel: the panel goes first)
  if (where === "paste-colors") {                          // (the Paste colors window for the light show's colors, open at once)
    go("show");
    return pasteShowColors();
  }
  if (where === "shortcut") {                              // (the button is in a preset's menu: open the first preset's)
    go("presets");
    const first = (S.data.presets || [])[0];
    if (first) setTimeout(() => openPresetMenu(first), 100);
    return;
  }
  if (where.startsWith("show:")) {
    go("show");
    setTimeout(() => {
      const list = [...document.querySelectorAll(where.slice(5))].filter(el => !el.closest("[hidden]") && !el.hidden);
      if (list[0]) { if (typeof unfoldTo === "function") unfoldTo(list[0]); landOn(list[0].closest(".show-row, .control") || list[0], list[0].disabled ? null : list[0]); }      // (a setting folded away in the Settings card opens first)
    }, 120);
    return;
  }
  S.findKey = where;                                       // (the page may be drawn again while it shows: setup.js puts the highlight and focus back)
  setTimeout(() => { if (S.findKey === where) S.findKey = null; }, 2200);
  go("setup");
  setTimeout(() => {
    const at = key => document.querySelector(`#settings-body [data-find="${key}"]`);
    const row = at(where) || (where === "set-hubs" ? at("add-section") : null)        // (no bridge yet: where you add one)
      || (KEYBOARD_ONLY.includes(where) ? at("no-keyboard") : null);                  // (no keyboard to color: the line that says what one adds)
    if (!landOn(row)) toast("That setting isn't shown on this PC");
  }, 80);
}

/** Setup was drawn again just after a jump: the row it jumped to is new, so it gets its highlight and the focus again (no scrolling). */
function refindSetting(body) {
  if (!S.findKey) return;
  const row = body.querySelector(`[data-find="${S.findKey}"]`);
  if (!row) return;
  const control = (typeof gameFocus === "function" && gameFocus(row)) || (row.matches("input, select, button, textarea, [tabindex]") ? row
    : row.querySelector("input:not([type=hidden]):not(:disabled), select:not(:disabled), button:not(:disabled), textarea:not(:disabled)"));
  if (control && !body.contains(document.activeElement)) control.focus({ preventScroll: true });
  foundFlash(row);
}

/** What the empty box shows: the presets used last, a few things to do and a few places, each under its heading. */
function searchGroups(items) {
  const d = S.data;
  const named = (kind, names) => names.map(n => items.find(i => i.kind === kind && !i.quiet && i.name === n)).filter(Boolean);
  const all = (d.presets || []).map(p => p.name);
  const used = [...new Set((d.settings || {}).recent_presets || [])].filter(n => all.includes(n));
  const anyOn = visible().some(x => x.state.on && x.online);
  // (the fifth thing to do: what is going on and can be stopped, else the focus timer)
  const extra = named(0, ["Done: stop the countdown ringing", "Stop the countdown", "Resume automatic looks", "Stop the focus timer",
    "Stop the breathing exercise", "Stop presets in turn", "Start a focus timer"])[0];
  const here = { home: "Home", presets: "Presets", show: "Light show", setup: "Setup" }[S.page];
  return [
    { title: used.length ? "Recent presets" : "Presets", items: named(1, (used.length ? used : all).slice(0, 4)) },
    { title: "Do", items: [...named(0, [anyOn ? "All lights off" : "All lights on", runningShow().length ? "Stop the light show" : "Start the light show",
      "Sleep timer", "Undo"]), ...(extra ? [extra] : [])].slice(0, 5) },
    { title: "Go to", items: named(4, ["Home", "Presets", "Light show", "Setup", "Setup: Add a light", "Setup: Schedule"].filter(n => n !== here)).slice(0, 5) },
  ].filter(g => g.items.length);
}

/** Names that start with the letters first, then names with a word that does, then names that contain them. */
function searchMatches(items, query) {
  const q = query.trim().toLowerCase();
  if (!q) return searchGroups(items).flatMap(g => g.items);
  const rank = name => {
    const n = name.toLowerCase();
    if (n.startsWith(q)) return 0;
    if (n.split(/[^a-z0-9]+/).some(w => w.startsWith(q))) return 1;
    return n.includes(q) ? 2 : -1;
  };
  // (a name that doesn't say it, but its extra words do: after every name match, the ones about lights before the
  //  ones about keys and the command line, and no more than a few; a light comes before "Copy the look of" that light)
  const ranked = items.map((it, i) => { const r = rank(it.name); return { it, i, r: r >= 0 || !it.words ? r : Commands.wordsRank(q, it.name, it.words) }; })
    .filter(x => x.r >= 0).sort((a, b) => Math.min(a.r, 4) - Math.min(b.r, 4) || (a.r > 3 && b.r > 3 ? !!a.it.tech - !!b.it.tech : 0)
      || a.r - b.r || !!a.it.quiet - !!b.it.quiet || a.it.kind - b.it.kind || a.i - b.i);
  for (const x of ranked) x.it.why = x.r > 3 ? Commands.hiddenWord(q, x.it.name, x.it.words) : "";
  let wordsOnly = 0;
  return ranked.filter(x => x.r < 3 || ++wordsOnly <= 8).map(x => x.it);
}

function buildSearch() {
  const input = h("input", {
    class: "qs-input", type: "text", role: "combobox", autocomplete: "off", spellcheck: "false",
    placeholder: "Search, or say what to do: desk red, storm, sleep 30…", "aria-label": "Search",
    "aria-expanded": "true", "aria-controls": "qs-list", "aria-autocomplete": "list", "aria-activedescendant": "",
  });
  const list = h("ul", { class: "qs-list", id: "qs-list", role: "listbox", "aria-label": "Results" });
  const empty = h("p", { class: "qs-empty muted", role: "status", text: "Nothing matches that", hidden: "" });
  const root = h("div", { class: "qs", id: "qs", hidden: "" },
    h("div", { class: "qs-box", role: "dialog", "aria-modal": "true", "aria-label": "Search" }, input, list, empty));
  document.body.append(root);
  QS.root = root; QS.input = input; QS.list = list; QS.empty = empty;
  input.addEventListener("input", () => { QS.active = 0; renderSearch(); });
  root.addEventListener("mousedown", e => {
    if (e.target === root) closeSearch();                 // (a click on the dimmed page closes it)
    else if (e.target !== input) e.preventDefault();      // (clicking a row keeps the focus in the box)
  });
  list.addEventListener("click", e => {
    const row = e.target.closest(".qs-row");
    if (row) runSearch(QS.shown.find(i => i.id === row.id));
  });
  list.addEventListener("mousemove", e => {
    const row = e.target.closest(".qs-row");
    const at = row ? QS.shown.findIndex(i => i.id === row.id) : -1;
    if (at >= 0 && at !== QS.active) { QS.active = at; markSearch(false); }
  });
  root.addEventListener("keydown", e => {
    if (e.isComposing) return;
    const n = QS.shown.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (n) { QS.active = (QS.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n; markSearch(true); }
    } else if (e.key === "Enter") { e.preventDefault(); runSearch(QS.shown[QS.active]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSearch(); }
    else if (e.key === "Tab") e.preventDefault();         // (the box is only the field: focus stays in it)
  });
}

function renderSearch() {
  QS.items = searchItems();
  // (a preset with exactly that name first, then what the words say to do, then the normal matches)
  const commands = commandItems(QS.input.value), said = new Set(commands.map(c => c.name.toLowerCase()));
  const typed = QS.input.value.trim().toLowerCase();
  const matches = searchMatches(QS.items, QS.input.value).filter(it => !said.has(it.name.toLowerCase()));
  const exact = matches.filter(it => it.kind === 1 && it.name.toLowerCase() === typed);
  // ("preset", or the start of it: the presets themselves, the ones used last first)
  if (typed.length >= 3 && "presets".startsWith(typed)) {
    const names = quickOrder(QS.items.filter(i => i.kind === 1), (S.data.settings || {}).recent_presets).slice(0, 3);
    exact.push(...names.map(n => QS.items.find(i => i.kind === 1 && i.name === n)).filter(it => !exact.includes(it)));
  }
  QS.shown = [...exact, ...commands, ...matches.filter(it => !exact.includes(it))];
  QS.active = Math.min(QS.active, Math.max(0, QS.shown.length - 1));
  const row = it => h("li", { class: "qs-row", id: it.id, role: "option", "aria-selected": "false" },
    h("span", { class: "qs-name", text: it.name }), it.why && h("span", { class: "qs-why", text: `for “${it.why}”` }),
    h("span", { class: "qs-kind", text: it.tag || QS_KINDS[it.kind] }));
  // (the empty box in groups with a heading each, which the arrows pass by; what you type gives one ranked list)
  fill(QS.list, typed ? QS.shown.map(row) : searchGroups(QS.items).map((g, i) =>
    h("li", { class: "qs-group", role: "group", "aria-labelledby": "qs-head-" + i },
      h("div", { class: "qs-head", id: "qs-head-" + i, role: "presentation", text: g.title }),
      h("ul", { role: "presentation" }, g.items.map(row)))));
  QS.empty.hidden = QS.shown.length > 0;
  QS.input.setAttribute("aria-expanded", String(QS.shown.length > 0));
  markSearch(true);
}

/** Highlight the chosen row (and keep it in view when the keys moved it). */
function markSearch(scroll) {
  const cur = QS.shown[QS.active];
  for (const row of QS.list.querySelectorAll(".qs-row")) {
    const on = !!cur && row.id === cur.id;
    row.setAttribute("aria-selected", String(on));
    if (!on || !scroll) continue;
    // (the first row of a group brings its heading into view too)
    const rows = row.parentElement;
    if (rows !== QS.list && rows.children[0] === row) rows.parentElement.scrollIntoView({ block: "nearest" });
    row.scrollIntoView({ block: "nearest" });
  }
  QS.input.setAttribute("aria-activedescendant", cur ? cur.id : "");
}

function openSearch() {
  if (QS.open || !S.data) return;
  if (!QS.root) buildSearch();
  if (typeof closeActionMenu === "function") closeActionMenu(true);       // (first: the focus comes back to the button of the menu)
  QS.from = document.activeElement;
  QS.open = true; QS.active = 0;
  QS.input.value = "";
  QS.root.hidden = false;
  renderSearch();
  QS.input.focus();
}

function closeSearch() {
  if (!QS.open) return;
  QS.open = false;
  QS.root.hidden = true;
  const back = QS.from;
  QS.from = null;
  if (back && back.isConnected && typeof back.focus === "function") back.focus();
}

function runSearch(item) {
  if (!item) return;
  closeSearch();                                          // (first, so a window the action opens gets the focus)
  item.run();
}

function bindSearch() {
  $("#search-open").addEventListener("click", openSearch);
  document.addEventListener("keydown", e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== "k") return;
    e.preventDefault();                                   // (the browser's own Ctrl+K stays out of it)
    if (QS.open) closeSearch();
    else if ($("#modal").hidden && !(S.wiz && S.wiz.open)) openSearch();
  }, true);
}
/* ===== end of quick search ===== */

/* ===== find a setting (the field in Setup's header) ===== */
/* The same settings and the same ranking as Ctrl+K (Commands.SETTINGS, searchMatches), but settings only, at most
   eight, in a short list under the field. Enter or a click jumps there with findSetting. */

const SETUP_FIND_MAX = 8;
const SF = { shown: [], active: 0, open: false };

/** The settings a typed text finds, best first (nothing for an empty field). */
function setupFindMatches(query) {
  if (!String(query || "").trim()) return [];
  const items = Commands.SETTINGS.map(s => ({ name: s.name, words: s.words, kind: 6, tag: s.where, go: s.go, tech: s.tech }));
  return searchMatches(items, query).slice(0, SETUP_FIND_MAX);
}

function renderSetupFind() {
  const input = $("#setup-find-input"), pop = $("#setup-find-pop"), list = $("#setup-find-list"), empty = $("#setup-find-empty");
  SF.shown = setupFindMatches(input.value);
  SF.open = SF.open && input.value.trim() !== "";
  SF.active = clamp(SF.active, 0, Math.max(0, SF.shown.length - 1));
  fill(list, SF.shown.map((it, i) => h("li", { class: "qs-row", id: "setup-find-" + i, role: "option", "aria-selected": "false" },
    h("span", { class: "qs-name", text: it.name }), h("span", { class: "qs-kind", text: it.tag }))));
  list.hidden = SF.shown.length === 0;
  empty.hidden = SF.shown.length > 0;
  pop.hidden = !SF.open;
  input.setAttribute("aria-expanded", String(SF.open));
  markSetupFind(true);
}

/** Highlight the chosen row (kept in view when the keys moved it) and tell the field which one it is. */
function markSetupFind(scroll) {
  const input = $("#setup-find-input");
  const cur = SF.open ? SF.shown[SF.active] : null;
  [...$("#setup-find-list").children].forEach((row, i) => {
    const on = !!cur && i === SF.active;
    row.setAttribute("aria-selected", String(on));
    if (on && scroll) row.scrollIntoView({ block: "nearest" });
  });
  input.setAttribute("aria-activedescendant", cur ? "setup-find-" + SF.active : "");
}

function clearSetupFind() {
  $("#setup-find-input").value = "";
  SF.open = false; SF.active = 0;
  renderSetupFind();
}

function runSetupFind(item) {
  if (!item) return;
  clearSetupFind();
  findSetting(item.go);                                   // (switches the tab, unfolds the row and highlights it)
}

function bindSetupFind() {
  const input = $("#setup-find-input"), box = $("#setup-find"), list = $("#setup-find-list");
  input.addEventListener("input", () => { SF.active = 0; SF.open = true; renderSetupFind(); });
  input.addEventListener("focus", () => { if (input.value.trim()) { SF.open = true; renderSetupFind(); } });
  input.addEventListener("keydown", e => {
    if (e.isComposing) return;
    const n = SF.shown.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!input.value.trim()) return;
      e.preventDefault();
      if (!SF.open) { SF.open = true; renderSetupFind(); return; }
      if (n) { SF.active = (SF.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n; markSetupFind(true); }
    } else if (e.key === "Enter") {
      if (SF.open && n) { e.preventDefault(); runSetupFind(SF.shown[SF.active]); }
    } else if (e.key === "Escape") {
      if (SF.open) { e.preventDefault(); e.stopPropagation(); SF.open = false; renderSetupFind(); }          // (first Esc closes the list)
      else if (input.value) { e.preventDefault(); e.stopPropagation(); clearSetupFind(); }                   // (the second clears the field)
    }
  });
  list.addEventListener("mousedown", e => e.preventDefault());                       // (a click on a row keeps the focus in the field)
  list.addEventListener("click", e => {
    const row = e.target.closest(".qs-row");
    if (row) runSetupFind(SF.shown[[...list.children].indexOf(row)]);
  });
  list.addEventListener("mousemove", e => {
    const row = e.target.closest(".qs-row");
    const at = row ? [...list.children].indexOf(row) : -1;
    if (at >= 0 && at !== SF.active) { SF.active = at; markSetupFind(false); }
  });
  document.addEventListener("mousedown", e => {                                      // (a click outside closes the list)
    if (SF.open && !box.contains(e.target)) { SF.open = false; renderSetupFind(); }
  });
  box.addEventListener("focusout", e => {                                            // (so does Tab to something else)
    if (SF.open && e.relatedTarget && !box.contains(e.relatedTarget)) { SF.open = false; renderSetupFind(); }
  });
}
/* ===== end of find a setting ===== */

/* ===== keys in the window ===== */
/* With the window in front and no text field in use: 1-9 a preset, L all on or off, S the light
   show, + and - brightness, N the sleep timer, Z undo (Shift+Z redo), H the history, ? the list of keys. */

const WINDOW_KEYS = [
  ["Ctrl+K", "Search presets, lights, effects and settings, or say what to do"],
  ["1 – 9", "Your first nine presets (each one's number is in its menu)"],
  ["L", "All lights on or off"],
  ["S", "Start or stop the light show"],
  ["+  −", "Every light that is on brighter or darker"],
  ["N", "Sleep timer"],
  ["Z", "Undo (again: one step further back)"],
  ["Shift+Z", "Redo"],
  ["H", "What changed, and the way back"],
  ["Ctrl+=  Ctrl+−  Ctrl+0", "Text and control size: bigger, smaller, back to 100%"],
  ["Esc", "Close a window or the color panel"],
  ["?", "This list"],
];
/** The keys that work from any program as they are set now (Setup → Keyboard → Change keys), as
    [key, what it does] pairs. Presets 1 to 9 on one shared start ("Ctrl+Alt+Shift+" and 1 to 9) are one line. */
function anywhereKeys() {
  const keys = (S.data && S.data.hotkeyKeys) || [];
  const spots = keys.filter(k => /^preset_\d$/.test(k.id));
  const shared = spots.length === 9 && spots.every(k => k.key.slice(0, -1) === spots[0].key.slice(0, -1)
    && k.key.slice(-1) === k.id.slice(-1));
  return keys.filter(k => !shared || !/^preset_\d$/.test(k.id)).map(k => [k.key, k.label])
    .concat(shared ? [[spots[0].key.slice(0, -1) + "1 – 9", "Your first nine presets"]] : []);
}

/** The key that switches a preset on from any program, if it has one: by name first, then by its place. */
function presetKey(name, at) {
  const keys = (S.data && S.data.hotkeyKeys) || [];
  const found = keys.find(k => k.id === "preset:" + name) || keys.find(k => k.id === `preset_${at + 1}`);
  return found ? found.key : "";
}

const typingIn = el => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

function windowKey(e) {
  if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || !S.data) return;
  if (typingIn(e.target) || !$("#modal").hidden || QS.open || (S.wiz && S.wiz.open)) return;
  const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const nudging = ["+", "=", "-", "_"].includes(k);
  if (e.repeat && !nudging) return;                    // (holding L mustn't flick the lights)
  if (/^[1-9]$/.test(k)) {
    const p = S.data.presets[+k - 1];
    if (!p) return;
    applyPreset(p);
  } else if (k === "l") $("#all-power").click();
  else if (k === "s") $("#show-start").click();
  else if (k === "n") openSleepTimer();
  else if (k === "z" && e.shiftKey) { if (undoHistory().redo.length) redoNow(); else toast("There's nothing to redo"); }
  else if (k === "z") { if (S.data.canUndo || S.undoReady) undoNow(); else toast("There's nothing to undo"); }
  else if (k === "h") openChanges();
  else if (nudging) nudgeAll(k === "+" || k === "=" ? 10 : -10);
  else if (k === "?") openKeys();
  else return;
  e.preventDefault();
}

async function nudgeAll(delta) {
  if (!visible().length) return noLights();
  if (!visible().some(d => d.online && d.state.on)) { toast("Your lights are off"); return; }
  await call("nudge_brightness", delta);
  refresh(true);
}

/** The list of keys: in the window, and from any program (Setup → Keyboard). Two columns when there is room. */
function openKeys() {
  const rows = list => h("div", { class: "keys-list" }, ...list.map(([k, text]) =>
    h("div", { class: "keys-row" }, h("kbd", { text: k }), h("span", { text }))));
  /** Two keys that are one thing each way share a line: ["Z", …] and ["Shift+Z", …] become one. */
  const paired = (list, first, second, key, text) => {
    const a = list.findIndex(x => x[0] === first), b = list.findIndex(x => x[0] === second);
    if (a < 0 || b < 0) return list;
    return list.map((x, i) => i === a ? [key, text] : x).filter((x, i) => i !== b);
  };
  const inWindow = paired(WINDOW_KEYS, "Z", "Shift+Z", "Z  Shift+Z", "Undo (again: one step further back), redo");
  let anywhere = anywhereKeys();
  const up = (S.data.hotkeyKeys || []).find(k => k.id === "brighter"), down = (S.data.hotkeyKeys || []).find(k => k.id === "darker");
  if (up && down && up.key.endsWith("+Up") && down.key === up.key.slice(0, -2) + "Down")
    anywhere = paired(anywhere, up.key, down.key, up.key + " / Down", "Brighter or darker (hold to keep going)");
  const state = h("p", { class: "hint", role: "status" });
  const on = h("button", { class: "btn btn-sm", type: "button", text: "Switch on", "aria-label": "Switch on the hotkeys",
    onclick: async () => {
      const r = await callRaw("set_setting", "hotkeys", true);
      if (!r || r.ok === false) { toast((r && r.error) || "Couldn't save that", true); return; }
      S.data.settings.hotkeys = true;
      paint();
      $("#modal-ok").focus({ preventScroll: true });      // (the button is gone)
      S.settingsSig = "";
      refresh(true);
    } });
  function paint() {
    const hot = !!(S.data.settings || {}).hotkeys;
    setText(state, hot ? "On: they work in games and other programs."
      : "Off now: switch them on in Setup → Keyboard.");
    on.hidden = hot;
  }
  paint();
  openModal({
    title: "Keyboard shortcuts",
    wide: true,
    cancel: false,
    top: true,
    body: h("div", { class: "keys-cols" },
      h("section", {},
        h("h3", { class: "keys-head", text: "In this window" }),
        rows(inWindow)),
      h("section", {},
        h("h3", { class: "keys-head", text: "From any program" }),
        h("div", { class: "keys-state" }, state, on),
        anywhere.length ? rows(anywhere) : h("p", { class: "hint", text: "No keys are set." }),
        h("p", { class: "hint keys-change", text: "Change them in Setup → Keyboard → Change keys." }))),
    ok: "Close",
    onOk: () => true,
  });
}

function bindKeys() {
  document.addEventListener("keydown", windowKey);
  bindZoomKeys();
  window.addEventListener("resize", fitWindow);
}
/* ===== end of keys in the window ===== */

let started = false;
async function start() {
  if (started) return;
  started = true;
  bindStatic();
  bindStage();
  requestAnimationFrame(animatePreviews);
  requestAnimationFrame(liveTiles);
  await refresh(true);
  setTimeout(pollState, 1000);
  setInterval(tickCountdowns, 1000);
  setInterval(() => { if (S.page === "home" && !document.hidden) loadUpcoming(); }, 60000);     // (Coming up: "Today" turns "Tomorrow" at midnight, and a timer is nearer)
  const page = new URLSearchParams(location.search).get("page");   // (the README's screenshots)
  go(["home", "presets", "show", "setup"].includes(page) ? page : "home");
  tourDue = true;
  maybeTour();
}
/** The welcome tour opens once, as soon as there is data to tell whether setup was done: also when the first request failed. */
let tourDue = false;
function maybeTour() {
  if (!tourDue || !S.data) return;
  tourDue = false;
  if (S.data.settings.setup_done === false) openWizard();
}

window.addEventListener("pywebviewready", start);
if (window.pywebview && window.pywebview.api) start();
// Opened in a normal browser (design preview): load sample data instead of the Python backend.
setTimeout(() => {
  if (!started && !window.pywebview) {
    const s = document.createElement("script");
    s.src = "mock.js";
    s.onload = start;
    document.head.append(s);
  }
}, 800);
