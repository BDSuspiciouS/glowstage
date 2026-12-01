"""Shelly color lights: the commands that go out (exact values), Gen1 bulb and RGBW2, Gen2 RGBW and RGB over
/rpc, restricted login, a light that stops answering, and discovery from made-up mDNS records. Everything
talks to a fake Shelly on 127.0.0.1 (port 0, in this process); nothing touches the network."""

import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

from glowstage.devices import registry, shelly
from glowstage.devices.discovery import Discovery
from glowstage.state import LightState
from tests.refused import closed_port

MAC = "AABBCCDDEEFF"


def wait_for(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class FakeShelly:
    """A Shelly on 127.0.0.1. `kind`: "bulb" (Gen1 Bulb RGBW, /light/0), "rgbw2" (Gen1, /color/0),
    "gen2" (Plus RGBW PM over /rpc; `component` "rgbw" or "rgb"), or any Gen1 `type` / Gen2 `app` for
    devices that aren't color lights. Records every request that reaches it."""

    def __init__(self, kind="bulb", auth=False, component="rgbw", mode="color", type_=None, status=None):
        self.kind, self.auth, self.component, self.mode = kind, auth, component, mode
        self.type_ = type_
        self.status = status
        self.require_login = False   # the commands answer 401 (a login that was switched on later)
        self.drop = False            # answer nothing: the connection is closed
        self.requests: list[tuple[str, str, dict]] = []   # (method, path, query or body)
        self.lock = threading.Lock()
        self.busy = 0
        self.max_busy = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method):
                size = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(size) if size else b""
                parts = urlsplit(self.path)
                data = json.loads(raw) if raw else dict(parse_qsl(parts.query))
                with fake.lock:
                    fake.requests.append((method, parts.path, data))
                    fake.busy += 1
                    fake.max_busy = max(fake.max_busy, fake.busy)
                try:
                    time.sleep(0.005)
                    if fake.drop:
                        self.close_connection = True
                        return
                    fake.answer(self, method, parts.path, data)
                finally:
                    with fake.lock:
                        fake.busy -= 1

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.handler = Handler
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- what it says -----------------------------------------------------------------------

    @property
    def gen2(self):
        return self.kind not in ("bulb", "rgbw2") and self.type_ is None and self.kind.startswith(("gen2", "app:"))

    def shelly_info(self):
        if self.kind == "bulb":
            return {"type": self.type_ or "SHBLB-1", "mac": MAC, "auth": self.auth, "fw": "20230913", "num_outputs": 1}
        if self.kind == "rgbw2":
            return {"type": self.type_ or "SHRGBW2", "mac": MAC, "auth": self.auth, "fw": "20230913", "num_outputs": 4}
        if self.kind.startswith("type:"):
            return {"type": self.kind[5:], "mac": MAC, "auth": self.auth, "fw": "1"}
        app = self.kind[4:] if self.kind.startswith("app:") else "PlusRGBWPM"
        return {"id": "shellyplusrgbwpm-" + MAC.lower(), "mac": MAC, "model": "SNDC-0D4P10WW", "gen": 2,
                "fw_id": "x", "ver": "1.4.4", "app": app, "auth_en": self.auth, "name": None}

    def gen2_status(self):
        if self.status is not None:
            return self.status
        comp = {"id": 0, "source": "init", "output": False, "rgb": [255, 128, 0], "white": 0, "brightness": 55}
        return {f"{self.component}:0": comp, "sys": {}}

    def answer(self, h, method, path, data):
        if path == "/shelly":
            return h._send(self.shelly_info())
        if self.auth or self.require_login:
            h.send_response(401)
            h.send_header("WWW-Authenticate", 'Digest realm="shelly"')
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if path == "/rpc":
            if data.get("method") == "Shelly.GetStatus":
                return h._send({"id": 1, "src": "x", "result": self.gen2_status()})
            return h._send({"id": 1, "src": "x", "result": None})
        if path == "/settings":
            return h._send({"mode": self.mode, "device": {"type": "SHRGBW2"}})
        if path in ("/light/0", "/color/0"):
            return h._send({"ison": True, "mode": "color", "red": 10, "green": 20, "blue": 30, "white": 0,
                            "gain": 40, "effect": 0})
        h.send_error(404)

    def commands(self):
        """The commands that were sent (not the questions): GET /light/0 and /color/0 with a query, /rpc *.Set."""
        out = []
        for method, path, data in self.requests:
            if path == "/rpc" and str(data.get("method", "")).endswith(".Set"):
                out.append((data["method"], data["params"]))
            elif path in ("/light/0", "/color/0") and data:
                out.append((path, data))
        return out


