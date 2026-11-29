"""A preset as a text code (presetcode.py): made, read, checked and put on other lights."""

import base64
import json
import tempfile
import unittest
import zlib
from pathlib import Path

from glowstage import presetcode
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.state import LightState

BAD = "That isn't a Glowstage preset code"
LOOK = ("on", "mode", "color", "color2", "effect", "speed", "brightness")


class Light(Device):
    def __init__(self, dev_id, name, group="room", pixels=1):
        super().__init__(dev_id, name)
        self.group = group
        self.pixel_count = pixels
        self.online = True
        self.host = "192.168.1.77"          # (the kind of thing that must never end up in a code)

    def apply(self, state):
        pass


def forge(data) -> str:
    """A code around any json, packed like the real ones."""
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return presetcode.PREFIX + base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")


def good(**groups):
    return forge({"v": 1, "name": "Forged", "groups": groups or {"room": [{"c": "#ff0000"}]}})


class Base(unittest.TestCase):
    def make(self, lights, layout=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        m = DeviceManager(Config(Path(tmp.name) / "config.json"))
        self.addCleanup(m._stop.set)
        for light in lights:
            m._register(light)
        if layout:
            m.config.data["show_layout"] = layout
        return m

    def preset(self, m, name):
        return next(p for p in m.config["presets"] if p["name"] == name)

    def paint(self, m, colors):
        for dev_id, color in colors.items():
            m.update([dev_id], {"on": True, "mode": "color", "color": color})


def room(n, group="room"):
    return [Light(f"bulb:{i}", f"Bulb {i}", group) for i in range(n)]


def left_to_right(n, prefix="bulb"):
    """A layout that puts light i in the i-th slot of the stage, whatever the names say."""
    return {f"{prefix}:{i}": [i / n, (i + 1) / n] for i in range(n)}


class Making(Base):
    def test_a_code_is_short_and_has_the_prefix(self):
        lights = [Light("pc:fan", "Fan", "pc", 8), Light("pc:ram", "Ram", "pc", 4)] + room(3)
        m = self.make(lights, left_to_right(3))
        self.paint(m, {"pc:fan": "#2b6bff", "pc:ram": "#2b6bff", "bulb:0": "#ff5a00", "bulb:1": "#ff5a00", "bulb:2": "#00e5ff"})
        m.save_preset("Sunset pair")
        code = m.preset_code("Sunset pair")
        self.assertTrue(code.startswith("GLOWSTAGE1:"))
        self.assertLess(len(code), 300)
        self.assertRegex(code, r"\AGLOWSTAGE1:[A-Za-z0-9_-]+\Z")      # (nothing to break in chat)
        print("\nsample code, %d characters:\n%s" % (len(code), code))

    def test_equal_neighbours_become_one_run_with_a_weight(self):
        m = self.make(room(5), left_to_right(5))
        self.paint(m, {f"bulb:{i}": "#336699" for i in range(5)})
        m.save_preset("Calm")
        read = presetcode.decode(m.preset_code("Calm"))
        self.assertEqual(len(read["groups"]["room"]), 1)
        self.assertEqual(read["groups"]["room"][0]["w"], 5)

    def test_runs_follow_the_stage_not_the_names(self):
        lights = [Light("a", "Zed", pixels=1), Light("b", "Amy", pixels=1), Light("c", "Mid", pixels=1)]
        m = self.make(lights, {"a": [0.0, 0.2], "b": [0.8, 1.0], "c": [0.4, 0.6]})   # Zed is left, Amy right
        self.paint(m, {"a": "#ff0000", "c": "#00ff00", "b": "#0000ff"})
        m.save_preset("Row")
        runs = presetcode.decode(m.preset_code("Row"))["groups"]["room"]
        self.assertEqual([r["color"] for r in runs], ["#ff0000", "#00ff00", "#0000ff"])

    def test_only_the_look_travels(self):
        m = self.make(room(2), left_to_right(2))
        m.update(["bulb:0"], {"on": True, "mode": "effect", "effect": "aurora", "color": "#112233", "color2": "#445566",
                              "speed": 80, "brightness": 40})
        m.update(["bulb:1"], {"on": True, "mode": "native", "native": "Fire", "palette": 7, "color": "#abcdef"})
        m.save_preset("Looks")
        data = json.loads(zlib.decompress(base64.urlsafe_b64decode(
            (c := m.preset_code("Looks"))[len(presetcode.PREFIX):] + "==")))
        first, second = data["groups"]["room"]
        self.assertEqual(first, {"fx": "aurora", "c": "#112233", "c2": "#445566", "s": 80, "b": 40})
        self.assertEqual(second, {"c": "#abcdef"})          # (the device's own effect and palette stay behind)
        self.assertNotIn("Fire", json.dumps(data))
        self.assertTrue(c)

    def test_a_built_in_preset_has_a_code_too(self):
        m = self.make(room(2) + [Light("pc:fan", "Fan", "pc", 8)], left_to_right(2))
        name = m.preset_names()[0]
        read = presetcode.decode(m.preset_code(name))
        self.assertTrue(read["groups"])
        with self.assertRaises(ValueError):
            m.preset_code("There is no such preset")

    def test_nothing_personal_in_a_code(self):
        lights = [Light("wled:192.168.1.50", "Batikan's desk strip", pixels=60),
                  Light("hue:abc123:4", "Secret lamp", pixels=1), Light("pc:ram", "Ram", "pc", 4)]
        m = self.make(lights)
        m.config.data["names"] = {"hue:abc123:4": "Secret lamp"}
        m.update(None, {"on": True, "color": "#223344"})
        m.save_preset("My private setup name stays out? No, only the preset name goes")
        code = m.preset_code("My private setup name stays out? No, only the preset name goes")
        everything = code + json.dumps(presetcode.decode(code)) + zlib.decompress(
            base64.urlsafe_b64decode(code[len(presetcode.PREFIX):] + "==")).decode()
        for secret in ("Batikan", "desk strip", "Secret lamp", "192.168", "wled", "hue:", "abc123", "pc:ram", "Ram", "lamp"):
            self.assertNotIn(secret, everything)


class Reading(Base):
    def test_a_code_in_a_chat_message_is_found(self):
        code = good()
        for text in (f"  {code}\n", f'my preset: "{code}" enjoy', f"```\n{code}\n```"):
            self.assertEqual(presetcode.decode(text)["name"], "Forged")

    def test_garbage_is_not_a_code(self):
        valid = good()
        for text in ("", "hello", "GLOWSTAGE1:", "GLOWSTAGE1:!!!!", "GLOWSTAGE1:AAAA", valid[:-6], valid[:20],
                     valid[:15] + "x" * 8 + valid[23:], None, 12, ["GLOWSTAGE1:"], "GLOWSTAGE2:" + valid[11:],
                     forge(b"not json"), forge(b"\xff\xfe"), forge([1, 2]), forge("text"), forge(None)):
            with self.assertRaises(presetcode.PresetCodeError, msg=repr(text)[:40]) as caught:
                presetcode.decode(text)
            self.assertEqual(str(caught.exception), BAD)

    def test_forged_shapes_are_refused(self):
        ok = {"c": "#ff0000"}
        bad = [
            {"v": 1, "name": "x"},                                                  # no groups
            {"v": 1, "name": "x", "groups": []},
            {"v": 1, "name": "x", "groups": {}},
            {"v": 1, "name": "x", "groups": {"attic": [ok]}},                       # (a group that isn't one: nothing left)
            {"v": 1, "name": "x", "groups": {"room": []}},
            {"v": 1, "name": "x", "groups": {"room": ok}},
            {"v": 1, "name": "x", "groups": {"room": ["red"]}},
            {"v": 1, "name": "x", "groups": {"room": [{"c": "red"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"c": "#ff00"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"c": "#ff0000\n<script>"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"c": 16711680}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"c2": "#gggggg"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"s": 0}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"s": 101}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"s": "50"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"s": 50.5}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"b": -1}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"b": 101}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"w": 0}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"w": True}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"w": 10 ** 9}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"off": 2}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"fx": 5}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"fx": "../../etc"}]}},
            {"v": 1, "name": "x", "groups": {"room": [{"fx": "Rainbow"}]}},
            {"v": 1, "name": "x", "groups": {"room": [ok] * (presetcode.MAX_RUNS + 1)}},
            {"v": 1, "name": 5, "groups": {"room": [ok]}},
            {"v": "1", "name": "x", "groups": {"room": [ok]}},
            {"v": True, "name": "x", "groups": {"room": [ok]}},
            {"v": 0, "name": "x", "groups": {"room": [ok]}},
            {"name": "x", "groups": {"room": [ok]}},
        ]
        for data in bad:
            with self.assertRaises(presetcode.PresetCodeError, msg=str(data)[:80]) as caught:
                presetcode.decode(forge(data))
            self.assertEqual(str(caught.exception), BAD)

    def test_a_newer_code_says_so(self):
        with self.assertRaises(presetcode.PresetCodeError) as caught:
            presetcode.decode(forge({"v": 2, "name": "Later", "groups": {"room": [{"c": "#ff0000"}]}}))
        self.assertIn("newer Glowstage", str(caught.exception))

    def test_size_limits(self):
        filler = {"v": 1, "name": "x", "groups": {"room": [{"c": "#ff0000"}]}, "note": "a" * 9000}
        with self.assertRaises(presetcode.PresetCodeError):
            presetcode.decode(forge(filler))                         # (more than 4 KB once unpacked)
        bomb = presetcode.PREFIX + base64.urlsafe_b64encode(zlib.compress(b" " * 3_000_000, 9)).decode()
        self.assertLess(len(bomb), presetcode.MAX_CODE)              # (small to paste, huge to unpack)
        with self.assertRaises(presetcode.PresetCodeError):
            presetcode.decode(bomb)
        with self.assertRaises(presetcode.PresetCodeError):
            presetcode.decode(presetcode.PREFIX + "A" * (presetcode.MAX_CODE + 1))

    def test_what_a_newer_glowstage_adds_is_ignored(self):
        code = forge({"v": 1, "name": "Plus", "extra": [1], "groups": {"room": [{"c": "#00ff00", "pal": 3, "glow": "yes"}], "attic": [{"c": "#ff0000"}]}})
        read = presetcode.decode(code)
        self.assertEqual(list(read["groups"]), ["room"])
        self.assertEqual(read["groups"]["room"][0]["color"], "#00ff00")

    def test_the_name_is_cleaned(self):
        read = presetcode.decode(forge({"v": 1, "name": "  Fire\n\x07place " + "x" * 80, "groups": {"room": [{"c": "#ff0000"}]}}))
        self.assertEqual(len(read["name"]), presetcode.NAME_LENGTH)
        self.assertNotIn("\n", read["name"])
        self.assertEqual(presetcode.decode(forge({"v": 1, "name": "  ", "groups": {"room": [{"c": "#ff0000"}]}}))["name"], "Shared preset")


