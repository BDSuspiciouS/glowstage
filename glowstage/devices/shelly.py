"""Shelly color lights over the LAN, with no Shelly cloud and no account (beta).

Written from Shelly's public API documentation (shelly-api-docs.shelly.cloud); nothing here has been
run against a real Shelly yet, hence "beta".

- Gen1 (plain HTTP): the Shelly Bulb RGBW (type SHBLB-1 / SHCB-1) is driven through
  /light/0?turn=on&mode=color&red=..&green=..&blue=..&white=0&gain=..; the Shelly RGBW2 in color
  mode through /color/0 with the same parameters (no "mode": the device itself is set to color
  mode in the Shelly app). "gain" (0-100) is the brightness of a color; "transition" (ms) is the glide.
- Gen2 / Gen3 / Gen4 (Plus, Pro, ...): JSON-RPC over POST /rpc. Shelly.GetStatus lists the output
  components; "rgbw:N" (RGBW.Set) and "rgb:N" (RGB.Set) are the color ones. Both take "on", "rgb"
  ([r, g, b], 0-255), "brightness" (0-100) and "transition_duration" (seconds); RGBW also a "white"
  channel, which is kept at 0 so that a color is only the color.
- GET /shelly answers without a login on every generation: the model ("type" on Gen1, "app" on
  Gen2+), the "mac", "gen" and whether a login is needed ("auth" on Gen1, "auth_en" on Gen2+).
- White-only Shellys (dimmers, relays, the Duo, Vintage) are not color lights and are left out.
- The RGBW lights (the Bulb RGBW, the RGBW2, a Gen2 "rgbw" output) have a white LED next to red, green
  and blue, one with a fixed color, so there is no color temperature to set. A plain color that is a white
  gets the neutral part of it from that LED (the "white" channel = how bright the white part is) and only
  the tint from red, green and blue: a warm white is a warm tint plus white. Any other color, and an "rgb"
  output with no white channel, is sent as before with white at 0, and so is every streamed frame.

Login: a Shelly with "restricted login" on wants a password. Glowstage keeps no passwords for it:
the light is found, shows what to switch off in the Shelly app, and asks again only every couple of
minutes (not on every try of the 15-second reconnect round).

Speed: Shelly lights are slow (a few commands a second at best), so they are "slow lights" for
the light show (max_fps 5, below show.SLOW_FPS), one request at a time per light, with short
timeouts. A light that stops answering is left alone for longer after every failure (2, 4, 8 ... up
to 60 seconds) instead of being asked again by every frame.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from urllib.parse import urlencode

from ..colors import RGB, rgb_to_hex
from ..state import LightState
from . import registry
from .base import Device
from .net import HttpError, http_json, parse_address, parse_port, url_host

PORT = 80
PAIRING = "Found automatically once Restricted login is off in the Shelly app"
LOGIN_MESSAGE = "Restricted login is on. Turn it off in the Shelly app (device settings)."
TIMEOUT = 2.5                 # seconds a request may take; Shellys answer fast or not at all
STREAM_FAIL_LIMIT = 3         # failed streamed sends in a row before the light counts as unreachable
KEEPALIVE_S = 10.0            # a still frame is sent again this often, so a light that came back catches up
FAILS_BEFORE_BACKOFF = 2      # one lost request is a blip; the second in a row starts the waiting
BACKOFF_BASE, BACKOFF_MAX = 2.0, 60.0
LOGIN_RETRY = 120.0           # seconds between two looks at whether restricted login has been switched off
MAX_TRANSITION_MS = 5000      # what Gen1 takes as a glide

COLOR_ENDPOINT = "color"      # Gen1 RGBW2
LIGHT_ENDPOINT = "light"      # Gen1 Bulb RGBW


class LoginRequired(ConnectionError):
    """The light has restricted login on. (A ConnectionError so that the manager marks it offline.)"""


# ---- what a Shelly is (pure functions, easy to test) ----------------------------------------

def clean_mac(value) -> str:
    mac = str(value or "").replace(":", "").replace("-", "").lower()
    return mac if re.fullmatch(r"[0-9a-f]{12}", mac) else ""


def gen1_endpoint(model: str) -> str | None:
    """Which Gen1 endpoint drives this type, or None when it isn't a color light. The RGBW2 reports
    SHRGBW2 in both of its modes; its mode is checked on connect."""
    up = str(model or "").upper()
    if up.startswith("SHRGBW2"):
        return COLOR_ENDPOINT
    if up.startswith(("SHBLB", "SHCB")):     # Bulb RGBW (the Duo, SHBDUO, is white only)
        return LIGHT_ENDPOINT
    return None


def gen2_component(status: dict) -> tuple[str, int] | None:
    """("rgbw" | "rgb", id) of the first color output in a Shelly.GetStatus answer (RGBW first)."""
    for kind in ("rgbw", "rgb"):
        ids = sorted(int(k.split(":", 1)[1]) for k in status
                     if isinstance(k, str) and k.startswith(kind + ":") and k.split(":", 1)[1].isdigit())
        if ids:
            return kind, ids[0]
    return None


def look(rgb: RGB, brightness: float) -> tuple[RGB, int] | None:
    """(the color at full strength, the brightness level 1-100) that shows this color at this
    brightness; None when it is dark, which means off. A Shelly takes the color and the brightness
    apart, so the strength of the color goes into the level."""
    top = max(int(c) for c in rgb)
    if top <= 0 or brightness <= 0:
        return None
    norm = tuple(min(255, round(int(c) * 255 / top)) for c in rgb)
    return norm, max(1, min(100, round(brightness * top / 255)))


def look_white(rgb: RGB, brightness: float) -> tuple[RGB, int, int] | None:
    """(the tint at full strength, the brightness level 1-100, the white part 0-255) for a white color on
    a light with a white LED: the least of red, green and blue is the white part, and what is left over
    is the tint (nothing for a pure white). None when it is dark. Like look(), the strength of the color
    goes into the level, so the biggest of tint plus white is 255."""
    top = max(int(c) for c in rgb)
    if top <= 0 or brightness <= 0:
        return None
    w = min(int(c) for c in rgb)
    tint = tuple(min(255, round((int(c) - w) * 255 / top)) for c in rgb)
    return tint, max(1, min(100, round(brightness * top / 255))), min(255, round(w * 255 / top))


def gen1_params(rgb: RGB, level: int, transition: float = 0.0, bulb: bool = True, white: int = 0) -> dict:
    """The query of a Gen1 command that shows a color (on). `transition` in seconds. `white`: the white LED, 0-255."""
    p: dict = {"turn": "on"}
    if bulb:
        p["mode"] = "color"
    p.update(red=rgb[0], green=rgb[1], blue=rgb[2], white=int(white), gain=level)
    ms = max(0, min(MAX_TRANSITION_MS, round(transition * 1000)))
    if ms:
        p["transition"] = ms
    return p


def gen2_params(comp: int, rgb: RGB, level: int, transition: float = 0.0, white: bool = True, part: int = 0) -> dict:
    """The parameters of RGBW.Set / RGB.Set that show a color (on). `transition` in seconds. `white`: the
    component has a white channel; `part`: what that channel gets (0-255, 0 for a color)."""
    p: dict = {"id": comp, "on": True, "rgb": [int(c) for c in rgb], "brightness": level}
    if white:
        p["white"] = int(part)
    if transition > 0:
        p["transition_duration"] = round(transition, 2)
    return p


# ---- device ------------------------------------------------------------------------------

class ShellyDevice(Device):
    kind = "shelly"
    group = "room"
    hardware_brightness = False   # streamed frames arrive already scaled by the brightness
    max_fps = 5                   # a slow light: a few commands a second (show.SLOW_FPS = 12)
    fades = False                 # the Shelly glides by itself (transition), the app doesn't step it

    def __init__(self, dev_id: str, name: str, host: str, port: int = PORT, mac: str = "",
                 gen: int = 1, model: str = ""):
        super().__init__(dev_id, name)
        self.host = host
        self.port = port or PORT
        self.mac = clean_mac(mac) or clean_mac(dev_id.split(":", 1)[-1])
        self.gen = int(gen or 1)
        self.model = model
        self.firmware = ""
        self.timeout = TIMEOUT
        self.clock = time.monotonic           # (tests move it instead of waiting)
        self._io = threading.Lock()           # one request at a time
        self._fails = 0                       # requests in a row that got no answer
        self._blocked_until = 0.0             # no request before this (after failures)
        self._login_until = 0.0               # no new look at the login before this
        self._endpoint = ""                   # Gen1: "light" or "color"
        self._comp: tuple[str, int] = ("rgbw", 0)   # Gen2: the component
        self._status: dict = {}
        self._frame_lock = threading.Lock()
        self._latest: object = None           # the look the sender takes next: (rgb, level), "off" or None
        self._wake: threading.Event | None = None
        self._halt: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._stream_fails = 0                # streamed sends that failed in a row (the sender counts)

    # ---- requests ---------------------------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"http://{url_host(self.host)}:{self.port}{path}"

    def _request(self, method: str, path: str, payload=None, timeout: float | None = None):
        """One request, never more than one at a time, and none while the light is being left alone
        after failures or because it wants a login."""
        now = self.clock()
        if now < self._login_until:
            raise LoginRequired(LOGIN_MESSAGE)
        if now < self._blocked_until:
            raise TimeoutError(f"The Shelly at {self.host} is not answering")
        with self._io:
            try:
                data = http_json(method, self._url(path), payload, timeout=self.timeout if timeout is None else timeout)
            except HttpError as e:
                if e.status == 401:
                    self._login_until = self.clock() + LOGIN_RETRY
                    raise LoginRequired(LOGIN_MESSAGE) from None
                raise
            except (OSError, http.client.HTTPException) as e:
                self._failed()
                if isinstance(e, OSError):
                    raise
                raise ConnectionError(str(e) or type(e).__name__) from None
        self._fails = 0
        return data

    def _failed(self) -> None:
        self._fails += 1
        if self._fails >= FAILS_BEFORE_BACKOFF:
            # (the doubling stops at the ceiling for good: a light unplugged for a day has failed over a thousand
            # times, and 2 ** 1000 no longer fits a float, which would end the waiting and the answer with it)
            steps = min(self._fails - FAILS_BEFORE_BACKOFF, 16)
            wait = min(BACKOFF_MAX, BACKOFF_BASE * 2 ** steps)
            self._blocked_until = self.clock() + wait

    def _rpc(self, method: str, params: dict | None = None, timeout: float | None = None):
        body: dict = {"id": 1, "method": method}
        if params:
            body["params"] = params
        msg = self._request("POST", "/rpc", body, timeout)
        if not isinstance(msg, dict):
            raise RuntimeError("The Shelly gave no answer to the command")
        err = msg.get("error")
        if err:
            if isinstance(err, dict) and err.get("code") == 401:
                self._login_until = self.clock() + LOGIN_RETRY
                raise LoginRequired(LOGIN_MESSAGE)
            raise RuntimeError(str(err.get("message", "error")) if isinstance(err, dict) else str(err))
        return msg.get("result")

    # ---- connecting -------------------------------------------------------------------------

    def connect(self) -> None:
        info = self._request("GET", "/shelly")
        if not isinstance(info, dict) or not clean_mac(info.get("mac")):
            raise ValueError(f"The device at {self.host} is not a Shelly")
        if info.get("auth") or info.get("auth_en"):
            self._login_until = self.clock() + LOGIN_RETRY
            raise LoginRequired(LOGIN_MESSAGE)
        self.gen = int(info.get("gen") or 1)
        self.firmware = str(info.get("ver") or info.get("fw") or "")
        if self.gen >= 2:
            self.model = str(info.get("app") or info.get("model") or self.model)
            result = self._rpc("Shelly.GetStatus")
            status = result if isinstance(result, dict) else {}
            comp = gen2_component(status)
            if comp is None:
                raise ValueError("This Shelly has no RGB or RGBW output. In the Shelly app, set its profile to RGB or RGBW.")
            self._comp = comp
            self._status = status.get(f"{comp[0]}:{comp[1]}") or {}
        else:
            self.model = str(info.get("type") or self.model)
            endpoint = gen1_endpoint(self.model)
            if endpoint is None:
                raise ValueError(f"This Shelly ({self.model}) is not a color light")
            self._endpoint = endpoint
            if endpoint == COLOR_ENDPOINT:
                settings = self._request("GET", "/settings")
                if isinstance(settings, dict) and settings.get("mode") == "white":
                    raise ValueError("This RGBW2 is in white mode. Switch it to color mode in the Shelly app.")
            status = self._request("GET", f"/{endpoint}/0")
            self._status = status if isinstance(status, dict) else {}
        self.reported_name = str(info.get("name") or "") or f"Shelly {self.model}".strip()
        # A white LED to use: every Gen1 color light has one (the RGBW2's, the Bulb RGBW's), a Gen2 one only on an
        # "rgbw" output. The range is only for deciding what a white is (there is no temperature to set).
        has_white = self._comp[0] == "rgbw" if self.gen >= 2 else True
        self.white_range = (2000, 9000) if has_white else None
        self.pixel_count = 1
        self._stream_fails = 0
        self.online = True
        self.error = None

    def read_state(self) -> dict | None:
        s = self._status
        if not s:
            return None
        if self.gen >= 2:
            out: dict = {"on": bool(s.get("output"))}
            rgb, level = s.get("rgb"), s.get("brightness")
        else:
            out = {"on": bool(s.get("ison"))}
            rgb = [s.get("red"), s.get("green"), s.get("blue")] if "red" in s else None
            level = s.get("gain")
        if isinstance(level, (int, float)):
            out["brightness"] = int(max(1, min(100, level)))
        if isinstance(rgb, (list, tuple)) and len(rgb) == 3 and all(isinstance(c, (int, float)) for c in rgb) and any(rgb):
            out["color"] = rgb_to_hex(tuple(int(c) for c in rgb))
        return out

    # ---- commands ----------------------------------------------------------------------------

    def _send_look(self, value, transition: float, timeout: float | None = None) -> None:
        """Show a look: (rgb, level) is on, None is off."""
        if self.gen >= 2:
            kind, cid = self._comp
            method = "RGBW.Set" if kind == "rgbw" else "RGB.Set"
            if value is None:
                params = {"id": cid, "on": False}
                if transition > 0:
                    params["transition_duration"] = round(transition, 2)
            else:
                params = gen2_params(cid, value[0], value[1], transition, white=(kind == "rgbw"),
                                     part=value[2] if len(value) > 2 else 0)
            self._rpc(method, params, timeout)
            return
        if value is None:
            params = {"turn": "off"}
            ms = max(0, min(MAX_TRANSITION_MS, round(transition * 1000)))
            if ms:
                params["transition"] = ms
        else:
            params = gen1_params(value[0], value[1], transition, bulb=self._endpoint == LIGHT_ENDPOINT,
                                 white=value[2] if len(value) > 2 else 0)
        self._request("GET", f"/{self._endpoint or LIGHT_ENDPOINT}/0?{urlencode(params)}", None, timeout)

    def show_color(self, rgb: RGB, state: LightState) -> None:
        if self.white_for(rgb):      # a white, on a light with a white LED: the neutral part from that LED
            self._send_look(look_white(rgb, state.brightness), self.moment)
            return
        self._send_look(look(rgb, state.brightness), self.moment)

    def power_off(self, timeout: float = 3.0) -> None:
        self._stop_sender()
        self._send_look(None, self.moment, min(timeout, self.timeout))

    # ---- effects: the latest frame, at most max_fps times a second, one request at a time ---------

    def begin_stream(self, state: LightState) -> None:
        self._stop_sender()
        self._stream_fails = 0
        with self._frame_lock:
            self._latest = None
        wake, halt = threading.Event(), threading.Event()
        self._wake, self._halt = wake, halt
        self._thread = threading.Thread(target=self._sender, args=(wake, halt), daemon=True,
                                        name=f"shelly-{self.host}")
        self._thread.start()

    def send_frame(self, colors: list[RGB]) -> None:
        if not colors or self._wake is None:
            return
        if self._stream_fails >= STREAM_FAIL_LIMIT:    # the sender can't reach it: the manager marks it offline
            self._stream_fails = 0
            raise ConnectionError(f"The Shelly at {self.host} doesn't answer")
        n = len(colors)
        avg = (sum(c[0] for c in colors) // n, sum(c[1] for c in colors) // n, sum(c[2] for c in colors) // n)
        value = look(avg, 100)      # (the frame already carries the brightness)
        with self._frame_lock:
            self._latest = "off" if value is None else value
        self._wake.set()

    def end_stream(self) -> None:
        self._stop_sender()

    def _stop_sender(self) -> None:
        thread, halt, wake = self._thread, self._halt, self._wake
        self._thread = self._halt = self._wake = None
        if halt is not None:
            halt.set()
            wake.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(self.timeout + 1.0)

    def _sender(self, wake: threading.Event, halt: threading.Event) -> None:
        last: object = None
        sent_at = 0.0
        interval = 1.0 / self.max_fps
        while not halt.is_set():
            wake.wait()
            wake.clear()
            if halt.is_set():
                break
            with self._frame_lock:
                item, self._latest = self._latest, None
            if item is None:
                continue
            started = time.monotonic()
            if item == last and started - sent_at < KEEPALIVE_S:
                continue
            try:
                self._send_look(None if item == "off" else item, interval)
                last, sent_at, self._stream_fails = item, time.monotonic(), 0
            except Exception:
                last = None     # (what the light shows is unknown now: the next frame goes out whatever it is)
                self._stream_fails += 1
            halt.wait(max(0.0, interval - (time.monotonic() - started)))

    def extra_info(self) -> dict:
        return {"host": self.host, "label": f"Shelly · {self.model}" if self.model else "Shelly",
                "firmware": self.firmware, "model": self.model}


# ---- driver ------------------------------------------------------------------------------

def inspect(host: str, port: int, timeout: float = TIMEOUT) -> dict:
    """Ask a device who it is. Raises on no answer; raises ValueError when it isn't a Shelly. Returns
    {mac, gen, model, name, color (can it show colors), auth (does it want a login)}."""
    info = http_json("GET", f"http://{url_host(host)}:{port}/shelly", timeout=timeout)
    mac = clean_mac(info.get("mac")) if isinstance(info, dict) else ""
    if not mac:
        raise ValueError("not a Shelly")
    gen = int(info.get("gen") or 1)
    auth = bool(info.get("auth") or info.get("auth_en"))
    if gen >= 2:
        model = str(info.get("app") or info.get("model") or "")
        color = "RGB" in model.upper()
        if not color and not auth:    # an app name that says nothing: look at its outputs
            try:
                body = {"id": 1, "method": "Shelly.GetStatus"}
                result = (http_json("POST", f"http://{url_host(host)}:{port}/rpc", body, timeout=timeout) or {}).get("result")
                color = gen2_component(result if isinstance(result, dict) else {}) is not None
            except Exception:
                color = False
    else:
        model = str(info.get("type") or "")
        color = gen1_endpoint(model) is not None
    return {"mac": mac, "gen": gen, "model": model, "name": str(info.get("name") or ""), "color": color, "auth": auth}


class Driver(registry.Driver):
    kind, title = "shelly", "Shelly"
    # Gen2 and newer announce _shelly._tcp; Gen1 only _http._tcp, as every web server on the network
    # does, so from_mdns keeps the names that start with "shelly".
    mdns = ("_shelly._tcp.local.", "_http._tcp.local.")
    pairing = PAIRING
    beta = True

    @staticmethod
    def _found(host: str, port: int, who: dict) -> registry.Found:
        label = who["name"] or f"Shelly {who['model']} ({who['mac'][-4:]})".replace("  ", " ")
        return registry.Found("shelly", f"shelly:{who['mac']}", host, port, label,
                              {"mac": who["mac"], "gen": who["gen"], "model": who["model"]})

    def wants(self, service, name):
        return not service.startswith("_http.") or str(name).lower().startswith("shelly")

    def from_mdns(self, service, name, host, port, props):
        if not self.wants(service, name):
            return None
        port = port or PORT
        try:
            who = inspect(host, port, 2.0)
        except Exception:
            return None
        return self._found(host, port, who) if who["color"] else None

    def probe(self, values):
        if not str(values.get("host") or "").strip():
            raise ValueError("Enter the IP address of the Shelly")
        host, port = parse_address(values.get("host"), PORT)
        if values.get("port"):
            port = parse_port(values["port"], port)
        try:
            who = inspect(host, port, 4.0)
        except ValueError:
            raise ValueError(f"The device at {host} is not a Shelly") from None
        except Exception as e:
            raise ValueError(f"No Shelly answered at {host} ({e})") from None
        if not who["color"]:
            raise ValueError(f"This Shelly ({who['model'] or 'unknown model'}) is not a color light, "
                             "so Glowstage can't use it")
        return self._found(host, port, who)

    def create(self, dev_id, entry):
        return ShellyDevice(dev_id, entry.get("label") or "Shelly", entry["host"], int(entry.get("port") or PORT),
                            entry.get("mac") or "", int(entry.get("gen") or 1), entry.get("model") or "")
