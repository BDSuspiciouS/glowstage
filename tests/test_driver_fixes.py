"""Fixes in the light drivers (Yeelight, Twinkly, Razer Chroma, WiZ, ASRock GPU, Home Assistant, Elgato,
Magic Home, QMK and the HID helper), each against a stub on 127.0.0.1 or a fake HID object.
Nothing here touches a real light or device."""

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from glowstage.config import Config
from glowstage.devices import asrock_gpu, elgato, homeassistant as ha, magichome, net, qmk_keyboard
from glowstage.devices import nanoleaf, razer_chroma, registry, twinkly, wiz, wled, yeelight
from glowstage.devices.razer_chroma import ChromaError, RazerChroma
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests.refused import closed_port, refuse
from tests import test_homeassistant as tha
from tests import test_magichome as tmh
from tests import test_razer as trz
from tests import test_twinkly as ttw
from tests import test_wiz as twz
from tests import test_yeelight as tye
from tests.test_elgato import COLOR_LIGHT, FakeElgato


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class Slammer:
    """A port that accepts a connection and closes it at once: a light that is gone, answering at
    once (a closed port takes seconds to refuse on Windows)."""

    def __init__(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(5)
        self.server.settimeout(0.1)
        self.port = self.server.getsockname()[1]
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop:
            try:
                conn, _ = self.server.accept()
            except OSError:
                continue
            conn.close()

    def close(self):
        self._stop = True
        self._thread.join(1)
        self.server.close()


def slammer(test) -> int:
    s = Slammer()
    test.addCleanup(s.close)
    return s.port


# ---- 1. Yeelight: paced, newest last, power only when needed, quota waited out ---------------

class QuotaBulb(tye.FakeBulb):
    """Answers "client quota exceeded" to the first `quota` set_rgb commands."""

    quota = 0

    def _on_line(self, raw, out):
        msg = json.loads(raw)
        if msg["method"] == "set_rgb" and self.quota > 0:
            self.quota -= 1
            with self.lock:
                self.lines.append(raw)
            out.write(json.dumps({"id": msg["id"], "error": {"code": -1, "message": "client quota exceeded"}}).encode()
                      + b"\r\n")
            return
        super()._on_line(raw, out)


class YeelightPacing(unittest.TestCase):
    def setUp(self):
        self.bulb = tye.FakeBulb()
        self.addCleanup(self.bulb.close)

    def device(self, bulb=None, interval=0.3):
        dev = yeelight.YeelightDevice("yeelight:x", "Lamp", "127.0.0.1", (bulb or self.bulb).port,
                                      "color", tye.COLOR_SUPPORT)
        dev.moment = 0
        dev.min_interval = interval
        self.addCleanup(dev._cancel_pending)
        return dev

    def rgbs(self, bulb=None):
        return [c["params"][0] for c in (bulb or self.bulb).commands() if c["method"] == "set_rgb"]

    def test_a_drag_goes_out_paced_and_ends_with_the_newest_color(self):
        dev = self.device()
        started = time.monotonic()
        for i in range(1, 41):   # a drag: forty colors at once
            dev.show_color((i, 0, 0), LightState(brightness=50))
        self.assertLess(time.monotonic() - started, 0.25)    # (the drag itself never waits)
        self.assertTrue(tye.wait_for(lambda: self.rgbs() and self.rgbs()[-1] == yeelight._rgb_int((40, 0, 0))))
        self.assertLessEqual(len(self.rgbs()), 2)             # the first one at once, the newest after the interval

    def test_two_colors_closer_than_the_interval_are_not_both_sent(self):
        dev = self.device(interval=0.4)
        dev.show_color((10, 0, 0), LightState())
        dev.show_color((20, 0, 0), LightState())
        time.sleep(0.1)
        self.assertEqual(self.rgbs(), [yeelight._rgb_int((10, 0, 0))])
        self.assertTrue(tye.wait_for(lambda: len(self.rgbs()) == 2))
        self.assertEqual(self.rgbs()[1], yeelight._rgb_int((20, 0, 0)))

    def test_set_power_is_only_sent_while_the_light_may_be_off(self):
        dev = self.device(interval=0.05)
        dev.show_color((10, 0, 0), LightState())
        time.sleep(0.1)
        dev.show_color((20, 0, 0), LightState())
        time.sleep(0.1)
        dev.show_color((30, 0, 0), LightState())
        methods = [c["method"] for c in self.bulb.commands()]
        self.assertEqual(methods.count("set_power"), 1)
        self.assertEqual(methods.count("set_rgb"), 3)
        dev.power_off()
        dev.show_color((40, 0, 0), LightState())       # (off again: it must be switched on)
        time.sleep(0.4)
        self.assertEqual([c["method"] for c in self.bulb.commands()].count("set_power"), 3)

    def test_power_off_drops_a_color_that_still_waits(self):
        dev = self.device(interval=0.3)
        dev.show_color((10, 0, 0), LightState())
        dev.show_color((20, 0, 0), LightState())
        dev.power_off()
        time.sleep(0.5)
        self.assertEqual(self.rgbs(), [yeelight._rgb_int((10, 0, 0))])
        self.assertEqual(self.bulb.commands()[-1]["params"][0], "off")

    def test_a_quota_answer_is_waited_out_and_the_newest_state_applied(self):
        bulb = QuotaBulb()
        bulb.quota = 1
        self.addCleanup(bulb.close)
        dev = self.device(bulb, interval=0.05)
        dev.quota_wait = 0.2
        dev.show_color((10, 0, 0), LightState())           # answered with the quota error: no exception
        dev.show_color((99, 0, 0), LightState())           # and a newer color comes in meanwhile
        self.assertTrue(tye.wait_for(lambda: self.rgbs(bulb)[-1:] == [yeelight._rgb_int((99, 0, 0))]))
        self.assertEqual(bulb.quota, 0)


# ---- 10. discovery leaves through every network card ----------------------------------------

class SearchPerInterface(unittest.TestCase):
    def test_the_search_goes_out_of_one_socket_per_local_address(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(0.5)
        self.addCleanup(rx.close)
        with mock.patch.object(net, "local_ipv4s", return_value=["127.0.0.1", "127.0.0.2"]),                 mock.patch.object(net, "search_sockets", wraps=net.search_sockets) as make:
            net.udp_search(b"hello", ("127.0.0.1", rx.getsockname()[1]), 0.2, lambda d: None, spread=True)
        self.assertEqual(make.call_args.args[0], ["", "127.0.0.1", "127.0.0.2"])   # (the default card, then each address)
        data, _ = rx.recvfrom(100)
        self.assertEqual(data, b"hello")

    def test_a_unicast_search_uses_one_socket(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(0.5)
        self.addCleanup(rx.close)
        with mock.patch.object(net, "local_ipv4s", return_value=["127.0.0.1", "127.0.0.2"]),                 mock.patch.object(net, "search_sockets", wraps=net.search_sockets) as make:
            net.udp_search(b"hello", ("127.0.0.1", rx.getsockname()[1]), 0.2, lambda d: None, spread=False)
        self.assertEqual(make.call_args.args[0], [""])
        rx.recvfrom(100)
        with self.assertRaises(OSError):
            rx.recvfrom(100)                              # (one message, not one per address)

    def test_an_address_that_cannot_be_bound_is_left_out(self):
        socks = net.search_sockets(["", "203.0.113.9"])    # (not an address of this PC)
        self.addCleanup(lambda: [s.close() for s in socks])
        self.assertEqual(len(socks), 1)

    def test_answers_from_any_card_are_collected(self):
        resp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        resp.bind(("127.0.0.1", 0))
        resp.settimeout(2)
        self.addCleanup(resp.close)

        def answer():
            _, addr = resp.recvfrom(100)
            resp.sendto(b"pong", addr)

        t = threading.Thread(target=answer, daemon=True)
        t.start()
        got = net.udp_search(b"ping", ("127.0.0.1", resp.getsockname()[1]), 0.5, lambda d: d, spread=False)
        t.join(2)
        self.assertEqual(got, [b"pong"])

    def test_yeelight_and_twinkly_spread_only_their_group_or_broadcast_address(self):
        with mock.patch.object(yeelight, "udp_search", return_value=[]) as search:
            yeelight.discover(0.1)
            yeelight.discover(0.1, ("127.0.0.1", 1982))
        self.assertEqual([c.kwargs["spread"] for c in search.call_args_list], [True, False])
        with mock.patch.object(twinkly, "udp_search", return_value=[]) as search:
            twinkly.discover(0.1)
            twinkly.discover(0.1, ("127.0.0.1", 5555))
        self.assertEqual([c.kwargs["spread"] for c in search.call_args_list], [True, False])


# ---- 2. Twinkly: the token is renewed, and a light that went away is noticed ------------------

class TwinklyAlive(ttw.TwinklyBase):
    def test_an_old_token_is_renewed_before_the_light_refuses_it(self):
        fake, dev = self.start()
        dev.connect()
        self.assertEqual(fake.logins, 1)
        dev._token_at -= 4 * 3600                      # (a token about to run out)
        dev.show_color((1, 2, 3), LightState())
        self.assertEqual(fake.logins, 2)
        self.assertEqual({c[2] for c in fake.after_connect()}, {ttw.token_for(2)})

    def test_a_fresh_token_is_kept(self):
        fake, dev = self.start()
        dev.connect()
        dev.show_color((1, 2, 3), LightState())
        self.assertEqual(fake.logins, 1)

    def test_a_stream_renews_the_token_and_goes_back_to_rt(self):
        fake, dev = self.start()
        self.udp_receiver(dev)
        dev.heartbeat = 0.05
        dev.connect()
        dev.begin_stream(LightState(mode="effect"))
        self.addCleanup(dev.end_stream)
        dev._token_at -= 4 * 3600
        self.assertTrue(wait_for(lambda: fake.logins == 2))
        self.assertTrue(wait_for(lambda: len([c for c in fake.calls if c[1] == "/xled/v1/led/mode"
                                              and c[3] == {"mode": "rt"}]) == 2))
        self.assertEqual(dev._token8, b"TOKEN002")     # (the frames carry the new token)
        dev.send_frame([(1, 2, 3)] * 3)               # and no error comes of it

    def test_a_stream_checks_the_light_over_http(self):
        fake, dev = self.start()
        self.udp_receiver(dev)
        dev.heartbeat = 0.05
        dev.connect()
        before = len([c for c in fake.calls if c[1] == "/xled/v1/gestalt"])
        dev.begin_stream(LightState(mode="effect"))
        self.assertTrue(wait_for(lambda: len([c for c in fake.calls if c[1] == "/xled/v1/gestalt"]) >= before + 3))
        dev.send_frame([(1, 2, 3)] * 3)               # a light that answers: nothing wrong
        dev.end_stream()
        time.sleep(0.15)
        seen = len(fake.calls)
        time.sleep(0.25)
        self.assertEqual(len(fake.calls), seen)        # (the check stops with the stream)

    def test_a_light_that_stops_answering_raises_from_the_next_frame(self):
        fake, dev = self.start()
        self.udp_receiver(dev)
        dev.heartbeat = 0.05
        dev.connect()
        dev.begin_stream(LightState(mode="effect"))
        self.addCleanup(dev.end_stream)
        dev.port = slammer(self)                       # (as if the light dropped off the network)
        raised = []

        def frames():
            try:
                dev.send_frame([(1, 2, 3)] * 3)
            except OSError as e:
                raised.append(e)
            return raised

        self.assertTrue(wait_for(frames))
        self.assertIsInstance(raised[0], ConnectionError)   # (the manager marks the light offline on this)


# ---- 3, 6, 7. Razer Chroma ----------------------------------------------------------------

class KeepAliveSdk(trz.FakeSdk):
    """The fake Synapse, speaking HTTP/1.1 so that a connection can stay open; counts the connections."""

    def __init__(self):
        class Handler11(trz.Handler):
            protocol_version = "HTTP/1.1"

        ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), Handler11)
        self.lock = threading.Lock()
        self.registered, self.effects, self.results = [], [], {}
        self.heartbeats = self.deleted = self.connections = 0
        self.broken = False
        self.uri_host = "127.0.0.1"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def process_request(self, request, client_address):
        with self.lock:
            self.connections += 1
        super().process_request(request, client_address)


class RazerKeepsItsConnection(unittest.TestCase):
    def setUp(self):
        self.sdk = KeepAliveSdk()
        self.addCleanup(self.sdk.close)
        self.settings = {"on": True, "types": ["keyboard"]}
        self.changes = 0
        self.p = RazerChroma(self.settings, self.changed, lambda: None, base=self.sdk.base, heartbeat=30, retry=0.05)
        self.addCleanup(self.p.stop)
        self.p.start()
        trz.wait_for(self, lambda: self.p.describe()["status"] == "connected")
        self.light = self.p.devices["razer:keyboard"]

    def changed(self):
        self.changes += 1

    def frame(self, i):
        self.light.send_frame([(i, 0, 0)] * self.light.pixel_count)

    def test_frames_share_one_connection(self):
        base = self.sdk.connections
        for i in range(1, 31):
            self.frame(i)
            self.assertTrue(self.light.wait_written(2))
        self.assertEqual(len(self.sdk.sent("keyboard")), 30)
        self.assertLessEqual(self.sdk.connections - base, 1)

    def test_a_connection_that_died_is_replaced(self):
        self.frame(1)
        self.assertTrue(self.light.wait_written(2))
        self.light._link["conn"].sock.close()           # (the connection is gone, as after an idle timeout)
        self.frame(2)
        self.assertTrue(self.light.wait_written(2))
        self.assertEqual(len(self.sdk.sent("keyboard")), 2)
        self.assertTrue(self.light.online)               # (and Synapse wasn't taken for gone)

    def test_a_reply_that_is_no_object_is_a_chroma_error(self):
        class ListHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_PUT(self):
                body = b"[1, 2]"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), ListHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with self.assertRaises(ChromaError):
            RazerChroma._request("127.0.0.1", server.server_port, "/x", "PUT", None)

    def test_a_lost_session_takes_the_lights_offline_and_gives_them_their_look_again(self):
        self.frame(7)
        self.assertTrue(self.light.wait_written(2))
        self.assertIsNotNone(self.light._last)
        self.sdk.broken = True                             # (the session is gone: the re-register fails too)
        before = self.changes
        self.p.lost()
        self.assertFalse(self.light.online)
        self.assertIsNone(self.light._last)                # (what was written last is no longer known)
        self.assertGreater(self.changes, before)           # (the manager hears of it)
        self.sdk.broken = False
        trz.wait_for(self, lambda: self.p.describe()["status"] == "connected")
        trz.wait_for(self, lambda: self.light.online)
        self.assertIsNone(self.light._last)
        self.assertGreater(self.changes, before + 1)       # (and again, so that it applies the look)

    def test_the_same_frame_is_written_again_after_a_dropped_write(self):
        self.frame(5)
        self.assertTrue(self.light.wait_written(2))
        self.p.lost()
        trz.wait_for(self, lambda: self.light.online)
        self.frame(5)                                      # (the manager re-applies: the same frame, which is not deduped)
        self.assertTrue(self.light.wait_written(2))
        self.assertEqual(len(self.sdk.sent("keyboard")), 2)