class Placing(Base):
    def share(self, colors, group="room"):
        """The code of a preset of lights in `colors` (left to right) in one group."""
        lights = [Light(f"s:{i}", f"S{i}", group) for i in range(len(colors))]
        m = self.make(lights, left_to_right(len(colors), "s"))
        self.paint(m, {f"s:{i}": c for i, c in enumerate(colors)})
        m.save_preset("Shared")
        return m.preset_code("Shared")

    def test_round_trip_on_the_same_lights(self):
        lights = [Light("pc:fan", "Fan", "pc", 8), Light("pc:ram", "Ram", "pc", 4)] + room(4)
        m = self.make(lights, {**left_to_right(4), "pc:fan": [0.7, 0.85], "pc:ram": [0.85, 1.0]})
        self.paint(m, {"pc:fan": "#2b6bff", "pc:ram": "#ffffff", "bulb:0": "#ff0000", "bulb:1": "#ff0000", "bulb:2": "#00ff00", "bulb:3": "#0000ff"})
        m.update(["bulb:3"], {"mode": "effect", "effect": "aurora", "color": "#0000ff", "color2": "#00ffcc", "speed": 70, "brightness": 55})
        m.update(["pc:ram"], {"on": False})
        m.save_preset("Mine")
        code = m.preset_code("Mine")
        name = m.add_preset_from_code(code, "Mine again")
        self.assertEqual(name, "Mine again")
        old, new = self.preset(m, "Mine")["states"], self.preset(m, "Mine again")["states"]
        self.assertEqual(set(old), set(new))
        for dev_id in old:
            a, b = LightState.from_dict(old[dev_id]), LightState.from_dict(new[dev_id])
            for key in ("on", "mode", "color", "brightness") + (("color2", "effect", "speed") if a.mode == "effect" else ()):
                self.assertEqual(getattr(a, key), getattr(b, key), f"{dev_id} {key}")

    def test_more_lights_take_the_runs_in_proportion(self):
        code = self.share(["#ff0000", "#ff0000", "#0000ff"])
        m = self.make(room(6), left_to_right(6))
        m.add_preset_from_code(code)
        states = self.preset(m, "Shared")["states"]
        self.assertEqual([states[f"bulb:{i}"]["color"] for i in range(6)], ["#ff0000"] * 4 + ["#0000ff"] * 2)

    def test_fewer_lights(self):
        code = self.share(["#ff0000", "#ff8800", "#00ff00", "#0000ff"])
        m = self.make(room(2), left_to_right(2))
        m.add_preset_from_code(code)
        states = self.preset(m, "Shared")["states"]
        self.assertIn(states["bulb:0"]["color"], ("#ff0000", "#ff8800"))      # (the left half of the room)
        self.assertIn(states["bulb:1"]["color"], ("#00ff00", "#0000ff"))      # (the right half)

    def test_a_left_to_right_room_stays_that_way_on_other_lights(self):
        code = self.share(["#ff0000", "#0000ff"])
        # three lights that stand right, left, middle (names say otherwise)
        lights = [Light("x", "A", pixels=1), Light("y", "B", pixels=1), Light("z", "C", pixels=1)]
        m = self.make(lights, {"x": [0.8, 1.0], "y": [0.0, 0.2], "z": [0.4, 0.6]})
        m.add_preset_from_code(code)
        states = self.preset(m, "Shared")["states"]
        self.assertEqual(states["y"]["color"], "#ff0000")       # left
        self.assertEqual(states["x"]["color"], "#0000ff")       # right
        self.assertEqual(states["z"]["color"], "#0000ff")       # middle of three: the second half, counted from the middle of its place

    def test_a_group_the_code_lacks_is_left_out(self):
        code = self.share(["#ff0000", "#0000ff"])               # (a room look)
        m = self.make(room(3) + [Light("pc:fan", "Fan", "pc", 8)])
        info = m.preview_preset_code(code)
        self.assertEqual((info["lights"], info["of"]), (3, 4))
        m.add_preset_from_code(code)
        preset = self.preset(m, "Shared")
        self.assertEqual(sorted(preset["states"]), ["bulb:0", "bulb:1", "bulb:2"])
        preview = next(p for p in m.preset_previews() if p["name"] == "Shared")
        self.assertEqual(preview["lights"], 3)                  # (a preset for some lights)
        m.update(["pc:fan"], {"color": "#123456"})
        m.apply_preset("Shared")
        self.assertEqual(m.states["pc:fan"].color, "#123456")

    def test_a_code_with_nothing_for_these_lights(self):
        code = self.share(["#ff0000"], group="pc")
        m = self.make(room(2))
        self.assertEqual(m.preview_preset_code(code)["lights"], 0)
        with self.assertRaises(ValueError):
            m.add_preset_from_code(code)
        self.assertNotIn("Shared", m.preset_names())

    def test_unknown_effects_fall_back_to_the_color(self):
        code = forge({"v": 1, "name": "Future", "groups": {"room": [
            {"fx": "from_the_future", "c": "#aa5500", "c2": "#00aa55", "s": 90},
            {"fx": "aurora", "c": "#001122", "c2": "#223344"}]}})
        m = self.make(room(2), left_to_right(2))
        info = m.preview_preset_code(code)
        self.assertEqual(info["fallback"], 1)
        m.add_preset_from_code(code)
        a, b = (self.preset(m, "Future")["states"][f"bulb:{i}"] for i in range(2))
        self.assertEqual((a["mode"], a["color"]), ("color", "#aa5500"))
        self.assertEqual((b["mode"], b["effect"], b["color2"]), ("effect", "aurora", "#223344"))

    def test_names_are_made_unique(self):
        code = self.share(["#ff0000"])
        m = self.make(room(1))
        self.assertEqual(m.preview_preset_code(code)["name"], "Shared")
        self.assertEqual(m.add_preset_from_code(code), "Shared")
        self.assertEqual(m.preview_preset_code(code)["name"], "Shared 2")
        self.assertEqual(m.add_preset_from_code(code), "Shared 2")
        self.assertEqual(m.add_preset_from_code(code), "Shared 3")
        with self.assertRaises(ValueError):
            m.add_preset_from_code(code, "Shared")              # (a name typed by hand that is taken: say so)
        self.assertEqual(m.add_preset_from_code(code, "  Mine  "), "Mine")
        self.assertEqual(m.preset_names()[-1], "Mine")

    def test_a_long_name_stays_within_the_limit_when_made_unique(self):
        m = self.make(room(1))
        long = "N" * presetcode.NAME_LENGTH
        code = forge({"v": 1, "name": long, "groups": {"room": [{"c": "#ff0000"}]}})
        self.assertEqual(m.add_preset_from_code(code), long)
        second = m.add_preset_from_code(code)
        self.assertLessEqual(len(second), presetcode.NAME_LENGTH)
        self.assertTrue(second.endswith(" 2"))

    def test_a_bad_code_changes_nothing(self):
        m = self.make(room(2))
        before = list(m.config["presets"])
        for text in ("nonsense", good()[:-8]):
            with self.assertRaises(ValueError) as caught:
                m.add_preset_from_code(text)
            self.assertEqual(str(caught.exception), BAD)
            with self.assertRaises(ValueError):
                m.preview_preset_code(text)
        self.assertEqual(m.config["presets"], before)

    def test_off_lights_stay_off(self):
        code = forge({"v": 1, "name": "Dark", "groups": {"room": [{"c": "#ff0000", "off": 1}, {"c": "#00ff00", "b": 30}]}})
        m = self.make(room(2), left_to_right(2))
        m.add_preset_from_code(code)
        states = self.preset(m, "Dark")["states"]
        self.assertFalse(states["bulb:0"]["on"])
        self.assertTrue(states["bulb:1"]["on"])
        self.assertEqual(states["bulb:1"]["brightness"], 30)


