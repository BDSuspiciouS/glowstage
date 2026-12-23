"use strict";
/* Sample backend so the phone page (phone.html) can be previewed in a plain browser. Not used by the app.
   Open phone.html from a static server (python -m http.server --directory glowstage/ui) with ?mock in the address.
   The page loads this file only when the address has ?mock and no key (?k=): the real page always has the key,
   and remote.py never serves this file. Flags go in the address (?mock&countdown):
     countdown      two countdowns that run (Tea and Pizza)
     countdownring  Tea rings (it is done) and Pizza runs
     colorblind     "Color-blind friendly signals" is on: orange instead of red
     offline        the PC can't be reached (the banner, and the page keeps trying)
     oldlink        the link doesn't work any more (the PC says 403)
     paused         the automatic looks are paused (the line at the top, with Resume)
     night          the night limit holds the lights back (the line at the top, with Not tonight)
     idledim        the PC's lights are dimmed for being idle (the line at the top, with Bring them back)
     next           a schedule is due within 2 hours (Skip the next one, then Undo skip)
     drops          a light keeps dropping off (a line, advice is on the PC)
     busy           you are busy until half an hour from now (the Busy button is on); busy=call: because you're on a call; busy=nolight: no light is chosen for it
     internet       the PC's internet is down (a line)
     rain           rain is on the way (a line)
     soundproblem   Sound alerts is on, but the microphone isn't there
     focus          the focus timer runs
     breathe        a breathing exercise runs
     sleep          the sleep timer runs
   Every action changes the sample state, so tapping around works (lights, groups, presets, Undo and Redo, timers). */
