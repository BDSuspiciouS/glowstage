"""A WLED's segments as lights of their own ("Use its segments as separate lights"), against a fake WLED
on 127.0.0.1: its JSON API over HTTP and a UDP socket that catches the realtime frames. No real network."""

import copy
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module
from glowstage.colors import scale
from glowstage.config import Config
from glowstage.devices import wled
from glowstage.devices.net import QuickHTTPServer
from glowstage.manager import DeviceManager
from glowstage.show import stage_spans
from glowstage.state import LightState

MAC = "aabbccddeeff"
ID = f"wled:{MAC}"
SEG = lambda n: f"{ID}#seg{n}"
OFF = (0, 0, 0)


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class FakeWled:
    """A WLED with 60 LEDs in three segments: Shelf (0-19), an unnamed one (20-49) and TV (50-59)."""

    def __init__(self, leds=60, name="Desk strip", empty_slot=False):
        self.name, self.leds = name, leds
        self.segs = [
            {"id": 0, "start": 0, "stop": 20, "n": "Shelf", "on": True, "bri": 255, "col": [[255, 0, 0], [0, 0, 0], [0, 0, 0]], "fx": 0},
            {"id": 1, "start": 20, "stop": 50, "on": True, "bri": 200, "col": [[0, 0, 255], [0, 0, 0], [0, 0, 0]], "fx": 0},
            {"id": 2, "start": 50, "stop": 60, "n": "TV", "on": True, "bri": 255, "col": [[0, 255, 0], [0, 0, 0], [0, 0, 0]], "fx": 0},
        ]
        if empty_slot:
            self.segs.append({"id": 3, "stop": 0})
        self.on, self.bri, self.live = True, 255, False
        self.uptime, self.info_status = 100, 200
        self.posts: list[dict] = []
        self.gets: list[str] = []
        self.packets: list[tuple[float, bytes]] = []
        self.lock = threading.Lock()
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.udp.settimeout(0.1)
        self._open = True
        threading.Thread(target=self._listen, daemon=True).start()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.gets.append(self.path)
                if self.path == "/json":
                    return self._send(200, {"info": fake.info(), "state": fake.state(),
                                            "effects": ["Solid", "Blink", "RSVD", "Rainbow"], "palettes": ["Default", "Party"]})
                if self.path == "/json/info":
                    return self._send(fake.info_status, fake.info())
                self._send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                fake.apply_post(body)
                self._send(200, {"success": True})

        self.http = QuickHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @property
    def port(self):
        return self.http.server_address[1]

    def info(self):
        return {"name": self.name, "leds": {"count": self.leds}, "ver": "0.14.4", "udpport": self.udp.getsockname()[1],
                "uptime": self.uptime, "mac": MAC}

    def state(self):
        return {"on": self.on, "bri": self.bri, "live": self.live, "seg": copy.deepcopy(self.segs)}

    def apply_post(self, body):
        with self.lock:
            self.posts.append(body)
            for key in ("on", "bri"):
                if key in body:
                    setattr(self, key, body[key])
            if "live" in body:
                self.live = body["live"]
            for change in body.get("seg", []):
                seg = next((s for s in self.segs if s["id"] == change["id"]), None)
                if seg is not None:
                    seg.update({k: v for k, v in change.items() if k != "id"})

    def _listen(self):
        while self._open:
            try:
                data, _ = self.udp.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                self.packets.append((time.monotonic(), data))

    def frames(self):
        """The realtime frames received so far, each a list of (r, g, b) for the strip, with when its first packet came."""
        out = []
        with self.lock:
            packets = list(self.packets)
        for at, data in packets:
            assert data[0] == wled.DNRGB and data[1] == wled.REALTIME_TIMEOUT_S, data[:2]
            start = (data[2] << 8) | data[3]
            pixels = [tuple(data[i:i + 3]) for i in range(4, len(data), 3)]
            if start == 0:
                out.append([at, []])
            out[-1][1][start:start + len(pixels)] = pixels
        return [(at, frame) for at, frame in out]

    def wait_frame(self, test, timeout=3.0, after=0):
        """The first frame (at index `after` or later) that satisfies `test`, or None."""
        found = []

        def look():
            for n, (_, frame) in enumerate(self.frames()):
                if n >= after and test(frame):
                    found.append(frame)
                    return True
            return False
        wait_for(look, timeout)
        return found[0] if found else None

    def seg_posts(self, seg_id):
        with self.lock:
            return [p for p in self.posts if any(s.get("id") == seg_id for s in p.get("seg", []))]

    def close(self):
        self._open = False
        self.http.shutdown()
        self.http.server_close()
        self.udp.close()


def no_answer():
    """A controller that never answers: the call runs into its timeout at once (a real wait would be the whole
    timeout, seconds, and a closed port on Windows takes two seconds to be refused)."""
    return mock.patch.object(wled, "http_json", side_effect=urllib.error.URLError(socket.timeout("timed out")))


class Base(unittest.TestCase):
    def fake(self, **kw):
        fake = FakeWled(**kw)
        self.addCleanup(fake.close)
        return fake

    def entry(self, fake, segments=True):
        entry = {"kind": "wled", "host": "127.0.0.1", "port": fake.port, "label": fake.name}
        if segments:
            entry["segments"] = True
        return entry

    def hub(self, fake):
        """The hub on its own (no manager), connected, with all its lights connected."""
        hub = wled.Driver().create(ID, self.entry(fake))
        self.addCleanup(hub.close)
        hub.link.heartbeat = 30
        hub.connect()
        for dev in hub.devices.values():
            dev.connect()
        return hub


# ---- the option off: nothing changes ------------------------------------------------------------------------------

