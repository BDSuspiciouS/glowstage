"""Check the real Glowstage window, not the browser preview: JavaScript errors while the page
loads, and whether the main parts show up with the app's real data.

The app has to run with WebView2's debugging port open (a developer check, on this PC only):

    set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333
    pythonw Glowstage.pyw --minimized
    python tools/window_check.py 9333 [screenshot.png] [--a11y]

It reloads the page, collects every error and warning the page reports, runs a few checks on
Home, the effects panel and Setup, and prints a summary (exit code 1 when something is wrong).
--a11y also lists every control a screen reader can't name, from Chromium's accessibility tree, and what the page's
own markup gives away: switches without role=switch, controls nested in controls, targets under 24 px, and
controls that show no focus ring when reached with Tab.
--a11y (or --layout alone) also scans every page, the sheet and the dialogs for broken layouts: controls far too tall,
text stacked a word per line, content wider than its container or than the window, text squeezed to nothing and
overlapping controls (tools/layout_check.py). --layout-narrow adds the same scan with the window 600 px wide.
Only the standard library: a tiny WebSocket client for the DevTools protocol.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).parent))
import layout_check  # noqa: E402  (the layout checks, next to this file)


WAIT = 10       # seconds the window gets for one answer
SLOW = 3        # seconds: an answer that took longer is listed, so a check that failed once can be looked into


class NoAnswer(RuntimeError):
    """The window didn't answer in time; says what it was asked."""


class DevTools:
    def __init__(self, ws_url: str):
        u = urlparse(ws_url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=WAIT)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.decode(errors="replace"))
        self.next_id = 0
        self.events: list[dict] = []
        self.slow: list[str] = []
        self.buf, self.at = bytearray(), 0      # what came in, and how far the message being read has got

    def _read(self, n: int) -> bytes:
        while len(self.buf) < self.at + n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        self.at += n
        return bytes(self.buf[self.at - n:self.at])

    def _send(self, text: str) -> None:
        data = text.encode()
        head = bytearray([0x81])
        mask = os.urandom(4)
        if len(data) < 126:
            head.append(0x80 | len(data))
        elif len(data) < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", len(data))
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", len(data))
        self.sock.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self) -> dict:
        self.at = 0         # (a message that was cut off by a timeout is read again from its start: no byte of it is lost)
        message = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if b1 & 0x0F in (0x1, 0x0):
                message += payload
                if b1 & 0x80:
                    del self.buf[:self.at]
                    return json.loads(message)
            # (pings and the like: ignored)

    def call(self, method: str, **params) -> dict:
        self.next_id += 1
        wanted = self.next_id
        self._send(json.dumps({"id": wanted, "method": method, "params": params}))
        while True:
            msg = self._recv()
            if msg.get("id") == wanted:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def listen(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        self.sock.settimeout(0.2)
        while time.monotonic() < end:
            try:
                msg = self._recv()
            except (socket.timeout, TimeoutError):
                continue
            if "method" in msg:
                self.events.append(msg)
        self.sock.settimeout(WAIT)

    def js(self, expression: str, what: str = ""):
        what = what or " ".join(expression.split())[:80]
        start = time.monotonic()
        try:
            r = self.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        except TimeoutError:
            raise NoAnswer(f"no answer within {WAIT} seconds: {what}") from None
        took = time.monotonic() - start
        if took > SLOW:
            self.slow.append(f"{what}: {took:.1f} s")
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "error"))
        return r["result"].get("value")


CHECKS = r"""
(async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const ready = () => typeof S !== 'undefined' && S.data;
  for (let i = 0; i < 40 && !ready(); i++) await wait(250);
  const out = { loaded: !!ready() };
  if (!out.loaded) return out;
  const q = s => document.querySelector(s);
  out.version = (S.data.about || {}).version;
  out.lights = S.data.devices.length;
  out.lightCards = document.querySelectorAll('#page-home .tile').length;
  out.presets = document.querySelectorAll('#page-home .preset').length;
  out.homeButtons = ['#all-color', '#timers', '#all-power'].filter(s => !q(s));
  out.whatsNewCard = !!q('.note-new');
  out.pipette = 'EyeDropper' in window && !q('#eyedropper').hidden;
  openSearch(); await wait(150);
  out.searchRows = document.querySelectorAll('.qs-row').length;
  closeSearch();
  q('#all-color').click(); await wait(300);
  switchTab('effects'); await wait(300);
  out.effects = [...document.querySelectorAll('#fx-grid .fx-card')].map(c => c.dataset.fx);
  closeSheet();
  go('setup'); await wait(500);
  out.setup = [...document.querySelectorAll('#settings-body h3')].map(h => h.textContent);
  out.setupIds = ['set-lights', 'set-automatic', 'set-schedule', 'set-phone', 'set-backups', 'set-keyboard', 'set-app']
    .filter(id => !document.getElementById(id));
  const b = await window.pywebview.api.list_backups();
  out.backups = b.ok ? b.result.map(x => `${x.file}: ${x.ok ? x.presets + ' presets' : 'unreadable'}`) : b.error;
  const dsp = await window.pywebview.api.list_displays();
  out.displays = dsp.ok ? dsp.result.options.map(o => o.name) : dsp.error;
  go('home'); await wait(200);
  return out;
})()
"""


