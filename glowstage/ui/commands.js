"use strict";

/* Ctrl+K understands what you type: "desk red", "storm", "dim", "sleep 45", "pause 1h".
   Plain functions, no page and no DOM, so they can be tested with Node (tests/test_commands.py).

   Commands.parse(text, ctx) -> [{ label, action }], at most three, best first. Nothing when the text
   doesn't read clearly as an instruction (then the search shows only its normal matches).

   ctx is what the search knows right now:
     presets  [name]                      lights  [{ id, name, group: "pc" | "room" }]
     groups   [{ name }]  (your groups)   effects [{ id, name, group }]
     showOn   the light show is running
     focus    { work: [..], rest: [..], lastWork, lastRest }  (the minutes the focus timer offers)
     now      the clock for "at 21:00 ...": a Date, or local text like "2026-12-01T21:07:40" (the computer's clock when missing)

   An action is a plain description the window carries out:
     { type: "color", target, hex | kelvin }      { type: "brightness", target, value }
     { type: "relative", target, delta }          { type: "power", target, on }
     { type: "effect", target, effect }           { type: "show", want: "toggle" | "on" | "off" }
     { type: "sleep", minutes }   { type: "sleepStop" }   { type: "focus", work, rest | null }   { type: "focusStop" }
     { type: "countdown", minutes: 1..180, label }   { type: "countdownStop" }   (the kitchen timer: "countdown 10 tea", "done")
     { type: "breathe", pattern: "calm" | "box" | "478" | null, minutes: 1 | 3 | 5 | 10 | null }   { type: "breatheStop" }
     { type: "pause", minutes: 60 | 180 | "tomorrow" }    { type: "resume" }    { type: "nextPreset" }   ("next preset")
     { type: "busy", minutes: null | 1..480 }   { type: "free" }   (the busy light: "busy", "busy 45", "free")
     { type: "later", when: "2026-12-01T21:00", schedule: "preset:Cozy", lights: "all", done }   (a once schedule entry: "at 21:00 cozy", "in 20 min off"; or { problem }, a refusal to show)
   target: { kind: "every" } (the lights that are on) | { kind: "group", name } | { kind: "light", id }
           | { kind: "scope", scope: "pc" | "room" } */
