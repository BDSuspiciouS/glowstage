"use strict";
// Runs glowstage/ui/phone-mock.js outside a browser: a few requests the phone page makes, and what the sample backend answers.
// Usage: node phone_mock_runner.js <path to phone-mock.js> <query string such as ?mock&countdownring>; prints one JSON object.
const [file, search] = process.argv.slice(2);
globalThis.window = globalThis;
// (the sample backend waits 60 to 180 ms before each answer, to feel like a network; this run only reads the answers, so a short wait is none)
const realSetTimeout = globalThis.setTimeout;
globalThis.setTimeout = (fn, ms, ...args) => realSetTimeout(fn, ms < 250 ? 0 : ms, ...args);
globalThis.location = { search, href: "http://localhost:8000/phone.html" + search, origin: "http://localhost:8000" };
require(file);
const get = async path => (await fetch(path + "?k=")).json();
const post = async body => (await fetch("/api/do?k=", { method: "POST", body: JSON.stringify(body) })).json();
(async () => {
  const out = { first: await get("/api/state").catch(e => ({ failed: e.name + ": " + e.message })) };
  if (out.first.failed) return console.log(JSON.stringify(out));
  const names = s => s.countdown.items.map(i => `${i.name}:${i.state}`);
  out.start = names((await post({ do: "countdown", action: "start", minutes: 5 })).state);
  const ring = out.first.countdown.items.find(i => i.state === "ringing");
  out.done = ring ? names((await post({ do: "countdown", action: "done", id: ring.id })).state) : null;
  for (let n = 0; n < 4; n++) out.full = await post({ do: "countdown", action: "start", minutes: 3 });
  const first = (await get("/api/state")).countdown.items[0];
  out.stop = names((await post({ do: "countdown", action: "stop", id: first.id })).state);
  const preset = await post({ do: "preset", name: "Movie night" });
  out.preset = { active: preset.state.active, canUndo: preset.state.canUndo, last: preset.state.lastChange.what };
  const undone = await post({ do: "undo" });
  out.undo = { active: undone.state.active, canRedo: undone.state.canRedo };
  out.light = (await post({ do: "light", id: "kb", on: false })).state.lights.find(l => l.id === "kb").on;
  out.bad = await post({ do: "explode" });
  out.changes = (await get("/api/changes")).changes.length;
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ error: String(e && e.stack || e) })); process.exit(1); });
