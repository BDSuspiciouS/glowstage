"use strict";
/* Setup: lights and brands, bridges, PC lighting (OpenRGB) and app settings; pairing, the DMX
   patch, and the welcome tour that runs the first time. */

const driverOf = kind => (S.data.drivers || []).find(x => x.kind === kind);
const hubOf = d => (S.data.hubs || []).find(hb => d.id.startsWith(hb.id + ":"));

/* ---- a dropdown that lists presets: its own choices first, then the presets in the groups the Presets page has ---- */

/** The presets as dropdown items: one {group, options} per group that has any presets (Yours, Lighting, Moves to the music).
    `valueOf` and `textOf` say how a preset shows up as a choice; the order is the Presets page's. */
function presetGroups(valueOf = p => "preset:" + p.name, textOf = p => p.name) {
  const all = S.data.presets || [];
  const one = (group, list) => list.length ? [{ group, options: list.map(p => [valueOf(p), textOf(p)]) }] : [];
  const app = all.filter(p => !p.yours);
  return [...one("Yours", all.filter(p => p.yours)), ...one("Lighting", app.filter(p => !isMusicPreset(p))),
    ...one("Moves to the music", app.filter(isMusicPreset))];
}

/** Items of [value, text] pairs and {group, options} groups as <option> and <optgroup> nodes; `chosen` is the selected value
    (a function says it per value, for a choice with its own rule). */
function optionNodes(items, chosen) {
  const isChosen = typeof chosen === "function" ? chosen : v => v === chosen;
  const one = ([v, t]) => h("option", { value: v, text: t, selected: isChosen(v) });
  return items.map(it => Array.isArray(it) ? one(it) : h("optgroup", { label: it.group }, it.options.map(one)));
}

/** The [value, text] pairs of items, groups opened up (to look a choice up by its value). */
const flatChoices = items => items.flatMap(it => Array.isArray(it) ? [it] : it.options);

/** Marks a row (or a heading) so Ctrl+K can jump to it: its key is the "go" of that setting in commands.js. */
function mark(el, key) {
  if (el) el.setAttribute("data-find", key);
  if (el && /^H[1-6]$/.test(el.tagName)) el.tabIndex = -1;         // (a heading takes the focus when the jump lands on it)
  return el;
}

/* ---- folded away until you open it: a longer explanation, the details of a row; what you opened stays open when Setup is drawn again ---- */

/** A <details> with `summary` as its line; `key` (one of its own on the page) keeps it open through a redraw. */
function foldable(key, summary, ...body) {
  S.unfolded = S.unfolded || new Set();
  return h("details", { class: "fold", "data-fold": key, open: S.unfolded.has(key) ? "" : null,
    ontoggle: e => { e.target.open ? S.unfolded.add(key) : S.unfolded.delete(key); } },
    h("summary", {}, summary), h("div", { class: "fold-body" }, ...body));
}

/** A fold that starts open when the row needs you (`needed`: an error, a hub to pair, something to get), until you close it; else like foldable(). */
function foldableIf(key, summary, needed, ...body) {
  S.unfolded = S.unfolded || new Set();
  S.foldedShut = S.foldedShut || new Set();
  const open = S.unfolded.has(key) || (needed && !S.foldedShut.has(key));
  return h("details", { class: "fold", "data-fold": key, open: open ? "" : null,
    ontoggle: e => { if (e.target.open) { S.unfolded.add(key); S.foldedShut.delete(key); } else { S.unfolded.delete(key); S.foldedShut.add(key); } } },
    h("summary", {}, summary), h("div", { class: "fold-body" }, ...body));
}

/** The longer explanation of a section or a row, out of the way under "How it works" (a string is one paragraph). */
function moreInfo(key, ...body) {
  return foldable("info:" + key, "How it works", ...body.map(b => typeof b === "string" ? h("p", { class: "hint", text: b }) : b));
}

/** Opens what hides `el` on Setup, so a jump to it (Ctrl+K, a link) can land: every fold around it, and its tab. */
function unfoldTo(el) {
  const ownRow = el && el.classList && (el.classList.contains("game-card") || el.classList.contains("light-row")) && el.querySelector(":scope > details");
  if (ownRow) ownRow.open = true;                        // (a game's and a light's settings are inside its row)
  for (let d = el && el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
  // (and its tab: a section of another tab is hidden)
  const body = $("#settings-body");
  let sec = el;
  while (sec && sec.parentElement !== body) sec = sec.parentElement;
  const own = sec && SETUP_TABS.find(t => t.sections.includes(sec.id));
  if (own && sec.hidden) showSetupTab(own.id);
}

function kindTitle(d) {
  if (d.kind === "openrgb") return "PC · OpenRGB";
  if (d.kind === "steelseries") return "PC · SteelSeries GG (beta)";
  if (d.kind === "qmk") return "Keyboard";
  if (d.kind === "razer") return "PC · Razer Synapse";
  if (d.kind === "asrock_gpu") return "Graphics card";
  const dr = driverOf(d.kind);
  return dr ? dr.title : d.kind;
}

function placeTape(d) {
  const s = S.data.stage && S.data.stage[d.id];
  if (s && s.layer === "back") return h("span", { class: "tape", text: "Back wall" });
  return h("span", { class: "tape", text: d.group === "pc" ? "In your PC" : "In front of you" });
}

/** Flashes one light for a few seconds, so you can see which one it is (Setup → Lights and the welcome tour). */
async function findLight(d) {
  const r = await callRaw("identify", d.id);
  if (r && r.ok !== false) toast(`${d.name} is flashing`); else toast((r && r.error) || "Couldn't make it flash", true);
}

/* ============================== the drawer ============================== */

S.addForm = { kind: "wled", values: {} };

/** The keys of a block that Setup draws, and nothing else: the live numbers next to them (health, boost, scenes in use) change
    every second and must not rebuild the page while you type in it. Add a key here when a card starts to draw it. */
const SIG_KEYS = {
  cs2: ["found", "connected", "fileThere", "inMatch", "team", "receiving"],
  lol: ["on", "inMatch", "team"],
  dota: ["found", "connected", "fileThere", "inMatch", "team", "receiving"],
  rl: ["found", "connected", "fileThere", "inMatch", "team", "receiving"],
  elite: ["on", "found", "running", "where"],
  racing: ["on", "problem", "inRace", "game", "seen", "forzaPort", "f1Port", "outgaugePort", "gt7Address"],
  wt: ["on", "inVehicle", "kind", "inGame", "port", "name"],
  obs: ["on", "port", "when", "hasPassword", "status", "text", "scenes"],
  mqtt: ["on", "host", "port", "user", "tls", "base", "defaultBase", "hasPassword", "status", "text"],
};
const sigPick = (obj, keys) => keys.map(k => (obj || {})[k]);
/** The same for the cards that sit beside the games: only what Setup draws of them (their live numbers stay out). */
const SIG_PARTS = {
  night: ["on", "from", "to", "max"],
  quietHours: ["on", "from", "to", "baby", "scripts", "same_as_night", "nightOn", "nightHours", "hours"],
  okToWake: ["on", "light", "bed", "wake", "days", "dim", "minutes", "phase", "trial", "text"],
  breakReminders: ["kinds", "lights", "groups"],
  presence: ["on", "lights", "groups", "when", "at", "off"],
  attention: ["lights", "glowLight", "failed", "groups"],
  lockKeys: ["which", "keyboards"],
  micMute: ["keys", "keyboards"],
  signalKeys: ["keys", "signals", "keyboards"],
  netWatch: ["on", "light", "text"],
  rainWatch: ["on", "light", "text"],
  airWatch: ["on", "light", "from", "text"],
  busy: ["on", "light", "text", "call", "free"],
  battery: ["present"],
  volumeKeys: ["keyboards"],
  timerKeys: ["keyboards"],
  hotkeyGlow: ["mods", "keyboards"],
  updating: ["canInstall"],
  service: ["setup", "installed", "running", "reachable"],
  sun: ["sunrise", "sunset"],
};

function settingsSignature() {
  const d = S.data;
  const g = d.games || {};
  return JSON.stringify([d.devices.map(x => [x.id, x.name, x.online, x.error, x.paired, x.hidden, x.keys, x.zones, x.label, x.balance, x.segments, x.touch, x.host, x.version, x.firmware, x.drops]), d.locked, d.touchChoices,
    d.hubs, d.openrgb, d.razer, d.steelseries, d.settings,
    Object.keys(SIG_KEYS).filter(k => k !== "obs" && k !== "mqtt").map(k => sigPick(g[k], SIG_KEYS[k])),
    sigPick(d.obs, SIG_KEYS.obs), sigPick(d.mqtt, SIG_KEYS.mqtt), (d.drivers || []).length, d.stage, d.schedules, d.scheduleToday,
    (d.presets || []).map(p => p.name), d.hotkeysTaken, d.hotkeyKeys, d.remote, d.appLooks, d.groups, d.soundAlerts, d.clap, d.newYear,
    d.autoPaused, Object.keys(SIG_PARTS).map(k => sigPick(d[k], SIG_PARTS[k])), (d.about || {}).commandLine,
    typeof scheduleNext === "function" ? scheduleNext() : null,
    // (the sentence under an opened time says when it runs next, so a new "coming up" list draws it again)
    S.setupTab === "schedule" ? [S.upcomingFor, (S.upcoming || []).filter(it => it.kind === "schedule").map(it => [it.index, it.at, it.skipped])] : null]);
}

/* ---- what needs you (setupNeeds, app.js): one line under the title, and the same orange dot on the tab it is in ---- */

/** The line under Setup's title: there only while something needs you; a click goes there. */
function paintSetupNeed() {
  const line = $("#setup-need");
  if (!line) return;
  const need = typeof setupNeeds === "function" ? setupNeeds() : null;
  line.hidden = !need;
  const words = $("#setup-need-text"), said = need ? need.text : "";
  if (words.textContent !== said) words.textContent = said;
  line.onclick = () => landOnSetupNeed(setupNeeds());
}

/** A tab with something that needs you has the dot, and says what in its name and its hover text. */
function paintTabNeed(tab) {
  const need = typeof setupNeeds === "function" ? setupNeeds() : null;
  const said = need && need.tabs && need.tabs[tab.getAttribute("data-tab")];
  const dot = tab.querySelector && tab.querySelector(".need-dot");
  if (dot) dot.hidden = !said;
  if (said) {
    const title = SETUP_TABS.find(t => t.id === tab.getAttribute("data-tab")).title;
    tab.setAttribute("aria-label", `${title}, ${said}`);
    tab.setAttribute("title", said);
  } else if (tab.getAttribute("aria-label") !== null) {
    tab.removeAttribute("aria-label");
    tab.removeAttribute("title");
  }
}

function renderSettings(force = false) {
  const body = $("#settings-body");
  paintSetupNeed();                                        // (before the rest: it changes while you type, too)
  const active = document.activeElement;
  if (!force && body.contains(active) && isTextLike(active)) return;
  const sig = settingsSignature();
  paintUpdateRow();                                        // (a download's progress goes into its row: no redraw for that)
  if (!force && sig === S.settingsSig) return;
  S.settingsSig = sig;
  const scroll = body.scrollTop;
  const page = $(".main"), pageTop = page ? page.scrollTop : 0;      // (what scrolls: the whole page)
  const back = body.contains(active) && active !== body ? focusLocator(active) : null;
  // (in the order of the tabs: SETUP_TABS)
  fill(body, lightsSection(), connectionsSection(), gamesSection(), automaticSection(), scheduleSection(), phoneSection(), mqttSection(), keyboardSection(), appSection(), backupSection());
  // (the page title is a level 1: the sections are level 2 and what's inside them level 3, whatever their size)
  for (const hd of body.querySelectorAll("h3")) hd.setAttribute("aria-level", "2");
  for (const hd of body.querySelectorAll("h4")) hd.setAttribute("aria-level", "3");
  body.scrollTop = scroll;
  buildSetupTabs(body);
  const again = back && refocus(body, back);
  // (last: the tab bar is put back after the sections, and the browser would scroll along with it, a little at every redraw)
  if (page) page.scrollTop = pageTop;
  if (!again) refindSetting(body);
}

/** True for a control you type into (a redraw would eat what you are typing); a checkbox or a button is not. */
function isTextLike(el) {
  if (!el || !el.matches) return false;
  if (el.matches("textarea")) return true;
  return el.matches("input") && /^(text|password|number|search|email|url|tel|time|date|datetime-local|month|week|)$/.test(el.getAttribute("type") || "text");   // (a time you are typing is half there until the last digit)
}

/** What it takes to find the same control again after the page is drawn anew: its id, its label or its row, and its place. */
function focusLocator(el) {
  const row = el.closest("[data-find]");
  const same = row ? [...row.querySelectorAll("input, select, button, textarea")] : [];
  const body = el.closest("#settings-body");
  const label = el.getAttribute("aria-label") || "";
  // (many controls share a name: the "On" switch of each schedule; and many have none: the switch in a plain row)
  const named = body && label ? [...body.querySelectorAll(el.tagName.toLowerCase())].filter(x => x.getAttribute("aria-label") === label) : [];
  const all = body ? [...body.querySelectorAll("input, select, button, textarea")] : [];
  const fold = el.tagName === "SUMMARY" ? el.parentElement.getAttribute("data-fold") : "";     // (a line that opens a fold)
  return { fold, id: el.id || "", label, find: row ? row.getAttribute("data-find") : "",
    nth: same.indexOf(el), tag: el.tagName, at: named.indexOf(el), place: all.indexOf(el) };
}

/** Puts the focus back on the control a locator describes; true when it was found. */
function refocus(body, loc) {
  let el = null;
  if (loc.fold) el = body.querySelector(`details[data-fold="${loc.fold.replace(/["\\]/g, "\\$&")}"] > summary`);      // (a light's key holds its id)
  if (!el && loc.id) el = body.querySelector("#" + CSS.escape(loc.id));
  if (!el && loc.label) {
    const named = [...body.querySelectorAll(loc.tag.toLowerCase())].filter(x => x.getAttribute("aria-label") === loc.label);
    el = named[loc.at] || named[0];                       // (the same one of several with that name)
  }
  if (!el && loc.find && loc.nth >= 0) {
    const row = body.querySelector(`[data-find="${loc.find}"]`);
    el = row && [...row.querySelectorAll("input, select, button, textarea")][loc.nth];
  }
  if (!el && !loc.id && !loc.label && !loc.find && loc.place >= 0) {      // (nothing to tell it by: the same place in the page)
    const there = [...body.querySelectorAll("input, select, button, textarea")][loc.place];
    if (there && there.tagName === loc.tag) el = there;
  }
  if (!el || el.disabled) return false;
  el.focus({ preventScroll: true });
  return true;
}

/* ---- the tabs at the top of Setup: one topic at a time. Every section is still drawn (Ctrl+K and the code look them up);
        the ones of the other tabs are hidden ---- */

/** The tabs of Setup and the sections (ids) each one shows, in order. A section that is in no tab stays shown on every tab. */
const SETUP_TABS = [
  { id: "lights", title: "Lights", sections: ["set-lights", "set-connections"] },
  { id: "games", title: "Games", sections: ["set-games"] },
  { id: "automatic", title: "Automatic", sections: ["set-automatic"] },
  { id: "schedule", title: "Schedule", sections: ["set-schedule"] },
  { id: "phone", title: "Phone & home", sections: ["set-phone", "set-mqtt"] },
  { id: "keyboard", title: "Keyboard", sections: ["set-keyboard"] },
  { id: "app", title: "App", sections: ["set-app", "set-backups"] },
];
/* The parts of Lights and Connections keep their own ids on their rows (Ctrl+K, the menu and the code look them up): the section each one sits in. */
const SETUP_ROWS = { "set-hubs": "set-connections", "add-section": "set-lights", "set-pc": "set-connections",
  "set-razer": "set-connections", "set-steelseries": "set-connections" };
const SETUP_TAB_KEY = "glowstage.setupTab";

/** The sections drawn on the page, and the tabs that have at least one of them (a tab of sections this PC doesn't show is left out). */
const setupSections = body => [...body.children].filter(el => el.tagName === "SECTION");
function setupTabsHere(body) {
  const ids = new Set(setupSections(body).map(sec => sec.id));
  return SETUP_TABS.filter(t => t.sections.some(id => ids.has(id)));
}

/** The tab that shows: the last one chosen (kept in S, and in the browser's storage for the next start), else the first there is. */
function setupTabNow(tabs) {
  if (!S.setupTab) {
    try { S.setupTab = localStorage.getItem(SETUP_TAB_KEY) || "lights"; }
    catch (e) { S.setupTab = "lights"; }                   // (storage may be blocked: the first tab then)
  }
  return (tabs.find(t => t.id === S.setupTab) || tabs[0]).id;
}

/** Hides the sections of the other tabs and marks the tab that shows (no redraw: only `hidden` and the tab states). */
function paintSetupTabs(body) {
  const tabs = setupTabsHere(body);
  if (!tabs.length) return;
  const now = setupTabNow(tabs);
  for (const sec of setupSections(body)) {
    const own = SETUP_TABS.find(t => t.sections.includes(sec.id));
    sec.hidden = !!own && own.id !== now;
    if (own) { sec.setAttribute("role", "tabpanel"); sec.setAttribute("aria-labelledby", "set-tab-" + own.id); }
  }
  for (const b of body.querySelectorAll(".set-tabs [role=tab]")) {
    const on = b.getAttribute("data-tab") === now;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;                              // (one stop in the row; the arrow keys move between the tabs)
    if (typeof paintTabNeed === "function") paintTabNeed(b);
    if (on) seeTab(b);
  }
}

/** In a narrow window the row of tabs scrolls sideways inside itself: the tab that shows is brought into view (the page stays). */
function seeTab(b) {
  const row = b.parentElement;
  if (!row || !(row.scrollWidth > row.clientWidth)) return;
  const left = b.offsetLeft - row.offsetLeft, right = left + b.offsetWidth;     // (page pixels, as scrollLeft is: nothing to scale)
  if (left < row.scrollLeft) row.scrollLeft = left;
  else if (right > row.scrollLeft + row.clientWidth) row.scrollLeft = right - row.clientWidth;
}

/** Shows a tab; `top` also scrolls the page to the top of its content (a click on a tab: not a jump to a row, which scrolls to the row). */
function showSetupTab(id, top = false) {
  if (!SETUP_TABS.some(t => t.id === id)) return false;
  if (S.setupTab === "lights" && id !== "lights") { S.connFirst = null; S.settingsSig = ""; }     // (Connections are put in order again)
  if (S.setupTab === "games" && id !== "games") { S.gamesFirst = null; S.settingsSig = ""; }     // (the games are put in order again, out of sight)
  if (S.setupTab === "automatic" && id !== "automatic") { S.autoFirst = null; S.settingsSig = ""; }     // (and what is in view on Automatic)
  if (S.setupTab === "keyboard" && id !== "keyboard") { S.keysFirst = null; S.settingsSig = ""; }     // (and what is on top on Keyboard)
  if (S.setupTab === "schedule" && id !== "schedule") { S.schedFirst = null; S.settingsSig = ""; }     // (and so are the times)
  if (S.setupTab === "schedule" && id !== "schedule") S.schedParts = null;              // (and which of its parts are in view)
  if (S.setupTab === "app" && id !== "app") { S.appFirst = null; S.updateLook = ""; S.settingsSig = ""; }     // (and what is in view on App)
  S.setupTab = id;
  try { localStorage.setItem(SETUP_TAB_KEY, id); }
  catch (e) { /* no storage: it stays chosen until the window closes */ }
  const body = $("#settings-body");
  if (body) paintSetupTabs(body);
  const page = top && $(".main");
  if (page) page.scrollTop = 0;
  return true;
}

/** Switches to the tab that holds a section and gives the section (null when this PC doesn't draw it); a fold around it opens. */
function showSetupSection(id) {
  const own = SETUP_TABS.find(t => t.sections.includes(SETUP_ROWS[id] || id));
  if (own) showSetupTab(own.id);
  const el = document.getElementById(id);
  for (let d = el && el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
  return el;
}

/** Left and Right (round the row), Home and End move between the tabs and show the one they land on. */
function setupTabKeys(e) {
  if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const tabs = [...e.currentTarget.querySelectorAll("[role=tab]")];
  const at = tabs.indexOf(e.target), n = tabs.length;
  const to = { ArrowRight: (at + 1) % n, ArrowLeft: (at - 1 + n) % n, Home: 0, End: n - 1 }[e.key];
  if (at < 0 || to === undefined) return;
  e.preventDefault();
  showSetupTab(tabs[to].getAttribute("data-tab"), true);
  tabs[to].focus();
}

function buildSetupTabs(body) {
  const tabs = setupTabsHere(body);
  const drawn = new Set(setupSections(body).map(sec => sec.id));
  if (tabs.length > 1) {
    const list = h("div", { class: "tabs set-tabs", role: "tablist", "aria-label": "Setup topics", onkeydown: setupTabKeys },
      tabs.map(t => h("button", { type: "button", role: "tab", id: "set-tab-" + t.id, "data-tab": t.id, text: t.title,
        "aria-controls": t.sections.filter(id => drawn.has(id)).join(" "), "aria-selected": "false", onclick: () => showSetupTab(t.id, true) },
        h("i", { class: "need-dot", "aria-hidden": "true", hidden: "" }))));
    const nav = h("div", { class: "set-tabbar", id: "set-tabbar" }, list);
    body.prepend(nav);
    // (page pixels in, page pixels out: nothing to scale) the space a jump leaves under the bar
    const room = () => document.documentElement.style.setProperty("--index-h", (nav.offsetHeight + 6) + "px");
    room();
    if (!buildSetupTabs.sized) {                           // (a window of another width or zoom wraps the bar differently)
      buildSetupTabs.sized = true;
      let later = 0;
      window.addEventListener("resize", () => { clearTimeout(later); later = setTimeout(() => buildSetupTabs.again && buildSetupTabs.again(), 150); });
    }
    buildSetupTabs.again = room;
  }
  paintSetupTabs(body);
}

/* ---- a small menu on a "More" button: Enter, Space or the down arrow opens it, the arrows move, Esc closes it and the focus goes back ---- */

let actionMenu = null;      // (the one that is open: { menu, anchor, off })

/** Closes the open menu; `back` puts the focus on the button that opened it. */
function closeActionMenu(back = true) {
  const m = actionMenu;
  if (!m) return;
  actionMenu = null;
  m.off();
  m.menu.remove();
  m.anchor.setAttribute("aria-expanded", "false");
  if (back && m.anchor.isConnected) m.anchor.focus();
}

/** Opens a menu of `items` under `anchor`. An item is { text, icon, label, title, hint, disabled, quiet, rule, run }; one with
    `rule: true` has a line above it. Choosing one closes the menu, puts the focus back on `anchor`, then runs it. */
function openActionMenu(anchor, items, name) {
  closeActionMenu(false);
  const menu = h("div", { class: "pop-menu", role: "menu", "aria-label": name, tabindex: "-1" });
  for (const it of items) {
    menu.append(h("button", {
      class: "pop-item" + (it.quiet ? " is-quiet" : "") + (it.rule ? " has-rule" : "") + (it.icon ? " has-icon" : ""), type: "button", role: "menuitem", tabindex: "-1",
      disabled: !!it.disabled, title: it.title, "aria-label": it.label,
      onclick: () => { closeActionMenu(true); it.run(); },
    }, it.icon ? icon(it.icon) : null, h("span", { text: it.text }), it.hint ? h("span", { class: "pop-hint", text: it.hint }) : null));
  }
  const live = () => [...menu.querySelectorAll("[role=menuitem]")].filter(b => !b.disabled);
  const go = (list, at) => { if (list.length) list[(at + list.length) % list.length].focus(); };
  menu.addEventListener("keydown", e => {
    const list = live(), at = list.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeActionMenu(true); }
    else if (e.key === "ArrowDown") { e.preventDefault(); go(list, at + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); go(list, at < 0 ? -1 : at - 1); }
    else if (e.key === "Home") { e.preventDefault(); go(list, 0); }
    else if (e.key === "End") { e.preventDefault(); go(list, -1); }
    else if (e.key === "Tab") closeActionMenu(true);       // (the focus carries on from the button)
  });
  document.body.append(menu);
  // (where it goes: under the button, its right edge on the button's, or its left edge when it would hang over the side bar;
  // above when there is no room below. The window may be zoomed:
  // the button's place is on the screen's scale, the page's on its own)
  const z = typeof uiZoom === "function" ? uiZoom() : 1;
  const r = anchor.getBoundingClientRect(), vw = window.innerWidth / z, vh = window.innerHeight / z;
  const w = menu.offsetWidth, ht = menu.offsetHeight;
  const page = $(".main"), edge = page ? page.getBoundingClientRect().left / z : 0;
  const left = Math.max(8, Math.min(r.right / z - w < edge ? r.left / z : r.right / z - w, vw - w - 8));
  const below = r.bottom / z + 4, above = r.top / z - ht - 4;
  menu.style.left = left + "px";
  menu.style.top = Math.max(8, below + ht > vh - 8 && above > 8 ? above : below) + "px";
  const outside = e => { if (!menu.contains(e.target) && !anchor.contains(e.target)) closeActionMenu(false); };
  const shut = () => closeActionMenu(false);
  const body = $("#settings-body");
  const watch = typeof MutationObserver === "function" && body ? new MutationObserver(() => { if (!anchor.isConnected) closeActionMenu(false); }) : null;
  if (watch) watch.observe(body, { childList: true, subtree: true });
  document.addEventListener("pointerdown", outside, true);
  document.addEventListener("focusin", outside);           // (a window, or a page reached with the keyboard, took the focus)
  window.addEventListener("resize", shut);
  window.addEventListener("scroll", shut, true);
  const off = () => {
    document.removeEventListener("pointerdown", outside, true);
    document.removeEventListener("focusin", outside);
    window.removeEventListener("resize", shut);
    window.removeEventListener("scroll", shut, true);
    if (watch) watch.disconnect();
  };
  actionMenu = { menu, anchor, off };
  anchor.setAttribute("aria-expanded", "true");
  go(live(), 0);
}

/** The "More" button of a row: `items()` is asked when it opens, so the menu shows what is true then. */
function moreButton(name, items) {
  const btn = h("button", { class: "btn btn-more", type: "button", "aria-haspopup": "menu", "aria-expanded": "false",
    "aria-label": `More for ${name}`, title: "More" }, icon("more"), h("span", { class: "sr-only", text: "More" }));
  const toggle = () => { if (actionMenu && actionMenu.anchor === btn) closeActionMenu(true); else openActionMenu(btn, items(), `More for ${name}`); };
  btn.addEventListener("click", toggle);
  btn.addEventListener("keydown", e => { if (e.key === "ArrowDown") { e.preventDefault(); if (!(actionMenu && actionMenu.anchor === btn)) toggle(); } });
  return btn;
}

/** The window to rename a light. */
function openRenameDialog(d) {
  const input = h("input", { class: "text-input", style: "width:100%", value: d.name, maxlength: "40", "aria-label": `Name of ${d.name}` });
  openModal({
    title: `Rename ${d.name}`,
    body: input,
    ok: "Save name",
    onOk: async () => {
      if (input.value.trim() === d.name) return true;
      const r = await callRaw("rename", d.id, input.value);
      if (!r || r.ok === false) return (r && r.error) || "That didn't work.";
      await refresh(true);
      return true;
    },
  });
  setTimeout(() => { input.focus(); input.select(); }, 30);
  input.addEventListener("keydown", e => { if (e.key === "Enter") $("#modal-ok").click(); });
}

/** A light's address and firmware version: not what most people look for, so they're in the quiet line of details of its
    open row (and in the hover text of its line). */
function lightAddress(d) {
  const version = d.version || d.firmware || (/^WLED (\d\S*)$/.exec(d.label || "") || [])[1];
  return [d.host ? "Address " + d.host : "", version ? "Firmware " + version : ""].filter(Boolean).join(" · ");
}

/** What a light says it is, after its brand in the details: without the brand said twice and without a firmware version. */
function lightModel(d, brand) {
  const label = d.label || "";
  if (/^WLED( \d\S*)?$/.test(label)) return "";
  const again = label.toLowerCase().startsWith(brand.toLowerCase()) && /^([ ·]|$)/.test(label.slice(brand.length));
  return again ? label.slice(brand.length).replace(/^[ ·]+/, "") : label;
}

/** The LED counts of a controller's channels, for one light: what the row says of them, what needs a look (a fan that is
    found on a channel set to 0, or no LEDs on any channel), and the block with the boxes. */
function channelsOf(d) {
  const zones = (d.zones || []).filter(z => z.resizable);
  if (!zones.length) return null;
  const fans = zones.filter(z => z.detected > 0 || (z.detected === -1 && z.leds > 0)).length;
  const missed = zones.filter(z => z.detected > 0 && !z.leds);
  const warn = missed.length ? `A fan is found on ${missed.map(z => z.name).join(", ")}, which is set to 0 LEDs`
    : (d.zones || []).every(z => !z.leds) ? "No LEDs are set on its channels" : "";
  const said = `${plural(zones.length, "channel")}${fans ? `, ${fans} in use` : ""}`;
  const grid = h("div", { class: "zone-grid" },
    zones.flatMap(z => {
      const inp = h("input", { class: "text-input mono", type: "number", min: z.min, max: z.max, value: z.leds, "aria-label": `${z.name} LED count` });
      inp.addEventListener("change", async () => {
        await call("resize_zone", d.id, z.index, clamp(Number(inp.value) || 0, z.min, z.max));
        await refresh(true);
        const now = byId(d.id), zone = now && (now.zones || []).find(q => q.index === z.index);
        inp.value = zone ? zone.leds : z.leds;                 // (what was kept, not what was typed)
      });
      const found = z.detected === -1 ? null : z.detected === null ? "Nothing connected" : `Fan with ${z.detected} LEDs found`;
      return [h("span", {}, z.name, found ? h("span", { class: "zone-found", text: found }) : null), inp];
    }),
    h("p", { class: "hint", style: "grid-column: 1 / -1; font-size: 12px",
      text: zones.some(z => z.detected !== -1)
        ? "Filled in from what the controller detects. Only change a number if a fan lights up wrong."
        : `How many LEDs are on this channel, 0 if nothing is plugged in. Add up everything daisy-chained on it. Max ${zones[0].max}.` }));
  return { said, warn, grid };
}

/** The brand of a light, as a person says it: "Philips Hue (beta)", "WLED". */
function lightBrand(d) {
  const dr = driverOf(d.kind);
  if (dr) return dr.title.replace(/ \(.*\)$/, "") + (dr.beta ? " (beta)" : "");
  return d.kind === "openrgb" ? "OpenRGB" : kindTitle(d).replace(/^PC · /, "");
}

const LIGHT_WORDS = { COOLER: "Cooler", GPU: "Graphics card", MOTHERBOARD: "Motherboard", DRAM: "Memory", KEYBOARD: "Keyboard", MOUSE: "Mouse",
  MOUSEMAT: "Mouse mat", HEADSET: "Headset", HEADSET_STAND: "Headset stand", GAMEPAD: "Controller", LEDSTRIP: "LED strip", SPEAKER: "Speaker",
  CASE: "PC case", KEYPAD: "Keypad", STORAGE: "Drive", MICROPHONE: "Microphone", MONITOR: "Monitor", LAPTOP: "Laptop" };

/** One or two words for what a light is, on its closed line: the thing when Glowstage knows it, else its brand. */
function lightWord(d) {
  // (a header of the motherboard that is a light of its own has a fan chain or a strip on it, not a motherboard)
  if (d.deviceType === "MOTHERBOARD" && !/^Motherboard/.test(d.label || "")) return "Motherboard header";
  const known = LIGHT_WORDS[d.deviceType] || (d.kind === "asrock_gpu" ? "Graphics card" : d.kind === "qmk" ? "Keyboard" : "");
  if (known) return known;
  if (d.kind === "nanoleaf" && /^Nanoleaf /.test(d.label || "")) return d.label.split(" · ")[0];
  return lightBrand(d);
}

/** Brand, model, LEDs, channels, address and firmware: for who needs them. */
function lightDetails(d, channels) {
  const brand = kindTitle(d), dr = driverOf(d.kind);
  const model = lightModel(d, brand);
  const leds = d.pixels && !/\d (LEDs|keys|zones|panels)/.test(model) ? plural(d.pixels, "LED") : "";
  return [brand + (dr && dr.beta ? " (beta)" : ""), model, leds, channels ? channels.said : "", lightAddress(d)].filter(Boolean).join(" · ");
}

/** A switch in a light's open row, with one line under its name about what it means. */
function lightSwitch(label, means, on, name, onchange) {
  return h("label", { class: "toggle-row" }, h("span", {}, label, h("span", { class: "row-sub", text: means })),
    h("input", { type: "checkbox", class: "switch", checked: on, "aria-label": name, onchange }));
}

/** What a light's line holds when it is open: what you do with it, where it is, leaving it alone and hiding it, what only some
    lights have, the details and Forget. */
function lightBody(d, channels, firstOfWled) {
  const dr = driverOf(d.kind), balance = balanceHint(d);
  const act = (text, name, title, onclick) => h("button", { class: "btn", type: "button", text, title, "aria-label": name, onclick });
  const actions = h("div", { class: "light-actions" },
    act("Rename…", `Rename ${d.name}`, "Change the name of this light", () => openRenameDialog(d)),
    act("Balance…", `Balance ${d.name}: its white and its brightness at full`,
      "Make this light match the others: its white, and how bright it is at full", () => openBalanceDialog(d)),
    act("Color & effects", `Color & effects of ${d.name}`, "Open its panel on Home", () => { go("home"); selectStrip(d.id); }));
  const buttons = placeButtons(d, at => wizardPut(d.id, at, S.placeWas));
  paintPlace(buttons, d);
  const place = h("div", { class: "light-place" }, h("span", { text: "Where it is" }),
    h("div", { class: "seg place-seg", role: "group", "aria-label": `Where ${d.name} is` }, buttons));
  // (a hidden light is on neither Home nor the stage: these wait, in their places, so hiding it moves nothing)
  if (d.hidden) for (const b of [actions.lastChild, ...buttons]) { b.disabled = true; b.setAttribute("title", "Show it again first"); }
  let leds = null;
  if (channels) {
    const long = d.zones.filter(z => z.resizable).length > 2;          // (more than two channels make a long block: folded)
    leds = long ? foldableIf("zones:" + d.id, "LEDs per channel · " + channels.said, !!channels.warn, channels.grid)
      : h("div", { class: "light-part" }, h("p", { class: "light-part-name", text: "LEDs per channel" }), channels.grid);
  }
  // A WLED can run several strips as segments: "Use its segments as separate lights" (on the first of its rows).
  const segments = firstOfWled ? h("div", { class: "light-part" },
    h("label", { class: "toggle-row", "data-find": "wled_segments" },
      h("span", {}, "Use its segments as separate lights",
        h("span", { class: "row-sub", text: d.segments ? "Each segment is a light of its own." : "Off: the whole WLED is one light." })),
      h("input", { type: "checkbox", class: "switch", checked: !!d.segments, "aria-label": `Use the segments of ${d.name} as separate lights`,
        onchange: async e => {
          const r = await callRaw("set_wled_segments", d.controller, e.target.checked);
          if (!r || r.ok === false) toast((r && r.error) || "Couldn't change that", true);
          S.settingsSig = ""; refresh(true); } }))) : null;
  const forget = dr && !hubOf(d) ? h("div", { class: "light-forget" }, h("button", { class: "btn btn-quiet", type: "button", text: "Forget",
    title: "Remove it; it comes back if Glowstage finds it again", "aria-label": `Forget ${d.name}`,
    onclick: async () => { await call("forget", d.id); refresh(true); } })) : null;
  return [actions,
    balance ? h("p", { class: "hint light-balance", text: balance }) : null,
    place,
    lightSwitch("Leave this light alone", "All lights, groups, presets and everything automatic skip it.", isLocked(d.id),
      `Leave this light alone, ${d.name}`, () => toggleLock(d.id)),
    lightSwitch("Hide it", "Gone from Home, the stage, your phone and the tray; all lights and groups skip it.", !!d.hidden,
      `Hide ${d.name}`, async e => { await call("set_hidden", d.id, e.target.checked); refresh(true); }),
    leds, segments, d.touch ? touchBlock(d) : null,
    h("p", { class: "hint light-details", text: lightDetails(d, channels) }),
    forget];
}

/** The settings under the lights that aren't at how Glowstage starts out: those stay in view (as on the App tab). */
const lightsChanged = s => [s.glide && s.glide !== "smooth" ? "glide" : "", s.white_leds === false ? "white_leds" : ""].filter(Boolean);

function lightsSection() {
  // (a light that needs you comes first: not paired, offline with an error, or one that keeps dropping off; the rest keep their order)
  const drops = d => !d.hidden && !!d.drops && d.drops.until > Date.now() / 1000;
  const needsYou = d => d.paired === false || (!d.online && !!d.error) || drops(d);
  const all = S.data.devices;
  const sorted = all.filter(needsYou).concat(all.filter(d => !needsYou(d)));
  const unpaired = all.filter(d => d.paired === false).length;
  const silent = all.filter(d => d.paired !== false && !d.online && d.error).length;
  const dropping = all.filter(d => d.paired !== false && d.online && drops(d)).length;
  const countLine = all.length
    ? [`${all.length} light${all.length === 1 ? "" : "s"}`, unpaired ? `${unpaired} needs pairing` : "", silent ? `${silent} not answering` : "",
      dropping ? `${dropping} keep${dropping === 1 ? "s" : ""} dropping off` : ""].filter(Boolean).join(" · ")
    : "";
  // (where each light was before you first moved it here: picking that place again gives exactly it back)
  if (!S.placeWas || S.page !== "setup" || S.setupTab !== "lights") S.placeWas = {};
  const rows = sorted.map(d => {
    const meta = stripMeta(d);
    const dropped = drops(d);
    const channels = channelsOf(d);
    const firstOfWled = d.controller && S.data.devices.find(x => x.controller === d.controller) === d;
    const warnDot = (!d.online && meta.warn) || dropped;
    const dotClass = "dev-dot" + (warnDot ? " is-warn" : d.online ? " is-on" : "");
    const dotWord = !d.online ? (meta.warn ? "Needs attention" : "Not connected") : dropped ? "Keeps dropping off" : "Connected";
    // (one line: what it is, then only what is out of the ordinary)
    const word = lightWord(d);          // (not said again under a light that is called just that: "Keyboard")
    const said = [word.toLowerCase() === d.name.toLowerCase() ? "" : word, isLocked(d.id) ? "Left alone" : "", d.hidden ? "Hidden" : "",
      d.touch && d.touch.on ? "Touch actions on" : ""].filter(Boolean).join(" · ");
    const why = [!d.online ? meta.text : "",
      dropped ? `Dropped ${d.drops.count} times ${dropWhen(d)}, last at ${clockTime(d.drops.last)}` : "",
      channels ? channels.warn : ""].filter(Boolean).join(" · ");
    const line = h("span", { class: "light-line" },
      h("span", { class: dotClass, role: "img", "aria-label": dotWord, title: dotWord }),
      h("span", { class: "light-words" }, h("span", { class: "dev-name", text: d.name }),
        h("span", { class: "dev-sub", text: said, title: [said, lightAddress(d)].filter(Boolean).join(" · ") })));
    const fold = foldable("light:" + d.id, line, ...lightBody(d, channels, firstOfWled));
    if (why) fold.querySelector("summary").append(h("span", { class: "dev-sub is-warn dev-why", text: why }));
    // (beside the line, not in it: a summary holds no controls. What needs you stays on the row.)
    const side = h("div", { class: "dev-side light-side" }, placeTape(d),
      d.paired === false ? h("button", { class: "btn btn-primary", type: "button", text: "Pair", "aria-label": `Pair ${d.name}`, onclick: () => openPairDialog(d) }) : null,
      dropped ? h("button", { class: "btn", type: "button", text: "What to do", "aria-label": `What to do about ${d.name} dropping off`,
        onclick: () => openDropAdvice([d]) }) : null,
      h("button", {
        class: "btn", type: "button", text: "Find", disabled: !d.online,
        title: "Flash this light for a few seconds so you can see which one it is",
        "aria-label": `Find ${d.name}: flash it for a few seconds`,
        onclick: () => findLight(d),
      }));
    return h("div", { class: "dev-row light-row" + (d.paired === false ? " has-pair" : "") + (dropped ? " has-advice" : "") }, fold, side);
  });
  const settings = S.data.settings;
  if (!S.lightsFirst || S.page !== "setup" || S.setupTab !== "lights") S.lightsFirst = lightsChanged(settings);
  const glide = h("label", { class: "toggle-row" }, h("span", { text: "When a light changes to a new color or preset" }),
    h("select", { "aria-label": "How lights change", onchange: async e => {
        const r = await callRaw("set_setting", "glide", e.target.value);
        if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
        S.settingsSig = ""; refresh(true); } },
      [["instant", "Change at once"], ["smooth", "Glide (a third of a second)"], ["slow", "Fade slowly (two seconds)"]]
        .map(([v, t]) => h("option", { value: v, text: t, selected: v === (settings.glide || "smooth") }))));
  const white = h("label", { class: "toggle-row", "data-find": "white_leds" }, h("span", { text: "Use the white LEDs of lights that have them" }),
    h("input", { type: "checkbox", class: "switch", checked: settings.white_leds !== false,
      onchange: async e => { await call("set_setting", "white_leds", e.target.checked); S.settingsSig = ""; refresh(true); } }));
  return h("section", { class: "set-section", id: "set-lights" },
    h("h3", {}, "Lights", h("span", { class: "section-tools" },
      h("button", { class: "btn", type: "button", id: "find-lights", text: "Find new lights",
        title: "Look for lights on your network again",
        onclick: async () => { if (await callDone("search")) toast("Looking for lights on your network…"); } }))),
    countLine ? h("p", { class: "hint light-count", text: countLine }) : null,
    rows.length ? rows : h("p", { class: "hint", text: "No lights found yet. Check that they are on and on the same Wi-Fi or network as this PC, then press Find new lights." }),
    addSection(),
    rows.length ? groupsPart() : null,
    appTucked("lights-more", [["glide", "how lights change", glide], ["white_leds", "white LEDs", white]], [moreInfo("lights",
      "Open a light's line to rename or balance it, say where it is, leave it alone or hide it, and set the LED count of a fan channel. Its address is at the bottom. A light that doesn't show up can be added by its IP address with Add by address.",
      "Dragging a slider or the color wheel always follows your hand at once, and effects move by themselves. Some lights (Govee, WiZ, Elgato, Magic Home, Twinkly) change at once whatever you pick.",
      "Warm white, Reading, Follow the sun and other whites are made by the white LEDs of Hue, LIFX, WiZ, Govee, Yeelight, Nanoleaf and Shelly RGBW lights: brighter and cleaner than a white mixed from red, green and blue. Any other color is sent as before. Switch the white LEDs off if you prefer the mixed white.")],
      { shown: S.lightsFirst, also: ["how it works"] }));
}

/* ---- your own groups: "Desk", "Bed", "Living room"... Home, the phone, the tray and links use them ---- */

const MAX_GROUPS = 12;

function groupsPart() {
  const groups = S.data.groups || [];
  const rows = groups.map((g, i) => {
    const names = g.ids.map(id => byId(id)).filter(Boolean).map(d => d.name);
    const away = g.ids.length - names.length;
    const sub = names.length ? `${plural(names.length, "light")}: ${names.join(", ")}` : "No lights right now";
    const said = sub + (away && names.length ? ` (and ${away} that ${away === 1 ? "isn't" : "aren't"} here now)` : "");
    return h("div", { class: "dev-row" },
      h("div", { class: "dev-head" },
        h("div", { class: "dev-main" },
          h("div", { class: "dev-line" }, h("span", { class: "group-row-name", text: g.name })),
          h("div", { class: "dev-sub", text: said, title: said })),
        h("div", { class: "dev-side" },
          h("button", { class: "btn", type: "button", text: "Edit", "aria-label": `Edit ${g.name}`, onclick: () => openGroupDialog(g) }),
          moreButton(g.name, () => [
            { text: "Move up", label: `Move ${g.name} up`, disabled: i === 0, run: async () => { await call("move_group", g.name, -1); refresh(true); } },
            { text: "Move down", label: `Move ${g.name} down`, disabled: i === groups.length - 1, run: async () => { await call("move_group", g.name, 1); refresh(true); } },
            { text: "Delete…", label: `Delete ${g.name}`, quiet: true, rule: true, run: () => confirmDeleteGroup(g.name) },
          ]))));
  });
  return h("section", { class: "your-groups" },
    h("div", { class: "groups-head" },
      h("h4", {}, "Your groups", groups.length ? null : h("span", { class: "count", text: " · none yet" })),
      h("button", { class: "btn", type: "button", text: "Make a group", disabled: groups.length >= MAX_GROUPS, onclick: () => openGroupDialog(null) })),
    groups.length >= MAX_GROUPS ? h("p", { class: "hint", text: `You can have ${MAX_GROUPS} groups at most.` }) : null,
    groups.length ? null : h("p", { class: "hint", text: "Put lights under one name, like Desk or Bed, to switch them with one button." }),
    rows);
}

function confirmDeleteGroup(name) {
  openModal({
    title: `Delete “${name}”?`,
    body: h("div", {}, h("p", { class: "hint", text: "The group is removed from Home, your phone and the tray menu. Your lights don't change." }),
      usedByLine("group_uses", name)),
    onClose: usedByGone,
    ok: "Delete group",
    onOk: async () => { await call("delete_group", name); refresh(true); return true; },
  });
}

/** The window to make a group (`group` is null) or change one: a name and the lights to tick, in
 *  the same list as when saving a preset. Lights that are gone right now stay in the group. */
function openGroupDialog(group) {
  const input = h("input", { class: "text-input", style: "width:100%", placeholder: "e.g. Desk", maxlength: "24", "aria-label": "Group name", value: group ? group.name : "" });
  const ticked = new Set(group ? group.ids : []);
  const pick = lightPicker(pcFirst(visible()), { ticked: d => ticked.has(d.id), onChange: n => { $("#modal-ok").disabled = !n; } });
  openModal({
    title: group ? `Edit “${group.name}”` : "Make a group",
    body: h("div", {}, h("p", { class: "hint", style: "margin-bottom:12px", text: "Choose a name and tick the lights that belong in it." }), input, pick.quick, pick.count, pick.list),
    ok: group ? "Save group" : "Make group",
    onOk: async () => {
      const name = input.value.trim();
      if (!name) return "Give the group a name.";
      const ids = pick.ids();
      if (!ids.length) return "Choose at least one light.";
      let r;
      if (!group) r = await callRaw("create_group", name, ids);
      else {
        r = name === group.name ? { ok: true } : await callRaw("rename_group", group.name, name);
        if (r.ok !== false) { group = { ...group, name }; r = await callRaw("set_group_lights", name, ids); }   // (renamed: a retry goes by the new name)
      }
      if (!r || r.ok === false) return (r && r.error) || "That didn't work.";
      toast(group ? `Saved ${name}` : `Made ${name}`);
      refresh(true);
      return true;
    },
  });
  pick.sync();
  setTimeout(() => input.focus(), 30);
  input.addEventListener("keydown", e => { if (e.key === "Enter") $("#modal-ok").click(); });
}

/** Touch actions of a Nanoleaf: what a tap, a double tap or a swipe on its panels does (off until you switch it on). */
const TOUCH_GESTURES = [["tap", "Tap"], ["double", "Double tap"], ["up", "Swipe up"], ["down", "Swipe down"], ["left", "Swipe left"], ["right", "Swipe right"]];

function touchBlock(d) {
  const t = d.touch;
  if (!t) return null;
  const choices = (S.data.touchChoices || []).map(c => [c[0], c[1]])
    .concat(presetGroups(p => "preset:" + p.name, p => "Preset " + p.name));
  const selects = {};
  const save = async () => {
    if (toggle.checked && !t.on) (S.unfolded = S.unfolded || new Set()).add("touch:" + d.id);      // (switched on: its choices show)
    const actions = {};
    for (const [g] of TOUCH_GESTURES) actions[g] = selects[g].value;
    const r = await callRaw("set_nanoleaf_touch", d.id, toggle.checked, actions);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = ""; refresh(true);
  };
  const toggle = h("input", { type: "checkbox", class: "switch", checked: !!t.on, "aria-label": `Touch actions on ${d.name}`, onchange: save });
  const rows = TOUCH_GESTURES.map(([g, label]) => {
    const current = (t.actions || {})[g] || "none";
    selects[g] = h("select", { "aria-label": `${label} on ${d.name}`, onchange: save },
      optionNodes(choices, current));
    return h("label", { class: "toggle-row touch-row" }, h("span", { text: label }), selects[g]);
  });
  return h("div", { class: "touch-block", role: "group", "aria-label": `Touch actions of ${d.name}`, "data-find": "nanoleaf_touch" },
    h("label", { class: "toggle-row" }, h("span", { text: "Touch actions (beta)" }), toggle),
    h("p", { class: "hint", style: "font-size: 12px",
      text: t.on ? "With a double tap set, a single tap waits a moment to see if a second one follows."
        : "Needs panels that feel touch (Shapes, Canvas, Lines, Elements)." }),
    t.on ? foldable("touch:" + d.id, "Taps and swipes", ...rows) : null);
}

/** "Balanced: warmer, 70% at full, colors in GRB order" for a light that has something set; nothing for one that hasn't. */
function balanceHint(d) {
  const b = d.balance;
  if (!b) return "";
  const order = b.order && b.order !== "RGB" ? b.order : "";
  if (!b.warmth && (b.max ?? 100) >= 100 && !order) return "";
  const parts = [b.warmth > 0 ? "warmer" : b.warmth < 0 ? "cooler" : "", (b.max ?? 100) < 100 ? `${b.max}% at full` : "",
    order ? `colors in ${order} order` : ""].filter(Boolean);
  return `Balanced: ${parts.join(", ")}`;
}

/** The order a light is wired in, from what you see on it. `current` is the order it is set to now
    (the test already goes through it); `seenRed` and `seenGreen` are what the light showed while
    Glowstage showed red and green ("R", "G" or "B"). Blue is whatever is left. Slot i of what the
    light is sent carries the channel `current[i]` and shows `seen[that channel]`, so the order the
    light uses is those seen colors in slot order. Null when the two answers can't both be true. */
function orderFromSightings(current, seenRed, seenGreen) {
  if (!seenRed || !seenGreen || seenRed === seenGreen) return null;
  const seen = { R: seenRed, G: seenGreen, B: "RGB".replace(seenRed, "").replace(seenGreen, "") };
  return [...current].map(c => seen[c]).join("");
}

/** Match one light against the others: its white (cooler to warmer) and what full brightness means
    for it. Changes show while you drag; "Show white" holds a plain white on this light while the
    window is open, so you can put it next to the others. "Test colors" shows red, green and blue in
    turn, and two questions about what you saw set the light's color order. Closing puts the light back. */
function openBalanceDialog(d) {
  const start = d.balance || { warmth: 0, max: 100 };
  const cur = { warmth: start.warmth || 0, max: start.max ?? 100, order: start.order || "RGB" };
  const warmthText = v => v === 0 ? "As it comes" : v > 0 ? `Warmer ${v}` : `Cooler ${-v}`;
  const warmth = h("input", { type: "range", min: "-50", max: "50", step: "1", value: String(cur.warmth), "aria-label": `White balance of ${d.name}` });
  const warmthVal = h("span", { class: "num muted balance-val" });
  const top = h("input", { type: "range", min: "20", max: "100", step: "1", value: String(cur.max), "aria-label": `Brightness at 100% of ${d.name}` });
  const topVal = h("span", { class: "num muted balance-val" });
  const orderVal = h("span", { class: "muted" });
  const foldOrder = h("span", { class: "muted" });
  const sync = () => {
    warmthVal.textContent = warmthText(cur.warmth);
    warmth.setAttribute("aria-valuetext", warmthText(cur.warmth));
    topVal.textContent = `${cur.max}%`;
    top.setAttribute("aria-valuetext", `${cur.max} percent`);
    orderVal.textContent = cur.order === "RGB" ? "Color order: as it comes" : `Color order: ${cur.order}`;
    foldOrder.textContent = cur.order === "RGB" ? "" : `Now ${cur.order} order`;
    // (a Reset with nothing to reset keeps its room, so its row doesn't jump)
    resetWarmth.className = cur.warmth === 0 ? "link-btn balance-reset is-idle" : "link-btn balance-reset";
    resetTop.className = cur.max === 100 ? "link-btn balance-reset is-idle" : "link-btn balance-reset";
    resetOrder.hidden = cur.order === "RGB";
  };
  let saveFailed = false;
  const save = async () => {
    const r = await callRaw("set_balance", d.id, cur.warmth, cur.max);
    const bad = !r || r.ok === false;
    if (bad && !saveFailed) toast((r && r.error) || "Couldn't save that", true);      // (once, not at every step of the drag)
    saveFailed = bad;
    return r;
  };
  const saveSoon = throttle(save, 90);          // (a few times a second while dragging, the last value always)
  warmth.addEventListener("input", () => { cur.warmth = Number(warmth.value); sync(); saveSoon(); });
  top.addEventListener("input", () => { cur.max = Number(top.value); sync(); saveSoon(); });
  // (the button is out of sight after its click: the focus goes to its slider)
  const resetWarmth = h("button", { type: "button", text: "Reset", "aria-label": "Reset white balance",
    onclick: () => { warmth.value = "0"; cur.warmth = 0; sync(); save(); warmth.focus(); } });
  const resetTop = h("button", { type: "button", text: "Reset", "aria-label": "Reset brightness at 100%",
    onclick: () => { top.value = "100"; cur.max = 100; sync(); save(); top.focus(); } });
  let white = false;
  const showWhite = h("input", { type: "checkbox", class: "switch", id: "balance-white", "aria-label": "Show white on this light", disabled: !d.online,
    onchange: async e => {
      const box = e.target;
      const r = await callRaw("show_white", d.id, box.checked);
      if (!r || r.ok === false) { box.checked = !box.checked; toast((r && r.error) || "That didn't work", true); return; }
      white = box.checked;
    } });

  // ---- the color test and the color order
  const COLOR_NAMES = { R: "Red", G: "Green", B: "Blue" };
  const orderChoice = label => {
    const sel = h("select", { "aria-label": label },
      h("option", { value: "", text: "Pick one" }),
      Object.entries(COLOR_NAMES).map(([v, t]) => h("option", { value: v, text: t })));
    sel.addEventListener("change", applyOrder);
    return sel;
  };
  const seenRed = orderChoice("What this light shows when Glowstage shows red");
  const seenGreen = orderChoice("What this light shows when Glowstage shows green");
  const orderNote = h("p", { class: "control-hint balance-note", role: "status" });
  const setOrder = async order => {
    const r = await callRaw("set_color_order", d.id, order);
    if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return false; }
    cur.order = order; seenRed.value = ""; seenGreen.value = ""; sync();
    return true;
  };
  async function applyOrder() {
    if (!seenRed.value || !seenGreen.value) { orderNote.textContent = ""; return; }
    const next = orderFromSightings(cur.order, seenRed.value, seenGreen.value);
    if (!next) { orderNote.textContent = "Red and green can't look the same. Run the test again and look closely."; return; }
    if (next === cur.order) { orderNote.textContent = "Those colors already match."; seenRed.value = ""; seenGreen.value = ""; return; }
    if (await setOrder(next)) orderNote.textContent = `Color order set to ${next}. Run Test colors again: red should look red.`;
  }
  const resetOrder = h("button", { class: "link-btn", type: "button", text: "Reset", "aria-label": "Reset color order",
    onclick: async () => { if (await setOrder("RGB")) orderNote.textContent = ""; } });
  const nowText = h("span", { class: "balance-now", "aria-live": "polite" });
  let testing = false, poll = null;
  const testBtn = h("button", { class: "btn", type: "button", text: "Test colors", disabled: !d.online });
  const testEnded = () => {
    testing = false; clearInterval(poll); poll = null;
    testBtn.textContent = "Test colors"; nowText.textContent = "";
  };
  const watchTest = async () => {
    const r = await callRaw("color_test_step", d.id);
    const step = r && r.ok !== false ? r.result : "";
    if (!testing) return;
    if (step) nowText.textContent = `Now: ${step}`; else testEnded();
  };
  testBtn.addEventListener("click", async () => {
    if (testing) { testEnded(); await callRaw("color_test", d.id, false); return; }
    testBtn.disabled = true;                    // (a second click while the first is on its way would start a second timer)
    let r;
    try { r = await callRaw("color_test", d.id, true); } finally { testBtn.disabled = !d.online; }
    if (!r || r.ok === false) { toast((r && r.error) || "That didn't work", true); return; }
    showWhite.checked = false; white = false;   // (the test takes over from the white)
    testing = true; testBtn.textContent = "Stop test"; nowText.textContent = "Now: red";
    clearInterval(poll);
    poll = setInterval(watchTest, 300);
  });
  sync();
  openModal({
    title: `Balance ${d.name}`,
    body: h("div", { class: "balance-dialog" },
      h("h3", { class: "balance-part", text: "Match your other lights" }),
      h("label", { class: "check-row", for: "balance-white" },
        h("span", { class: "check-text" }, h("span", { class: "check-name", text: "Show white on this light" }),
          h("span", { class: "muted", text: d.online ? "A plain white to compare, while this window is open." : "This light isn't answering." })),
        showWhite),
      h("div", { class: "balance-slide" }, h("span", { text: "White balance" }), warmth, warmthVal, resetWarmth,
        h("span", { class: "balance-ends muted", "aria-hidden": "true" }, h("span", { text: "Cooler" }), h("span", { text: "Warmer" }))),
      h("div", { class: "balance-slide" }, h("span", { text: "Brightness at 100%" }), top, topVal, resetTop),
      h("details", { class: "fold balance-wrong", open: cur.order === "RGB" ? null : "" },
        h("summary", {}, h("span", { class: "balance-part", text: "Wrong colors?" }), foldOrder),
        h("div", { class: "fold-body" },
          h("ol", { class: "balance-steps" },
            h("li", {}, h("div", { class: "balance-row" }, testBtn, nowText)),
            h("li", {},
              h("label", { class: "balance-row" }, h("span", { text: "When Glowstage shows red, this light shows" }), seenRed),
              h("label", { class: "balance-row" }, h("span", { text: "When it shows green, it shows" }), seenGreen))),
          orderNote,
          h("div", { class: "balance-row" }, orderVal, resetOrder),
          h("p", { class: "control-hint", text: "Built-in effects keep their own colors." })))),
    ok: "Done",
    cancel: false,
    onOk: () => true,
    onClose: async () => {
      await save();                       // (the last value, and before the light goes back to what it showed)
      const wasTesting = testing;
      testEnded();
      if (wasTesting) await callRaw("color_test", d.id, false);
      if (white) await callRaw("show_white", d.id, false);
      refresh(true);
    },
  });
}