class RazerThreadSurvives(trz.Base):
    def test_an_address_that_is_not_one_does_not_end_the_thread(self):
        original = RazerChroma._register
        calls = []

        def flaky(self):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("Port could not be cast to integer value")   # (what urlsplit(...).port raises)
            return original(self)

        with mock.patch.object(RazerChroma, "_register", flaky):
            p = self.provider()
            self.switch_on(p)
        self.assertGreaterEqual(len(calls), 2)
        self.assertTrue(p._thread.is_alive())

    def test_a_port_that_is_no_number_is_survived_for_real(self):
        self.sdk.uri_host = "127.0.0.1"
        original = trz.Handler.do_POST

        def bad_port(handler):
            if not getattr(self, "answered_bad", False):
                self.answered_bad = True
                return handler._answer(200, {"sessionid": 1, "uri": "http://127.0.0.1:notaport/chromasdk"})
            return original(handler)

        with mock.patch.object(trz.Handler, "do_POST", bad_port):
            p = self.provider()
            self.switch_on(p)
        self.assertTrue(p._thread.is_alive())
        self.assertTrue(self.answered_bad)


# ---- 4. WiZ: one lost answer is no stall ---------------------------------------------------

class WizLostAnswer(twz.DeviceTests):
    def test_a_lost_answer_to_a_still_frame_does_not_take_the_light_offline(self):
        light = self.light()
        dev = self.make(light)
        dev.stall_after = 0.2
        dev.probe_wait = 0.5
        dev.connect()
        dev.begin_stream(LightState(mode="effect"))
        light.silent = True
        dev.send_frame([(255, 0, 0)])                  # sent; the answer is lost
        light.silent = False
        time.sleep(0.3)
        dev.send_frame([(255, 0, 0)])                  # still frame: nothing new to answer, so the light is asked
        time.sleep(0.15)
        dev.send_frame([(255, 0, 0)])                  # ... and it answered
        time.sleep(0.4)
        dev.send_frame([(255, 0, 0)])                  # no stall left, no error
        self.assertIsNone(dev._waiting)

    def test_without_an_answer_to_that_question_either_it_is_gone(self):
        light = self.light()
        dev = self.make(light)
        dev.stall_after = 0.1
        dev.probe_wait = 0.2
        dev.connect()
        dev.begin_stream(LightState(mode="effect"))
        light.silent = True
        dev.send_frame([(255, 0, 0)])
        time.sleep(0.2)
        dev.send_frame([(255, 0, 0)])                  # (asks)
        time.sleep(0.3)
        with self.assertRaises(TimeoutError):
            dev.send_frame([(255, 0, 0)])


