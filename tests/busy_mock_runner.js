"use strict";
// Runs glowstage/ui/phone-mock.js outside a browser for tests/test_busy.py: the busy button's requests and what the sample
// backend answers. Usage: node busy_mock_runner.js <path to phone-mock.js> <query string such as ?mock&busy>; prints one JSON object.
const [file, search] = process.argv.slice(2);
globalThis.window = globalThis;
globalThis.location = { search, href: "http://localhost:8000/phone.html" + search, origin: "http://localhost:8000" };
require(file);
const get = async path => (await fetch(path + "?k=")).json();
const post = async body => (await fetch("/api/do?k=", { method: "POST", body: JSON.stringify(body) })).json();
(async () => {
  const said = async body => { const r = await post(body); return r.state ? r.state.busy : r; };    // (a refused one is the answer itself)
  const out = { first: (await get("/api/state")).busy };
  out.toggle = await said({ do: "busy", action: "toggle" });
  out.toggleAgain = await said({ do: "busy", action: "toggle" });
  out.minutes = await said({ do: "busy", action: "busy", minutes: 45 });
  out.free = await said({ do: "busy", action: "free" });
  out.badMinutes = await post({ do: "busy", action: "busy", minutes: 0 });
  out.badAction = await post({ do: "busy", action: "explode" });
  out.canUndo = (await get("/api/state")).canUndo;
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ error: String(e && e.stack || e) })); process.exit(1); });
