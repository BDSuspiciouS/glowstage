"""Phone remote: a small page on your phone (same Wi-Fi) to switch the lights on and off, set the
brightness, pick a preset, a color or a look, start the light show, the focus timer, a countdown, a breathing
exercise or the sleep timer, switch the sound alerts on or off, find the PC's lights with a warm pulse, or
light the room in the colors of a photo you take there and then
(Setup → Phone remote).

Off until you switch it on. Then Glowstage listens on your home network, on a port it keeps
(a new one if that's taken), and answers only to its secret link: the code in Setup, which
carries a random key. Without the key every request is refused; "New link" makes the old one
stop working. Windows asks once whether Glowstage may use the network: allow it on private
networks.
"""

from __future__ import annotations

import base64
import datetime
import functools
import hashlib
import hmac
import http.client
import json
import logging
import math
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import effects, signals
from .attention import telling
from .breathe import LENGTHS, PATTERNS, pattern_id
from .busy import clean_minutes as busy_minutes
from .countdown import CHOICES as COUNTDOWN_CHOICES, MAX_COUNTDOWNS
from .looked import Looked
from .netwatch import how_long
from .paths import UI_DIR
from .devices.net import QuickHTTPServer, body_size

log = logging.getLogger(__name__)

PAGE = UI_DIR / "phone.html"
MAX_BODY = 4096
PHOTO_PATH = "/api/picture"     # a photo from the phone (shrunk there first; palette.PHOTO_BYTES at most)
PRESET_NAME = 40                # the longest preset name the phone can give
LINK_STEP = 10                  # "brighter" and "darker" by link (the same step as the hotkeys)
GROUPS = (("pc", "PC"), ("room", "Room"))
ICON_SIZES = ("180", "192", "512")   # the home screen icon: iPhone, Android, and the large one
MINE = "g:"                     # the key of one of your own groups on the phone: "g:" and its name
HEX = re.compile(r"#[0-9a-fA-F]{6}")
HEAD_MAX = 16 * 1024            # the request line and headers of one request: a phone sends a few hundred bytes
CONNECTION_DEADLINE = 30.0      # seconds one connection may last in all: a client that drips a byte at a time is cut off
# What every answer tells the browser (the page holds the key, so nothing may frame it, cache it or pass it on):
# no framing (clickjacking), no guessing at types, no Referer, nothing stored.
BASE_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; "
               "form-action 'none'")

# The looks the phone offers: the everyday animations, the calm ones, the two that follow the world
# outside (the weather, the app you're in) and Screen sync, with the colors the tile is drawn in.
# Not "Same as another light" either: it needs a light to follow, and a tap on a look takes no options.
# Not the game looks, typing ripples or the music looks: those follow something else (a game, the
# keyboard, sound) and make no sense as a tap on a phone (the light show button covers music). In the
# order the page shows them: colorful, calm, seasonal, then the ones that follow something. The names
# come from effects.py, so a rename there shows here.
LOOKS = (
    ("rainbow", ("#ff3b5c", "#ffb03b", "#3bff8a", "#3bc8ff", "#8a5bff")),
    ("wave", ("#00e5ff", "#7c4dff", "#ff3bd2")),
    ("comet", ("#101426", "#00e5ff", "#ffffff")),
    ("gradient", ("#7c4dff", "#00e5ff")),
    ("plasma", ("#ff1ea8", "#6a3cff", "#00d7ff")),
    ("breathing", ("#7c4dff", "#1d1530")),
    ("twinkle", ("#0b1030", "#bcd4ff", "#7c4dff")),
    ("aurora", ("#2bff9a", "#2bd3ff", "#8a4bff")),
    ("ocean", ("#001255", "#0046a0", "#0096a5")),
    ("lava", ("#ff6908", "#aa0818", "#e11478")),
    ("fire", ("#ffd25a", "#ff5a00", "#8a1500")),
    ("candle", ("#ffbe3c", "#eb6406", "#3c0c00")),
    ("sunset", ("#e84604", "#ee388a", "#3e2ed0")),
    ("fireflies", ("#031a20", "#b0dc34", "#052630")),
    ("storm", ("#1a2236", "#3a4a70", "#e1ebff")),
    ("snow", ("#07103a", "#4a6aa8", "#e6f0ff")),
    ("rain", ("#0d1526", "#324a78", "#96beff")),
    ("matrix", ("#010403", "#00e641", "#cdffd7")),
    ("starfield", ("#020414", "#5a78d0", "#ecf2ff")),
    ("disco_ball", ("#05050c", "#fffaf0", "#aaa8a0")),
    ("string_lights", ("#f01810", "#18be34", "#ffa018", "#1846ff")),
    ("candy_cane", ("#de1224", "#fff6ee", "#de1224")),
    ("fireworks", ("#05051a", "#ff3c5a", "#ffd24a", "#3cb4ff")),
    ("daylight", ("#ffe6cc", "#ff8a3a", "#ffc27a")),
    ("weather", ("#ffd98a", "#7fa6d6", "#5b6d8c")),
    ("windows_accent", ("#0078d4", "#4cc2ff", "#005a9e")),
    ("app_color", ("#5865f2", "#1db954", "#0078d4")),
    ("album_colors", ("#c98a4b", "#b0647a", "#5865a8")),
    ("screen", ("#3a6bff", "#ff8a3a", "#2bd3c4")),
)
FOCUS_ACTIONS = ("start", "skip", "stop")
COUNTDOWN_ACTIONS = ("start", "stop", "done")
BREATHE_ACTIONS = ("start", "stop")
BUSY_ACTIONS = ("busy", "free", "toggle")
FIND_COLOR = "#ff9a3c"          # "Find me": a warm amber pulse (attention.notify) to spot the PC's lights
FIND_ROUNDS = 3
SHORTCUTS_MAX = 4               # what Android shows when you long-press the home screen icon
SHORTCUT_PRESETS = 2            # of those, up to this many are your first presets (the order the phone shows them)
PAUSES = {"hour": 60, "tomorrow": "tomorrow"}      # what the phone can pause the automatic looks for
NOTES_MAX = 4                   # the lines at the top of the phone page: the first few, in the order that needs you first
SCHEDULE_AHEAD = 2 * 3600       # a schedule is a line on the phone only when it is this close (seconds)