# Only the two tests above: the inherited ones are run by test_wiz.py itself.
for _name in [n for n in dir(twz.DeviceTests) if n.startswith("test_")]:
    if _name not in ("test_a_lost_answer_to_a_still_frame_does_not_take_the_light_offline",
                     "test_without_an_answer_to_that_question_either_it_is_gone"):
        setattr(WizLostAnswer, _name, None)


# ---- 5. ASRock GPU: the night limit ---------------------------------------------------------

class FakeController:
    def __init__(self):
        self.lock = threading.RLock()
        self.error = None
        self.sets: list[tuple[int, tuple]] = []

    def set(self, channel, rgb):
        self.sets.append((channel, rgb))

    def flush(self, timeout):
        return True


class AsrockNightLimit(unittest.TestCase):
    def light(self):
        ctl = FakeController()
        dev = asrock_gpu.AsrockGpuDevice(ctl, "asrock:x", "GPU", [0, 3], "label")
        dev.cap = 30
        return ctl, dev

    def test_an_effect_stays_under_the_night_limit(self):
        ctl, dev = self.light()
        dev.apply(LightState(on=True, mode="effect", effect="rainbow", brightness=100))
        self.assertEqual(len(ctl.sets), 2)
        self.assertLessEqual(max(max(rgb) for _, rgb in ctl.sets), 77)
        self.assertGreater(max(max(rgb) for _, rgb in ctl.sets), 0)

    def test_a_plain_color_stays_under_the_night_limit(self):
        ctl, dev = self.light()
        dev.apply(LightState(on=True, mode="color", color="#ffffff", brightness=100))
        self.assertLessEqual(max(max(rgb) for _, rgb in ctl.sets), 77)

    def test_without_a_limit_nothing_changes(self):
        ctl, dev = self.light()
        dev.cap = None
        dev.apply(LightState(on=True, mode="effect", effect="rainbow", brightness=100))
        self.assertGreater(max(max(rgb) for _, rgb in ctl.sets), 200)


