"""Use this look on...: one light's look on other lights (all, a group or a few by name) as one
change that Undo takes back, logged as you in the window."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import paintkeys
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from tests.test_lock_keys import qmk

UI = Path(__file__).parent.parent / "glowstage" / "ui"


class FakeLight(Device):
    def __init__(self, dev_id, group="room", kind="generic", native=()):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group, self.kind = group, kind
        self.online = True
        self._native = [{"id": n, "name": f"Effect {n}"} for n in native]

    def apply(self, state):
        pass

    def native_effects(self):
        return self._native


class Base(unittest.TestCase):
    """A source lamp with its own look, and five lights that look different: desk and case in the PC,
    strip, lamp and bedside (left alone) in the room."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("src", "room"))
        for i, group in (("desk", "pc"), ("case", "pc"), ("strip", "room"), ("lamp", "room"), ("bedside", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 60})
        self.m.update(["src"], {"mode": "effect", "effect": "rainbow", "speed": 80, "color": "#ff0000", "color2": "#00ff00",
                                "my_colors": ["#ff0000", "#0000ff"], "pulse": 30, "brightness": 90})
        self.m.set_locked("bedside", True)
        self.api = Api(SimpleNamespace(manager=self.m, config=self.config))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def st(self, i):
        return self.m.states[i]

    def use(self, where, bright=False, src="src"):
        return self.api.use_look_on(src, where, bright)


class TheLook(Base):
    def test_the_look_is_copied_but_not_the_brightness(self):
        r = self.use({"kind": "lights", "ids": ["desk", "strip"]})
        self.assertTrue(r["ok"], r)
        for i in ("desk", "strip"):
            s = self.st(i)
            self.assertEqual((s.mode, s.effect, s.speed, s.color, s.color2, s.pulse), ("effect", "rainbow", 80, "#ff0000", "#00ff00", 30))
            self.assertEqual(s.my_colors, ["#ff0000", "#0000ff"])
            self.assertEqual(s.brightness, 60)
        self.assertEqual(self.st("case").mode, "color")               # (not named: not touched)
        self.assertEqual(r["result"]["count"], 2)
        self.assertEqual(self.st("src").brightness, 90)

    def test_brightness_only_when_asked(self):
        self.use({"kind": "lights", "ids": ["desk"]}, True)
        self.assertEqual(self.st("desk").brightness, 90)

    def test_a_plain_color_with_its_pulse(self):
        self.m.update(["src"], {"mode": "color", "color": "#abcdef", "pulse": 40})
        self.use({"kind": "all"})
        s = self.st("desk")
        self.assertEqual((s.mode, s.color, s.pulse), ("color", "#abcdef", 40))

    def test_the_source_itself_is_not_a_target(self):
        r = self.use({"kind": "lights", "ids": ["src", "desk"]})
        self.assertEqual(r["result"]["count"], 1)
        r = self.use({"kind": "lights", "ids": ["src"]})
        self.assertFalse(r["ok"])
        self.assertIn("no other lights", r["error"])

    def test_power_is_left_as_it_is(self):
        self.m.update(["desk"], {"on": False})
        self.use({"kind": "lights", "ids": ["desk"]})
        self.assertFalse(self.st("desk").on)
        self.assertEqual(self.st("desk").effect, "rainbow")

    def test_no_preset_shows_after_it(self):
        self.config["settings"]["active_preset"] = "Cozy"
        self.use({"kind": "all"})
        self.assertEqual(self.config["settings"]["active_preset"], "")