def device(fake, **kw):
    dev = shelly.ShellyDevice(f"shelly:{MAC.lower()}", "Shelly", "127.0.0.1", fake.port, **kw)
    dev.timeout = 1.0
    return dev


class ShellyCase(unittest.TestCase):
    def setUp(self):
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.close()

    def fake(self, *a, **kw):
        f = FakeShelly(*a, **kw)
        self.fakes.append(f)
        return f

    def connected(self, fake, **kw):
        dev = device(fake, **kw)
        dev.connect()
        self.addCleanup(dev.end_stream)
        return dev


class TestMapping(unittest.TestCase):
    def test_the_color_goes_full_and_the_strength_goes_into_the_level(self):
        self.assertEqual(shelly.look((255, 0, 0), 80), ((255, 0, 0), 80))
        self.assertEqual(shelly.look((128, 0, 64), 100), ((255, 0, 128), 50))
        self.assertEqual(shelly.look((10, 10, 10), 100), ((255, 255, 255), 4))
        self.assertEqual(shelly.look((1, 0, 0), 100), ((255, 0, 0), 1))     # never under 1
        self.assertIsNone(shelly.look((0, 0, 0), 100))
        self.assertIsNone(shelly.look((255, 0, 0), 0))

    def test_gen1_query(self):
        self.assertEqual(shelly.gen1_params((255, 0, 0), 80, 0.35),
                         {"turn": "on", "mode": "color", "red": 255, "green": 0, "blue": 0, "white": 0, "gain": 80,
                          "transition": 350})
        self.assertNotIn("transition", shelly.gen1_params((1, 2, 3), 5, 0))
        self.assertNotIn("mode", shelly.gen1_params((1, 2, 3), 5, 0, bulb=False))
        self.assertEqual(shelly.gen1_params((1, 2, 3), 5, 60)["transition"], 5000)    # (the most Gen1 takes)

    def test_gen2_params(self):
        self.assertEqual(shelly.gen2_params(0, (0, 255, 0), 60, 0.2),
                         {"id": 0, "on": True, "rgb": [0, 255, 0], "brightness": 60, "white": 0,
                          "transition_duration": 0.2})
        self.assertNotIn("white", shelly.gen2_params(1, (0, 255, 0), 60, 0, white=False))

    def test_models(self):
        self.assertEqual(shelly.gen1_endpoint("SHBLB-1"), "light")
        self.assertEqual(shelly.gen1_endpoint("SHCB-1"), "light")
        self.assertEqual(shelly.gen1_endpoint("SHRGBW2"), "color")
        for white in ("SHBDUO-1", "SHVIN-1", "SHDM-1", "SHSW-1", "SHPLG-S", ""):
            self.assertIsNone(shelly.gen1_endpoint(white), white)
        self.assertEqual(shelly.gen2_component({"switch:0": {}, "rgb:2": {}, "rgb:1": {}}), ("rgb", 1))
        self.assertEqual(shelly.gen2_component({"rgb:0": {}, "rgbw:3": {}}), ("rgbw", 3))
        self.assertIsNone(shelly.gen2_component({"switch:0": {}, "light:0": {}, "cct:0": {}}))


class TestRegistry(unittest.TestCase):
    def test_registered_as_a_beta_driver_that_listens_for_shellys(self):
        driver = registry.drivers()["shelly"]
        self.assertTrue(driver.beta)
        self.assertEqual(driver.title, "Shelly")
        self.assertIn("_shelly._tcp.local.", driver.mdns)
        self.assertIn("_http._tcp.local.", driver.mdns)
        self.assertIn("shelly", registry.MODULES)
        d = driver.describe()
        self.assertTrue(d["beta"])
        self.assertEqual([f["key"] for f in d["fields"]], ["host"])    # (an address, and no password field)

    def test_it_is_a_slow_light_for_the_light_show(self):
        from glowstage.show import SLOW_FPS
        self.assertLessEqual(shelly.ShellyDevice.max_fps, SLOW_FPS)
        self.assertFalse(shelly.ShellyDevice.fades)