/* Setup → Lights → Connections: a short list, one line per connection (a bridge or hub, OpenRGB, Razer, SteelSeries): name, state and its
   button. What needs you comes first (a bridge to pair or one that doesn't answer, OpenRGB that failed or isn't running, Razer or
   SteelSeries that is on and not connected), then what is connected. What you don't use (OpenRGB not installed, Razer
   or SteelSeries off) is together under "More to connect: …", open when nothing is connected. The rest of a row (ticks, stop, restart, how it
   works) is behind the row's own line; a bridge's other actions are in its More menu. Each part keeps its own id (set-hubs on the first
   bridge, set-pc, set-razer, set-steelseries), and SETUP_ROWS says which section it sits in.
   Where a row goes is decided when the tab is drawn anew and then held while you look at it (S.connFirst), so switching one on never
   moves it away from under the pointer. */
function connPlaces() {
  const o = S.data.openrgb, r = S.data.razer || {}, s = S.data.steelseries || {};
  const { busy, inst } = installNeeded(o);
  const bySwitch = (on, status) => !on ? "more" : status === "connected" ? "up" : "needs";
  const now = {
    pc: o.status === "connected" ? "up" : o.path || busy || inst.state === "failed" ? "needs" : "more",
    razer: bySwitch(r.on, r.status),
    steelseries: bySwitch(s.on, s.status),
  };
  for (const hb of S.data.hubs || []) now["hub:" + hb.id] = hb.paired === false || !hb.online ? "needs" : "up";
  if (!S.connFirst || S.page !== "setup" || S.setupTab !== "lights") {
    S.connFirst = { at: now, open: !Object.values(now).includes("up") };
  }
  for (const [key, where] of Object.entries(now)) if (!(key in S.connFirst.at)) S.connFirst.at[key] = where;      // (a new one: by how it is now)
  return S.connFirst;
}

function connectionsSection() {
  const { at, open } = connPlaces();
  const rows = [...hubsSection(), ...[["pc", "OpenRGB", openrgbSection], ["razer", "Razer", razerSection], ["steelseries", "SteelSeries", steelseriesSection]]
    .map(([key, short, draw]) => ({ key, short, row: draw() }))];
  const where = name => rows.filter(x => at[x.key] === name);
  const more = where("more");
  const first = rows.find(x => x.key.startsWith("hub:") && at[x.key] === "needs") || rows.find(x => x.key.startsWith("hub:"));
  if (first) first.row.setAttribute("id", "set-hubs");
  return h("section", { class: "set-section", id: "set-connections" },
    h("h3", { text: "Connections" }),
    h("p", { class: "hint", text: "Bridges, hubs and the apps that light your PC." }),
    where("needs").map(x => x.row), where("up").map(x => x.row),
    more.length ? h("div", { class: "conn-more" }, foldableIf("conn:more", "More to connect: " + more.map(x => x.short).join(", "), open,
      more.map(x => x.row))) : null);
}

/** One connection: `status` after the name, `control` on the right, `line` only when there is something to act on. With a `fold`
    ({ key, needed, body }) the line itself opens to the body, from the start when `needed`, like a game's row. */
function connRow(id, name, lit, status, line, control, fold) {
  const title = h("span", { class: "status-line" }, h("span", { class: "dev-dot" + (lit ? " is-on" : "") }), h("strong", { text: name }),
    h("span", { class: "muted", text: " · " + status }));
  const note = line ? h("p", { class: "hint game-line", text: line }) : null;
  const side = h("div", { class: "game-control" }, control);                  // (outside the fold's line: a summary holds no controls)
  return h("div", { class: "conn-row" + (fold ? " has-fold" : ""), id, "data-find": id || "set-hubs" },     // (without an id: a bridge or hub)
    fold ? [foldableIf(fold.key, title, fold.needed, ...fold.body), side, note]
      : h("div", { class: "game-row" }, h("div", { class: "game-main" }, title, note), side));
}

/** The bridges and hubs, a row each. */
function hubsSection() {
  return (S.data.hubs || []).map(hb => {
    const dr = driverOf(hb.kind);
    const hubName = hb.name || (dr ? dr.title : hb.kind);
    const what = [dr ? dr.title : hb.kind, hb.host].filter(Boolean).join(" · ");
    // (one line: what is wrong and which bridge it is, together)
    const status = hb.paired === false ? "Not paired · " + what : hb.online ? `Connected · ${hb.lights} light${hb.lights === 1 ? "" : "s"}`
      : [hb.error || "Offline", what].join(" · ");
    const row = connRow(null, hubName, hb.online, status, "",
      [hb.paired === false ? h("button", { class: "btn btn-primary", type: "button", text: "Pair", "aria-label": `Pair ${hubName}`, onclick: () => openPairDialog(hb) }) : null,
        hb.kind === "dmx" ? h("button", { class: "btn", type: "button", text: "Edit fixtures", "aria-label": `Edit fixtures of ${hubName}`, onclick: () => openDmxEditor(hb) }) : null,
        moreButton(hubName, () => [{ text: "Forget…", label: `Forget ${hubName}`, hint: what, quiet: true,
          title: "Remove it and its lights from Glowstage", run: () => confirmForgetHub(hb, hubName) }])]);
    return { key: "hub:" + hb.id, short: hubName, row };
  });
}

/** Forgetting a bridge takes its lights with it: asked first. */
function confirmForgetHub(hb, hubName) {
  const lights = hb.lights ? `its ${hb.lights} light${hb.lights === 1 ? "" : "s"}` : "its lights";
  openModal({
    title: `Forget ${hubName}?`,
    body: h("p", { class: "hint", text: hb.kind === "dmx"
      ? `Glowstage removes it and ${lights}. To use them again you add it and its fixtures again.`
      : `Glowstage removes it and ${lights}. It comes back if Glowstage finds it again; you may have to pair it again.` }),
    ok: "Forget",
    onOk: async () => { await call("forget", hb.id); refresh(true); return true; },
  });
}

/** "Missing a light?" under the last light: its button opens the form to add one by its address. */
function addSection() {
  const list = S.data.drivers || [];
  if (!list.find(x => x.kind === S.addForm.kind) && list.length) S.addForm.kind = list[0].kind;
  const dr = list.find(x => x.kind === S.addForm.kind);
  const kind = h("select", { "aria-label": "Brand" },
    list.map(x => h("option", { value: x.kind, text: x.title + (x.beta ? " (beta)" : ""), selected: x.kind === S.addForm.kind })));
  kind.addEventListener("change", () => { S.addForm = { kind: kind.value, values: {} }; renderSettings(true); });
  const inputs = (dr ? dr.fields : []).map(f => {
    const val = S.addForm.values[f.key] ?? "";
    const el = f.options
      ? h("select", { "aria-label": f.label }, f.options.map(o => h("option", { value: o, text: o, selected: (val || f.placeholder) === o })))
      : h("input", { class: "text-input", type: f.secret ? "password" : "text", placeholder: f.placeholder || "", value: val,
          "aria-label": f.label, autocomplete: "off", spellcheck: "false" });
    el.addEventListener("input", () => { S.addForm.values[f.key] = el.value; });
    el.addEventListener("change", () => { S.addForm.values[f.key] = el.value; });
    if (f.options && !val) S.addForm.values[f.key] = el.value;
    return [h("span", { text: f.label }), el];
  });
  const add = h("button", {
    class: "btn btn-primary", type: "button", text: "Add light",
    onclick: async () => {
      const values = { ...S.addForm.values };
      const missing = (dr ? dr.fields : []).find(f => !f.options && !f.label.includes("empty") && !String(values[f.key] || "").trim());
      if (missing) return toast(`Fill in ${missing.label.toLowerCase()}.`, true);
      add.disabled = true;
      const r = await callRaw("add_device", S.addForm.kind, values);
      add.disabled = false;
      if (!r.ok) return toast(`Couldn't add it: ${r.error}`, true);
      toast(`${dr ? dr.title : "Light"} added`);
      S.addForm.values = {};
      refresh(true);
      renderSettings(true);
    },
  });
  const form = foldable("conn:add", "Brand and address",
    h("div", { class: "form-grid" }, h("span", { text: "Brand" }), kind, inputs.flat()),
    dr && dr.beta ? h("p", { class: "hint", style: "margin-top:8px; font-size:12px",
      text: `${dr.title} support is new: if something doesn't work, open an issue on the project page.` }) : null,
    dr && dr.pairing ? h("div", { class: "pairing", text: dr.pairing }) : null,
    h("div", { class: "form-actions" }, add));
  // (the button opens and closes the form under the line: the brand, where it is, and Add light)
  const open = h("button", { class: "btn", type: "button", text: "Add by address", "aria-expanded": String(S.unfolded.has("conn:add")),
    onclick: () => { form.open = !form.open; open.setAttribute("aria-expanded", String(form.open)); if (form.open) kind.focus(); } });
  form.addEventListener("toggle", () => open.setAttribute("aria-expanded", String(form.open)));   // (a jump opens it too)
  return h("div", { id: "add-section", class: "add-light", "data-find": "add-section" },
    h("div", { class: "add-line" }, h("span", { text: "Missing a light?" }), open), form);
}

function openrgbSection() {
  const o = S.data.openrgb;
  const ok = o.status === "connected";
  const getting = installNeeded(o).needed;                  // (installBlock draws itself only then)
  const pcCount = S.data.devices.filter(d => d.kind === "openrgb" && d.online).length;
  const restart = elevated => async () => {
    if (await callDone("openrgb_restart", elevated)) toast(elevated ? "Restarting OpenRGB as administrator. Approve the Windows prompt." : "Restarting OpenRGB");
    setTimeout(() => refresh(true), 1500);
  };
  const auto = h("input", { type: "checkbox", class: "switch", checked: o.autoLaunch,
    onchange: async e => { await call("set_openrgb_option", "auto_launch", e.target.checked); S.settingsSig = ""; refresh(true); } });   // (a refused one: the switch goes back)
  const status = ok ? `Connected · ${pcCount ? `${pcCount} PC device${pcCount === 1 ? "" : "s"}` : "no PC devices found yet"}`
    : !o.path ? "Not installed" : "Not connected";
  const line = ok || getting ? "" : (o.message || o.status);                 // (only what you can act on)
  // (the one button on the line: Get OpenRGB while it isn't here, or Start when it isn't running; Stop is in the fold)
  const control = getting ? installButton(o)
    : ok ? null : h("button", { class: "btn btn-primary", type: "button", text: "Start OpenRGB", onclick: restart(false) });
  const body = [
    getting ? null : h("p", { class: "hint", text: "OpenRGB lights the RGB inside your PC." }),     // (the install block says it itself)
    o.portNote ? h("p", { class: "hint", text: o.portNote }) : null,
    installBlock(o, false),
    o.path ? h("p", { class: "hint", style: "margin-bottom:12px",
      text: o.pawnio
        ? "Memory (RAM) and some motherboard lighting need OpenRGB as administrator."
        : "Memory (RAM) lighting needs the PawnIO driver (pawnio.eu) and OpenRGB as administrator." }) : null,
    o.path || ok ? h("div", { class: "dev-actions", style: "padding-left:0" },
      o.path ? [h("button", { class: "btn btn-primary", type: "button", text: "Restart as administrator", onclick: restart(true) }),
        h("button", { class: "btn", type: "button", text: "Restart normally", onclick: restart(false) })] : null,
      ok ? h("button", { class: "btn btn-quiet", type: "button", text: "Stop OpenRGB", onclick: async () => { await call("openrgb_stop"); refresh(true); } }) : null) : null,
    o.path ? h("label", { class: "toggle-row" }, h("span", { text: "Start OpenRGB automatically" }), auto) : null,
    o.path ? h("p", { class: "path mono", text: o.path }) : null];
  return connRow("set-pc", "PC lighting (OpenRGB)", ok, status, line, control, { key: "conn:pc", needed: getting || !ok, body });
}