# ---- 8. Home Assistant ----------------------------------------------------------------------

class HomeAssistantFixes(tha.Base):
    def connected(self):
        hub = self.hub()
        hub.connect()
        light = hub.devices[f"{hub.id}:light.desk"]
        return hub, light

    def test_a_streamed_call_glides_a_tenth_of_a_second_whatever_the_glide_is(self):
        hub, light = self.connected()
        light.moment = 2.0                              # (the user's slow glide)
        light.send_frame([(255, 0, 0)])
        self.assertTrue(self.wait_for(lambda: self.services()))
        self.assertEqual(self.services()[-1]["body"]["transition"], ha.STREAM_TRANSITION)
        light.show_color((255, 0, 0), LightState())     # a plain color keeps the user's glide
        self.assertEqual(self.services()[-1]["body"]["transition"], 2.0)

    def test_a_new_address_rebuilds_the_connection(self):
        entry = {"kind": "homeassistant", "host": "127.0.0.2", "port": self.port, "label": "Home",
                 "url": f"http://127.0.0.2:{self.port}", "token": tha.TOKEN}
        hub = self.driver.create("homeassistant:abc", entry)
        self.hubs.append(hub)
        refuse(self, self.port, "127.0.0.2")            # (nothing listens there: refused at once, not after Windows' two seconds)
        with self.assertRaises(OSError):
            hub.connect()                               # (nothing listens there)
        hub.host = "127.0.0.1"                          # the manager follows the light to its new address
        self.assertEqual(hub.api.host, "127.0.0.1")
        self.assertEqual(hub.api.port, self.port)
        self.assertEqual(entry["url"], f"http://127.0.0.1:{self.port}")
        hub.connect()
        self.assertTrue(hub.online)
        self.assertEqual({d.host for d in hub.devices.values()}, {"127.0.0.1"})

    def test_the_sender_follows_a_new_address_too(self):
        dead = slammer(self)
        entry = {"kind": "homeassistant", "host": "127.0.0.1", "port": dead, "label": "Home",
                 "url": f"http://127.0.0.1:{dead}", "token": tha.TOKEN}
        hub = self.driver.create("homeassistant:abc", entry)
        self.hubs.append(hub)
        hub.devices = {"x": ha.HALight("x", "Desk", hub, "light.desk")}
        light = hub.devices["x"]
        light.send_frame([(255, 0, 0)])                 # (fails: nobody listens; the sender keeps a connection)
        time.sleep(0.3)
        hub.api = ha._Api(self.url, tha.TOKEN)         # (a new address)
        light.send_frame([(0, 255, 0)])
        self.assertTrue(self.wait_for(lambda: self.services()))

    def test_a_hub_that_tells_its_own_id_is_known_by_it(self):
        found = self.driver.from_mdns("_home-assistant._tcp.local.", "x", "10.0.0.5", 8123,
                                      {"uuid": "abc-123", "location_name": "Home"})
        self.assertEqual((found.dev_id, found.extra["uuid"]), ("homeassistant:abc-123", "abc-123"))
        old = self.driver.from_mdns("s", "x", "10.0.0.5", 8123, {})
        self.assertEqual(old.dev_id, "homeassistant:10.0.0.5:8123")      # (as before, without one)
        self.assertNotIn("uuid", old.extra)
        with mock.patch.object(ha._Api, "call", side_effect=[{"message": "API running."},
                                                              {"location_name": "Home", "unique_id": "u-1"}]):
            probed = self.driver.probe({"url": self.url, "token": tha.TOKEN})
        self.assertEqual((probed.dev_id, probed.extra["uuid"]), ("homeassistant:u-1", "u-1"))

    def test_a_streamed_light_that_cannot_be_reached_raises(self):
        hub, light = self.connected()
        light.send_frame([(255, 0, 0)])
        self.assertTrue(self.wait_for(lambda: self.services()))
        hub.api = ha._Api(f"http://127.0.0.1:{slammer(self)}", tha.TOKEN)   # (the address goes dead)
        raised = []

        def frames():
            try:
                light.send_frame([(7, 7, 7)])
            except ConnectionError as e:
                raised.append(e)
            time.sleep(0.02)
            return raised

        self.assertTrue(self.wait_for(frames, 8.0))
        self.assertNotIn("light.desk", hub._last_sent)    # (and the dedupe forgot what it thought was shown)

    def test_a_still_color_is_sent_again_now_and_then(self):
        hub, light = self.connected()
        began = time.monotonic()
        with mock.patch.object(ha, "KEEPALIVE_S", 0.3):
            for _ in range(30):
                light.send_frame([(0, 0, 255)])
                time.sleep(0.04)
        elapsed = time.monotonic() - began               # (a busy machine stretches the loop: so more are allowed)
        self.assertGreaterEqual(len(self.services()), 3)
        self.assertLessEqual(len(self.services()), int(elapsed / 0.3) + 2)


