"""What Home Assistant's commands (mqtt.py) do with messages that are too big, not JSON, nested too deep or out of
range, and how a light's id becomes a topic level (no wildcards, no slashes, no two lights on one topic).
The commands are handed straight to the bridge: no broker, no network."""

import json
import tempfile
import unittest
from pathlib import Path

from glowstage import mqtt
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.mqtt import HomeAssistant, safe_id
from tests.test_remote_lights import FakeLight


class Ids(unittest.TestCase):
    def test_a_topic_level_has_no_wildcard_slash_or_space(self):
        for dev_id in ("a/b", "a+b", "a#", "#", "+", "x y", "../..", "a\nb", "a\x00b", "é", "💡", "", " ", "/", "$SYS", "a\\b",
                       "openrgb:Corsair/Core #1", "A" * 500, "all", "control_preset"):
            with self.subTest(dev_id=dev_id[:20]):
                self.assertRegex(safe_id(dev_id), r"^[a-z0-9_-]{1,60}$")

    def test_different_ids_stay_different(self):
        ids = ["a b", "a_b", "a/b", "A_B", "a+b", "a#b", "é", "è", "💡", "🔦", "", " ", "all", "All", "control_all_on", "a-b", "a  b"]
        ids += ["x" * 70, "x" * 70 + "y", "x" * 61, "x" * 60, "x" * 59]
        made = {i: safe_id(i) for i in ids}
        self.assertEqual(len(set(made.values())), len(ids), made)

    def test_a_short_clean_id_is_kept_as_it_was(self):
        for dev_id in ("desk", "hue-1", "light_2", "a" * 60):
            self.assertEqual(safe_id(dev_id), dev_id)


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 50})
        self.ha = HomeAssistant(self.m, self.config, pc="testpc")
        self.ha._segments = {"desk": "desk"}
        self.topic = self.ha.base() + "/light/desk/set"

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def look(self):
        st = self.m.states["desk"]
        return st.on, st.mode, st.color, st.brightness

    def send(self, payload):
        self.ha._message(self.topic, payload if isinstance(payload, bytes) else json.dumps(payload).encode())

    def test_what_isnt_a_command_changes_nothing(self):
        before = self.look()
        for payload in (b"", b"{", b"[]", b"null", b"5", b'"ON"', b"\xff\xfe\x00", b"{}", b"[" * 30000 + b"]" * 30000,
                        b'{"a":' * 5000, b"9" * 10000, b'{"state": "MAYBE"}', b'{"state": ["ON"]}', b'{"state": {}}',
                        b'{"brightness": "high"}', b'{"brightness": NaN}', b'{"brightness": Infinity}', b'{"brightness": -Infinity}',
                        b'{"brightness": true}', b'{"brightness": [1]}', b'{"color": "red"}', b'{"color": []}',
                        b'{"color": {"r": NaN, "g": 0, "b": 0}}', b'{"color": {"r": "1", "g": 0, "b": 0}}', b'{"color": {"r": 1}}',
                        b'{"color": {"r": null, "g": 0, "b": 0}}', b'{"effect": "nothing like it"}', b'{"effect": ["rainbow"]}',
                        b'{"effect": {"a": 1}}', b'{"effect": 5}', b'{"state": "ON", "brightness": "9' + b"9" * 500 + b'"}'):
            with self.subTest(payload=payload[:30]):
                self.send(payload)
                self.assertEqual(self.look(), before)

    def test_a_command_that_is_too_long_is_ignored(self):
        before = self.look()
        pad = " " * (mqtt.LIGHT_COMMAND_MAX + 1)
        self.send(b'{"state": "OFF"' + pad.encode() + b"}")
        self.assertEqual(self.look(), before)
        self.send(b'{"state": "OFF"}')                      # (a proper one still works)
        self.assertFalse(self.m.states["desk"].on)

    def test_numbers_out_of_range_are_held_to_the_range(self):
        self.send({"state": "ON", "brightness": 10 ** 12})
        self.assertEqual(self.m.states["desk"].brightness, 100)
        self.send({"state": "ON", "brightness": -5})
        self.assertEqual(self.m.states["desk"].brightness, 1)
        self.send({"color": {"r": 99999, "g": -4, "b": 1e30}})
        self.assertEqual(self.m.states["desk"].color, "#ff00ff")

    def test_a_topic_that_is_not_ours_does_nothing(self):
        before = self.look()
        base = self.ha.base()
        for topic in (base + "/light/+/set", base + "/light/#/set", base + "/light//set", base + "/light/desk/x/set", base + "/light/../set",
                      base + "/light/other/set", "other/light/desk/set", base + "/control/../set", base + "/control/+/set",
                      base + "/control/preset/x/set", base + "/control/%s/set" % ("a" * 5000)):
            with self.subTest(topic=topic[:40]):
                self.ha._message(topic, b'{"state": "OFF"}')
                self.assertEqual(self.look(), before)

    def test_a_control_command_that_is_too_long_or_strange(self):
        before = self.look()
        for key, payload in (("all_off", b"PRESS" + b" " * 300), ("preset", b"x" * 300), ("preset", b"\xff\xfe"), ("show", b"{}"),
                             ("all_off", b"press now"), ("all_off", b""), ("nothing", b"PRESS")):
            with self.subTest(key=key, payload=payload[:10]):
                self.assertFalse(self.ha._control(key, payload))
                self.assertEqual(self.look(), before)
        self.assertTrue(self.ha._control("all_off", b" press "))
        self.assertFalse(self.m.states["desk"].on)


if __name__ == "__main__":
    unittest.main()