/* Razer devices through Razer Synapse's Chroma SDK (devices/razer_chroma.py): its own row under OpenRGB. */
function razerSection() {
  const r = S.data.razer || { types: [], kinds: [] };
  const save = async (on, types) => {
    const res = await callRaw("razer_set", on, types);
    if (!res || res.ok === false) toast((res && res.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const toggleType = (id, yes) => save(!!r.on, r.kinds.map(k => k.id).filter(k => k === id ? yes : (r.types || []).includes(k)));
  const ok = r.status === "connected";
  const status = !r.on ? "Off" : ok ? `${r.text} · ${r.lights} of ${(r.types || []).length} answering` : (r.text || "Starting...");
  const ticks = r.on ? [
    h("p", { class: "hint", text: "Tick the devices you have." }),
    h("div", { class: "check-list", role: "group", "aria-label": "Razer devices you have" },
      (r.kinds || []).map(k => h("label", { class: "check-row" }, h("span", { text: k.name.replace(/^Razer /, "") }),
        h("input", { type: "checkbox", checked: (r.types || []).includes(k.id), "aria-label": k.name,
          onchange: e => toggleType(k.id, e.target.checked) }))))] : [];
  const about = ["Lights them through Synapse. Synapse's own lighting for them pauses while this is on.",
    "Razer Synapse holds Razer keyboards, mice, headsets and mouse mats, so OpenRGB can't reach them. Glowstage lights them through Synapse's Chroma SDK instead, which needs Razer Synapse running with its Chroma Connect module.",
    "Switch it off, or quit Glowstage, and Synapse takes the devices back. Synapse can't say which devices are connected, so you tick the ones you have."];
  return connRow("set-razer", "Razer devices (beta)", r.on && ok, status, "",
    h("input", { type: "checkbox", class: "switch", checked: !!r.on, "aria-label": "Light my Razer devices through Synapse",
      onchange: e => save(e.target.checked, r.types || []) }),
    { key: "conn:razer", needed: !!r.on && !ok, body: [...ticks, ...about.map(text => h("p", { class: "hint", text }))] });
}

/* SteelSeries keyboards, mice and headsets through SteelSeries GG (devices/steelseries.py). Off until
   switched on, because the lights then replace GG's own effects on the devices that are ticked. */
function steelseriesSection() {
  const s = S.data.steelseries || { on: false, types: [], available: [], status: "off", message: "" };
  const save = async (on, types) => {
    const r = await callRaw("steelseries_set", on, types);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const ids = (s.available || []).map(x => x.id);
  const ticks = (s.available || []).map(t => h("label", { class: "toggle-row" }, h("span", { text: t.title }),
    h("input", { type: "checkbox", checked: s.types.includes(t.id), "aria-label": t.title,
      onchange: e => save(true, ids.filter(id => id === t.id ? e.target.checked : s.types.includes(id))) })));
  const ok = s.status === "connected";
  const about = ["Lights them through GG. Glowstage's colors replace GG's own on the devices you tick.",
    "When SteelSeries GG is running it holds your SteelSeries keyboard, mouse and headset, and OpenRGB can't reach them. Glowstage talks to GG instead, through the lighting connection SteelSeries made for apps like this. It only talks to GG on this PC.",
    "Switch it off and GG's lighting comes back. Mice and headsets with two zones can't be told apart, so with the headset ticked it gets them. SteelSeries support is new: if something doesn't work, open an issue on the project page."];
  return connRow("set-steelseries", "SteelSeries devices (beta)", s.on && ok, !s.on ? "Off" : (s.message || s.status), "",
    h("input", { type: "checkbox", class: "switch", checked: !!s.on, "aria-label": "Light my SteelSeries devices through GG",
      onchange: e => save(e.target.checked, s.types) }),
    { key: "conn:steelseries", needed: !!s.on && !ok, body: [s.on ? h("div", {}, ticks) : null, ...about.map(text => h("p", { class: "hint", text }))] });
}

/* "Get OpenRGB": only when it isn't on this PC yet, or while it's being fetched. */
function installNeeded(o) {
  const inst = o.install || { state: "idle" };
  const busy = inst.state === "downloading" || inst.state === "unpacking";
  return { inst, busy, needed: !(o.path && !busy && inst.state !== "failed") };
}

function installButton(o) {
  const { inst, busy } = installNeeded(o);
  return busy ? null : h("button", { class: "btn btn-primary", type: "button", text: inst.state === "failed" ? "Try again" : `Get OpenRGB ${inst.version || ""}`.trim(),
    onclick: async () => { await call("openrgb_install"); refresh(true); } });
}

/** The words, the bar and the message of the install; `button` false when the row draws the button itself (the welcome tour keeps its own). */
function installBlock(o, button = true) {
  const { inst, busy, needed } = installNeeded(o);
  if (!needed) return null;
  return h("div", { class: "install" },
    h("p", { class: "hint", style: "margin-bottom:10px",
      text: "OpenRGB runs the RGB inside your PC. Glowstage gets the official portable version (codeberg.org/OpenRGB, free and open source) and keeps it in its own folder." }),
    busy ? h("div", { class: "progress" }, h("span", { style: `width:${Math.round((inst.progress || 0) * 100)}%` })) : null,
    inst.message && inst.state !== "idle" ? h("p", { class: "hint", style: "font-size:12px", text: inst.message }) : null,
    busy || !button ? null : h("div", { class: "form-actions", style: "margin:0 0 10px" }, installButton(o)));
}

/* Schedule: a preset, on, off or the light show at set times on chosen days. */
const DAY_LETTERS = ["M", "T", "W", "T", "F", "S", "S"];
const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
/* Setup → Games: every game is one line: its fold arrow, dot, name and status, and its main control on the right. The row opens to
   what the lights do, how it works for that game (the game's data, what changes on the PC, safety) and its settings. A `note` (something
   still to do, or missing) stays under the closed row. A `problem` marks the dot; with no note to say what it is, it also opens the row
   (until you close it), where the settings that fix it are. */
function gameCard(find, name, lit, status, line, control, { extra, note, problem, what } = {}, ...info) {
  const dot = "dev-dot" + (problem ? " is-warn" : lit ? " is-on" : "");
  return h("div", { class: "league-card game-card", "data-find": find },
    foldableIf("game:" + find,
      h("span", { class: "status-line" }, h("span", { class: dot }), h("strong", { text: name }), h("span", { class: "muted", text: " · " + status }),
        // (what you get, only until the game is connected or on: then its state is what counts)
        what ? h("span", { class: "muted game-what", text: " · " + what }) : null),
      !!problem && !note,
      h("p", { class: "hint game-line", text: line }),
      ...info.map(text => h("p", { class: "hint", text })),
      extra),
    h("div", { class: "game-control" }, control),            // (outside the line: a summary holds no controls)
    note ? h("p", { class: "hint game-note", text: note }) : null);
}

/** Where a jump to a game's row puts the keyboard: its button or switch, or the line itself while that can't be used. */
function gameFocus(el) {
  if (!el || !el.matches || !el.matches(".game-card")) return null;
  return el.querySelector(":scope > .game-control > :not(:disabled)") || el.querySelector(":scope > details > summary");
}

/** A game whose file in the game's own folder has gone missing while it is connected. */
const gameFileGone = g => !!g.connected && g.fileThere === false;
/** A game that needs something from you: it says it has a problem, or its file is gone. */
const gameProblem = g => !!g.problem || gameFileGone(g);
/** A game that comes first on the tab: connected or switched on, found on this PC, or with a problem. */
const gameInUse = g => !!(g.found || g.connected || g.on || gameProblem(g));

/** The switch of a game that needs nothing on the PC (League, Elite, racing, War Thunder). */
function gameSwitch(label, on, onchange) {
  return h("input", { type: "checkbox", class: "switch", checked: !!on, "aria-label": label, onchange });
}

/** Connect or Disconnect, for the games that put a file on the PC (CS2, Dota 2, Rocket League). */
function gameConnect(g, connect, disconnect) {
  return g.connected
    ? h("button", { class: "btn btn-quiet", type: "button", text: "Disconnect", onclick: disconnect })
    : h("button", { class: "btn", type: "button", text: "Connect", disabled: !g.found, onclick: connect });
}

/* The games in use come first, the rest under "N more games" (all of them when none is in use). Which come first is decided when the
   tab is drawn anew and then held while you look at it (S.gamesFirst), so a row never moves away from under the pointer. */
function gamesSection() {
  const data = S.data.games || {};
  const cards = [["cs2", csCard], ["lol", leagueCard], ["dota", dotaCard], ["rl", rocketLeagueCard], ["racing", racingCard],
    ["elite", eliteCard], ["wt", warThunderCard]];
  if (!S.gamesFirst || S.page !== "setup" || S.setupTab !== "games") {
    const used = cards.filter(([key]) => gameInUse(data[key] || {}));
    S.gamesFirst = (used.length ? used : cards).map(([key]) => key);
  }
  const first = cards.filter(([key]) => S.gamesFirst.includes(key));
  const rest = cards.filter(([key]) => !S.gamesFirst.includes(key));
  return h("section", { class: "set-section", id: "set-games" },
    h("h3", { text: "Games" }),
    h("p", { class: "hint", text: "Your lights follow what happens in your game: health, bombs, goals." }),
    first.map(([, card]) => card()),
    rest.length ? h("div", { class: "games-more" }, foldableIf("games:more", `${rest.length} more ${rest.length === 1 ? "game" : "games"}`,
      rest.some(([key]) => gameProblem(data[key] || {})), ...rest.map(([, card]) => card()))) : null);
}

/* Setup → Games: Counter-Strike 2. Valve's game state integration: one small file in the game's cfg folder (games.py). */
function csCard() {
  const c = ((S.data.games || {}).cs2) || {};
  const status = !c.found ? "Not found on this PC"
    : !c.connected ? "Found on this PC"
    : c.inMatch ? `Playing along · ${c.team === "CT" ? "Counter-Terrorists" : c.team === "T" ? "Terrorists" : "in a match"}`
    : c.receiving ? "Connected · waiting for a match"
    : "Connected · starts when you open CS2";
  return gameCard("game-cs2", "Counter-Strike 2", c.connected, status, "Your team's color, health, flashes, the bomb and every kill.",
    gameConnect(c,
      async () => { if (await call("games_connect") !== undefined) toast("Connected: start CS2 and play"); refresh(true); },
      async () => { if (await callDone("games_disconnect")) toast("CS2 is disconnected"); refresh(true); }),
    { what: c.connected ? "" : "team color, health, kills, bomb",
      problem: gameFileGone(c), note: gameFileGone(c) ? "The small file in its cfg folder is gone. Disconnect, then Connect to put it back, and restart the game." : "" },
    "Your team's color, your health across the lights, white when you're flashed, the bomb blinking ever faster, a flash for every kill. When you leave the match your own look comes back.",
    "Uses Valve's own game state integration, the way RGB makers and stream overlays do: the game sends what happens to Glowstage on this PC, and nothing reads or changes the game, so it's safe for VAC.",
    "Connecting puts one small file in CS2's cfg folder. If CS2 was already running when you connected, restart it once.");
}

/* Setup → Games: League of Legends. Nothing to install: the game answers Riot's own live data API on this PC (lol.py). */
function leagueCard() {
  const l = ((S.data.games || {}).lol) || {};
  const status = !l.on ? "Off"
    : l.inMatch ? `In a match now · ${l.team === "ORDER" ? "blue side" : l.team === "CHAOS" ? "red side" : "playing along"}`
    : "On · starts when a match begins";
  return gameCard("game-lol", "League of Legends", l.on, status, "Your side's color, health, kills, objectives and the win.",
    gameSwitch("Play along with League of Legends", l.on, async e => {
      const on = e.target.checked;
      if (await call("games_lol", on) !== undefined) toast(on ? "On: start a match and play" : "League of Legends is off");
      S.settingsSig = "";
      refresh(true);
    }),
    { what: l.on ? "" : "team color, health, kills, dragons" },
    "Your side's color, your health across the lights, grey while you wait to respawn, a flash for your kills, your team's dragons, the baron and the herald, and gold when you win.",
    "Nothing to install. It uses Riot's own Live Client Data API: while you play, the game tells Glowstage on this PC your health and what happens in the match. Nothing reads or changes the game.");
}

/* Setup → Games: Dota 2. Valve's game state integration, like CS2: one small file in Dota's cfg folder, plus a Steam launch option the person adds. */
function dotaCard() {
  const d = ((S.data.games || {}).dota) || {};
  const status = !d.found ? "Not found on this PC"
    : !d.connected ? "Found on this PC"
    : d.inMatch ? `Playing along · ${d.team === "radiant" ? "Radiant" : d.team === "dire" ? "Dire" : "in a match"}`
    : d.receiving ? "Connected · waiting for a match"
    : "Connected · starts when you open Dota 2";
  return gameCard("game-dota", "Dota 2", d.connected, status, "Your side's color, day and night, health, kills, Roshan and the win.",
    gameConnect(d,
      async () => { if (await call("games_dota_connect") !== undefined) toast("Connected: add the launch option, then start Dota 2"); refresh(true); },
      async () => { if (await callDone("games_dota_disconnect")) toast("Dota 2 is disconnected"); refresh(true); }),
    { what: d.connected ? "" : "side color, day and night, health", problem: gameFileGone(d), note: gameFileGone(d) ? "The small file in its cfg folder is gone. Disconnect, then Connect to put it back, and restart the game."
      : d.connected && !d.receiving && !d.inMatch ? "Still to do: add the launch option -gamestateintegration in Steam, then restart Dota 2." : "" },
    "Your side's color, the day and night of the map, your health across the lights, grey while you wait to respawn, a flash for your kills and for Roshan, and gold when you win.",
    "Uses Valve's own game state integration, like for CS2: the game sends what happens, nothing reads or changes the game. Connecting puts one small file in Dota 2's cfg folder.",
    "Dota 2 only sends once you add one launch option: in Steam, right-click Dota 2, choose Properties, and under Launch options type -gamestateintegration. Glowstage doesn't change Steam for you. Restart Dota 2 after that.");
}

/* Setup → Games: Rocket League. Psyonix's Stats API, switched on in one line of the game's own ini file (rocket_league.py); the game then sends what happens to this PC. */
function rocketLeagueCard() {
  const r = ((S.data.games || {}).rl) || {};
  const status = !r.found ? "Not found on this PC"
    : !r.connected ? "Found on this PC"
    : r.inMatch ? `Playing along · ${r.team === "blue" ? "blue team" : r.team === "orange" ? "orange team" : "in a match"}`
    : r.receiving ? "Connected · waiting for the match"
    : "Connected · starts when a match begins";
  return gameCard("game-rl", "Rocket League", r.connected, status, "Your team's color, boost, goals, saves and the win.",
    gameConnect(r,
      async () => { if (await call("games_rl_connect") !== undefined) toast("Connected: restart Rocket League if it's open, then play"); refresh(true); },
      async () => { if (await callDone("games_rl_disconnect")) toast("Rocket League is disconnected: restart it if it's open"); refresh(true); }),
    { what: r.connected ? "" : "team color, boost, goals, saves", problem: gameFileGone(r), note: gameFileGone(r) ? "The Stats API setting in its ini file is gone. Disconnect, then Connect to put it back, and restart the game." : "" },
    "Your team's color, your boost as a bar across the lights, a ripple while you're supersonic, a sweep when your team scores, a flash for your saves and demolitions, grey while your car is demolished, a slow pulse in overtime, and your color when you win. The lights follow the car your camera follows: when you watch someone else, they play along with that player.",
    "Uses Psyonix's own Stats API, the one stream overlays use: the game tells this PC what happens, nothing reads the game's memory.",
    "Connecting changes one line in one file of the game (PacketSendRate in TAGame/Config/DefaultStatsAPI.ini), and disconnecting puts it back. Restart Rocket League if it's open, so it reads its settings file again.");
}

/* Setup → Games: Elite Dangerous. Nothing to set up: the game writes Status.json and its journal into Saved Games on its own, and Glowstage only reads them while the game runs (elite.py). */
function eliteCard() {
  const e = ((S.data.games || {}).elite) || {};
  const status = !e.on ? "Off"
    : e.running ? `Playing along${e.where ? " · " + e.where : ""}`
    : "Starts when you open the game";
  return gameCard("game-elite", "Elite Dangerous", e.on && e.running, status, "Cockpit glow, drive charge, jumps, shield and danger warnings.",
    gameSwitch("Play along with Elite Dangerous", e.on, async ev => { await call("games_elite", ev.target.checked); S.settingsSig = ""; refresh(true); }),
    { what: e.on ? "" : "cockpit glow, jumps, shields" },
    "The dim orange of your cockpit, redder with your hardpoints out, deep blue in supercruise and warm white when you're docked. A blue swell as the drive charges and streaks of light across the room for a hyperspace jump. A red flash when your shields go down, a gold one for a kill, and slow pulses for overheating, low fuel and danger. Everything goes dark when your ship is destroyed.",
    "Elite Dangerous needs nothing set up. Glowstage only reads the files the game writes itself, in Saved Games, and only while the game runs. It never changes the game or its files.");
}

/* Setup → Games: racing games (racing.py, simracing.py). Forza, the F1 and DiRT games, BeamNG.drive and Live for Speed send their telemetry as UDP to an address typed into the game's own settings; this listens on this PC only. iRacing, Assetto Corsa, Automobilista 2 and Project CARS publish theirs in shared memory, read-only. Gran Turismo 7 sends its own to this PC once Glowstage asks the console for it. All of it only while the switch is on. */
function racingCard() {
  const r = ((S.data.games || {}).racing) || {};
  const status = !r.on ? "Off"
    : r.problem ? r.problem
    : r.inRace ? `In a race${r.game ? " · " + r.game : ""}`
    : r.seen ? `${r.seen} is running · no race yet`
    : "Listening · no race yet";
  const st = { on: !!r.on, last: !!r.on };       // (the switch as it is now: a port typed after ticking it must not send the old value)
  const apply = async (on, forza, f1, gauge, gt7) => {
    st.on = on;
    const r2 = await callRaw("games_racing", on, forza, f1, gauge, gt7);
    if (!r2 || r2.ok === false) toast((r2 && r2.error) || "Couldn't save that", true);
    else { if (on !== st.last) toast(on ? "On: start a race" : "Racing games are off"); st.last = on; }
    S.settingsSig = "";
    refresh(true);
  };
  const forza = h("input", { class: "text-input mono", type: "number", min: 1024, max: 65535, value: r.forzaPort || 5300,
    style: "width:90px", "aria-label": "Forza port", onchange: () => apply(st.on, forza.value, f1.value, gauge.value, gt7.value) });
  const f1 = h("input", { class: "text-input mono", type: "number", min: 1024, max: 65535, value: r.f1Port || 20777,
    style: "width:90px", "aria-label": "F1 port", onchange: () => apply(st.on, forza.value, f1.value, gauge.value, gt7.value) });
  const gauge = h("input", { class: "text-input mono", type: "number", min: 1024, max: 65535, value: r.outgaugePort || 4444,
    style: "width:90px", "aria-label": "OutGauge port", onchange: () => apply(st.on, forza.value, f1.value, gauge.value, gt7.value) });
  const gt7 = h("input", { class: "text-input mono", type: "text", inputmode: "decimal", maxlength: 15, value: r.gt7Address || "", placeholder: "192.168.1.20",
    style: "width:130px", "aria-label": "Your PlayStation's address", onchange: () => apply(st.on, forza.value, f1.value, gauge.value, gt7.value) });
  const cb = !!(S.data.settings || {}).colorblind_signals;
  const step = (game, text) => h("p", { class: "hint", style: "font-size:12px", text: `${game}: ${text}` });
  // (the ports and each game's steps are one fold that is always there, so a jump to the PlayStation's address can open it;
  // it starts open when there is a problem, since the fix is in there)
  const setup = foldableIf("game-racing-setup", "Ports and setup for each game", !!r.problem,
    h("p", { class: "hint", style: "font-size:12px", text: "Works with Forza, the F1 games, BeamNG.drive, Live for Speed, DiRT Rally, DiRT 4, GRID, iRacing, Assetto Corsa, Assetto Corsa Competizione, Automobilista 2, Project CARS 2 and 3, and Gran Turismo 7." }),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Forza port" }), forza),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "F1 and DiRT port" }), f1),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "OutGauge port" }), gauge),
    h("div", { class: "toggle-row", style: "cursor:default", "data-find": "game-gt7" }, h("span", { text: "Your PlayStation's address" }), gt7),
    h("p", { class: "hint", style: "font-size:12px", text: "If the status says a port is busy, another program is using it: pick another number here and in the game." }),
    step("Forza", "in Settings, open HUD and Gameplay (Gameplay and HUD in Motorsport 7), scroll down to Data out and set it to On, the IP address to 127.0.0.1 and the port to the number above. Forza Motorsport 7, Motorsport and Horizon 4 and 5 work."),
    step("F1 23 and F1 24", "in Settings, open Telemetry settings and set UDP telemetry to On, the IP address to 127.0.0.1, the port to the number above (the game's own is 20777) and the UDP format to 2023 or 2024. F1 25 works too, with its format set to 2025."),
    step("BeamNG.drive", "in Options, open Other, scroll to OutGauge and turn on Enable OutGauge, set the IP address to 127.0.0.1 and the port to the OutGauge number above (the game's own is 4444). The lights flash at the limiter when the car's shift light does, and the top of the bar is learned from the highest revs you reach in each car."),
    step("Live for Speed", "open cfg.txt in the LFS folder and set OutGauge Mode to 1, OutGauge IP to 127.0.0.1 and OutGauge Port to the OutGauge number above. LFS only reads cfg.txt when it starts, so restart it."),
    step("DiRT Rally 2.0, DiRT Rally, DiRT 4 and GRID", "close the game, then open hardware_settings_config.xml (in the hardwaresettings folder of the game under Documents, My Games) and in the udp line set enabled to true, extradata to 3, ip to 127.0.0.1 and port to the F1 and DiRT number above (20777 is the game's own). Edit the file yourself: Glowstage never changes game files."),
    step("iRacing", "nothing to set up. Start the sim and drive."),
    step("Assetto Corsa and Assetto Corsa Competizione", "nothing to set up either. Start a session and drive."),
    step("Automobilista 2, Project CARS 2 and 3", "switch it on once in the game, under Options, System, Shared Memory, and pick Project CARS 2. The lights follow your revs while you're on the track, not in the menus."),
    step("Gran Turismo 7", "type your PlayStation's address above (on a PS5: Settings, Network, Connection Status) and keep the console on the same network as this PC. Glowstage asks it for the game's telemetry, and nothing is sent anywhere else. The first time, Windows Firewall may ask if Glowstage may use the network: say yes."));
  return gameCard("game-racing", "Racing games", r.on && !r.problem, status, "Your revs as the rev lights of a real wheel, plus race flags.",
    gameSwitch("Play along with racing games", r.on, e => apply(e.target.checked, forza.value, f1.value, gauge.value, gt7.value)),
    { what: r.on ? "" : "rev lights, race flags", extra: setup, problem: !!r.problem },
    `The revs fill the stage from left to right in ${cb ? "blue, yellow and orange" : "green, yellow and red"}, and pulse blue at the limiter. In the F1 games the start lights come on, a yellow flag or the safety car shows as an amber band, DRS as ${cb ? "an ice white" : "a green"} edge, your fastest lap as a purple sweep and the chequered flag as a slow black and white checker.`,
    "Uses the telemetry these games share on purpose: the game tells this PC how the car is doing, by UDP to an address typed into the game or from shared memory (read-only). Nothing reads or changes the game, and Glowstage only listens while this is on. These games send only while you drive.");
}

/* Setup → Games: War Thunder. Nothing to set up: while you play, the game serves its state on this PC (port 8111, the one its own browser map uses) and Glowstage asks it (warthunder.py). */
function warThunderCard() {
  const w = ((S.data.games || {}).wt) || {};
  const status = !w.on ? "Off"
    : w.inVehicle ? `Playing along · ${w.kind === "tank" ? "in a tank" : "in an aircraft"}`
    : w.inGame ? "War Thunder is open · waiting for a vehicle"
    : "On · starts when you open War Thunder";
  const st = { on: !!w.on, last: !!w.on };       // (the switch as it is now, as for the racing games)
  const apply = async (on, port, name) => {
    st.on = on;
    const r2 = await callRaw("games_wt", on, port, name);
    if (!r2 || r2.ok === false) toast((r2 && r2.error) || "Couldn't save that", true);
    else { if (on !== st.last) toast(on ? "On: start War Thunder and play" : "War Thunder is off"); st.last = on; }
    S.settingsSig = "";
    refresh(true);
  };
  const name = h("input", { class: "text-input", type: "text", maxlength: 40, value: w.name || "", placeholder: "Your name in the game",
    style: "width:170px", "aria-label": "Your War Thunder name", onchange: () => apply(st.on, port.value, name.value) });
  const port = h("input", { class: "text-input mono", type: "number", min: 1024, max: 65535, value: w.port || 8111,
    style: "width:90px", "aria-label": "War Thunder port", onchange: () => apply(st.on, port.value, name.value) });
  return gameCard("game-wt", "War Thunder", w.on, status, "Your throttle or revs as a bar, plus flashes for fuel, kills and losses.",
    gameSwitch("Play along with War Thunder", w.on, e => apply(e.target.checked, port.value, name.value)),
    { what: w.on ? "" : "throttle or revs, fuel, kills", extra: w.on ? h("div", { class: "game-extra" },                // (the name and the port only matter while it is on)
      h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Your name in the game (optional)" }), name),
      h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Port" }), port)) : null },
    "Your throttle in an aircraft or your engine's revs in a tank as a bar across the room, olive when it's low, warmer as it rises, with a red edge at the top and a white-hot top in afterburner. Low fuel blinks amber, your kills flash gold, and being shot down flashes red.",
    "Nothing to set up. While you play, the game shares its state on this PC, the same way its own browser map works. Glowstage only asks, and only while War Thunder is open. Nothing reads or changes the game.",
    "Lines in the battle log that start with your name count as your kills, and lines that end with it as your losses. A squadron tag in front doesn't matter. Without your name there's no gold flash for your kills and no red flash when you're shot down.",
    "The port is the game's own 8111. Change it only if you changed it in the game.");
}

/* Setup → Automatic is one list: every automatic thing is one line (autoLine) with the situation's name, its state when that
   says something, and its own control. What belongs to it opens under it, like a game. The lines that are on stand under "On",
   the others under "You can also switch on" (with nothing on the list just starts). Which group a line is in is worked out
   when the tab is drawn anew and then held while you look at it (S.autoFirst, like S.gamesFirst), so switching a line never
   moves it away from under the pointer. */
/** A look that is a preset which was deleted. */
const presetIsGone = v => String(v || "").startsWith("preset:") && !(S.data.presets || []).some(p => p.name === v.slice(7));

/** A list of looks with the chosen preset in it when that is gone, so the list doesn't show "Nothing" in its place. */
const withGone = (options, value) => presetIsGone(value) ? [...options, [value, `${value.slice(7)} (preset removed)`]] : options;

/** What is switched on, by the key of its line. */
function autoUsed() {
  const d = S.data, s = d.settings, o = d.obs || {}, b = d.battery || {};
  return {
    auto_game: !!s.auto_game, auto_video: !!s.auto_video, auto_call: !!s.auto_call,
    auto_show: !!s.auto_show, "app-looks": !!(d.appLooks || []).length,
    attention: !!s.attention, "sound-alerts": !!(d.soundAlerts || {}).on, clap: !!(d.clap || {}).on,
    "net-watch": !!s.net_watch, "rain-watch": !!s.rain_watch, "air-watch": !!s.air_watch, busy: !!s.busy_light,
    away_lights: !!s.away_lights, idle_dim: Number(s.idle_dim) > 0, battery: !!b.present && (!!s.battery_ease || Number(s.battery_low) > 0),
    obs: !!o.on || !!s.auto_live || Object.values(s.obs_scenes || {}).some(Boolean),
  };
}

/** The lines that have something wrong: they say so and open by themselves (until you close them). */
function autoBroken() {
  const d = S.data, s = d.settings, sa = d.soundAlerts || {}, c = d.clap || {};
  return {
    attention: !!s.attention && !!(d.attention || {}).failed,
    "sound-alerts": !!sa.on && !!(sa.error || sa.missing),
    clap: !!c.on && !!(c.error || c.missing),
  };
}

/** Switching something on that has settings of its own opens its line. */
function autoOpens(key, on) {
  if (!on) return;
  (S.unfolded = S.unfolded || new Set()).add("auto:" + key);
  if (S.foldedShut) S.foldedShut.delete("auto:" + key);
}

/* One line: `key` is its data-find (and its fold is "auto:" + key), `control` is the choice list, switch or button on the
   right (a list of buttons when there is one per keyboard). `does` says what happens then, in a few words, until there is a
   `state` to tell. With nothing in `body` there is no chevron, and a click on the name goes to the control. Setup → Keyboard
   is made of these lines too. */
function autoLine(key, name, control, { does, state = does, body = [], problem } = {}) {
  const id = "auto-ctl-" + key;
  const several = Array.isArray(control);
  if (!several) control.setAttribute("id", id);
  const more = body.filter(Boolean);
  const words = h("span", { class: "status-line" }, problem ? h("span", { class: "dev-dot is-warn" }) : null,
    h("strong", { text: name }), state ? h("span", { class: problem ? "muted auto-problem" : "muted", text: " · " + state }) : null);
  const kind = several ? " has-buttons" : control.type === "checkbox" ? " has-switch" : more.length || control.tagName !== "BUTTON" ? "" : " has-button";
  return h("div", { class: "game-card auto-line" + kind, "data-find": key },
    more.length ? foldableIf("auto:" + key, words, !!problem, ...more)
      : h(several ? "div" : "label", { class: "auto-head", for: several ? null : id }, words),
    h("div", { class: "game-control" }, control));
}

/** The lines of a list in its two groups: those in `first` under "On", the others under "You can also switch on" (with none
    in the first group it is just one list). `items` are [key, draw the line] pairs. */
function autoGroups(items, first) {
  const lines = group => group.map(([, line]) => line()).filter(Boolean);        // (no battery line on a PC without one)
  const on = lines(items.filter(([key]) => first.includes(key)));
  const off = lines(items.filter(([key]) => !first.includes(key)));
  const group = (title, list) => !list.length ? [] : [title ? h("h4", { class: "set-sub", text: title }) : null, h("div", { class: "auto-list" }, ...list)];
  return [...group(on.length ? "On" : "", on), ...group(on.length ? "You can also switch on" : "", off)];
}

function automaticSection() {
  const s = S.data.settings;
  const looks = [["", "Nothing"], ["screen", "Follow the screen"], ["screen_sound", "Follow the screen, flash with the sound"],
    ...presetGroups()];
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const select = (label, options, value, onpick) => h("select", { class: "auto-look", "aria-label": label,
    onchange: e => onpick(e.target.value) }, optionNodes(withGone(options, value), value));
  // (a setting inside an opened line)
  const pick = (key, label, options, value) => h("label", { class: "toggle-row", "data-find": key }, h("span", { text: label }),
    select(label, options, value, v => save(key, v)));
  // (a line whose control is one setting's choice list)
  const choice = (key, name, label, options, value, more) => autoLine(key, name,
    select(name + ": " + label, options, value, v => save(key, key === "auto_show" ? v === "show" : v)),
    presetIsGone(value) ? { ...more, state: "preset removed", problem: true } : more);
  const items = [
    ["auto_game", () => choice("auto_game", "A game is full screen", "the look", looks, s.auto_game || "")],
    ["auto_video", () => choice("auto_video", "A video is full screen", "the look (a browser or video player)", looks, s.auto_video || "")],
    ["auto_call", () => choice("auto_call", "You're in a call", "the look while your camera or microphone is on", [["", "Nothing"], ...presetGroups()], s.auto_call || "",
      { body: [h("p", { class: "hint", text: "A call means your camera or microphone is on. Glowstage only checks whether they are in use, never what they pick up." })] })],
    ["auto_show", () => choice("auto_show", "Music plays", "what happens", [["", "Nothing"], ["show", "Start the light show"]], s.auto_show ? "show" : "")],
    ["app-looks", () => appLooks()],
    ["attention", () => attentionRows()],
    ["sound-alerts", () => soundAlertRows()],
    ["clap", () => clapRows()],
    ["net-watch", () => netWatchRows()],
    ["rain-watch", () => rainWatchRows()],
    ["air-watch", () => airWatchRows()],
    ["busy", () => busyRows()],
    ["away_lights", () => choice("away_lights", "You step away", "what happens when the PC is locked, asleep or its screen is off",
      [["", "Nothing"], ["pc", "Switch the PC's lights off"], ["all", "Switch all lights off"]], s.away_lights || "")],
    ["idle_dim", () => idleDimRows()],
    ["battery", () => batteryRows()],
    ["obs", () => obsLooks(pick)],
  ];
  if (!S.autoFirst || S.page !== "setup" || S.setupTab !== "automatic") {
    const on = Object.entries(autoUsed()).filter(([, used]) => used).map(([key]) => key);
    S.autoFirst = { pause: on.length > 0, keys: on };
  }
  return h("section", { class: "set-section", id: "set-automatic" },
    h("h3", { text: "Automatic" }),
    h("p", { class: "hint", text: "Your lights change by themselves and go back afterwards." }),
    S.data.autoPaused
      ? h("div", { class: "auto-pause" }, h("span", { text: `All of these are paused until ${pausedUntil(S.data.autoPaused)}` }),
          h("button", { class: "btn", type: "button", text: "Resume", onclick: resumeAutomatic }))
      : S.autoFirst.pause ? h("div", { class: "auto-pause" }, h("span", { text: "Pause all of these for a while" }),
          h("div", { class: "form-actions", style: "margin:0" },
            h("button", { class: "btn btn-quiet", type: "button", text: "For an hour", onclick: () => pauseAutomatic(60) }),
            h("button", { class: "btn btn-quiet", type: "button", text: "Until tomorrow", onclick: () => pauseAutomatic("tomorrow") }))) : null,
    ...autoGroups(items, S.autoFirst.keys),
    automaticInfo());
}


/* "When you're idle: dim the lights": after 5, 10, 15 or 30 minutes without a key or mouse move the PC's lights (or all of
   them) glide down to a share of their own brightness, and back at the first key or mouse move. Off until switched on; the
   other two rows show once it is. A dim is never saved as a brightness (idledim.py). */
function idleDimRows() {
  const s = S.data.settings, after = Number(s.idle_dim) || 0;
  const save = async (key, e) => {
    const r = await callRaw("set_setting", key, e.target.value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const main = h("select", { class: "auto-look", "aria-label": "You're idle: dim the lights after",
    onchange: e => { autoOpens("idle_dim", e.target.value !== "0"); save("idle_dim", e); } },
    [["0", "Never"], ...[5, 10, 15, 30].map(n => [String(n), `After ${n} minutes`])].map(([v, t]) => h("option", { value: v, text: t, selected: v === String(after) })));
  const row = (key, label, options, value) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("select", { class: "auto-look", "aria-label": label, onchange: e => save(key, e) },
      options.map(([v, t]) => h("option", { value: v, text: t, selected: v === value }))));
  return autoLine("idle_dim", "You're idle", main, { does: "the lights dim", body: after ? [
    row("idle_dim_lights", "Dim these lights", [["pc", "The PC's lights"], ["all", "All lights"]], s.idle_dim_lights || "pc"),
    row("idle_dim_level", "Dim to", [10, 20, 30, 50].map(n => [String(n), `${n}% of their brightness`]), String(s.idle_dim_level || 20))] : [] });
}

/* "On battery: go easy on the PC's lights": a laptop on battery dims the PC's lights (never the room's) and holds moving looks still,
   and the charger brings everything back as it was; and one PC light can turn a dim amber when the battery is low. Off until
   switched on. A PC without a battery doesn't show these rows at all (battery.py). */
function batteryRows() {
  const s = S.data.settings, b = S.data.battery || {};
  if (!b.present) return null;
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const row = (label, key, options, value) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("select", { class: "auto-look", "aria-label": label, onchange: e => save(key, e.target.value) },
      options.map(([v, t]) => h("option", { value: v, text: t, selected: v === value }))));
  const main = h("input", { type: "checkbox", class: "switch", checked: !!s.battery_ease, "aria-label": "Battery: On battery: go easy on the PC's lights",
    onchange: e => { autoOpens("battery", e.target.checked); save("battery_ease", e.target.checked); } });
  const out = [h("p", { class: "hint", text: "On battery: go easy on the PC's lights. The charger brings everything back." })];
  if (s.battery_ease) {
    out.push(
      row("Dim the PC's lights to", "battery_level", [[ "0", "Off" ], ...[10, 30, 50].map(n => [String(n), `${n}%`])], String(s.battery_level === 0 ? 0 : s.battery_level || 30)),
      h("label", { class: "toggle-row" }, h("span", { text: "Moving looks hold still as their plain color" }),
        h("input", { type: "checkbox", class: "switch", "aria-label": "Moving looks hold still as their plain color", checked: s.battery_pause !== false, onchange: e => save("battery_pause", e.target.checked) })));
  }
  const low = Number(s.battery_low) || 0;
  out.push(row("Warn when the battery is low", "battery_low", [["0", "Don't warn"], ...[10, 15, 20].map(n => [String(n), `Below ${n}%`])], String(low)));
  if (low) {
    const pcLights = S.data.devices.filter(d => !d.hidden && d.group === "pc").map(d => [d.id, d.name]);
    out.push(row("Show it on this light", "battery_low_light", [["", "The first PC light"], ...pcLights], s.battery_low_light || ""));
  }
  return autoLine("battery", "Battery", main, { state: b.text || "the PC's lights dim", body: out });
}

/* "Pulse when a program wants your attention": the lights give a soft pulse in the program's color when its
   taskbar button flashes (a message, a call). Off until switched on; the rest of the rows show once it is (attention.py). */
const ATTENTION_COLORS = [["#ffb000", "Amber"], ["#ff3b30", "Red"], ["#25d366", "Green"], ["#2d9cff", "Blue"], ["#9b59ff", "Purple"], ["#ffffff", "White"]];

function attentionRows() {
  const s = S.data.settings, at = S.data.attention || {};
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const check = (label, key, on) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("input", { type: "checkbox", class: "switch", "aria-label": label, checked: !!on, onchange: e => save(key, e.target.checked) }));
  const pick = (label, key, options, current) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("select", { class: "auto-look", "aria-label": label, onchange: e => save(key, e.target.value) },
      options.map(([v, t]) => h("option", { value: v, text: t, selected: v === current }))));
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const name = "A program wants your attention";
  const main = h("input", { type: "checkbox", class: "switch", checked: !!s.attention, "aria-label": name + ": pulse when a program wants your attention",
    onchange: e => { autoOpens("attention", e.target.checked); save("attention", e.target.checked); } });
  const does = "your lights pulse";
  const line = more => autoLine("attention", name, main, { does, ...more });
  if (!s.attention) return line();
  const out = [];
  const current = (s.attention_color || "#ffb000").toLowerCase();
  const colors = ATTENTION_COLORS.some(([v]) => v === current) ? ATTENTION_COLORS : [...ATTENTION_COLORS, [current, "Your color"]];
  out.push(
    pick("Pulse these lights", "attention_lights",
      [["", "All lights"], ...(at.groups || []).map(g => ["group:" + g, "Group: " + g]), ...lights.map(([id, name]) => ["light:" + id, name])],
      at.lights || ""),
    pick("Color for other programs", "attention_color", colors, current),
    check("Keep a soft glow until you look", "attention_glow", s.attention_glow));
  if (s.attention_glow) {
    out.push(pick("Glow on this light", "attention_glow_light", [["", "No light"], ...lights], at.glowLight || ""));
  }
  out.push(check("Not while a game runs full screen", "attention_full_screen", s.attention_full_screen !== false));
  if (at.failed) out.push(h("p", { class: "hint", text: "Windows wouldn't let Glowstage listen for flashing windows, so this does nothing for now. Turn it off and on to try again." }));
  return line({ body: out, state: at.failed ? "Windows won't let it listen" : does, problem: !!at.failed });
}

/* "Show when the internet is down": one light you pick turns a dim warning color while Windows says the PC has no
   internet (for 20 seconds or more), and goes back to its own look when it's back. Off until switched on (netwatch.py). */
function netWatchRows() {
  const s = S.data.settings, nw = S.data.netWatch || {};
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const main = h("input", { type: "checkbox", class: "switch", checked: !!s.net_watch, "aria-label": "The internet is down: show when the internet is down",
    onchange: e => { autoOpens("net-watch", e.target.checked); save("net_watch", e.target.checked); } });
  const out = !s.net_watch ? [] : [h("label", { class: "toggle-row" }, h("span", { text: "Show it on this light" }),
    h("select", { class: "auto-look", "aria-label": "Show it on this light: the internet is down", onchange: e => save("net_watch_light", e.target.value) },
      [["", "No light"], ...lights].map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.net_watch_light || "") }))))];
  return autoLine("net-watch", "The internet is down", main, { state: nw.text || "one light turns orange", body: out });
}