const Commands = (() => {
  const MAX = 3;

  /* ---------- words ---------- */

  /** Lower case, no accents or apostrophes, numbers and units apart ("45min" -> "45", "min"), "%" as "percent". */
  function words(text) {
    const s = String(text == null ? "" : text).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
      .replace(/['’]/g, "").replace(/%/g, " percent ").replace(/(\d)([a-z])/g, "$1 $2").replace(/([a-z])(\d)/g, "$1 $2");
    return s.match(/\d+(?:\.\d+)?|[a-z]+/g) || [];
  }

  /** "ff8800", "#ff8800", "#f80" as "#ff8800". Without the # a word like "facade" is not a color:
      it needs a digit, or doubled pairs ("ffeedd"). */
  function hexOf(raw) {
    const m = /^(#?)([0-9a-f]{3}|[0-9a-f]{6})$/.exec(raw);
    if (!m) return null;
    let h = m[2];
    if (!m[1]) {
      if (h.length !== 6 || /^\d+$/.test(h)) return null;
      if (!/\d/.test(h) && !/^([a-f])\1([a-f])\2([a-f])\3$/.test(h)) return null;
    }
    if (h.length === 3) h = [...h].map(c => c + c).join("");
    return "#" + h;
  }

  /** The words of what was typed; a hex color stays one word, "#rrggbb". */
  function tokenize(text) {
    const out = [];
    for (const raw of String(text == null ? "" : text).toLowerCase().split(/\s+/)) {
      if (!raw) continue;
      const hex = hexOf(raw.replace(/^[^#0-9a-f]+|[^0-9a-f]+$/g, ""));
      if (hex) out.push(hex);
      else if (raw[0] === "#") out.push("?" + raw);             // ("#12" is no color and no number: it reads as nothing)
      else out.push(...words(raw));
    }
    return out;
  }

  const FILLER = new Set(("set make turn switch put change the my please lights light all every everything to them it " +
    "for in at of with").split(" "));
  const STOP_VERBS = new Set(["stop", "cancel", "end", "clear", "disable", "remove", "abort", "quit"]);

  /* ---------- colors ---------- */

  const COLORS = {
    red: "#ff1a1a", orange: "#ff6a00", amber: "#ffb000", yellow: "#ffe600", lime: "#8cff00", green: "#00e05a",
    teal: "#00e0c0", cyan: "#00c8ff", blue: "#1f4bff", indigo: "#4b2cff", purple: "#9b30ff", violet: "#7c3dff",
    magenta: "#ff00c8", pink: "#ff5c8a", white: "#ffffff",
  };
  const WHITES = { "warm white": 2700, "cool white": 5500, candlelight: 2000, daylight: 6000 };
  const whiteName = k => k < 2600 ? "candlelight" : k < 3500 ? "warm white" : k < 4800 ? "neutral white" : k < 6000 ? "cool white" : "daylight";
  const COLOR_WORDS = new Set([...Object.keys(COLORS), "warm", "cool", "white", "candlelight", "daylight"]);

  const KEYWORDS = new Set([...FILLER, ...COLOR_WORDS, "on", "off", "max", "full", "maximum", "dim", "dimmer", "brighter", "darker",
    "brightness", "percent", "color", "colour", "effect", "look", "mode"]);

  /* ---------- how long ---------- */

  const UNIT = { min: 1, mins: 1, minute: 1, minutes: 1, m: 1, h: 60, hr: 60, hrs: 60, hour: 60, hours: 60 };

  /** "30", "45 min", "1h", "1.5 hours", "an hour", "half an hour", "1 hour 30 minutes": minutes, or null. */
  function duration(t) {
    t = t.filter(w => w !== "and");
    if (t[0] === "half") {
      const rest = t.slice(1).filter(w => w !== "an" && w !== "a" && w !== "of");
      return rest.length === 1 && UNIT[rest[0]] === 60 ? 30 : null;
    }
    let total = 0;
    for (let i = 0; i < t.length;) {
      const w = t[i];
      const n = w === "a" || w === "an" ? 1 : /^\d+(\.\d+)?$/.test(w) ? parseFloat(w) : NaN;
      if (isNaN(n)) return null;
      const unit = t[i + 1];
      if (unit !== undefined && UNIT[unit]) { total += n * UNIT[unit]; i += 2; }
      else if (i === t.length - 1 && i === 0 && w !== "a" && w !== "an") { total += n; i += 1; }   // (a bare number: minutes)
      else return null;
    }
    total = Math.round(total);
    return total >= 1 ? total : null;
  }

  const plural = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
  /** 45 -> "45 minutes", 60 -> "1 hour", 90 -> "1 hour 30 minutes". */
  function minutesText(m) {
    const h = Math.floor(m / 60), r = m % 60;
    return [h ? plural(h, "hour") : "", r ? plural(r, "minute") : ""].filter(Boolean).join(" ");
  }

  /* ---------- timers, pause, the show: no light is named ---------- */

  const ownTokens = (t, word) => t.filter(w => w !== word);

  /** "a" and "an" only where a unit follows ("an hour"): in "a sleep timer for 30" they are just words. */
  const dropArticles = list => list.filter((w, i) => !((w === "a" || w === "an") && !UNIT[list[i + 1]]));

  function sleepCommand(t) {
    if (!t.includes("sleep")) return null;
    const others = ownTokens(t, "sleep");
    if (others.some(w => STOP_VERBS.has(w) || w === "off")) {
      const left = dropArticles(others.filter(w => !STOP_VERBS.has(w) && w !== "off" && !FILLER.has(w) && w !== "timer"));
      return left.length ? null : [{ label: "Cancel the sleep timer", action: { type: "sleepStop" } }];
    }
    const left = dropArticles(others.filter(w => !FILLER.has(w) && !["timer", "start", "begin", "after", "me"].includes(w)));
    const m = duration(left);
    if (m === null || m > 240) return null;     // (the timer takes 1 minute to 4 hours)
    return [{ label: `Sleep timer: ${minutesText(m)}`, action: { type: "sleep", minutes: m } }];
  }

  function focusCommand(t, ctx) {
    if (!t.includes("focus")) return null;
    const choices = ctx.focus || {};
    const workChoices = choices.work || [15, 25, 45, 50], restChoices = choices.rest || [5, 10, 15];
    const others = ownTokens(t, "focus");
    if (others.some(w => STOP_VERBS.has(w) || w === "off")) {
      const left = others.filter(w => !STOP_VERBS.has(w) && w !== "off" && !FILLER.has(w) && !["timer", "a", "an", "session"].includes(w));
      return left.length ? null : [{ label: "Stop the focus timer", action: { type: "focusStop" } }];
    }
    const skip = new Set(["start", "begin", "run", "a", "an", "timer", "session", "min", "mins", "minute", "minutes", "m",
      "break", "work", "rest", "and", "mode"]);
    const nums = others.filter(w => !FILLER.has(w) && !skip.has(w));
    if (nums.some(w => !/^\d+$/.test(w)) || nums.length > 2) return null;
    let work = nums.length ? +nums[0] : +(workChoices.includes(choices.lastWork) ? choices.lastWork : 25);
    const rest = nums.length > 1 ? +nums[1] : null;
    if (!workChoices.includes(work) || (rest !== null && !restChoices.includes(rest))) return null;
    const label = `Focus timer: ${plural(work, "minute")}` + (rest !== null ? `, ${rest} minute break` : "");
    return [{ label, action: { type: "focus", work, rest } }];
  }

  /** "countdown 10", "countdown 10 tea", "countdown tea 1h", "stop countdown", "countdown done", "done": the kitchen timer
      (1 to 180 minutes, a label of up to 30 characters, kept as it was typed). */
  function countdownCommand(t, ctx, text) {
    if (t.length === 1 && t[0] === "done") return [{ label: "Done: stop the countdown", action: { type: "countdownStop" } }];
    if (!t.includes("countdown")) return null;
    const others = ownTokens(t, "countdown");
    const stop = w => STOP_VERBS.has(w) || w === "off" || w === "done";
    if (others.some(stop)) {
      const left = others.filter(w => !stop(w) && !FILLER.has(w) && !["timer", "a", "an", "kitchen"].includes(w));
      return left.length ? null : [{ label: "Stop the countdown", action: { type: "countdownStop" } }];
    }
    const noise = new Set(["start", "begin", "run", "a", "an", "and", "of", "timer", "kitchen", "half", ...Object.keys(UNIT)]);
    const isNumber = w => /^\d+(\.\d+)?$/.test(w);
    const first = others.findIndex((w, i) => isNumber(w) || w === "half" || ((w === "a" || w === "an") && UNIT[others[i + 1]]));
    if (first < 0) return null;
    let end = first;
    while (end < others.length && (isNumber(others[end]) || UNIT[others[end]] || ["half", "an", "a", "and", "of"].includes(others[end]))) end++;
    const run = others.slice(first, end);
    if (run.length === 1 && run[0].includes(".")) return null;       // (a bare 2.5 is not whole minutes)
    if (["s", "sec", "secs", "second", "seconds"].includes(others[end])) return null;     // ("30 seconds" is not 30 minutes with a label "Seconds")
    const m = duration(run);
    if (m === null || !Number.isInteger(m) || m < 1 || m > 180) return null;      // (the countdown takes 1 to 180 whole minutes)
    const kept = String(text == null ? "" : text).split(/\s+/).filter(raw => {
      const ws = words(raw);
      return ws.length && !ws.some(w => /\d/.test(w)) && !ws.every(w => FILLER.has(w) || noise.has(w) || w === "countdown");
    });
    const label = kept.join(" ").replace(/^./, c => c.toUpperCase());
    if (label.length > 30) return null;
    return [{ label: `Countdown: ${label ? label + ", " : ""}${minutesText(m)}`, action: { type: "countdown", minutes: m, label } }];
  }

  /** "busy", "busy 45", "busy for an hour", "i'm busy", "free", "i'm free", "not busy", "stop busy": the busy light (a time of 1 to 480
      minutes, or none: until you say you're free). Only these words and a time read as it: "busy" next to anything else is no command. */
  function busyCommand(t) {
    const word = t.includes("busy") ? "busy" : t.includes("free") ? "free" : "";
    if (!word || (t.includes("busy") && t.includes("free"))) return null;
    const others = t.filter(w => w !== word);
    const noise = new Set(["i", "im", "am", "be", "is", "now", "for", "please", "mode", "light", "lights", "status", "start", "begin", "going", "to", "the", "my"]);
    const flip = others.includes("not") || others.some(w => STOP_VERBS.has(w) || w === "off");
    const kind = (word === "busy") !== flip ? "busy" : "free";
    const left = dropArticles(others.filter(w => !noise.has(w) && !STOP_VERBS.has(w) && w !== "not" && w !== "off"));
    if (kind === "free") return left.length ? null : [{ label: "I'm free", action: { type: "free" } }];
    if (!left.length) return [{ label: "I'm busy", action: { type: "busy", minutes: null } }];
    if (left.length === 1 && left[0].includes(".")) return null;       // (a bare 2.5 is not whole minutes)
    const m = duration(left);
    if (m === null || !Number.isInteger(m) || m < 1 || m > 480) return null;
    return [{ label: `Busy for ${minutesText(m)}`, action: { type: "busy", minutes: m } }];
  }

  /** "breathe", "breathe 5", "breathe box", "breathe 4-7-8 10", "stop breathe": the breathing exercise (null: the last choice). */
  function breatheCommand(t) {
    if (!t.includes("breathe")) return null;
    const others = ownTokens(t, "breathe");
    const noise = ["start", "begin", "run", "a", "an", "exercise", "session", "timer", "with", "my", "lights", "light", "min", "mins", "minute", "minutes", "m", "pattern", "mode", "and"];
    if (others.some(w => STOP_VERBS.has(w) || w === "off")) {
      const left = others.filter(w => !STOP_VERBS.has(w) && w !== "off" && !FILLER.has(w) && !noise.includes(w));
      return left.length ? null : [{ label: "Stop the breathing exercise", action: { type: "breatheStop" } }];
    }
    let rest = others.filter(w => !FILLER.has(w)).filter(w => !noise.includes(w));
    let pattern = null;
    for (let i = 0; i < rest.length; i++) {                       // ("4-7-8" and "4 7 8" are three numbers here, "478" one)
      if (rest[i] === "4" && rest[i + 1] === "7" && rest[i + 2] === "8") { pattern = "478"; rest.splice(i, 3); break; }
    }
    rest = rest.filter(w => { if (w === "478") { pattern = "478"; return false; } if (w === "calm" || w === "box") { pattern = w; return false; } return true; });
    if (rest.length > 1 || rest.some(w => !/^\d+$/.test(w))) return null;
    const minutes = rest.length ? +rest[0] : null;
    if (minutes !== null && ![1, 3, 5, 10].includes(minutes)) return null;      // (the exercise offers 1, 3, 5 or 10 minutes)
    const name = { calm: "Calm", box: "Box", "478": "4-7-8" }[pattern];
    const label = pattern || minutes !== null
      ? "Breathe: " + [name, minutes !== null ? plural(minutes, "minute") : ""].filter(Boolean).join(", ") : "Breathe with your lights";
    return [{ label, action: { type: "breathe", pattern, minutes } }];
  }

  /** "next preset": the one after the preset that is on (a preset that is really called that wins: it is applied by name). */
  function nextPresetCommand(t, ctx) {
    const rest = t.filter(w => !["please", "the", "go", "to", "switch", "my"].includes(w));
    if (rest.length !== 2 || rest[0] !== "next" || (rest[1] !== "preset" && rest[1] !== "presets")) return null;
    if ((ctx.presets || []).some(p => words(p).join(" ") === t.join(" "))) return null;
    return [{ label: "Next preset", action: { type: "nextPreset" } }];
  }

  function pauseCommand(t) {
    const has = w => t.includes(w);
    const noise = new Set(["automatic", "automatically", "auto", "looks", "look", "automation", "automations", "the", "my", "for",
      "until", "till", "untill", "please", "all"]);
    if (has("resume") || has("unpause") || (has("pause") && t.some(w => STOP_VERBS.has(w)))) {
      const left = t.filter(w => !noise.has(w) && !["resume", "unpause", "pause"].includes(w) && !STOP_VERBS.has(w));
      return left.length ? null : [{ label: "Resume automatic looks", action: { type: "resume" } }];
    }
    if (!has("pause")) return null;
    const rest = dropArticles(ownTokens(t, "pause").filter(w => !noise.has(w) && !FILLER.has(w)));
    if (!rest.length) return [pauseResult(60)];
    if (rest.every(w => w === "tomorrow" || w === "morning")) return [pauseResult("tomorrow")];
    const m = duration(rest);
    return m === 60 || m === 180 ? [pauseResult(m)] : null;
  }
  const pauseResult = minutes => ({
    label: "Pause automatic looks " + (minutes === "tomorrow" ? "until tomorrow" : minutes === 60 ? "for an hour" : "for 3 hours"),
    action: { type: "pause", minutes },
  });

  function showCommand(t, ctx) {
    t = t.map(w => w === "lightshow" ? "show" : w);
    if (!t.includes("show")) return null;
    const noise = new Set(["the", "a", "my", "light", "lights", "music", "please", "turn", "switch", "put", "set", "make"]);
    const start = new Set(["start", "begin", "play", "run", "on"]), stop = new Set(["stop", "end", "cancel", "off", "quit"]);
    const others = ownTokens(t, "show").filter(w => !noise.has(w));
    if (others.some(w => !start.has(w) && !stop.has(w))) return null;
    const off = others.some(w => stop.has(w)), on = others.some(w => start.has(w));
    if (off && on) return null;
    const want = off ? "off" : on ? "on" : "toggle";
    const stopping = want === "off" || (want === "toggle" && ctx.showOn);
    return [{ label: stopping ? "Stop the light show" : "Start the light show", action: { type: "show", want } }];
  }

  /* ---------- what to do to the lights, without saying which ---------- */

  const MATCH_TIER = (text, name) => {       // the effect (or color) whose name this is: 0 exactly, 1 as its beginning
    if (name === text) return 0;
    return text.length >= 4 && name.startsWith(text) ? 1 : -1;
  };

  function effectsFor(strings, ctx) {
    let best = 9, found = [];
    for (const e of ctx.effects || []) {
      if (e.id === "music_show" || e.id === "follow" || /^game_/.test(e.id)) continue;      // (the show has its own words; games play by themselves; "Same as another light" needs a light chosen in the panel)
      const names = [words(e.name).join(" "), e.id.replace(/_/g, " ")];
      let tier = 9;
      for (const s of strings) for (const n of names) { const t = MATCH_TIER(s, n); if (t >= 0) tier = Math.min(tier, t); }
      if (tier === 9 || tier > best) continue;
      if (tier < best) { best = tier; found = []; }
      found.push(e);
    }
    return found;
  }

  /** What a few words say to do, with no light named: color, brightness, on or off, a look. [] when they say nothing clear. */
  function look(rest, ctx) {
    let a = rest.filter(w => !FILLER.has(w));
    if (a.length > 1 && a[a.length - 1] === "on" && a[a.length - 2] !== "off") a = a.slice(0, -1);            // ("storm on", "red on")
    let b = a.slice();
    while (b.length > 1 && ["color", "colour", "effect", "look", "mode"].includes(b[0])) b.shift();
    while (b.length > 1 && ["color", "colour", "effect", "look", "mode"].includes(b[b.length - 1])) b.pop();
    if (!b.length) return [];
    const joined = b.join(" ");

    if (joined === "on" || joined === "off") return [{ type: "power", on: joined === "on" }];

    // a color: a name, a hex, or a white by temperature
    if (b.length === 1 && b[0][0] === "#") return [{ type: "color", hex: b[0], text: b[0] }];
    if (COLORS[joined]) return [{ type: "color", hex: COLORS[joined], text: joined }];
    if (WHITES[joined]) return [{ type: "color", kelvin: WHITES[joined], text: joined }];
    if (b.length === 2 && /^\d{4,5}$/.test(b[0]) && (b[1] === "k" || b[1] === "kelvin")) {
      const k = +b[0];
      return k >= 1500 && k <= 10000 ? [{ type: "color", kelvin: k, text: `${k} K (${whiteName(k)})` }] : [];
    }

    // brightness
    const c = b.filter(w => !["brightness", "bri", "level"].includes(w));
    const asked = c.length < b.length;
    if (asked || /^\d/.test(c[0] || "") || ["max", "full", "maximum", "dim", "dimmer", "brighter", "darker"].includes(c[0])) {
      if (c.length === 1 && ["max", "full", "maximum"].includes(c[0])) return [{ type: "brightness", value: 100 }];
      if (c.length === 1 && c[0] === "brighter") return [{ type: "relative", delta: 20, word: "brighter" }];
      if (c.length === 1 && c[0] === "darker") return [{ type: "relative", delta: -20, word: "darker" }];
      if (c.length === 1 && (c[0] === "dim" || c[0] === "dimmer")) return [{ type: "relative", delta: -20, word: "dim" }];
      const n = c.slice();
      if (n[0] === "dim" || n[0] === "dimmer") n.shift();
      if (n.length === 2 && n[1] === "percent") n.pop();
      if (n.length === 1 && /^\d+(\.\d+)?$/.test(n[0])) {
        const v = Math.round(parseFloat(n[0]));
        return v >= 1 && v <= 100 ? [{ type: "brightness", value: v }] : [];
      }
      return [];
    }

    // a look: by its name, or the start of it
    return effectsFor([joined, a.join(" ")], ctx).map(e => ({ type: "effect", effect: e.id, name: e.name }));
  }

  /* ---------- the lights and groups a command can name ---------- */

  /** Groups, lights, "PC" and "room": each with the words it goes by. */
  function entities(ctx) {
    const list = [];
    for (const g of ctx.groups || []) list.push({ kind: "group", name: g.name, ref: { kind: "group", name: g.name }, w: words(g.name) });
    for (const l of ctx.lights || []) list.push({ kind: "light", name: l.name, ref: { kind: "light", id: l.id }, w: words(l.name), group: l.group });
    for (const [scope, name] of [["pc", "PC"], ["room", "room"]])
      if ((ctx.lights || []).some(l => (l.group === "pc" ? "pc" : "room") === scope))
        list.push({ kind: "scope", name, ref: { kind: "scope", scope }, w: [scope] });
    return list.filter(e => e.w.length);
  }

  const same = (a, b) => a.length === b.length && a.every((w, i) => w === b[i]);

  /** How the words typed (a run of the text) name this thing: 0 all of its name, 1 the start of it, 2 words inside it, -1 not at all. */
  function tierOf(run, name) {
    if (same(run, name)) return 0;
    if (run.length >= name.length) return -1;
    if (same(run, name.slice(0, run.length))) return 1;
    for (let i = 1; i + run.length <= name.length; i++) if (same(run, name.slice(i, i + run.length))) return 2;
    return -1;
  }

  const targetText = (e, shown, cap) => e.kind === "scope" ? (e.ref.scope === "pc" ? "PC lights" : cap ? "Room lights" : "room lights") : shown;

  function describe(d, target, e, shown) {
    const named = !!e;
    const who = named ? targetText(e, shown, false) : null;
    switch (d.type) {
      case "color":
        return { label: `Set ${named ? who : "every light"} to ${d.text}`, action: { type: "color", target, hex: d.hex, kelvin: d.kelvin } };
      case "brightness":
        return { label: `Brightness ${d.value}% for ${named ? who : "every light that's on"}`, action: { type: "brightness", target, value: d.value } };
      case "relative": {
        const to = named ? who : "every light that's on";
        return { label: d.word === "dim" ? `Dim ${to}` : `Make ${to} ${d.word}`, action: { type: "relative", target, delta: d.delta } };
      }
      case "power":
        return { label: named ? `${targetText(e, shown, true)} ${d.on ? "on" : "off"}` : `All lights ${d.on ? "on" : "off"}`,
          action: { type: "power", target, on: d.on } };
      case "effect":
        return { label: `${d.name} on ${named ? who : "every light"}`, action: { type: "effect", target, effect: d.effect } };
    }
    return null;
  }

  /* ---------- later: "at 21:00 cozy", "in 20 min off", "tomorrow 7:00 wake 30" ---------- */

  /* Each of these makes one schedule entry for one date ("once": Setup -> Schedule shows it, and it says "Ran on ..." after).
     at <time> | tomorrow [at] <time> | in <how long>, then what to do: a preset's name, on, off, a group or "pc" or "room" with on
     or off, "fade off 30" (the sleep timer: 15, 30, 45 or 60), "wake 30" (a wake-up that is ready at that time: 15, 30 or 45), "show".
     The time is 24-hour ("21:00", "7:30") or 12-hour ("9pm", "9:30 pm"); a bare "8" is 08:00. "at" means today when that
     time hasn't come yet, else tomorrow, and the row says which. "in" rounds to the minute and is at least the next minute.
     It takes at most a week ahead (the same limit as the app: manager.add_once_schedule); further away is for Setup -> Schedule.
     A wake-up has to start (its time minus its minutes) after now, or "at" moves it to tomorrow.
     ctx.now (a Date, or text like "2026-12-01T21:07:40" in local time) is the clock; without it, the computer's. */
  const LATER_DAYS = 7;
  const WAKE_CHOICES = [15, 30, 45], FADE_CHOICES = [15, 30, 45, 60];
  const WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const pad2 = n => String(n).padStart(2, "0");
  const clockText = d => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const isoMinute = d => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${clockText(d)}`;
  const laterProblem = text => [{ label: text, action: { type: "later", problem: text } }];

  function laterNow(ctx) {
    const d = ctx.now instanceof Date ? new Date(ctx.now.getTime()) : ctx.now ? new Date(ctx.now) : new Date();
    return isNaN(d.getTime()) ? new Date() : d;
  }

  /** "today", "tomorrow" or "on Friday": the day of `at`, as seen from `now`. */
  function dayWord(at, now) {
    const days = Math.round((Date.UTC(at.getFullYear(), at.getMonth(), at.getDate()) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    return days === 0 ? "today" : days === 1 ? "tomorrow" : "on " + WEEKDAY_NAMES[at.getDay()];
  }

  const CLOCK_RE = /^(?:(noon|midnight)|(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?)(?=\s|$)\s*(.*)$/;

  /** "21:00 cozy", "9pm movie", "9:30 pm off", "7 on", "noon show": { hour, minute, rest }, or { error }. */
  function clockOf(text) {
    const m = CLOCK_RE.exec(text);
    if (!m) return { error: "Say a time like 21:00, 9:30pm or 7:00" };
    if (m[1]) return { hour: m[1] === "noon" ? 12 : 0, minute: 0, rest: m[5] };
    let hour = +m[2];
    const minute = m[3] === undefined ? 0 : +m[3], shown = m[2] + (m[3] === undefined ? "" : ":" + m[3]) + (m[4] || "");
    if (m[4]) {
      if (hour < 1 || hour > 12) return { error: `${shown} isn't a time of day` };
      hour = hour % 12 + (m[4] === "pm" ? 12 : 0);
    } else if (hour > 23) return { error: `${shown} isn't a time of day` };
    if (minute > 59) return { error: `${shown} isn't a time of day` };
    return { hour, minute, rest: m[5] };
  }

  const IN_RE = /^(half an hour|an hour|a minute|(?:\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?|m)(?![a-z])\s*(?:and\s+)?){1,2})\s*(.*)$/;

  /** What to do later, from the words after the time: [{ schedule, lights, what, kind, wake? }] or { error }. */
  function laterActions(rest, ctx) {
    const t = words(rest);
    if (!t.length) return { error: "Say what should happen, like: at 21:00 cozy, or at 23:30 off" };
    const presets = (ctx.presets || []).map(p => ({ name: p, w: words(p) })).filter(p => p.w.length);
    const asPreset = p => ({ schedule: "preset:" + p.name, lights: "all", what: p.name, kind: "preset" });
    const exact = presets.filter(p => same(p.w, t));
    if (exact.length) return exact.slice(0, MAX).map(asPreset);

    // a wake-up ready at that time, or a fade off that starts then: only these words and one number
    const justANumber = noise => {
      const left = t.filter(w => !FILLER.has(w) && !noise.includes(w));
      return left.length <= 1 && left.every(w => /^\d+$/.test(w)) ? left.map(Number) : null;
    };
    if (t.includes("wake")) {
      const n = justANumber(["wake", "up", "slowly", "min", "mins", "minute", "minutes", "m", "ready", "a", "and"]);
      if (n) {
        const minutes = n.length ? n[0] : 30;
        if (!WAKE_CHOICES.includes(minutes)) return { error: "A wake-up takes 15, 30 or 45 minutes" };
        return [{ schedule: "wake:" + minutes, lights: "all", what: "Wake-up ready", kind: "wake", wake: minutes }];
      }
    }
    if (t.includes("fade") || t.includes("sleep")) {
      const n = justANumber(["fade", "sleep", "off", "out", "slowly", "over", "min", "mins", "minute", "minutes", "m", "timer", "and", "a"]);
      if (n) {
        const minutes = n.length ? n[0] : 30;
        if (!FADE_CHOICES.includes(minutes)) return { error: "A fade off takes 15, 30, 45 or 60 minutes" };
        return [{ schedule: "sleep:" + minutes, lights: "all", what: `Fade off over ${minutes} minutes`, kind: "fade" }];
      }
    }
    const open = t.map(w => w === "lightshow" ? "show" : w).filter(w => !FILLER.has(w) && !["start", "begin", "play", "run", "music"].includes(w));
    if (same(open, ["show"])) return [{ schedule: "show", lights: "all", what: "Start the light show", kind: "show" }];

    // on or off, for all lights, the PC's, the room's or one of your groups
    const onOff = open.filter(w => w === "on" || w === "off");
    if (onOff.length === 1) {
      const others = open.filter(w => w !== onOff[0]);
      if (!others.length) return [{ schedule: onOff[0], lights: "all", what: `All lights ${onOff[0]}`, kind: "power" }];
      let best = null;
      for (const e of entities(ctx)) {
        const tier = tierOf(others, e.w);
        if (tier < 0 || (tier > 0 && others.join("").length < 3)) continue;
        const rank = tier * 2 + (e.kind === "light" ? 1 : 0);
        if (!best || rank < best.rank) best = { rank, e };
      }
      if (best && best.e.kind === "light")
        return { error: `A schedule switches all lights, the PC's, the room's or one of your groups, not ${best.e.name} alone` };
      if (best) {
        const e = best.e;
        return [{ schedule: onOff[0], lights: e.kind === "scope" ? e.ref.scope : "group:" + e.name, what: `${targetText(e, e.name, true)} ${onOff[0]}`, kind: "power" }];
      }
    }

    // a preset: by its name, or the start of it, or words inside it
    const lead = new Set(["preset", "look", "turn", "switch", "set", "put", "to", "the", "my", "please", "on", "a", "then"]);
    const u = t.slice();
    while (u.length > 1 && lead.has(u[0])) u.shift();
    while (u.length > 1 && ["preset", "look", "mode"].includes(u[u.length - 1])) u.pop();
    let best = 9, found = [];
    for (const p of presets) {
      let tier = 9;
      if (same(p.w, u)) tier = 0;
      else if (u.join("").length >= 2 && same(p.w.slice(0, u.length), u)) tier = 1;
      else if (u.every(w => w.length >= 2 && p.w.some(x => x.startsWith(w)))) tier = 2;
      if (tier === 9 || tier > best) continue;
      if (tier < best) { best = tier; found = []; }
      found.push(p);
    }
    if (found.length) return found.slice(0, MAX).map(asPreset);
    const typed = String(rest).trim();
    return { error: `There's no preset called “${typed.length > 30 ? typed.slice(0, 30) + "…" : typed}”` };
  }

  /** "at 21:00 cozy", "in 20 min off", "tomorrow at 7:00 wake 30": the rows that say what will be scheduled, or a plain refusal.
      Null when the text isn't one (then it is read as any other command). */
  function laterCommand(t, ctx, text) {
    const s = String(text == null ? "" : text).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/['’]/g, "").trim().replace(/\s+/g, " ");
    const head = /^(at|in|tomorrow)(?:\s+(.*))?$/.exec(s);
    if (!head) return null;
    const word = head[1], after = head[2] || "";
    const now = laterNow(ctx), nowMin = Math.floor(now.getTime() / 60000) * 60000;
    let parsed;       // { at, rest } for "in", { clock, rest, tomorrow } for a time of day
    if (word === "in") {
      if (!/^(\d|half\b|an?\s+(hour|minute|min)\b)/.test(after)) return null;
      const m = IN_RE.exec(after);
      const minutes = m ? duration(words(m[1].replace(/\band\b/g, " "))) : null;
      if (minutes === null) return laterProblem("Say how long in minutes or hours, like in 20 min or in 1h");
      if (minutes > LATER_DAYS * 1440) return laterProblem("That's more than a week away. Use Setup → Schedule for a date further ahead");
      // (rounded to the minute, and never the minute we are in: a schedule has minute precision)
      parsed = { at: new Date(Math.max(Math.round((now.getTime() + minutes * 60000) / 60000) * 60000, nowMin + 60000)), rest: m[2] };
    } else {
      if (word === "at" && !/^(\d|noon\b|midnight\b)/.test(after)) return null;       // ("at night" is not a time)
      if (word === "tomorrow" && !/^(at\s+)?(\d|noon\b|midnight\b)/.test(after)) return null;   // ("tomorrow morning" may be a preset)
      const c = clockOf(word === "tomorrow" ? after.replace(/^at\s+/, "") : after);
      if (c.error) return laterProblem(c.error);
      parsed = { clock: c, rest: c.rest, tomorrow: word === "tomorrow" };
    }
    const acts = laterActions(parsed.rest, ctx);
    if (acts.error) return laterProblem(acts.error);
    return acts.map(act => {
      const lead = (act.wake || 0) * 60000;       // (a wake-up starts earlier, to be ready at its time)
      let at = parsed.at;
      if (!at) {
        const day = extra => new Date(now.getFullYear(), now.getMonth(), now.getDate() + extra, parsed.clock.hour, parsed.clock.minute);
        at = day(parsed.tomorrow ? 1 : 0);
        if (!parsed.tomorrow && at.getTime() - lead <= nowMin) at = day(1);       // (it has passed today: tomorrow)
      }
      const problem = at.getTime() - lead <= nowMin ? "That wake-up would have to start before now: choose a later time"
        : at.getTime() - nowMin > LATER_DAYS * 864e5 ? "That's more than a week away. Use Setup → Schedule for a date further ahead" : "";
      if (problem) return { label: problem, action: { type: "later", problem } };
      const when = `${clockText(at)} ${dayWord(at, now)}`;
      const extra = act.kind === "wake" ? ` (starts at ${clockText(new Date(at.getTime() - lead))})` : "";
      const done = act.kind === "wake" ? `Wake-up ready at ${when}` : act.kind === "fade" ? `Your lights start fading at ${when}` : `${act.what} at ${when}`;
      return { label: `At ${when}: ${act.what}${extra}`, action: { type: "later", when: isoMinute(at), schedule: act.schedule, lights: act.lights, done } };
    });
  }

  /* ---------- the whole thing ---------- */

  function parse(text, ctx) {
    ctx = ctx || {};
    const t = tokenize(text);
    if (!t.length) return [];
    const plain = words(text).join(" ");
    const isPreset = (ctx.presets || []).some(p => words(p).join(" ") === plain);

    let out = null;
    for (const f of [laterCommand, countdownCommand, sleepCommand, focusCommand, breatheCommand, pauseCommand, showCommand, busyCommand, nextPresetCommand]) {
      out = f(t, ctx, text);
      if (out) break;
    }
    if (!out) {
      out = lightCommands(t, ctx);
      // a preset's own name ("Red room") is the preset: not a color or a switch for some lights.
      // Another look with the same name ("Rainbow") may still follow it.
      if (isPreset) out = out.filter(r => r.action.type === "effect");
    }
    return out.slice(0, MAX);
  }

  function lightCommands(t, ctx) {
    // 1) a light, group, "pc" or "room" named somewhere in the words, and the rest says what to do to it
    const found = [];
    for (const e of entities(ctx)) {
      for (let i = 0; i < t.length; i++) for (let n = 1; i + n <= t.length; n++) {
        const run = t.slice(i, i + n), tier = tierOf(run, e.w);
        if (tier < 0) continue;
        if (tier > 0 && (run.join("").length < 3 || run.every(w => KEYWORDS.has(w)))) continue;   // (a loose match is a real name, not "on" or "red")
        let rest = [...t.slice(0, i), ...t.slice(i + n)];
        // "red on desk": the "on" that joins the two is not "on"
        if (i > 0 && t[i - 1] === "on" && rest.filter(w => !FILLER.has(w)).length > 1) rest = [...t.slice(0, i - 1), ...t.slice(i + n)];
        const ds = look(rest, ctx);
        if (ds.length) found.push({ e, tier, n, ds });
      }
    }
    if (found.length) {
      const bestTier = Math.min(...found.map(f => f.tier));
      const ofTier = found.filter(f => f.tier === bestTier);
      const bestLen = Math.max(...ofTier.map(f => f.n));
      const picked = [], seen = new Set();
      for (const f of ofTier) if (f.n === bestLen && !seen.has(f.e)) { seen.add(f.e); picked.push(f); }
      // two things with one name: say which (a group, a PC light, a room light), else number them
      const names = picked.map(f => f.e.name.toLowerCase());
      const shown = picked.map((f, i) => {
        if (names.filter(x => x === names[i]).length < 2) return f.e.name;
        return f.e.name + (f.e.kind === "group" ? " (group)" : f.e.kind === "light" ? (f.e.group === "pc" ? " (PC)" : " (room)") : "");
      });
      const again = {};
      for (const s of shown) again[s] = (again[s] || 0) + 1;
      const used = {};
      const results = [];
      picked.forEach((f, i) => {
        const label = again[shown[i]] > 1 ? `${shown[i]} ${(used[shown[i]] = (used[shown[i]] || 0) + 1)}` : shown[i];
        for (const d of f.ds) results.push(describe(d, f.e.ref, f.e, label));
      });
      return results.filter(Boolean);
    }
    // 2) every light that's on
    return look(t, ctx).map(d => describe(d, { kind: "every" }, null, "")).filter(Boolean);
  }

  /* ---------- half a word: rows for what it starts ---------- */

  const starts = (typed, ...full) => typed.length >= 3 && full.some(w => w.startsWith(typed));

  /** The rows of the search box: what parse() read, plus a few ready ones when the text is only the start of something
      the lights can do ("bright", "colo", "effect") or a word that parse() reads as nothing ("warm", "lights").
      ctx.anyOn: a light is on. */
  function offer(text, parsed, ctx) {
    const t = tokenize(text), bare = t.filter(w => !FILLER.has(w));
    const word = bare.length === 1 ? bare[0] : !bare.length && t[t.length - 1] === "lights" ? "lights" : "";
    const every = d => describe(d, { kind: "every" }, null, "");
    const levels = list => list.map(value => every({ type: "brightness", value }));
    let first = [], after = [];
    if (starts(word, "brightness", "brighter")) after = levels([100, 50, 25]);
    else if (starts(word, "dimmer")) after = levels([10, 25, 50]);
    else if (starts(word, "colors", "colours"))      // (colors first: a look with "Color" in its name comes after them)
      first = [{ kelvin: WHITES["warm white"], text: "warm white" }, { hex: COLORS.red, text: "red" }, { hex: COLORS.blue, text: "blue" }]
        .map(c => every({ type: "color", ...c }));
    else if (starts(word, "effects"))
      after = (ctx.effects || []).filter(e => e.group === "animation" && e.id !== "follow" && e.id !== "paint").slice(0, 3)
        .map(e => every({ type: "effect", effect: e.id, name: e.name }));
    else if (word === "warm" || word === "cool") after = [every({ type: "color", kelvin: WHITES[word + " white"], text: word + " white" })];
    else if (starts(word, "music")) first = showCommand(["show"], ctx);      // (music is the light show, before a look with "Music" in its name)
    else if (word === "lights") after = [!ctx.anyOn, ctx.anyOn].map(on => every({ type: "power", on }));
    const seen = new Set();
    return [...first, ...parsed, ...after].filter(r => !seen.has(r.label) && seen.add(r.label));
  }

  /* ---------- settings: found by a few words ---------- */

  /* What Ctrl+K lists as a setting. name: what the row says; where: the place, shown beside it; words: what else
     people type for it (synonyms, brands, the words of a command); go: what the window jumps to:
       "key"            the row (or heading) marked data-find="key" in Setup (setup.js)
       "fx:id"          that look's card in Color & effects, or its own setting when that look is chosen
       "show:#selector" a control on the Light show page (the first of the list that is shown)
       "pulse", "shortcut", "paste-colors"  the three that have their own jump (app.js, findSetting)
     tech: about keys, links and the command line; found only by an extra word, it comes after the settings about lights
     setup: only for the box on Setup ("Find a setting"): Ctrl+K has these places already ("Setup: PC lighting", "Setup: Add a light") */
  const SETTINGS = [
    // Setup -> Lights, Connections
    { name: "PC lighting (OpenRGB)", setup: true, where: "Setup · Lights", go: "set-pc",
      words: "openrgb rgb inside pc ram memory motherboard graphics card gpu fans cooler restart start stop administrator" },
    { name: "Razer devices", setup: true, where: "Setup · Lights", go: "set-razer",
      words: "razer synapse chroma keyboard mouse headset mouse mat keypad connect" },
    { name: "SteelSeries devices", setup: true, where: "Setup · Lights", go: "set-steelseries",
      words: "steelseries gg engine keyboard mouse headset connect" },
    { name: "Bridges and hubs", setup: true, where: "Setup · Lights", go: "set-hubs",
      words: "hue bridge pair pairing hub dmx art-net artnet sacn universe fixtures forget remove connect" },
    { name: "Add a light by address", setup: true, where: "Setup · Lights", go: "add-section",
      words: "add new light lamp bulb strip ip address brand find missing connect wled govee lifx wiz nanoleaf" },
    // Setup -> Keyboard
    { name: "Paint your keyboard", where: "Setup · Keyboard", go: "paint-keys",
      words: "paint keys color colour per key rgb keyboard my keyboard draw each" },
    { name: "Show the volume on my keyboard's number keys", where: "Setup · Keyboard", go: "volume-keys",
      words: "volume sound loudness level mute muted bar keyboard keys 1 to 0 number row" },
    { name: "Show my focus and sleep timers on F1 to F12", where: "Setup · Keyboard", go: "timer-keys",
      words: "timer timers countdown function keys f-keys f1 f12 keyboard focus sleep pomodoro" },
    { name: "Light up W, A, S and D on my keyboard while I play a game", where: "Setup · Keyboard", go: "game-keys",
      words: "game games gaming play playing wasd movement fps highlight razer synapse icue keyboard" },
    { name: "Show my Glowstage keys on the keyboard while I hold Ctrl+Alt+Shift", tech: true, where: "Setup · Keyboard", go: "hotkey-glow",
      words: "hotkey hotkeys shortcut shortcuts keys remind forget modifiers hold ctrl alt shift keyboard light up glow" },
    { name: "Show when my microphone is muted", where: "Setup · Keyboard", go: "mic-mute",
      words: "mic mute muted microphone key keyboard light red call meeting teams zoom discord indicator" },
    { name: "Mute the microphone with a key", tech: true, where: "Setup · Keyboard", go: "change-keys",
      words: "mic mute microphone hotkey shortcut key keyboard push to talk toggle" },
    { name: "Show busy, internet down, rain and low battery on keys of my keyboard", where: "Setup · Keyboard", go: "signal-keys",
      words: "signal signals busy internet offline rain battery low key keys keyboard indicator pause insert home page up print screen" },
    { name: "Show Caps Lock and Num Lock on my keyboard", where: "Setup · Keyboard", go: "lock-keys",
      words: "caps lock num lock scroll lock keyboard key indicator led" },
    { name: "Change keys", tech: true, where: "Setup · Keyboard", go: "change-keys",
      words: "hotkey hotkeys shortcut shortcuts keys rebind keybinding binding preset timer brightness global" },
    { name: "Hotkeys from any program", tech: true, where: "Setup · Keyboard", go: "hotkeys",
      words: "hotkey shortcut keys global keyboard game ctrl alt" },
    // Setup -> App
    { name: "Look of the window", where: "Setup · App", go: "theme",
      words: "theme dark light mode night day appearance colors like windows system" },
    { name: "Text and control size", where: "Setup · App", go: "ui_zoom",
      words: "text size font bigger larger smaller zoom scale magnify big small readable accessibility vision controls buttons percent ctrl plus minus" },
    { name: "Keep running in the tray when I close the window", where: "Setup · App", go: "close_to_tray",
      words: "tray close minimize background exit quit notification area system tray" },
    { name: "Start with Windows", where: "Setup · App", go: "autostart",
      words: "startup start up boot login launch automatically autostart run at startup" },
    { name: "Start hidden in the tray", where: "Setup · App", go: "start_minimized",
      words: "minimized hidden startup boot silent background tray" },
    { name: "Restore my lights when the app starts", where: "Setup · App", go: "restore_on_launch",
      words: "restore remember last look launch startup" },
    { name: "Switch all lights on when Windows starts", where: "Setup · App", go: "lights_on_at_startup",
      words: "startup boot lights on welcome turn on login" },
    { name: "Switch the PC's lights off when Windows shuts down", where: "Setup · App", go: "pc_lights_off_at_shutdown",
      words: "shutdown shut down turn off pc lights power off" },
    { name: "Switch the room lights off when Windows shuts down", where: "Setup · App", go: "room_lights_off_at_shutdown",
      words: "shutdown shut down turn off room lights power off" },
    { name: "Strobe flashes in the light show", where: "Light show", go: "show:#show-strobe",
      words: "strobe flash flashing flicker epilepsy seizure music" },
    { name: "Calmer light show at night", where: "Light show", go: "show:#show-calm",
      words: "calmer calm quiet hours night light show strobe soften softer lower intensity sleep bedroom" },
    { name: "Schedules: a look, on, off or the light show at set times", where: "Setup · Schedule", go: "schedules",
      words: "schedule schedules timer times clock sunrise sunset weekday days daily automatic bedtime in the morning later once one-off tomorrow" },
    { name: "Night limit: keep my lights dim at night", where: "Setup · Schedule", go: "night-limit",
      words: "night limit dim dark bedroom brightness maximum cap evening sleep" },
    { name: "While you're away: make it look like someone's home", where: "Setup · Schedule", go: "presence",
      words: "away holiday vacation trip home lived in burglar fake presence empty house" },
    { name: "Count down to the new year", where: "Setup · Schedule", go: "newyear",
      words: "new year years eve countdown count down fireworks midnight 31 december silvester nye celebrate party try" },
    { name: "Soften flashes", where: "Setup · App", go: "soft_flashes",
      words: "soft softer gentle calm flash flashing flicker sensitive epilepsy photosensitive seizure lightning" },
    { name: "Color-blind friendly signals", where: "Setup · App", go: "colorblind_signals",
      words: "color colour blind blindness deuteranopia protanopia red green orange blue accessibility signals contrast daltonism" },
    { name: "Check once a day for a new version", where: "Setup · App", go: "check_updates",
      words: "update updates new version upgrade release github check" },
    { name: "Install updates by themselves", where: "Setup · App", go: "auto-update",
      words: "auto update automatic updates install upgrade background version self update" },
    { name: "Command line options", tech: true, where: "Setup · App", go: "command-line",
      words: "command line cli terminal powershell cmd --on --off --toggle --preset --color --effect --group --brightness --flash stream deck autohotkey task scheduler script batch" },
    { name: "Flash a color from the command line (--flash)", tech: true, where: "Setup · App", go: "command-line",
      words: "--flash flash pulse doorbell download finished notification times blink" },
    // Setup -> Automatic
    { name: "When a game is full screen", where: "Setup · Automatic", go: "auto_game",
      words: "game games fullscreen full screen look automatic play gaming" },
    { name: "When a video is full screen", where: "Setup · Automatic", go: "auto_video",
      words: "video film movie netflix youtube browser player fullscreen full screen look automatic cinema" },
    { name: "When your camera or microphone is on", where: "Setup · Automatic", go: "auto_call",
      words: "call meeting zoom teams webcam camera mic microphone video call look" },
    { name: "Show when I'm busy", where: "Setup · Automatic", go: "busy",
      words: "busy door light red green free available office home meeting call work status" },
    { name: "Show when the internet is down", where: "Setup · Automatic", go: "net-watch",
      words: "internet connection offline down network wifi wi-fi router lag disconnected outage warning light ping stream streamer gamer" },
    { name: "Show when rain is on the way", where: "Setup · Automatic", go: "rain-watch",
      words: "rain weather forecast buienradar raining wet cycle cycling bike bicycle fiets walk walking umbrella jacket leave now blue light open-meteo" },
    { name: "Show poor air outside on a light", where: "Setup · Automatic", go: "air-watch",
      words: "air quality pollution smog fine dust particles pm2.5 aqi poor outside window ventilate asthma allergy hay fever breathing sensitive open-meteo orange light" },
    { name: "Pulse when a program wants your attention", where: "Setup · Automatic", go: "attention",
      words: "attention notification notifications notify taskbar flash flashing message call discord whatsapp teams alert ping soft glow" },
    { name: "OK to wake: amber at bedtime, green to get up", where: "Setup · Schedule", go: "ok-to-wake",
      words: "ok to wake okay child kid kids toddler bedside lamp bedtime stay in bed green amber get up wake time sleep trainer traffic light clock" },
    { name: "Break reminders: look away, stand up, drink water", where: "Setup · Schedule", go: "break-reminders",
      words: "break reminders reminder rest eyes eye strain look away 20-20-20 twenty stand up move stretch walk drink water hydrate sitting posture health pulse" },
    { name: "Quiet hours: no flashes by themselves at night", where: "Setup · Schedule", go: "quiet-hours",
      words: "quiet hours do not disturb night sleep silence no flash pulse alerts notifications hold back" },
    { name: "Show sounds as light: doorbell, smoke alarm, baby", where: "Setup · Automatic", go: "sound-alerts",
      words: "sound alerts doorbell door bell knock knocking smoke alarm fire alarm phone ringing baby crying dog barking beep deaf hard of hearing hearing headphones microphone" },
    { name: "Clap twice to switch the lights", where: "Setup · Automatic", go: "clap",
      words: "clap claps clapping twice two hands clap on clap off switch lights on off toggle lamp microphone hands free" },
    { name: "Connect to OBS Studio", where: "Setup · Automatic", go: "obs",
      words: "obs studio stream streaming record recording twitch youtube on air live websocket password port" },
    { name: "A look for each OBS scene", where: "Setup · Automatic", go: "obs-scenes",
      words: "obs scene scenes stream streaming record recording twitch live look per scene on air" },
    { name: "Your lights while you're on air", where: "Setup · Automatic", go: "auto_live",
      words: "on air obs stream streaming record recording live sign preset" },
    { name: "When music plays", where: "Setup · Automatic", go: "auto_show",
      words: "music start light show automatically beat by itself" },
    { name: "When you step away", where: "Setup · Automatic", go: "away_lights",
      words: "away lock locked screen off sleep idle pc lights off leave" },
    { name: "When you're idle: dim the lights", where: "Setup · Automatic", go: "idle_dim",
      words: "idle dim dimmer inactive afk away keyboard mouse input screensaver screen saver brightness lower fade minutes" },
    { name: "On battery: go easy on the PC's lights", where: "Setup · Automatic", go: "battery",
      words: "battery laptop notebook unplugged charger power saving save dim dimmer pc lights keyboard low battery warning amber moving looks pause" },
    { name: "A look while an app is open", where: "Setup · Automatic", go: "app-looks",
      words: "app apps program programs photoshop focus per app exe window open look" },
    // Setup -> Games
    { name: "Play along with Counter-Strike 2", where: "Setup · Games", go: "game-cs2",
      words: "counter strike cs2 csgo valve fps game games bomb flashbang health team terrorist" },
    { name: "Play along with Elite Dangerous", where: "Setup · Games", go: "game-elite",
      words: "elite dangerous ed space ship cockpit supercruise hyperspace frontier game games" },
    { name: "Play along with War Thunder", where: "Setup · Games", go: "game-wt",
      words: "war thunder aircraft plane tank throttle afterburner game games port 8111 name" },
    { name: "Gran Turismo 7: your PlayStation's address", where: "Setup · Games", go: "game-gt7",
      words: "gran turismo gt7 playstation ps5 ps4 sony console address ip telemetry racing rev lights" },
    { name: "Automobilista 2", where: "Setup · Games", go: "game-racing",
      words: "automobilista ams2 project cars pcars shared memory racing rev lights simulator sim" },
    { name: "Play along with racing games", where: "Setup · Games", go: "game-racing",
      words: "racing race car cars forza f1 dirt grid beamng live for speed lfs iracing assetto corsa automobilista project cars gran turismo rev lights shift lights telemetry wheel sim port udp" },
    { name: "Play along with League of Legends", where: "Setup · Games", go: "game-lol",
      words: "league of legends lol riot game games moba" },
    { name: "Play along with Dota 2", where: "Setup · Games", go: "game-dota",
      words: "dota valve game games moba radiant dire" },
    { name: "Play along with Rocket League", where: "Setup · Games", go: "game-rl",
      words: "rocket league psyonix game games car football boost" },
    // Setup -> Home Assistant, phone remote
    { name: "Show my lights in Home Assistant (MQTT)", where: "Setup · Home Assistant (MQTT)", go: "mqtt",
      words: "home assistant hass mqtt mosquitto broker smart home automation domotica voice assistant alexa google" },
    { name: "Broker address, port and password for MQTT", where: "Setup · Home Assistant (MQTT)", go: "mqtt-broker",
      words: "mqtt broker host ip port tls username password topic base home assistant mosquitto" },
    { name: "Control my lights from my phone", where: "Setup · Phone remote", go: "phone",
      words: "phone remote qr smartphone mobile link wifi network browser control from" },
    { name: "Links for Stream Deck and other apps", tech: true, where: "Setup · Phone remote", go: "phone-links",
      words: "stream deck streamdeck autohotkey home assistant link url api web request remote doorbell flash" },
    // other pages
    { name: "Listen to one program only (the light show)", where: "Light show", go: "show:#show-listen-app,#show-listen-pc",
      words: "sound audio spotify youtube browser one program app only music listen source discord game sounds what the show listens to microphone pc" },
    { name: "Music styles the light show knows (genre AI)", where: "Light show", go: "show:#show-genre-line",
      words: "genre genres ai enhanced styles 400 music house techno trap reggaeton jazz discogs model download get" },
    { name: "Sync: when the lights react in the light show", where: "Light show", go: "show:#show-sync",
      words: "sync delay late early earlier later lag latency timing offset behind ahead bluetooth headphones speaker remote desktop milliseconds" },
    { name: "Paste colors for the light show", where: "Light show", go: "paste-colors",
      words: "paste palette colors colours hex code codes coolors adobe lospec css rgb hsl import copy my colors own" },
    { name: "Pulse with the music", where: "Color & effects", go: "pulse",
      words: "music beat pulse reactive sound strength light show" },
    { name: "Skip black bars in films", where: "Color & effects", go: "fx:screen",
      words: "film films movie movies letterbox letter box black bars cinema widescreen screen sync video crop bars" },
    { name: "The weather outside: your town", where: "Color & effects", go: "fx:weather",
      words: "weather town city place location rain sun sunny storm snow forecast temperature outside look" },
    { name: "The color of the app you're in", where: "Color & effects", go: "fx:app_color",
      words: "app color colour program window discord spotify blurple icon foreground active look the app you're in" },
    { name: "A light that shows what another light shows", where: "Color & effects", go: "fx:follow",
      words: "same as another light follow copy mirror live match keyboard tv backlight lamp bulb look" },
    { name: "Lights in the colors of the album cover", where: "Color & effects", go: "fx:album_colors",
      words: "album cover art song music playing spotify youtube apple media now playing colors colours look" },
    { name: "Desktop shortcut for a preset", tech: true, where: "Presets", go: "shortcut",
      words: "desktop shortcut icon preset launcher link command" },
  ];

  /** Do the words typed all begin some word of the name or its extra words? ("mute mic" finds the microphone muted). */
  function wordsMatch(query, name, extra) {
    const typed = matchWords(query);
    if (!typed.length || typed.join("").length < 2) return false;
    return wordHits(typed, name + " " + (extra || "")) === typed.length;
  }

  /** For the search box: -1 when the words don't all begin a word of the name or its extra words, else 3 plus how many
      of them the name itself doesn't hold (so a name that says it ranks before one that only has it among its words). */
  function wordsRank(query, name, extra) {
    if (!wordsMatch(query, name, extra)) return -1;
    const typed = matchWords(query);
    return 3 + typed.length - wordHits(typed, name);
  }

  /** The words of a text for matching: lower case, no accents or apostrophes; "--flash" stays one word and is also "flash". */
  function matchWords(text) {
    const s = String(text == null ? "" : text).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/['’]/g, "");
    const out = [];
    for (const w of s.match(/--[a-z]+|[a-z0-9]+/g) || []) { out.push(w); if (w.startsWith("--")) out.push(w.slice(2)); }
    return out;
  }

  /** How many of the words typed begin a word of the text (all of them: it is a match). */
  function wordHits(typed, text) {
    const have = matchWords(text);
    return typed.filter(t => have.some(w => w.startsWith(t))).length;
  }

  /** The settings the words find, best first: the most words in the name itself, then a name that begins with them, then the order above. */
  function findSettings(query) {
    const typed = matchWords(query), q = String(query == null ? "" : query).trim().toLowerCase();
    return SETTINGS.filter(s => wordsMatch(q, s.name, s.words))
      .map((s, i) => ({ s, i, n: wordHits(typed, s.name), r: s.name.toLowerCase().startsWith(q) ? 0 : 1 }))
      .sort((a, b) => b.n - a.n || a.r - b.r || a.i - b.i).map(x => x.s);
  }

  /** The extra word that made a row match, when its name doesn't show why ("Change keys" for "bright": "brightness"). */
  function hiddenWord(query, name, extra) {
    const inName = matchWords(name), have = matchWords(extra);
    for (const typed of matchWords(query)) {
      if (inName.some(w => w.startsWith(typed))) continue;
      const word = have.find(w => w === typed) || have.find(w => w.startsWith(typed) && !w.startsWith("--"));
      if (word && !inName.some(w => w.length >= 3 && (word.startsWith(w) || w.startsWith(word)))) return word.replace(/^--/, "");
    }
    return "";
  }

  return { parse, offer, hiddenWord, tokenize, words, minutesText, SETTINGS, wordsMatch, wordsRank, findSettings };
})();

if (typeof module !== "undefined" && module.exports) module.exports = Commands;