class ManagerKnowsAHubByItsId(unittest.TestCase):
    def test_a_hub_on_a_new_address_is_the_same_hub(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            self.addCleanup(m._stop.set)
            m._reconnect = lambda target: None
            entry = {"kind": "homeassistant", "host": "127.0.0.1", "port": 8123, "label": "Home",
                     "url": "http://127.0.0.1:8123", "token": "t"}
            m.config["devices"]["homeassistant:127.0.0.1:8123"] = entry
            hub = ha.HAHub("homeassistant:127.0.0.1:8123", entry)
            m.hubs[hub.id] = hub

            def found(host):
                return registry.Found("homeassistant", "homeassistant:abc", host, 8123, "Home",
                                      {"url": f"http://{host}:8123", "uuid": "abc"})

            m._on_discovered(found("127.0.0.1"))        # same address: known, and now its id is remembered
            self.assertEqual(entry["uuid"], "abc")
            m._on_discovered(found("127.0.0.3"))        # a new address: the same hub, not a second one
            self.assertEqual(list(m.hubs), ["homeassistant:127.0.0.1:8123"])
            self.assertEqual(list(m.config["devices"]), ["homeassistant:127.0.0.1:8123"])
            self.assertEqual((hub.host, hub.api.host, entry["host"]), ("127.0.0.3", "127.0.0.3", "127.0.0.3"))
            self.assertEqual(entry["url"], "http://127.0.0.3:8123")


# ---- 9. Elgato, Magic Home: a dead light is noticed, a light that came back catches up ---------

class ElgatoStream(unittest.TestCase):
    def start(self):
        fake = FakeElgato(COLOR_LIGHT)
        self.addCleanup(fake.close)
        dev = elgato.ElgatoDevice("elgato:x", "Elgato", "127.0.0.1", fake.port)
        self.addCleanup(dev._stop_sender)
        dev.connect()
        return fake, dev

    def test_a_light_that_cannot_be_reached_raises_from_the_next_frame(self):
        fake, dev = self.start()
        dev.begin_stream(LightState(mode="effect"))
        dev.port = slammer(self)
        raised = []

        def frames():
            try:
                dev.send_frame([(200, 0, 0)])
            except ConnectionError as e:
                raised.append(e)
            time.sleep(0.02)
            return raised

        self.assertTrue(wait_for(frames, 8.0))

    def test_a_still_frame_is_sent_again_now_and_then(self):
        fake, dev = self.start()
        dev.begin_stream(LightState(mode="effect"))
        began = time.monotonic()
        with mock.patch.object(elgato, "KEEPALIVE_S", 0.3):
            for _ in range(30):
                dev.send_frame([(0, 0, 200)])
                time.sleep(0.04)
        elapsed = time.monotonic() - began               # (a busy machine stretches the loop: so more are allowed)
        sent = fake.bodies()[1:]                         # (the first is begin_stream's "on")
        self.assertGreaterEqual(len(sent), 3)
        self.assertLessEqual(len(sent), int(elapsed / 0.3) + 2)

    def test_a_working_light_never_raises(self):
        fake, dev = self.start()
        dev.begin_stream(LightState(mode="effect"))
        for i in range(20):
            dev.send_frame([(i * 10, 0, 0)])
            time.sleep(0.03)

    def test_the_id_is_the_mdns_id_whether_or_not_the_info_call_works(self):
        info = {"serialNumber": "BW123", "productName": "Key Light"}
        works = elgato._found("10.0.0.2", 9123, info, "3C:6A:9D:00:11:22", "Elgato Key Light")
        timeout = elgato._found("10.0.0.2", 9123, {}, "3C:6A:9D:00:11:22", "Elgato Key Light")
        self.assertEqual(works.dev_id, timeout.dev_id)
        self.assertEqual(works.extra["uuid"], "3C:6A:9D:00:11:22")
        by_hand = elgato._found("10.0.0.2", 9123, info)         # (added by IP: the serial, as before)
        self.assertEqual(by_hand.dev_id, "elgato:BW123")
        self.assertNotIn("uuid", by_hand.extra)


class MagicHomeStream(tmh.MagicHomeTestCase):
    def test_a_frame_never_opens_the_connection_itself(self):
        ctl = self.controller()
        dev = self.device(ctl)
        gate = threading.Event()                          # (the connection comes up when this is set)
        self.addCleanup(gate.set)
        real_ready = dev._ready
        dev._ready = lambda *a, **k: (gate.wait(10), real_ready(*a, **k))[1]
        started = time.monotonic()
        dev.send_frame([(9, 9, 9)])                       # (no connection yet: dropped, a reconnect is started)
        self.assertLess(time.monotonic() - started, 3.0)  # (a frame that waited for the connection would wait for the gate)
        self.assertEqual(ctl.commands, [])
        self.assertIsNone(dev._sock)
        gate.set()
        self.assertTrue(wait_for(lambda: dev._sock is not None))
        dev.send_frame([(9, 9, 9)])
        self.assertEqual(ctl.only_bytes(1), [magichome.color_command((9, 9, 9))])

    def test_an_unreachable_controller_raises_from_the_next_frame(self):
        dev = magichome.MagicHomeDevice("magichome:x", "Magic Home", "127.0.0.1", closed_port(self))
        raised = []

        def frames():
            try:
                dev.send_frame([(1, 2, 3)])
            except ConnectionError as e:
                raised.append(e)
            time.sleep(0.01)
            return raised

        with mock.patch.object(magichome, "RECONNECT_BACKOFF_S", 0.02):
            self.assertTrue(wait_for(frames, 5.0))

    def test_a_still_color_is_sent_again_now_and_then(self):
        ctl = self.controller()
        dev = self.device(ctl)
        dev.begin_stream(LightState(mode="effect"))
        began = time.monotonic()
        with mock.patch.object(magichome, "KEEPALIVE_S", 0.3):
            for _ in range(30):
                dev.send_frame([(0, 0, 200)])
                time.sleep(0.04)
        elapsed = time.monotonic() - began               # (a busy machine stretches the loop: so more are allowed)
        colors = [c for c in ctl.only_bytes(1) if c[0] == 0x31]
        self.assertGreaterEqual(len(colors), 3)
        self.assertLessEqual(len(colors), int(elapsed / 0.3) + 2)

    def test_a_color_is_sent_again_after_the_connection_dropped(self):
        ctl = self.controller()
        dev = self.device(ctl)
        dev.begin_stream(LightState(mode="effect"))
        dev.send_frame([(5, 5, 5)])
        ctl.wait(2)
        ctl.drop_connections()
        time.sleep(0.2)
        with mock.patch.object(magichome, "KEEPALIVE_S", 0.2), mock.patch.object(magichome, "RECONNECT_BACKOFF_S", 0.05):
            for _ in range(80):                           # (the same frame all the time: the repeat finds the dead connection)
                dev.send_frame([(5, 5, 5)])
                if len([c for c in ctl.only_bytes(1) if c[0] == 0x31]) >= 2:
                    break
                time.sleep(0.05)
        self.assertEqual(len([c for c in ctl.only_bytes(1) if c[0] == 0x31]), 2)


# ---- 11. HID helper and QMK keyboard ---------------------------------------------------------

@unittest.skipUnless(sys.platform == "win32", "the HID helper is Windows only")
class HidTimeout(unittest.TestCase):
    def test_a_timed_out_transfer_is_cancelled_and_waited_for_before_it_is_freed(self):
        import ctypes
        from glowstage.devices import hidio

        order = []
        k32 = mock.Mock()
        k32.CreateEventW.return_value = 5
        k32.WaitForSingleObject.side_effect = lambda h, t: order.append("wait") or 258      # WAIT_TIMEOUT
        k32.CancelIo.side_effect = lambda h: order.append("cancel") or 1
        k32.GetOverlappedResult.side_effect = lambda h, ov, done, wait: order.append(("result", wait)) or 1
        k32.CloseHandle.side_effect = lambda h: order.append("close") or 1
        dev = hidio.HidDevice.__new__(hidio.HidDevice)
        dev.handle = 7
        with mock.patch.object(hidio, "k32", k32), mock.patch.object(ctypes, "get_last_error",
                                                                     return_value=hidio.ERROR_IO_PENDING):
            with self.assertRaises(TimeoutError):
                dev._io(lambda *a: 0, (ctypes.c_char * 4)(), 4, 10)
        self.assertEqual(order, ["wait", "cancel", ("result", True), "close"])


class FakeHid:
    """A HID interface that answers SignalRGB's queries (or doesn't)."""

    def __init__(self, leds=20, answers=True, on_write=None):
        self.leds, self.answers, self.on_write = leds, answers, on_write
        self.writes: list[bytes] = []
        self._reply = None
        self.closed = False

    def flush(self):
        pass

    def write(self, payload, timeout_ms=1000):
        self.writes.append(bytes(payload))
        if self.on_write:
            self.on_write(self, bytes(payload))
        cmd = payload[0]
        if cmd == qmk_keyboard.CMD_PROTOCOL:
            self._reply = bytes([cmd, 1, 0, 6])
        elif cmd == qmk_keyboard.CMD_LEDS:
            self._reply = bytes([cmd, self.leds])
        else:
            self._reply = None

    def read(self, timeout_ms):
        reply, self._reply = self._reply, None
        return reply if self.answers else None

    def close(self):
        self.closed = True


INFO = {"path": "fake", "vid": 0x1234, "pid": 0x5678, "usage_page": 0xFF60, "usage": 0x61, "product": "Test board"}


def writers() -> int:
    return len([t for t in threading.enumerate() if t.name.startswith("writer:qmk:1234")])


class QmkWriter(unittest.TestCase):
    def patched(self, hid):
        patches = [mock.patch.object(qmk_keyboard, "_raw_interfaces", return_value=[INFO]),
                   mock.patch.object(qmk_keyboard, "HidDevice", lambda path: hid)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_a_board_that_does_not_answer_gets_no_writer_thread(self):
        self.patched(FakeHid(answers=False))
        before = writers()
        for _ in range(3):
            self.assertEqual(qmk_keyboard.discover(), [])
        self.assertEqual(writers(), before)

    def test_a_board_that_answered_gets_its_writer_once(self):
        hid = FakeHid()
        self.patched(hid)
        before = writers()
        (kb,) = qmk_keyboard.discover()
        self.addCleanup(lambda: setattr(kb, "online", False))
        self.assertEqual(writers(), before + 1)
        kb.connect()                                      # (a reconnect keeps the one thread)
        self.assertEqual(writers(), before + 1)
        kb.send_frame([(1, 2, 3)] * 20)
        self.assertTrue(kb.wait_written(2))
        self.assertTrue(any(w[0] == qmk_keyboard.CMD_COLORS for w in hid.writes))

    def test_any_error_leaves_the_writer_running(self):
        hid = FakeHid()
        self.patched(hid)
        (kb,) = qmk_keyboard.discover()
        hid.on_write = lambda h, payload: (_ for _ in ()).throw(RuntimeError("odd"))
        kb.send_frame([(1, 2, 3)] * 20)
        self.assertTrue(kb.wait_written(2))
        self.assertFalse(kb.online)                        # (marked gone, as for any failed write)
        self.assertTrue(kb._writer_thread.is_alive())
        hid.on_write = None
        kb.connect()
        kb.send_frame([(4, 5, 6)] * 20)
        self.assertTrue(kb.wait_written(2))
        self.assertTrue(any(w[0] == qmk_keyboard.CMD_COLORS for w in hid.writes))

    def test_a_close_in_the_middle_of_a_frame_does_not_kill_the_writer(self):
        hid = FakeHid()
        self.patched(hid)
        (kb,) = qmk_keyboard.discover()
        kb._software = False
        hid.writes.clear()
        hid.on_write = lambda h, payload: kb.close() if payload[0] == qmk_keyboard.CMD_SOFTWARE else None
        kb.send_frame([(1, 2, 3)] * 20)
        self.assertTrue(kb.wait_written(2))
        self.assertTrue(kb._writer_thread.is_alive())
        self.assertEqual(len([w for w in hid.writes if w[0] == qmk_keyboard.CMD_COLORS]), 3)   # (the frame finished)


# ---- 12. WLED and Nanoleaf: a stream is UDP, so a light that lost power is noticed over HTTP ------------

class FakeJsonLight(ThreadingHTTPServer):
    """A light's HTTP side: `answer(method, path, body)` gives (status, json); every call is recorded."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []
        light = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                light.calls.append((self.command, self.path, body))
                status, obj = light.answer(self.command, self.path, body)
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = _do

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self):
        return self.server_address[1]

    def count(self, method, path):
        return len([c for c in list(self.calls) if c[0] == method and c[1] == path])

    def close(self):
        self.shutdown()
        self.server_close()


class NullSocket:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


WLED_JSON = {"info": {"name": "Strip", "leds": {"count": 30}, "ver": "0.14", "udpport": 21324, "uptime": 100},
             "state": {"on": True, "bri": 128, "seg": [{"id": 0}]}, "effects": ["Solid", "Blink"], "palettes": ["Default"]}


class WledStream(unittest.TestCase):
    def start(self, uptime=lambda: 100):
        def answer(method, path, body):
            if path == "/json":
                return 200, WLED_JSON
            if path == "/json/info":
                return 200, {**WLED_JSON["info"], "uptime": uptime()}
            return 200, {"success": True}
        light = FakeJsonLight(answer)
        self.addCleanup(light.close)
        dev = wled.WledDevice("wled:x", "Strip", f"127.0.0.1:{light.port}")
        dev._sock.close()
        dev._sock = NullSocket()
        dev.heartbeat = 0.05
        dev.connect()
        dev.begin_stream(LightState(mode="effect"))
        self.addCleanup(dev._beat_stop.set)
        return light, dev

    def test_a_strip_that_answers_is_left_alone_and_the_check_stops_with_the_stream(self):
        light, dev = self.start()
        self.assertTrue(wait_for(lambda: light.count("GET", "/json/info") >= 3))
        dev.send_frame([(1, 2, 3)] * 30)               # (nothing wrong: no error)
        self.assertEqual(len(dev._sock.sent), 1)
        dev.end_stream()
        time.sleep(0.2)
        seen = len(light.calls)
        time.sleep(0.25)
        self.assertEqual(len(light.calls), seen)

    def test_a_strip_that_lost_power_and_started_again_raises_from_the_next_frame(self):
        up = [100]
        light, dev = self.start(uptime=lambda: up[0])
        up[0] = 3                                       # (its uptime started over)

        def frames():
            try:
                dev.send_frame([(1, 2, 3)] * 30)
            except OSError as e:
                return [e]
        found = []
        self.assertTrue(wait_for(lambda: found.extend(frames() or []) or found))
        self.assertIsInstance(found[0], ConnectionError)    # (the manager marks the light offline on this)

    def test_a_strip_that_stops_answering_raises_from_the_next_frame(self):
        light, dev = self.start()
        light.answer = lambda method, path, body: (500, {})   # (as if the WiFi dropped: nothing useful comes back)

        def frames():
            try:
                dev.send_frame([(1, 2, 3)] * 30)
            except OSError as e:
                return [e]
        found = []
        self.assertTrue(wait_for(lambda: found.extend(frames() or []) or found))
        self.assertIsInstance(found[0], ConnectionError)

    def test_one_answer_lost_on_the_wifi_is_not_gone(self):
        light, dev = self.start()
        real, lost = light.answer, []

        def once(method, path, body):
            if path == "/json/info" and not lost:
                lost.append(1)
                return 500, {}
            return real(method, path, body)
        light.answer = once
        self.assertTrue(wait_for(lambda: light.count("GET", "/json/info") >= 4))
        dev.send_frame([(1, 2, 3)] * 30)                # (no error: it answered again)

    def test_a_udp_port_that_cannot_be_one_is_not_used(self):
        data = {**WLED_JSON, "info": {**WLED_JSON["info"], "udpport": 70000}}
        light = FakeJsonLight(lambda method, path, body: (200, data))
        self.addCleanup(light.close)
        dev = wled.WledDevice("wled:x", "Strip", f"127.0.0.1:{light.port}")
        self.addCleanup(dev._sock.close)
        dev.connect()
        self.assertEqual(dev.udp_port, 21324)           # (70000 made every frame raise OverflowError)

    def test_adding_by_hand_a_page_that_is_not_wled_says_so(self):
        # Something answered /json/info with a page, not JSON: that made probe raise AttributeError
        # (not the readable ValueError the "Add a light" window shows).
        light = FakeJsonLight(lambda method, path, body: (200, b"<html>router</html>"))
        self.addCleanup(light.close)
        with self.assertRaises(ValueError):
            wled.Driver().probe({"host": f"127.0.0.1:{light.port}"})


class NanoleafStream(unittest.TestCase):
    def start(self):
        self.select = "*Static*"

        def answer(method, path, body):
            if method == "PUT" and path.endswith("/effects") and body and body.get("write"):
                self.select = "*ExtControl*"
            if path.endswith("/effects/select"):
                return 200, self.select
            if path.endswith("/api/v1/tok/"):
                return 200, {"name": "Shapes", "model": "NL42", "firmwareVersion": "1",
                             "panelLayout": {"layout": {"positionData": [{"panelId": 1, "x": 0, "y": 0, "shapeType": 7}]}},
                             "effects": {"effectsList": ["Flames"], "select": self.select}, "state": {}}
            return 204, b""
        light = FakeJsonLight(answer)
        self.addCleanup(light.close)
        dev = nanoleaf.NanoleafDevice("nanoleaf:x", "Shapes", "127.0.0.1", light.port, "tok")
        dev._sock.close()
        dev._sock = NullSocket()
        dev.heartbeat = 0.05
        dev.connect()
        dev.begin_stream(LightState(mode="effect", brightness=60))
        self.addCleanup(dev._beat_stop.set)
        return light, dev

    def activations(self, light):
        return len([c for c in light.calls if c[0] == "PUT" and c[1].endswith("/effects") and c[2] and "write" in c[2]])

    def test_panels_that_answer_are_left_alone_and_the_check_stops_with_the_stream(self):
        light, dev = self.start()
        self.assertTrue(wait_for(lambda: light.count("GET", "/api/v1/tok/effects/select") >= 4))
        dev.send_frame([(1, 2, 3)])
        self.assertEqual(self.activations(light), 1)
        dev.end_stream()
        time.sleep(0.2)
        seen = len(light.calls)
        time.sleep(0.25)
        self.assertEqual(len(light.calls), seen)

    def test_panels_that_came_back_with_their_own_look_are_taken_again(self):
        light, dev = self.start()
        self.assertTrue(wait_for(lambda: light.count("GET", "/api/v1/tok/effects/select") >= 2))
        self.select = "Flames"                          # (a power cut: they are back on their own look)
        self.assertTrue(wait_for(lambda: self.activations(light) == 2))
        self.assertEqual(light.calls[-1][2] if light.calls[-1][1].endswith("/state") else
                         [c for c in light.calls if c[1].endswith("/state")][-1][2],
                         {"on": {"value": True}, "brightness": {"value": 60, "duration": 0}})
        dev.send_frame([(1, 2, 3)])                     # (and no error comes of it)

    def test_one_answer_lost_on_the_wifi_is_not_gone(self):
        light, dev = self.start()
        real, lost = light.answer, []

        def once(method, path, body):
            if path.endswith("/effects/select") and not lost:
                lost.append(1)
                return 500, {}
            return real(method, path, body)
        light.answer = once
        self.assertTrue(wait_for(lambda: light.count("GET", "/api/v1/tok/effects/select") >= 4))
        dev.send_frame([(1, 2, 3)])                     # (no error: they answered again)

    def test_panels_that_stop_answering_raise_from_the_next_frame(self):
        light, dev = self.start()
        light.answer = lambda method, path, body: (500, {})

        def frames():
            try:
                dev.send_frame([(1, 2, 3)])
            except OSError as e:
                return [e]
        found = []
        self.assertTrue(wait_for(lambda: found.extend(frames() or []) or found))
        self.assertIsInstance(found[0], ConnectionError)


if __name__ == "__main__":
    unittest.main()