/* "Show when rain is on the way": one light you pick turns a soft blue while rain is expected in the next 30 minutes (or it is
   raining now), and goes back to its own look when the forecast is dry. Off until switched on; it asks Open-Meteo only
   while it is on and a light is chosen (rainwatch.py). */
function rainWatchRows() {
  const s = S.data.settings, rw = S.data.rainWatch || {};
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const main = h("input", { type: "checkbox", class: "switch", checked: !!s.rain_watch, "aria-label": "Rain is on the way: show when rain is on the way",
    onchange: e => { autoOpens("rain-watch", e.target.checked); save("rain_watch", e.target.checked); } });
  const out = [];
  if (s.rain_watch) {
    out.push(h("label", { class: "toggle-row" }, h("span", { text: "Show it on this light" }),
      h("select", { class: "auto-look", "aria-label": "Show it on this light: rain", onchange: e => save("rain_watch_light", e.target.value) },
        [["", "No light"], ...lights].map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.rain_watch_light || "") })))));
  }
  out.push(h("p", { class: "hint", text: "Asks Open-Meteo every 10 minutes (rough location only)." }));
  return autoLine("rain-watch", "Rain is on the way", main, { state: rw.text || "one light turns blue", body: out });
}

/* "Show poor air outside on a light": one light you pick takes a soft color while the air outside is at or above the band you choose
   (the European air quality index), and goes back to its own look when the air is better. Off until switched on; it asks Open-Meteo
   only while it is on and a light is chosen (airwatch.py). */
function airWatchRows() {
  const s = S.data.settings, aw = S.data.airWatch || {};
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const main = h("input", { type: "checkbox", class: "switch", checked: !!s.air_watch, "aria-label": "The air outside is poor: show poor air outside on a light",
    onchange: e => { autoOpens("air-watch", e.target.checked); save("air_watch", e.target.checked); } });
  const out = [];
  if (s.air_watch) {
    out.push(h("label", { class: "toggle-row" }, h("span", { text: "Show it on this light" }),
      h("select", { class: "auto-look", "aria-label": "Show it on this light: poor air", onchange: e => save("air_watch_light", e.target.value) },
        [["", "No light"], ...lights].map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.air_watch_light || "") })))));
    out.push(h("label", { class: "toggle-row" }, h("span", { text: "From" }),
      h("select", { class: "auto-look", "aria-label": "Show poor air from", onchange: e => save("air_watch_from", e.target.value) },
        [["moderate", "Moderate"], ["poor", "Poor"], ["very_poor", "Very poor"]].map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.air_watch_from || "poor") })))));
  }
  out.push(h("p", { class: "hint", text: "Asks Open-Meteo every 30 minutes (rough location only)." }));
  return autoLine("air-watch", "The air outside is poor", main, { state: aw.text || "one light changes color", body: out });
}

/* "Show when I'm busy": one light you pick (by the door, on your desk) is a steady red while you say you're busy, and, if you like, a
   soft green when you say you're free. You say it here, from the tray, from Ctrl+K ("busy 45", "free"), on the phone or with a link
   for a Stream Deck. Off until you pick a light; it asks Windows about a call only while that option is on (busy.py). */
function busyRows() {
  const s = S.data.settings, b = S.data.busy || {};
  const save = async (key, value) => {
    const r = await callRaw("set_setting", key, value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const say = async (name, ...args) => {
    const r = await callRaw(name, ...args);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't do that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const main = h("select", { class: "auto-look", "aria-label": "You're busy: the light that shows it (Show when I'm busy)",
    onchange: e => { autoOpens("busy", !!e.target.value); save("busy_light", e.target.value); } },
    [["", "No light"], ...lights].map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.busy_light || "") })));
  const line = body => autoLine("busy", "You're busy", main, { state: b.text || "one light turns red", body });
  if (!s.busy_light) return line([h("p", { class: "hint", text: "Pick a light: it turns red while you say you're busy." })]);
  const out = [];
  out.push(h("label", { class: "toggle-row" }, h("span", { text: "Show a soft green when I'm free" }),
    h("input", { type: "checkbox", class: "switch", "aria-label": "Show a soft green when I'm free", checked: !!s.busy_free, onchange: e => save("busy_free", e.target.checked) })));
  out.push(h("label", { class: "toggle-row" }, h("span", { text: "Show busy while I'm on a call" }),
    h("input", { type: "checkbox", class: "switch", "aria-label": "Show busy while I'm on a call", checked: !!s.busy_call, onchange: e => save("busy_call", e.target.checked) })));
  out.push(h("div", { class: "toggle-row" }, h("span", { text: "Say it now" }),
    h("div", { class: "form-actions", style: "margin:0", role: "group", "aria-label": "Say it now" },
      h("button", { class: "btn", type: "button", text: "I'm busy", onclick: () => say("set_busy", null) }),
      h("button", { class: "btn", type: "button", text: "Busy for 30 minutes", onclick: () => say("set_busy", 30) }),
      h("button", { class: "btn", type: "button", text: "Busy for an hour", onclick: () => say("set_busy", 60) }),
      h("button", { class: "btn", type: "button", text: "I'm free", onclick: () => say("set_free") }))));
  out.push(h("p", { class: "hint", text: "Busy isn't remembered when Glowstage restarts." }));
  return line(out);
}

/* "Sound alerts in light": a microphone listens for a doorbell, a knock, a smoke alarm, a phone, a baby, a dog or a beep and the
   lights pulse in that kind's color (sound_alerts.py). Off until switched on; the rest of the rows show once it is. */
const SOUND_COLORS = [["#ffb000", "Amber"], ["#ff8c00", "Orange"], ["#ff2a2a", "Red"], ["#25d366", "Green"], ["#00be8c", "Bluish green"], ["#ff8fc0", "Pink"],
  ["#2d9cff", "Blue"], ["#9b59ff", "Purple"], ["#ffffff", "White"]];   // (bluish green: what the phone's green becomes with "Color-blind friendly signals")
const SOUND_NOTE = "The sound is analyzed on this PC and thrown away: nothing is recorded, saved or sent.";
let alertMicsLoading = false;

async function loadAlertMics() {
  if (alertMicsLoading) return;
  alertMicsLoading = true;
  const r = await callRaw("sound_alert_inputs");
  alertMicsLoading = false;
  S.alertMics = r && r.ok !== false && r.result ? r.result.inputs : (S.alertMics || []);
  if (!r || r.ok === false) toast((r && r.error) || "Couldn't list the microphones", true);
  S.settingsSig = "";
  refresh(true);
}

function soundAlertRows() {
  const sa = S.data.soundAlerts || {};
  const save = async patch => {
    const r = await callRaw("set_sound_alerts", patch);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const name = "Doorbell and other sounds";
  const main = h("input", { type: "checkbox", class: "switch", checked: !!sa.on, "aria-label": name + ": show sounds as light (doorbell, smoke alarm, baby…)",
    onchange: e => { autoOpens("sound-alerts", e.target.checked); save({ on: e.target.checked }); } });
  const does = "your lights pulse";
  if (!sa.on) return autoLine("sound-alerts", name, main, { does });
  const out = [h("p", { class: "hint", text: "Show sounds as light: your lights pulse when the microphone hears one of these." })];
  if (!S.alertMics && !alertMicsLoading) loadAlertMics();
  const mics = S.alertMics || [];
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const pick = (label, options, current, onpick) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("select", { class: "auto-look", "aria-label": label + " (sound alerts)", onchange: e => onpick(e.target.value) },
      options.map(([v, t]) => h("option", { value: v, text: t, selected: v === current }))));
  const def = mics.find(m => m.default);
  const micOptions = [["default", def ? `The default microphone (${def.name})` : "The default microphone"], ...mics.map(m => [m.id, m.name])];
  if (sa.mic !== "default" && !mics.some(m => m.id === sa.mic)) micOptions.push([sa.mic, "Your microphone (not connected)"]);
  out.push(
    pick("Microphone", micOptions, sa.mic || "default", v => save({ mic: v })),
    pick("Show it on", [["", "All lights"], ...(sa.groups || []).map(g => ["group:" + g, "Group: " + g]), ...lights.map(([id, name]) => ["light:" + id, name])],
      sa.lights || "", v => save({ lights: v })));
  const rows = [], heard = (sa.kinds || []).filter(k => k.on);
  for (const k of sa.kinds || []) {
    const current = (k.color || "").toLowerCase();
    const colors = SOUND_COLORS.some(([v]) => v === current) ? SOUND_COLORS : [...SOUND_COLORS, [current, "Your color"]];
    // (the lights this sound shows on: "" is the choice above; a group or light that was removed shows as that too, with a note)
    const own = k.lights || "";
    const ownThere = !own || own === "all" || (own.startsWith("group:") ? (sa.groups || []).includes(own.slice(6)) : lights.some(([id]) => "light:" + id === own));
    rows.push(h("div", { class: "toggle-row sound-kind", style: "cursor:default;flex-wrap:wrap" },
      h("label", { style: "display:flex;align-items:center;gap:8px;flex:1 1 160px" },
        h("input", { type: "checkbox", "aria-label": k.label, checked: !!k.on, onchange: e => save({ kinds: { [k.key]: { on: e.target.checked } } }) }),
        h("span", { text: k.label })),
      h("select", { class: "auto-look", "aria-label": `Color for ${k.label.toLowerCase()}`, style: `border-left:6px solid ${current}`,
        onchange: e => save({ kinds: { [k.key]: { color: e.target.value } } }) },
        colors.map(([v, t]) => h("option", { value: v, text: t, selected: v === current }))),
      h("select", { class: "auto-look", "aria-label": `Lights for ${k.label.toLowerCase()}`, style: "flex:0 1 220px;min-width:0",
        onchange: e => save({ kinds: { [k.key]: { lights: e.target.value } } }) },
        [["", "Lights: same as the others"], ["all", "Lights: all lights"], ...(sa.groups || []).map(g => ["group:" + g, "Lights: group " + g]),
          ...lights.map(([id, name]) => ["light:" + id, "Lights: " + name])]
          .map(([v, t]) => h("option", { value: v, text: t, selected: v === (ownThere && !k.lightsGone ? own : "") }))),
      h("button", { class: "btn", type: "button", text: "Test", "aria-label": `Test the light for ${k.label.toLowerCase()}`, onclick: async () => {
        const r = await callRaw("test_sound_alert", k.key);
        if (!r || r.ok === false) toast((r && r.error) || "Couldn't show that", true);
      } })));
  }
  // (the sounds fold under one line that names the ones it listens for; what is wrong with one is said under that line)
  if (rows.length) {
    out.push(h("div", { class: "auto-extra" }, foldable("auto:sound-kinds",
      heard.length ? "Listens for: " + heard.map(k => k.label.toLowerCase()).join(", ") : "No sounds chosen", ...rows)));
  }
  for (const k of sa.kinds || []) {
    if (k.lightsGone) out.push(h("p", { class: "hint", style: "font-size:12px",
      text: `The lights chosen for ${k.label.toLowerCase()} were removed, so it uses the same as the others.` }));
  }
  const status = sa.error ? sa.error + ". Switch it off and on again to try again."
    : sa.missing ? "The microphone isn't there. Sound alerts wait for it and listen again when it's back."
    : sa.listening ? `Listening with ${sa.device}.` : "Starting to listen…";
  out.push(h("p", { class: "hint", style: "font-size:12px", text: status + (sa.last ? ` Last alert: ${sa.last.label}, ${sa.last.at}.` : " Nothing heard yet.") }));
  out.push(h("p", { class: "hint", text: SOUND_NOTE + " It guesses what a sound is, so it doesn't replace a real smoke alarm." }));
  const problem = sa.error ? "Microphone problem" : sa.missing ? "Microphone not connected" : "";
  return autoLine("sound-alerts", name, main, { body: out, state: problem || does, problem: !!problem });
}

/* "Clap twice to switch the lights": two quick claps switch the room's lights (all lights, or one group) off when any are on and on when all
   are off (clap.py). Off until switched on. It listens with the microphone chosen for sound alerts, so that choice shows here too.
   "Test" listens for two minutes and only says what it heard: it doesn't switch anything. */
function clapRows() {
  const c = S.data.clap || {};
  const sa = S.data.soundAlerts || {};
  const save = async patch => {
    const r = await callRaw("set_clap", patch);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const main = h("input", { type: "checkbox", class: "switch", checked: !!c.on, "aria-label": "Clap twice to switch the lights",
    onchange: e => { autoOpens("clap", e.target.checked); save({ on: e.target.checked }); } });
  const does = "lights on or off";
  if (!c.on) return autoLine("clap", "Clap twice", main, { does });
  if (!S.alertMics && !alertMicsLoading) loadAlertMics();
  const mics = S.alertMics || [];
  const pick = (label, options, current, onpick) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("select", { class: "auto-look", "aria-label": label + " (clapping)", onchange: e => onpick(e.target.value) },
      options.map(([v, t]) => h("option", { value: v, text: t, selected: v === current }))));
  const def = mics.find(m => m.default);
  const micOptions = [["default", def ? `The default microphone (${def.name})` : "The default microphone"], ...mics.map(m => [m.id, m.name])];
  if (sa.mic && sa.mic !== "default" && !mics.some(m => m.id === sa.mic)) micOptions.push([sa.mic, "Your microphone (not connected)"]);
  const out = [];
  out.push(
    pick("Switch", [...(c.hasRoom ? [["room", "Room lights"]] : []), ["all", "All lights"], ...(c.groups || []).map(g => ["group:" + g, "Group: " + g])],
      c.lights || "room", v => save({ lights: v })),
    pick("Microphone (the same as for sound alerts)", micOptions, sa.mic || "default",
      async v => {
        const r = await callRaw("set_sound_alerts", { mic: v });
        if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
        S.settingsSig = "";
        refresh(true);
      }));
  const heard = c.heard;
  const status = c.error ? c.error + ". Switch it off and on again to try again."
    : c.missing ? "The microphone isn't there. Clapping waits for it and listens again when it's back."
    : c.listening ? `Listening with ${c.device}.` : "Starting to listen…";
  out.push(h("div", { class: "toggle-row", style: "cursor:default" },
    h("span", { text: "Test" }),
    h("span", { class: "hint", role: "status", "aria-live": "polite", style: "flex:1;text-align:right;margin-right:8px",
      text: heard && heard.recent ? "Heard: two claps" : c.testing ? "Clap twice now. The lights won't switch during the test."
        : heard ? `Last heard: two claps, ${heard.at}` : "Nothing heard yet" }),
    h("button", { class: "btn", type: "button", text: c.testing ? "Stop test" : "Test",
      "aria-label": c.testing ? "Stop test of clapping" : "Test: listen for two claps for two minutes without switching the lights",
      onclick: () => save({ test: !c.testing }) })));
  out.push(h("p", { class: "hint", style: "font-size:12px", text: status }));
  out.push(h("p", { class: "hint", text: SOUND_NOTE }));
  const problem = c.error ? "Microphone problem" : c.missing ? "Microphone not connected" : "";
  return autoLine("clap", "Clap twice", main, { body: out, state: problem || does, problem: !!problem });
}

