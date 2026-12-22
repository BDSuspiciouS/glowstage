import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import mqtt
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.mqtt import (HomeAssistant, MqttError, connect_packet, decode_length, decode_string, effect_names,
                            encode_length, encode_string, parse_packet, parse_publish, publish_packet,
                            puback_packet, safe_id, subscribe_packet)
from tests.refused import refuse
from tests.test_remote_lights import FakeLight

PC = "testpc"
BASE = "glowstage/testpc"


def wait_for(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


class Packets(unittest.TestCase):
    def test_remaining_length_edges(self):
        for n, raw in ((0, b"\x00"), (127, b"\x7f"), (128, b"\x80\x01"), (16383, b"\xff\x7f"),
                       (16384, b"\x80\x80\x01"), (2097151, b"\xff\xff\x7f"), (2097152, b"\x80\x80\x80\x01"),
                       (268435455, b"\xff\xff\xff\x7f")):
            self.assertEqual(encode_length(n), raw, n)
            self.assertEqual(decode_length(raw), (n, len(raw)), n)

    def test_remaining_length_refused_and_unfinished(self):
        with self.assertRaises(ValueError):
            encode_length(268435456)
        with self.assertRaises(MqttError):
            decode_length(b"\xff\xff\xff\xff\x7f")
        self.assertIsNone(decode_length(b"\x80"))
        self.assertIsNone(decode_length(b"\x80\x80"))

    def test_strings(self):
        self.assertEqual(encode_string("a/b"), b"\x00\x03a/b")
        self.assertEqual(decode_string(b"xx\x00\x05caf\xc3\xa9", 2), ("caf\u00e9", 7))
        with self.assertRaises(MqttError):
            decode_string(b"\x00\x05ab")
        with self.assertRaises(MqttError):
            decode_string(b"\x00\x01\xff")
        with self.assertRaises(ValueError):
            encode_string("x" * 70000)

    def test_publish_qos0_and_qos1(self):
        raw = publish_packet("t/x", b"hi", 0, True)
        kind, flags, body, used = parse_packet(raw)
        self.assertEqual((kind, flags & 1, used), (3, 1, len(raw)))
        self.assertEqual(parse_publish(flags, body), ("t/x", b"hi", 0, True, 0))
        raw = publish_packet("t/x", b"hi", 1, False, 513)
        kind, flags, body, _ = parse_packet(raw)
        self.assertEqual(parse_publish(flags, body), ("t/x", b"hi", 1, False, 513))
        self.assertEqual(puback_packet(513), b"\x40\x02\x02\x01")

    def test_publish_qos2_or_a_cut_packet_is_refused(self):
        with self.assertRaises(MqttError):
            parse_publish(0x04, b"\x00\x01a\x00\x01")
        with self.assertRaises(MqttError):
            parse_publish(0x02, b"\x00\x01a")

    def test_parse_waits_for_the_rest_and_refuses_the_huge(self):
        raw = publish_packet("t", b"x" * 300, 0)
        self.assertIsNone(parse_packet(raw[:5]))
        self.assertIsNone(parse_packet(raw[:-1]))
        self.assertEqual(parse_packet(raw + b"more")[3], len(raw))
        with self.assertRaises(MqttError):
            parse_packet(b"\x30\xff\xff\x7f")           # (2 MB claimed)
        with self.assertRaises(MqttError):
            parse_packet(raw, max_size=100)

    def test_big_publish_uses_a_two_byte_length(self):
        raw = publish_packet("t", b"x" * 20000, 0)
        self.assertEqual(raw[1:4], b"\xa5\xa1\x01"[:0] + encode_length(20003))
        self.assertEqual(parse_packet(raw, 1 << 20)[3], len(raw))

    def test_subscribe(self):
        raw = subscribe_packet(7, [("a/+/set", 0)])
        kind, flags, body, _ = parse_packet(raw)
        self.assertEqual((kind, flags), (8, 2))
        self.assertEqual(body, b"\x00\x07\x00\x07a/+/set\x00")

    def test_safe_id(self):
        self.assertEqual(safe_id("desk"), "desk")
        self.assertNotEqual(safe_id("a b"), safe_id("a_b"))
        self.assertNotEqual(safe_id("all"), "all")
        self.assertRegex(safe_id("openrgb:Corsair/Core #1"), r"^[a-z0-9_-]+$")


# ---- a stand-in for the broker: a server on this PC, on a port Windows picks --------------------------

class Broker:
    def __init__(self, user="", password="", connack=0):
        self.user, self.password, self.connack = user, password, connack
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.lock = threading.Lock()
        self.conns: list[socket.socket] = []
        self.connects: list[dict] = []
        self.published: list[tuple[str, bytes, int, bool]] = []
        self.retained: dict[str, bytes] = {}
        self.subs: list[list[str]] = []
        self.garbage_next = False
        self.with_welcome = b""      # sent in one go with the CONNACK, once
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.closed = True
        self.drop()
        self.srv.close()

    def drop(self):
        with self.lock:
            conns, self.conns = self.conns, []
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()

    def _accept(self):
        while not self.closed:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with self.lock:
                self.conns.append(c)
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    @staticmethod
    def _parse_connect(body):
        proto, at = decode_string(body)
        level, flags, keep = body[at], body[at + 1], int.from_bytes(body[at + 2:at + 4], "big")
        at += 4
        info = {"proto": proto, "level": level, "flags": flags, "keepalive": keep}
        info["client_id"], n = decode_string(body, at)
        at += n
        if flags & 0x04:
            info["will_topic"], n = decode_string(body, at)
            at += n
            size = int.from_bytes(body[at:at + 2], "big")
            info["will"] = body[at + 2:at + 2 + size]
            at += 2 + size
            info["will_retain"] = bool(flags & 0x20)
            info["will_qos"] = (flags >> 3) & 3
        if flags & 0x80:
            info["user"], n = decode_string(body, at)
            at += n
        if flags & 0x40:
            info["password"], n = decode_string(body, at)
        return info

    def _serve(self, c):
        buf = bytearray()
        try:
            while True:
                got = parse_packet(buf)
                if got is None:
                    chunk = c.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                    continue
                kind, flags, body, used = got
                del buf[:used]
                if kind == 1:
                    info = self._parse_connect(body)
                    with self.lock:
                        self.connects.append(info)
                    code = self.connack
                    if self.user and (info.get("user") != self.user or info.get("password") != self.password):
                        code = 4
                    first, self.with_welcome = self.with_welcome, b""
                    c.sendall(bytes([0x20, 2, 0, code]) + first)
                    if code:
                        return
                    if self.garbage_next:
                        self.garbage_next = False
                        c.sendall(b"\xff\xff\xff\xff\xff")
                elif kind == 3:
                    topic, payload, qos, retain, pid = parse_publish(flags, body)
                    with self.lock:
                        self.published.append((topic, payload, qos, retain))
                        if retain:
                            if payload:
                                self.retained[topic] = payload
                            else:
                                self.retained.pop(topic, None)
                    if qos:
                        c.sendall(puback_packet(pid))
                elif kind == 8:
                    pid = body[:2]
                    topics, at = [], 2
                    while at < len(body):
                        t, n = decode_string(body, at)
                        topics.append(t)
                        at += n + 1
                    with self.lock:
                        self.subs.append(topics)
                    c.sendall(bytes([0x90, 2 + len(topics)]) + pid + bytes(len(topics)))
                elif kind == 12:
                    c.sendall(b"\xd0\x00")
                elif kind == 14:
                    return
        except (OSError, MqttError):
            return
        finally:
            c.close()

    def inject(self, topic, payload, retain=False):
        if isinstance(payload, dict):
            payload = json.dumps(payload)
        data = publish_packet(topic, payload.encode() if isinstance(payload, str) else payload, 0, retain)
        with self.lock:
            conns = list(self.conns)
        for c in conns:
            c.sendall(data)

    def sent(self, topic):
        with self.lock:
            return [p for t, p, _q, _r in self.published if t == topic]

    def state(self, seg):
        raw = self.retained.get(f"{BASE}/light/{seg}/state")
        return json.loads(raw) if raw else None

    def config(self, seg):
        raw = self.retained.get(f"homeassistant/light/glowstage_{mqtt.short(PC)}_{seg}/config")
        return json.loads(raw) if raw else None


class Bridge(unittest.TestCase):
    """The lights in Home Assistant, against the fake broker."""

    gap = 0.3

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "brightness": 60})
        self.broker = Broker()
        self.patches = [mock.patch("glowstage.mqtt.protect", lambda t: "enc:" + t),
                        mock.patch("glowstage.mqtt.unprotect", lambda b: b[4:] if b.startswith("enc:") else None)]
        for p in self.patches:
            p.start()
        self.ha = HomeAssistant(self.m, self.config, connect=None, retry=0.05, gap=self.gap, coalesce=0.02, pc=PC)
        self.ha.start()

    def tearDown(self):
        self.ha.stop()
        self.broker.close()
        for p in self.patches:
            p.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def on(self, **extra):
        opts = dict(on=True, host="127.0.0.1", port=self.broker.port, user="", tls=False, base="")
        opts.update(extra)
        self.ha.set_options(opts["on"], opts["host"], opts["port"], opts["user"], opts["tls"], opts["base"])

    def up(self):
        self.on()
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertTrue(wait_for(lambda: self.broker.state("desk") is not None and self.broker.state("all") is not None))

    # ---- connecting ---------------------------------------------------------------------------

    def test_off_until_switched_on(self):
        time.sleep(0.2)
        self.assertEqual(self.broker.connects, [])
        self.assertEqual(self.ha.describe()["status"], "off")
        self.assertEqual(self.ha.summary(), "off")

    def test_connect_says_hello_with_a_last_will(self):
        self.up()
        info = self.broker.connects[0]
        self.assertEqual((info["proto"], info["level"]), ("MQTT", 4))
        self.assertEqual(info["client_id"], "glowstage_" + mqtt.short(PC))
        self.assertEqual(info["will_topic"], BASE + "/status")
        self.assertEqual((info["will"], info["will_retain"], info["will_qos"]), (b"offline", True, 1))
        self.assertGreater(info["keepalive"], 0)
        self.assertNotIn("user", info)
        self.assertEqual(self.broker.retained[BASE + "/status"], b"online")

    def test_subscribes_to_commands(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.broker.subs))
        self.assertIn(BASE + "/light/+/set", self.broker.subs[0])

    def test_username_and_password(self):
        self.broker.user, self.broker.password = "ha", "s3cret"
        self.ha.set_password("s3cret")
        self.on(user="ha")
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertEqual(self.broker.connects[0]["user"], "ha")
        self.assertEqual(self.broker.connects[0]["password"], "s3cret")
        # the password is protected in the settings and never in what the window or the report sees
        self.assertEqual(self.ha.settings["password"], "enc:s3cret")
        self.assertNotIn("s3cret", json.dumps(self.ha.describe()))
        self.assertTrue(self.ha.describe()["hasPassword"])

    def test_wrong_password_is_said_in_words(self):
        self.broker.user, self.broker.password = "ha", "s3cret"
        self.ha.set_password("nope")
        self.on(user="ha")
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "refused"))
        self.assertEqual(self.ha.describe()["text"], "The broker didn't accept the username or password")
        self.assertEqual(self.broker.retained, {})
        self.assertEqual(self.ha.summary(), "wrong username or password")

    def test_unreachable_broker(self):
        port = self.broker.port
        refuse(self, port)      # (a port nothing listens on refuses at once, not after Windows' two seconds)
        self.broker.close()
        self.on(port=port)
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "unreachable"))
        self.assertEqual(self.ha.describe()["text"], "Can't reach the broker")

    def test_settings_are_checked(self):
        for bad in (dict(host=""), dict(port=0), dict(port="x"), dict(port=70000), dict(host="a b"), dict(base="a/#"),
                    dict(base="a +/b")):
            with self.assertRaises(ValueError, msg=bad):
                self.on(**bad)
        self.assertFalse(self.ha.settings["on"] and self.ha.settings["host"] == "")

    def test_default_base_and_a_chosen_one(self):
        self.assertEqual(self.ha.describe()["defaultBase"], BASE)
        self.on(base="/home/pc/")
        self.assertEqual(self.ha.base(), "home/pc")

    def test_test_button_connects_and_publishes_nothing(self):
        self.ha.settings.update(host="127.0.0.1", port=self.broker.port)
        got = self.ha.test()
        self.assertTrue(got["ok"], got)
        self.assertTrue(wait_for(lambda: self.broker.connects))
        self.assertEqual(self.broker.published, [])
        self.assertEqual(self.ha.describe()["status"], "off")
        self.broker.user, self.broker.password = "ha", "x"
        got = self.ha.test()
        self.assertEqual(got, {"ok": False, "text": "The broker didn't accept the username or password"})
        self.ha.settings["host"] = ""
        self.assertFalse(self.ha.test()["ok"])

    def test_test_button_when_nothing_listens(self):
        port = self.broker.port
        refuse(self, port)      # (a port nothing listens on refuses at once, not after Windows' two seconds)
        self.broker.close()
        self.ha.settings.update(host="127.0.0.1", port=port)
        self.assertEqual(self.ha.test(), {"ok": False, "text": "Can't reach the broker"})

    def test_a_malformed_packet_closes_the_connection_not_the_app(self):
        self.broker.garbage_next = True
        self.on()
        self.assertTrue(wait_for(lambda: len(self.broker.connects) >= 2))       # (it connected again)
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertTrue(wait_for(lambda: self.broker.state("desk") is not None))

    def test_what_comes_together_with_the_welcome_is_read_too(self):
        self.broker.with_welcome = publish_packet(f"{BASE}/control/all_off/set", b"PRESS", 0, False)
        self.on()
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))
        self.assertEqual(self.ha.describe()["status"], "connected")

    def test_nonsense_together_with_the_welcome_makes_it_connect_again(self):
        self.broker.with_welcome = b"\xff\xff\xff\xff\xff"
        self.on()
        self.assertTrue(wait_for(lambda: len(self.broker.connects) >= 2))
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))

    def test_an_oversized_packet_closes_the_connection(self):
        self.up()
        before = len(self.broker.connects)
        self.broker.inject("x/y", b"z" * (mqtt.MAX_PACKET + 10))
        self.assertTrue(wait_for(lambda: len(self.broker.connects) > before))

    # ---- discovery ----------------------------------------------------------------------------

    def test_discovery_of_each_light_and_all_lights(self):
        self.up()
        node = mqtt.short(PC)
        for seg, name in (("desk", "Name desk"), ("lamp", "Name lamp"), ("all", "All lights")):
            cfg = self.broker.config(seg)
            self.assertEqual(cfg["name"], name)
            self.assertEqual(cfg["unique_id"], f"glowstage_{node}_{seg}")
            self.assertEqual(cfg["object_id"], f"glowstage_{seg}")
            self.assertEqual(cfg["device"], {"identifiers": [f"glowstage_{node}"], "name": f"Glowstage on {PC}",
                                              "manufacturer": "Glowstage", "sw_version": cfg["device"]["sw_version"]})
            self.assertTrue(cfg["device"]["sw_version"])
            self.assertEqual(cfg["availability_topic"], BASE + "/status")
            self.assertEqual((cfg["payload_available"], cfg["payload_not_available"]), ("online", "offline"))
            self.assertEqual(cfg["schema"], "json")
            self.assertEqual(cfg["command_topic"], f"{BASE}/light/{seg}/set")
            self.assertEqual(cfg["state_topic"], f"{BASE}/light/{seg}/state")
            self.assertEqual(cfg["supported_color_modes"], ["rgb"])
            self.assertTrue(cfg["brightness"])
            self.assertEqual(cfg["brightness_scale"], 255)
            self.assertTrue(cfg["effect"])
            self.assertEqual(cfg["effect_list"], list(effect_names()))
        self.assertIn("Fire", self.broker.config("desk")["effect_list"])
        # retained, at QoS 1
        with self.broker.lock:
            sent = [(q, r) for t, p, q, r in self.broker.published if t.endswith("/config") and p]
        self.assertTrue(sent and all(x == (1, True) for x in sent))

    def test_a_hidden_light_is_not_announced(self):
        self.config["hidden"].append("lamp")
        self.on()
        self.assertTrue(wait_for(lambda: self.broker.state("desk") is not None))
        time.sleep(0.2)
        self.assertIsNone(self.broker.config("all"))                    # (one light: no All lights next to it)
        self.assertIsNone(self.broker.config("lamp"))
        self.assertIsNotNone(self.broker.config("desk"))

    def test_a_new_light_is_announced_and_a_removed_one_cleared(self):
        self.up()
        self.m._register(FakeLight("strip", "room"))
        self.m._changed()
        self.assertTrue(wait_for(lambda: self.broker.config("strip") is not None and self.broker.state("strip") is not None))
        self.config["hidden"].append("strip")
        self.m._changed()
        self.assertTrue(wait_for(lambda: self.broker.config("strip") is None))
        self.assertTrue(wait_for(lambda: self.broker.state("strip") is None))
        self.assertIsNotNone(self.broker.config("desk"))

    def test_switching_off_clears_the_configs(self):
        self.up()
        self.assertTrue(wait_for(lambda: any(t.endswith("/config") for t in self.broker.retained)))   # (under load it takes a moment)
        self.on(on=False)
        self.assertTrue(wait_for(lambda: not any(t.endswith("/config") for t in self.broker.retained)))
        self.assertTrue(wait_for(lambda: not any(t.startswith(BASE + "/light/") for t in self.broker.retained)))
        self.assertTrue(wait_for(lambda: self.broker.retained.get(BASE + "/status") == b"offline"))
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "off"))
        self.assertTrue(wait_for(lambda: self.ha.settings["known"] == []))

    def test_home_assistant_starting_gets_everything_again(self):
        self.up()
        before = len(self.broker.sent(f"homeassistant/light/glowstage_{mqtt.short(PC)}_desk/config"))
        self.broker.inject(mqtt.BIRTH, "online")
        self.assertTrue(wait_for(lambda: len(self.broker.sent(f"homeassistant/light/glowstage_{mqtt.short(PC)}_desk/config")) > before))

    def test_a_light_that_went_while_glowstage_was_off_is_cleared_at_the_next_start(self):
        self.m._register(FakeLight("strip", "room"))
        self.up()
        self.assertTrue(wait_for(lambda: self.broker.config("strip") is not None and self.broker.state("strip") is not None))
        self.ha.stop()                                  # (quitting keeps the lights announced)
        self.assertIsNotNone(self.broker.config("strip"))
        self.config["hidden"].append("strip")           # (gone while Glowstage was off)
        self.ha = HomeAssistant(self.m, self.config, retry=0.05, gap=self.gap, coalesce=0.02, pc=PC)
        self.ha.start()
        self.assertTrue(wait_for(lambda: self.broker.config("strip") is None))
        self.assertTrue(wait_for(lambda: self.broker.state("strip") is None))
        self.assertIsNotNone(self.broker.config("desk"))

    def test_a_light_that_only_dims_gets_no_color_and_no_looks(self):
        bulb = FakeLight("bulb", "room")
        bulb.has_color = False
        self.m._register(bulb)
        self.m.update(["bulb"], {"on": True, "brightness": 50})
        self.up()
        self.assertTrue(wait_for(lambda: self.broker.config("bulb") is not None and self.broker.state("bulb") is not None))
        cfg = self.broker.config("bulb")
        self.assertEqual(cfg["supported_color_modes"], ["brightness"])
        self.assertFalse(cfg["effect"])
        self.assertNotIn("effect_list", cfg)
        s = self.broker.state("bulb")
        self.assertEqual((s["color_mode"], s["state"], s["brightness"]), ("brightness", "ON", 128))
        self.assertNotIn("color", s)
        self.assertEqual(self.broker.config("desk")["supported_color_modes"], ["rgb"])      # (the others stay as they were)
        self.assertEqual(self.broker.state("desk")["color_mode"], "rgb")

    # ---- state --------------------------------------------------------------------------------

    def test_state_of_a_light_and_of_all_lights(self):
        self.up()
        s = self.broker.state("desk")
        self.assertEqual((s["state"], s["color_mode"], s["brightness"]), ("ON", "rgb", 153))      # (60 % of 255)
        self.assertEqual(s["color"], {"r": 124, "g": 77, "b": 255})
        self.assertIsNone(s["effect"])
        self.assertEqual(self.broker.state("all")["brightness"], 153)
        with self.broker.lock:
            sent = [(q, r) for t, p, q, r in self.broker.published if t.endswith("/state")]
        self.assertTrue(all(x == (1, True) for x in sent))

    def test_a_change_in_glowstage_is_published(self):
        self.up()
        self.m.update(["desk"], {"mode": "color", "color": "#ff8000", "brightness": 100})
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["color"] == {"r": 255, "g": 128, "b": 0}))
        self.assertEqual(self.broker.state("desk")["brightness"], 255)
        self.assertEqual(self.broker.state("lamp")["brightness"], 153)
        self.m.update(["desk"], {"mode": "effect", "effect": "fire"})
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["effect"] == "Fire"))
        self.m.update(["desk"], {"on": False})
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["state"] == "OFF"))

    def test_a_look_not_in_the_list_is_no_effect(self):
        self.up()
        self.m.update(["desk"], {"mode": "effect", "effect": "music_show"})
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["state"] == "ON"))
        time.sleep(0.1)
        self.assertIsNone(self.broker.state("desk")["effect"])

    def test_states_are_rate_limited_per_light(self):
        self.up()
        topic = f"{BASE}/light/desk/state"
        before = len(self.broker.sent(topic))
        start = time.monotonic()
        for i in range(60):             # (a look would do this every frame)
            self.m.update(["desk"], {"brightness": 10 + i})
            time.sleep(0.005)
        took = time.monotonic() - start
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["brightness"] == round(69 * 255 / 100)))
        n = len(self.broker.sent(topic)) - before
        self.assertLessEqual(n, int(took / self.gap) + 3)
        self.assertGreaterEqual(n, 1)
        self.assertEqual(len(self.broker.sent(f"{BASE}/light/lamp/state")), 1)    # (a light that didn't change isn't sent again)

    def test_the_same_state_is_not_sent_twice(self):
        self.up()
        topic = f"{BASE}/light/desk/state"
        n = len(self.broker.sent(topic))
        for _ in range(3):
            self.m._changed()
            time.sleep(0.1)
        self.assertEqual(len(self.broker.sent(topic)), n)

    # ---- commands -----------------------------------------------------------------------------

    def command(self, seg, data):
        self.broker.inject(f"{BASE}/light/{seg}/set", data)

    def test_a_kept_command_is_not_a_command(self):
        """A "set" the broker kept (retained) comes again after every reconnect: it was made once, long
        ago, and must not switch the light now. A command made now does."""
        self.up()
        self.broker.inject(f"{BASE}/light/desk/set", {"state": "ON", "color": {"r": 0, "g": 0, "b": 255}}, retain=True)
        self.command("desk", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}})       # (sent after it: arrives after it)
        self.assertTrue(wait_for(lambda: self.m.states["desk"].color == "#ff0000"))
        seen = []
        real = self.m.update
        self.m.update = lambda *a, **k: (seen.append(a), real(*a, **k))[1]
        self.broker.inject(f"{BASE}/light/desk/set", {"state": "OFF"}, retain=True)
        self.command("desk", {"state": "ON", "brightness": 255})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].brightness == 100))
        offs = [a for a in seen if len(a) > 1 and isinstance(a[1], dict) and a[1].get("on") is False]
        self.assertEqual(offs, [])                              # (the kept OFF never came through)
        self.assertEqual(self.m.states["desk"].color, "#ff0000")

    def test_commands_change_the_light(self):
        self.up()
        self.command("desk", {"state": "ON", "brightness": 128, "color": {"r": 255, "g": 128, "b": 0}})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].color == "#ff8000"))
        st = self.m.states["desk"]
        self.assertEqual((st.mode, st.brightness, st.on), ("color", 50, True))
        self.assertEqual(self.m.states["lamp"].color, "#7c4dff")           # (only the light that was named)
        self.command("desk", {"state": "ON", "effect": "Fire"})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].mode == "effect"))
        self.assertEqual(self.m.states["desk"].effect, "fire")
        self.command("desk", {"state": "OFF"})
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))
        self.command("desk", {"state": "ON", "transition": 2})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].on))
        self.assertEqual(self.m.states["desk"].mode, "effect")          # (nothing else changed)
        self.command("desk", "OFF")
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))

    def test_a_color_or_look_switches_a_light_on(self):
        self.up()
        self.m.update(["lamp"], {"on": False})
        self.command("lamp", {"color": {"r": 0, "g": 255, "b": 0}})
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].on))
        self.assertEqual(self.m.states["lamp"].color, "#00ff00")

    def test_a_command_is_published_back_as_state(self):
        self.up()
        self.command("desk", {"state": "ON", "brightness": 255})
        self.assertTrue(wait_for(lambda: self.broker.state("desk")["brightness"] == 255))

    def test_bad_commands_change_nothing(self):
        self.up()
        before = {i: s.to_dict() for i, s in self.m.states.items()}
        for bad in ({"state": "MAYBE"}, {"brightness": "high"}, {"brightness": True}, {"color": "red"},
                    {"color": {"r": 1, "g": 2}}, {"color": {"r": "a", "g": 2, "b": 3}}, {"effect": "No such look"},
                    {"state": "ON", "effect": 5}, {}, {"brightness": float("nan")}):
            self.command("desk", bad)
        self.command("desk", b"{not json")
        self.command("desk", "[1, 2]")
        self.command("nothere", {"state": "OFF"})
        time.sleep(0.4)
        self.assertEqual(before, {i: s.to_dict() for i, s in self.m.states.items()})
        self.assertEqual(self.ha.describe()["status"], "connected")
        self.assertEqual(len(self.broker.connects), 1)

    def test_a_bad_command_does_not_change_anything_even_half(self):
        self.up()
        self.command("desk", {"state": "ON", "brightness": 10, "color": {"r": 300, "g": 0, "b": "x"}})
        time.sleep(0.3)
        self.assertEqual(self.m.states["desk"].brightness, 60)

    def test_a_command_for_all_lights(self):
        self.up()
        self.command("all", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}, "brightness": 255})
        self.assertTrue(wait_for(lambda: all(s.color == "#ff0000" and s.brightness == 100 for s in self.m.states.values())))
        self.command("all", {"state": "OFF"})
        self.assertTrue(wait_for(lambda: not any(s.on for s in self.m.states.values())))
        self.assertTrue(wait_for(lambda: self.broker.state("all")["state"] == "OFF"))

    def test_locked_lights_by_hand_and_in_all(self):
        self.up()
        self.m.set_locked("lamp", True)
        # a command that names the light is by hand on that light: it changes although it is left alone
        self.command("lamp", {"state": "ON", "color": {"r": 0, "g": 0, "b": 255}})
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].color == "#0000ff"))
        # "all lights" skips it, like the tray's all on and off
        self.command("all", {"state": "OFF"})
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))
        self.assertTrue(self.m.states["lamp"].on)
        self.command("all", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].color == "#ff0000"))
        self.assertEqual(self.m.states["lamp"].color, "#0000ff")

    def test_an_offline_light_is_not_commanded(self):
        self.up()
        self.m.devices["lamp"].online = False
        self.command("lamp", {"state": "OFF"})
        time.sleep(0.3)
        self.assertTrue(self.m.states["lamp"].on)

    def test_undo_covers_a_look_from_home_assistant(self):
        self.up()
        self.command("desk", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].color == "#ff0000"))
        self.assertTrue(self.m.can_undo())
        self.m.undo()
        self.assertEqual(self.m.states["desk"].color, "#7c4dff")

    def test_a_brightness_slider_is_not_an_undo_step(self):
        self.up()
        self.command("desk", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].color == "#ff0000"))
        for v in (100, 150, 200):
            self.command("desk", {"state": "ON", "brightness": v})
        self.assertTrue(wait_for(lambda: self.m.states["desk"].brightness == 78))
        self.m.undo()
        self.assertEqual(self.m.states["desk"].color, "#7c4dff")        # (back before the color, not before the slider)

    # ---- the connection drops -----------------------------------------------------------------

    def test_reconnects_and_announces_everything_again(self):
        self.up()
        self.broker.drop()
        self.assertTrue(wait_for(lambda: len(self.broker.connects) >= 2))
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.broker.retained.clear()
        self.broker.drop()
        self.assertTrue(wait_for(lambda: len(self.broker.connects) >= 3))
        self.assertTrue(wait_for(lambda: self.broker.config("desk") is not None and self.broker.state("desk") is not None))
        self.assertEqual(self.broker.retained[BASE + "/status"], b"online")
        self.command("desk", {"state": "OFF"})                          # (and the commands work again)
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))

    def test_the_wait_grows_while_the_broker_is_away(self):
        port = self.broker.port
        refuse(self, port)      # (a port nothing listens on refuses at once, not after Windows' two seconds)
        self.broker.close()
        self.ha._retry = 0.05
        self.on(port=port)
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "unreachable"))
        self.assertIsNotNone(self.ha._client)

    def test_stopping_does_not_hang(self):
        self.up()
        t = time.monotonic()
        self.ha.stop()
        self.assertLess(time.monotonic() - t, 3)

    def test_diagnostics_never_hold_the_password(self):
        self.ha.set_password("s3cret")
        self.assertNotIn("s3cret", self.ha.summary())
        self.assertNotIn("s3cret", json.dumps(self.ha.describe()))

    def test_clearing_the_password(self):
        self.ha.set_password("s3cret")
        self.ha.clear_password()
        self.assertEqual(self.ha.settings["password"], "")
        with self.assertRaises(ValueError):
            self.ha.set_password("")


class Closing(unittest.TestCase):
    def test_a_closing_connection_reads_what_is_left_until_the_broker_closes(self):
        """(closing with unread acks in it would reset the connection, and the broker could drop our last packets)"""
        ours, broker = socket.socketpair()
        try:
            broker.sendall(bytes([0x40, 2, 0, 1]) * 50)       # (acks we never read)
            broker.shutdown(socket.SHUT_WR)
            started = time.monotonic()
            mqtt._drain(ours, 2.0)
            self.assertLess(time.monotonic() - started, 1.0)
            ours.settimeout(0.1)
            self.assertEqual(ours.recv(10), b"")
        finally:
            ours.close(), broker.close()

    def test_a_broker_that_never_closes_holds_it_up_no_longer_than_the_limit(self):
        ours, broker = socket.socketpair()
        try:
            started = time.monotonic()
            mqtt._drain(ours, 0.3)
            self.assertLess(time.monotonic() - started, 1.0)
        finally:
            ours.close(), broker.close()


if __name__ == "__main__":
    unittest.main()