class Api(unittest.TestCase):
    def test_the_window_can_ask(self):
        from glowstage.api import Api as Window
        names = dir(Window)
        for name in ("preset_code", "preview_code", "add_preset_from_code"):
            self.assertIn(name, names)



class MyColorsTravel(unittest.TestCase):
    """A look in your own colors ("My colors") keeps them in a code."""

    def test_round_trip(self):
        from glowstage import presetcode
        state = {"on": True, "mode": "effect", "effect": "wave", "color": "#ff0000", "color2": "#0000ff",
                 "my_colors": ["#ff8800", "#00ffaa", "#8a3cff"]}
        code = presetcode.encode("Mine", {"pc": [state], "room": []})
        run = presetcode.decode(code)["groups"]["pc"][0]
        self.assertEqual(run["my_colors"], ["#ff8800", "#00ffaa", "#8a3cff"])
        self.assertEqual(presetcode.state_of(run)["my_colors"], ["#ff8800", "#00ffaa", "#8a3cff"])

    def test_bad_lists_are_none(self):
        from glowstage.presetcode import _my_colors
        self.assertEqual(_my_colors(["#ff0000"]), [])
        self.assertEqual(_my_colors(["#ff0000"] * 6), [])
        self.assertEqual(_my_colors("nope"), [])


if __name__ == "__main__":
    unittest.main()