/* On air with OBS Studio: a look while you stream or record (obs.py). The password goes to Glowstage and never comes back: only "Saved" shows. */
function obsLooks(pick) {
  const o = S.data.obs || {};
  const s = S.data.settings;
  const st = { on: !!o.on, when: o.when || "both" };     // (the switch and the choice as they are now: a port typed after ticking must not send the old ones)
  const apply = async (on, port, when) => {
    st.on = on; st.when = when;
    const r = await callRaw("obs_set", on, port, when);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const port = h("input", { class: "text-input mono", type: "number", min: 1, max: 65535, value: o.port || 4455,
    style: "width:90px", "aria-label": "OBS WebSocket port", onchange: () => apply(st.on, port.value, st.when) });
  const secret = h("input", { class: "text-input", type: "password", autocomplete: "off", placeholder: "OBS WebSocket password",
    style: "width:200px", "aria-label": "OBS WebSocket password" });
  const keep = async () => {
    const r = await callRaw("obs_set_password", secret.value);
    secret.value = "";
    if (!r || r.ok === false) { toast((r && r.error) || "Couldn't save that", true); return; }
    S.obsChange = false;
    S.settingsSig = "";
    refresh(true);
  };
  secret.addEventListener("keydown", e => { if (e.key === "Enter") keep(); });
  const forget = async () => {
    await call("obs_clear_password");
    S.obsChange = false;
    S.settingsSig = "";
    refresh(true);
  };
  const changing = !o.hasPassword || S.obsChange;
  const saved = { ...(s.obs_scenes || {}) };
  const setScene = async (name, value) => {
    const next = { ...(S.data.settings.obs_scenes || {}) };
    if (value) next[name] = value; else delete next[name];
    const r = await callRaw("obs_set_scenes", next);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const presetOptions = [["", "Nothing"], ...presetGroups()];
  const inObs = o.status === "connected" ? (o.scenes || []) : [];
  const gone = o.status === "connected" ? Object.keys(saved).filter(n => saved[n] && !inObs.includes(n)) : [];
  const sceneRow = (name, missing) => h("label", { class: "toggle-row", style: missing ? "opacity:.55" : "" },
    h("span", { text: missing ? `${name} (not in OBS now)` : name }),
    h("select", { class: "auto-look", "aria-label": `Look for the scene ${name}`, onchange: e => setScene(name, e.target.value) },
      optionNodes(withGone(presetOptions, saved[name] || ""), saved[name] || "")));
  const main = h("input", { type: "checkbox", class: "switch", checked: !!o.on, "aria-label": "You stream or record (OBS): Connect to OBS Studio",
    onchange: e => { autoOpens("obs", e.target.checked); apply(e.target.checked, port.value, st.when); } });
  const body = [
    o.on ? h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Port of OBS's WebSocket server" }), port) : null,
    o.on ? h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Password (if OBS has one)" }),
      changing
        ? h("div", { class: "form-actions", style: "margin:0" }, secret,
            h("button", { class: "btn", type: "button", text: "Save", onclick: keep }),
            o.hasPassword ? h("button", { class: "btn btn-quiet", type: "button", text: "Cancel", onclick: () => { S.obsChange = false; S.settingsSig = ""; refresh(true); } }) : null)
        : h("div", { class: "form-actions", style: "margin:0" }, h("span", { class: "muted", text: "Saved" }),
            h("button", { class: "btn", type: "button", text: "Change", onclick: () => { S.obsChange = true; S.settingsSig = ""; refresh(true); } }),
            h("button", { class: "btn btn-quiet", type: "button", text: "Remove", onclick: forget }))) : null,
    o.on ? h("label", { class: "toggle-row" }, h("span", { text: "It counts when you" }),
      h("select", { class: "auto-look", "aria-label": "What counts as on air", onchange: e => apply(st.on, port.value, e.target.value) },
        [["both", "Stream or record"], ["stream", "Stream"], ["record", "Record"]].map(([v, t]) => h("option", { value: v, text: t, selected: v === (o.when || "both") })))) : null,
    pick("auto_live", "Your lights while you're on air",
      [["", "Nothing"], ...presetGroups()], s.auto_live || ""),
    mark(h("h4", { class: "set-sub", text: "A look for each OBS scene" }), "obs-scenes"),
    o.status === "connected"
      ? (inObs.length || gone.length ? h("div", {}, ...inObs.map(n => sceneRow(n, false)), ...gone.map(n => sceneRow(n, true)))
          : h("p", { class: "hint", text: "OBS has no scenes yet." }))
      : h("p", { class: "hint", text: "Scenes show here once OBS is connected." })];
  const lost = !!o.on && [s.auto_live, ...Object.values(saved)].some(presetIsGone);
  return autoLine("obs", "You stream or record (OBS)", main, { state: (o.on && o.text) || "a look while you're live", body, problem: lost });
}

/* What the lines of Automatic do, one short paragraph each, under one How it works at the end of the section. */
function automaticInfo() {
  return moreInfo("automatic",
    "Change a light yourself and Glowstage leaves it alone until the automatic look is over. A game in full screen goes before a call, so voice chat while you play keeps your game's lighting.",
    "Idle dim: after the minutes you choose without a key or mouse move, the lights glide down, and back at the first touch. A dim is never saved as a brightness. It waits for a call, a game or video in full screen, the light show and the timers, and leaves lights that move with the music, lights you leave alone and lights showing a signal as they are.",
    "On battery: a laptop dims the PC's lights (never the room's) and holds moving looks still, and the charger brings everything back exactly as it was. A low battery turns one PC light a dim amber. A PC without a battery doesn't show this line.",
    "Program attention: two soft swells when a program flashes its taskbar button, once per program every 20 seconds. Lights that are off, lights you leave alone and the light show are passed by, and Soften flashes makes the swells slower and softer.",
    "Sounds as light: an alert is a soft pulse in that sound's color, at most once every 20 seconds per kind (a smoke alarm pulses five times, the others two or three). Windows shows its microphone icon in the taskbar while this is on. Lights that are off, lights you leave alone and the light show are passed by.",
    "Apps: the app higher in the list goes first when two are open.",
    "Clapping: two quick claps, about half a second apart, switch the lights off when any are on and on when all are off. Three claps, a voice or noise around them don't count, and it does nothing while your PC plays music or for 4 seconds after it switches. It's one change you can undo, like a click in the tray. It uses the microphone chosen for sound alerts, also when sound alerts are off.",
    "Internet down: the light turns a dim orange-red after 20 seconds without internet and goes back when it's back. Windows checks the connection itself: Glowstage sends nothing.",
    "Rain and air: the light turns a soft blue while rain is expected within 30 minutes (or it is raining now), and takes a soft color while the air is at or above the level you choose: amber for moderate, orange for poor, red for very poor, magenta for extremely poor. A light that is off stays off.",
    "Busy: the light is red while you're busy, even if it was off, and goes back to its own look when you're free. You can say it from the tray, from Ctrl+K (busy, busy 45, free), on the phone or with a link for a Stream Deck (Setup, Phone remote). A call means a program uses your camera or microphone: Glowstage only looks whether they're in use, and what you say yourself wins.",
    "OBS: the look of the scene on screen in OBS applies while it is there, and your lights go back when you switch to a scene with Nothing or close OBS. A scene's look goes before the on air look while you stream. Make a preset that sets just one light, a red one say, and it works as an ON AIR sign: presets only change the lights they hold. In OBS, switch the WebSocket server on under Tools, WebSocket Server Settings. Glowstage only talks to OBS on this PC, and the password stays protected by Windows.");
}

/* A look while an app is open: Focus while Photoshop is, the light show while a DJ app is. */
function appLooks() {
  const items = (S.data.appLooks || []).map(a => ({ ...a }));
  const presets = flatChoices(presetGroups());
  const looks = [["screen", "Follow the screen"], ["screen_sound", "Follow the screen, flash with the sound"],
    ["show", "The light show"], ...presetGroups()];
  const save = async () => {
    const r = await callRaw("set_app_looks", items);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const add = async () => {
    const open = await call("open_apps");
    if (!open) return;
    const have = new Set(items.map(a => a.exe));
    const choices = open.filter(a => !have.has(a.exe));
    const focus = presets.find(([v]) => v === "preset:Focus");
    openModal({
      title: "Give an app its own look",
      body: choices.length
        ? h("div", {}, h("p", { class: "hint", text: "Apps that are open right now. Pick one, then choose its look." }),
          h("div", { class: "app-pick-list" }, choices.map(a => h("button", {
            class: "app-pick", type: "button",
            onclick: () => { items.push({ ...a, action: (focus || presets[0] || ["screen"])[0] }); autoOpens("app-looks", true); closeModal(); save(); },
          }, h("span", { text: a.name }), h("span", { class: "muted", text: a.exe })))))
        : h("p", { class: "hint", text: "Open the app first (it needs a window), then come back here." }),
      ok: "Close", cancel: false, onOk: () => true,
    });
  };
  const row = (a, i) => h("div", { class: "sched-row" },
    h("span", { class: "app-look-name", text: `While ${a.name} is open`, title: a.exe }),
    h("select", { class: "auto-look", "aria-label": `Look while ${a.name} is open`,
      onchange: e => { a.action = e.target.value; save(); } },
      optionNodes(withGone(looks, a.action), a.action)),
    h("button", { class: "icon-btn", type: "button", "aria-label": `Remove ${a.name}`, title: "Remove",
      onclick: () => { items.splice(i, 1); save(); } }, icon("x")));
  const main = h("button", { class: "btn", type: "button", text: "Add an app", "aria-label": "Add an app: its own look while it is open", onclick: add });
  const state = items.length ? `${items.length} ${items.length === 1 ? "app" : "apps"}` : "a look for that app";
  return autoLine("app-looks", "An app is open", main, { state, problem: items.some(a => presetIsGone(a.action)),
    body: items.length ? [h("div", { class: "app-looks" }, h("div", { class: "sched-list" }, items.map(row)))] : [] });
}

/* The times in Schedule have no id (the server keeps only their fields, in the order of the day), so each gets a key here
   that follows it through a redraw: the same fields, or the nearest one when you changed a field. It keeps the editor open
   (foldable "sched-<key>"), a removed one takes its open state with it, and a time you just added (`added`) opens at once. */
function scheduleKeys(items, added) {
  const sigOf = s => { const { skip, ran, ...rest } = s; return Object.keys(rest).sort().map(k => k + "=" + JSON.stringify(rest[k])).join("|"); };
  const shared = (a, b) => Object.keys({ ...a, ...b }).filter(k => k !== "skip" && k !== "ran" && JSON.stringify(a[k]) === JSON.stringify(b[k])).length;
  const old = (S.schedKeys || []).slice();
  const cur = items.map(s => ({ f: JSON.parse(JSON.stringify(s)), sig: sigOf(s), key: "" }));
  for (const c of cur) {
    const j = old.findIndex(o => o.sig === c.sig);
    if (j >= 0) { c.key = old[j].key; old.splice(j, 1); }
  }
  for (let free = cur.filter(c => !c.key); free.length && old.length;) {
    let best = null;
    for (const c of free) for (const o of old) { const n = shared(c.f, o.f); if (!best || n > best.n) best = { c, o, n }; }
    if (best.n < 2) break;
    best.c.key = best.o.key;
    old.splice(old.indexOf(best.o), 1);
    free = free.filter(c => c !== best.c);
  }
  S.unfolded = S.unfolded || new Set();
  for (const o of old) S.unfolded.delete("sched-" + o.key);
  for (const c of cur) {
    if (c.key) continue;
    c.key = "t" + (S.schedSeq = (S.schedSeq || 0) + 1);
    if (added) S.unfolded.add("sched-" + c.key);
  }
  S.schedKeys = cur.map(({ f, sig, key }) => ({ f, sig, key }));
  return cur.map(c => c.key);
}

/* The first preset whose name matches (a warm one for sunset and the end of a wake-up), or "" when there is none. */
function schedulePresetLike(presets, re) {
  const p = (presets || []).find(x => re.test(x.name));
  return p ? p.name : "";
}

/* What "Something else" adds: a time with a Late night preset if there is one, else lights off. */
function scheduleBlankAction(presets) {
  const late = schedulePresetLike(presets, /late night/i);
  return late ? "preset:" + late : "off";
}

/* The quick picks of "Add a time": a name, an icon and the entry set_schedules takes (only presets that exist: a wake-up ends in
   a warm preset when there is one, and warm light at sunset is the lights on without one). */
function schedulePicks(presets) {
  const warm = schedulePresetLike(presets, /warm/i);
  const weekdays = [0, 1, 2, 3, 4], every = [0, 1, 2, 3, 4, 5, 6];
  return [
    { name: "Wake up at 7:00 on weekdays", icon: "timer",
      entry: { time: "07:00", days: weekdays, action: "wake:30", ...(warm ? { then: warm } : {}), enabled: true } },
    { name: "Lights off at midnight", icon: "power", entry: { time: "00:00", days: every, action: "off", enabled: true } },
    { name: "Fade off at bedtime", icon: "moon", entry: { time: "23:00", days: every, action: "sleep:30", enabled: true } },
    { name: "Warm light at sunset", icon: "bulb",
      entry: { time: "sunset", offset: 0, days: every, action: warm ? "preset:" + warm : "on", enabled: true } },
    { name: "Lights off when I leave for work", icon: "home", entry: { time: "08:30", days: weekdays, action: "off", enabled: true } },
  ];
}

/* The order Schedule shows its times in. The saved list is never touched: everything (switch, remove, skip, the text under an
   entry) goes on counting in it, only the rows are put in another order. Group 0 is what comes back, by time of day (a sunrise
   or sunset at its time today with its offset, or 06:00 and 18:00 when the sun gives none), group 1 the times for a date, soonest
   date first, group 2 what is switched off, group 3 what is over (a date for once that has passed, switched off or not). The
   same time: the order of the list. Gives, for each key, [its group, its place]. */
function scheduleOrder(items, keys, sun, now) {
  const two = n => String(n).padStart(2, "0"), year = now.getFullYear();
  const today = `${year}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
  const minute = s => {
    const isSun = s.time === "sunrise" || s.time === "sunset";
    const at = isSun ? (sun || {})[s.time] || (s.time === "sunrise" ? "06:00" : "18:00") : s.time;
    return Math.min(1439, Math.max(0, +at.slice(0, 2) * 60 + +at.slice(3, 5) + (isSun ? s.offset || 0 : 0)));
  };
  const day = s => {                  // (the next day a date comes by; "" for a time without one)
    const d = String(s.date || "");
    if (d.length !== 5) return d;     // (once: that very day)
    return `${year}-${d}` >= today ? `${year}-${d}` : `${year + 1}-${d}`;
  };
  const over = s => String(s.date || "").length === 10 && (!!s.ran || s.date < today);
  const all = items.map((s, i) => ({ i, group: over(s) ? 3 : s.enabled === false ? 2 : s.date ? 1 : 0, day: s.date ? day(s) : "", min: minute(s) }));
  all.sort((a, b) => a.group - b.group || (a.group === 1 ? a.day.localeCompare(b.day) : 0) || a.min - b.min || a.i - b.i);
  return Object.fromEntries(all.map((x, n) => [keys[x.i], [x.group, n]]));
}

/* Which entry runs next: {its index: "Next · today 17:00"}. The times come from the server's list of what is coming up
   (upcoming.py), never worked out here. Only when that list's entry is exactly the entry at that index: else no mark at all.
   Entries that start at the same minute are all marked. */
function scheduleNextMarks(items, upcoming, now) {
  const plain = e => JSON.stringify(Object.keys(e || {}).sort().map(k => [k, e[k]]));
  const coming = (upcoming || []).filter(it => it.kind === "schedule" && !it.skipped && new Date(it.at) > now)
    .sort((a, b) => a.at.localeCompare(b.at));
  const marks = {};
  for (const it of coming.filter(x => x.at === coming[0].at)) {
    if (!items[it.index] || plain(items[it.index]) !== plain(it.entry)) return {};
    const at = new Date(it.at), tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    const word = at.toDateString() === now.toDateString() ? "today" : at.toDateString() === tomorrow.toDateString() ? "tomorrow" : "";
    if (word) marks[it.index] = `Next · ${String(it.entry.action).startsWith("wake:") ? "starts " : ""}${word} ${it.at.slice(11, 16)}`;
  }
  return marks;
}

/* The marks as they stand, for drawing and for settingsSignature (so the page is drawn again when they move). While the
   Schedule tab shows, the list is asked for again after a change and once a minute; an answer counts for as long as the
   times are the ones it was asked for (Home's answer too, so the mark is there when the tab opens), else nothing is marked. */
function scheduleNext() {
  if (S.page === "setup" && S.setupTab === "schedule" && !S.schedAsking && !S.upcomingBusy && typeof loadUpcoming === "function") {
    const rev = S.data.revision;
    if (rev !== S.schedAskedRev || Date.now() - S.schedAskedAt >= 60000) {
      S.schedAsking = true;
      S.schedAskedRev = rev;
      S.schedAskedAt = Date.now();
      Promise.resolve(loadUpcoming()).finally(() => { S.schedAsking = false; });
    }
  }
  const items = S.data.schedules || [];
  return S.upcomingFor === JSON.stringify(items) ? scheduleNextMarks(items, S.upcoming, new Date()) : {};
}

function scheduleSection() {
  const items = (S.data.schedules || []).map(s => ({ ...s, days: [...s.days] }));
  const had = new Set((S.schedKeys || []).map(o => o.key));
  const keys = scheduleKeys(items, !!S.schedAdded);
  const fresh = S.schedAdded ? keys.find(k => !had.has(k)) : "";      // (the time just added: it gets the focus once drawn)
  S.schedAdded = false;
  const save = async () => {
    const r = await callRaw("set_schedules", items);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save the schedule", true);
    S.settingsSig = "";
    refresh(true);
  };
  const actionItems = [["off", "Lights off"], ["on", "Lights on"],
    ["wake:15", "Wake up slowly (15 min)"], ["wake:30", "Wake up slowly (30 min)"], ["wake:45", "Wake up slowly (45 min)"],
    ["sleep:15", "Fade off over 15 minutes"], ["sleep:30", "Fade off over 30 minutes"],
    ["sleep:45", "Fade off over 45 minutes"], ["sleep:60", "Fade off over 60 minutes"],
    ["show", "Start the light show"],
    ...presetGroups()];
  const actions = flatChoices(actionItems);
  // "Lights off" and "Lights on" can reach all lights, the PC's, the room's or one of your groups (a "lights" field: "all" is the default).
  const myGroups = (S.data.groups || []).map(g => g.name);
  const takesLights = s => s.action === "on" || s.action === "off";
  const groupGone = s => takesLights(s) && String(s.lights || "").startsWith("group:")
    && !myGroups.some(n => n.toLowerCase() === s.lights.slice(6).toLowerCase());
  const lightChoices = s => [["all", "All lights"], ["pc", "PC lights"], ["room", "Room lights"],
    ...myGroups.map(n => ["group:" + n, n]),
    ...(groupGone(s) ? [[s.lights, `${s.lights.slice(6)} (group removed)`]] : [])];
  const sameLights = (s, v) => v === (s.lights || "all") || (v.startsWith("group:") && v.toLowerCase() === String(s.lights).toLowerCase());
  // A fade off starts at its time and the lights are off that many minutes later (a wake-up starts early, to be ready at its time).
  // (the clock time `min` minutes after "HH:MM", or before it)
  const later = (time, min) => {
    const m = (+time.slice(0, 2) * 60 + +time.slice(3, 5) + min + 1440) % 1440;
    return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
  };
  const isClock = s => /^\d\d:\d\d$/.test(s.time);
  const fadeStatus = s => {
    if (!/^sleep:\d+$/.test(s.action)) return "";
    const min = +s.action.slice(6);
    return "your lights start fading, and they're off " + (isClock(s) ? `at ${later(s.time, min)}` : `${min} minutes later`);
  };
  // A preset can arrive slowly ("over": minutes, 0 or none is now: the lights glide there, glide.py) and a wake-up can end on a
  // preset ("then": its name: after the bright warm white the lights glide into it for about a minute). Neither is saved when it is the default.
  const isPreset = s => String(s.action).startsWith("preset:");
  const isWake = s => String(s.action).startsWith("wake:");
  const overChoices = [[0, "Now"], [5, "Over 5 minutes"], [15, "Over 15 minutes"], [30, "Over 30 minutes"], [60, "Over 60 minutes"]];
  const presetNames = (S.data.presets || []).map(p => p.name);
  const thenGone = s => isWake(s) && !!s.then && !presetNames.includes(s.then);
  const thenChoices = s => [["", "Nothing"], ...presetGroups(p => p.name),
    ...(thenGone(s) ? [[s.then, `${s.then} (preset removed)`]] : [])];
  // (a time can still name a preset that was deleted: then nothing happens)
  const presetGone = s => isPreset(s) && !presetNames.includes(s.action.slice(7));
  const glideStatus = s => {
    if (!isPreset(s) || !s.over) return "";
    return `your lights start changing to ${s.action.slice(7)}, and show it ` + (isClock(s) ? `at ${later(s.time, s.over)}` : `${s.over} minutes later`);
  };
  // A leeway: the entry runs up to that many minutes after its time, a minute picked for each day (manager.schedule_shift: the
  // same all day and after a restart). The server says today's time ("Today at 23:12"); only the choices are here. None is the default.
  const leewayChoices = [[0, "Exactly"], [5, "Up to 5 min later"], [15, "Up to 15 min later"], [30, "Up to 30 min later"], [60, "Up to 60 min later"]];
  const leewayStatus = (s, i) => {
    if (!s.leeway) return "";
    const today = (S.data.scheduleToday || [])[i] || "";
    return (today ? `${today}. ` : "") + `The time changes a little each day: up to ${s.leeway} minutes after the time above.`;
  };
  const sunNow = S.data.sun || {};
  const isSun =s => s.time === "sunrise" || s.time === "sunset";
  // Today's time for a sun schedule, with its offset, kept within the day; "" when the sun doesn't rise or set today.
  const sunToday = s => {
    const at = sunNow[s.time];
    if (!at) return "";
    const m = Math.min(1439, Math.max(0, +at.slice(0, 2) * 60 + +at.slice(3, 5) + (s.offset || 0)));
    return String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0");
  };
  const offsets = [[-120, "2 h before"], [-90, "1½ h before"], [-60, "1 h before"], [-45, "45 min before"],
    [-30, "30 min before"], [-15, "15 min before"], [0, "on time"], [15, "15 min after"], [30, "30 min after"],
    [45, "45 min after"], [60, "1 h after"], [90, "1½ h after"], [120, "2 h after"]];
  // (each choice shows the time it means today: "30 min before · 16:01")
  const offsetText = (s, v, t) => { const at = sunToday({ ...s, offset: v }); return at ? `${t} · ${at}` : t; };
  const offsetsFor = s => offsets.some(o => o[0] === (s.offset || 0)) ? offsets
    : [...offsets, [s.offset, `${Math.abs(s.offset)} min ${s.offset < 0 ? "before" : "after"}`]].sort((a, b) => a[0] - b[0]);
  // An entry runs on weekdays, or on a date: "12-24" every year, "2026-12-24" once (schedule_dates.py checks it again).
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const pad = n => String(n).padStart(2, "0");
  const hasDate = s => !!s.date;
  const dateParts = s => {
    const p = String(s.date).split("-").map(Number);
    return p.length === 2 ? { year: 0, month: p[0], day: p[1] } : { year: p[0], month: p[1], day: p[2] };
  };
  const makeDate = ({ year, month, day }) =>        // (a day the month doesn't have becomes its last: 31 → 30 when the month changes)
    (year ? year + "-" : "") + pad(month) + "-" + pad(Math.min(day, new Date(year || 2000, month, 0).getDate()));
  const now = new Date();
  const todayIso = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const niceDate = p => `${p.day} ${MONTHS[p.month - 1].slice(0, 3)} ${p.year}`;
  const dateStatus = s => {
    if (!hasDate(s)) return "";
    const p = dateParts(s);
    if (!p.year) return p.month === 2 && p.day === 29 ? "In years without 29 February it runs on 28 February." : "";
    if (s.ran) return `Ran on ${niceDate(p)}`;
    return s.date < todayIso ? `Didn't run on ${niceDate(p)}, Glowstage wasn't running then. Remove it, or pick a new date.` : "";
  };
  const setDate = (s, parts) => { s.date = makeDate(parts); delete s.ran; delete s.skip; save(); };
  // Skip the next one: the entry's next time doesn't run, then it is normal again by itself (manager.skip_next_schedule).
  // The server keeps the day it skips ("skip": "2026-12-01") and drops it when the time or days change or the day has passed.
  // An entry for one date has only one time: for that the On switch is the way (so no button).
  const canSkip = s => s.enabled !== false && !s.ran && !(hasDate(s) && String(s.date).length === 10);
  const skipWhen = s => {            // "23:00 tomorrow", "08:00 on Friday", "sunset tomorrow"; "" when there is no skip, or it has passed
    if (!s.skip || !canSkip(s)) return "";
    const [y, m, d] = s.skip.split("-").map(Number), day = new Date(y, m - 1, d), days = Math.round((day - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    const clock = isSun(s) ? (days === 0 ? sunToday(s) : s.time) : s.time;
    if (days < 0 || (days === 0 && /^\d\d:\d\d$/.test(clock) && clock <= `${pad(now.getHours())}:${pad(now.getMinutes())}`)) return "";
    return `${clock} ` + (days === 0 ? "today" : days === 1 ? "tomorrow" : days < 7 ? "on " + DAY_NAMES[(day.getDay() + 6) % 7] : "on " + niceDate({ year: y, month: m, day: d }));
  };
  const sameEntry = s => { const { skip, ran, ...rest } = s; return rest; };
  const skipCall = async (i, s, method) => {
    const r = await callRaw(method, i, sameEntry(s));       // (the entry goes along: if the list changed, the server finds the right one, or does nothing)
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't change the schedule", true);
    S.settingsSig = "";
    await refresh(true);
    return r && r.ok !== false ? r.result : null;
  };
  const skipNext = async (i, s) => {
    const got = await skipCall(i, s, "skip_next_schedule");
    if (!got) return;
    if (got.paused) return toast("That entry runs only once, so it is switched off now. The switch brings it back.");
    const when = skipWhen({ ...s, skip: got.skip });
    toast(when ? `Skips ${when}.` : "Skipped.", false, { label: "Undo skip", run: () => skipCall(i, s, "unskip_schedule") });
  };
  // What it runs on: days of the week, the same date every year, or one date. (One date starts as the next time that day comes.)
  const kindOf = s => !hasDate(s) ? "days" : dateParts(s).year ? "once" : "year";
  const setKind = (s, kind) => {
    if (kind === kindOf(s)) return;
    if (kind === "days") { delete s.date; delete s.ran; return save(); }
    const p = hasDate(s) ? dateParts(s) : { month: now.getMonth() + 1, day: now.getDate() };
    let year = 0;
    if (kind === "once") year = makeDate({ ...p, year: now.getFullYear() }) < todayIso ? now.getFullYear() + 1 : now.getFullYear();
    if (hasDate(s)) return setDate(s, { ...p, year });
    s.date = makeDate({ ...p, year });
    save();
  };
  const kindChoice = s => h("div", { class: "seg sched-kind", role: "radiogroup", "aria-label": "Runs on" },
    [["days", "Days of the week"], ["year", "Every year"], ["once", "One date"]].map(([v, t]) =>
      h("button", { type: "button", role: "radio", text: t, "aria-label": t, "aria-checked": String(v === kindOf(s)),
        tabindex: v === kindOf(s) ? "0" : "-1", onclick: () => setKind(s, v) })));
  const dateControls = s => {
    const p = dateParts(s);
    const years = [...new Set([...Array.from({ length: 6 }, (_, k) => now.getFullYear() + k), p.year].filter(Boolean))].sort();
    return h("div", { class: "sched-date" },
      h("select", { class: "sched-day", "aria-label": "Day of the month", onchange: e => setDate(s, { ...p, day: +e.target.value }) },
        Array.from({ length: 31 }, (_, k) => k + 1).map(d => h("option", { value: String(d), text: String(d), selected: d === p.day }))),
      h("select", { class: "sched-month", "aria-label": "Month", onchange: e => setDate(s, { ...p, month: +e.target.value }) },
        MONTHS.map((t, k) => h("option", { value: String(k + 1), text: t, selected: k + 1 === p.month }))),
      p.year ? h("select", { class: "sched-year", "aria-label": "Year", onchange: e => setDate(s, { ...p, year: +e.target.value }) },
        years.map(y => h("option", { value: String(y), text: String(y), selected: y === p.year }))) : null);
  };
  const dayChips = s => h("div", { class: "sched-days", role: "group", "aria-label": "Days" }, DAY_LETTERS.map((l, k) =>
    h("button", { type: "button", class: "day" + (s.days.includes(k) ? " is-on" : ""), text: l, title: DAY_NAMES[k],
      "aria-pressed": String(s.days.includes(k)), "aria-label": DAY_NAMES[k],
      onclick: () => {
        const on = s.days.includes(k);
        if (on && s.days.length === 1) return;          // at least one day
        s.days = on ? s.days.filter(x => x !== k) : [...s.days, k].sort();
        save();
      } })));
  const quickDays = s => h("div", { class: "sched-quick" },
    [["Every day", [0, 1, 2, 3, 4, 5, 6]], ["Weekdays", [0, 1, 2, 3, 4]], ["Weekends", [5, 6]]].map(([t, days]) => {
      const on = [...s.days].sort().join() === days.join();
      return h("button", { type: "button", class: "link-btn", text: t, "aria-label": t, "aria-pressed": String(on),
        onclick: () => { if (!on) { s.days = [...days]; save(); } } });
    }));
  // The entry in plain words, for its one line: the clock time in a column of its own ("07:00"; a sunrise or sunset at its time
  // today), then "Weekdays · Wake up slowly (30 min), then Focus". A sun time says in words what it is: "30 min before sunset".
  const clockText = s => isSun(s) ? sunToday(s) || "–" : s.time;
  const whenText = s => {
    if (!isSun(s)) return "";
    const off = s.offset || 0, label = (offsetsFor(s).find(o => o[0] === off) || [0, ""])[1];
    return (off ? `${label} ${s.time}` : `At ${s.time}`) + (sunToday(s) ? "" : " (not today)");
  };
  const daysText = s => {
    if (hasDate(s)) {
      const p = dateParts(s), day = `${MONTHS[p.month - 1].slice(0, 3)} ${p.day}`;
      return p.year ? `${day}, ${p.year}` : `${day} · every year`;
    }
    const d = [...s.days].sort().join("");
    return d === "0123456" ? "Every day" : d === "01234" ? "Weekdays" : d === "56" ? "Weekends" : s.days.map(k => DAY_NAMES[k].slice(0, 3)).join(", ");
  };
  const whatText = s => {
    const known = actions.find(a => a[0] === s.action);
    let t = known ? known[1] : String(s.action).replace(/^preset:/, "");
    if (isPreset(s) && s.over) t += `, over ${s.over} min`;
    if (isWake(s) && s.then) t += `, then ${s.then}`;
    if (takesLights(s) && s.lights && s.lights !== "all") {
      const l = groupGone(s) ? [s.lights, s.lights.slice(6)] : lightChoices(s).find(([v]) => sameLights(s, v));
      if (l) t += ` (${l[1]})`;                  // (a removed group: its name, and the line's tag says it's gone)
    }
    return t;
  };
  // What shows next to the line when it matters: a warning, a skip, a pause (the longer words are in the editor).
  const next = scheduleNext();
  const tagsOf = s => [
    next[items.indexOf(s)] ? [next[items.indexOf(s)], false, "is-next"] : null,
    presetGone(s) || thenGone(s) ? ["preset removed", true] : null,
    groupGone(s) ? ["group removed", true] : null,
    hasDate(s) && !s.ran && dateStatus(s).startsWith("Didn't run") ? ["didn't run", true] : null,
    s.ran ? ["ran", false] : null,
    s.enabled === false ? ["paused", false] : null,
    skipWhen(s) ? ["skips " + skipWhen(s).replace(/^\S+ /, ""), false] : null].filter(Boolean);
  const tagEl = ([t, warn, more]) => h("span", { class: "sched-tag" + (warn ? " is-warn" : "") + (more ? " " + more : ""), text: t });
  // (switched on, not over, and its preset or group is gone: the same orange dot as a light that needs you)
  const doesNothing = s => s.enabled !== false && !isOver(s) && (presetGone(s) || groupGone(s));
  const sumOf = s => h("span", { class: "sched-sum" },
    doesNothing(s) ? h("i", { class: "dev-dot is-warn sched-dot", "aria-hidden": "true" }) : null,
    h("span", { class: "sched-clock", text: clockText(s) }),
    h("span", { class: "sched-rest" },
      h("span", { class: "sched-sum-text", text: [whenText(s), daysText(s), whatText(s)].filter(Boolean).join(" · ") }),
      tagsOf(s).map(tagEl)));
  // The sentence under the form: what this time will do and, when the list of what is coming up says so, when it runs next.
  const andList = names => names.length < 2 ? names.join("") : names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
  const repeatWords = s => {
    if (hasDate(s)) {
      const p = dateParts(s), day = `${p.day} ${MONTHS[p.month - 1]}`;
      return p.year ? `On ${day} ${p.year}` : `Every year on ${day}`;
    }
    const d = daysText(s);
    return d === "Every day" ? d : d === "Weekdays" ? "Every weekday" : "Every " + andList([...s.days].sort().map(k => DAY_NAMES[k]));
  };
  const atWords = s => {
    if (!isSun(s)) return `at ${s.time}`;
    const off = s.offset || 0;
    return off ? `${(offsetsFor(s).find(o => o[0] === off) || [0, ""])[1]} ${s.time}` : `at ${s.time}`;
  };
  const lightWords = s => {
    const v = String(s.lights || "all");
    if (v === "pc") return "your PC lights";
    if (v === "room") return "your room lights";
    if (!v.startsWith("group:")) return "your lights";
    return "the lights in " + (myGroups.find(n => n.toLowerCase() === v.slice(6).toLowerCase()) || v.slice(6));
  };
  const doesWords = s => {
    const at = atWords(s);
    if (groupGone(s)) return `${at} nothing happens, because the group ${s.lights.slice(6)} is removed`;
    if (presetGone(s)) return `${at} nothing happens, because the preset ${s.action.slice(7)} is removed`;
    if (takesLights(s)) return `${at} ${lightWords(s)} ${s.action === "on" ? "come on" : "go off"}`;
    if (isWake(s)) {
      const min = +s.action.slice(5), end = !s.then ? "" : thenGone(s) ? " and end in warm white" : ` and end on ${s.then}`;
      const before = isClock(s) && +s.time.slice(0, 2) * 60 + +s.time.slice(3, 5) < min;      // (a wake-up just after midnight begins the evening before)
      const start = isClock(s) ? `from ${later(s.time, -min)}${before ? " the evening before" : ""}` : `over ${min} minutes`;
      const up = `are fully up ${atWords(s)}`;
      return `your lights wake up slowly ${start}${end ? `, ${up}${end}` : ` and ${up}`}`;
    }
    if (fadeStatus(s)) return `${at} ${fadeStatus(s)}`;
    if (glideStatus(s)) return `${at} ${glideStatus(s)}`;
    return `${at} ${s.action === "show" ? "the light show starts" : `your lights show ${s.action.replace(/^preset:/, "")}`}`;
  };
  // (only the server's list says when: an entry it doesn't name has no "Next")
  const plain = e => JSON.stringify(Object.keys(e || {}).sort().map(k => [k, e[k]]));
  const nextWords = (s, i) => {
    if (s.enabled === false || groupGone(s) || presetGone(s) || S.upcomingFor !== JSON.stringify(S.data.schedules || [])) return "";
    const it = (S.upcoming || []).filter(x => x.kind === "schedule" && x.index === i && !x.skipped && new Date(x.at) > now)
      .sort((a, b) => a.at.localeCompare(b.at))[0];
    if (!it || plain(it.entry) !== plain((S.data.schedules || [])[i])) return "";
    const days = Math.round((new Date(it.at).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 864e5);
    const day = days === 0 ? "today" : days === 1 ? "tomorrow" : "";
    return day && `Next: ${day}${isWake(s) ? ", starting at" : ""} ${it.at.slice(11, 16)}.`;
  };
  const isOver = s => hasDate(s) && !!dateParts(s).year && (!!s.ran || s.date < todayIso);
  const sentenceOf = (s, i) => {
    if (isOver(s)) return `This was for ${niceDate(dateParts(s))}, so it won't run again.`;
    const next = nextWords(s, i), skip = skipWhen(s);
    // (the server's time for today doesn't know about a skip)
    const leeway = !s.leeway ? "" : next || skip || s.enabled === false ? leewayStatus(s, -1) : leewayStatus(s, i);
    return [`${repeatWords(s)}${isWake(s) && !groupGone(s) ? "," : ""} ${doesWords(s)}.`,
      s.enabled === false ? "It is switched off, so nothing happens." : "",
      skip ? `Skips ${skipWhen(s)}.` : "", leeway, next].filter(Boolean).join(" ");
  };
  // Skip and its undo are one button to the hand: the focus stays on it when the words change.
  const refocusSkip = key => {
    const b = typeof $ === "function" && $(`#set-schedule details[data-fold="sched-${key}"] .sched-skip`);
    if (b) b.focus({ preventScroll: true });
  };
  const note = (text, warn) => h("p", { class: "sched-status sched-note" + (warn ? " is-warn" : " muted"), text });
  const field = (label, ...kids) => [h("span", { class: "sched-label", text: label }), h("div", { class: "sched-field" }, ...kids)];
  // One line per entry, its switch and Remove beside it; the line opens the editor: a small form with a word before each line.
  const row = (s, i) => h("div", { class: "sched-row" + (s.enabled === false ? " is-paused" : "") + (s.ran ? " is-done" : ""),
    role: "group", "aria-label": `Schedule entry ${i + 1}, ${s.time}`, "data-i": String(i) },
    foldable("sched-" + keys[i], sumOf(s),
    h("div", { class: "sched-form" },
    field("When", h("div", { class: "sched-line" },
      h("select", { class: "sched-when", "aria-label": "When", onchange: e => {
        const v = e.target.value;
        if (v === "at") { s.time = /^\d\d:\d\d$/.test(s.time) ? s.time : "23:00"; delete s.offset; }
        else { s.time = v; s.offset = s.offset || 0; }
        save();
      } }, [["at", "At a time"], ["sunrise", "At sunrise"], ["sunset", "At sunset"]].map(([v, t]) =>
        h("option", { value: v, text: t, selected: v === (isSun(s) ? s.time : "at") }))),
      isSun(s)
        ? h("select", { class: "sched-offset", "aria-label": "How long before or after", onchange: e => { s.offset = +e.target.value; save(); } },
            offsetsFor(s).map(([v, t]) => h("option", { value: String(v), text: offsetText(s, v, t), selected: v === (s.offset || 0) })))
        : h("input", { class: "text-input sched-time", type: "time", value: s.time, "aria-label": "Time",
            onchange: e => { if (e.target.value) { s.time = e.target.value; save(); } } })),
      isSun(s) && !sunToday(s) ? note(`There is no ${s.time} today, so it doesn't run today.`, true) : null),
    field("Repeat", kindChoice(s),
      h("div", { class: "sched-line" }, hasDate(s) ? dateControls(s) : [dayChips(s), quickDays(s)]),
      dateStatus(s) ? note(dateStatus(s), dateStatus(s).startsWith("Didn't run")) : null),
    field("Do", h("div", { class: "sched-line" },
      h("select", { class: "sched-action", "aria-label": "What happens", onchange: e => {
        s.action = e.target.value;
        if (!takesLights(s)) delete s.lights;        // (which lights only means something for on and off)
        if (!isPreset(s)) delete s.over;             // (slowly only means something for a preset, and "then" for a wake-up)
        if (!isWake(s)) delete s.then;
        save();
      } },
        optionNodes(presetGone(s) ? [...actionItems, [s.action, `${s.action.slice(7)} (preset removed)`]] : actionItems, s.action)),
      takesLights(s)
        ? h("select", { class: "sched-lights", "aria-label": "Which lights",
            onchange: e => { if (e.target.value === "all") delete s.lights; else s.lights = e.target.value; save(); } },
            lightChoices(s).map(([v, t]) => h("option", { value: v, text: t, selected: sameLights(s, v) })))
        : null),
      presetGone(s) ? note(`${s.action.slice(7)} is removed, so this does nothing. Pick something else, or remove it.`, true) : null,
      groupGone(s) ? note("That group is removed, so this does nothing. Pick other lights, or remove it.", true) : null),
    isPreset(s)
      ? field("How fast", h("div", { class: "sched-line" },
          h("select", { class: "sched-over", "aria-label": "How fast the preset arrives",
            onchange: e => { if (+e.target.value) s.over = +e.target.value; else delete s.over; save(); } },
            overChoices.map(([v, t]) => h("option", { value: String(v), text: t, selected: v === (s.over || 0) })))))
      : null,
    isWake(s)
      ? field("Then", h("div", { class: "sched-line" },
          h("select", { class: "sched-then", "aria-label": "Preset after the wake-up",
            onchange: e => { if (e.target.value) s.then = e.target.value; else delete s.then; save(); } },
            optionNodes(thenChoices(s), s.then || ""))),
          thenGone(s) ? note(`${s.then} is removed, so the wake-up just ends in warm white. Pick another preset, or Nothing.`, true) : null)
      : null),
    // (for looking at home while away: one quiet line, open while it is used)
    h("div", { class: "sched-vary" }, foldableIf("vary-" + keys[i], "More: vary the time a little each day", !!s.leeway,
      h("div", { class: "sched-line" },
        h("select", { class: "sched-leeway", "aria-label": "How exact the time is",
          onchange: e => {
            if (+e.target.value) s.leeway = +e.target.value; else delete s.leeway;
            S.unfolded.add("vary-" + keys[i]);        // (it stays open under your hand, also back at Exactly)
            save();
          } },
          leewayChoices.map(([v, t]) => h("option", { value: String(v), text: t, selected: v === (s.leeway || 0) })))))),
    h("div", { class: "sched-foot" },
      h("p", { class: "sched-sentence", text: sentenceOf(s, i) }),
      canSkip(s) ? (skipWhen(s)
        ? h("button", { class: "btn btn-sm sched-skip", type: "button", text: "Undo skip", "aria-label": `Undo skip of ${s.time}`,
            onclick: async () => { await skipCall(i, s, "unskip_schedule"); refocusSkip(keys[i]); } })
        : h("button", { class: "btn btn-sm sched-skip", type: "button", text: "Skip the next one", "aria-label": `Skip the next one at ${s.time}`,
            onclick: async () => { await skipNext(i, s); refocusSkip(keys[i]); } })) : null)),
    h("div", { class: "sched-ctl" },       // (outside the line: a summary holds no controls)
      h("input", { type: "checkbox", class: "switch", checked: s.enabled !== false, "aria-label": "On",
        title: s.enabled !== false ? "On" : "Paused", onchange: e => { s.enabled = e.target.checked; save(); } }),
      h("button", { class: "icon-btn", type: "button", "aria-label": `Remove ${s.time}`, title: "Remove",
        onclick: () => {
          const order = [...keys].sort((a, b) => S.schedFirst[a][1] - S.schedFirst[b][1]), at = order.indexOf(keys[i]);
          S.schedGone = [keys[i], ...order.slice(at + 1), ...order.slice(0, at).reverse()];      // (where the focus goes next)
          items.splice(i, 1); save();
        } }, icon("x"))));
  // The order: decided when the tab is drawn anew (or a time is new here) and then held while you look at it (S.schedFirst, like
  // Setup → Games), so a row doesn't move away when you change its time or switch it off.
  if (!S.schedFirst || S.page !== "setup" || S.setupTab !== "schedule" || keys.some(k => !S.schedFirst[k]))
    S.schedFirst = scheduleOrder(items, keys, sunNow, now);
  // (`i` stays the entry's place in the saved list; only what a screen reader calls the row counts in the shown order)
  const shown = items.map((s, i) => i).sort((a, b) => S.schedFirst[keys[a]][1] - S.schedFirst[keys[b]][1]).map((i, n) => {
    const el = row(items[i], i);
    el.setAttribute("aria-label", `Schedule entry ${n + 1}, ${items[i].time}`);
    return { s: items[i], el, group: S.schedFirst[keys[i]][0] };
  });
  const inGroup = g => shown.filter(x => x.group === g);
  const head = text => h("h4", { class: "sched-head", text });
  const list = () => {
    const dated = inGroup(1), off = inGroup(2), over = inGroup(3);
    const missed = over.filter(x => tagsOf(x.s).some(t => t[0] === "didn't run")).length;
    return h("div", { class: "sched-list" },
      inGroup(0).map(x => x.el),
      dated.length ? [head("On a date"), ...dated.map(x => x.el)] : null,
      // (one or two switched off stay in sight under a heading; more are folded away, and the fold opens by itself when one of them
      // has a problem)
      off.length > 2
        ? h("div", { class: "sched-more" }, foldableIf("sched-off", `${off.length} switched off`,
          off.some(x => tagsOf(x.s).some(t => t[1])), ...off.map(x => x.el)))
        : off.length ? [head("Switched off"), ...off.map(x => x.el)] : null,
      // (what is over is one closed line; its Remove buttons are inside it)
      over.length ? h("div", { class: "sched-more sched-past" }, foldable("sched-past",
        h("span", { class: "sched-past-line" }, h("span", { text: over.length === 1 ? "1 that is over" : `${over.length} that are over` }),
          missed ? tagEl([`${missed} didn't run`, true]) : null),
        ...over.map(x => x.el))) : null);
  };
  if (fresh && typeof setTimeout === "function") setTimeout(() => {
    const line = S.page === "setup" && S.setupTab === "schedule" && $(`#set-schedule details[data-fold="sched-${fresh}"] > summary`);
    if (line) landOn(line.closest(".sched-row"), line);
  }, 0);
  if (S.schedGone && !keys.includes(S.schedGone[0])) {
    const near = S.schedGone.filter(k => keys.includes(k));
    S.schedGone = null;
    if (typeof setTimeout === "function") setTimeout(() => {
      if (S.page !== "setup" || S.setupTab !== "schedule") return;
      const lines = near.map(k => $(`#set-schedule details[data-fold="sched-${k}"] > summary`));
      const line = lines.find(el => el && !el.closest(".sched-row").closest("details:not([open])")) || $("#set-schedule .sched-add .btn");
      if (line) line.focus({ preventScroll: true });
    }, 0);
  }
  // The six parts under the times. Those that are on are in view; the others are behind one line that names them. Which is which
  // is decided when the tab opens (and held, like the order of the times), so a row doesn't move while you switch it. Then the
  // folds of this tab start closed again.
  const partList = [
    ["night", "night limit", !!(S.data.night || {}).on, nightPart],
    ["quiet", "quiet hours", !!(S.data.quietHours || {}).on, quietPart],
    ["wake", "OK to wake", !!((S.data.okToWake || {}).on || (S.data.okToWake || {}).trial), okToWakePart],
    ["breaks", "break reminders", ((S.data.breakReminders || {}).kinds || []).some(k => k.on), breakRemindersPart],
    ["away", "while you're away", !!(S.data.presence || {}).on, awayPart],
    ["newyear", "New Year's Eve", !!((S.data.settings || {}).newyear_countdown || (S.data.newYear || {}).phase), newYearPart]];
  if (!S.schedParts || S.page !== "setup" || S.setupTab !== "schedule") {
    S.schedParts = partList.filter(p => p[2]).map(p => p[0]);
    for (const key of ["sched-past", "sched-off", "sched-more", ...partList.map(p => "sched-" + p[0])]) {
      if (S.unfolded) S.unfolded.delete(key);
      if (S.foldedShut) S.foldedShut.delete(key);
    }
  }
  const inView = partList.filter(p => S.schedParts.includes(p[0])), rest = partList.filter(p => !S.schedParts.includes(p[0]));
  return h("section", { class: "set-section", id: "set-schedule" },
    mark(h("h3", { text: "Schedule" }), "schedules"),
    h("p", { class: "hint", text: "Your lights change by themselves at these times, as long as Glowstage runs." }),
    h("div", { class: "form-actions sched-add" },
      h("button", { class: "btn", type: "button", text: items.length ? "Add another time" : "Add a time",
        "aria-haspopup": "menu",
        onclick: e => {
          const btn = e.currentTarget;
          if (actionMenu && actionMenu.anchor === btn) { closeActionMenu(true); return; }
          const add = entry => {
            items.push(entry);
            S.schedAdded = true;        // (the new time opens its editor when Schedule is drawn again)
            save();
          };
          openActionMenu(btn, [
            ...schedulePicks(S.data.presets || []).map(p => ({ text: p.name, icon: p.icon, label: p.name, run: () => add(p.entry) })),
            { text: "Something else", icon: "plus", label: "Something else", hint: "An empty time to fill in", rule: true,
              run: () => add({ time: "23:00", days: [0, 1, 2, 3, 4, 5, 6], action: scheduleBlankAction(S.data.presets || []), enabled: true }) },
          ], "Add a time");
        } }),
      moreInfo("schedule",
        "Glowstage can run in the tray. A time can follow weekdays, or a date: every year (a birthday, Christmas Eve) or just once. When a date and a weekday are due at the same time, the date goes last, so its look is the one that stays.")),
    items.length ? list() : null,
    h("div", { class: "sched-parts" },
      inView.map(p => p[3]()),
      rest.length ? h("div", { class: "night-part sched-rest-parts" },
        foldable("sched-more", "More: " + rest.map(p => p[1]).join(", "), ...rest.map(p => p[3]()))) : null));
}

/* The line of a part of Schedule: its title, what it does in a few muted words and its state. */
function partHead(title, what, state) {
  return h("span", { class: "part-head" }, title,
    h("span", { class: "hint part-what", text: what }),
    h("span", { class: "part-state muted" + (state.startsWith("On") ? " is-on" : ""), text: state }));
}
/* The row of a part: its line, with its switch beside it (not inside it: a summary holds no controls). The line opens the part's
   settings and its "How it works"; while the part is on they start open, and they are there only while it is on. */
function partRow(key, cls, on, title, what, state, sw, ...body) {
  return h("div", { class: "night-part " + cls },
    sw ? h("div", { class: "part-ctl" }, sw) : null,      // (before the line, so the switch comes before the settings by keyboard)
    foldableIf("sched-" + key, partHead(title, what, state), on, ...body));
}
function partSwitch(on, label, onchange) {
  return h("input", { type: "checkbox", class: "switch", checked: !!on, "aria-label": label, title: label, onchange });
}

/* Setup → Schedule → New Year's Eve: the lights count down the last ten seconds and burst into Fireworks at midnight
   (newyear.py). "Try it now" runs the same thing, with 30 seconds of fireworks. */
function newYearPart() {
  const ny = S.data.newYear || { on: false, phase: "", trial: false, text: "" };
  const on = !!(S.data.settings || {}).newyear_countdown;
  const go = async (call, ...args) => {
    const r = await callRaw(call, ...args);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't do that", true);
    S.settingsSig = "";
    refresh(true);
  };
  return partRow("newyear", "newyear-part", !!(on || ny.phase), mark(h("h4", { text: "New Year's Eve" }), "newyear"),
    "A countdown and fireworks at midnight.", on ? "On · 31 December" : "Off",
    partSwitch(on, "Count down to the new year", e => go("set_setting", "newyear_countdown", e.target.checked)),
    on || ny.phase ? [
      ny.text ? h("p", { class: "hint", text: ny.text }) : null,
      h("div", { class: "form-actions" },
        ny.phase
          ? h("button", { class: "btn", type: "button", text: "Stop", onclick: () => go("stop_newyear") })
          : h("button", { class: "btn", type: "button", text: "Try it now", title: "Ten seconds of countdown, then 30 seconds of fireworks",
            onclick: () => go("try_newyear") }))] : null,
    moreInfo("newyear", "From 23:59:50 on 31 December your lights count down the last ten seconds: a sweep of light that shrinks by a tenth every second, nothing that flashes. At midnight they burst into the Fireworks look for 10 minutes, and then they go back to how they were. Lights you leave alone stay as they are, and a light you change yourself is left alone too. It uses your PC's clock and only works while this PC is on and Glowstage runs: a PC that is asleep at midnight starts nothing late."));
}

/* Setup → Schedule → While you're away: the room looks lived in, with lights that come on and go off at a
   slightly different time each day (presence.py). */
function awayPart() {
  const p = S.data.presence || { on: false, lights: "room", groups: [], when: "sunset", at: "17:30", off: "23:30" };
  const groups = S.data.groups || [];
  // (a group that was deleted is left out: saving with its name would be refused, and it has no checkbox to untick)
  const fields = { on: p.on, lights: p.lights, groups: (p.groups || []).filter(n => groups.some(g => g.name === n)), when: p.when, at: p.at, off: p.off };
  const save = async () => {
    const r = await callRaw("set_presence", fields.on, fields.lights, fields.groups, fields.when, fields.at, fields.off);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const sunset = (S.data.sun || {}).sunset;
  return partRow("away", "away-part", !!p.on, mark(h("h4", { text: "While you're away" }), "presence"), "Makes it look like someone's home.",
    p.on ? `On · around ${p.when === "sunset" ? "sunset" : p.at} to ${p.off}` : "Off",
    partSwitch(p.on, "Make it look like someone's home", e => { fields.on = e.target.checked; save(); }),
    p.on ? [
      h("div", { class: "night-row" },
        h("span", { text: "Lights" }),
        h("select", { class: "night-max", "aria-label": "Which lights", onchange: e => { fields.lights = e.target.value; save(); } },
          [["room", "The room's lights"], ["groups", "Some of my groups"]].map(([v, t]) =>
            h("option", { value: v, text: t, selected: v === p.lights })))),
      p.lights === "groups"
        ? (groups.length
          ? h("div", { class: "night-row", role: "group", "aria-label": "Groups that play along" }, groups.map(g =>
            h("label", { class: "check-row" },
              h("input", { type: "checkbox", checked: fields.groups.includes(g.name), onchange: e => {
                fields.groups = e.target.checked ? [...fields.groups, g.name] : fields.groups.filter(n => n !== g.name); save(); } }),
              h("span", { text: g.name }))))
          : h("p", { class: "hint", text: "You have no groups yet: make one under Lights." }))
        : null,
      h("div", { class: "night-row" },
        h("span", { text: "Come on" }),
        h("select", { class: "night-max", "aria-label": "When the lights come on", onchange: e => { fields.when = e.target.value; save(); } },
          [["sunset", sunset ? `Around sunset · ${sunset} today` : "Around sunset"], ["time", "Around a time"]].map(([v, t]) =>
            h("option", { value: v, text: t, selected: v === p.when }))),
        p.when === "time"
          ? h("input", { type: "time", class: "text-input night-time", value: fields.at, "aria-label": "Time the lights come on",
            onchange: e => { if (e.target.value) { fields.at = e.target.value; save(); } } })
          : null,
        h("span", { text: "and go off around" }),
        h("input", { type: "time", class: "text-input night-time", value: fields.off, "aria-label": "Time the lights go off",
          onchange: e => { if (e.target.value) { fields.off = e.target.value; save(); } } }))] : null,
    moreInfo("away",
      "Each day the times move by up to 25 minutes, and now and then one light goes off while another comes on, in a plain warm white. Your PC's own lights stay as they are. While this is on, schedules and automatic looks leave your lights alone, and when you switch it off your lights go back to how they were.",
      "This only works while this PC is on and Glowstage runs."));
}

/* Setup → Schedule → Night limit: from the evening to the morning no light goes above a brightness (night.py). */
function nightPart() {
  const n = S.data.night || { on: false, from: "23:00", to: "07:00", max: 30, choices: [5, 10, 15, 20, 30, 40, 50, 60, 75] };
  const fields = { on: n.on, from: n.from, to: n.to, max: n.max };
  const save = async () => {
    const r = await callRaw("set_night_limit", fields.on, fields.from, fields.to, fields.max);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save the night limit", true);
    S.settingsSig = "";
    refresh(true);
  };
  const time = key => h("input", { type: "time", class: "text-input night-time", value: fields[key], "aria-label": key === "from" ? "From" : "Until",
    onchange: e => { if (e.target.value) { fields[key] = e.target.value; save(); } } });
  return partRow("night", "night-limit-part", !!n.on, mark(h("h4", { text: "Night limit" }), "night-limit"), "Keeps your lights dim at night.",
    n.on ? `On · ${n.from}–${n.to} · up to ${n.max}%` : "Off",
    partSwitch(n.on, "Keep my lights dim at night", e => { fields.on = e.target.checked; save(); }),
    n.on ? h("div", { class: "night-row" },
      h("span", { text: "From" }), time("from"), h("span", { text: "until" }), time("to"),
      h("span", { text: "no light above" }),
      h("select", { class: "night-max", "aria-label": "Highest brightness at night", onchange: e => { fields.max = +e.target.value; save(); } },
        (n.choices || []).map(v => h("option", { value: v, text: `${v}%`, selected: v === n.max })))) : null,
    moreInfo("night", "Whatever switches a light on, a preset, a game, the light show or your phone, it stays at or below this. The brightness you set isn't changed, and a wake-up light still comes up to full."));
}

/* Setup → Schedule → Quiet hours: in a time window, pulses and flashes that start by themselves stay dark (quiet.py). */
function quietPart() {
  const q = S.data.quietHours || { on: false, from: "23:00", to: "07:00", baby: true, scripts: false, same_as_night: false, nightOn: false, nightHours: ["23:00", "07:00"] };
  const fields = { on: q.on, from: q.from, to: q.to, baby: q.baby, scripts: q.scripts, same: q.same_as_night };
  const same = !!(q.same_as_night && q.nightOn);       // (the night limit's hours count only while the night limit is on)
  const hours = same && q.hours ? q.hours : [q.from, q.to];
  const save = async () => {
    const r = await callRaw("set_quiet_hours", fields.on, fields.from, fields.to, fields.baby, fields.scripts, fields.same);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save the quiet hours", true);
    S.settingsSig = "";
    refresh(true);
  };
  const time = key => h("input", { type: "time", class: "text-input night-time", value: same ? q.hours[key === "from" ? 0 : 1] : fields[key],
    disabled: same, "aria-label": key === "from" ? "Quiet from" : "Quiet until",
    onchange: e => { if (e.target.value) { fields[key] = e.target.value; save(); } } });
  const check = (label, key, on) => h("label", { class: "toggle-row" }, h("span", { text: label }),
    h("input", { type: "checkbox", class: "switch", checked: !!on, onchange: e => { fields[key] = e.target.checked; save(); } }));
  return partRow("quiet", "quiet-part", !!q.on, mark(h("h4", { text: "Quiet hours" }), "quiet-hours"), "No flashes by themselves at night.",
    q.on ? `On · ${hours[0]}–${hours[1]}` : "Off",
    partSwitch(q.on, "Keep my lights from flashing by themselves at night", e => { fields.on = e.target.checked; save(); }),
    q.on ? [
      h("div", { class: "night-row" },
        h("span", { text: "From" }), time("from"), h("span", { text: "until" }), time("to")),
      q.nightOn ? check(`Same hours as the night limit (${q.nightHours[0]} to ${q.nightHours[1]})`, "same", q.same_as_night) : null,
      check("Still show the baby crying", "baby", q.baby),
      check("Also hold back flashes from scripts and Home Assistant", "scripts", q.scripts)] : null,
    moreInfo("quiet", "In these hours the pulse for programs and your sound alerts stay dark, except the smoke or fire alarm, which always shows. Find me on your phone always works, and so does the Test button. What was held back isn't shown later. The light show is calmer in these hours too (no strobes, softer swells, lower intensity): switch that off with Calmer at night on the Light show page. The night limit is separate: it only keeps lights dim."));
}

/* Setup → Schedule → OK to wake: one lamp is amber from bedtime and turns green at the wake time (oktowake.py).
   "Try it" shows amber for 5 seconds and then green for 5. */
function okToWakePart() {
  const o = S.data.okToWake || { on: false, light: "", bed: "19:30", wake: "07:00", days: [0, 1, 2, 3, 4, 5, 6], dim: 8, minutes: 30, dimChoices: [2, 3, 5, 8, 10, 15, 20], minutesChoices: [15, 30, 60], phase: "", trial: false, text: "" };
  const fields = { on: o.on, light: o.light, bed: o.bed, wake: o.wake, days: [...o.days], dim: o.dim, minutes: o.minutes };
  const goWord = (S.data.settings || {}).colorblind_signals ? "blue" : "green";     // ("Color-blind friendly signals": the lamp turns blue to say you can get up)
  const GoWord = goWord[0].toUpperCase() + goWord.slice(1);
  const save = async () => {
    const r = await callRaw("set_ok_to_wake", fields.on, fields.light, fields.bed, fields.wake, fields.days, fields.dim, fields.minutes);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const go = async call => {
    const r = await callRaw(call);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't do that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
  const SETS = [["all", "Every day", [0, 1, 2, 3, 4, 5, 6]], ["weekdays", "Weekdays", [0, 1, 2, 3, 4]], ["weekends", "Weekends", [5, 6]]];
  const found = SETS.find(x => same(x[2], o.days));
  const own = S.okDaysOwn || !found;
  const dims = (o.dimChoices || []).includes(o.dim) ? o.dimChoices : [...(o.dimChoices || []), o.dim];
  const time = (key, label) => h("input", { type: "time", class: "text-input night-time", value: fields[key], "aria-label": label,
    onchange: e => { if (e.target.value) { fields[key] = e.target.value; save(); } } });
  const lights = (S.data.devices || []).filter(d => !d.hidden);
  return partRow("wake", "ok-wake-part", !!(o.on || o.trial), mark(h("h4", { text: "OK to wake" }), "ok-to-wake"),
    "A lamp shows a child when it's OK to get up.",
    o.on ? (o.light ? `On · ${o.bed}–${o.wake}` : "On · choose a light") : "Off",
    partSwitch(o.on, "Show a child when it's OK to get up", e => { fields.on = e.target.checked; save(); }),
    o.on || o.trial ? [
      h("div", { class: "night-row" },
        h("span", { text: "Light" }),
        h("select", { class: "night-max", "aria-label": "Light that shows it", onchange: e => { fields.light = e.target.value; save(); } },
          [h("option", { value: "", text: "Choose a light", selected: !fields.light }),
            ...lights.map(d => h("option", { value: d.id, text: d.name, selected: d.id === fields.light }))])),
      h("div", { class: "night-row" },
        h("span", { text: "Stay in bed from" }), time("bed", "Bedtime, when the light turns amber"),
        h("span", { text: "you can get up at" }), time("wake", `Wake time, when the light turns ${goWord}`)),
      h("div", { class: "night-row" },
        h("span", { text: "Days" }),
        h("select", { class: "night-max", "aria-label": "Days", onchange: e => {
          const v = e.target.value;
          S.okDaysOwn = v === "own";
          if (v !== "own") fields.days = SETS.find(x => x[0] === v)[2];
          if (v === "own") { S.settingsSig = ""; refresh(true); } else save();
        } }, [...SETS.map(x => [x[0], x[1]]), ["own", "Choose days"]].map(([v, t]) =>
          h("option", { value: v, text: t, selected: v === (own ? "own" : found[0]) }))),
        own ? h("div", { class: "sched-days", role: "group", "aria-label": "Mornings it works on" }, DAY_LETTERS.map((l, k) =>
          h("button", { type: "button", class: "day" + (fields.days.includes(k) ? " is-on" : ""), text: l, title: DAY_NAMES[k],
            "aria-pressed": String(fields.days.includes(k)), "aria-label": DAY_NAMES[k],
            onclick: () => {
              const has = fields.days.includes(k);
              if (has && fields.days.length === 1) return;          // at least one day
              fields.days = has ? fields.days.filter(x => x !== k) : [...fields.days, k].sort();
              save();
            } }))) : null),
      h("div", { class: "night-row" },
        h("span", { text: "Amber brightness" }),
        h("select", { class: "night-max", "aria-label": "Amber brightness", onchange: e => { fields.dim = +e.target.value; save(); } },
          dims.map(v => h("option", { value: String(v), text: `${v}%`, selected: v === o.dim }))),
        h("span", { text: `${GoWord} stays for` }),
        h("select", { class: "night-max", "aria-label": `How long the ${goWord} stays`, onchange: e => { fields.minutes = +e.target.value; save(); } },
          (o.minutesChoices || [15, 30, 60]).map(v => h("option", { value: String(v), text: `${v} minutes`, selected: v === o.minutes })))),
      o.text ? h("p", { class: "hint", role: "status", text: o.text }) : null,
      h("div", { class: "form-actions" },
        o.trial
          ? h("button", { class: "btn", type: "button", text: "Stop", onclick: () => go("stop_ok_to_wake") })
          : h("button", { class: "btn", type: "button", text: "Try it", title: `Amber for 5 seconds, then ${goWord} for 5`, onclick: () => go("try_ok_to_wake") }))] : null,
    moreInfo("oktowake",
      `From bedtime this light shows a dim amber: stay in bed. At the wake time it fades to a calm ${goWord} over a few seconds: you can get up. After the ${goWord} it goes back to how it was before bedtime, on or off. Nothing flashes. The days are the mornings it works on: for weekdays it is amber from Sunday evening to Thursday evening.`,
      "While it shows, presets, schedules, All off and the light show leave this light alone, and a wake-up sunrise skips it; changing the light itself takes it back for the night. The night limit still applies, and a light you leave alone works too. Quiet hours don't matter: nothing here flashes. If Glowstage starts in the middle of the night it shows amber again. It uses your PC's clock and only works while this PC is on and Glowstage runs."));
}

/* Setup → Schedule → Break reminders: a soft pulse to look away, stand up or drink water after a stretch of use (reminders.py).
   Each kind has its own switch and interval; "Try it" shows its pulse now. There is no switch for all of them. */
function breakRemindersPart() {
  const b = S.data.breakReminders || { on: false, kinds: [], lights: "", groups: [] };
  const fields = { lights: b.lights };
  for (const k of b.kinds) fields[k.key] = { on: k.on, every: k.every };
  const save = async () => {
    const r = await callRaw("set_break_reminders", fields.look, fields.stand, fields.water, fields.lights);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const tryIt = async key => {
    const r = await callRaw("try_break_reminder", key);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't show that", true);
  };
  const lights = (S.data.devices || []).filter(d => !d.hidden);
  const onCount = b.kinds.filter(k => k.on).length;
  const kindRows = b.kinds.map(k =>
    h("div", { class: "night-row break-kind" },
      h("span", { class: "break-title", text: k.title }),
      k.on ? [h("span", { text: "every" }),
        h("select", { class: "night-max", "aria-label": `How often: ${k.title.toLowerCase()}`, onchange: e => { fields[k.key].every = +e.target.value; save(); } },
          k.choices.map(v => h("option", { value: String(v), text: `${v} minutes`, selected: v === k.every }))),
        h("button", { class: "btn", type: "button", text: "Try it", title: `Show the pulse of "${k.title}" now`, onclick: () => tryIt(k.key) })] : null,
      h("input", { type: "checkbox", class: "switch", checked: !!k.on, "aria-label": k.title, title: k.title, onchange: e => { fields[k.key].on = e.target.checked; save(); } })));
  return partRow("breaks", "break-part", !!onCount, mark(h("h4", { text: "Break reminders" }), "break-reminders"),
    "A soft pulse to look away, stand up or drink water.",
    onCount ? `On · ${onCount} of ${b.kinds.length}` : "Off", null,
    kindRows,
    b.on ? h("div", { class: "night-row" },
        h("span", { text: "Pulse these lights" }),
        h("select", { class: "night-max", "aria-label": "Lights that show the break reminders", onchange: e => { fields.lights = e.target.value; save(); } },
          [["", "All lights"], ...(b.groups || []).map(g => ["group:" + g, "Group: " + g]), ...lights.map(d => ["light:" + d.id, d.name])]
            .map(([v, t]) => h("option", { value: v, text: t, selected: v === b.lights })))) : null,
    moreInfo("breaks",
      ...b.kinds.map(k => k.hint),
      "Only minutes of use count: time while the PC is locked or asleep, or while you haven't touched the keyboard or mouse for 5 minutes, doesn't, and a break of 5 minutes or more starts every reminder from zero. A reminder that falls in quiet hours, a call, the light show, the focus timer or a full-screen game or video waits and shows once afterwards. Two at the same time come one after the other. Soften flashes makes the pulse slower and softer. Lights that are off, that you leave alone or that OK to wake holds are passed by. Nothing is saved but these settings."));
}

/* Setup → Phone remote: the lights from your phone, on the same Wi-Fi (remote.py). */
function phoneSection() {
  const r = S.data.remote || {};
  const set = async on => {
    const res = await callRaw("remote_set", on);
    if (!res || res.ok === false) toast((res && res.error) || "Couldn't switch the phone remote", true);
    S.settingsSig = "";
    refresh(true);
  };
  const qr = h("div", { class: "phone-qr", role: "img", "aria-label": "QR code with the phone remote's link" });
  if (r.on && r.url) {
    if (S.qrFor === r.url) qr.innerHTML = S.qrSvg;     // (made here by Glowstage itself)
    else call("remote_qr").then(svg => { if (svg) { S.qrFor = r.url; S.qrSvg = svg; qr.innerHTML = svg; } });
  }
  const copy = async () => {
    try { await navigator.clipboard.writeText(r.url); toast("Link copied"); }
    catch { toast("Couldn't copy it: select the link and copy it yourself", true); }
  };
  return h("section", { class: "set-section", id: "set-phone" },
    h("h3", { text: "Phone remote" }),
    h("p", { class: "hint", text: "Control your lights from your phone on the same Wi-Fi." }),
    h("label", { class: "toggle-row", "data-find": "phone" }, h("span", { text: "Control Glowstage from my phone" }),
      h("input", { type: "checkbox", class: "switch", checked: !!r.on, onchange: e => set(e.target.checked) })),
    !r.on ? h("p", { class: "hint phone-how", text: "Switch it on, then scan the code with your phone." }) : !r.url ? h("p", { class: "hint", text: r.error || "Starting…" })
      : h("div", { class: "phone-box" }, qr,
        h("div", { class: "phone-text" },
          h("p", { text: "Scan the code with your phone's camera and open the link." }),
          h("code", { class: "phone-url", text: r.url }),
          h("div", { class: "form-actions" },
            h("button", { class: "btn", type: "button", text: "Copy link", onclick: copy }),
            h("button", { class: "btn btn-quiet", type: "button", text: "New link", title: "The old link stops working",
              onclick: async () => { if (await callDone("remote_new_link")) toast("New link: a phone with the old one has to scan again"); S.settingsSig = ""; refresh(true); } })))),
    r.on ? [linksPart(r), phoneInfo()] : otherAppsFold());
}

/** "How it works" of the phone remote. */
function phoneInfo() {
  return moreInfo("phone",
    "From the phone you can switch your lights, set the brightness, pick a preset, start the light show or the sleep timer, or light the room in the colors of a photo you take. Only a phone with this code's link can: it carries a secret key. Add the page to your phone's home screen to keep it at hand.",
    "The first time, Windows may ask whether Glowstage may use the network: allow it for private networks.");
}

/** While the remote is off there is nothing to use yet: one closed line. Ctrl+K lands on its summary and opens it. */
function otherAppsFold() {
  const fold = foldable("phone-links", "Use from other apps",
    h("p", { class: "hint", text: "Switch the phone remote on to use these links." }), phoneInfo());
  const line = fold.querySelector("summary");
  mark(line, "phone-links");
  line.setAttribute("tabindex", "0");
  return fold;
}

/* Setup → Home Assistant (MQTT): your lights as lights in Home Assistant, through its MQTT broker (mqtt.py). The password goes to Glowstage and never comes back: only "Saved" shows. */
function mqttSection() {
  const q = S.data.mqtt || {};
  const st = { on: !!q.on };                      // (the switch as it is now: a field edited after ticking it must not send the old value)
  const apply = async (on) => {
    st.on = on;
    const r = await callRaw("mqtt_set", on, host.value, port.value, user.value, tls.checked, base.value);
    if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
    S.settingsSig = "";
    refresh(true);
  };
  const host = h("input", { class: "text-input", type: "text", autocomplete: "off", value: q.host || "", placeholder: "192.168.1.20",
    style: "width:200px", "aria-label": "MQTT broker address", onchange: () => apply(st.on) });
  const port = h("input", { class: "text-input mono", type: "number", min: 1, max: 65535, value: q.port || 1883,
    style: "width:90px", "aria-label": "MQTT broker port", onchange: () => apply(st.on) });
  const tls = h("input", { type: "checkbox", class: "switch", checked: !!q.tls, "aria-label": "Use TLS",
    onchange: () => { if (tls.checked && +port.value === 1883) port.value = 8883; else if (!tls.checked && +port.value === 8883) port.value = 1883; apply(st.on); } });
  const user = h("input", { class: "text-input", type: "text", autocomplete: "off", value: q.user || "", placeholder: "Username (if the broker has one)",
    style: "width:240px", "aria-label": "MQTT username", onchange: () => apply(st.on) });
  const base = h("input", { class: "text-input mono", type: "text", autocomplete: "off", value: q.base || "", placeholder: q.defaultBase || "glowstage/my-pc",
    style: "width:240px", "aria-label": "MQTT base topic", onchange: () => apply(st.on) });
  const secret = h("input", { class: "text-input", type: "password", autocomplete: "off", placeholder: "Broker password",
    style: "width:200px", "aria-label": "MQTT password" });
  const keep = async () => {
    const r = await callRaw("mqtt_set_password", secret.value);
    secret.value = "";
    if (!r || r.ok === false) { toast((r && r.error) || "Couldn't save that", true); return; }
    S.mqttChange = false;
    S.settingsSig = "";
    refresh(true);
  };
  secret.addEventListener("keydown", e => { if (e.key === "Enter") keep(); });
  const forget = async () => {
    await call("mqtt_clear_password");
    S.mqttChange = false;
    S.settingsSig = "";
    refresh(true);
  };
  const testLine = h("span", { class: "muted", role: "status" });
  const test = async () => {
    testLine.textContent = "Trying…";
    const r = await callRaw("mqtt_test");
    const res = r && r.ok !== false ? r.result : null;
    testLine.textContent = res ? res.text : (r && r.error) || "Couldn't try that";
  };
  const changing = !q.hasPassword || S.mqttChange;
  // (the broker's fields: in view while it is on, folded while it is off, because switching it on needs an address)
  const broker = [
    h("div", { class: "toggle-row", style: "cursor:default", "data-find": "mqtt-broker" }, h("span", { text: "Broker address" }), host),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Port" }), port),
    h("label", { class: "toggle-row" }, h("span", { text: "Use TLS" }), tls),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Username" }), user),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Password" }),
      changing
        ? h("div", { class: "form-actions", style: "margin:0" }, secret,
            h("button", { class: "btn", type: "button", text: "Save", onclick: keep }),
            q.hasPassword ? h("button", { class: "btn btn-quiet", type: "button", text: "Cancel", onclick: () => { S.mqttChange = false; S.settingsSig = ""; refresh(true); } }) : null)
        : h("div", { class: "form-actions", style: "margin:0" }, h("span", { class: "muted", text: "Saved" }),
            h("button", { class: "btn", type: "button", text: "Change", onclick: () => { S.mqttChange = true; S.settingsSig = ""; refresh(true); } }),
            h("button", { class: "btn btn-quiet", type: "button", text: "Remove", onclick: forget }))),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Base topic" }), base),
    h("div", { class: "form-actions" }, h("button", { class: "btn", type: "button", text: "Test", onclick: test }), testLine)];
  return h("section", { class: "set-section", id: "set-mqtt" },
    h("h3", { text: "Home Assistant (MQTT)" }),
    h("p", { class: "hint", text: "Show your lights in Home Assistant through its MQTT broker." }),
    h("label", { class: "toggle-row", "data-find": "mqtt" }, h("span", { text: "Show my lights in Home Assistant" }),
      h("input", { type: "checkbox", class: "switch", checked: !!q.on, "aria-label": "Show my lights in Home Assistant", onchange: e => apply(e.target.checked) })),
    q.on ? h("div", { class: "status-line" }, h("span", { class: "dev-dot" + (q.status === "connected" ? " is-on" : "") }), h("span", { class: "muted", text: q.text || "" })) : null,
    q.on ? [h("div", {}, ...broker), mqttInfo()]
      // (off: the two closed lines beside each other)
      : h("div", { class: "fold-pair" }, foldable("mqtt-broker-fields", "Broker settings", ...broker), mqttInfo()));
}

/** "How it works" of Home Assistant. */
function mqttInfo() {
  return moreInfo("mqtt",
      "Each light, and one for all lights, shows up in Home Assistant under a device called Glowstage on this PC, with on and off, brightness, color and your looks as effects, so the RGB in your PC works in its automations, dashboards and voice assistants. It needs an MQTT broker, such as the Mosquitto add-on.",
      "A command for one light there works like its row on the phone: it reaches the light even when you leave it alone. Commands for all lights skip the lights you leave alone. The same device also has your presets to pick from, a switch for the light show, the buttons All on and All off (which skip those lights too) and an I'm busy switch.",
      "Home Assistant can see what Glowstage knows too: when the internet is down, rain is on the way, the PC runs on its battery and how full it is, the microphone is muted and the lights are dimmed for being idle. Each of these shows up only while its own setting is on. The password stays protected by Windows.");
}

/* "Use from other apps": plain links (remote.py's /do/...) for Stream Deck, AutoHotkey, Home Assistant. */
let linkPick = "on";                                   // (kept while the page redraws)
function linksPart(r) {
  const part = h("div", { class: "phone-links", "data-find": "phone-links" }, h("h4", { text: "Use from other apps" }));
  if (!r.on || !r.api) {
    part.append(h("p", { class: "hint", text: "Switch the phone remote on to use these links." }));
    return part;
  }
  const actionItems = [["on", "All on"], ["off", "All off"], ["toggle", "Switch all on or off"],
    ...presetGroups(p => "preset/" + encodeURIComponent(p.name), p => `Preset: ${p.name}`),
    ...[100, 75, 50, 25, 10].map(v => ["brightness/" + v, `Brightness ${v} %`]),
    ["brighter", "Brighter by 10 %"], ["dimmer", "Dimmer by 10 %"], ["next-preset", "Next preset"],
    ...[["ffb46b", "Warm white"], ["f2f5ff", "Cool white"], ["ff1a1a", "Red"], ["00e05a", "Green"], ["1f4bff", "Blue"]]
      .map(([hex, name]) => ["color/" + hex, `Color: ${name} (swap the code for any color)`]),
    ...[["rainbow", "Rainbow wave"], ["fire", "Fire"], ["candle", "Candle"], ["aurora", "Aurora"], ["ocean", "Ocean"],
      ["screen", "Screen sync"]].map(([id, name]) => ["effect/" + id, `Look: ${name}`]),
    ...(S.data.groups || []).flatMap(g => [[`group/${encodeURIComponent(g.name)}/on`, `Group ${g.name}: on`],
      [`group/${encodeURIComponent(g.name)}/off`, `Group ${g.name}: off`],
      [`group/${encodeURIComponent(g.name)}/toggle`, `Group ${g.name}: switch on or off`],
      [`group/${encodeURIComponent(g.name)}/brightness/50`, `Group ${g.name}: brightness 50 % (0 to 100)`]]),
    ["flash/00e05a", "Flash: a soft green pulse, then back (swap the code for any color)"],
    ["flash/ff1a1a/3", "Flash red 3 times: a doorbell (1 to 5 times)"],
    ["show/on", "Start the light show"], ["show/off", "Stop the light show"], ["show/toggle", "Light show on or off"],
    ["sleep/30", "Sleep timer 30 min (1 to 240)"], ["sleep/cancel", "Cancel the sleep timer"],
    ["focus/start", "Start the focus timer"], ["focus/stop", "Stop the focus timer"],
    ["countdown/10", "Countdown of 10 minutes (1 to 180)"], ["countdown/10/Tea", "Countdown of 10 minutes with a label"],
    ["busy", "I'm busy (red until you say you're free)"], ["busy/30", "Busy for 30 minutes (1 to 480)"], ["free", "I'm free"],
    ["pause/60", "Pause automatic looks for an hour"], ["pause/tomorrow", "Pause automatic looks until tomorrow"],
    ["resume", "Resume automatic looks"], ["undo", "Undo"]];
  const actions = flatChoices(actionItems);
  if (!actions.some(([v]) => v === linkPick)) linkPick = "on";
  const linkFor = v => `${r.api}/${v}?k=${r.key}`;
  const field = h("input", { class: "phone-link", type: "text", readonly: true, id: "phone-link", value: linkFor(linkPick) });
  const pick = h("select", { id: "phone-action", onchange: e => { linkPick = e.target.value; field.value = linkFor(linkPick); } },
    optionNodes(actionItems, linkPick));
  const copy = async () => {
    try { await navigator.clipboard.writeText(field.value); toast("Link copied"); }
    catch { field.select(); toast("Couldn't copy it: it's selected, press Ctrl+C", true); }
  };
  part.append(
    h("p", { class: "hint", text: "Stream Deck, AutoHotkey and other apps can switch your lights with a link." }),
    h("label", { class: "toggle-row", for: "phone-action" }, h("span", { text: "What the link does" }), pick),
    h("label", { class: "sr-only", for: "phone-link", text: "Link for this action" }),
    field,
    h("div", { class: "form-actions" }, h("button", { class: "btn", type: "button", text: "Copy link", onclick: copy })),
    h("p", { class: "hint", text: "Anyone with a link can switch your lights on this network. New link shuts out every old link." }));
  return part;
}

/* Backups: a copy for each day, to go back to; a file of it all, to take to another PC. */
const savedWhen = iso => iso ? new Date(iso).toLocaleString("en-GB",
  { weekday: "short", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" }) : "an unknown day";
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const holds = b => `${plural(b.presets, "preset")} · ${plural(b.lights, "light")}`;
const counted = b => `${plural(b.presets, "preset")}, ${plural(b.lights, "light")}`;

function backupSection() {
  return h("section", { class: "set-section", id: "set-backups" },
    h("h3", { text: "Backups" }),
    h("p", { class: "hint", text: "A copy of your presets, lights and settings is kept for each of the last 14 days you used Glowstage." }),
    h("div", { class: "form-actions" },
      h("button", { class: "btn", type: "button", text: "Go back to a copy…", onclick: openBackups }),
      h("button", { class: "btn", type: "button", text: "Save to a file…", onclick: async () => {
        const name = await call("export_settings");
        if (name) toast(`Saved as ${name}`);
      } }),
      h("button", { class: "btn", type: "button", text: "Load from a file…", onclick: async () => {
        const b = await call("pick_settings_file");
        if (b) confirmLoad(`Load ${b.file}?`, `It holds ${counted(b)} and settings, saved ${savedWhen(b.saved)}.`,
          "Load and restart", () => callRaw("load_settings_file"));
      } })));
}

async function openBackups() {
  const list = await call("list_backups");
  if (list === undefined) return;
  const good = list.filter(b => b.ok);
  openModal({
    title: "Go back to a copy",
    cancel: false,
    body: good.length
      ? h("div", {},
          h("p", { class: "hint", text: "Pick a copy to go back to. What you have now is kept too." }),
          h("div", { class: "app-pick-list" }, ...good.map(b => h("button", {
            class: "app-pick backup-pick", type: "button",
            onclick: () => confirmLoad(`Go back to ${savedWhen(b.saved)}?`,
              `Your ${counted(b)} and your settings, as they were then.`, "Go back and restart",
              () => callRaw("restore_backup", b.file)) },
            h("span", { text: savedWhen(b.saved) + (b.before ? " (what you had before a load)" : "") }),
            h("span", { class: "muted", text: holds(b) })))))
      : h("p", { class: "hint", text: "No copies yet. The first is made tomorrow." }),
    ok: "Close",
    onOk: () => true,
  });
}

function confirmLoad(title, text, ok, run) {
  openModal({
    title,
    body: h("p", { class: "hint", style: "font-size:14px",
      text: `${text} Glowstage restarts. What you have now is kept as a copy.` }),
    ok,
    onOk: async () => {
      const r = await run();
      if (!r.ok) return r.error;
      toast("Restarting Glowstage with it…");
      return true;
    },
  });
}

/* Setup → Keyboard is one list, like Automatic (autoLine): a line for each thing with what it does in a few words, and what
   can be chosen for it under the line. keyRow is a line with a switch: its `body` shows while it is on, and with `opens`
   switching it on opens the line. */
function keyRow(find, name, does, key, body = [], opens = true) {
  const on = !!S.data.settings[key];
  const sw = h("input", { type: "checkbox", class: "switch", checked: on, "aria-label": name,
    onchange: e => { if (opens) autoOpens(find, e.target.checked); saveKeySetting(key, e.target.checked); } });
  return autoLine(find, name, sw, { does, body: on ? body : [] });
}

/** What a setting of the keyboard can be chosen from: a row with its name and a list. */
const keyPick = (label, key, options, current, aria = label) => h("label", { class: "toggle-row" }, h("span", { text: label }),
  h("select", { class: "auto-look", "aria-label": aria, onchange: e => saveKeySetting(key, e.target.value) },
    options.map(([v, t]) => h("option", { value: v, text: t, selected: v === current }))));

/** Saves a setting of a key row and draws Setup again (a refused one: the control goes back). */
async function saveKeySetting(key, value) {
  const r = await callRaw("set_setting", key, value);
  if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
  S.settingsSig = "";
  refresh(true);
}

/* "Show Caps Lock and Num Lock on my keyboard": off until you switch it on. Which locks, and in what
   color, show once it's on (lockkeys.py). */
const LOCK_CHOICES = [["caps", "Caps Lock"], ["num", "Num Lock"], ["scroll", "Scroll Lock"]];
const LOCK_COLORS = [["", "White"], ["#ffb400", "Amber"], ["#00ff64", "Green"], ["#2d9cff", "Blue"], ["#ff3030", "Red"]];

function lockKeysRows() {
  const s = S.data.settings, lk = S.data.lockKeys || {}, boards = lk.keyboards || [];
  const which = lk.which || LOCK_CHOICES.map(c => c[0]);
  return keyRow("lock-keys", "Caps Lock and Num Lock", "their keys light up while on", "lock_keys", [
    ...LOCK_CHOICES.map(([id, label]) => h("label", { class: "toggle-row" }, h("span", { text: label }),
      h("input", { type: "checkbox", checked: which.includes(id),
        onchange: e => saveKeySetting("lock_keys_which", LOCK_CHOICES.map(c => c[0]).filter(c => c === id ? e.target.checked : which.includes(c))) }))),
    keyPick("Color of the key", "lock_keys_color", LOCK_COLORS, s.lock_keys_color || ""),
    h("p", { class: "hint", text: (boards.length ? `Works on ${boards.map(b => `${b.name} (${b.locks.join(", ")})`).join("; ")}. ` : "")
      + "A keyboard that runs its own lighting isn't drawn on." })]);
}

/* "Show it when my microphone is muted": a key on the keyboard and/or one light turns red while the
   Windows mute is on. The mute itself is the hotkey "Mute the microphone" under Change keys (micmute.py). Two choices,
   so its line has a button that opens it; the line says what is chosen. */
const MIC_COLORS = [["", "Red"], ["#ffb400", "Amber"], ["#00ff64", "Green"], ["#2d9cff", "Blue"], ["#ffffff", "White"]];

function micMuteRows() {
  const s = S.data.settings, mm = S.data.micMute || {}, boards = mm.keyboards || [];
  const keyId = s.mic_mute_key || "", lightId = s.mic_mute_light || "", keyed = paintableBoards().length > 0 || !!keyId;
  const lights = S.data.devices.filter(d => !d.hidden).map(d => [d.id, d.name]);
  const stop = s.colorblind_signals ? "orange" : "red";     // ("Color-blind friendly signals": a mute shows orange)
  const color = s.mic_mute_color ? ((MIC_COLORS.find(c => c[0] === s.mic_mute_color) || [])[1] || "its color").toLowerCase() : stop;
  const chosen = [keyId && (((mm.keys || []).find(k => k.id === keyId) || {}).label || "A key"),
    lightId && ((S.data.devices.find(d => d.id === lightId) || {}).name || "A light that isn't here")].filter(Boolean);
  const does = chosen.length ? `${chosen.join(" and ")} ${chosen.length > 1 ? "turn" : "turns"} ${color}`
    : `${keyed ? "a key or a light" : "a light"} turns ${color}`;
  const choose = h("button", { class: "btn", type: "button", text: chosen.length ? "Change" : "Choose",
    "aria-label": `${chosen.length ? "Change" : "Choose"} what shows the muted microphone`,
    onclick: e => {
      autoOpens("mic-mute", true);
      const fold = e.currentTarget.closest(".auto-line").querySelector("details");
      fold.open = true;
      fold.querySelector("select").focus();
    } });
  return autoLine("mic-mute", "Microphone muted", choose, { does, body: [
    keyed ? keyPick("Key", "mic_mute_key", [["", "No key"], ...(mm.keys || []).map(k => [k.id, k.label])], keyId,
      "Key that shows the muted microphone") : null,
    keyPick("Light", "mic_mute_light", [["", "No light"], ...lights], lightId, "Light that shows the muted microphone"),
    h("label", { class: "toggle-row" }, h("span", { text: "Only during a call (while a program uses the microphone)" }),
      h("input", { type: "checkbox", class: "switch", checked: !!s.mic_mute_call, onchange: e => saveKeySetting("mic_mute_call", e.target.checked) })),
    keyPick("Color", "mic_mute_color", [["", s.colorblind_signals ? "Orange" : "Red"], ...MIC_COLORS.slice(1)], s.mic_mute_color || ""),
    h("p", { class: "hint", text: (keyed && boards.length ? `The key works on ${boards.map(b => `${b.name} (${b.keys.join(", ")})`).join("; ")}. ` : "")
      + "The light goes back to its own look when you unmute. Choose the key that mutes it under Change keys." })] });
}

/* "Show signals on keys of my keyboard": busy, internet down, rain on the way and a low battery, one key each, in the
   colors those signals have on a light (signalkeys.py). A key is one of a short list that nothing else lights, or none. */
function signalKeysRows() {
  const s = S.data.settings, sk = S.data.signalKeys || {}, boards = sk.keyboards || [];
  const keys = [["", "No key"], ...(sk.keys || []).map(k => [k.id, k.label])];
  return keyRow("signal-keys", "Signals on keys", "busy, internet down, rain, low battery", "signal_keys", [
    ...(sk.signals || []).map(sig => {
      const now = s[sig.setting] === undefined ? sig.key : s[sig.setting];
      return keyPick(`${sig.label}:`, sig.setting, keys, now || "", `Key for ${sig.label.toLowerCase()}`);
    }),
    h("p", { class: "hint", text: "Switch each signal on under Automatic. " + (boards.length ? `Works on ${boards.map(b => b.name).join(", ")}. ` : "")
      + `Each key is steady, in the same ${s.colorblind_signals ? "orange and blue" : "red and green"} as a light, on top of any look. `
      + "The internet, rain and battery signals need no light for this; busy needs a light or a key." })]);
}

/* "Show the volume on my keyboard": the number keys 1 to 0 fill up like a bar for a moment when the
   PC's volume changes, and turn red while the sound is muted (volume.py). Glowstage only reads it. */
const VOLUME_COLORS = [["", "White"], ["#ffb400", "Amber"], ["#00ff64", "Green"], ["#2d9cff", "Blue"], ["#b45aff", "Purple"]];

function volumeRows() {
  const s = S.data.settings, vk = S.data.volumeKeys || {}, boards = vk.keyboards || [];
  return keyRow("volume-keys", "Volume on the number keys", `they fill up, ${s.colorblind_signals ? "orange" : "red"} when muted`, "volume_keys", [
    keyPick("Color of the keys", "volume_color", VOLUME_COLORS, s.volume_color || ""),
    h("p", { class: "hint", text: "Keys 1 to 0 show the volume for a moment when it changes. "
      + (boards.length ? `Works on ${boards.map(b => b.name).join(", ")}. ` : "") + "Glowstage only reads the volume." })]);
}

/* "Show my timers on F1 to F12": the F-keys empty as the focus or sleep timer runs (timerkeys.py). */
function timerKeysRows() {
  const brk = (S.data.settings || {}).colorblind_signals ? "blue" : "green";
  const boards = (S.data.timerKeys || {}).keyboards || [];
  return keyRow("timer-keys", "Timers on F1 to F12", "they empty as a timer runs", "timer_keys", [
    h("p", { class: "hint", text: `White for focus, ${brk} for a break, amber for sleep.`
      + (boards.length ? ` Works on ${boards.map(b => b.name).join(", ")}.` : "") })], false);     // (nothing to choose: it doesn't open by itself)
}

/* "Light up my game keys while I play": W, A, S and D glow while a game is on; a color and more keys to add (gamekeys.py). */
const GAME_KEY_MORE = [["space", "Space"], ["shift", "Shift"], ["ctrl", "Ctrl"], ["qerf", "Q, E, R and F"], ["numbers", "1 to 5"], ["arrows", "the arrow keys"]];
const GAME_KEY_COLORS = [["", "Warm white"], ["#ffb400", "Amber"], ["#00ff64", "Green"], ["#2d9cff", "Blue"], ["#ff3030", "Red"], ["#b45aff", "Purple"]];

function gameKeysRows() {
  const s = S.data.settings, gk = S.data.gameKeys || {}, boards = gk.keyboards || [];
  const more = Array.isArray(s.game_keys_more) ? s.game_keys_more : [];
  return keyRow("game-keys", "W, A, S and D in a game", "they glow while you play", "game_keys", [
    h("p", { class: "hint", text: "They glow while a game is full screen or one from the Games tab is on." }),
    ...GAME_KEY_MORE.map(([id, label]) => h("label", { class: "toggle-row" }, h("span", { text: `Also ${label}` }),
      h("input", { type: "checkbox", checked: more.includes(id),
        onchange: e => saveKeySetting("game_keys_more", GAME_KEY_MORE.map(c => c[0]).filter(c => c === id ? e.target.checked : more.includes(c))) }))),
    keyPick("Color of the keys", "game_keys_color", GAME_KEY_COLORS, s.game_keys_color || ""),
    h("p", { class: "hint", text: (boards.length ? `Works on ${boards.map(b => b.name).join(", ")}. ` : "")
      + "Caps Lock, the volume, a timer, a muted microphone and your hotkey keys go before them on a key they share." })]);
}

/* "Show my Glowstage keys on the keyboard while I hold Ctrl+Alt+Shift": the keys with a hotkey light up (hotkeyglow.py).
   It belongs to the hotkeys, so it is a row inside their line; it needs them and says so while they are off. */
function hotkeyGlowRows() {
  const s = S.data.settings, mods = (S.data.hotkeyGlow || {}).mods || "Ctrl+Alt+Shift";
  return h("label", { class: "toggle-row", "data-find": "hotkey-glow" },
    h("span", {}, h("span", { text: "Hotkeys glow" }), h("small", { class: "row-sub",
      text: `Hold ${mods} and the keys with a hotkey light up. ` + (s.hotkeys ? "Nothing is logged." : "Needs hotkeys to be on.") })),
    h("input", { type: "checkbox", class: "switch", checked: !!s.hotkey_keys_glow,
      onchange: e => saveKeySetting("hotkey_keys_glow", e.target.checked) }));
}

/* "New versions": one choice for two settings (check_updates: online.py asks once a day; auto_update: updater.py
   downloads what is known and installs it at a quiet moment). */
function autoUpdateRows(s) {
  const can = !!(S.data.updating || {}).canInstall;
  const service = S.data.service || {};     // Glowstage Service: only the app the setup installed has a line about it
  const stuck = !!service.running && service.reachable === false;      // (it runs, but the last call to it got no answer)
  const restartable = !!service.setup && service.installed !== false && (!service.running || stuck);
  const installs = can && !!s.auto_update, asks = s.check_updates !== false;
  const chosen = !asks ? "check" : installs ? "install" : "tell";     // (installing with the daily check off: it only hears of one when you check)
  const says = {
    install: "Asks GitHub daily; sends nothing about you. Installs when you quit"
      + (s.restore_on_launch !== false ? ", or after 20 idle minutes." : "."),
    tell: "Asks GitHub daily; sends nothing about you. " + (can ? "Goes in when you click Update now." : "You download it yourself."),
    check: installs ? "Asks only when you check; sends nothing about you. A version it finds installs by itself."
      : "Asks GitHub only when you check; sends nothing about you.",
  };
  const save = { install: { check_updates: true, auto_update: true }, tell: { check_updates: true, auto_update: false },
    check: { check_updates: false, auto_update: false } };
  return [
    h("label", { class: "toggle-row", "data-find": "auto-update" },
      h("span", {}, h("span", { text: "New versions" }), h("small", { class: "row-sub", text: says[chosen] })),
      h("select", { "aria-label": "New versions", onchange: e => saveTogether(save[e.target.value]) },
        [["install", "Install by themselves"], ["tell", "Tell me"], ["check", "Only when I check"]]
          .filter(([v]) => can || v !== "install")
          .map(([v, t]) => h("option", { value: v, text: t, selected: v === chosen })))),
    !can ? h("p", { class: "hint", text: "This copy of Glowstage can't update itself (it isn't the installed app, or its folder can't be written to)." })
      : null,
    // (one row: what the service does or what is missing, and a button when a restart can help; Windows asks once)
    service.setup ? h("div", { class: "toggle-row", style: "cursor:default",
      "data-service": !service.running ? "stopped" : stuck ? "unreachable" : "running" },
      h("span", {}, h("span", { text: !service.running ? "Glowstage Service isn't running"
          : stuck ? "Glowstage Service is running but doesn't answer" : "Glowstage Service is running" }),
        h("small", { class: "row-sub", text: !service.running
          ? "Updates can't install by themselves and OpenRGB can't start as administrator without asking." + (service.installed === false ? " Run the setup again." : "")
          : stuck ? "Updates and OpenRGB as administrator may not work until it is restarted."
          : "It starts OpenRGB as administrator, installs updates and restarts Glowstage if it stops." })),
      restartable ? h("button", { class: "btn", type: "button", text: "Restart Glowstage Service", onclick: async e => {
        const btn = e.currentTarget;
        btn.disabled = true;
        toast("Windows asks for permission to restart it…");
        const r = await callRaw("restart_service");
        btn.disabled = false;
        const res = r && r.ok !== false && r.result;
        if (res) toast(res.text, res.state === "failed");       // (a No at the prompt is said quietly: res.state "cancelled")
        else toast((r && r.error) || "Couldn't restart Glowstage Service", true);
        S.settingsSig = "";
        refresh(true);
      } }) : null) : null,
  ];
}

/** The Command line window (Setup → App, and Ctrl+K): every option with what it does and a button that copies the whole line. */
function commandLineRows(info) {
  if (!info || !(info.rows || []).length) return [];
  const copy = async text => toast((await copyText(text)) ? "Copied" : "Couldn't reach the clipboard", false);
  return [
    h("p", { class: "hint", text: "Run these from a Stream Deck button, AutoHotkey, Task Scheduler or a shortcut; no window opens. Options can be combined, like --group room --brightness 40." }),
    h("div", { class: "cmd-list" }, info.rows.map(r => h("div", { class: "cmd-row" },
      h("code", { text: r.args }),
      h("span", { text: r.text }),
      h("button", { class: "btn btn-quiet", type: "button", text: "Copy", "aria-label": `Copy the command for ${r.text}`,
        onclick: () => copy(`${info.prefix} ${r.args}`) })))),
  ];
}

function openCommandLine() {
  const rows = commandLineRows((S.data.about || {}).commandLine);
  if (!rows.length) return toast("That setting isn't shown on this PC");
  openModal({ title: "Command line", body: h("div", {}, ...rows), ok: "Close", cancel: false, onOk: () => true, wide: true, top: true });
}

/** Setup → App → "Lights when Windows starts and shuts down": a short line each for what the last boot and the last
 *  shutdown did, from what Glowstage Service kept (service.lights: {boot, shutdown}, each {at, planned, done, missing}). */
function lightsLastLines(last) {
  const names = list => {
    const short = list.slice(0, 3).map(n => (n.length > 28 ? n.slice(0, 27) + "…" : n));
    return short.join(", ") + (list.length > 3 ? ` and ${list.length - 3} more` : "");
  };
  const lights = n => (n === 1 ? "1 light" : `${n} lights`);
  const lines = [];
  const b = last && last.boot, d = last && last.shutdown;
  if (b && b.planned > 0) {
    const day = new Date(b.at * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    lines.push(`Before you signed in on ${day}: ${b.done} of ${b.planned} ${b.planned === 1 ? "light" : "lights"} set`
      + ((b.missing || []).length ? `; not found: ${names(b.missing)}` : ""));
  }
  if (d && d.planned > 0) {
    lines.push("At the last shutdown: " + (d.done === d.planned ? `${lights(d.done)} off` : `${d.done} of ${d.planned} ${d.planned === 1 ? "light" : "lights"} off`)
      + ((d.missing || []).length ? `; not found: ${names(d.missing)}` : ""));
  }
  return lines;
}

/* Setup → App keeps in view what most people come for. The rows few change sit in folds whose line names them, with "(on)"
   behind what is on; one that was changed from how Glowstage starts out stays in view. As on Automatic, that is worked out when
   the tab is opened (S.appFirst), so switching a row never moves it away from under the pointer. */
const APP_NORMAL = { colorblind_signals: false, start_minimized: false, restore_on_launch: true,
  lights_on_at_startup: true, pc_lights_off_at_shutdown: true, room_lights_off_at_shutdown: true };
const HOTKEY_LIST_OPEN = 6;      // (more keys than this go behind one line)

/* Jumps by a key whose setting shares its row with another one now (app.js, findSetting): where they land. */
const SETUP_SAME_ROW = { "check_updates": "auto-update", "room_lights_off_at_shutdown": "pc_lights_off_at_shutdown" };

/** One list that stands for two switches: saves the ones that differ. When one is refused, those saved before it are put
 *  back, and the page is drawn from what is really set, so the list shows that. */
async function saveTogether(values) {
  const before = S.data.settings;
  const changes = Object.entries(values).map(([key, on]) => [key, on, !!before[key]]).filter(([, on, was]) => on !== was);
  const saved = [];
  for (const [key, on, was] of changes) {
    const r = await callRaw("set_setting", key, on);
    if (!r || r.ok === false) {
      for (const [k, w] of saved.reverse()) await callRaw("set_setting", k, w);
      toast((r && r.error) || "Couldn't save that", true);
      break;
    }
    saved.push([key, was]);
  }
  S.settingsSig = "";
  await refresh(true);
}

/** Setup → App: which of the lights go off when Windows shuts down (two settings, one list). */
function shutdownRow() {
  const s = S.data.settings;
  const pc = s.pc_lights_off_at_shutdown !== false, room = s.room_lights_off_at_shutdown !== false;
  const chosen = pc ? (room ? "all" : "pc") : room ? "room" : "none";
  const choices = [["all", "All lights", true, true], ["pc", "The PC's lights", true, false], ["room", "The room lights", false, true],
    ["none", "Nothing", false, false]];
  return h("label", { class: "toggle-row", "data-find": "pc_lights_off_at_shutdown" },
    h("span", { text: "When Windows shuts down, switch off" }),
    h("select", { "aria-label": "When Windows shuts down, switch off", onchange: e => {
        const [, , pcOff, roomOff] = choices.find(c => c[0] === e.target.value);
        return saveTogether({ pc_lights_off_at_shutdown: pcOff, room_lights_off_at_shutdown: roomOff });
      } },
      choices.map(([v, t]) => h("option", { value: v, text: t, selected: v === chosen }))));
}

/** A setting's row: its title with the switch on the right, and a short line under the title inside the row. */
const settingRow = (key, label, sub) => h("label", { class: "toggle-row", "data-find": key },
  sub ? h("span", {}, h("span", { text: label }), h("small", { class: "row-sub", text: sub })) : h("span", { text: label }),
  h("input", { type: "checkbox", class: "switch", checked: !!S.data.settings[key],
    onchange: async e => { await call("set_setting", key, e.target.checked); S.settingsSig = ""; refresh(true); } }));   // (a refused one: the switch goes back)

const appChanged = s => Object.keys(APP_NORMAL).filter(k => s[k] !== undefined && !!s[k] !== APP_NORMAL[k]);

/** items: [key, what the fold calls it, its row]. The changed ones (`shown`) in view, the others (and `extra`, which the
    line names with `also`) in one fold. Setup → Lights uses it too. */
function appTucked(fold, items, extra = [], { shown = S.appFirst.shown, also = [] } = {}) {
  const view = items.filter(([key]) => shown.includes(key));
  const rest = items.filter(item => !view.includes(item));
  const words = [...new Set(rest.map(([, word]) => word))]
    .map(word => word + (rest.some(([key, w]) => w === word && S.data.settings[key] === true) ? " (on)" : "")).concat(also);
  const inside = [...rest.map(([, , el]) => el), ...extra].filter(Boolean);
  return [...view.map(([, , el]) => el),
    inside.length ? h("div", { class: "auto-more" }, foldable(fold, words.length ? "More: " + words.join(", ")
      : "More about Windows starting and shutting down", ...inside)) : null];
}

/** The keys that work from any program, as a list: the key, then what it does. */
function hotkeyList() {
  const keys = anywhereKeys();
  if (!keys.length) return h("p", { class: "hint", text: "No keys are set: choose some under Change keys." });
  const list = h("ul", { class: "keys-list app-keys", "aria-label": "Your hotkeys" },
    keys.map(([k, text]) => h("li", { class: "keys-row" }, h("kbd", { text: k }), h("span", { text }))));
  return keys.length > HOTKEY_LIST_OPEN ? foldable("app-hotkey-list", `Show what each of your ${keys.length} hotkeys does`, list) : list;
}

/* "Check for updates" looks now (online.py) and the row says what came of it; a newer version gets the same button as on Home. */
const LOOK_EVERY_MS = 500, LOOK_TRIES = 80;

/** What the version row says, and the button beside it that gets the new version (none: ""). */
function updateNow() {
  const up = S.data.update, upd = S.data.updating || {};
  const ready = up && upd.ready && upd.canInstall;
  if (["downloading", "checking", "installing"].includes(upd.state)) return { text: upd.message || "Getting the new version…", button: "" };
  if (S.updateLook === "looking") return { text: "Looking for a new version…", button: "" };
  if (upd.state === "failed") return { text: upd.message || "The update didn't work.", button: up && upd.canInstall ? "Try again" : "" };
  if (S.updateLook === "failed") return { text: "Couldn't look for a new version. Check that this PC is online.", button: "" };
  if (up && up.version) return ready ? { text: `Version ${upd.ready} is ready.`, button: "Install now" }
    : { text: `Version ${up.version} is out.`, button: upd.canInstall ? "Update now" : "Download" };
  return { text: S.updateLook === "latest" ? "You have the latest version." : "", button: "" };
}

/** Writes updateNow() into the row that is there: the same elements stay, so the focus stays and the words are read out. */
function paintUpdateRow() {
  const text = $("#app-update-text"), get = $("#app-update-get"), look = $("#app-update-look");
  if (!text || !get || !look) return;
  const now = updateNow();
  if (text.textContent !== now.text) text.textContent = now.text;      // (a live region reads every write out)
  if (get.textContent !== now.button) get.textContent = now.button;
  get.hidden = !now.button;
  look.setAttribute("aria-disabled", String(S.updateLook === "looking"));
}

async function lookForUpdate() {
  if (S.updateLook === "looking") return;
  S.updateLook = "looking";
  paintUpdateRow();
  let seen = null;
  const asked = await callRaw("check_online");
  for (let i = 0; asked && asked.ok !== false && i < LOOK_TRIES; i++) {
    const r = await callRaw("online_check_state");
    if (!r || r.ok === false || !r.result) break;
    if (!r.result.looking) { seen = r.result; break; }
    await new Promise(done => setTimeout(done, LOOK_EVERY_MS));
  }
  S.updateLook = !seen || seen.failed ? "failed" : "latest";
  await refresh(true);
  paintUpdateRow();
}

async function getUpdate() {
  if (!(S.data.updating || {}).canInstall) return call("open_link", (S.data.update || {}).url);
  await call("install_update");
  refresh(true);
}

function versionRow() {
  const about = S.data.about || {}, now = updateNow();
  return h("div", { class: "toggle-row", style: "cursor:default" },
    h("span", {}, h("span", { text: `${about.name || "Glowstage"} ${about.version || ""} · free and open source (GPL-3.0)` }),
      h("small", { class: "row-sub", id: "app-update-text", role: "status", "aria-live": "polite", text: now.text })),
    h("div", { class: "form-actions", style: "margin:0" },
      h("button", { class: "btn btn-primary", type: "button", id: "app-update-get", text: now.button, hidden: !now.button, onclick: getUpdate }),
      h("button", { class: "btn", type: "button", id: "app-update-look", text: "Check for updates",
        "aria-disabled": String(S.updateLook === "looking"), onclick: lookForUpdate })));
}

/* ---- Setup → Keyboard: the hotkeys, and the keys that light up ---- */

/** The keyboards you can paint: the same test as "My keyboard" in the panel (their snapshot says keys: true). */
const paintableBoards = () => S.data.devices.filter(d => d.keys && !d.hidden);

/** Painting shows on the keyboard only while it runs "My keyboard": it switches to that with the first key you paint. */
const paintFromSetup = d => openPaintKeys(d.id, () => {
  const st = (byId(d.id) || d).state || {};
  if (!(st.on && st.mode === "effect" && st.effect === PAINT_ID)) send([d.id], { mode: "effect", on: true, effect: PAINT_ID }, "fx", true);
});

function paintRow(boards) {
  return autoLine("paint-keys", "Paint your keyboard", boards.map(d => h("button", { class: "btn", type: "button",
    text: boards.length > 1 ? `Paint ${d.name}…` : "Paint the keys…", onclick: () => paintFromSetup(d) })), { does: "every key its own color" });
}

/** The first line: the hotkeys' switch, and under it your keys, "Change keys" (also while they are off) and, with `glow`,
    "Hotkeys glow". A key another program has is a problem: the line says so and opens. */
function hotkeysLine(glow) {
  const s = S.data.settings, taken = (s.hotkeys && S.data.hotkeysTaken) || [];
  const sw = h("input", { type: "checkbox", class: "switch", checked: !!s.hotkeys, "aria-label": "Hotkeys",
    onchange: e => { autoOpens("hotkeys", e.target.checked); saveKeySetting("hotkeys", e.target.checked); } });
  const problem = taken.length ? `another program uses ${taken[0].key}` + (taken.length > 1 ? ` and ${taken.length - 1} more` : "") : "";
  return autoLine("hotkeys", "Hotkeys", sw, { state: problem || "your lights, presets and timers from a key, also in a game", problem: !!problem, body: [
    taken.length ? h("p", { class: "hint", text: `Another program already uses ${taken.map(t => `${t.key} (${t.label})`).join(", ")}: that doesn't work here. Choose another key under Change keys.` }) : null,
    h("div", { class: "toggle-row", style: "cursor:default", "data-find": "change-keys" }, h("span", { text: "Your keys" }),
      h("button", { class: "btn", type: "button", text: "Change keys", onclick: openHotkeys })),
    s.hotkeys ? hotkeyList() : null,
    glow ? hotkeyGlowRows() : null] });
}

/** What the keys can show and is switched on, by the key of its line. */
function keysUsed() {
  const s = S.data.settings;
  return { "lock-keys": !!s.lock_keys, "mic-mute": !!(s.mic_mute_key || s.mic_mute_light), "signal-keys": !!s.signal_keys,
    "volume-keys": !!s.volume_keys, "timer-keys": !!s.timer_keys, "game-keys": !!s.game_keys, "hotkey-glow": !!s.hotkey_keys_glow };
}

/* Setup → Keyboard: the hotkeys, painting, and then what the keys can show, what is on first. As on Automatic, which group a
   line is in is held while you look at the tab (S.keysFirst). Without a keyboard whose keys can be colored the tab is short:
   only what a light can show too, and what is still switched on. */
function keyboardSection() {
  const boards = paintableBoards(), used = keysUsed();
  if (!S.keysFirst || S.page !== "setup" || S.setupTab !== "keyboard") S.keysFirst = Object.keys(used).filter(k => used[k]);
  const shows = key => boards.length > 0 || used[key] || S.keysFirst.includes(key);
  const items = [["lock-keys", lockKeysRows], ["mic-mute", micMuteRows], ["signal-keys", signalKeysRows], ["volume-keys", volumeRows],
    ["timer-keys", timerKeysRows], ["game-keys", gameKeysRows]].filter(([key]) => key === "mic-mute" || shows(key));
  return h("section", { class: "set-section", id: "set-keyboard" },
    h("h3", { text: "Keyboard" }),
    h("div", { class: "auto-list" }, hotkeysLine(shows("hotkey-glow")), boards.length ? paintRow(boards) : null),
    ...autoGroups(items, S.keysFirst),
    boards.length ? null : h("p", { class: "hint", "data-find": "no-keyboard",
      text: "With a keyboard whose keys Glowstage can color one by one (MCHOSE GX87, Razer through Synapse, OpenRGB with named keys) you can paint it and show signals, timers and more." }));
}

function appSection() {
  const s = S.data.settings;
  const row = settingRow;
  const about = S.data.about || {};
  if (!S.appFirst || S.page !== "setup" || S.setupTab !== "app") S.appFirst = { shown: appChanged(s) };
  const service = S.data.service || {};
  return h("section", { class: "set-section", id: "set-app" },
    h("h3", { text: "App" }),
    h("h4", { class: "set-sub", text: "Look and comfort" }),
    h("label", { class: "toggle-row", "data-find": "theme" }, h("span", { text: "Look of the window" }),
      h("select", { "aria-label": "Look of the window", onchange: async e => {
          const r = await callRaw("set_setting", "theme", e.target.value);
          if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
          S.settingsSig = ""; refresh(true); } },
        [["dark", "Dark"], ["light", "Light"], ["system", "Like Windows"]]
          .map(([v, t]) => h("option", { value: v, text: t, selected: v === (s.theme || "dark") })))),
    h("label", { class: "toggle-row", "data-find": "ui_zoom" },
      h("span", {}, h("span", { text: "Text and control size" }), h("small", { class: "row-sub", text: "Ctrl+= and Ctrl+- step through the sizes, Ctrl+0 resets." })),
      h("select", { "aria-label": "Text and control size", onchange: async e => {
          const r = await callRaw("set_setting", "ui_zoom", Number(e.target.value));
          if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
          S.settingsSig = ""; refresh(true); } },
        UI_ZOOMS.map(v => h("option", { value: String(v), text: v === 100 ? "100% (default)" : v + "%", selected: v === (Number(s.ui_zoom) || 100) })))),
    row("soft_flashes", "Soften flashes", "For people sensitive to flashing light: no look flashes, no strobes, lights swell and dim softly."),
    ...appTucked("app-look", [["colorblind_signals", "color-blind friendly signals",
      row("colorblind_signals", "Color-blind friendly signals", "Signals that tell red from green use orange and blue instead.")]]),
    h("h4", { class: "set-sub", text: "Starting and closing" }),
    row("close_to_tray", "Keep running in the tray when I close the window"),
    row("autostart", "Start with Windows"),
    ...appTucked("app-windows-lights", [
      ["start_minimized", "start hidden", row("start_minimized", "Start hidden in the tray")],
      ["restore_on_launch", "restore my lights", row("restore_on_launch", "Restore my lights when the app starts")],
      ["lights_on_at_startup", "lights when Windows starts and shuts down", row("lights_on_at_startup", "Switch all lights on when Windows starts")],
      // (one row for both settings: it is in view when either of them was changed)
      [S.appFirst.shown.includes("room_lights_off_at_shutdown") ? "room_lights_off_at_shutdown" : "pc_lights_off_at_shutdown",
        "lights when Windows starts and shuts down", shutdownRow()],
    ], [
      service.running ? h("p", { class: "hint", "data-service": "lights",
        text: "With Glowstage Service the PC's lights come on before you sign in and go off reliably when Windows shuts down." }) : null,
      ...(service.running ? lightsLastLines(service.lights) : []).map(t => h("p", { class: "hint", "data-service": "lights-last", text: t }))]),
    h("h4", { class: "set-sub", text: "Updates" }),
    versionRow(),
    ...autoUpdateRows(s),
    h("h4", { class: "set-sub", text: "Help and about" }),
    h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Help" }),
      h("div", { class: "form-actions", style: "margin:0" },
        h("button", { class: "btn", type: "button", text: "Show the welcome tour", onclick: () => { closeSettings(); openWizard(); } }),
        h("button", { class: "btn", type: "button", text: "Keyboard shortcuts", onclick: openKeys }))),
    about.repo ? h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Glowstage has no ads and collects nothing about you" }),
      h("div", { class: "form-actions", style: "margin:0" },
        h("button", { class: "link-btn", type: "button", text: "Project page", onclick: () => call("open_link", about.repo) }),
        h("button", { class: "btn btn-support", type: "button", text: "♥ Support Glowstage", onclick: openSupport }))) : null,
    foldable("app-advanced", "Advanced: check my setup, report a problem, restart, command line",
      h("div", { class: "form-actions" },
        h("button", { class: "btn", type: "button", text: "Check my setup", onclick: openCheck }),
        h("button", { class: "btn", type: "button", text: "Report a problem", onclick: openReport }),
        h("button", { class: "btn", type: "button", text: "Restart Glowstage",
          onclick: async () => { toast("Restarting Glowstage…"); await call("restart_app"); } }),
        ((about.commandLine || {}).rows || []).length
          ? mark(h("button", { class: "btn", type: "button", text: "Command line", onclick: openCommandLine }), "command-line") : null)));
}

/* "Change keys": every hotkey action with its key (hotkeys.py keeps and checks them). Click a key, or
   press Enter on it, then press the new combination: it shows while you press, Escape cancels,
   Backspace or Delete clears it. Glowstage's own hotkeys are paused while this window is open: they
   would take the keys before the window sees them.
   In view: what has a key now; the actions without one are behind one line. Which part a row is in is
   worked out when the window opens, so a row never jumps away while you work on it. */
const HK_CODES = { ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right", Home: "Home", End: "End",
  PageUp: "PageUp", PageDown: "PageDown", Insert: "Insert", Delete: "Delete", Space: "Space",
  NumpadMultiply: "Num*", NumpadAdd: "Num+", NumpadSubtract: "Num-", NumpadDecimal: "Num.", NumpadDivide: "Num/" };

/** The name hotkeys.py knows for a physical key (by its code, so Shift+1 is still the 1 key), or "". */
function hotkeyName(code) {
  let m = /^Key([A-Z])$/.exec(code) || /^Digit(\d)$/.exec(code);
  if (m) return m[1];
  m = /^F(\d{1,2})$/.exec(code);
  if (m) return +m[1] >= 1 && +m[1] <= 24 ? code : "";
  m = /^Numpad(\d)$/.exec(code);
  return m ? "Num" + m[1] : (HK_CODES[code] || "");
}

let hotkeysOpening = false;
/* What the line of the folded actions calls them (the first ones that are there are the ones it names). */
const HK_WORDS = { next_preset: "next preset", focus: "focus timer", breathe: "breathing exercise", pc_power: "PC lights", room_power: "room lights",
  prev_preset: "previous preset", stop_cycle: "stop presets in turn", wallpaper: "wallpaper colors", pause_auto: "pause automatic looks",
  mic_mute: "microphone mute", busy: "busy light", lights: "all lights", show: "light show", brighter: "brighter", darker: "darker",
  sleep: "sleep timer", undo: "undo" };
const HK_FIND_MIN = 12;           // (the find field shows with more rows than this)

async function openHotkeys() {
  if (hotkeysOpening) return;       // (a second press while the first is on its way would open a second window, and the first one's clean-up would be lost)
  hotkeysOpening = true;
  let st = await call("get_hotkeys");
  if (!st) { hotkeysOpening = false; return; }
  const msgs = {};              // what went wrong with an action's key, in words
  const msgIds = new Map();
  const msgId = id => { if (!msgIds.has(id)) msgIds.set(id, "hk-msg-" + msgIds.size); return msgIds.get(id); };
  const hasMsg = a => !!(msgs[a.id] || (a.taken && a.key));
  let capturing = null;         // the key button that is waiting for a combination
  let focusAction = null;       // the key to put the focus back on after a redraw
  const wrap = h("div", { class: "hk" });
  const change = async (fn, ...args) => {
    const r = await callRaw(fn, ...args);
    if (r && r.ok !== false) { st = r.result; return ""; }
    return (r && r.error) || "That didn't work";
  };
  const modsOf = e => [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Win"].filter(Boolean);

  const keyButton = a => {
    const btn = h("button", { class: "hk-key" + (a.key ? "" : " is-empty"), type: "button", "data-action": a.id,
      "aria-label": `${a.label}: ${a.key || "no key"}. Press Enter to change it.`, text: a.key || "No key",
      "aria-describedby": hasMsg(a) ? msgId(a.id) : null, "aria-invalid": msgs[a.id] ? "true" : null });
    const stop = () => { capturing = null; btn.classList.remove("is-capturing"); btn.textContent = a.key || "No key"; };
    const start = () => {
      if (capturing === btn) return;
      capturing = btn;
      delete msgs[a.id];
      btn.classList.add("is-capturing");
      btn.textContent = "Press the new keys…";
    };
    const redraw = () => { focusAction = a.id; draw(); };
    btn.addEventListener("click", e => { if (e.detail > 0) start(); });      // (the mouse; the keyboard starts below)
    btn.addEventListener("blur", () => { if (capturing === btn) stop(); });
    btn.addEventListener("keyup", e => {
      if (capturing !== btn) return;
      e.preventDefault(); e.stopPropagation();
      const mods = modsOf(e);
      btn.textContent = mods.length ? mods.join("+") + "+…" : "Press the new keys…";
    });
    btn.addEventListener("keydown", async e => {
      if (capturing !== btn) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); start(); }
        return;
      }
      const mods = modsOf(e);
      if (e.key === "Tab" && !mods.length) { stop(); return; }              // (on to the next field)
      e.preventDefault(); e.stopPropagation();                              // (the keys are for the combination)
      if (e.key === "Escape") { stop(); return; }
      if (!mods.length && (e.key === "Backspace" || e.key === "Delete")) {
        stop();
        const err = await change("clear_hotkey", a.id);
        if (err) msgs[a.id] = err;
        redraw();
        return;
      }
      if (/^(Control|Alt|Shift|Meta|OS)$/.test(e.key)) { btn.textContent = mods.join("+") + "+…"; return; }
      const key = hotkeyName(e.code);
      if (!key) { btn.textContent = [...mods, "…"].join("+") + " (that key can't be used)"; return; }
      const combo = [...mods, key].join("+");
      btn.textContent = combo;
      stop();
      const err = await change("set_hotkey", a.id, combo);
      if (err) msgs[a.id] = err;
      redraw();
    });
    return btn;
  };

  const row = a => h("div", { class: "hk-row" },
    h("div", { class: "hk-what" }, h("span", { text: a.label }), a.detail ? h("span", { class: "hk-detail", text: a.detail }) : null),
    h("div", { class: "hk-keycell" },
      keyButton(a),
      a.key ? h("button", { class: "btn btn-quiet btn-sm hk-clear", type: "button", text: "Clear", "aria-label": `Clear the key for ${a.label}`,
        onclick: async () => { const err = await change("clear_hotkey", a.id); if (err) msgs[a.id] = err; focusAction = a.id; draw(); } }) : h("span", { class: "hk-gap" }),
      a.section === "named" ? h("button", { class: "btn btn-quiet btn-sm", type: "button", text: "Remove", "aria-label": `Remove the row for ${a.label}`,
        onclick: async () => { const err = await change("remove_preset_hotkey", a.label); if (err) toast(err, true); else part.delete(a.id); draw(); } }) : null),
    hasMsg(a)
      ? h("p", { class: "hk-msg", id: msgId(a.id), role: msgs[a.id] ? "alert" : null,
          text: msgs[a.id] || "Another program already has this key, so it doesn't work here. Choose another." }) : null);

  // (which part a row is in: "broken" at the top, "yours", or "more" behind the line; set once, when the window opens.
  // A row that comes later, a preset you add here, is yours)
  const part = new Map(st.actions.map(a => [a.id, a.taken && a.key ? "broken" : a.key ? "yours" : "more"]));
  const partOf = a => part.get(a.id) || "yours";
  const places = st.actions.filter(a => a.section === "positions");
  // (the first nine presets on their keys out of the box are one line, until you ask for the nine)
  let nine = places.length === 9 && places.every(a => a.key && a.key === a.default && !a.taken);
  let query = "";

  // (the presets still without a key, grouped; a name the preset list doesn't know yet follows after the groups)
  const freePresets = free => {
    const groups = presetGroups(p => p.name).map(g => ({ ...g, options: g.options.filter(([v]) => free.includes(v)) })).filter(g => g.options.length);
    const shown = new Set(groups.flatMap(g => g.options.map(([v]) => v)));
    return [...groups, ...free.filter(n => !shown.has(n)).map(n => [n, n])];
  };
  const addPreset = () => {
    const free = st.presets.filter(n => !st.actions.some(a => a.id === "preset:" + n));
    return free.length ? h("div", { class: "hk-add" },
      h("select", { class: "text-input", "aria-label": "Add a key for a preset",
        onchange: async e => {
          const name = e.target.value;
          if (!name) return;
          const err = await change("add_preset_hotkey", name);
          if (err) toast(err, true);
          else { focusAction = "preset:" + name; part.set(focusAction, "yours"); query = ""; find.value = ""; }
          draw();
        } },
        h("option", { value: "", text: "Add a key for a preset…" }), optionNodes(freePresets(free), null))) : null;
  };
  const nineRow = () => h("div", { class: "hk-row hk-nine" },
    h("div", { class: "hk-what" }, h("span", { text: `Your first nine presets · ${places[0].key.slice(0, -1)}1 to 9` })),
    h("button", { class: "btn btn-sm", type: "button", text: "Change", "aria-label": "Change the keys of your first nine presets",
      onclick: () => { nine = false; focusAction = places[0].id; draw(); } }));
  const heading = text => h("h3", { class: "keys-head", text });

  /** The line of the folded part: some of what is behind it. */
  const moreLine = rest => {
    const order = Object.keys(HK_WORDS);
    const rank = a => { const i = order.indexOf(a.id); return i < 0 ? order.length : i; };
    const words = [...rest].sort((a, b) => rank(a) - rank(b)).map(a => HK_WORDS[a.id] || (a.section === "positions" ? a.label.toLowerCase() : a.label));
    return "More: " + words.slice(0, 3).join(", ") + (words.length > 3 ? "…" : "");
  };
  // (every word typed has to be somewhere in the action, its preset or its key)
  const matches = a => presetNameMatches([a.label, a.detail, a.key, HK_WORDS[a.id],
    a.section === "positions" ? "your first nine presets" : a.section === "named" ? "preset" : ""].filter(Boolean).join(" "), query);

  function paintSwitch() { onSwitch.checked = !!st.enabled; }

  function draw() {
    paintSwitch();
    find.hidden = st.actions.length <= HK_FIND_MIN;
    const searching = !find.hidden && !!query.trim();
    // (while you search, a row that needs you or has the focus stays, whether it matches or not)
    const shown = searching ? st.actions.filter(a => matches(a) || partOf(a) === "broken" || msgs[a.id] || a.id === focusAction) : st.actions;
    const of = name => shown.filter(a => partOf(a) === name);
    const broken = of("broken"), yours = of("yours"), rest = of("more");
    const yourRows = [];
    for (const a of yours) {
      if (a.section === "positions" && nine && !searching) { if (a.id === places[0].id) yourRows.push(nineRow()); }
      else yourRows.push(row(a));
    }
    const count = searching ? (shown.length ? `${shown.length} action${shown.length === 1 ? "" : "s"}` : "No action is called that") : "";
    if (found.textContent !== count) found.textContent = count;
    found.hidden = !searching;
    fill(list,
      broken.length ? [heading("Check these keys"), broken.map(row)] : null,
      yourRows.length || !searching ? [heading("Your keys"), yourRows.length ? yourRows : h("p", { class: "hint", text: "No keys are set." })] : null,
      searching ? (rest.length ? [heading("Without a key"), rest.map(row)] : null) : [
        addPreset(),
        rest.length ? h("div", { class: "auto-more" }, foldableIf("hk-more", moreLine(rest), rest.some(a => msgs[a.id]), rest.map(row))) : null]);
    if (focusAction) {
      const btn = [...wrap.querySelectorAll(".hk-key")].find(b => b.dataset.action === focusAction);
      focusAction = null;
      if (btn) btn.focus();
    }
  }

  // (the same setting, and the same call, as the switch in Setup → Keyboard; hotkeys.py keeps them paused while this window is open)
  const onSwitch = h("input", { type: "checkbox", class: "switch", checked: !!st.enabled, "aria-label": "Hotkeys from any program",
    onchange: async e => {
      const r = await callRaw("set_setting", "hotkeys", e.target.checked);
      if (!r || r.ok === false) toast((r && r.error) || "Couldn't save that", true);
      const now = await callRaw("get_hotkeys");
      if (now && now.ok !== false) st = now.result;
      paintSwitch();                        // (a refused one: the switch goes back)
      draw();
      S.settingsSig = "";
      refresh(true);
    } });
  const find = h("input", { class: "text-input hk-find", type: "search", placeholder: "Find an action", "aria-label": "Find an action",
    oninput: () => { query = find.value; draw(); },
    onkeydown: e => {
      if (e.key === "Escape" && !e.isComposing && find.value) { e.preventDefault(); e.stopPropagation(); find.value = ""; query = ""; draw(); }
    } });
  const found = h("p", { class: "hint hk-found", role: "status" });
  const list = h("div", { class: "hk-list" });
  fill(wrap,
    h("label", { class: "toggle-row hk-switch" },
      h("span", {}, h("span", { text: "Hotkeys from any program" }), h("small", { class: "row-sub", text: "Your lights, presets and timers from a key, also in a game." })),
      onSwitch),
    h("p", { class: "hint", text: "Click a key, then press the new combination. Escape cancels, Delete clears." }),
    moreInfo("hotkeys-keys",
      "Use Ctrl, Alt, Shift or Win with a letter, a digit, F1 to F24, an arrow, Home, End, Page Up, Page Down, Insert, Delete, Space or a numpad key. F13 to F24 need no modifier: macro keys often send them.",
      "Glowstage's own hotkeys are paused while this window is open.",
      "A preset keeps its key when you rename it, and loses it when you delete it."),
    find, found, list,
    h("div", { class: "form-actions hk-reset" },
      h("button", { class: "btn", type: "button", text: "Reset all", onclick: async () => {
        Object.keys(msgs).forEach(k => delete msgs[k]);
        const err = await change("reset_hotkeys");
        if (err) toast(err, true);
        draw();
      } }),
      h("span", { class: "hint", text: "Back to the default keys." })));
  if (S.unfolded) S.unfolded.delete("hk-more");       // (closed every time the window opens)
  draw();

  const paused = await callRaw("pause_hotkeys");
  if (!paused || paused.ok === false) { hotkeysOpening = false; toast((paused && paused.error) || "Couldn't pause the hotkeys", true); return; }
  const beat = setInterval(() => callRaw("pause_hotkeys"), 30000);    // (they come back by themselves if this window vanishes)
  const finish = async () => { clearInterval(beat); await callRaw("resume_hotkeys"); refresh(true); };
  try {
    openModal({ title: "Change keys", wide: true, cancel: false, top: true, body: wrap, ok: "Done", onOk: () => true, onClose: finish });
  } catch (e) {
    finish();
    throw e;
  } finally {
    hotkeysOpening = false;
  }
  setTimeout(() => {      // (the first key in view, or the switch when the hotkeys are off)
    const key = st.enabled ? wrap.querySelector(".hk-key") : null;
    (key && !(key.closest && key.closest("details:not([open])")) ? key : onSwitch).focus({ preventScroll: true });
  }, 40);
}

/* Report a problem: what goes with it, to read first, then a GitHub issue with it filled in. */
async function openReport() {
  const text = await call("diagnostics");
  if (text === undefined) return;
  const box = h("textarea", { class: "text-input report-text", readonly: true, rows: "12", "aria-label": "What goes with the report" });
  box.value = text;
  openModal({
    title: "Report a problem",
    wide: true,
    body: h("div", {},
      h("p", { class: "hint", text: "This goes with your report: version, Windows, your lights and recent warnings. No keys or passwords." }),
      moreInfo("report", "Read it first. On GitHub you add what happened before you send it."),
      box,
      h("div", { class: "form-actions", style: "margin-top:10px" },
        h("button", { class: "btn", type: "button", text: "Copy", onclick: async () => {
          try { await navigator.clipboard.writeText(text); toast("Copied: paste it wherever you ask for help"); }
          catch { box.select(); toast("Couldn't copy it: it's selected, press Ctrl+C", true); }
        } }))),
    ok: "Open a GitHub issue",
    onOk: async () => { if (!await callDone("report_problem")) return false; toast("Your browser opens GitHub with the report filled in"); return true; },
  });
}

/* Check my setup: quick looks at what most often is why "it doesn't work" (setup_check.py), each with a
   mark, one sentence and what to do. The rows arrive as the checks finish; a button does what Setup can. */
const CHECK_MARKS = { ok: "\u2713", warn: "!", bad: "\u2715", unknown: "?", pending: "\u2026" };
const CHECK_SETTLE = { start_openrgb: 4000, admin_openrgb: 6000, search: 3500, game_cs2: 1200, game_dota: 1200, game_rl: 1200 };   // (how long before looking again)

/** One row's name in the list (a check can give several rows: they share an id, not a title). */
function checkKey(r) { return r.id + "|" + r.title; }

/** What needs you comes first: problems, then looks, then what couldn't be checked, each in the order they came. */
const CHECK_NEEDS = ["bad", "warn", "unknown"];

/** How the rows are laid out. While the check runs they stay as they come (nothing jumps); when it is done what needs you
    comes first and the fine rows sit in one fold below. `all`: every row is fine. */
function checkLayout(rows, running) {
  const pending = running || rows.some(r => r.level === "pending");
  if (pending) return { flat: rows, fine: [], all: false };
  const fine = rows.filter(r => r.level === "ok");
  const first = CHECK_NEEDS.flatMap(lv => rows.filter(r => r.level === lv));
  const rest = rows.filter(r => r.level !== "ok" && !CHECK_NEEDS.includes(r.level));
  return { flat: [...first, ...rest], fine, all: !!rows.length && fine.length === rows.length };
}

function checkFoldText(n, all) {
  return all && n > 1 ? `All ${n} things are fine` : `${n} ${n === 1 ? "thing is" : "things are"} fine`;
}

/** The items of the list: the rows, then (when done) one closed fold with the fine ones. */
function checkItems(rows, running, onAction) {
  const lay = checkLayout(rows, running);
  const items = lay.flat.map(r => checkRow(r, onAction));
  if (lay.fine.length) {
    items.push(h("li", { class: "check-fold" },
      foldable("check:fine", checkFoldText(lay.fine.length, lay.all),
        h("ul", { class: "check-list", role: "list", "aria-label": "What is fine" }, lay.fine.map(r => checkRow(r, onAction))))));
  }
  return items;
}

function checkRow(r, onAction) {
  return h("li", { class: "checkup-row is-" + r.level, "data-check": checkKey(r) },
    h("span", { class: "check-mark", "aria-hidden": "true", text: CHECK_MARKS[r.level] || "?" }),
    h("div", { class: "check-body" },
      h("div", { class: "check-title" }, h("span", { class: "sr-only", text: r.word + ": " }), r.title),
      h("p", { class: "checkup-text", text: r.text }),
      r.details && r.details.length ? foldable("check:" + r.title, "Details", h("ul", { class: "check-details", role: "list" }, r.details.map(t => h("li", { text: t })))) : null,
      r.tip ? h("p", { class: "check-tip" }, h("strong", { text: "What to do: " }), r.tip) : null),
    r.action ? h("button", { class: "btn", type: "button", text: r.action.label, onclick: e => onAction(r, e.currentTarget) }) : null);
}

function checkSummary(st) {
  if (st.running) return "Checking\u2026";
  const c = st.counts || {}, look = (c.warn || 0) + (c.bad || 0), unsure = c.unknown || 0;
  if (!look && !unsure) return "Everything looks fine.";
  return [look ? `${look} ${look === 1 ? "thing needs" : "things need"} a look.` : "",
    unsure ? `${unsure} couldn't be checked.` : ""].filter(Boolean).join(" ");
}

/** Where the keyboard goes when the list is drawn again: back to the button of the row it was on, else to the list itself.
    Never to another row's button (a second press of Enter would start something nobody asked for). */
function checkFocus(list, key) {
  const row = [...list.querySelectorAll("[data-check]")].find(li => li.getAttribute("data-check") === key);
  const button = row && row.querySelector("button");
  if (button) button.focus({ preventScroll: true });
  if (!button || document.activeElement !== button) list.focus({ preventScroll: true });      // (gone, or folded away)
}

function openCheck() {
  let timer = null, closed = false, sig = "", text = "";
  const summary = h("p", { class: "hint check-summary", role: "status" });
  const list = h("ul", { class: "check-list", role: "list", "aria-label": "What was checked", tabindex: "-1" });
  let held = false, heldKey = "";      // (the keyboard is on the list or on a row of it: see checkFocus)
  S.unfolded = S.unfolded || new Set();
  S.unfolded.delete("check:fine");     // (the fine rows start folded every time the dialog opens)
  const spare = h("div", {});
  const again = h("button", { class: "btn", type: "button", text: "Check again", disabled: true, onclick: () => run() });
  const copy = h("button", { class: "btn", type: "button", text: "Copy as text", disabled: true, onclick: async () => {
    try { await navigator.clipboard.writeText(text); toast("Copied: paste it into your issue"); }
    catch {
      const box = h("textarea", { class: "text-input report-text", readonly: true, rows: "8", "aria-label": "The check as text" });
      box.value = text;
      fill(spare, box);
      box.select();
      toast("Couldn't copy it: it's selected, press Ctrl+C", true);
    }
  } });

  const draw = st => {
    text = st.text || "";
    const now = JSON.stringify([st.rows, st.running]);
    summary.textContent = checkSummary(st);
    again.disabled = copy.disabled = st.running;
    if (now === sig) return;      // (nothing new: a button someone is on stays where it is)
    sig = now;
    const at = document.activeElement;
    if (at && list.contains(at)) { const li = at.closest("[data-check]"); held = true; if (li) heldKey = li.getAttribute("data-check"); }
    else if (at && at !== document.body) held = false;      // (moved on in the meantime: leave it there)
    fill(list, checkItems(st.rows, st.running, onAction));
    if (held) checkFocus(list, heldKey);
    if (!st.running) { held = false; heldKey = ""; }
  };
  const poll = async () => {
    if (closed) return;
    const r = await callRaw("setup_check_state");
    if (closed) return;
    if (!r || r.ok === false) { summary.textContent = (r && r.error) || "The check didn't answer."; again.disabled = false; return; }
    draw(r.result);
    if (r.result.running) timer = setTimeout(poll, 350);
  };
  const run = async () => {
    clearTimeout(timer);
    sig = "";
    fill(spare);
    again.disabled = copy.disabled = true;
    const r = await callRaw("setup_check_start");
    if (!r || r.ok === false) { summary.textContent = (r && r.error) || "The check didn't start."; again.disabled = false; return; }
    poll();
  };
  const onAction = async (r, button) => {
    const here = document.activeElement === button;
    if (here) { held = true; heldKey = checkKey(r); list.focus({ preventScroll: true }); }      // (a disabled button would drop it)
    button.disabled = true;
    const back = () => { button.disabled = false; if (here && document.activeElement === list) button.focus({ preventScroll: true }); };
    const res = await callRaw("setup_check_do", r.action.do);
    if (!res || res.ok === false) { back(); toast((res && res.error) || "That didn't work", true); return; }
    if (r.action.do in CHECK_SETTLE) {
      toast("Done: looking again in a moment");
      setTimeout(() => { if (!closed) run(); }, CHECK_SETTLE[r.action.do]);
    } else back();
  };

  openModal({
    title: "Check my setup",
    wide: true,
    cancel: false,
    body: h("div", {},
      h("p", { class: "hint", text: "It only looks. Nothing changes unless you press a button." }),
      summary, list, spare,
      h("div", { class: "form-actions", style: "margin-top:10px" }, again, copy)),
    ok: "Close",
    onOk: () => true,
    onClose: () => { closed = true; clearTimeout(timer); },
  });
  run();
}

function openSettings() { go("setup"); }
function closeSettings() { go("home"); }

/* ============================== pairing and the DMX patch ============================== */

function openPairDialog(target) {
  const dr = driverOf(target.kind);
  openModal({
    title: `Pair ${target.name || (dr ? dr.title : "this light")}`,
    body: h("p", { class: "hint", style: "font-size:14px",
      text: (dr && dr.pairing) || "Put the light in pairing mode, then press Pair." }),
    ok: "Pair",
    onOk: async () => {
      const r = await callRaw("pair", target.id);
      if (!r.ok) return r.error;
      toast(`Paired with ${target.name || "the light"}`);
      delete S.native[target.id];
      refresh(true);
      return true;
    },
  });
}

function openDmxEditor(hub) {
  const layouts = hub.layouts || ["RGB", "GRB", "RGBW", "DRGB", "DRGBW"];
  let rows = (hub.fixtures || []).map(f => ({ ...f }));
  const table = h("div", { class: "fixture-table" });
  const draw = () => {
    fill(table, 
      h("span", { class: "th", text: "Name" }), h("span", { class: "th", text: "Address" }),
      h("span", { class: "th", text: "Pixels" }), h("span", { class: "th", text: "Channels" }), h("span"),
      ...rows.flatMap((f, i) => {
        const inp = (key, type, extra = {}) => {
          const el = h("input", { class: "text-input" + (type === "number" ? " mono" : ""), type, value: f[key] ?? "", ...extra });
          el.addEventListener("input", () => { f[key] = type === "number" ? Number(el.value) : el.value; });
          return el;
        };
        const sel = h("select", { "aria-label": "Channel layout" }, layouts.map(l => h("option", { value: l, text: l, selected: (f.layout || "RGB") === l })));
        sel.addEventListener("change", () => { f.layout = sel.value; });
        return [inp("name", "text", { "aria-label": "Fixture name", placeholder: `Fixture ${i + 1}` }),
          inp("start", "number", { min: 1, max: 512, "aria-label": "First DMX channel" }),
          inp("pixels", "number", { min: 1, max: 170, "aria-label": "Pixels" }), sel,
          h("button", { class: "icon-btn", type: "button", "aria-label": "Remove fixture", text: "✕",
            onclick: () => { rows.splice(i, 1); draw(); } })];
      }));
  };
  draw();
  const addRow = h("button", { class: "btn", type: "button", text: "+ Add fixture", onclick: () => {
    const last = rows[rows.length - 1];
    const next = last ? (Number(last.start) || 1) + (Number(last.pixels) || 1) * (last.layout || "RGB").length : 1;
    rows.push({ name: "", start: next, pixels: 1, layout: "RGB" });
    draw();
  } });
  openModal({
    title: `Fixtures on ${hub.name || "this universe"}`,
    wide: true,
    body: h("div", {},
      h("p", { class: "hint", style: "margin-bottom:12px",
        text: "One row per fixture: its first DMX channel, pixels and layout." }),
      table, h("div", { class: "form-actions" }, addRow)),
    ok: "Save fixtures",
    onOk: async () => {
      const used = new Set();
      const out = [];
      for (const [i, f] of rows.entries()) {
        const start = Math.round(Number(f.start)), pixels = Math.round(Number(f.pixels) || 1), layout = f.layout || "RGB";
        if (!(start >= 1 && start <= 512)) return `Fixture ${i + 1}: the address must be 1 to 512.`;
        if (start + pixels * layout.length - 1 > 512) return `Fixture ${i + 1} runs past channel 512.`;
        let id = f.id || `f${i + 1}`;
        while (used.has(id)) id += "x";
        used.add(id);
        out.push({ ...f, id, name: (f.name || "").trim() || `Fixture ${i + 1}`, start, pixels, layout });
      }
      const r = await callRaw("set_dmx_fixtures", hub.id, out);
      if (!r.ok) return r.error;
      toast("Fixtures saved");
      refresh(true);
      return true;
    },
  });
}

/* ============================== the welcome tour ============================== */

/* Three steps in which you do things: see your lights (Find flashes one, Pair pairs it), say where each one is, and try a
   look in the real room behind the dialog. A step is built again only when what it lists changes; what only changes state
   (a dot's color, the chosen place, the preset that is on) is painted in place, so the focus and the scroll stay. */
const WIZ_STEPS = ["Your lights", "Where they are", "First look"];
/** "More to discover" on the last step: [where (as showNew takes it), title]. */
const WIZ_MORE = [
  ["setup:games", "Games"],
  ["pulse", "Pulse with the music"],
  ["setup:automatic", "Automatic looks"],
  ["setup:schedule", "Schedules"],
  ["setup:phone", "Phone remote"],
];
/** Without lights the ones that change lights are left out (they would only say there is nothing to change). */
function wizardMore(haveLights) {
  return haveLights ? WIZ_MORE : WIZ_MORE.filter(([where]) => where.startsWith("setup:"));
}
/** The six looks to try: calm ones, colorful ones and one that moves to the music, in the order of your list. One you
 *  renamed or deleted is made up for by the next in the list. */
const WIZ_PRESETS = ["Rainbow", "Warm white", "Cozy", "Chill", "Cyberpunk", "Party"];
function wizardPresets(presets) {
  const picked = presets.filter(p => WIZ_PRESETS.includes(p.name));
  for (const p of presets) if (picked.length < WIZ_PRESETS.length && !picked.includes(p) && !p.off) picked.push(p);
  return presets.filter(p => picked.includes(p));
}
const WIZ_PLACES = [["left", "Left"], ["middle", "Middle"], ["right", "Right"], ["back", "Back wall"]];
/** Which of the four places a light's place on the stage is nearest to (a single bulb: by its middle). */
function wizardPlace(s, type) {
  if (s.layer === "back") return "back";
  const w = type === "bulb" ? 0.07 : Math.abs(s.end - s.start);
  if (w > 0.9) return "middle";              // (it spans the whole front)
  const at = (type === "bulb" ? (s.start + s.end) / 2 - w / 2 : Math.min(s.start, s.end)) / (1 - w);
  return at < 0.25 ? "left" : at > 0.75 ? "right" : "middle";
}
/** The place to write for one of the four: the light keeps its width and its direction. One that spans the whole front is
 *  made narrower to go left or right. */
function wizardSpan(s, type, place, width) {
  if (place === "back") return [0, 1, "back"];
  let w = type === "bulb" ? 0.07 : width;
  if (w > 0.9 && place !== "middle") w = 0.5;
  const a = place === "left" ? 0 : place === "right" ? 1 - w : (1 - w) / 2;
  return s.start > s.end ? [a + w, a, "front"] : [a, a + w, "front"];
}
/** The four places as buttons (the welcome tour and a light's row in Setup); `put` runs on a click. paintPlace() marks the one it is at. */
function placeButtons(d, put) {
  return WIZ_PLACES.map(([place, text]) => h("button", { type: "button", text, "data-key": `place:${d.id}:${place}`,
    "aria-label": `${d.name}: ${text}`, onclick: () => put(place) }));
}
function paintPlace(buttons, d) {
  const chosen = wizardPlace(stageOf(d), fixtureType(d));
  buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(WIZ_PLACES[i][0] === chosen)));
}
/** A click on a place. The place the light had when you first changed it here (`before`) gives exactly that back. */
function wizardPut(id, place, before = S.wiz.was) {
  const d = byId(id);
  if (!d) return;
  const s = stageOf(d), type = fixtureType(d), now = wizardPlace(s, type);
  if (place === now) return;                 // (the chosen one: nothing is written)
  const was = before[id] || (before[id] = { place: now, span: s.custom ? [s.start, s.end, s.layer] : null,
    width: s.layer === "back" ? 0.34 : Math.abs(s.end - s.start) });      // (0.34: what a light pulled off the wall gets on the stage)
  setStage(id, place === was.place ? was.span : wizardSpan(s, type, place, was.width));
}
S.wiz = { open: false, step: 0, sig: "", paint: [], was: {} };