CONTROLS = {"button", "checkbox", "switch", "slider", "textbox", "combobox", "link", "tab", "menuitem",
            "radio", "spinbutton", "listbox", "searchbox"}


def unnamed_controls(d: DevTools) -> list[str]:
    """Controls a screen reader can't name (no text, label or aria-label), as HTML snippets."""
    d.call("DOM.getDocument", depth=1)
    out = []
    for node in d.call("Accessibility.getFullAXTree").get("nodes", []):
        role = (node.get("role") or {}).get("value", "")
        name = str((node.get("name") or {}).get("value", "")).strip()
        if node.get("ignored") or role not in CONTROLS or name or "backendDOMNodeId" not in node:
            continue
        try:
            html = d.call("DOM.getOuterHTML", backendNodeId=node["backendDOMNodeId"]).get("outerHTML", "")
        except RuntimeError:
            html = "?"
        out.append(f"{role}: {html[:160]}")
    return out


# What the markup alone shows, per view: run in the page (the keyboard walk uses real Tab key presses).
MARKUP_CHECKS = r"""
(() => {
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const tag = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && el.className.baseVal === undefined ? '.' + String(el.className).split(' ')[0] : '');
  const out = [];
  const controls = [...document.querySelectorAll('button, input, select, textarea, [role=button], [role=slider], [role=tab], [role=radio], [tabindex="0"]')]
    .filter(el => vis(el) && el.type !== 'hidden');
  for (const el of controls) {
    const r = el.getBoundingClientRect();
    if ((r.width < 24 || r.height < 24) && el.type !== 'color' && !el.closest('label')) out.push(`small target ${Math.round(r.width)}x${Math.round(r.height)}: ${tag(el)}`);
    if (el.matches('input[type=checkbox].switch') && el.getAttribute('role') !== 'switch') out.push('switch without role=switch: ' + tag(el));
    if (el.parentElement && el.parentElement.closest('button, [role=button]')) out.push('control inside a button: ' + tag(el));
  }
  for (const el of document.querySelectorAll('svg')) {
    if (vis(el) && !el.closest('[aria-hidden=true], [role=img]') && !el.getAttribute('aria-label')) out.push('svg not hidden from screen readers: ' + tag(el.parentElement));
  }
  return [...new Set(out)];
})()
"""

FOCUS_WALK = r"""
(() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  window.__walked = window.__walked || new WeakSet();
  if (window.__walked.has(el)) return { repeat: true };
  window.__walked.add(el);
  const cs = getComputedStyle(el);
  const ring = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0;
  const shadow = cs.boxShadow !== 'none';
  return { ok: ring || shadow, name: el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + '.' + String(el.className).split(' ')[0] };
})()
"""


def key_press(d: DevTools, key: str, code: str, vk: int, shift: bool = False) -> None:
    for kind in ("rawKeyDown", "keyUp"):
        d.call("Input.dispatchKeyEvent", type=kind, key=key, code=code, windowsVirtualKeyCode=vk, modifiers=8 if shift else 0)


def focus_walk(d: DevTools, limit: int = 120) -> list[str]:
    """Tab through the current view with real key presses and list controls that show no focus ring."""
    d.js("document.activeElement && document.activeElement.blur(); window.__walked = new WeakSet(); true")
    missing = []
    for _ in range(limit):
        key_press(d, "Tab", "Tab", 9)
        info = d.js(FOCUS_WALK)
        if info and info.get("repeat"):
            break                                    # (the order came round again)
        if info and not info["ok"]:
            missing.append(info["name"])
    return missing


VIEWS = {
    "home": "go('home')",
    "effects": "(async () => { document.querySelector('#all-color').click(); await new Promise(r => setTimeout(r, 300)); switchTab('effects'); })()",
    "color": "switchTab('color')",
    # Setup shows one tab at a time: every tab is walked
    **{f"setup: {tab}": f"(async () => {{ closeSheet(); go('setup'); showSetupTab('{tab}'); }})()" for tab in layout_check.SETUP_TAB_IDS},
    # the dialogs: opened to be looked at, closed again without starting anything
    "focus timer": "(async () => { go('home'); openFocus(); })()",
    "breathe": "(async () => { closeModal(); openBreathe(); })()",
    "sleep timer": "(async () => { closeModal(); openSleepTimer(); })()",
    "search": "(async () => { closeModal(); openSearch(); })()",
}
# Dialogs that only show something: opened one after the other to read what they say (nothing is pressed in them)
DIALOGS = ["openCycle()", "openCountdown()", "openFocus()", "openBreathe()", "openSleepTimer()", "openSavePreset()",
           "openFromCode()", "openPresetMenu(S.data.presets[0])", "openShowLights()", "openHistory()", "openChanges()",
           "openAutomatic()", "openKeys()", "openBackups()", "openGroupDialog(null)",
           "openUseLook((S.data.devices[0] || {}).id)"]