(() => {
  const has = name => new RegExp(`[?&]${name}(&|=|$)`).test(location.search);
  const FLAGS = { offline: has("offline"), oldlink: has("oldlink"), colorblind: has("colorblind"), paused: has("paused"),
    night: has("night"), soundproblem: has("soundproblem"),
    idledim: has("idledim"), next: has("next"), drops: has("drops"), internet: has("internet"), rain: has("rain") };
  const now = () => Date.now() / 1000;
  const clockText = sec => {
    const n = Math.max(0, Math.ceil(sec)), hrs = Math.floor(n / 3600), min = Math.floor(n % 3600 / 60), se = n % 60;
    return hrs ? `${hrs}:${String(min).padStart(2, "0")}:${String(se).padStart(2, "0")}` : `${min}:${String(se).padStart(2, "0")}`;
  };
  const hhmm = at => new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

  // ---- the lights: five in the PC, seven in the room (one doesn't answer, one is left alone) ----
  const light = (id, name, group, color, o = {}) => ({ id, name, group, on: true, brightness: 80, color, effect: "", online: true, locked: false, ...o });
  const lights = [
    light("kb", "Keyboard", "pc", "#7c4dff"), light("mouse", "Mouse", "pc", "#7c4dff", { brightness: 60 }),
    light("fans", "Case fans", "pc", "#00c8ff"), light("ram", "Memory", "pc", "#ff00c8", { on: false }),
    light("gpu", "Graphics card", "pc", "#00e05a", { brightness: 90 }),
    light("desk", "Desk strip", "room", "#ffb46b", { brightness: 70 }), light("shelf", "Shelf", "room", "#ff7a00", { brightness: 45 }),
    light("bed", "Bed lamp", "room", "#ffb46b", { on: false, brightness: 30 }), light("tv", "TV backlight", "room", "#1f4bff", { brightness: 55 }),
    light("corner", "Corner lamp", "room", "#f2f5ff", { locked: true, brightness: 100 }),
    light("hall", "Hallway", "room", "#ffb46b", { online: false }), light("window", "Window", "room", "#ff5c8a", { brightness: 65 }),
  ];
  const mine = [{ name: "Desk", ids: ["kb", "mouse", "desk"] }, { name: "Bedroom", ids: ["bed", "window"] }];
  const byId = id => lights.find(l => l.id === id);

  const presets = [
    { name: "Warm evening", effects: [], colors: ["#ffb46b", "#ff7a00"], off: false },
    { name: "Movie night", effects: [], colors: ["#1f4bff", "#7c3dff", "#00c8ff"], off: false },
    { name: "Focus", effects: [], colors: ["#f2f5ff", "#00c8ff"], off: false },
    { name: "Party", effects: ["music_party"], colors: [], off: false },
    { name: "Northern lights", effects: ["aurora"], colors: [], off: false },
    { name: "Reading", effects: [], colors: ["#ffe6cc"], off: false },
    { name: "Lights out", effects: [], colors: [], off: true },
    { name: "Cream", effects: [], colors: ["#fff4d6"], off: false },
    { name: "Daylight white", effects: [], colors: ["#ffffff"], off: false },
    { name: "Sunrise", effects: [], colors: ["#ff8a3a", "#ffd25a"], off: false },
    { name: "Ocean calm", effects: ["ocean"], colors: [], off: false },
    { name: "Fireside", effects: ["fire"], colors: [], off: false },
    { name: "Rainbow", effects: ["rainbow"], colors: [], off: false },
    { name: "Screen match", effects: ["screen"], colors: [], off: false },
    { name: "Candlelight", effects: ["candle"], colors: ["#ffbe3c"], off: false },
    { name: "Forest", effects: [], colors: ["#00e05a", "#0b5d3b"], off: false },
    { name: "Late night", effects: [], colors: ["#3c0c60"], off: false },
    { name: "Deep work", effects: [], colors: ["#cfe4ff"], off: false },
    { name: "Music show", effects: ["music_show"], colors: [], off: false },
    { name: "Music ripple", effects: ["music_ripple"], colors: [], off: false },
  ];
  // (the ones you saved yourself: Glowstage says which, as "yours")
  const saved = ["Movie night", "Late night", "Deep work"];
  for (const p of presets) p.yours = saved.includes(p.name);
  const looks = [["rainbow", "Rainbow wave", ["#ff3b5c", "#ffb03b", "#3bff8a", "#3bc8ff", "#8a5bff"]], ["wave", "Color wave", ["#00e5ff", "#7c4dff", "#ff3bd2"]],
    ["gradient", "Gradient", ["#7c4dff", "#00e5ff"]], ["breathing", "Breathing", ["#7c4dff", "#1d1530"]], ["aurora", "Aurora", ["#2bff9a", "#2bd3ff", "#8a4bff"]],
    ["ocean", "Ocean", ["#001255", "#0046a0", "#0096a5"]], ["fire", "Fire", ["#ffd25a", "#ff5a00", "#8a1500"]], ["candle", "Candle", ["#ffbe3c", "#eb6406", "#3c0c00"]],
    ["sunset", "Sunset", ["#e84604", "#ee388a", "#3e2ed0"]], ["snow", "Snowfall", ["#07103a", "#4a6aa8", "#e6f0ff"]], ["daylight", "Follow the sun", ["#ffe6cc", "#ff8a3a", "#ffc27a"]],
    ["screen", "Screen sync", ["#3a6bff", "#ff8a3a", "#2bd3c4"]]];
  const patterns = [{ id: "calm", name: "Calm" }, { id: "box", name: "Box" }, { id: "478", name: "4-7-8" }];

  // ---- everything else the page shows ----
  const S = {
    active: "Warm evening", show: false,
    recent: ["Warm evening", "Music show", "Cream", "Movie night"],      // (the presets used last, newest first)
    focus: has("focus") ? { phase: "work", round: 1, work: 25, rest: 5, rounds: 4, since: now() - 7 * 60 } : null,
    focusLast: { work: 25, rest: 5, rounds: 4 },
    breathe: has("breathe") ? { pattern: "calm", minutes: 3, until: now() + 140 } : null, breatheLast: { pattern: "calm", minutes: 3 },
    sleep: has("sleep") ? { until: now() + 25 * 60 } : null,
    sound: { on: false, last: "Doorbell, 21:04" },
    busy: { said: has("busy") && !/[?&]busy=call/.test(location.search) ? "busy" : "", until: now() + 30 * 60, call: /[?&]busy=call/.test(location.search), light: !/[?&]busy=nolight/.test(location.search) },
    paused: FLAGS.paused ? now() + 45 * 60 : 0, night: FLAGS.night, idledim: FLAGS.idledim, skipped: false,
    countdowns: [], serial: 0,
    changes: [{ what: "Discord wants your attention", by: "Program flash", at: now() - 12 * 60, kind: "pulse", lights: ["Desk strip"] },
      { what: "Preset Warm evening", by: "Schedule", at: now() - 50 * 60 }, { what: "Internet is down: showing it on Desk strip", by: "Internet watch", at: now() - 2 * 3600, kind: "signal", lights: ["Desk strip"] }, { what: "Brightness 80%", by: "Phone", at: now() - 3 * 3600 }, { what: "Sunset look", by: "Hotkey", at: now() - 5 * 3600 }],
    undo: [], redo: [],
  };
  if (has("countdown") || has("countdownring")) {
    const add = (label, minutes, end, ringSince) => S.countdowns.push({ id: ++S.serial, label, minutes, end, ringSince: ringSince || null });
    if (has("countdownring")) add("Tea", 5, now() - 20, now() - 20);
    else add("Tea", 5, now() + 252);
    add("Pizza", 12, now() + 11 * 60 + 40);
  }

  // ---- what the PC says ----
  const group = key => lights.filter(l => key === "pc" || key === "room" ? l.group === key
    : (mine.find(g => "g:" + g.name === key) || { ids: [] }).ids.includes(l.id));
  const free = () => lights.filter(l => l.online && !l.locked);
  const average = list => list.length ? Math.round(list.reduce((a, l) => a + l.brightness, 0) / list.length) : 0;
  const current = on => {
    const colors = new Set(on.filter(l => !l.effect).map(l => l.color.toLowerCase())), fx = new Set(on.filter(l => l.effect).map(l => l.effect));
    const solid = colors.size === 1 && on.every(l => !l.effect), moving = fx.size === 1 && on.every(l => l.effect);
    return { color: solid ? [...colors][0] : "", effect: moving ? [...fx][0] : "" };
  };
  const countdownState = () => {
    const t = now();
    for (const c of S.countdowns) if (c.ringSince === null && c.end <= t) c.ringSince = c.end;     // (time is up: it rings)
    S.countdowns = S.countdowns.filter(c => c.ringSince === null || t - c.ringSince < 600);       // (for 10 minutes, then it is gone)
    const items = S.countdowns.map(c => {
      const ringing = c.ringSince !== null, left = ringing ? 0 : Math.max(0, Math.ceil(c.end - t)), name = c.label || `${c.minutes} min`;
      return { id: c.id, label: c.label, name, minutes: c.minutes, state: ringing ? "ringing" : "running", left, at: ringing ? t : c.end, clock: clockText(left),
        text: ringing ? `${name} is done` : `${name}: ${clockText(left)} left` };
    });
    return { items, choices: [3, 5, 10, 15, 30], ringing: items.some(i => i.state === "ringing"), full: items.length >= 3 };
  };
  const focusState = () => {
    const f = S.focus, last = S.focusLast;
    const line = `${last.work} min of work, ${last.rest} min breaks, ${last.rounds} round${last.rounds === 1 ? "" : "s"}`;
    if (!f) return { phase: "", label: "", text: "", last: line };
    const span = (f.phase === "work" ? f.work : f.rest) * 60, left = Math.max(0, span - (now() - f.since));
    const min = Math.max(1, Math.ceil(left / 60));       // (the words the PC uses: focus.py)
    return { phase: f.phase, label: f.phase === "work" ? `Focus · ${min} min left · round ${f.round} of ${f.rounds}` : `Break · ${min} min left`,
      text: f.phase === "work" ? `Then a break of ${f.rest} minutes.` : "Your lights go back to your work light when it's over.", last: line };
  };
  const breatheState = () => {
    const b = S.breathe, last = S.breatheLast, p = patterns.find(x => x.id === last.pattern);
    const base = { last: `${p.name}, ${last.minutes} minute${last.minutes === 1 ? "" : "s"}`, patterns, lengths: [1, 3, 5, 10], minutes: last.minutes };
    if (!b) return { phase: "", label: "", text: "", ...base };
    const left = b.until - now();
    if (left <= 0) {
      if (left < -8) { S.breathe = null; return { phase: "", label: "", text: "", ...base }; }
      return { phase: "done", label: "Done", text: "Your lights are back as they were.", ...base };
    }
    const q = (now() * 0.25) % 2 < 1;
    return { phase: q ? "in" : "out", label: `${patterns.find(x => x.id === b.pattern).name}: breathe ${q ? "in" : "out"}`, text: `${clockText(left)} left`, ...base };
  };
  const notes = () => {
    const out = [];
    if (S.night) out.push({ id: "night", text: "Night limit: lights at most 30% until 06:30", action: "Not tonight" });
    if (S.paused && S.paused > now()) out.push({ id: "paused", text: `Automatic looks paused until ${hhmm(S.paused)}`, action: "Resume" });
    if (FLAGS.idledim && S.idledim) out.push({ id: "idledim", text: "The PC's lights are dimmed: nobody at the keys for 10 minutes", action: "Bring them back" });
    if (FLAGS.next) {
      const entry = { time: "23:00", days: [0, 1, 2, 3, 4, 5, 6], action: "preset:Late night", enabled: true };
      out.push(S.skipped ? { id: "unskip", text: "Skipping Late night at 23:00", action: "Undo skip", index: 0, entry }
        : { id: "skip", text: "Late night at 23:00", action: "Skip the next one", index: 0, entry });
    }
    if (FLAGS.drops) out.push({ id: "drops", text: "Desk strip keeps dropping off (7 times today). Advice in Glowstage on the PC", action: "" });
    if (FLAGS.internet) out.push({ id: "internet", text: "The PC's internet is down (2 minutes)", action: "" });
    if (FLAGS.rain) out.push({ id: "rain", text: "Rain expected around 17:45", action: "" });
    return out.slice(0, 4);
  };
  const busyState = () => {
    const b = S.busy, kind = !b.light ? "" : b.said === "busy" ? "busy" : b.said === "free" ? "free" : b.call && b.said === "" ? "busy" : "";
    const source = kind === "busy" ? (b.said === "busy" ? "you" : "call") : kind === "free" ? "you" : "";
    const until = kind === "busy" && source === "you" && b.until ? b.until : 0;
    return { on: b.light, light: b.light ? "desk" : "", state: kind, source, until, call: b.call, free: false,
      text: kind === "free" ? "Free" : kind === "busy" ? (source === "call" ? "Busy: on a call" : until ? `Busy until ${hhmm(until)}` : "Busy") : "", shown: kind === "busy" };
  };
  const state = () => {
    if (S.sleep && S.sleep.until <= now()) { lights.forEach(l => { if (l.online) l.on = false; }); S.sleep = null; }
    if (S.paused && S.paused <= now()) S.paused = 0;
    const online = lights.filter(l => l.online), on = online.filter(l => l.on), fr = free().filter(l => l.on);
    const groups = [["pc", "PC"], ["room", "Room"], ...mine.map(g => ["g:" + g.name, g.name])].map(([key, name]) => {
      const lit = group(key).filter(l => l.on && l.online && !l.locked);
      return { key, name, on: lit.length > 0, brightness: average(lit) };
    });
    const real = S.changes.find(c => !c.kind), newest = S.changes[0];
    const last = !real || (newest !== real && now() - newest.at < 60) ? newest : real;     // (what the PC says: the last real change, or a pulse that just happened)
    return { on: on.length, count: online.length, free: fr.length, brightness: average(fr), groups,
      lights: lights.map(l => ({ id: l.id, name: l.name, group: l.group, on: l.on, brightness: l.brightness, color: l.color, online: l.online, locked: l.locked })),
      presets, recent: S.recent.filter(n => presets.some(p => p.name === n)), active: S.active, show: S.show, current: current(fr),
      looks: looks.map(([id, name, colors]) => ({ id, name, colors })),
      focus: focusState(), breathe: breatheState(), countdown: countdownState(),
      sound: { on: S.sound.on, last: S.sound.last, problem: S.sound.on && FLAGS.soundproblem ? "The microphone isn't there" : "" },
      busy: busyState(),
      sleep: S.sleep ? { until: S.sleep.until } : null, canUndo: S.undo.length > 0, canRedo: S.redo.length > 0,
      lastChange: last ? { what: last.what, by: last.by, at: last.at, ...(last.kind ? { kind: last.kind, lights: last.lights } : {}) } : null, notes: notes(), now: now(), colorblind: FLAGS.colorblind };
  };

  // ---- what a tap does ----
  const snapshot = () => JSON.stringify({ lights: lights.map(l => [l.id, l.on, l.brightness, l.color, l.effect]), active: S.active, show: S.show });
  const restore = text => {
    const s = JSON.parse(text);
    for (const [id, on, brightness, color, effect] of s.lights) Object.assign(byId(id), { on, brightness, color, effect });
    S.active = s.active; S.show = s.show;
  };
  /** Remember how it was (for Undo) and write the change in the list of "Why did my lights change?". */
  const remember = what => {
    S.undo.push({ what, before: snapshot() });
    if (S.undo.length > 10) S.undo.shift();
    S.redo = [];
    note(what);
  };
  const note = (what, kind) => { S.changes.unshift({ what, by: "Phone", at: now(), ...(kind ? { kind, lights: ["Every light"] } : {}) }); S.changes.length = Math.min(S.changes.length, 30); };
  const fail = text => { const e = new Error(text); e.refused = true; throw e; };
  const whole = v => typeof v === "number" && Number.isInteger(v) ? v : null;
  const lightOf = id => byId(id) || fail("There's no such light");
  const lightsOf = key => { const g = group(String(key)); if (!g.length) fail("There's no such group"); return g; };
  const setAll = (list, fields) => list.forEach(l => { if (l.online) Object.assign(l, fields); });

  const actions = {
    power: r => { remember(r.on ? "All on" : "All off"); setAll(free(), { on: !!r.on }); S.show = false; },
    brightness: r => {
      const v = whole(r.value); if (v === null || v < 1 || v > 100) fail("Brightness goes from 1 to 100");
      remember(`Brightness ${v}%`); setAll(free().filter(l => l.on), { brightness: v });
    },
    color: r => { remember("Color"); setAll(free(), { on: true, color: String(r.color), effect: "" }); S.active = ""; S.show = false; },
    effect: r => {
      const look = looks.find(l => l[0] === r.effect) || fail("There's no such look");
      remember(`Look ${look[1]}`); setAll(free(), { on: true, effect: look[0] }); S.active = ""; S.show = false;
    },
    preset: r => {
      const p = presets.find(x => x.name === r.name) || fail("There's no such preset");
      remember(`Preset ${p.name}`);
      S.active = p.name; S.show = false;
      S.recent = [p.name, ...S.recent.filter(n => n !== p.name)].slice(0, 6);
      if (p.off) return setAll(free(), { on: false });
      setAll(free(), { on: true, color: p.colors[0] || "#7c4dff", effect: p.effects[0] && !p.effects[0].startsWith("music_") ? p.effects[0] : "" });
    },
    show: r => { if ("on" in r && !!r.on === S.show) return; remember("Light show"); S.show = !S.show; if (S.show) { setAll(free(), { on: true }); S.active = ""; } },
    group: r => { const g = lightsOf(r.group).filter(l => !l.locked); remember(`${r.on ? "On" : "Off"}: ${r.group}`); setAll(g, { on: !!r.on }); },
    group_brightness: r => {
      const v = whole(r.value); if (v === null || v < 1 || v > 100) fail("Brightness goes from 1 to 100");
      remember(`Brightness ${v}%`); setAll(lightsOf(r.group).filter(l => !l.locked && l.on), { brightness: v });
    },
    light: r => { const l = lightOf(r.id); remember(`${l.name} ${r.on ? "on" : "off"}`); l.on = !!r.on; },
    light_brightness: r => {
      const v = whole(r.value), l = lightOf(r.id); if (v === null || v < 1 || v > 100) fail("Brightness goes from 1 to 100");
      remember(`${l.name} brightness ${v}%`); l.brightness = v;
    },
    light_color: r => { const l = lightOf(r.id); remember(`${l.name} color`); Object.assign(l, { color: String(r.color), effect: "", on: true }); },
    undo: () => {
      const step = S.undo.pop() || fail("There's nothing to undo");
      S.redo.push({ what: step.what, before: snapshot() });
      restore(step.before); note(`Undo: ${step.what}`);
    },
    redo: () => {
      const step = S.redo.pop() || fail("There's nothing to redo");
      S.undo.push({ what: step.what, before: snapshot() });
      restore(step.before); note(`Redo: ${step.what}`);
    },
    findme: () => note("Find me: the lights pulsed", "pulse"),     // (a pulse: told in the list, nothing to undo)
    soundalerts: r => { S.sound.on = !!r.on; },
    busy: r => {       // (busy.py: busy for some minutes or until you say so, free, or one button for the two; it is no step of Undo)
      if (!["busy", "free", "toggle"].includes(r.action)) fail("Unknown busy action");
      if (!S.busy.light) fail("Choose a light for busy first (Setup, Automatic)");
      const busy = busyState().state === "busy";
      if (r.action === "free" || (r.action === "toggle" && busy)) { S.busy.said = "free"; return; }
      const m = r.minutes === undefined || r.minutes === null ? null : r.minutes;
      if (m !== null && (!Number.isInteger(m) || m < 1 || m > 480)) fail("Choose between 1 and 480 minutes");
      S.busy.said = "busy"; S.busy.until = m ? now() + m * 60 : 0;
    },
    pause: r => {
      if (!["hour", "tomorrow"].includes(r.for)) fail("Pause for an hour or until tomorrow");
      S.paused = r.for === "hour" ? now() + 3600 : now() + 10 * 3600;
    },
    note: r => {
      if (r.id === "night") S.night = false;
      else if (r.id === "paused") S.paused = 0;
      else if (r.id === "idledim") S.idledim = false;
      else if (r.id === "skip" || r.id === "unskip") {
        if (!r.entry || r.entry.time !== "23:00") fail("The schedule changed, so nothing was changed. Look at the list again.");
        S.skipped = r.id === "skip";
      }
      else fail("There's nothing to do for that");
    },
    sleep: r => {
      const m = whole(r.minutes || 0); if (m === null || m < 0 || m > 1440) fail("Minutes must be a number");
      S.sleep = m ? { until: now() + m * 60 } : null;
    },
    save: r => {
      const name = typeof r.name === "string" ? r.name.trim() : ""; if (!name) fail("Give the preset a name");
      if (name.length > 40) fail("That name is too long");
      const colors = [...new Set(free().filter(l => l.on).map(l => l.color))].slice(0, 3);
      const found = presets.find(p => p.name === name);
      if (found) Object.assign(found, { colors, effects: [], off: false, yours: true }); else presets.push({ name, effects: [], colors, off: false, yours: true });
      S.active = name; note(`Saved preset ${name}`);
    },
    focus: r => {
      if (r.action === "start") { S.focus = { phase: "work", round: 1, work: S.focusLast.work, rest: S.focusLast.rest, rounds: S.focusLast.rounds, since: now() }; return; }
      if (!S.focus) fail("The focus timer isn't running");
      if (r.action === "stop") { S.focus = null; return; }
      if (r.action !== "skip") fail("Unknown focus action");
      const f = S.focus;
      if (f.phase === "work") { f.phase = "rest"; f.since = now(); }
      else if (f.round >= f.rounds) S.focus = null;
      else { f.phase = "work"; f.round++; f.since = now(); }
    },
    breathe: r => {
      if (r.action === "stop") { S.breathe = null; return; }
      if (r.action !== "start") fail("Unknown breathing action");
      const pattern = patterns.find(p => p.id === r.pattern) || fail("There's no such pattern"), m = whole(r.minutes);
      if (![1, 3, 5, 10].includes(m)) fail("Choose 1, 3, 5 or 10 minutes");
      S.breathe = { pattern: pattern.id, minutes: m, until: now() + m * 60 }; S.breatheLast = { pattern: pattern.id, minutes: m };
    },
    countdown: r => {
      if (r.action === "start") {
        const m = whole(r.minutes), label = typeof r.label === "string" ? r.label.trim() : "";
        if (m === null || m < 1 || m > 180) fail("Choose between 1 and 180 minutes");
        if (label.length > 30) fail("The label can have 30 characters");
        if (S.countdowns.length >= 3) fail("3 countdowns are running already: stop one first");
        S.countdowns.push({ id: ++S.serial, label, minutes: m, end: now() + m * 60, ringSince: null }); return;
      }
      if (r.action !== "stop" && r.action !== "done") fail("Unknown countdown action");
      const id = r.id === undefined ? null : whole(r.id);
      if (r.id !== undefined && (id === null || !S.countdowns.some(c => c.id === id))) fail("There's no such countdown");
      S.countdowns = S.countdowns.filter(c => id !== null ? c.id !== id : r.action === "done" ? c.ringSince === null : false);
    },
  };

  // ---- fetch: the page's requests answer from here ----
  const delay = ms => new Promise(done => setTimeout(done, ms));
  const reply = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
  const realFetch = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (!/^\/api\//.test(url.pathname) || url.origin !== location.origin) return realFetch(input, init);
    await new Promise((done, stop) => {                                    // (a little wait, and the page's time limit works too)
      const signal = init.signal;
      if (signal && signal.aborted) return stop(new DOMException("Aborted", "AbortError"));
      const timer = setTimeout(done, 60 + Math.random() * 120);
      if (signal) signal.addEventListener("abort", () => { clearTimeout(timer); stop(new DOMException("Aborted", "AbortError")); });
    });
    if (FLAGS.offline) throw new TypeError("Failed to fetch");
    if (FLAGS.oldlink) return reply({ ok: false, error: "This link is no longer valid" }, 403);
    const method = String(init.method || "GET").toUpperCase();
    if (url.pathname === "/api/state" && method === "GET") return reply(state());
    if (url.pathname === "/api/changes" && method === "GET") return reply({ ok: true, changes: S.changes.map(c => ({ what: c.what, by: c.by, at: c.at, ...(c.kind ? { kind: c.kind, lights: c.lights } : {}) })) });
    if (url.pathname === "/api/picture" && method === "POST") {
      const colors = ["#ff8a3a", "#7c3dff", "#2bd3c4", "#ffd25a", "#1f4bff"];
      remember("Photo colors");
      setAll(free(), { on: true, color: colors[0], effect: "" }); S.active = "";
      return reply({ ok: true, colors, state: state() });
    }
    if (url.pathname === "/api/do" && method === "POST") {
      try {
        const req = JSON.parse(init.body || "{}"), act = actions[req.do];
        if (!act) fail("That isn't something the remote asks");
        act(req);
      } catch (e) {
        return reply({ ok: false, error: e && e.refused ? e.message : "That didn't work" }, 400);
      }
      return reply({ ok: true, state: state() });
    }
    return reply({}, 404);
  };
})();
