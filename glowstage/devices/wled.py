"""WLED (ESP8266/ESP32) strips.

Static colors and WLED's own effects go through the JSON API; app effects are streamed
over WLED's UDP realtime port using the DNRGB protocol. The stream never times out on the
strip: when WiFi drops packets for a moment, the strip holds the last frame instead of
falling back to its own state (which flashed white). Every other command ends the stream
explicitly with "live": false.
"""

from __future__ import annotations

import socket
import threading
import time
from itertools import chain

from ..colors import RGB, hex_to_rgb, rgb_to_hex
from ..state import LightState
from . import registry
from .base import Device
from .net import http_json, parse_address, url_host

DNRGB = 4
REALTIME_TIMEOUT_S = 255   # 255 = stay in realtime mode until told otherwise
LEDS_PER_PACKET = 489
HEARTBEAT = 8.0            # seconds between the checks on the strip while it is streamed


def _bri(percent: int) -> int:
    return max(1, round(percent * 2.55))


class WledDevice(Device):
    kind = "wled"
    group = "room"
    hardware_brightness = True
    max_fps = 50

    def __init__(self, dev_id: str, name: str, host: str, port: int = 80):
        super().__init__(dev_id, name)
        self.host = host
        self.port = port      # (the web port; lights saved before this was kept have "host:port" in the host)
        self.version = ""
        self.udp_port = 21324
        self.heartbeat = HEARTBEAT
        self._uptime: float | None = None
        self._beat_stop = threading.Event()
        self._beat_error: Exception | None = None
        self._segments: list[int] = [0]
        self._effects: list[dict] = []
        self._palettes: list[dict] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    @property
    def _base(self) -> str:
        host = url_host(self.host)
        return f"http://{host}" if self.port == 80 else f"http://{host}:{self.port}"

    def _post(self, payload: dict, timeout: float = 3.0) -> None:
        url = f"{self._base}/json/state"
        try:
            http_json("POST", url, payload, timeout=timeout)
        except ConnectionError:  # WLED sometimes drops a connection on weak WiFi; once more
            time.sleep(0.2)
            http_json("POST", url, payload, timeout=timeout)

    def connect(self) -> None:
        data = http_json("GET", f"{self._base}/json", timeout=4.0)
        info, state = data["info"], data["state"]
        self.reported_name = info.get("name") or "WLED"
        self.pixel_count = int(info["leds"]["count"])
        self.version = info.get("ver", "")
        port = info.get("udpport")
        self.udp_port = port if isinstance(port, int) and 0 < port < 65536 else 21324   # (the strip says; nonsense gets the usual port)
        uptime = info.get("uptime")
        self._uptime = uptime if isinstance(uptime, (int, float)) else None
        self._segments = [s["id"] for s in state.get("seg", []) if "id" in s] or [0]
        # Index 0 is "Solid" (covered by color mode); "RSVD"/"-" are placeholders.
        self._effects = [
            {"id": str(i), "name": n}
            for i, n in enumerate(data.get("effects", []))
            if i > 0 and n and n not in ("RSVD", "-")
        ]
        self._effects.sort(key=lambda e: e["name"].lower())
        self._palettes = [{"id": i, "name": n} for i, n in enumerate(data.get("palettes", []))]
        self._current = state
        self.online = True
        self.error = None

    def read_state(self) -> dict | None:
        st = getattr(self, "_current", None)
        if not st:
            return None
        seg = (st.get("seg") or [{}])[0]
        cols = [c for c in seg.get("col", []) if isinstance(c, list) and len(c) >= 3]
        out = {"on": bool(st.get("on")), "brightness": round(st.get("bri", 255) / 2.55)}
        if cols:
            out["color"] = rgb_to_hex(tuple(cols[0][:3]))
        if len(cols) > 1 and any(cols[1][:3]):
            out["color2"] = rgb_to_hex(tuple(cols[1][:3]))
        fx = seg.get("fx", 0)
        if fx:
            out.update(mode="native", native=str(fx), speed=max(1, round(seg.get("sx", 128) / 2.55)),
                       palette=seg.get("pal"))
        return out

    def _segs(self, **fields) -> list[dict]:
        return [{"id": i, **fields} for i in self._segments]

    def show_color(self, rgb: RGB, state: LightState) -> None:
        self._post({
            "on": True, "bri": _bri(state.brightness), "live": False, "tt": round(self.moment * 10),
            "seg": self._segs(fx=0, col=[list(rgb)]),
        })

    def power_off(self, timeout: float = 3.0) -> None:
        self._post({"on": False, "live": False, "tt": round(self.moment * 10)}, timeout)

    def begin_stream(self, state: LightState) -> None:
        self._post({"on": True, "bri": _bri(state.brightness), "tt": 0})
        self._start_beat()

    # A stream sends only UDP, so nothing else notices a strip that lost power or dropped off the WiFi
    # (it would stay "online" and never get its look back). This thread asks it over HTTP, off the
    # engine's thread: no answer twice in a row, or an uptime that went down (it restarted), and the next frame raises.

    def _start_beat(self) -> None:
        self._beat_stop.set()   # (an old thread, if any, stops)
        stop = self._beat_stop = threading.Event()
        self._beat_error = None
        threading.Thread(target=self._beat_loop, args=(stop,), daemon=True, name=f"wled-beat:{self.host}").start()

    def _beat_loop(self, stop: threading.Event) -> None:
        misses = 0
        while not stop.wait(self.heartbeat):
            try:
                try:
                    info = http_json("GET", f"{self._base}/json/info", timeout=3.0)
                except Exception:
                    misses += 1      # (a strip busy with a fast stream can miss one: two in a row is gone)
                    if misses < 2:
                        continue
                    raise
                misses = 0
                uptime = info.get("uptime") if isinstance(info, dict) else None
                if isinstance(uptime, (int, float)):
                    before, self._uptime = self._uptime, uptime
                    if before is not None and uptime < before:
                        raise ConnectionError("it restarted")
            except Exception as e:
                if not stop.is_set():
                    self._beat_error = e
                return

    def send_frame(self, colors: list[RGB]) -> None:
        err = self._beat_error
        if err is not None:
            self._beat_error = None
            raise ConnectionError(f"The WLED at {self.host} stopped answering ({err})")
        for start in range(0, len(colors), LEDS_PER_PACKET):
            chunk = colors[start:start + LEDS_PER_PACKET]
            header = bytes((DNRGB, REALTIME_TIMEOUT_S, start >> 8, start & 0xFF))
            self._sock.sendto(header + bytes(chain.from_iterable(chunk)), (self.host, self.udp_port))

    def end_stream(self) -> None:
        self._beat_stop.set()
        self._post({"live": False})

    def show_native(self, state: LightState) -> None:
        seg = {
            "fx": int(state.native),
            "sx": round(state.speed * 2.55),
            "col": [list(hex_to_rgb(state.color)), list(hex_to_rgb(state.color2)), [0, 0, 0]],
        }
        if state.palette is not None:
            seg["pal"] = int(state.palette)
        self._post({"on": True, "bri": _bri(state.brightness), "live": False, "seg": self._segs(**seg)})

    def native_effects(self) -> list[dict]:
        return self._effects

    def palettes(self) -> list[dict]:
        return self._palettes

    def extra_info(self) -> dict:
        return {"host": self.host, "version": self.version, "label": f"WLED {self.version}".strip()}


class Driver(registry.Driver):
    kind, title = "wled", "WLED"
    mdns = ("_wled._tcp.local.",)

    def from_mdns(self, service, name, host, port, props):
        mac = props.get("mac", "").lower().replace(":", "")
        return registry.Found("wled", f"wled:{mac or host}", host, port, name)

    def probe(self, values):
        host, port = parse_address(values.get("host"), 80, ipv6=False)
        shown = host if port == 80 else f"{host}:{port}"
        try:
            info = http_json("GET", f"http://{host}:{port}/json/info", timeout=4.0)
        except Exception as e:
            raise ValueError(f"No WLED answered at {shown} ({e})") from None
        if not isinstance(info, dict):   # (a web page or an empty answer: something is there, but it isn't WLED)
            raise ValueError(f"No WLED answered at {shown}")
        mac = str(info.get("mac", "")).lower().replace(":", "")
        # (without a MAC the id is the address as typed, with its port when it isn't 80: as before)
        return registry.Found("wled", f"wled:{mac or shown}", host, port, info.get("name") or "WLED")

    def create(self, dev_id, entry):
        return WledDevice(dev_id, entry.get("label") or "WLED", entry["host"], int(entry.get("port") or 80))