class OptionOff(Base):
    def test_without_the_option_a_wled_is_one_light_as_before(self):
        fake = self.fake()
        light = wled.Driver().create(ID, self.entry(fake, segments=False))
        self.addCleanup(light._sock.close)
        self.assertIsInstance(light, wled.WledDevice)
        light.connect()
        self.assertEqual(light.pixel_count, 60)
        light.apply(LightState(color="#ff0000", brightness=100))
        post = fake.posts[-1]
        self.assertEqual([s["id"] for s in post["seg"]], [0, 1, 2])        # (the same look on every segment, as ever)
        self.assertEqual(post["seg"][0], {"id": 0, "fx": 0, "col": [[255, 0, 0]]})
        self.assertEqual((post["on"], post["bri"], post["live"]), (True, 255, False))
        self.assertEqual(light.describe()["segments"], False)
        self.assertEqual(light.describe()["controller"], ID)

    def test_the_option_is_off_unless_the_entry_says_so(self):
        fake = self.fake()
        for entry in (self.entry(fake, False), {**self.entry(fake, False), "segments": False}):
            light = wled.Driver().create(ID, entry)
            self.addCleanup(light._sock.close)
            self.assertIsInstance(light, wled.WledDevice)
        hub = wled.Driver().create(ID, self.entry(fake))
        self.addCleanup(hub.close)
        self.assertIsInstance(hub, wled.WledHub)


# ---- one light per segment -------------------------------------------------------------------------------------------

class Lights(Base):
    def test_every_segment_is_a_light_with_a_stable_id_a_name_and_its_own_pixels(self):
        fake = self.fake(empty_slot=True)
        hub = self.hub(fake)
        self.assertEqual(sorted(hub.devices), [SEG(0), SEG(1), SEG(2)])        # (the empty slot 3 is no light)
        names = {i: d.name for i, d in hub.devices.items()}
        self.assertEqual(names, {SEG(0): "Desk strip – Shelf", SEG(1): "Desk strip – Segment 1", SEG(2): "Desk strip – TV"})
        self.assertEqual({i: d.pixel_count for i, d in hub.devices.items()}, {SEG(0): 20, SEG(1): 30, SEG(2): 10})
        self.assertTrue(all(d.online and d.kind == "wled" for d in hub.devices.values()))
        self.assertEqual(wled.controller_of(SEG(2)), ID)
        self.assertIsNone(wled.controller_of(ID))
        self.assertIsNone(wled.controller_of("hue:001788:00-0b"))
        info = hub.devices[SEG(1)].describe()
        self.assertEqual((info["pixels"], info["controller"], info["segments"], info["hasNative"]), (30, ID, True, True))

    def test_a_segment_keeps_what_the_controller_says_it_looks_like(self):
        hub = self.hub(self.fake())
        seg1 = hub.devices[SEG(1)].read_state()
        self.assertEqual((seg1["on"], seg1["color"]), (True, "#0000ff"))
        self.assertEqual(seg1["brightness"], round(200 / 2.55))
        self.assertEqual(hub.devices[SEG(0)].read_state()["color"], "#ff0000")

    def test_a_segment_cut_past_the_end_of_the_strip_is_cut(self):
        segs = wled.read_segments({"seg": [{"id": 0, "start": 10, "stop": 500}, {"id": 1, "start": 30, "stop": 20},
                                           {"id": 2, "start": 70, "stop": 80}, {"id": "x", "start": 0, "stop": 1}]}, 60)
        self.assertEqual([(s["id"], s["start"], s["stop"]) for s in segs], [(0, 10, 60)])


# ---- plain colors and the controller's own effects go to one segment -----------------------------------------------

class Commands(Base):
    def test_a_plain_color_goes_to_its_segment_only(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(1)].apply(LightState(color="#00ff00", brightness=50))
        post = fake.posts[-1]
        self.assertEqual(post["seg"], [{"id": 1, "on": True, "bri": wled._bri(50), "fx": 0, "col": [[0, 255, 0]]}])
        self.assertEqual((post["on"], post["bri"], post["live"]), (True, 255, False))
        self.assertEqual(fake.seg_posts(0) + fake.seg_posts(2), [])
        self.assertEqual(fake.segs[0]["col"][0], [255, 0, 0])               # (the other segments are as they were)

    def test_brightness_is_the_segments_own_and_the_master_stays_at_full(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(0)].apply(LightState(color="#ff0000", brightness=20))
        hub.devices[SEG(2)].apply(LightState(color="#ff0000", brightness=80))
        self.assertEqual([p["seg"][0]["bri"] for p in fake.posts], [wled._bri(20), wled._bri(80)])
        self.assertEqual({p["bri"] for p in fake.posts}, {255})

    def test_a_native_effect_goes_to_its_segment_only(self):
        fake = self.fake()
        hub = self.hub(fake)
        dev = hub.devices[SEG(2)]
        self.assertEqual([e["name"] for e in dev.native_effects()], ["Blink", "Rainbow"])
        dev.apply(LightState(mode="native", native="3", speed=50, palette=1, brightness=100, color="#112233", color2="#445566"))
        seg = fake.posts[-1]["seg"]
        self.assertEqual(len(seg), 1)
        self.assertEqual((seg[0]["id"], seg[0]["fx"], seg[0]["pal"]), (2, 3, 1))
        self.assertEqual(seg[0]["col"][:2], [[0x11, 0x22, 0x33], [0x44, 0x55, 0x66]])
        self.assertEqual(fake.seg_posts(0) + fake.seg_posts(1), [])

    def test_off_switches_off_that_segment_and_nothing_else(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(0)].apply(LightState(on=False))
        post = fake.posts[-1]
        self.assertEqual(post["seg"], [{"id": 0, "on": False}])
        self.assertNotIn("on", post)                                   # (the controller itself stays on: the other segments are lit)
        self.assertTrue(fake.segs[1]["on"] and fake.segs[2]["on"])


# ---- streamed looks: one frame for the whole controller --------------------------------------------------------------