class Where(Base):
    def test_all_lights_skips_the_locked_one(self):
        r = self.use({"kind": "all"})["result"]
        self.assertEqual(r["count"], 4)
        self.assertEqual(self.st("bedside").mode, "color")
        self.assertEqual(r["left"], [{"name": "Name bedside", "why": "left alone"}])
        self.assertTrue(r["words"].endswith("on all lights"))

    def test_the_pc_and_room_groups(self):
        r = self.use({"kind": "pc"})["result"]
        self.assertEqual((r["count"], r["words"]), (2, "Look Rainbow wave from Name src on PC lights"))
        self.assertEqual(self.st("lamp").mode, "color")
        self.use({"kind": "room"})
        self.assertEqual((self.st("lamp").mode, self.st("bedside").mode), ("effect", "color"))

    def test_your_own_group(self):
        self.m.create_group("Bed", ["lamp", "bedside", "desk"])
        r = self.use({"kind": "group", "name": " bed "[1:-1].upper()})["result"]       # (any case)
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["words"], "Look Rainbow wave from Name src on Bed")
        self.assertEqual(self.st("bedside").mode, "color")
        self.assertFalse(self.use({"kind": "group", "name": "Nope"})["ok"])

    def test_a_locked_light_you_name_yourself_changes(self):
        r = self.use({"kind": "lights", "ids": ["bedside", "desk"]})["result"]
        self.assertEqual(r["count"], 2)
        self.assertEqual(self.st("bedside").effect, "rainbow")
        self.assertEqual(r["left"], [])

    def test_only_locked_ones_in_a_group_is_an_error_and_changes_nothing(self):
        self.m.create_group("Reading", ["bedside"])
        before = self.m.undo_history()
        r = self.use({"kind": "group", "name": "Reading"})
        self.assertFalse(r["ok"])
        self.assertIn("left alone", r["error"])
        self.assertEqual(self.m.undo_history(), before)

    def test_offline_lights_are_left_out_with_a_word(self):
        self.m.devices["desk"].online = False
        r = self.use({"kind": "pc"})["result"]
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["left"], [{"name": "Name desk", "why": "offline"}])
        self.assertEqual(self.st("desk").mode, "color")
        r = self.use({"kind": "lights", "ids": ["desk"]})        # (naming it doesn't bring it back)
        self.assertFalse(r["ok"])
        self.assertIn("offline", r["error"])


class WhatALightCanShow(Base):
    def test_my_keyboard_on_a_bulb_becomes_its_base_color(self):
        # (update() itself keeps My keyboard off a light without keys, so the source gets it the way an old preset could)
        self.m._apply({"src": {"mode": "effect", "effect": paintkeys.EFFECT, "paint_base": "#202020", "paint": {"1": "#ff0000"}}}, preset="")
        r = self.use({"kind": "lights", "ids": ["desk"]})["result"]
        s = self.st("desk")
        self.assertEqual((s.mode, s.color, s.pulse), ("color", "#202020", 0))
        self.assertEqual([n["name"] for n in r["near"]], ["Name desk"])
        self.assertIn("keys", r["near"][0]["why"])
        self.assertEqual(r["count"], 1)

    def test_my_keyboard_goes_to_the_same_keyboard_with_its_paint(self):
        a, b = qmk("qmk:a"), qmk("qmk:b")
        self.m._register(a)
        self.m._register(b)
        self.m.update(["qmk:a"], {"mode": "effect", "effect": paintkeys.EFFECT, "paint": {"3": "#00ff00"}, "paint_base": "#101010"})
        r = self.api.use_look_on("qmk:a", {"kind": "lights", "ids": ["qmk:b", "desk"]}, False)["result"]
        s = self.st("qmk:b")
        self.assertEqual((s.mode, s.effect, s.paint, s.paint_base), ("effect", paintkeys.EFFECT, {"3": "#00ff00"}, "#101010"))
        self.assertEqual(self.st("desk").mode, "color")
        self.assertEqual([n["name"] for n in r["near"]], ["Name desk"])

    def test_a_built_in_effect_stays_on_its_own_kind(self):
        a = FakeLight("w1", "room", "wled", native=("5", "9"))
        b = FakeLight("w2", "room", "wled", native=("5", "9"))
        c = FakeLight("w3", "room", "wled", native=("1",))          # (doesn't have it)
        for d in (a, b, c):
            self.m._register(d)
        self.m.update(["w1"], {"mode": "native", "native": "9", "palette": 3, "speed": 70, "color": "#112233"})
        r = self.api.use_look_on("w1", {"kind": "lights", "ids": ["w2", "w3", "desk"]}, False)["result"]
        self.assertEqual((self.st("w2").mode, self.st("w2").native, self.st("w2").palette), ("native", "9", 3))
        for i in ("w3", "desk"):
            self.assertEqual((self.st(i).mode, self.st(i).color), ("color", "#112233"))
        self.assertEqual({n["name"] for n in r["near"]}, {"Name w3", "Name desk"})
        self.assertEqual(r["words"], "Look Effect 9 from Name w1 on 3 lights")

    def test_typing_looks_work_on_any_light(self):
        self.m.update(["src"], {"mode": "effect", "effect": "key_heat"})
        r = self.use({"kind": "lights", "ids": ["desk"]})["result"]
        self.assertEqual((self.st("desk").effect, r["near"]), ("key_heat", []))