# Text that is a slip of the program instead of words: something that isn't text was put on the page. With every fold open.
BROKEN = r"""
(where => {
  const bad = /\[object |\bundefined\b|\bNaN\b|^(null|false|true)$/, out = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) if (!/^(SCRIPT|STYLE)$/.test(n.parentElement.tagName) && bad.test(n.data.trim())) out.add(n.data.trim().slice(0, 80));
  for (const e of document.querySelectorAll('[aria-label], [title], [placeholder]'))
    for (const a of ['aria-label', 'title', 'placeholder']) if (bad.test(e.getAttribute(a) || '')) out.add(`${a}: ${e.getAttribute(a).slice(0, 80)}`);
  return [...out].map(t => `(${where}) ${t}`);
})
"""
CLOSE = "(async () => { try { closeSearch(); } catch (e) {} try { closeModal(); } catch (e) {} closeSheet(); go('home'); })()"


def broken_text(d: DevTools) -> list[str]:
    """What the pages, the tabs of Setup and the dialogs say that isn't words (see BROKEN), and which of them didn't answer."""
    asks = []
    for view in ("home", "presets", "show", *(f"setup: {t}" for t in layout_check.SETUP_TAB_IDS)):
        page, _, tab = view.partition(": ")
        asks.append((view, f"(async () => {{ go('{page}'); {f"showSetupTab('{tab}');" if tab else ''} await new Promise(r => setTimeout(r, 250)); "
                           f"return ({BROKEN})('{view}'); }})()"))
    for call in DIALOGS:
        name = call.split("(")[0]
        asks.append((name, f"(async () => {{ await {call}; await new Promise(r => setTimeout(r, 150)); const t = ({BROKEN})('{name}'); "
                           f"try {{ closeModal(); }} catch (e) {{}} return t; }})()"))
    found = []
    for name, js in asks:
        try:
            found += [f"broken text {line}" for line in d.js(js, name) or []]
        except NoAnswer as e:           # (say which one, and look at the others too)
            found.append(str(e))
    d.js(CLOSE, "close everything")
    return list(dict.fromkeys(found))


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9333
    shot = next((a for a in sys.argv[2:] if a.endswith(".png")), "")
    pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5))
    page = next((p for p in pages if p.get("type") == "page" and "index.html" in p.get("url", "")), None)
    if not page:
        print("No Glowstage page found:", [p.get("url") for p in pages])
        return 1
    d = DevTools(page["webSocketDebuggerUrl"])
    d.call("Runtime.enable")
    d.call("Log.enable")
    d.call("Page.enable")
    d.events.clear()
    d.call("Page.reload", ignoreCache=True)
    d.listen(4.0)
    try:
        result = d.js(CHECKS)
    except RuntimeError as e:
        result = {"error": str(e)}
    problems = []
    for e in d.events:
        m, p = e["method"], e.get("params", {})
        if m == "Runtime.exceptionThrown":
            det = p.get("exceptionDetails", {})
            problems.append("exception: " + (det.get("exception", {}).get("description") or det.get("text", "")).split("\n")[0])
        elif m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "warning", "assert"):
            problems.append(f"console.{p['type']}: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", [])))
        elif m == "Log.entryAdded" and p.get("entry", {}).get("level") in ("error", "warning"):
            problems.append(f"log {p['entry']['level']}: {p['entry'].get('text', '')} {p['entry'].get('url', '')}")
    if result.get("loaded"):
        problems += broken_text(d)
    if "--a11y" in sys.argv:
        d.call("Accessibility.enable")
        for view, js in VIEWS.items():
            try:
                d.js(js, f"open {view}")
            except NoAnswer as e:
                problems.append(str(e))
                continue
            time.sleep(0.8)
            for line in dict.fromkeys(unnamed_controls(d)):
                problems.append(f"no name ({view}) {line}")
            for line in d.js(MARKUP_CHECKS) or []:
                problems.append(f"markup ({view}) {line}")
            for name in focus_walk(d):
                problems.append(f"no focus ring ({view}) {name}")
        d.js(CLOSE)
    if "--a11y" in sys.argv or "--layout" in sys.argv:
        # layout sanity (see layout_check.py); --layout-narrow adds a pass with the window 600 px wide
        problems += layout_check.layout_problems(d, narrow="--layout-narrow" in sys.argv, dialogs=DIALOGS)
    if shot:
        try:
            png = d.call("Page.captureScreenshot", format="png").get("data", "")
            open(shot, "wb").write(base64.b64decode(png))
        except Exception as e:     # (a hidden window may have nothing to show)
            problems.append(f"no screenshot: {e}")
    print(json.dumps({"checks": result, "slow": d.slow, "problems": problems}, indent=2))
    bad = problems or not result.get("loaded") or result.get("homeButtons") or result.get("setupIds")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