function openWizard() {
  S.wiz.open = true;
  S.wiz.step = 0;
  S.wiz.sig = "";
  S.wiz.was = {};
  S.wiz.from = document.activeElement;       // (it gets the focus back when the tour closes)
  $("#wizard").hidden = false;
  call("search");
  renderWizard(true);
  $("#wizard-next").focus();
}

async function finishWizard() {
  S.wiz.open = false;
  $("#wizard").hidden = true;
  const back = S.wiz.from;
  S.wiz.from = null;
  if (back && back.isConnected && back !== document.body && typeof back.focus === "function") back.focus();
  await call("set_setting", "setup_done", true);
  refresh(true);
}

/** Next and Back: the new step from its top, with the focus on its heading. */
function wizardGo(step) {
  S.wiz.step = step;
  renderWizard(true);
  $("#wizard-body").scrollTop = 0;
  const title = $("#wizard-title");
  if (title) title.focus({ preventScroll: true });
}

function wizardHeading(text) {
  // (nothing before it takes the focus: Shift+Tab goes to the last button, not out of the dialog)
  return h("h2", { id: "wizard-title", tabindex: "-1", "data-key": "title", text,
    onkeydown: e => { if (e.key === "Tab" && e.shiftKey) { e.preventDefault(); $("#wizard-next").focus(); } } });
}