class TestGen1Bulb(ShellyCase):
    def test_connect_and_the_state_it_reports(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        self.assertTrue(dev.online)
        self.assertEqual(dev.pixel_count, 1)
        self.assertEqual(dev.model, "SHBLB-1")
        self.assertEqual(dev.read_state(), {"on": True, "brightness": 40, "color": "#0a141e"})
        self.assertIn("Shelly", dev.describe()["label"])

    def test_color_and_brightness_are_sent_exactly(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color((255, 0, 0), LightState(brightness=80))
        dev.show_color((128, 0, 64), LightState(brightness=100))
        self.assertEqual(fake.commands(), [
            ("/light/0", {"turn": "on", "mode": "color", "red": "255", "green": "0", "blue": "0", "white": "0", "gain": "80"}),
            ("/light/0", {"turn": "on", "mode": "color", "red": "255", "green": "0", "blue": "128", "white": "0", "gain": "50"}),
        ])

    def test_the_glide_goes_along(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 2.0
        dev.show_color((0, 0, 255), LightState())
        self.assertEqual(fake.commands()[-1][1]["transition"], "2000")

    def test_off_and_on_again(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.power_off()
        dev.show_color((0, 255, 0), LightState(brightness=100))
        self.assertEqual(fake.commands()[0], ("/light/0", {"turn": "off"}))
        self.assertEqual(fake.commands()[1][1]["turn"], "on")
        dev.apply(LightState(on=False))
        self.assertEqual(fake.commands()[-1], ("/light/0", {"turn": "off"}))

    def test_apply_a_plain_color_state(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.apply(LightState(color="#ff8000", brightness=50))
        _, q = fake.commands()[-1]
        self.assertEqual((q["red"], q["green"], q["blue"], q["white"], q["gain"]), ("255", "128", "0", "0", "50"))

    def test_the_other_bulb_name(self):
        fake = self.fake("bulb", type_="SHCB-1")
        self.assertEqual(self.connected(fake).model, "SHCB-1")


class TestGen1Rgbw2(ShellyCase):
    def test_color_endpoint_without_mode(self):
        fake = self.fake("rgbw2")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color((0, 255, 255), LightState(brightness=30))
        self.assertEqual(fake.commands(), [
            ("/color/0", {"turn": "on", "red": "0", "green": "255", "blue": "255", "white": "0", "gain": "30"})])

    def test_white_mode_is_not_a_color_light(self):
        fake = self.fake("rgbw2", mode="white")
        with self.assertRaises(ValueError) as cm:
            device(fake).connect()
        self.assertIn("color mode", str(cm.exception))
        self.assertEqual(fake.commands(), [])

    def test_white_only_gen1_is_refused(self):
        fake = self.fake("bulb", type_="SHBDUO-1")
        with self.assertRaises(ValueError):
            device(fake).connect()


class TestGen2(ShellyCase):
    def test_rgbw_set(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        self.assertEqual(dev.gen, 2)
        self.assertEqual(dev.read_state(), {"on": False, "brightness": 55, "color": "#ff8000"})
        dev.moment = 0
        dev.show_color((255, 0, 0), LightState(brightness=80))
        dev.show_color((0, 128, 0), LightState(brightness=100))
        self.assertEqual(fake.commands(), [
            ("RGBW.Set", {"id": 0, "on": True, "rgb": [255, 0, 0], "brightness": 80, "white": 0}),
            ("RGBW.Set", {"id": 0, "on": True, "rgb": [0, 255, 0], "brightness": 50, "white": 0}),
        ])

    def test_off_and_the_glide(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        dev.moment = 0.35
        dev.power_off()
        dev.show_color((255, 0, 0), LightState())
        self.assertEqual(fake.commands()[0], ("RGBW.Set", {"id": 0, "on": False, "transition_duration": 0.35}))
        self.assertEqual(fake.commands()[1][1]["transition_duration"], 0.35)

    def test_rgb_component_has_no_white_channel(self):
        fake = self.fake("gen2", component="rgb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color((0, 0, 255), LightState(brightness=70))
        self.assertEqual(fake.commands(), [("RGB.Set", {"id": 0, "on": True, "rgb": [0, 0, 255], "brightness": 70})])

    def test_it_uses_the_component_it_finds(self):
        status = {"switch:0": {}, "rgbw:2": {"id": 2, "output": True, "rgb": [1, 2, 3], "brightness": 9}}
        fake = self.fake("gen2", status=status)
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color((255, 0, 0), LightState())
        self.assertEqual(fake.commands()[0][1]["id"], 2)

    def test_no_color_output_is_a_clear_message(self):
        fake = self.fake("gen2", status={"switch:0": {}, "light:0": {}, "light:1": {}})
        with self.assertRaises(ValueError) as cm:
            device(fake).connect()
        self.assertIn("RGB or RGBW", str(cm.exception))

    def test_an_rpc_error_is_reported(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        orig = fake.answer

        def answer(h, method, path, data):
            if data.get("method") == "RGBW.Set":
                return h._send({"id": 1, "error": {"code": -103, "message": "Invalid argument"}})
            return orig(h, method, path, data)
        fake.answer = answer
        with self.assertRaises(RuntimeError):
            dev.show_color((255, 0, 0), LightState())


class TestLogin(ShellyCase):
    def test_gen1_with_login_says_what_to_switch_off_and_is_not_asked_again_at_once(self):
        fake = self.fake("bulb", auth=True)
        dev = device(fake)
        with self.assertRaises(shelly.LoginRequired) as cm:
            dev.connect()
        self.assertIn("Restricted login", str(cm.exception))
        self.assertIn("Shelly app", str(cm.exception))
        self.assertLessEqual(len(str(cm.exception)), 120)     # (the window cuts the message there)
        self.assertEqual(len(fake.requests), 1)
        for _ in range(10):       # the 15-second reconnect round, over and over: no request at all
            with self.assertRaises(shelly.LoginRequired):
                dev.connect()
        self.assertEqual(len(fake.requests), 1)

    def test_it_looks_again_after_a_while_and_works_once_the_login_is_off(self):
        fake = self.fake("bulb", auth=True)
        now = [100.0]
        dev = device(fake)
        dev.clock = lambda: now[0]
        with self.assertRaises(shelly.LoginRequired):
            dev.connect()
        fake.auth = False
        now[0] += shelly.LOGIN_RETRY + 1
        dev.connect()
        self.assertTrue(dev.online)

    def test_gen2_with_login(self):
        fake = self.fake("gen2", auth=True)
        with self.assertRaises(shelly.LoginRequired):
            device(fake).connect()
        self.assertEqual(len(fake.requests), 1)

    def test_a_login_switched_on_later_stops_the_commands(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        fake.require_login = True
        with self.assertRaises(shelly.LoginRequired):
            dev.show_color((255, 0, 0), LightState())
        hits = len(fake.requests)
        for _ in range(5):
            with self.assertRaises(shelly.LoginRequired):
                dev.show_color((255, 0, 0), LightState())
        self.assertEqual(len(fake.requests), hits)

    def test_the_manager_shows_the_message_and_marks_it_offline(self):
        from glowstage.manager import friendly_error
        self.assertEqual(friendly_error(shelly.LoginRequired(shelly.LOGIN_MESSAGE)), shelly.LOGIN_MESSAGE)
        self.assertIsInstance(shelly.LoginRequired("x"), OSError)

    def test_a_found_light_with_login_is_still_found(self):
        fake = self.fake("bulb", auth=True)
        found = registry.drivers()["shelly"].probe({"host": f"127.0.0.1:{fake.port}"})
        self.assertEqual(found.dev_id, f"shelly:{MAC.lower()}")
        fake2 = self.fake("gen2", auth=True)
        self.assertEqual(registry.drivers()["shelly"].probe({"host": "127.0.0.1", "port": fake2.port}).extra["gen"], 2)

    def test_there_is_no_password_anywhere(self):
        driver = registry.drivers()["shelly"]
        self.assertFalse(any(f.get("secret") for f in driver.describe()["fields"]))


class TestNoAnswer(ShellyCase):
    def test_a_light_that_stops_answering_is_not_asked_in_a_storm_and_comes_back(self):
        fake = self.fake("bulb")
        now = [1000.0]
        dev = self.connected(fake)
        dev.clock = lambda: now[0]
        dev.moment = 0
        dev.show_color((255, 0, 0), LightState())
        fake.drop = True
        for _ in range(2):    # the first failures reach the light (one lost request is a blip)
            with self.assertRaises(OSError):
                dev.show_color((0, 255, 0), LightState())
        hits = len(fake.requests)
        for _ in range(50):   # then it is left alone: no request, and a plain "not answering"
            with self.assertRaises(TimeoutError):
                dev.show_color((0, 0, 255), LightState())
        self.assertEqual(len(fake.requests), hits)
        now[0] += 2.5         # one try after the first wait; it fails, and the wait doubles
        with self.assertRaises(OSError):
            dev.show_color((0, 0, 255), LightState())
        self.assertEqual(len(fake.requests), hits + 1)
        now[0] += 3.0         # (4 seconds are needed now)
        with self.assertRaises(TimeoutError):
            dev.show_color((0, 0, 255), LightState())
        self.assertEqual(len(fake.requests), hits + 1)
        fake.drop = False     # it is back (the next reconnect round comes after the wait)
        now[0] += shelly.BACKOFF_MAX + 1
        dev.connect()
        dev.show_color((0, 0, 255), LightState())
        self.assertEqual(fake.commands()[-1][1]["blue"], "255")
        self.assertEqual(dev._fails, 0)

    def test_the_wait_has_a_ceiling(self):
        fake = self.fake("bulb")
        now = [0.0]
        dev = device(fake)
        dev.clock = lambda: now[0]
        for _ in range(30):
            dev._failed()
        self.assertEqual(dev._blocked_until - now[0], shelly.BACKOFF_MAX)

    def test_a_light_that_has_been_gone_for_a_day_still_gets_its_wait(self):
        fake = self.fake("bulb")
        now = [0.0]
        dev = device(fake)
        dev.clock = lambda: now[0]
        dev._fails = 1100          # (one failed try a minute, for most of a day)
        dev._failed()
        self.assertEqual(dev._blocked_until - now[0], shelly.BACKOFF_MAX)

    def test_a_stream_to_a_dead_light_stops_after_a_few_tries(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.clock = lambda: 5000.0
        dev.moment = 0
        fake.drop = True
        hits = len(fake.requests)
        dev.begin_stream(LightState(mode="effect"))
        raised = []
        for i in range(60):
            try:
                dev.send_frame([(255, i, 0)])
            except ConnectionError as e:
                raised.append(e)
                break
            time.sleep(0.02)
        self.assertTrue(raised, "the manager must hear that the light doesn't answer")
        self.assertLessEqual(len(fake.requests) - hits, shelly.FAILS_BEFORE_BACKOFF)

    def test_a_refused_connection_marks_the_light_unreachable(self):
        port = closed_port(self)
        dev = shelly.ShellyDevice("shelly:x", "x", "127.0.0.1", port)
        dev.timeout = 0.5
        with self.assertRaises(OSError):
            dev.connect()
        self.assertFalse(dev.online)


class TestStreaming(ShellyCase):
    def test_frames_are_throttled_one_at_a_time_and_the_last_one_wins(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.begin_stream(LightState(mode="effect"))
        started = time.monotonic()
        for i in range(40):
            dev.send_frame([(255, 0, i), (255, 0, i)])
            time.sleep(0.01)
        time.sleep(0.5)
        elapsed = time.monotonic() - started
        sent = len(fake.commands())
        self.assertLessEqual(sent, int(elapsed * shelly.ShellyDevice.max_fps) + 2)
        self.assertGreaterEqual(sent, 2)
        self.assertEqual(fake.max_busy, 1)
        # a glide as long as the gap between updates keeps it smooth
        self.assertEqual(fake.commands()[0][1]["transition"], "200")
        # the last frame is what the light ends up showing
        last = fake.commands()[-1][1]
        self.assertEqual((last["red"], last["green"]), ("255", "0"))

    def test_a_still_frame_sends_nothing_new(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        dev.begin_stream(LightState(mode="effect"))
        for _ in range(10):
            dev.send_frame([(0, 255, 0)])
            self.assertTrue(wait_for(lambda: dev._latest is None))     # (the sender has taken this frame: it weighed it, one by one)
        time.sleep(0.25)                                                # (and a send that wrongly followed has had time to arrive)
        self.assertEqual(len(fake.commands()), 1)
        self.assertEqual(fake.commands()[0][1]["rgb"], [0, 255, 0])
        self.assertEqual(fake.commands()[0][1]["transition_duration"], 0.2)

    def test_a_dark_frame_is_off(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        dev.begin_stream(LightState(mode="effect"))
        dev.send_frame([(0, 0, 0)])
        self.assertTrue(wait_for(lambda: fake.commands()))
        self.assertEqual(fake.commands()[0][1]["on"], False)

    def test_ending_the_stream_stops_the_sender(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.begin_stream(LightState(mode="effect"))
        thread = dev._thread
        dev.end_stream()
        self.assertFalse(thread.is_alive())
        dev.send_frame([(1, 2, 3)])      # (nothing is listening: no error, no request)
        time.sleep(0.1)
        self.assertEqual(fake.commands(), [])


def zeroconf_record(port, address="127.0.0.1", props=None):
    info = SimpleNamespace(addresses=[socket.inet_aton(address)], port=port,
                           properties={k.encode(): v.encode() for k, v in (props or {}).items()})
    zc = mock.Mock()
    zc.get_service_info.return_value = info
    return zc


class TestDiscovery(ShellyCase):
    def discovery(self):
        found = []
        d = Discovery(found.append)
        for drv in registry.drivers().values():      # (what start() does, minus the real mDNS and scan threads)
            for service in drv.mdns:
                d._by_service.setdefault(service, []).append(drv)
        return d, found

    def test_a_gen2_announcement(self):
        fake = self.fake("gen2")
        d, found = self.discovery()
        d.add_service(zeroconf_record(fake.port, props={"gen": "2"}), "_shelly._tcp.local.",
                      "ShellyPlusRGBWPM-AABBCCDDEEFF._shelly._tcp.local.")
        self.assertEqual(len(found), 1)
        f = found[0]
        self.assertEqual((f.kind, f.dev_id, f.host, f.port), ("shelly", f"shelly:{MAC.lower()}", "127.0.0.1", fake.port))
        self.assertEqual((f.extra["gen"], f.extra["model"], f.extra["mac"]), (2, "PlusRGBWPM", MAC.lower()))
        self.assertIn("Shelly", f.label)

    def test_a_gen1_announcement_on_http(self):
        for kind, model in (("bulb", "SHBLB-1"), ("rgbw2", "SHRGBW2")):
            fake = self.fake(kind)
            d, found = self.discovery()
            name = ("shellycolorbulb-AABBCC" if kind == "bulb" else "shellyrgbw2-AABBCC") + "._http._tcp.local."
            d.add_service(zeroconf_record(fake.port), "_http._tcp.local.", name)
            self.assertEqual([(f.dev_id, f.extra["gen"], f.extra["model"]) for f in found],
                             [(f"shelly:{MAC.lower()}", 1, model)])

    def test_other_web_servers_are_not_even_asked(self):
        fake = self.fake("bulb")
        d, found = self.discovery()
        printer, router = zeroconf_record(fake.port), zeroconf_record(fake.port)
        d.add_service(printer, "_http._tcp.local.", "printer-1234._http._tcp.local.")
        d.update_service(router, "_http._tcp.local.", "Router._http._tcp.local.")
        self.assertEqual(found, [])
        self.assertEqual(fake.requests, [])
        printer.get_service_info.assert_not_called()      # (not even its address is looked up: a lookup can wait 3 s)
        router.get_service_info.assert_not_called()
        shelly_one = zeroconf_record(fake.port)
        d.add_service(shelly_one, "_http._tcp.local.", "ShellyColorBulb-AABBCC._http._tcp.local.")
        shelly_one.get_service_info.assert_called_once()
        self.assertEqual(len(found), 1)

    def test_white_only_shellys_are_left_out(self):
        d, found = self.discovery()
        for kind, name in (("type:SHDM-1", "shellydimmer-AABBCC"), ("type:SHBDUO-1", "shellybulbduo-AABBCC"),
                           ("type:SHSW-1", "shelly1-AABBCC"),
                           ("app:Plus1PM", "shellyplus1pm-AABBCC"), ("app:PlusDimmer", "shellyplusdimmer-AABBCC")):
            fake = self.fake(kind, status={"switch:0": {}, "light:0": {}})
            d.add_service(zeroconf_record(fake.port), "_http._tcp.local.", name + "._http._tcp.local.")
        self.assertEqual(found, [])

    def test_an_unknown_gen2_app_with_a_color_output_is_found(self):
        fake = self.fake("app:SomethingNew", status={"rgb:0": {"id": 0}})
        d, found = self.discovery()
        d.add_service(zeroconf_record(fake.port), "_shelly._tcp.local.", "x._shelly._tcp.local.")
        self.assertEqual(len(found), 1)

    def test_a_silent_device_is_skipped_without_trouble(self):
        d, found = self.discovery()
        port = closed_port(self)
        d.add_service(zeroconf_record(port), "_http._tcp.local.", "shellycolorbulb-AABBCC._http._tcp.local.")
        self.assertEqual(found, [])

    def test_a_light_with_login_is_found(self):
        fake = self.fake("rgbw2", auth=True)
        d, found = self.discovery()
        d.add_service(zeroconf_record(fake.port), "_http._tcp.local.", "shellyrgbw2-AABBCC._http._tcp.local.")
        self.assertEqual(len(found), 1)

    def test_update_announcements_find_it_too(self):
        fake = self.fake("gen2")
        d, found = self.discovery()
        d.update_service(zeroconf_record(fake.port), "_shelly._tcp.local.", "a._shelly._tcp.local.")
        self.assertEqual(len(found), 1)

    def test_the_config_entry_makes_the_same_light(self):
        fake = self.fake("gen2")
        driver = registry.drivers()["shelly"]
        f = driver.from_mdns("_shelly._tcp.local.", "a", "127.0.0.1", fake.port, {})
        entry = f.entry()
        dev = driver.create(f.dev_id, entry)
        self.assertEqual((dev.host, dev.port, dev.gen, dev.model, dev.mac), ("127.0.0.1", fake.port, 2, "PlusRGBWPM", MAC.lower()))
        dev.connect()
        self.assertTrue(dev.online)


class TestAddByAddress(ShellyCase):
    driver = None

    def setUp(self):
        super().setUp()
        self.driver = registry.drivers()["shelly"]

    def test_address_with_and_without_port(self):
        fake = self.fake("bulb")
        a = self.driver.probe({"host": f" 127.0.0.1:{fake.port} "})
        b = self.driver.probe({"host": f"http://127.0.0.1:{fake.port}/"})
        self.assertEqual((a.host, a.port, a.dev_id), ("127.0.0.1", fake.port, f"shelly:{MAC.lower()}"))
        self.assertEqual(a.dev_id, b.dev_id)

    def test_not_a_color_light(self):
        fake = self.fake("type:SHSW-1")
        with self.assertRaises(ValueError) as cm:
            self.driver.probe({"host": f"127.0.0.1:{fake.port}"})
        self.assertIn("not a color light", str(cm.exception))

    def test_not_a_shelly(self):
        fake = self.fake("bulb")
        with mock.patch.object(FakeShelly, "shelly_info", return_value={"hello": "world"}):
            with self.assertRaises(ValueError) as cm:
                self.driver.probe({"host": f"127.0.0.1:{fake.port}"})
        self.assertIn("not a Shelly", str(cm.exception))

    def test_nothing_there_and_nothing_typed(self):
        port = closed_port(self)
        with self.assertRaises(ValueError) as cm:
            self.driver.probe({"host": f"127.0.0.1:{port}"})
        self.assertIn("No Shelly answered", str(cm.exception))
        with self.assertRaises(ValueError):
            self.driver.probe({"host": "  "})


if __name__ == "__main__":
    unittest.main()