class Streaming(Base):
    def stream(self, hub, *ids):
        for i in ids:
            hub.devices[i].apply(LightState(mode="effect", brightness=100))
            self.assertTrue(hub.devices[i].streaming)

    def test_two_segments_streaming_make_one_frame_with_each_range_filled(self):
        fake = self.fake()
        hub = self.hub(fake)
        self.stream(hub, SEG(0), SEG(2))
        self.assertEqual(sorted(p for p in fake.posts[-2:] for p in [p["seg"][0]["id"]]), [0, 2])
        hub.devices[SEG(0)].send_frame([(10, 0, 0)] * 20)
        hub.devices[SEG(2)].send_frame([(0, 0, 30)] * 10)
        frame = fake.wait_frame(lambda f: len(f) == 60 and f[0] == (10, 0, 0) and f[55] == (0, 0, 30))
        self.assertIsNotNone(frame)
        self.assertEqual(frame[:20], [(10, 0, 0)] * 20)
        self.assertEqual(frame[20:50], [scale((0, 0, 255), 200 / 255)] * 30)    # (the segment that plays nothing shows what the controller says it is: its blue at its own brightness)
        self.assertEqual(frame[50:], [(0, 0, 30)] * 10)
        self.assertEqual(set(len(f) for _, f in fake.frames()), {60})          # (every frame is the whole strip)

    def test_a_tick_sends_what_both_segments_wrote_in_it_as_one_frame(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.link.interval = 0.3
        self.stream(hub, SEG(0), SEG(2))
        a, b = hub.devices[SEG(0)], hub.devices[SEG(2)]
        a.send_frame([(1, 1, 1)] * 20)
        self.assertTrue(wait_for(lambda: len(fake.frames()) == 1))          # (the sender now rests for one interval)
        for n in range(2, 7):                                                # (many frames from both, within one tick)
            a.send_frame([(n, 0, 0)] * 20)
            b.send_frame([(0, n, 0)] * 10)
        self.assertTrue(wait_for(lambda: len(fake.frames()) == 2, 2.0))
        time.sleep(0.1)
        frames = fake.frames()
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1][1][0], (6, 0, 0))
        self.assertEqual(frames[1][1][59], (0, 6, 0))
        self.assertGreaterEqual(frames[1][0] - frames[0][0], 0.25)

    def test_frames_are_sent_with_no_timeout_so_the_strip_stays_in_realtime(self):
        fake = self.fake()
        hub = self.hub(fake)
        self.stream(hub, SEG(1))
        hub.devices[SEG(1)].send_frame([(5, 5, 5)] * 30)
        self.assertTrue(fake.wait_frame(lambda f: f[25] == (5, 5, 5)))
        with fake.lock:
            self.assertEqual({data[1] for _, data in fake.packets}, {wled.REALTIME_TIMEOUT_S})     # (255: never back to its own look by itself)

    def test_a_still_frame_is_sent_again_so_a_lost_packet_mends(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.link.keepalive = 0.1
        self.stream(hub, SEG(0))
        hub.devices[SEG(0)].send_frame([(9, 9, 9)] * 20)
        self.assertTrue(wait_for(lambda: len(fake.frames()) >= 4, 2.0))

    def test_a_strip_longer_than_one_packet_is_sent_in_chunks_that_add_up(self):
        fake = self.fake(leds=700)
        fake.segs = [{"id": 0, "start": 0, "stop": 400, "on": True}, {"id": 1, "start": 400, "stop": 700, "on": True}]
        hub = self.hub(fake)
        self.stream(hub, SEG(0), SEG(1))
        hub.devices[SEG(0)].send_frame([(1, 2, 3)] * 400)
        hub.devices[SEG(1)].send_frame([(4, 5, 6)] * 300)
        frame = fake.wait_frame(lambda f: len(f) == 700 and f[0] == (1, 2, 3) and f[699] == (4, 5, 6))
        self.assertIsNotNone(frame)
        self.assertEqual(frame[399], (1, 2, 3))
        self.assertEqual(frame[400], (4, 5, 6))
        self.assertEqual(frame[488], (4, 5, 6))       # (the first packet ends here)
        self.assertEqual(frame[489], (4, 5, 6))       # (and the next one starts: nothing lost or doubled)
        with fake.lock:
            self.assertEqual(sorted({(d[2] << 8) | d[3] for _, d in fake.packets}), [0, 489])

    def test_a_reversed_segment_is_drawn_the_way_it_runs(self):
        fake = self.fake()
        fake.segs[0]["rev"] = True
        hub = self.hub(fake)
        self.stream(hub, SEG(0))
        hub.devices[SEG(0)].send_frame([(i, 0, 0) for i in range(20)])
        frame = fake.wait_frame(lambda f: f[19] == (0, 0, 0) and f[0] == (19, 0, 0))
        self.assertIsNotNone(frame)

    def test_the_brightness_of_a_streamed_look_is_the_engines_not_the_strips(self):
        dev = self.hub(self.fake()).devices[SEG(0)]
        self.assertFalse(dev.hardware_brightness)        # (the engine scales the frames: one master can't dim one segment)


class Mixed(Base):
    def test_one_segment_streams_while_another_shows_a_plain_color(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(0)].apply(LightState(mode="effect", brightness=100))
        hub.devices[SEG(1)].apply(LightState(color="#00ff00", brightness=50))
        self.assertNotIn("live", fake.seg_posts(1)[-1])             # (a plain color must not end the stream of its neighbor)
        hub.devices[SEG(0)].send_frame([(10, 20, 30)] * 20)
        want = scale((0, 255, 0), 0.5)
        frame = fake.wait_frame(lambda f: f[0] == (10, 20, 30) and f[30] == want)
        self.assertIsNotNone(frame)
        self.assertEqual(frame[20:50], [want] * 30)                 # (it keeps its plain color, at its brightness, in the stream)
        self.assertEqual(frame[50:], [(0, 255, 0)] * 10)            # (a segment nobody painted: the controller's own green)

    def test_a_segment_that_stopped_streaming_keeps_its_plain_color_in_the_frame(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(0)].apply(LightState(mode="effect"))
        hub.devices[SEG(2)].apply(LightState(mode="effect"))
        hub.devices[SEG(0)].send_frame([(10, 20, 30)] * 20)
        hub.devices[SEG(2)].send_frame([(1, 1, 1)] * 10)
        hub.devices[SEG(2)].apply(LightState(color="#0000ff", brightness=100))      # (this one stops streaming)
        self.assertEqual([p for p in fake.posts if p.get("live") is False and "seg" not in p], [])    # (the stream goes on for the other)
        frame = fake.wait_frame(lambda f: f[55] == (0, 0, 255) and f[0] == (10, 20, 30))
        self.assertIsNotNone(frame)

    def test_the_controller_gets_its_own_look_back_only_when_the_last_stream_ends(self):
        fake = self.fake()
        hub = self.hub(fake)
        a, b = hub.devices[SEG(0)], hub.devices[SEG(1)]
        a.apply(LightState(mode="effect"))
        b.apply(LightState(mode="effect"))
        a.apply(LightState(color="#ff00ff"))
        self.assertNotIn({"live": False}, fake.posts)
        b.apply(LightState(color="#ffff00"))
        self.assertIn({"live": False}, fake.posts)                   # (the last stream ended: realtime is over)
        self.assertEqual(fake.posts[-1]["live"], False)
        self.assertFalse(hub.link.streaming)

    def test_a_new_stream_after_the_last_one_ended_starts_the_sender_again(self):
        fake = self.fake()
        hub = self.hub(fake)
        dev = hub.devices[SEG(0)]
        dev.apply(LightState(mode="effect"))
        dev.send_frame([(7, 0, 0)] * 20)
        self.assertTrue(fake.wait_frame(lambda f: f[0] == (7, 0, 0)))
        dev.apply(LightState(color="#ffffff"))
        before = len(fake.frames())
        dev.apply(LightState(mode="effect"))
        dev.send_frame([(8, 0, 0)] * 20)
        self.assertTrue(fake.wait_frame(lambda f: f[0] == (8, 0, 0), after=before))

    def test_a_plain_color_waits_in_the_frame_for_a_neighbor_that_starts_later(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(1)].apply(LightState(color="#ff0000", brightness=100))
        hub.devices[SEG(0)].apply(LightState(mode="effect"))
        hub.devices[SEG(0)].send_frame([(1, 1, 1)] * 20)
        frame = fake.wait_frame(lambda f: f[0] == (1, 1, 1))
        self.assertEqual(frame[20:50], [(255, 0, 0)] * 30)

    def test_a_segment_nobody_painted_yet_shows_what_the_controller_says_not_black(self):
        fake = self.fake()
        fake.segs[2]["on"] = False                       # (the TV segment is off on the controller)
        hub = self.hub(fake)
        hub.devices[SEG(0)].apply(LightState(mode="effect"))
        hub.devices[SEG(0)].send_frame([(5, 5, 5)] * 20)
        frame = fake.wait_frame(lambda f: f[0] == (5, 5, 5))
        self.assertEqual(frame[20:50], [scale((0, 0, 255), 200 / 255)] * 30)
        self.assertEqual(frame[50:], [OFF] * 10)

    def test_what_a_segment_painted_is_not_replaced_by_the_controllers_colors_on_the_next_look(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(1)].apply(LightState(color="#ff00ff", brightness=100))
        fake.segs[2]["col"] = [[1, 2, 3], [0, 0, 0], [0, 0, 0]]            # (someone changes the unpainted TV in WLED's own app)
        hub.link.fetch()
        self.assertEqual(hub.link.frame[25], (255, 0, 255))                 # (painted: stays)
        self.assertEqual(hub.link.frame[55], (1, 2, 3))                     # (never painted: follows the controller)

    def test_damaged_segment_colors_never_break_the_frame(self):
        for raw in ({"col": "red"}, {"col": [[1, 2]]}, {"col": []}, {}, {"col": [["a", 1, 2]], "bri": "x"}):
            self.assertEqual(wled.segment_color(raw), OFF, raw)
        self.assertEqual(wled.segment_color({"col": [[300, -4, 10]], "bri": True}), (255, 0, 10))

    def test_a_switched_off_segment_is_dark_in_the_stream(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.devices[SEG(1)].apply(LightState(color="#ff0000"))
        hub.devices[SEG(0)].apply(LightState(mode="effect"))
        hub.devices[SEG(1)].apply(LightState(on=False))
        hub.devices[SEG(0)].send_frame([(2, 2, 2)] * 20)
        frame = fake.wait_frame(lambda f: f[0] == (2, 2, 2))
        self.assertEqual(frame[20:50], [OFF] * 30)


class TheSenderEndsWithItsCheck(Base):
    def test_when_the_sender_stops_because_nothing_streams_any_more_the_check_on_the_controller_stops_too(self):
        fake = self.fake()
        hub = self.hub(fake)
        link, dev = hub.link, hub.devices[SEG(0)]
        dev.apply(LightState(mode="effect"))
        stop = link._stop
        self.assertFalse(stop.is_set())
        dev.online = False                                           # (the segment went offline: the sender lets it go)
        link.paint(dev, [(1, 1, 1)] * 20)                            # (a frame wakes the sender)
        self.assertTrue(wait_for(stop.is_set), "the check on the controller keeps running with no stream")
        self.assertTrue(wait_for(lambda: link._sender is None))


class WhenTheControllerGoesAway(Base):
    def test_every_streaming_segment_hears_of_it_once(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.link.heartbeat = 0.05
        a, b = hub.devices[SEG(0)], hub.devices[SEG(2)]
        a.apply(LightState(mode="effect"))
        b.apply(LightState(mode="effect"))
        fake.info_status = 500                                       # (no answer: the WiFi dropped)

        def hears(dev):
            try:
                dev.send_frame([(1, 1, 1)] * dev.pixel_count)
            except ConnectionError:
                return True
            return False
        self.assertTrue(wait_for(lambda: hears(a)))
        self.assertTrue(hears(b))                                    # (the manager marks each offline on this)
        self.assertFalse(hears(b))                                   # (once: not on every frame)

    def test_a_controller_that_restarted_is_noticed_too(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.link.heartbeat = 0.05
        a = hub.devices[SEG(0)]
        a.apply(LightState(mode="effect"))
        fake.uptime = 3

        def hears():
            try:
                a.send_frame([(1, 1, 1)] * 20)
            except ConnectionError:
                return True
            return False
        self.assertTrue(wait_for(hears))

    def test_a_controller_that_answers_is_left_alone_and_the_check_ends_with_the_stream(self):
        fake = self.fake()
        hub = self.hub(fake)
        hub.link.heartbeat = 0.05
        a = hub.devices[SEG(0)]
        a.apply(LightState(mode="effect"))
        self.assertTrue(wait_for(lambda: fake.gets.count("/json/info") >= 3))
        a.send_frame([(1, 1, 1)] * 20)                               # (nothing wrong: no error)
        a.apply(LightState(color="#ff0000"))
        time.sleep(0.2)
        seen = len(fake.gets)
        time.sleep(0.25)
        self.assertEqual(len(fake.gets), seen)


# ---- the manager: the option, ids, presets, groups, config -----------------------------------------------------------------

class WithManager(Base):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "config.json"
        self.fake_ = self.fake()
        self.m = self.manager(Config(self.path))

    def manager(self, config):
        m = DeviceManager(config)
        self.addCleanup(m._stop.set)
        self.addCleanup(self.close_hubs, m)
        return m

    @staticmethod
    def close_hubs(m):
        for hub in list(m.hubs.values()):
            hub.close()
        for dev in list(m.devices.values()):
            sock = getattr(dev, "_sock", None)
            if sock is not None:
                sock.close()

    def settle(self, m=None, want=None):
        m = m or self.m
        self.assertTrue(wait_for(lambda: not m.connecting()), "still connecting")
        if want:
            self.assertTrue(wait_for(lambda: all(i in m.devices and m.devices[i].online for i in want)), f"not online: {want}")

    def add(self, segments, m=None, fake=None):
        m = m or self.m
        entry = self.entry(fake or self.fake_, segments)
        m.config["devices"][ID] = entry
        made = m._add_entry(ID, entry)
        self.settle(m, want=[SEG(0), SEG(1), SEG(2)] if segments else [ID])
        return made

    def switch(self, on, want):
        self.m.set_wled_segments(ID, on)
        self.settle(want=want)

    def preset(self, name, states):
        self.m.config.data["presets"].append({"name": name, "states": states})


class Registered(WithManager):
    def test_the_manager_registers_the_segments_as_lights_and_not_the_controller(self):
        hub = self.add(True)
        self.assertIsInstance(hub, wled.WledHub)
        self.assertEqual(sorted(self.m.devices), [SEG(0), SEG(1), SEG(2)])
        self.assertEqual(self.m.hubs[ID].describe()["lights"], 3)
        self.assertEqual({d["id"] for d in self.m.snapshot()["devices"]}, {SEG(0), SEG(1), SEG(2)})
        self.assertEqual(self.m.devices[SEG(0)].name, "Desk strip – Shelf")

    def test_segments_are_lights_like_any_other(self):
        self.add(True)
        self.m.rename(SEG(1), "Couch")
        self.m.set_hidden(SEG(2), True)
        self.m.set_locked(SEG(0), True)
        self.m.set_stage(SEG(1), [0.2, 0.4, "back"])
        self.m.create_group("Behind", [SEG(0), SEG(1)])
        self.assertEqual(self.m.devices[SEG(1)].name, "Couch")
        self.assertEqual(self.m.group_lights("Behind"), [SEG(0), SEG(1)])
        self.assertEqual(self.m.stage()[SEG(1)]["start"], 0.2)
        self.assertNotIn(SEG(2), self.m.visible_ids())
        self.assertEqual(self.m.targets(), [SEG(1)])                  # (hidden and left alone: not reached by "all lights")

    def test_a_group_changes_only_its_segments(self):
        self.add(True)
        self.m.create_group("Back", [SEG(0), SEG(2)])
        fake = self.fake_
        self.m.update(self.m.group_lights("Back"), {"on": True, "mode": "color", "color": "#123456", "brightness": 100})
        self.assertTrue(wait_for(lambda: fake.seg_posts(0) and fake.seg_posts(2)))
        time.sleep(0.2)
        self.assertEqual(fake.seg_posts(1), [])
        self.assertEqual(fake.seg_posts(0)[-1]["seg"][0]["col"], [[0x12, 0x34, 0x56]])

    def test_ids_are_the_same_after_a_restart(self):
        self.add(True)
        self.m.update([SEG(1)], {"color": "#abcdef", "brightness": 33, "on": True}, by_hand=True)
        self.m.config.save_now()
        before = {i: (d.name, d.pixel_count) for i, d in self.m.devices.items()}
        self.close_hubs(self.m)
        again = self.manager(Config(self.path))
        for dev_id, entry in list(again.config["devices"].items()):
            again._add_entry(dev_id, entry)
        self.settle(again, want=list(before))
        self.assertEqual({i: (d.name, d.pixel_count) for i, d in again.devices.items()}, before)
        self.assertEqual(again.states[SEG(1)].color, "#abcdef")
        self.assertEqual(again.states[SEG(1)].brightness, 33)
        self.assertEqual(sorted(again.hubs), [ID])

    def test_the_option_is_kept_in_the_settings_file(self):
        self.add(True)
        self.m.config.save_now()
        self.assertTrue(json.loads(self.path.read_text("utf-8"))["devices"][ID]["segments"])


class Switching(WithManager):
    def one_light(self):
        self.add(False)
        self.m.update([ID], {"on": True, "mode": "color", "color": "#ff0000", "brightness": 40}, by_hand=True)
        self.m.create_group("Desk", [ID])
        self.m.create_group("Other", [ID])
        self.preset("Mine", {ID: {"on": True, "mode": "color", "color": "#00ff00", "brightness": 70}})
        self.m.config.data["balance"][ID] = {"warmth": 10, "max": 90}
        self.m.set_stage(ID, [0.1, 0.5, "front"])

    def test_on_gives_every_segment_the_look_the_light_had_and_keeps_presets_and_groups_working(self):
        self.one_light()
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        cfg = self.m.config.data
        self.assertNotIn(ID, self.m.devices)
        self.assertNotIn(ID, self.m.workers)
        self.assertNotIn(ID, self.m.states)
        for i in (SEG(0), SEG(1), SEG(2)):
            st = self.m.states[i]
            self.assertEqual((st.color, st.brightness, st.on), ("#ff0000", 40, True))
            self.assertEqual(cfg["states"][i]["color"], "#ff0000")
            self.assertEqual(cfg["balance"][i], {"warmth": 10, "max": 90})
        self.assertNotIn(ID, cfg["states"])
        self.assertNotIn(ID, cfg["balance"])
        self.assertEqual([g["ids"] for g in cfg["groups"]], [[SEG(0), SEG(1), SEG(2)]] * 2)
        mine = next(p for p in cfg["presets"] if p["name"] == "Mine")
        self.assertEqual(sorted(mine["states"]), [SEG(0), SEG(1), SEG(2)])
        self.assertEqual(mine["states"][SEG(2)]["color"], "#00ff00")
        # (its place on the stage: each segment gets the part of it its LEDs cover)
        layout = cfg["show_layout"]
        self.assertEqual(ID in layout, False)
        self.assertEqual(layout[SEG(0)], [0.1, round(0.1 + 0.4 * 20 / 60, 3), "front"])
        self.assertEqual(layout[SEG(2)], [round(0.1 + 0.4 * 50 / 60, 3), 0.5, "front"])
        # (and it works: a preset reaches the segments)
        self.m.apply_preset("Mine")
        green = list(self.m.devices[SEG(1)].balanced((0, 255, 0)))      # (its balance came along, so the color is corrected as it was)
        self.assertTrue(wait_for(lambda: self.fake_.seg_posts(1) and self.fake_.seg_posts(1)[-1]["seg"][0]["col"] == [green]))

    def test_on_keeps_hidden_and_locked_and_the_name_you_gave_it(self):
        self.add(False)
        self.m.rename(ID, "My desk")
        self.m.set_hidden(ID, True)
        self.m.set_locked(ID, True)
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        for i in (SEG(0), SEG(1), SEG(2)):
            self.assertIn(i, self.m.config["hidden"])
            self.assertTrue(self.m.is_locked(i))
        self.assertEqual(self.m.devices[SEG(0)].name, "My desk – Shelf")
        self.assertNotIn(ID, self.m.config["names"])
        self.assertNotIn(ID, self.m.config["hidden"])
        self.switch(False, [ID])
        self.assertEqual(self.m.devices[ID].name, "My desk")
        self.assertIn(ID, self.m.config["hidden"])
        self.assertTrue(self.m.is_locked(ID))

    def test_the_light_stays_until_the_controller_answers(self):
        self.add(False)
        self.m.update([ID], {"color": "#ff0000"}, by_hand=True)
        self.fake_.http.shutdown()                                   # (the controller is off: nothing to split yet)
        self.m.hubs.pop(ID, None)
        self.m.config["devices"][ID]["segments"] = True
        hub = wled.Driver().create(ID, self.m.config["devices"][ID])
        self.addCleanup(hub.close)
        self.m.hubs[ID] = hub
        self.assertIn(ID, self.m.devices)
        self.assertEqual(self.m.states[ID].color, "#ff0000")
        with no_answer():
            self.m._connect_hub(hub)                                 # (it can't connect: still one light, nothing lost)
        self.assertFalse(hub.online)
        self.assertIn(ID, self.m.devices)
        self.assertEqual(self.m.config["states"][ID]["color"], "#ff0000")

    def test_off_merges_back_into_one_light_with_no_segment_left_anywhere(self):
        self.one_light()
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        self.m.update([SEG(0)], {"color": "#112233", "brightness": 55}, by_hand=True)
        self.m.update([SEG(1)], {"color": "#445566", "brightness": 66}, by_hand=True)
        self.m.config.data["balance"][SEG(0)] = {"warmth": -5, "max": 80}
        self.m.create_group("Late", [SEG(2), SEG(1)])
        self.m.set_stage(SEG(1), [0.3, 0.45, "back"])
        self.switch(False, [ID])
        cfg = self.m.config.data
        self.assertIsInstance(self.m.devices[ID], wled.WledDevice)
        self.assertEqual(sorted(self.m.devices), [ID])
        self.assertEqual(self.m.hubs, {})
        self.assertNotIn("segments", cfg["devices"][ID])
        st = self.m.states[ID]
        self.assertEqual((st.color, st.brightness), ("#112233", 55))       # (the first segment's look)
        self.assertEqual(cfg["states"][ID]["color"], "#112233")
        self.assertEqual(cfg["balance"][ID], {"warmth": -5, "max": 80})
        self.assertEqual([g["ids"] for g in cfg["groups"]], [[ID], [ID], [ID]])
        mine = next(p for p in cfg["presets"] if p["name"] == "Mine")
        self.assertEqual(list(mine["states"]), [ID])
        self.assertEqual(mine["states"][ID]["color"], "#00ff00")
        self.assertEqual(cfg["show_layout"][ID][2], "front")
        self.assertLessEqual(cfg["show_layout"][ID][0], 0.1)
        self.assertEqual(self.m.group_lights("Late"), [ID])
        self.assertNotIn("#seg", json.dumps(cfg))
        self.assertNotIn("#seg", json.dumps(self.m.snapshot()))
        # (and it is one light again: the whole strip gets the same look)
        self.m.update([ID], {"color": "#ff0000", "brightness": 100, "on": True}, by_hand=True)
        self.assertTrue(wait_for(lambda: any(len(p.get("seg", [])) == 3 for p in self.fake_.posts)))

    def test_off_when_the_first_segment_has_no_saved_look_the_controllers_own_is_used(self):
        self.add(True)
        self.assertNotIn(SEG(0), self.m.config["states"])
        self.switch(False, [ID])
        self.assertNotIn(ID, self.m.config["states"])
        self.assertTrue(wait_for(lambda: self.m.states[ID].color == "#ff0000"))     # (read from the strip: segment 0 was red)

    def test_off_and_on_again_leaves_nothing_behind(self):
        self.one_light()
        for _ in range(2):
            self.switch(True, [SEG(0), SEG(1), SEG(2)])
            self.switch(False, [ID])
        cfg = self.m.config.data
        self.assertNotIn("#seg", json.dumps(cfg))
        self.assertEqual(sorted(self.m.devices), [ID])
        self.assertEqual([g["ids"] for g in cfg["groups"]], [[ID], [ID]])
        self.assertEqual(self.m.states[ID].color, "#ff0000")

    def test_a_forgotten_segment_is_not_left_in_the_settings_when_the_option_goes_off(self):
        self.add(True)
        self.m.update([SEG(1)], {"color": "#445566"}, by_hand=True)
        self.m.config.data["groups"] = [{"name": "Gone ones", "ids": [SEG(1), SEG(7)]}]       # (SEG 7 isn't even a light now)
        self.switch(False, [ID])
        self.assertEqual(self.m.config.data["groups"], [{"name": "Gone ones", "ids": [ID]}])
        self.assertNotIn("#seg", json.dumps(self.m.config.data))

    def test_a_setting_that_names_one_light_follows_it(self):
        self.add(False)
        self.m.config["settings"]["attention_lights"] = f"light:{ID}"
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        self.assertEqual(self.m.config["settings"]["attention_lights"], f"light:{SEG(0)}")
        self.switch(False, [ID])
        self.assertEqual(self.m.config["settings"]["attention_lights"], f"light:{ID}")

    def test_a_setting_that_holds_a_lights_id_follows_it_too(self):
        self.add(False)
        s = self.m.config["settings"]
        s["busy_light"], s["net_watch_light"], s["ok_to_wake"] = ID, ID, {"on": True, "light": ID}
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        self.assertEqual((s["busy_light"], s["net_watch_light"], s["ok_to_wake"]["light"]), (SEG(0),) * 3)
        self.switch(False, [ID])
        self.assertEqual((s["busy_light"], s["net_watch_light"], s["ok_to_wake"]["light"]), (ID,) * 3)

    def test_a_light_that_follows_this_light_follows_its_segments_and_back(self):
        from glowstage.devices.base import Device

        class Lamp(Device):
            def apply(self, state):
                pass

        self.add(False)
        lamp = Lamp("pc:lamp", "Lamp")
        lamp.online = True
        self.m._register(lamp)
        self.m.update(["pc:lamp"], {"on": True, "mode": "effect", "effect": "follow", "follow": ID}, by_hand=True)
        self.preset("Follow", {"pc:lamp": {"on": True, "mode": "effect", "effect": "follow", "follow": ID}})
        self.switch(True, [SEG(0), SEG(1), SEG(2)])
        self.assertEqual(self.m.states["pc:lamp"].follow, SEG(0))        # (not a light that isn't there: a calm warm white)
        self.assertEqual(self.m.config.data["states"]["pc:lamp"]["follow"], SEG(0))
        self.assertEqual(self.m.config.data["presets"][-1]["states"]["pc:lamp"]["follow"], SEG(0))
        self.switch(False, [ID])
        self.assertEqual(self.m.states["pc:lamp"].follow, ID)
        self.assertEqual(self.m.config.data["states"]["pc:lamp"]["follow"], ID)
        self.assertEqual(self.m.config.data["presets"][-1]["states"]["pc:lamp"]["follow"], ID)

    def test_a_segment_that_followed_its_neighbor_does_not_follow_itself_when_they_become_one_light(self):
        self.add(True)
        self.m.update([SEG(0)], {"on": True, "mode": "effect", "effect": "follow", "follow": SEG(1)}, by_hand=True)
        self.switch(False, [ID])
        self.assertEqual(self.m.states[ID].follow, "")
        self.assertEqual(self.m.config.data["states"][ID].get("follow", ""), "")

    def test_a_hub_that_was_let_go_while_it_connected_does_not_take_the_light_over(self):
        self.add(False)
        self.m.update([ID], {"color": "#ff0000"}, by_hand=True)
        hub = wled.Driver().create(ID, {**self.m.config["devices"][ID], "segments": True})
        self.addCleanup(hub.close)
        self.m._connect_hub(hub)                                     # (it isn't in manager.hubs any more: switched off or forgotten meanwhile)
        self.assertTrue(hub.online)
        self.assertIn(ID, self.m.devices)
        self.assertNotIn(SEG(0), self.m.devices)
        self.assertEqual(self.m.config["states"][ID]["color"], "#ff0000")

    def test_segments_still_get_the_look_when_the_option_went_on_while_the_wled_was_off_and_the_app_restarted(self):
        self.m.config.data["states"][ID] = LightState(color="#ff0000", brightness=40, on=True).to_dict()
        self.m.config.data["groups"] = [{"name": "Desk", "ids": [ID, "other"]}]
        self.add(True)                                               # (no one light was ever made: the settings still name it)
        for i in (SEG(0), SEG(1), SEG(2)):
            self.assertEqual(self.m.states[i].color, "#ff0000")
        self.assertNotIn(ID, self.m.config["states"])
        self.assertEqual(self.m.config["groups"][0]["ids"], [SEG(0), SEG(1), SEG(2), "other"])

    def test_a_light_that_is_not_a_wled_is_turned_down(self):
        self.add(False)
        self.m.config["devices"]["hue:1"] = {"kind": "hue", "host": "127.0.0.1"}
        with self.assertRaises(ValueError):
            self.m.set_wled_segments("hue:1", True)
        with self.assertRaises(ValueError):
            self.m.set_wled_segments("wled:nothere", True)

    def test_setting_it_to_what_it_is_changes_nothing(self):
        self.add(True)
        hub = self.m.hubs[ID]
        self.m.set_wled_segments(ID, True)
        self.assertIs(self.m.hubs[ID], hub)
        self.switch(False, [ID])
        light = self.m.devices[ID]
        self.m.set_wled_segments(ID, False)
        self.assertIs(self.m.devices[ID], light)

    def test_the_window_can_switch_it(self):
        self.add(False)
        app = SimpleNamespace(manager=self.m, config=self.m.config)
        api = api_module.Api(app)
        self.assertTrue(api.set_wled_segments(ID, True)["ok"])
        self.settle(want=[SEG(0), SEG(1), SEG(2)])
        self.assertFalse(api.set_wled_segments(ID, "yes")["ok"])
        self.assertFalse(api.set_wled_segments("wled:nothere", True)["ok"])
        self.assertTrue(api.set_wled_segments(ID, False)["ok"])
        self.settle(want=[ID])


class SegmentsComeAndGo(WithManager):
    def poll(self):
        hub = self.m.hubs[ID]
        hub._polled = -1e9
        hub.poll()

    def test_a_segment_added_on_the_controller_becomes_a_light(self):
        self.fake_.leds = 80
        self.add(True)
        self.fake_.segs.append({"id": 3, "start": 60, "stop": 80, "n": "Floor", "on": True, "bri": 255, "col": [[9, 9, 9]], "fx": 0})
        self.poll()
        self.settle(want=[SEG(3)])
        dev = self.m.devices[SEG(3)]
        self.assertEqual((dev.name, dev.pixel_count), ("Desk strip – Floor", 20))
        self.assertEqual(self.m.states[SEG(3)].color, "#090909")       # (its own look, read from the controller)
        self.assertEqual(len(self.m.devices), 4)

    def test_a_segment_added_on_the_controller_is_found_when_a_light_reconnects(self):
        self.fake_.leds = 80
        self.add(True)
        self.fake_.segs.append({"id": 3, "start": 60, "stop": 80, "on": True})
        self.m.hubs[ID].link.fetched = float("-inf")
        self.m.devices[SEG(0)].connect()
        self.settle(want=[SEG(3)])
        self.assertEqual(self.m.devices[SEG(3)].name, "Desk strip – Segment 3")

    def test_a_segment_removed_on_the_controller_is_an_offline_light_that_can_be_forgotten(self):
        self.add(True)
        self.m.update([SEG(1)], {"color": "#445566"}, by_hand=True)
        self.m.create_group("G", [SEG(1), SEG(0)])
        del self.fake_.segs[1]
        self.poll()
        dev = self.m.devices[SEG(1)]
        self.assertTrue(dev.gone)
        self.assertFalse(dev.online)
        self.assertEqual(dev.error, wled.GONE)
        self.assertTrue(self.m.snapshot()["devices"][[d["id"] for d in self.m.snapshot()["devices"]].index(SEG(1))]["gone"])
        self.assertTrue(self.m.devices[SEG(0)].online)
        self.assertEqual(self.m.states[SEG(1)].color, "#445566")       # (its look and its place in the group are kept for when it is back)
        self.assertEqual(self.m.config["groups"][0]["ids"], [SEG(0), SEG(1)])
        # (it isn't asked for again and again while it is gone)
        gets = len(self.fake_.gets)
        self.m._connect(dev)
        self.assertEqual(len(self.fake_.gets), gets)
        self.m.forget(SEG(1))
        self.assertNotIn(SEG(1), self.m.devices)
        self.assertNotIn(SEG(1), self.m.hubs[ID].devices)
        self.assertNotIn(SEG(1), self.m.config["states"])
        self.assertNotIn(SEG(1), self.m.workers)
        self.poll()
        self.settle()
        self.assertNotIn(SEG(1), self.m.devices)                       # (it is gone from the controller: it doesn't come back)

    def test_a_removed_segment_that_comes_back_is_the_same_light_again(self):
        self.add(True)
        self.m.update([SEG(1)], {"color": "#445566"}, by_hand=True)
        gone = self.fake_.segs.pop(1)
        self.poll()
        self.assertFalse(self.m.devices[SEG(1)].online)
        self.fake_.segs.insert(1, gone)
        self.poll()
        self.settle(want=[SEG(1)])
        self.assertEqual(self.m.devices[SEG(1)].error, None)
        self.assertEqual(self.m.states[SEG(1)].color, "#445566")

    def test_a_segment_that_changed_size_follows_and_its_old_leds_go_dark(self):
        self.add(True)
        link = self.m.hubs[ID].link
        link.frame[20:50] = [(9, 9, 9)] * 30
        link._known[20:50] = bytes([1]) * 30        # (painted by that segment)
        self.fake_.segs[1]["stop"] = 40
        self.fake_.segs[2]["start"] = 40
        self.poll()
        dev = self.m.devices[SEG(1)]
        self.assertEqual((dev.pixel_count, self.m.devices[SEG(2)].pixel_count), (20, 20))
        self.assertEqual(link.frame[39], (9, 9, 9))
        self.assertEqual(link.frame[45], OFF)

    def test_polling_is_not_done_more_often_than_it_should(self):
        self.add(True)
        gets = len(self.fake_.gets)
        self.m.hubs[ID].poll()
        self.assertEqual(len(self.fake_.gets), gets)

    def test_a_controller_that_does_not_answer_a_poll_changes_nothing(self):
        self.add(True)
        self.fake_.http.shutdown()
        with no_answer():
            self.poll()
        self.assertEqual(len(self.m.devices), 3)
        self.assertTrue(all(not d.gone for d in self.m.devices.values()))


class Forgetting(WithManager):
    def test_forgetting_the_controller_removes_all_its_segments(self):
        self.add(True)
        self.m.forget(ID)
        self.assertEqual((self.m.devices, self.m.hubs), ({}, {}))
        self.assertNotIn(ID, self.m.config["devices"])
        self.assertEqual(self.m.config["states"], {})


# ---- the stage ------------------------------------------------------------------------------------------------------------

class Stage(Base):
    def test_segments_share_the_place_of_their_strip_by_where_their_leds_are(self):
        hub = self.hub(self.fake())
        spans = stage_spans(list(hub.devices.values()))
        a, b = 0.0, 0.68
        self.assertEqual(spans[SEG(0)], (a, a + (b - a) * 20 / 60, "front"))
        self.assertAlmostEqual(spans[SEG(1)][0], 0.68 * 20 / 60)
        self.assertAlmostEqual(spans[SEG(1)][1], 0.68 * 50 / 60)
        self.assertAlmostEqual(spans[SEG(2)][1], 0.68)

    def test_a_single_wled_is_placed_as_before(self):
        fake = self.fake()
        light = wled.Driver().create(ID, self.entry(fake, False))
        self.addCleanup(light._sock.close)
        light.connect()
        self.assertEqual(stage_spans([light])[ID], (0.0, 0.68, "front"))


if __name__ == "__main__":
    unittest.main()