def whole(value) -> int | None:
    """A whole number from what the phone sent: an int, or a float or string that is one; None for
    anything else (true/false, text, NaN, infinity), so a strange value is a plain "no", not Python's words."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value == int(value) else None
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,9}", value.strip()):     # (plain digits: "--5" or "²" must be a "no", not an error)
        return int(value.strip())
    return None


class HeadTooBig(http.client.HTTPException):
    """The request line and headers are longer than HEAD_MAX (answered with 431)."""


class _HeadReader:
    """The reading side of a connection, cut off when the request line and the headers together pass
    `limit` bytes: Python allows 100 headers of 64 KB each, enough for a flood of connections to eat memory.
    The body after the headers is read as before (its own limit is Content-Length)."""

    def __init__(self, raw, limit: int):
        self._raw, self._left, self._in_head = raw, limit, True

    def readline(self, size: int = -1):
        if not self._in_head:
            return self._raw.readline(size)
        most = self._left + 1
        line = self._raw.readline(most if size is None or size < 0 else min(size, most))
        self._left -= len(line)
        if self._left < 0:
            raise HeadTooBig("The request head is too long")
        if line in (b"\r\n", b"\n", b""):
            self._in_head = False
        return line

    def read(self, size: int = -1):
        self._in_head = False
        return self._raw.read(size)

    def __getattr__(self, name):
        return getattr(self._raw, name)


def page_policy(html: bytes) -> str:
    """The Content-Security-Policy of the phone page: its one inline script is allowed by its hash (so
    an injected script isn't), nothing loads from anywhere but this PC, and it can't be framed. The
    page's own styles stay inline. The hash is made from the page as shipped, so it follows every edit."""
    text = html.replace(b"\r\n", b"\n").replace(b"\r", b"\n")      # (a browser reads line ends as \n)
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(code).digest()).decode() + "'"
                      for code in re.findall(rb"<script>(.*?)</script>", text, re.S))
    return ("default-src 'none'; script-src " + (hashes or "'none'") + "; style-src 'unsafe-inline'; "
            "img-src 'self' blob:; connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'")


LAN_IP_CACHE = 30.0      # seconds a Remote keeps the answer of lan_ip()