class OneStep(Base):
    def test_one_undo_puts_everything_back(self):
        before = {i: self.st(i).to_dict() for i in ("desk", "case", "strip", "lamp")}
        self.use({"kind": "all"}, True)
        self.assertTrue(self.m.can_undo())
        steps = self.m.undo_history()["steps"]
        self.assertEqual(steps[0]["what"], "Look Rainbow wave from Name src on all lights")
        self.assertTrue(self.m.undo())
        for i, was in before.items():
            self.assertEqual(self.st(i).to_dict(), was, i)
        self.assertTrue(self.m.can_redo())

    def test_the_log_says_you_did_it(self):
        self.use({"kind": "lights", "ids": ["desk", "case", "strip"]})
        last = self.m.change_log()[0]
        self.assertEqual(last["what"], "Look Rainbow wave from Name src on 3 lights")
        self.assertEqual(last["by"], "You, in the window")
        self.use({"kind": "lights", "ids": ["lamp"]})
        self.assertEqual(self.m.change_log()[0]["what"], "Look Rainbow wave from Name src on Name lamp")

    def test_a_refused_one_leaves_undo_alone(self):
        self.use({"kind": "lights", "ids": ["desk"]})
        before, redo = self.m.undo_history(), self.m.can_redo()
        self.m.undo()
        redo_before = self.m.can_redo()
        self.assertFalse(self.use({"kind": "lights", "ids": ["src"]})["ok"])
        self.assertEqual(self.m.can_redo(), redo_before)
        self.assertTrue(before["steps"])


class OddInputs(Base):
    def test_odd_values_are_plain_errors(self):
        odd_where = [None, "all", [], {}, {"kind": "nope"}, {"kind": "group"}, {"kind": "group", "name": 5}, {"kind": "group", "name": "x" * 500},
                     {"kind": "lights"}, {"kind": "lights", "ids": []}, {"kind": "lights", "ids": "desk"}, {"kind": "lights", "ids": [5]},
                     {"kind": "lights", "ids": ["gone"]}, {"kind": "lights", "ids": ["desk"] * 600}]
        for where in odd_where:
            r = self.use(where)
            self.assertFalse(r["ok"], where)
            self.assertTrue(r["error"] and "Traceback" not in r["error"], r)
        for src in (None, 5, "", "gone", ["src"]):
            self.assertFalse(self.use({"kind": "all"}, src=src)["ok"], src)
        for bright in (None, "yes", "false", []):
            self.assertFalse(self.use({"kind": "all"}, bright)["ok"], bright)
        self.assertFalse(self.api.use_look_on("src", {"kind": "all"})["ok"])       # (too few arguments)
        self.assertEqual(self.st("desk").mode, "color")


class TheWindow(unittest.TestCase):
    """The panel's button, the dialog and the preview's fake backend."""

    def test_the_pieces_are_there(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        html = (UI / "index.html").read_text(encoding="utf-8")
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn('id="use-look"', html)
        self.assertIn("Copy to other lights", html)
        self.assertIn('"use_look_on"', app)
        self.assertIn("function openUseLook", app)
        self.assertIn("use_look_on", mock_js)
        self.assertIn("Copy this look to other lights", app)       # (Ctrl+K finds it, also by the old words)
        self.assertIn("use this look on other lights", app)


if __name__ == "__main__":
    unittest.main()