/** One line for a light: its dot, its name and what it is, and what you can do with it on the right. */
function wizardRow(d, ...tools) {
  const dot = h("span", { role: "img" });
  S.wiz.paint.push(() => {
    const now = byId(d.id) || d;
    const word = now.paired === false ? "Needs pairing" : !now.online ? "Not connected" : now.state.on ? "On" : "Off";
    const lit = word === "On";
    dot.className = "dev-dot" + (lit ? " is-on" : word === "Needs pairing" ? " is-warn" : "");
    dot.style.background = lit ? fillFor(now) : "";
    dot.setAttribute("aria-label", word);
    dot.title = word;
  });
  return h("li", { class: "found-item" }, dot,
    h("span", { class: "found-text" }, h("span", { class: "found-name", text: d.name, title: d.name }),
      h("span", { class: "found-kind", text: kindTitle(d) })),
    tools);
}

function wizardFind(d) {
  return h("button", { class: "btn btn-sm", type: "button", text: "Find", disabled: !d.online, "data-key": "find:" + d.id,
    title: "Flash this light for a few seconds so you can see which one it is",
    "aria-label": `Find ${d.name}: flash it for a few seconds`, onclick: () => findLight(d) });
}

/** OpenRGB isn't running: one row under the list, with what installBlock draws while it isn't installed, else Start. */
function wizardPcRow(o) {
  const skip = "No RGB in your PC? Just press Next.";
  const block = h("div", {}, installBlock(o),
    o.path && !installNeeded(o).needed ? h("button", { class: "btn btn-primary", type: "button", text: "Start OpenRGB",
      onclick: async () => { if (await callDone("openrgb_restart", false)) toast("Starting OpenRGB"); } }) : null);
  const button = block.querySelector("button");
  if (button) button.setAttribute("data-key", "openrgb");
  return h("div", { class: "wizard-pc" },
    h("div", { class: "found-text" }, h("strong", { text: "Lights inside your PC" }),
      h("span", { class: "hint", text: o.path ? `${(o.message || "OpenRGB isn't running yet.").replace(/[^.…!?]$/, "$&.")} ${skip}` : skip })),
    block);
}

