"""WLED (ESP8266/ESP32) strips.

Static colors and WLED's own effects go through the JSON API; app effects are streamed
over WLED's UDP realtime port using the DNRGB protocol. The stream never times out on the
strip: when WiFi drops packets for a moment, the strip holds the last frame instead of
falling back to its own state (which flashed white). Every other command ends the stream
explicitly with "live": false.

One controller can also run several strips as WLED segments. With "Use its segments as separate
lights" on (Setup, Lights) every segment is a light of its own: see WledHub further down.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from itertools import chain

from ..colors import RGB, hex_to_rgb, rgb_to_hex, scale
from ..state import LightState
from . import registry
from .base import Device
from .hub import Hub
from .net import http_json, parse_address, url_host

log = logging.getLogger(__name__)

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
        return {"host": self.host, "version": self.version, "label": f"WLED {self.version}".strip(),
                "controller": self.id, "segments": False}


# ---- a WLED with its segments as lights of their own ("Use its segments as separate lights") ------------------
#
# One controller can run several strips (desk, shelf, behind the TV) as WLED segments. With the option on, the
# controller is a hub (WledHub) and every segment is a light (WledSegmentLight) with the id "wled:<mac>#seg<id>".
# Plain colors and WLED's own effects go to that segment only (the "seg" list of the JSON API). Streamed looks
# still travel as ONE realtime frame for the whole controller: the segments write their pixels into one shared
# frame (WledLink.frame) and one sender thread sends it, so two segments can play two looks at once. A segment
# that doesn't stream keeps its plain color in that frame, so it doesn't go dark while its neighbor plays.

SEGMENT_SEP = "#seg"
POLL_SECONDS = 60.0        # how often the hub looks at the controller for segments added or removed in WLED's own app
KEEPALIVE = 1.0            # a frame is sent again after this long without news (a lost UDP packet mends itself)
GONE = "This segment is no longer on the WLED. Forget it to remove the light."


def segment_id(controller_id: str, seg: int) -> str:
    return f"{controller_id}{SEGMENT_SEP}{seg}"


def controller_of(dev_id: str) -> str | None:
    """The controller's id for a segment light's id ("wled:aabbcc#seg1" -> "wled:aabbcc"); None for any other id."""
    head, sep, tail = str(dev_id).rpartition(SEGMENT_SEP)
    return head if sep and head and tail.isdigit() else None


def light_name(base: str, seg: dict) -> str:
    """"Desk strip – Shelf": the controller's name and the segment's own, or its number when it has none."""
    return f"{base} – {seg['name'] or 'Segment ' + str(seg['id'])}"


def read_segments(state: dict, total: int) -> list[dict]:
    """The segments of a /json/state that can be lights: an id and at least one LED. Slots WLED keeps
    empty (stop 0) are skipped, and a segment is cut at the end of the strip."""
    out = []
    for raw in state.get("seg") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), int) or isinstance(raw.get("id"), bool):
            continue
        start, stop = raw.get("start"), raw.get("stop")
        if not isinstance(start, int) or not isinstance(stop, int):
            continue
        if total:
            stop = min(stop, total)
        if start < 0 or stop <= start:
            continue
        out.append({"id": raw["id"], "start": start, "stop": stop, "name": str(raw.get("n") or "").strip()[:40],
                    "rev": bool(raw.get("rev")), "raw": raw})
    out.sort(key=lambda s: s["id"])
    return out


def segment_color(raw: dict) -> RGB:
    """What a segment shows as one color, by what the controller reports: its first color at the segment's own
    brightness, or dark when the segment is off. A damaged answer is dark, never an error."""
    try:
        if raw.get("on") is False:
            return (0, 0, 0)
        r, g, b = (int(c) for c in raw["col"][0][:3])
        own = raw.get("bri", 255)
        level = own / 255 if isinstance(own, (int, float)) and not isinstance(own, bool) else 1.0
        return scale((max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))), level)
    except (KeyError, IndexError, TypeError, ValueError):
        return (0, 0, 0)


class WledLink:
    """One controller as its segment lights share it: the address, what it reported, the one frame its
    segments write into, and the threads that send that frame and keep an eye on the controller."""

    def __init__(self, hub: "WledHub"):
        self.hub = hub
        self.udp_port = 21324
        self.heartbeat = HEARTBEAT
        self.interval = 1 / WledDevice.max_fps      # (the least time between two frames on the wire)
        self.keepalive = KEEPALIVE
        self.error_wait = 1.0           # (the pause after a frame that failed in some other way than a full buffer)
        self.total = 0                  # LEDs on the controller
        self.version = ""
        self.reported_name = ""
        self.master = {"on": True, "bri": 255}
        self.effects: list[dict] = []
        self.palettes: list[dict] = []
        self.segs: list[dict] = []      # the segments as the controller last said
        self.fetched = float("-inf")
        self._uptime: float | None = None
        self.cv = threading.Condition()
        self.frame: list[RGB] = []
        self._known = bytearray()       # (1 for each LED of the frame that a segment painted: the others show what the controller says)
        self.streamers: set[str] = set()      # the segments that play a streamed look right now
        self.failed: set[str] = set()         # streamers that are told the controller stopped answering (once each)
        self._dirty = False
        self._sender: threading.Thread | None = None
        self._stop = threading.Event()
        self._error: Exception | None = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    @property
    def base(self) -> str:
        host = url_host(self.hub.host)
        return f"http://{host}" if self.hub.port == 80 else f"http://{host}:{self.hub.port}"

    def post(self, payload: dict, timeout: float = 3.0) -> None:
        url = f"{self.base}/json/state"
        try:
            http_json("POST", url, payload, timeout=timeout)
        except ConnectionError:  # WLED sometimes drops a connection on weak WiFi; once more
            time.sleep(0.2)
            http_json("POST", url, payload, timeout=timeout)

    def fetch(self) -> list[dict]:
        """Ask the controller what it is and which segments it has. Raises when it can't be reached."""
        data = http_json("GET", f"{self.base}/json", timeout=4.0)
        info, state = data["info"], data["state"]
        count = int(info["leds"]["count"])
        self.reported_name = info.get("name") or "WLED"
        self.version = info.get("ver", "")
        port = info.get("udpport")
        self.udp_port = port if isinstance(port, int) and 0 < port < 65536 else 21324
        uptime = info.get("uptime")
        self._uptime = uptime if isinstance(uptime, (int, float)) else None
        self.effects = [{"id": str(i), "name": n} for i, n in enumerate(data.get("effects", []))
                        if i > 0 and n and n not in ("RSVD", "-")]
        self.effects.sort(key=lambda e: e["name"].lower())
        self.palettes = [{"id": i, "name": n} for i, n in enumerate(data.get("palettes", []))]
        bri = state.get("bri", 255)
        self.master = {"on": bool(state.get("on")), "bri": bri if isinstance(bri, (int, float)) else 255}
        segs = read_segments(state, count)
        with self.cv:
            self.total = max([count, *(s["stop"] for s in segs)])
            if len(self.frame) != self.total:
                self.frame = (self.frame + [(0, 0, 0)] * self.total)[:self.total]
            self._known = (self._known + bytearray(self.total))[:self.total]
            for seg in segs:        # (a segment nobody painted yet shows its own color while a neighbor streams, not black)
                shown = segment_color(seg["raw"])
                for i in range(seg["start"], min(seg["stop"], len(self.frame))):
                    if not self._known[i]:
                        self.frame[i] = shown
        self.segs, self.fetched = segs, time.monotonic()
        return segs

    def latest(self, max_age: float = 3.0) -> list[dict]:
        """The segments as of a moment ago (the hub just asked: its lights don't each ask again)."""
        if time.monotonic() - self.fetched <= max_age:
            return self.segs
        return self.fetch()

    # -- the frame: what each segment shows, in one list for the whole strip --

    def paint(self, dev: "WledSegmentLight", colors) -> None:
        """Put pixels (a list, or one color for the whole segment) into the segment's range of the frame."""
        with self.cv:
            width = max(0, min(dev.stop, len(self.frame)) - dev.start)
            if isinstance(colors, tuple):
                colors = [colors] * width
            colors = list(colors[:width])
            if len(colors) < width:
                colors += [(0, 0, 0)] * (width - len(colors))
            if dev.rev:
                colors.reverse()
            self.frame[dev.start:dev.start + width] = colors
            self._known[dev.start:dev.start + width] = b"\x01" * width
            self._dirty = True
            self.cv.notify_all()

    def write(self, dev: "WledSegmentLight", colors: list[RGB]) -> None:
        """A frame from the engine for one segment. Nothing goes on the wire here: the sender does that."""
        with self.cv:
            if dev.id in self.failed:
                self.failed.discard(dev.id)
                raise ConnectionError(f"The WLED at {self.hub.host} stopped answering ({self._error})")
        self.paint(dev, colors)

    # -- streaming: one sender and one check for the whole controller --

    def begin(self, dev: "WledSegmentLight") -> None:
        with self.cv:
            joined = dev.id in self.streamers
            self.streamers.add(dev.id)
            self.failed.discard(dev.id)
        if joined:
            return
        try:
            self.post({"on": True, "bri": 255, "tt": 0, "seg": [{"id": dev.seg_id, "on": True}]})
        except Exception:
            with self.cv:
                self.streamers.discard(dev.id)
            raise
        with self.cv:
            if self._sender is None and self.streamers:
                self._error = None
                self._stop = stop = threading.Event()
                self._sender = threading.Thread(target=self._send_loop, args=(stop,), daemon=True, name=f"wled-send:{self.hub.host}")
                self._sender.start()
                threading.Thread(target=self._beat_loop, args=(stop,), daemon=True, name=f"wled-beat:{self.hub.host}").start()

    def end(self, dev: "WledSegmentLight") -> None:
        """A segment stops streaming. The controller gets its own look back only when the last one does."""
        with self.cv:
            self.streamers.discard(dev.id)
            last = not self.streamers
            if last:
                self._stop.set()
                self._sender = None
                self.cv.notify_all()
        if last:
            self.post({"live": False})

    def drop(self, dev: "WledSegmentLight") -> None:
        """A segment went away (it was removed on the controller): it no longer streams."""
        with self.cv:
            self.streamers.discard(dev.id)
            if not self.streamers and self._sender is not None:
                self._stop.set()
                self._sender = None
                self.cv.notify_all()

    @property
    def streaming(self) -> bool:
        return bool(self.streamers)

    def _send_loop(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    if not self._send_round(stop):
                        return
                except Exception:
                    # (anything but a full send buffer: this thread is the only one that sends, and begin() starts
                    # no second one while _sender is set, so it carries on instead of ending)
                    log.exception("WLED %s: sending a frame failed", self.hub.host)
                    stop.wait(self.error_wait)
        finally:
            with self.cv:
                if self._stop is stop:
                    self._sender = None     # (whatever ended this thread: begin() may start a new one)
                    stop.set()

    def _send_round(self, stop: threading.Event) -> bool:
        """One frame (or the wait for one); False when the sender is done."""
        with self.cv:
            if not self._dirty:
                self.cv.wait(self.keepalive)
            if stop.is_set():
                return False
            for i in [i for i in self.streamers if not getattr(self.hub.devices.get(i), "online", False)]:
                self.streamers.discard(i)      # (a segment that went offline streams no more)
            if not self.streamers:
                if self._stop is stop:
                    self._sender = None
                stop.set()          # (and the check on the controller ends with it: nothing is streamed any more)
                return False
            frame, self._dirty = list(self.frame), False
        try:
            self._send(frame)
        except OSError:
            pass                                # (a send buffer that was full for a moment: the next frame follows)
        stop.wait(self.interval)
        return True

    def _send(self, colors: list[RGB]) -> None:
        for start in range(0, len(colors), LEDS_PER_PACKET):
            chunk = colors[start:start + LEDS_PER_PACKET]
            header = bytes((DNRGB, REALTIME_TIMEOUT_S, start >> 8, start & 0xFF))
            self._sock.sendto(header + bytes(chain.from_iterable(chunk)), (self.hub.host, self.udp_port))

    # A stream sends only UDP, so nothing else notices a controller that lost power or dropped off the WiFi.
    # This thread asks it over HTTP: no answer twice in a row, or an uptime that went down (it restarted),
    # and every segment that streams gets an error from its next frame (the manager marks it offline).

    def _beat_loop(self, stop: threading.Event) -> None:
        misses = 0
        while not stop.wait(self.heartbeat):
            try:
                try:
                    info = http_json("GET", f"{self.base}/json/info", timeout=3.0)
                except Exception:
                    misses += 1      # (a controller busy with a fast stream can miss one: two in a row is gone)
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
                with self.cv:
                    if not stop.is_set() and self._stop is stop:
                        self._error = e
                        self.failed |= self.streamers
                        self.streamers.clear()
                        self._sender = None
                    stop.set()
                    self.cv.notify_all()
                return

    def close(self) -> None:
        with self.cv:
            self._stop.set()
            self._sender = None
            self.streamers.clear()
            self.cv.notify_all()
        try:
            self._sock.close()
        except OSError:
            pass


class WledSegmentLight(Device):
    """One segment of a WLED as a light of its own. Its brightness is the segment's own ("bri" of the
    segment; the controller's master stays at full), and in a streamed look it is applied here, not by the strip."""
    kind = "wled"
    group = "room"
    hardware_brightness = False
    max_fps = 50

    def __init__(self, dev_id: str, name: str, link: WledLink, seg_id: int):
        super().__init__(dev_id, name)
        self.link = link
        self.seg_id = seg_id
        self.controller_id = link.hub.id
        self.start = self.stop = 0
        self.rev = False
        self.gone = False
        self.reported_name = name
        self._seg: dict = {}

    @property
    def controller_pixels(self) -> int:
        return self.link.total

    @property
    def host(self) -> str:
        return self.link.hub.host

    def update(self, seg: dict, base: str) -> None:
        """What the controller says about this segment: its range, direction and name."""
        old = (self.start, self.stop)
        self.start, self.stop, self.rev = seg["start"], seg["stop"], seg["rev"]
        self.pixel_count = self.stop - self.start
        self._seg = seg["raw"]
        new_name = light_name(base, seg)
        if self.name == self.reported_name:
            self.name = new_name           # (a name nobody changed follows the controller's)
        self.reported_name = new_name
        if old != (self.start, self.stop) and old[1] > old[0]:
            with self.link.cv:             # (the LEDs it lost aren't its own any more: they go dark until someone paints them)
                for i in range(old[0], min(old[1], len(self.link.frame))):
                    if not self.start <= i < self.stop:
                        self.link.frame[i] = (0, 0, 0)
                        if i < len(self.link._known):
                            self.link._known[i] = 0

    def mark_gone(self) -> None:
        self.gone = True
        self.error = GONE
        self.online = False
        self.streaming = False
        self.link.drop(self)

    def connect(self) -> None:
        if self.gone:
            raise RuntimeError(GONE)
        self.link.hub.sync(self.link.latest())     # (a segment added or removed meanwhile is noticed here too)
        if self.gone:
            raise RuntimeError(GONE)
        self.online = True
        self.error = None

    def read_state(self) -> dict | None:
        seg, master = self._seg, self.link.master
        cols = [c for c in seg.get("col", []) if isinstance(c, list) and len(c) >= 3]
        own = seg.get("bri", 255)
        level = (own if isinstance(own, (int, float)) else 255) * master["bri"] / 255
        out = {"on": bool(master["on"]) and bool(seg.get("on", True)), "brightness": max(1, min(100, round(level / 2.55)))}
        if cols:
            out["color"] = rgb_to_hex(tuple(cols[0][:3]))
        if len(cols) > 1 and any(cols[1][:3]):
            out["color2"] = rgb_to_hex(tuple(cols[1][:3]))
        fx = seg.get("fx", 0)
        if fx:
            out.update(mode="native", native=str(fx), speed=max(1, round(seg.get("sx", 128) / 2.55)), palette=seg.get("pal"))
        return out

    def _command(self, seg: dict, timeout: float = 3.0, master_on: bool = True) -> None:
        """One change for this segment only. The controller leaves realtime mode with it only when no segment streams."""
        payload = {"tt": round(self.moment * 10), "seg": [{"id": self.seg_id, **seg}]}
        if master_on:
            payload.update({"on": True, "bri": 255})
        if not self.link.streaming:
            payload["live"] = False
        self.link.post(payload, timeout)

    def show_color(self, rgb: RGB, state: LightState) -> None:
        self.link.paint(self, scale(rgb, state.brightness / 100))
        self._command({"on": True, "bri": _bri(state.brightness), "fx": 0, "col": [list(rgb)]})

    def power_off(self, timeout: float = 3.0) -> None:
        self.link.paint(self, (0, 0, 0))
        self._command({"on": False}, timeout, master_on=False)

    def begin_stream(self, state: LightState) -> None:
        self.link.begin(self)

    def send_frame(self, colors: list[RGB]) -> None:
        self.link.write(self, colors)

    def end_stream(self) -> None:
        self.link.end(self)

    def show_native(self, state: LightState) -> None:
        seg = {
            "on": True, "bri": _bri(state.brightness), "fx": int(state.native), "sx": round(state.speed * 2.55),
            "col": [list(hex_to_rgb(state.color)), list(hex_to_rgb(state.color2)), [0, 0, 0]],
        }
        if state.palette is not None:
            seg["pal"] = int(state.palette)
        # (a native effect can't be drawn into a stream: while a neighbor streams, this segment holds its color)
        self.link.paint(self, scale(hex_to_rgb(state.color), state.brightness / 100))
        self._command(seg)

    def native_effects(self) -> list[dict]:
        return self.link.effects

    def palettes(self) -> list[dict]:
        return self.link.palettes

    def extra_info(self) -> dict:
        return {"host": self.host, "version": self.link.version, "label": f"WLED {self.link.version}".strip(),
                "controller": self.controller_id, "segments": True, "gone": self.gone}


class WledHub(Hub):
    """A WLED whose segments are lights of their own."""
    kind = "wled"

    def __init__(self, hub_id: str, entry: dict):
        super().__init__(hub_id, entry)
        self.name = entry.get("name") or entry.get("label") or "WLED"
        self.port = int(entry.get("port") or 80)
        self.link = WledLink(self)
        self._sync = threading.RLock()
        self._polled = time.monotonic()

    def base_name(self) -> str:
        """The name the segments' names start with: the one you gave the controller, else its own."""
        return self.entry.get("name") or self.link.reported_name or self.entry.get("label") or "WLED"

    def connect(self) -> None:
        self.sync(self.link.fetch(), notify=False)
        self._polled = time.monotonic()
        self.online = True
        self.error = None

    def sync(self, segs: list[dict], notify: bool = True) -> None:
        """Make `devices` match the segments the controller has: a new segment is a new light; one that is
        gone stays as an offline light (its looks and place are kept) until it is forgotten or comes back."""
        with self._sync:
            base = self.base_name()
            found: dict[str, Device] = {}
            fresh: list[Device] = []
            lost = False
            for seg in segs:
                dev_id = segment_id(self.id, seg["id"])
                dev = self.devices.get(dev_id)
                if dev is None:
                    dev = WledSegmentLight(dev_id, light_name(base, seg), self.link, seg["id"])
                    fresh.append(dev)
                elif dev.gone:
                    dev.gone, dev.error = False, None
                    fresh.append(dev)
                dev.update(seg, base)
                found[dev_id] = dev
            for dev_id, dev in self.devices.items():
                if dev_id not in found:
                    if not dev.gone:
                        dev.mark_gone()
                        lost = True
                    found[dev_id] = dev
            self.devices = found
        if notify and (fresh or lost) and self.on_lights is not None:
            self.on_lights(fresh)

    def poll(self) -> None:
        """Now and then, look at the controller for segments added or removed in WLED's own app."""
        if time.monotonic() - self._polled < POLL_SECONDS:
            return
        self._polled = time.monotonic()
        try:
            segs = self.link.fetch()
        except Exception:
            return          # (a controller that doesn't answer: its lights find that out on their own)
        self.sync(segs)

    def close(self) -> None:
        self.link.close()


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
        if entry.get("segments"):       # ("Use its segments as separate lights": Setup, Lights)
            return WledHub(dev_id, entry)
        return WledDevice(dev_id, entry.get("label") or "WLED", entry["host"], int(entry.get("port") or 80))
