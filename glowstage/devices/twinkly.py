"""Twinkly string lights and strips, via the unofficial but well documented XLED API.

Static colors use the HTTP API (login with a challenge, then an X-Auth-Token header on every
call). App effects switch the lights to "rt" (realtime) mode and stream protocol v3 UDP
packets to port 7777: one packet per 900 bytes of LED data.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from itertools import chain

from ..colors import RGB
from ..state import LightState
from . import registry
from .base import Device
from .net import HttpError, udp_search

UDP_PORT = 7777
DISCOVER_ADDR = ("255.255.255.255", 5555)
MAX_PACKET_DATA = 900
TOKEN_MAX_AGE = 3 * 3600   # a token lasts about 4 hours; renewed before that, as a stream sends no HTTP
HEARTBEAT = 45.0           # seconds between two HTTP checks that the light is still there during a stream


def parse_discover(data: bytes) -> registry.Found | None:
    """The answer to b"\\x01discover": IPv4 (reversed) + b"OK" + the device name (NUL-terminated)."""
    if len(data) < 6 or data[4:6] != b"OK":
        return None
    ip = ".".join(str(b) for b in reversed(data[:4]))
    name = data[6:].split(b"\x00")[0].decode("utf-8", "replace").strip()
    return registry.Found("twinkly", f"twinkly:{ip}", ip, 80, name or "Twinkly")


def discover(timeout: float = 2.0, target: tuple[str, int] = DISCOVER_ADDR) -> list[registry.Found]:
    """The broadcast goes out of every network card (VPN, Hyper-V and WSL adapters too)."""
    items = udp_search(b"discover", target, timeout, parse_discover, spread=target == DISCOVER_ADDR,
                       broadcast=True)
    return list({item.dev_id: item for item in items}.values())


class TwinklyDevice(Device):
    kind = "twinkly"
    group = "room"
    hardware_brightness = False   # frames are scaled by the app; the lights are set to 100% for the stream
    max_fps = 25

    def __init__(self, dev_id: str, name: str, host: str, port: int = 80):
        super().__init__(dev_id, name)
        self.host = host
        self.port = port
        self.udp_port = UDP_PORT
        self.profile = "RGB"
        self.product = ""
        self._token: str | None = None
        self._token8 = b"\x00" * 8
        self._token_at = 0.0
        self.token_max_age = TOKEN_MAX_AGE
        self.heartbeat = HEARTBEAT
        self._beat: threading.Thread | None = None
        self._beat_stop = threading.Event()
        self._beat_error: Exception | None = None
        self._auth_lock = threading.RLock()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # ---- HTTP API ----------------------------------------------------------------------

    def _raw(self, method: str, path: str, payload=None, headers: dict | None = None, timeout: float = 4.0):
        data = json.dumps(payload).encode() if payload is not None else None
        hdrs = dict(headers or {})
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"http://{self.host}:{self.port}/xled/v1/{path}",
                                     data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as e:
            raise HttpError(e.code, e.reason) from None
        try:
            return json.loads(body) if body else None
        except ValueError:
            return None

    def _login(self, timeout: float = 4.0) -> None:
        with self._auth_lock:
            challenge = base64.b64encode(os.urandom(32)).decode()
            data = self._raw("POST", "login", {"challenge": challenge}, timeout=timeout)
            try:
                token, response = data["authentication_token"], data["challenge-response"]
            except (TypeError, KeyError):
                raise ConnectionError("The Twinkly refused to log in") from None
            self._raw("POST", "verify", {"challenge-response": response},
                      {"X-Auth-Token": token}, timeout)
            self._token = token
            self._token_at = time.monotonic()
            raw = base64.b64decode(token + "=" * (-len(token) % 4))
            self._token8 = raw[:8].ljust(8, b"\x00")

    def _request(self, method: str, path: str, payload=None, timeout: float = 4.0, _retry: bool = True):
        if self._token is None or time.monotonic() - self._token_at > self.token_max_age:
            self._login(timeout)
        try:
            return self._raw(method, path, payload, {"X-Auth-Token": self._token or ""}, timeout)
        except HttpError as e:
            if e.status == 401 and _retry:   # tokens last about 4 hours
                self._token = None
                return self._request(method, path, payload, timeout, _retry=False)
            raise

    # ---- Device ------------------------------------------------------------------------

    def connect(self) -> None:
        self._login(4.0)
        info = self._request("GET", "gestalt", timeout=4.0) or {}
        self.pixel_count = int(info["number_of_led"])
        self.profile = str(info.get("led_profile") or "RGB").upper()
        self.product = info.get("product_code") or info.get("product_name") or ""
        self.reported_name = info.get("device_name") or "Twinkly"
        self.online = True
        self.error = None

    def show_color(self, rgb: RGB, state: LightState) -> None:
        self._request("POST", "led/mode", {"mode": "color"})
        self._request("POST", "led/color", {"red": rgb[0], "green": rgb[1], "blue": rgb[2]})
        self._set_brightness(state.brightness)

    def _set_brightness(self, percent: int) -> None:
        self._request("POST", "led/out/brightness",
                      {"mode": "enabled", "type": "A", "value": max(0, min(100, int(percent)))})

    def power_off(self, timeout: float = 3.0) -> None:
        self._request("POST", "led/mode", {"mode": "off"}, timeout=timeout)

    def begin_stream(self, state: LightState) -> None:
        self._set_brightness(100)   # the app scales the frames itself
        self._request("POST", "led/mode", {"mode": "rt"})
        self._start_beat()

    # A stream sends only UDP, so nothing else notices a light that went away, or a token that ran out
    # (the light then falls back to its own look). This thread checks over HTTP, off the engine's thread.

    def _start_beat(self) -> None:
        self._beat_stop.set()   # (an old thread, if any, stops)
        stop = self._beat_stop = threading.Event()
        self._beat_error = None
        self._beat = threading.Thread(target=self._beat_loop, args=(stop,), daemon=True, name="twinkly-beat")
        self._beat.start()

    def _beat_loop(self, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat):
            try:
                if time.monotonic() - self._token_at > self.token_max_age:
                    self._login()
                    if stop.is_set():
                        return
                    self._request("POST", "led/mode", {"mode": "rt"})   # (a new token: the stream starts again)
                self._raw("GET", "gestalt", timeout=3.0)
            except Exception as e:
                if not stop.is_set():
                    self._beat_error = e
                return

    def send_frame(self, colors: list[RGB]) -> None:
        err = self._beat_error
        if err is not None:
            self._beat_error = None
            raise ConnectionError(f"The Twinkly at {self.host} stopped answering ({err})")
        if not colors:
            return
        if self.profile == "RGBW":   # W, R, G, B with W = 0
            data = bytes(x for c in colors for x in (0, c[0], c[1], c[2]))
        else:
            data = bytes(chain.from_iterable(colors))
        header = b"\x03" + self._token8 + b"\x00\x00"
        for number, start in enumerate(range(0, len(data), MAX_PACKET_DATA)):
            packet = header + bytes((number & 0xFF,)) + data[start:start + MAX_PACKET_DATA]
            self._sock.sendto(packet, (self.host, self.udp_port))

    def end_stream(self) -> None:
        self._beat_stop.set()   # (the next mode call takes the lights out of rt)

    def extra_info(self) -> dict:
        return {"host": self.host, "label": f"Twinkly · {self.product}" if self.product else "Twinkly"}


def _split_host(raw: str, default_port: int) -> tuple[str, int]:
    raw = raw.strip().removeprefix("http://").rstrip("/")
    host, sep, port = raw.rpartition(":")
    if sep and port.isdigit():
        return host, int(port)
    return raw, default_port


class Driver(registry.Driver):
    kind, title = "twinkly", "Twinkly"
    beta = True

    def scan(self, timeout: float = 2.0):
        try:
            return discover(timeout)
        except Exception:
            return []

    def probe(self, values):
        host, port = _split_host(values.get("host", ""), 80)
        if values.get("port"):
            port = int(values["port"])
        if not host:
            raise ValueError("Enter the lights' IP address")
        dev = TwinklyDevice(f"twinkly:{host}", "Twinkly", host, port)
        try:
            info = dev._raw("GET", "gestalt") or {}   # answered without logging in
            name = info["device_name"]
        except Exception as e:
            raise ValueError(f"No Twinkly answered at {host} ({e})") from None
        # The id is the IP, like discovery uses, so a light found both ways is one light.
        return registry.Found("twinkly", f"twinkly:{host}", host, port, name or "Twinkly",
                              {"mac": info.get("mac", "")})

    def create(self, dev_id, entry):
        return TwinklyDevice(dev_id, entry.get("label") or "Twinkly", entry["host"],
                             int(entry.get("port") or 80))
