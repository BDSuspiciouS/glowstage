"use strict";
// Runs the phone page's own script (glowstage/ui/phone.html) outside a browser, with a stand-in for the page and for the
// PC, to see what a home screen shortcut does. Usage: node phone_quick_runner.js <phone.html> <address, such as /?k=abc&do=alloff>
// Prints one JSON object: the requests it made, the address afterwards, and the toast. Environment: SHOW_RUNNING=1 (the
// light show is on), PC_REFUSES=1 (Glowstage answers every action with "There's no such preset").
const fs = require("fs"), vm = require("vm");
const [file, address] = process.argv.slice(2);
const html = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
const code = /<script>([\s\S]*?)<\/script>/.exec(html)[1];
const url = new URL(address, "http://127.0.0.1:8000");
const out = { requests: [], toast: "", banner: "", replaced: [] };

const loc = { origin: url.origin, search: url.search, pathname: url.pathname, hash: url.hash, href: url.href };
const texts = {};
const element = id => {
  const store = { classList: { add() {}, remove() {}, toggle() {}, contains: () => false }, dataset: {}, style: {}, children: [] };
  const proxy = new Proxy(function () {}, {
    get(_, name) {
      if (name === Symbol.iterator) return function* () {};
      if (name === "textContent") return texts[id] || "";
      if (name in store) return store[name];
      return () => proxy;
    },
    set(_, name, value) { if (name === "textContent") texts[id] = String(value); else store[name] = value; return true; },
    apply: () => proxy,
  });
  return proxy;
};
const els = {};
const document = {
  getElementById: id => els[id] || (els[id] = element(id)), createElement: () => element("new"), addEventListener() {},
  hidden: false, activeElement: null, body: element("body"), head: { append(s) { if (s.src === "phone-mock.js") { try { vm.runInContext(fs.readFileSync(require("path").join(require("path").dirname(file), "phone-mock.js"), "utf8"), ctx); } catch (e) { out.crash = String(e); } timeout(() => s.onload && s.onload(), 0); } } },
};
const history = { replaceState(_s, _t, path) { out.replaced.push(path); loc.search = new URL(path, "http://127.0.0.1:8000").search; } };
const state = { show: !!process.env.SHOW_RUNNING, on: 0, count: 0, free: 0, brightness: 0, presets: [], active: "", groups: [], lights: [], looks: [], current: {}, notes: [], now: 0,
  sound: {}, sleep: null, focus: {}, breathe: { patterns: [], lengths: [] }, countdown: { items: [], choices: [] } };
const fetch = async (path, init = {}) => {
  const u = new URL(path, "http://127.0.0.1:8000");
  const body = init.body ? JSON.parse(init.body) : null;
  out.requests.push({ path: u.pathname, key: u.searchParams.get("k"), method: init.method || "GET", body });
  const ok = !(process.env.PC_REFUSES && body);
  const answer = body ? { ok: true, state } : state;       // (Glowstage answers a state request with the state itself)
  return { status: ok ? 200 : 400, ok, json: async () => (ok ? answer :{ ok: false, error: "There's no such preset" }) };
};
// The run lasts 400 ms of the page's own time, long enough for everything it sets going to happen: that time is
// counted from the waits the page asks for, not from the clock, so a busy PC (where timers go off late) gives the
// same answer. Once nothing is left that could still happen inside it (no timer of the page, or of the sample
// backend's wait, is due before 400 ms), the run ends. What is due later never happens here.
const RUN_FOR = 400;
let now = 0;
const pending = new Set();
const quiet = () => { if (!pending.size) finish(); };
const timeout = (fn, ms, ...args) => {
  const delay = Number(ms) || 0, due = now + delay;
  if (due >= RUN_FOR) return 0;
  const timer = setTimeout(() => { pending.delete(timer); now = Math.max(now, due); fn(...args); setImmediate(quiet); }, delay);
  pending.add(timer);
  return timer;
};
const untimeout = timer => { pending.delete(timer); clearTimeout(timer); setImmediate(quiet); };
const ctx = { location: loc, history, document, fetch, console, URLSearchParams, URL, AbortController, setTimeout: timeout, clearTimeout: untimeout, setInterval: () => 0,
  clearInterval() {}, Date, JSON, Math, Object, Set, Map, Array, String, Number, Promise, Error, TypeError, encodeURIComponent, decodeURIComponent,
  RegExp, Symbol, Intl, Response, DOMException, navigator: {}, requestAnimationFrame() {}, matchMedia: () => ({ matches: false }), innerWidth: 400 };
ctx.window = ctx;
vm.createContext(ctx);
try { vm.runInContext(code, ctx); } catch (e) { out.crash = String(e && e.stack || e); }
function finish() {
  out.toast = texts.toast || "";
  out.banner = texts.banner || "";
  out.search = loc.search;
  console.log(JSON.stringify(out));
  process.exit(0);
}
setTimeout(finish, 20000);      // (something keeps asking for time: end anyway)
setImmediate(quiet);