function wizardLights(devs) {
  const hubs = (S.data.hubs || []).filter(x => x.paired === false && !devs.some(d => d.id === x.id));
  const brands = (S.data.drivers || []).map(x => x.title.replace(/ \(.*\)$/, ""));
  const groups = [["In your PC", devs.filter(d => d.group === "pc")], ["In your room", devs.filter(d => d.group !== "pc")]];
  const pair = (target, name) => h("button", { class: "btn btn-sm btn-primary", type: "button", text: "Pair", "aria-label": `Pair ${name}`,
    "data-key": "find:" + target.id, onclick: () => openPairDialog(target) });
  const hubRows = hubs.map(x => {
    const name = x.name || ((S.data.drivers || []).find(y => y.kind === x.kind) || {}).title || x.kind;
    return h("li", { class: "found-item" }, h("span", { class: "dev-dot is-warn", role: "img", "aria-label": "Needs pairing", title: "Needs pairing" }),
      h("span", { class: "found-text" }, h("span", { class: "found-name", text: name, title: name }),
        h("span", { class: "found-kind", text: "Its lights show up once it is paired" })),
      pair(x, name));
  });
  return [
    wizardHeading("Welcome to Glowstage"),
    h("p", { class: "hint", text: devs.length ? "These are your lights. Find flashes one, so you know which it is."
      : "Glowstage is looking for lights on your network and in your PC." }),
    groups.map(([title, list]) => {
      const rows = [...(title === "In your room" ? hubRows : []),
        ...list.map(d => wizardRow(d, d.paired === false ? pair(d, d.name) : wizardFind(d)))];
      return rows.length ? [h("h3", { class: "wizard-group", text: title }), h("ul", { class: "found-list", "aria-label": title }, rows)] : null;
    }),
    h("div", { class: "scanning", role: "status", text: devs.length ? "Still looking…" : "Looking for lights… this can take a minute." }),
    devs.length ? null : h("div", { class: "wizard-none" },
      h("p", { class: "hint", text: "Nothing yet? Check that your lights are on and on the same Wi-Fi or network as this PC." }),
      h("button", { class: "btn", type: "button", text: "Add by address", "data-key": "address",
        onclick: async () => { await finishWizard(); addByAddress(); } })),
    S.data.openrgb.status === "connected" ? null : wizardPcRow(S.data.openrgb),
    moreInfo("wizard-brands",
      `Works with ${brands.join(", ")}, and the RGB in your PC through OpenRGB.`,
      "A light that doesn't show up can be added by its IP address in Setup."),
  ];
}

function wizardPlaces(devs) {
  const title = wizardHeading("Where are they?");
  if (!devs.length) return [title, h("p", { class: "hint", text: "Once a light is found, you say here where it is in your room." })];
  const rows = devs.map(d => {
    const buttons = placeButtons(d, place => { wizardPut(d.id, place); renderWizard(); });
    S.wiz.paint.push(() => paintPlace(buttons, byId(d.id) || d));
    return wizardRow(d, wizardFind(d), h("div", { class: "seg", role: "group", "aria-label": `Where ${d.name} is` }, buttons));
  });
  return [
    title,
    h("p", { class: "hint", text: "As seen from your chair. Glowstage made a first guess: fix any that are off." }),
    h("ul", { class: "found-list", "aria-label": "Your lights" }, rows),
    h("div", { class: "wizard-none" }, h("button", { class: "btn btn-quiet", type: "button", text: "Arrange on the stage", "data-key": "arrange",
      onclick: async () => { await finishWizard(); go("show"); S.arrange = true; renderStage(); } })),
    moreInfo("wizard-stage",
      "The light show runs chases from left to right across the lights in front of you, and lights the wall behind you as one wash.",
      "Arrange on the stage lets you drag each light to the exact spot."),
  ];
}

function wizardTile(p) {
  const on = h("span", { class: "preset-on", text: "On" });
  const button = h("button", { class: "preset-main", type: "button", "data-key": "preset:" + p.name,
    "aria-label": p.name + (isMusicPreset(p) ? ", moves to the music" : ""), onclick: () => applyPreset(p) },
    h("span", { class: "preset-art", style: `background:${presetArt(p)}` }), on,
    h("span", { class: "preset-name", text: p.name }),
    isMusicPreset(p) ? h("span", { class: "preset-kind", title: "Moves to the music" }, icon("music")) : null);
  const tile = h("div", { class: "preset" }, button);
  S.wiz.paint.push(() => {
    const active = S.data.activePreset === p.name && !runningShow().length;
    tile.classList.toggle("is-active", active);
    on.hidden = !active;
    button.setAttribute("aria-pressed", String(active));
  });
  return tile;
}

function wizardLook(devs) {
  const title = wizardHeading("First look");
  const more = h("p", { class: "wizard-more" }, h("span", { text: "More to discover:" }),
    wizardMore(devs.length > 0).map(([where, text]) => h("button", { class: "link-btn", type: "button", text, "data-key": "more:" + where,
      onclick: async () => { await finishWizard(); showNew(where); } })));
  const again = h("p", { class: "hint", text: "Open this tour again from Setup, under App." });
  if (!devs.length) return [title, h("p", { class: "hint", text: "Once a light is found, you can try presets and the light show here." }), more, again];
  const show = h("button", { class: "btn btn-show", type: "button", "data-key": "show", onclick: () => toggleShow() });
  S.wiz.paint.push(() => setText(show, runningShow().length ? "Stop the light show" : "Start the light show"));
  return [
    title,
    h("p", { class: "hint", text: "Pick one and look around: your room changes right away. Music looks follow what this PC plays." }),
    h("div", { class: "preset-grid" }, wizardPresets(S.data.presets || []).map(wizardTile)),
    h("div", { class: "wizard-none" }, show),
    more, again,
  ];
}

function renderWizard(force = false) {
  if (!S.wiz.open || !S.data) return;
  const step = S.wiz.step;
  const devs = visible();
  const sig = JSON.stringify([step, devs.map(d => [d.id, d.name, d.kind, d.group, d.online, d.paired]),
    step === 0 ? [S.data.openrgb, (S.data.hubs || []).map(x => [x.id, x.name, x.paired])] : null,
    step === 2 ? wizardPresets(S.data.presets || []) : null]);
  if (force || sig !== S.wiz.sig) {
    S.wiz.sig = sig;
    fill($("#wizard-steps"), ...WIZ_STEPS.map((t, i) =>
      h("li", { class: i < step ? "is-done" : i === step ? "is-current" : "", text: t, "aria-current": i === step ? "step" : null })));
    $("#wizard-back").hidden = step === 0;
    $("#wizard-next").textContent = step === WIZ_STEPS.length - 1 ? "Done" : "Next";
    $("#wizard-skip").hidden = step === WIZ_STEPS.length - 1;

    const body = $("#wizard-body"), top = body.scrollTop;
    const had = body.contains(document.activeElement) ? document.activeElement.getAttribute("data-key") : null;
    S.wiz.paint = [];
    fill(body, [wizardLights, wizardPlaces, wizardLook][step](devs));
    const summary = body.querySelector("summary");
    if (summary) summary.setAttribute("data-key", "info");
    body.scrollTop = top;
    if (had !== null) {             // (the list was built again under the focus: back on the same control, or the heading)
      const at = [...body.querySelectorAll("[data-key]")].find(el => el.getAttribute("data-key") === had && !el.disabled);
      (at || $("#wizard-title")).focus({ preventScroll: true });
    }
  }
  S.wiz.paint.forEach(f => f());
}

function bindSetup() {
  $("#wizard-skip").addEventListener("click", finishWizard);
  $("#wizard-back").addEventListener("click", () => wizardGo(Math.max(0, S.wiz.step - 1)));
  $("#wizard-next").addEventListener("click", () => {
    if (S.wiz.step >= WIZ_STEPS.length - 1) return finishWizard();
    wizardGo(S.wiz.step + 1);
  });
}