def lan_ip() -> str:
    """This PC's address on the home network ("" when there's none)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))          # (nothing is sent: it only picks the way out)
            ip = s.getsockname()[0]
    except OSError:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            return ""
    return "" if ip.startswith(("127.", "0.")) else ip


class Remote:
    def __init__(self, manager, config, on_change=None, host: str = "0.0.0.0"):
        self.manager = manager
        self.host = host                            # (the home network; tests use 127.0.0.1)
        self.config = config
        self.on_change = on_change or (lambda: None)
        self._server: ThreadingHTTPServer | None = None
        self.error = ""
        self._qr: tuple[str, str] = ("", "")       # (url, svg)
        # (without a network the answer can take seconds, and the window asks every second: looked up on a thread of its own)
        self._ip = Looked(lambda: lan_ip(), "", every=LAN_IP_CACHE, name="remote-address")

    @property
    def settings(self) -> dict:
        return self.config.data.setdefault("remote", {"on": False, "port": 0, "token": ""})

    # ---- on and off -------------------------------------------------------------------------

    def start(self) -> None:
        if self.settings.get("on") and self._server is None:
            self._listen()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def set_on(self, on: bool) -> None:
        self.settings["on"] = bool(on)
        if on and not self.settings.get("token"):
            self.settings["token"] = secrets.token_urlsafe(16)
        self.config.save_soon()
        self.stop()
        self.error = ""
        self._ip.again()            # (switched on again: look at the network afresh)
        if on:
            self._listen()
        self.on_change()

    def new_link(self) -> None:
        """A new key: the old link (and any phone that has it) stops working."""
        self.settings["token"] = secrets.token_urlsafe(16)
        self.config.save_soon()
        self.on_change()

    def url(self) -> str:
        if not self._server:        # (the phone remote is off: nothing to look up)
            return ""
        ip = self._ip.get() if self.host == "0.0.0.0" else self.host
        if not ip:
            return ""
        return f"http://{ip}:{self._server.server_address[1]}/?k={self.settings['token']}"

    def describe(self) -> dict:
        url = self.url()
        looking = self.host == "0.0.0.0" and not self._ip.known        # (not looked up yet: nothing to complain about)
        error = self.error or ("" if url or not self._server or looking else "This PC isn't on a network")
        # `api` + "/<action>?k=" + `key` is a link other apps can call (Setup builds them from this)
        api = url.split("/?k=")[0] + "/do" if url else ""
        return {"on": bool(self.settings.get("on")), "url": url, "error": error,
                "api": api, "key": self.settings.get("token", "") if url else ""}

    def qr_svg(self) -> str:
        """The link as a QR code (made once per link)."""
        url = self.url()
        if not url:
            return ""
        if self._qr[0] != url:
            from .qr import QR
            self._qr = (url, QR(url).svg())
        return self._qr[1]

    # ---- the server --------------------------------------------------------------------------

    def _listen(self) -> None:
        remote = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10        # (a connection that sends half a request is closed, not kept forever)

            def setup(self):
                super().setup()
                self.rfile = _HeadReader(self.rfile, HEAD_MAX)
                # (every wait above is 10 seconds, but a client can drip a byte in each: the connection as a whole ends too)
                self._cut = threading.Timer(CONNECTION_DEADLINE, self._cut_off)
                self._cut.daemon = True
                self._cut.start()

            def _cut_off(self):
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            def finish(self):
                self._cut.cancel()
                super().finish()

            def handle_one_request(self):
                try:
                    super().handle_one_request()
                except HeadTooBig:      # (the request line itself was too long: the headers are answered by parse_request)
                    self.close_connection = True
                    self.request_version, self.requestline, self.command = "HTTP/1.0", "", None
                    self.send_error(431, "Request header too large")
                except OSError:         # (the client went away, or the connection was cut off: nothing to answer, nothing to print)
                    self.close_connection = True

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", getattr(self, "_policy", None) or BASE_POLICY)
                super().end_headers()

            def _key_ok(self) -> bool:
                key = (parse_qs(urlparse(self.path).query).get("k") or [""])[0]
                token = remote.settings.get("token") or ""
                return bool(token) and hmac.compare_digest(key.encode(), token.encode())

            def _send(self, code: int, body: bytes, kind: str, policy: str = "") -> None:
                self._policy = policy
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, data, code: int = 200) -> None:
                self._send(code, json.dumps(data).encode(), "application/json")

            def do_GET(self):
                path = urlparse(self.path).path
                if not self._key_ok():
                    return self._send(403, OLD_LINK, "text/html; charset=utf-8")
                if path.startswith("/do/"):
                    return self._link(path)
                if path == "/":
                    page = remote.page()
                    return self._send(200, page, "text/html; charset=utf-8", page_policy(page))
                if path == "/api/state":
                    return self._json(remote.state())
                if path == "/api/changes":
                    return self._json(remote.changes())
                if path == "/manifest.webmanifest":
                    return self._send(200, remote.manifest(), "application/manifest+json")
                if path == "/icon.png":
                    size = (parse_qs(urlparse(self.path).query).get("s") or [""])[0]
                    return self._send(200, home_icon(int(size) if size in ICON_SIZES else 192), "image/png")
                self._send(404, b"", "text/plain")

            def do_POST(self):
                from .palette import PHOTO_BYTES
                path = urlparse(self.path).path
                size = body_size(self.headers, PHOTO_BYTES if path == PHOTO_PATH else MAX_BODY)
                if size is None:
                    self.close_connection = True
                    return self._json({"ok": False, "error": "Too much"}, 413)
                if not self._key_ok():
                    # (what a phone with the old link sent is a small body: read first, so it sees the answer and not a
                    # reset. A big body from a stranger isn't read at all: it gets the answer and the connection is closed)
                    if size <= MAX_BODY:
                        self.rfile.read(size)
                    self.close_connection = True
                    return self._json({"ok": False, "error": "This link is no longer valid"}, 403)
                body = self.rfile.read(size) if size else b""   # (read first: an answer before that resets the connection)
                if path.startswith("/do/"):
                    return self._link(path)
                if path == PHOTO_PATH:
                    try:
                        colors = remote.photo(body)
                    except ValueError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    return self._json({"ok": True, "colors": colors, "state": remote.state()})
                if path != "/api/do":
                    return self._send(404, b"", "text/plain")
                try:
                    req = json.loads(body or b"{}")
                except (ValueError, RecursionError):        # (not JSON, not UTF-8, or nested too deep: no Python words in the answer)
                    return self._json({"ok": False, "error": "That isn't something the remote asks"}, 400)
                try:
                    remote.act(req)
                except ValueError as e:                     # (our own words: "Brightness goes from 1 to 100")
                    return self._json({"ok": False, "error": str(e)}, 400)
                except Exception:           # (anything else a strange request causes: an answer, never a dropped connection)
                    log.exception("Phone remote: a request failed")
                    return self._json({"ok": False, "error": "That didn't work"}, 400)
                self._json({"ok": True, "state": remote.state()})

            def _link(self, path: str) -> None:
                """A plain action link for other apps (Stream Deck, AutoHotkey, Home Assistant)."""
                try:
                    code, data = remote.link([unquote(p) for p in path[len("/do/"):].split("/")])
                except Exception:
                    log.exception("Phone remote: a link failed")     # (a bad request never ends the server)
                    code, data = 500, {"ok": False, "error": "Something went wrong"}
                self._json(data, code)

            def log_message(self, *args):   # (no line per request)
                pass

        server = None
        for port in (int(self.settings.get("port") or 0), 0):
            try:
                server = QuickHTTPServer((self.host, port), Handler)
                break
            except OSError:
                continue
        if server is None:
            self.error = "No free port to listen on"
            log.warning("Phone remote: %s", self.error)
            return
        server.daemon_threads = True
        self._server = server
        port = server.server_address[1]
        if port != self.settings.get("port"):
            self.settings["port"] = port
            self.config.save_soon()
        threading.Thread(target=server.serve_forever, name="phone-remote", daemon=True).start()
        log.info("Phone remote: listening on port %d", port)

    # ---- what the phone sees and does ----------------------------------------------------------

    def page(self) -> bytes:
        return PAGE.read_bytes()

    def manifest(self) -> bytes:
        """What a phone needs to put the page on its home screen as "Glowstage", with the app's
        icon, opening full screen like an app. It carries the key like the link itself does: the
        icon on the home screen opens the page with it."""
        k = quote(self.settings.get("token") or "", safe="")
        icons = [{"src": f"/icon.png?k={k}&s={s}", "sizes": f"{s}x{s}", "type": "image/png", "purpose": "any maskable"}
                 for s in ("192", "512")]
        return json.dumps({"name": "Glowstage", "short_name": "Glowstage", "start_url": f"/?k={k}", "scope": "/",
                           "display": "standalone", "background_color": "#0f1013", "theme_color": "#0f1013",
                           "icons": icons, "shortcuts": self.shortcuts(k)}).encode()

    def shortcuts(self, k: str) -> list[dict]:
        """The quick actions in the menu of a long press on the home screen icon (Android; iPhones ignore
        them): All off, All on, your first presets, then the light show and a 10 minute countdown, four at
        most. Each opens the page with the key and an action (`do=`), which the page runs once and then
        removes from the address. They have no icon of their own. Presets come from your list, so this is made per request."""
        def one(name: str, do: str, extra: str = "") -> dict:
            return {"name": name, "short_name": name[:12], "url": f"/?k={k}&do={do}{extra}"}
        found = [one(name, "preset", "&name=" + quote(name, safe="")) for name in self.manager.preset_names()[:SHORTCUT_PRESETS]
                 if isinstance(name, str) and name]
        quick = [one("All off", "alloff"), one("All on", "allon"), *found,
                 one("Light show", "show"), one("Countdown 10 minutes", "countdown10")]
        return quick[:SHORTCUTS_MAX]

    def state(self) -> dict:
        m = self.manager
        with m.lock:
            visible = [i for i in m.visible_ids() if i in m.states]
            locked = m.locked_ids()
            lights = [m.states[i] for i in visible if m.devices[i].online]
            # (the lights you leave alone: "on" and "count" say how it is, but the big switch, the
            # brightness and the group rows go by the lights their changes reach)
            free = [m.states[i] for i in visible if m.devices[i].online and i not in locked]
            rows = [{"id": i, "name": m.devices[i].name, "group": _group_of(m.devices[i]),
                     "on": m.states[i].on, "brightness": m.states[i].brightness,
                     "color": m.states[i].color, "online": bool(m.devices[i].online),
                     "locked": i in locked} for i in visible]
        on = [st for st in lights if st.on]
        on_free = [st for st in free if st.on]
        previews = m.preset_previews()
        names = {p["name"] for p in previews}
        # (the presets you used last, newest first, for the six on Home: names that still exist, nothing else)
        recent = list(dict.fromkeys(n for n in (m.config["settings"].get("recent_presets") or [])
                                    if isinstance(n, str) and n in names))[:m.RECENT_PRESETS]
        focus = m.focus.describe() or {}
        breathe = m.breathe.describe() or {}
        groups = []
        for key, name in GROUPS:
            mine = [r for r in rows if r["group"] == key]
            if not mine:
                continue                                  # (no lights in this group: no row)
            lit = [r for r in mine if r["on"] and r["online"] and not r["locked"]]
            groups.append({"key": key, "name": name, "on": bool(lit),
                           "brightness": round(sum(r["brightness"] for r in lit) / len(lit)) if lit else 0})
        for g in m.my_groups():                           # your own groups, after those two ("g:<name>")
            ids = set(g["ids"])
            mine = [r for r in rows if r["id"] in ids]
            if not mine:
                continue                                  # (all its lights are gone for now: no row)
            lit = [r for r in mine if r["on"] and r["online"] and not r["locked"]]
            groups.append({"key": MINE + g["name"], "name": g["name"], "on": bool(lit),
                           "brightness": round(sum(r["brightness"] for r in lit) / len(lit)) if lit else 0})
        return {
            "on": len(on), "count": len(lights), "free": len(on_free),
            "brightness": round(sum(st.brightness for st in on_free) / len(on_free)) if on_free else 0,
            "groups": groups, "lights": rows,
            "presets": [{k: p[k] for k in ("name", "effects", "colors", "off", "yours")} for p in previews],
            "recent": recent,
            "active": m.config["settings"].get("active_preset", ""),
            "show": m.show_running(),
            "current": _current(on_free),
            "looks": [{"id": i, "name": effects.EFFECTS[i].name, "colors": list(c)} for i, c in LOOKS],
            "focus": {"phase": focus.get("phase", ""), "label": focus.get("label", ""),
                      "text": focus.get("text", ""), "last": self._focus_line()},
            "breathe": {"phase": breathe.get("phase", ""), "label": breathe.get("label", ""),
                        "text": breathe.get("text", ""), "last": self._breathe_line(),
                        "patterns": [{"id": k, "name": p.name} for k, p in PATTERNS.items()],
                        "lengths": list(LENGTHS), "minutes": m.breathe.last()["minutes"]},
            "countdown": {"items": (m.countdown.describe() or {}).get("items", []), "choices": list(COUNTDOWN_CHOICES),
                          "ringing": m.countdown.ringing, "full": len(m.countdown.signature()) >= MAX_COUNTDOWNS},
            "sound": self._sound(),
            "busy": m.busy.describe(),
            "sleep": m.sleep.describe(),
            "canUndo": m.can_undo(),
            "canRedo": m.can_redo(),
            "lastChange": m.last_change(),      # (just the newest, like Home; the list is /api/changes, asked for when it opens)
            "notes": self._notes(),
            "now": time.time(),
            "colorblind": signals.active(m),     # ("Color-blind friendly signals": the page swaps its red for orange)
        }

    def changes(self) -> dict:
        """"Why did my lights change?": the last changes, newest first (when, what, and what did it)."""
        # (without "step", the window's way back: the phone has its own Undo and Redo)
        return {"ok": True, "changes": [{k: v for k, v in c.items() if k != "step"} for c in self.manager.change_log()]}

    def _sound(self) -> dict:
        """Sound alerts for the phone: the switch, the last alert heard ("Doorbell, 21:04" or ""), and
        what is wrong when it is on but can't listen ("" when nothing is)."""
        d = self.manager.soundalerts.describe()
        last = d["last"]
        problem = ""
        if d["on"]:
            problem = "The microphone isn't there" if d["missing"] else str(d["error"] or "")[:120]
        out = {"on": bool(d["on"]), "last": f"{last['label']}, {last['at']}" if last else "", "problem": problem}
        clapping = getattr(self.manager, "clap", None)
        if clapping is not None:
            # (two claps heard are the last thing heard too, when they are newer than the last alert: "Two claps, 21:09")
            c = clapping.describe()
            out["clap"] = bool(c["on"])
            if c["heard"] and (not last or c["heard"].get("when", 0) >= last.get("when", 0)):     # (by the moment, not "HH:MM": 00:05 is after 23:58)
                out["last"] = f"Two claps, {c['heard']['at']}"
            if c["on"] and not d["on"] and not problem:
                out["problem"] = "The microphone isn't there" if c["missing"] else str(c["error"] or "")[:120]
        return out

    _now = staticmethod(datetime.datetime.now)      # (the clock of the schedule line: the tests set their own)

    def _notes(self, now: datetime.datetime | None = None) -> list[dict]:
        """What's holding the lights back right now, or what the PC's window says that matters, for a
        line at the top of the phone page, with a way out where the app has one. The order is what needs
        you first: the night limit, the automatic looks paused, lights dimmed for being idle, the next
        schedule (within 2 hours), an ON AIR look, then what you can only read: a light that keeps
        dropping off, the PC's internet being down, rain on the way. Four lines at most."""
        m, out = self.manager, []
        now = now or self._now()
        if m.night.applied is not None:
            until = time.strftime("%H:%M", time.localtime(m.night.describe()["until"]))
            out.append({"id": "night", "text": f"Night limit: lights at most {m.night.applied}% until {until}",
                        "action": "Not tonight"})
        paused = m.automations.paused_until()
        if paused:
            out.append({"id": "paused", "text": f"Automatic looks paused until {time.strftime('%H:%M', time.localtime(paused))}",
                        "action": "Resume"})
        out += self._idle_note() + self._schedule_note(now)
        if m.automations.active == "scene":
            out.append({"id": "scene", "text": "You're live in OBS: your lights show the look of the scene", "action": ""})
        if m.automations.active == "live":
            out.append({"id": "live", "text": "You're live: your lights show your on air look", "action": ""})
        out += self._drops_note() + self._internet_note() + self._rain_note()
        return out[:NOTES_MAX]

    def _idle_note(self) -> list[dict]:
        """The PC's lights are dimmed for being idle (idledim.py): the way back is a key press at the PC, or this."""
        idle = self.manager.idledim
        if not idle.active:
            return []
        return [{"id": "idledim", "action": "Bring them back",
                 "text": f"The PC's lights are dimmed: nobody at the keys for {idle.settings['after']} minutes"}]

    def _schedule_note(self, now: datetime.datetime) -> list[dict]:
        """The next schedule, when it is within 2 hours: with Skip the next one, or, when you skipped it, with Undo skip.
        The note carries the entry as the window sees it (its place in the list and its content), and the action
        sends that back, so a list that changed in between is refused instead of skipping something else."""
        from . import overview
        m = self.manager
        try:
            best, skipped = overview._outlook(m, now)
            items = m.config.data.get("schedules") or []
            names = {p.get("name") for p in overview._list(m.config.data.get("presets")) if isinstance(p, dict)}
            limit = now + datetime.timedelta(seconds=SCHEDULE_AHEAD)
            found = [(at, s, True) for at, s in skipped[:1]] + ([(best[0], best[1], False)] if best else [])
            found = sorted((f for f in found if f[0] <= limit), key=lambda f: f[0])
            if not found:
                return []
            at, s, was_skipped = found[0]
            what = overview._action_text(s, names)
            index = next((i for i, x in enumerate(items) if x is s), None)
            if not what or index is None:
                return []
            when = overview._when(at, now)
            if was_skipped:
                return [{"id": "unskip", "text": f"Skipping {what} at {when}", "action": "Undo skip", "index": index, "entry": dict(s)}]
            nxt = next((a for _d, _start, a in m.schedule_moments(s, now)), None)
            if not overview._skippable(s) or nxt != at:      # (a one-time entry, or a wake-up that has begun: nothing to skip)
                return [{"id": "next", "text": f"{what} at {when}", "action": ""}]
            return [{"id": "skip", "text": f"{what} at {when}", "action": "Skip the next one", "index": index, "entry": dict(s)}]
        except Exception:       # (one damaged entry must not take the whole state down)
            log.debug("Phone remote: couldn't look at the schedules", exc_info=True)
            return []

    def _drops_note(self) -> list[dict]:
        """The light that dropped off most (drops.py), when one keeps doing it. The advice is long: it is in the window."""
        m = self.manager
        with m.lock:
            found = [(t["count"], i, t) for i in m.visible_ids() if i in m.devices for t in [m.drops.trouble(i)] if t]
            worst = max(found, key=lambda x: x[0]) if found else None
            name = m.devices[worst[1]].name if worst else ""
        if not worst:
            return []
        when = "today" if worst[2]["today"] else "in the last day"
        return [{"id": "drops", "action": "",
                 "text": f"{name} keeps dropping off ({worst[2]['count']} times {when}). Advice in Glowstage on the PC"}]

    def _internet_note(self) -> list[dict]:
        """The PC has no internet (netwatch.py). The phone still reaches the PC over Wi-Fi, so it is said here: nothing to do."""
        net = self.manager.netwatch
        with net._lock:
            now = net._clock()
            down = net.wanted() and net._due(now)       # (down long enough for its light to show it: not a blip)
            seconds = max(0.0, now - net._since) if down else 0.0
        return [{"id": "internet", "action": "", "text": f"The PC's internet is down ({how_long(seconds)})"}] if down else []

    def _rain_note(self) -> list[dict]:
        """Rain on the way or falling (rainwatch.py), in the words of the window."""
        d = self.manager.rainwatch.describe()
        return [{"id": "rain", "action": "", "text": d["text"]}] if d["state"] in ("soon", "now") and d["text"] else []

    def act(self, req: dict) -> None:
        with self.manager.origin("From your phone"), self.manager.cause("Phone"):      # (the words of the Undo step say where it came from)
            return self._act(req)

    def _act(self, req: dict) -> None:
        if not isinstance(req, dict):
            raise ValueError("That isn't something the remote asks")
        m, what = self.manager, str(req.get("do", ""))
        if what == "light_color":
            return self._light_color(req)
        if what in ("group", "group_brightness", "light", "light_brightness"):
            return self._act_lights(what, req)
        if what in ("color", "effect"):
            return self._act_look(what, req)
        if what == "focus":
            return self._act_focus(req)
        if what == "countdown":
            return self._act_countdown(req)
        if what == "busy":
            return self._act_busy(req)
        if what == "breathe":
            return self._act_breathe(req)
        if what == "soundalerts":
            return self._act_sound(req)
        if what == "findme":
            return self._find_me()
        if what == "preset" and str(req.get("name", "")) not in m.preset_names():
            raise ValueError("There's no such preset")      # (before remember(): a refused one keeps Undo and Redo as they were)
        if what == "show" and "on" in req and bool(req["on"]) == m.show_running():
            return      # (Stop on a phone that hadn't heard yet that the show ended: it stays off. Without "on" it switches over)
        if what in ("power", "preset", "show"):
            m.remember({"power": "All on" if req.get("on") else "All off", "preset": f"Preset {req.get('name', '')}",
                        "show": "Light show"}[what])    # (undo works for the phone's changes too)
        if what == "power":
            m.set_power_all(bool(req.get("on")))
        elif what == "brightness":
            value = whole(req.get("value"))
            if value is None or not 1 <= value <= 100:
                raise ValueError("Brightness goes from 1 to 100")
            m.update(None, {"brightness": value})
        elif what == "preset":
            name = str(req.get("name", ""))
            if name not in m.preset_names():
                raise ValueError("There's no such preset")
            m.apply_preset(name)
        elif what == "show":
            m.toggle_show()
        elif what == "sleep":
            minutes = whole(req.get("minutes") or 0)
            if minutes is None or not 0 <= minutes <= 24 * 60:
                raise ValueError("Minutes must be a number")
            m.sleep.start(minutes) if minutes else m.sleep.cancel()
        elif what == "note":         # the way out of a line at the top of the page
            which = req.get("id")
            if which == "night":
                m.night.skip_tonight()
            elif which == "paused":
                m.automations.resume()
            elif which == "idledim":
                if not m.idledim.wake():
                    raise ValueError("The lights aren't dimmed any more")
            elif which == "skip":        # (by place and content, like the window: a list that changed in between is refused)
                m.skip_next_schedule(req.get("index"), req.get("entry"), self._now())
            elif which == "unskip":
                m.unskip_schedule(req.get("index"), req.get("entry"))
            else:
                raise ValueError("There's nothing to do for that")
        elif what == "undo":
            if not m.undo():
                raise ValueError("There's nothing to undo")
        elif what == "redo":
            if not m.redo():
                raise ValueError("There's nothing to redo")
        elif what == "pause":        # the automatic looks (games, apps, schedules) rest for an hour or until tomorrow
            choice = req.get("for")
            if not isinstance(choice, str) or choice not in PAUSES:
                raise ValueError("Pause for an hour or until tomorrow")
            m.automations.pause(PAUSES[choice])
        elif what == "save":
            name = req.get("name")
            name = name.strip() if isinstance(name, str) else ""
            if not name:
                raise ValueError("Give the preset a name")
            if len(name) > PRESET_NAME:
                raise ValueError(f"A preset name can be {PRESET_NAME} letters at most")
            if name in m.preset_names():     # (the phone never saves over one of your presets)
                raise ValueError(f"There's already a preset called {name}")
            m.save_preset(name)
        else:
            raise ValueError("Unknown action")

    def photo(self, data: bytes) -> list[str]:
        with self.manager.origin("From your phone"), self.manager.cause("Phone"):
            return self._photo(data)

    def _photo(self, data: bytes) -> list[str]:
        """A photo from the phone: its main colors on the lights that are on, left to right as
        they stand on the stage, like Presets → From a picture in the window (Undo puts the
        lights back). The colors, for the phone to show."""
        from . import palette
        m = self.manager
        img = palette.read_bytes(data)
        colors = palette.main_colors(img)
        if not m.any_on():          # (checked before remember(): a refused photo keeps the last undo)
            raise ValueError("Switch a light on first, then try again")
        m.remember("Colors from a photo")
        m.light_from_colors(colors)
        return colors

    def _light_color(self, req: dict) -> None:
        """One light's color from the phone (a tap on its dot): that light alone, by hand, so a
        light that is left alone changes too, and it comes on if it was off."""
        m, dev_id, color = self.manager, req.get("id"), req.get("color")
        with m.lock:
            known = isinstance(dev_id, str) and dev_id in m.visible_ids() and dev_id in m.states
            online = known and bool(m.devices[dev_id].online)
        if not known:
            raise ValueError("There's no such light")
        if not online:
            raise ValueError("That light isn't answering")
        if not isinstance(color, str) or not HEX.fullmatch(color):
            raise ValueError("A color looks like #ff8800")
        m.remember(m.describe_change([dev_id], {"mode": "color"}))
        m.update([dev_id], {"on": True, "mode": "color", "color": color.lower()}, by_hand=True)

    def _lit_ids(self) -> list[str]:
        """The lights that are on: a color or a look goes to those only, like the photo does."""
        m = self.manager
        with m.lock:
            return [i for i in m.targets() if i in m.states and m.states[i].on]

    def _set_look(self, patch: dict) -> None:
        """One color or look for every light that is on, as one change (Undo covers it)."""
        m = self.manager
        ids = self._lit_ids()
        if not ids:                 # (checked before remember(): a refused change keeps the last undo)
            raise ValueError("Switch a light on first, then try again")
        m.remember(m.describe_change(ids, patch))
        m.update(ids, patch)

    def _act_look(self, what: str, req: dict) -> None:
        """A color or a look from the phone: checked completely before anything changes."""
        if what == "color":
            color = req.get("color")
            if not isinstance(color, str) or not HEX.fullmatch(color):
                raise ValueError("A color looks like #ff8800")
            self._set_look({"mode": "color", "color": color.lower()})
        else:
            look = req.get("effect")
            if not isinstance(look, str) or look not in dict(LOOKS):
                raise ValueError("There's no such look")
            self._set_look({"mode": "effect", "effect": look})

    def _act_focus(self, req: dict) -> None:
        m, what = self.manager, req.get("action")
        if what not in FOCUS_ACTIONS:
            raise ValueError("Unknown focus action")
        if what == "start":
            with m.remembered("Focus timer"):     # (the work light is a preset: Undo brings the lights back)
                m.focus.start_last()
        elif what == "skip":
            m.focus.skip()
        else:
            m.focus.cancel()

    def _act_countdown(self, req: dict) -> None:
        """Start a countdown (minutes, and a label if you like), stop one (its id, or all), or press Done on the
        ones that ring. A countdown changes nothing in the lights until it ends, so it isn't an Undo step."""
        m, what = self.manager, req.get("action")
        if what not in COUNTDOWN_ACTIONS:
            raise ValueError("Unknown countdown action")
        if what == "start":
            m.countdown.start(req.get("minutes"), req.get("label", ""))
            return
        number = req.get("id")
        if number is not None and (isinstance(number, bool) or not isinstance(number, int)):
            raise ValueError("There's no such countdown")
        m.countdown.cancel(number) if what == "stop" else m.countdown.done(number)

    def _act_busy(self, req: dict) -> None:
        """"I'm busy" (for a number of minutes, or until you say you're free), "I'm free", or the phone's one button that
        switches between the two (busy.py). It paints the busy light only: it is no change of your lights to undo."""
        m, what = self.manager, req.get("action")
        if what not in BUSY_ACTIONS:
            raise ValueError("Unknown busy action")
        if what == "free":
            m.busy.free()
        elif what == "toggle":
            m.busy.toggle()
        else:
            m.busy.busy(req.get("minutes"))

    def _act_breathe(self, req: dict) -> None:
        """Start the breathing exercise (with the pattern asked for, else the last one) or stop it."""
        m, what = self.manager, req.get("action")
        if what not in BREATHE_ACTIONS:
            raise ValueError("Unknown breathing action")
        if what == "stop":
            return m.breathe.cancel()
        c = m.breathe.last()
        pattern, minutes = req.get("pattern"), req.get("minutes", c["minutes"])
        if pattern not in (None, "") and pattern_id(pattern) is None:
            raise ValueError("There's no such pattern")
        if isinstance(minutes, bool) or minutes not in LENGTHS:
            raise ValueError("Choose 1, 3, 5 or 10 minutes")
        with m.remembered("Breathing exercise"):  # (the calm look is a change by hand: Undo brings the lights back)
            m.breathe.start(pattern_id(pattern) or c["pattern"], minutes, c["color"], c["group"])

    def _act_sound(self, req: dict) -> None:
        """Sound alerts on or off from the phone. Which microphone, which sounds and which lights
        stay in Setup."""
        on = req.get("on")
        if not isinstance(on, bool):
            raise ValueError("on must be true or false")
        self.manager.soundalerts.configure({"on": on})

    def _find_me(self) -> None:
        """"Find me": a warm pulse on every light, to see which lights are the PC's from another
        room. Changes nothing, so it isn't an Undo step. ValueError when no light can show it."""
        with telling("Find me: the lights pulsed", "Phone"):
            self.manager.attention.notify(FIND_COLOR, None, FIND_ROUNDS)

    def _breathe_line(self) -> str:
        """What Start will do, in words: "Calm, 3 minutes"."""
        c = self.manager.breathe.last()
        return f"{PATTERNS[c['pattern']].name}, {c['minutes']} minute" + ("" if c["minutes"] == 1 else "s")

    def _focus_line(self) -> str:
        """What Start will do, in words: "25 min of work, 5 min breaks, 4 rounds"."""
        c = self.manager.focus.last()
        rounds = f"{c['rounds']} round" + ("" if c["rounds"] == 1 else "s")
        line = f"{c['work']} min of work, {c['rest']} min breaks, {rounds}"
        return line + (f", with the {c['look']} preset" if c["look"] else "")

    def link(self, parts: list[str]) -> tuple[int, dict]:
        """An action link, /do/<action>[/<value>]: the same calls as the tray and the hotkeys
        (so Undo covers it too). Gives the HTTP status and the answer."""
        with self.manager.origin("From a link"), self.manager.cause("Link or Stream Deck"):   # (the words of the Undo step say where it came from)
            return self._link(parts)

    def _link(self, parts: list[str]) -> tuple[int, dict]:
        m = self.manager
        while parts and parts[-1] == "":
            parts = parts[:-1]                      # (a slash at the end is fine)
        action, args = (parts[0] if parts else ""), parts[1:]

        def fail(code: int, error: str) -> tuple[int, dict]:
            return code, {"ok": False, "error": error}

        def number(text: str) -> int | None:
            return int(text) if text.isascii() and text.isdigit() and len(text) <= 4 else None

        if action in ("on", "off", "toggle", "brighter", "darker", "dimmer", "undo", "next-preset") and not args:
            if action == "undo":
                if not m.undo():
                    return fail(409, "There's nothing to undo")
            elif action == "next-preset":
                if not m.preset_names():
                    return fail(409, "There are no presets yet")
                m.step_preset(1)                    # (it remembers the step itself: one Undo step, like the hotkey)
            elif action in ("brighter", "darker", "dimmer"):      # ("dimmer" is the word of the command line)
                m.nudge_brightness(LINK_STEP if action == "brighter" else -LINK_STEP)
            else:
                on = not m.any_on() if action == "toggle" else action == "on"
                m.remember("All on" if on else "All off")
                m.set_power_all(on)
        elif action == "preset" and len(args) == 1:
            names = m.preset_names()
            if args[0] not in names:        # typed by hand ("cozy" for Cozy): any case will do
                same = [n for n in names if n.casefold() == args[0].casefold()]
                if len(same) != 1:
                    return fail(404, f"No preset called {args[0]}")
                args = same
            m.remember(f"Preset {args[0]}")
            m.apply_preset(args[0])
        elif action == "brightness" and len(args) == 1:
            value = number(args[0])
            if value is None or value > 100:
                return fail(400, "Brightness goes from 0 to 100")
            m.remember(f"Brightness {value}%")
            m.set_brightness_on(value)              # (0 is the lowest light, not off)
        elif action == "color" and len(args) == 1:
            if not HEX.fullmatch("#" + args[0]):
                return fail(400, "A color looks like ff8800")
            try:
                self._set_look({"mode": "color", "color": "#" + args[0].lower()})
            except ValueError as e:
                return fail(409, str(e))
        elif action == "effect" and len(args) == 1:
            look = args[0].casefold()           # typed by hand ("Fire" for fire): any case will do
            if look not in dict(LOOKS):
                return fail(404, f"No look called {args[0]}")
            try:
                self._set_look({"mode": "effect", "effect": look})
            except ValueError as e:
                return fail(409, str(e))
            args = [look]
        elif action == "group" and len(args) in (2, 3):
            return self._group_link(args)
        elif action == "pause" and len(args) in (0, 1):
            try:        # (/do/pause alone is an hour, like the hotkey and the command line)
                m.automations.pause("tomorrow" if args and args[0] == "tomorrow" else (number(args[0]) if args else 60))
            except ValueError as e:
                return fail(400, str(e))
        elif action == "resume" and not args:
            m.automations.resume()
        elif action == "show" and len(args) == 1 and args[0] in ("on", "off", "toggle", "start", "stop"):
            # (start and stop are the first words of this link; on, off and toggle are the command line's)
            want = (not m.show_running()) if args[0] == "toggle" else args[0] in ("on", "start")
            m.remember("Light show " + ("on" if want else "off"))
            m.start_show() if want else m.stop_show()
        elif action == "focus" and len(args) == 1 and args[0] in ("start", "stop"):
            if args[0] == "stop":
                m.focus.cancel()
            else:
                try:
                    with m.remembered("Focus timer"):     # (the work light is a preset: Undo brings the lights back)
                        m.focus.start_last()
                except ValueError as e:
                    return fail(409, str(e))
        elif action == "sleep" and len(args) == 1:
            if args[0] == "cancel":
                m.sleep.cancel()
            else:
                minutes = number(args[0])
                if minutes is None:
                    return fail(400, "Minutes must be a number")
                try:
                    m.sleep.start(minutes)
                except ValueError as e:
                    return fail(400, str(e))
        elif action == "countdown" and len(args) in (1, 2):
            # A kitchen timer in light (countdown.py): /do/countdown/<minutes>[/<label>] starts one, the lights pulse
            # orange when it ends; /do/countdown/done ends the ones that ring. Changes nothing in the lights now.
            if args[0] == "done" and len(args) == 1:
                m.countdown.done()
            else:
                minutes = number(args[0])
                if minutes is None:
                    return fail(400, "Minutes must be a number")
                if len(m.countdown.signature()) >= MAX_COUNTDOWNS:
                    return fail(409, f"{MAX_COUNTDOWNS} countdowns are running already")
                try:
                    m.countdown.start(minutes, args[1] if len(args) == 2 else "")
                except ValueError as e:
                    return fail(400, str(e))
        elif action == "busy" and len(args) in (0, 1):
            # The busy light (busy.py): /do/busy is red until /do/free, /do/busy/<minutes> (1 to 480) ends by itself.
            # Changes only that one light, so it isn't an Undo step.
            try:
                minutes = None
                if args:
                    if number(args[0]) is None:
                        return fail(400, "Minutes must be a number")
                    minutes = busy_minutes(args[0])
            except ValueError as e:
                return fail(400, str(e))
            if not m.busy.wanted():
                return fail(409, "Choose a light for busy first (Setup, Automatic)")
            m.busy.busy(minutes)
        elif action == "free" and not args:
            if not m.busy.wanted():
                return fail(409, "Choose a light for busy first (Setup, Automatic)")
            m.busy.free()
        elif action == "soundalerts" and len(args) == 1 and args[0] in ("on", "off"):
            m.soundalerts.configure({"on": args[0] == "on"})
        elif action == "flash" and len(args) in (1, 2):
            # A soft pulse in a color and back (attention.notify): Home Assistant's doorbell, a finished
            # download. /do/flash/<color>[/<1-5 times>]. Changes nothing, so it isn't an Undo step.
            if not HEX.fullmatch("#" + args[0]):
                return fail(400, "A color looks like 00e05a")
            times = number(args[1]) if len(args) == 2 else 1
            if times is None or not 1 <= times <= 5:
                return fail(400, "Times goes from 1 to 5")
            quiet = getattr(m, "quiet", None)
            if quiet is not None and quiet.holds("script"):
                return fail(409, "Quiet hours hold back flashes from scripts now")
            try:
                with telling("A pulse from a link", "Link or Home Assistant"):
                    count = m.attention.notify("#" + args[0].lower(), None, times)
            except ValueError as e:
                return fail(409, str(e))
            return 200, {"ok": True, "action": "/".join([action, *args]), "lights": count}
        else:
            return fail(404, "Unknown action")
        return 200, {"ok": True, "action": "/".join([action, *args])}

    def _my_group(self, key) -> str:
        """The name of one of your own groups from the phone's key: "g:Desk" (any case) or its
        number in the list (0 is the first). ValueError when there's no such group."""
        m = self.manager
        if isinstance(key, str) and key.startswith(MINE):
            name = m.find_group(key[len(MINE):])
        elif isinstance(key, int) and not isinstance(key, bool):
            mine = m.my_groups()
            name = mine[key]["name"] if 0 <= key < len(mine) else None
        else:
            name = None
        if name is None:
            raise ValueError("There's no such group")
        return name

    def _group_link(self, args: list[str]) -> tuple[int, dict]:
        """/do/group/<name>/on|off|toggle and /do/group/<name>/brightness/<0-100>: one of your own
        groups. The name can be typed in any case; the answer holds the name as it is spelled."""
        m = self.manager
        name = m.find_group(args[0])
        verb, rest = args[1], args[2:]
        if name is None:
            return 404, {"ok": False, "error": f"No group called {args[0]}"}
        if verb in ("on", "off", "toggle") and not rest:
            do = lambda: m.set_group_power(name, (not m.custom_any_on(name)) if verb == "toggle" else verb == "on")
        elif verb == "brightness" and len(rest) == 1:
            value = int(rest[0]) if rest[0].isascii() and rest[0].isdigit() and len(rest[0]) <= 4 else None
            if value is None or value > 100:
                return 400, {"ok": False, "error": "Brightness goes from 0 to 100"}
            do = lambda: m.set_group_brightness(name, value)      # (0 is the lowest light, not off)
        else:
            return 404, {"ok": False, "error": "Unknown action"}
        try:
            do()
        except ValueError as e:
            return 409, {"ok": False, "error": str(e)}
        return 200, {"ok": True, "action": "/".join(["group", name, verb, *rest])}

    def _act_lights(self, what: str, req: dict) -> None:
        """The groups and single lights: everything is checked before anything changes."""
        m = self.manager
        mine = None                           # (the name of one of your own groups, when that is what was asked for)
        if what in ("group", "group_brightness"):
            group = req.get("group")
            if group not in ("pc", "room"):
                mine = self._my_group(group)
        else:
            dev_id = req.get("id")
            with m.lock:
                known = isinstance(dev_id, str) and dev_id in m.visible_ids() and dev_id in m.states
                online = known and bool(m.devices[dev_id].online)
            if not known:
                raise ValueError("There's no such light")
            if not online:
                raise ValueError("That light isn't answering")
        if what in ("group", "light"):
            on = req.get("on")
            if not isinstance(on, bool):
                raise ValueError("on must be true or false")
            if mine:
                return m.set_group_power(mine, on)       # (remembers the lights itself, once the group is known to have some)
            m.remember(f"{'PC' if group == 'pc' else 'Room'} lights {'on' if on else 'off'}" if what == "group"
                       else m.describe_change([dev_id], {"on": on}))      # (one change, one undo)
            if what == "group":
                m.set_power_group(group, on)
            else:
                m.update([dev_id], {"on": on}, by_hand=True)     # (its own row: a light you leave alone changes here)
            return
        value = req.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
            raise ValueError("Brightness must be a number")
        value = max(1, min(100, int(value)))
        if what == "light_brightness":
            m.update([dev_id], {"brightness": value}, by_hand=True)
            return
        if mine:
            return m.set_group_brightness(mine, value, undo=False)
        with m.lock:                          # (only the group's lights that are on)
            ids = [i for i in m.targets()
                   if i in m.states and m.states[i].on and _group_of(m.devices[i]) == group]
        if ids:
            m.update(ids, {"brightness": value})


def _current(on: list) -> dict:
    """The color and the look all the lights that are on share ("" where they differ), so the
    page can mark them."""
    colors = {st.color.lower() for st in on if st.mode == "color"}
    looks = {st.effect for st in on if st.mode == "effect"}
    solid = len(colors) == 1 and all(st.mode == "color" for st in on)
    moving = len(looks) == 1 and all(st.mode == "effect" for st in on)
    return {"color": next(iter(colors)) if solid else "", "effect": next(iter(looks)) if moving else ""}


@functools.lru_cache(maxsize=None)
def home_icon(size: int) -> bytes:
    """The app's lamp icon on the page's dark background, with room around it (a phone may cut
    the corners off, round or square), as a PNG."""
    import io
    from PIL import Image
    from .icon import icon_image
    out = Image.new("RGBA", (size, size), (15, 16, 19, 255))
    lamp = icon_image(256).resize((round(size * 0.7),) * 2, Image.LANCZOS)
    at = (size - lamp.width) // 2
    out.alpha_composite(lamp, (at, at))
    buf = io.BytesIO()
    out.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _group_of(device) -> str:
    """"pc" for the PC's lights, "room" for all the others (the same rule as the manager's)."""
    return "pc" if device.group == "pc" else "room"


OLD_LINK = (b"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            b"<body style='font:16px system-ui;background:#0f1013;color:#f3f1ed;padding:32px'>"
            b"<h2>This link doesn't work any more</h2><p>Open Glowstage on your PC, go to Setup &rarr; "
            b"Phone remote and scan the code again.</p>")
