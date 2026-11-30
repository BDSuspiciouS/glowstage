"""Presets, groups and Undo: a rename that is followed everywhere, and a code that gives no name."""

import tempfile
import unittest
from pathlib import Path

from glowstage import presetcode
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.state import LightState


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room"), ("strip", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456"})

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    @property
    def active(self):
        return self.config["settings"].get("active_preset", "")


class RenameKeepsHistory(Base):
    def test_undo_after_a_rename_shows_the_new_name(self):
        self.m.apply_preset("Focus")
        self.m.remember("Colors")
        self.m.update(None, {"color": "#abcdef"})
        self.assertEqual(self.active, "")
        self.m.rename_preset("Focus", "Deep work")
        self.assertTrue(self.m.undo())
        self.assertEqual(self.active, "Deep work")

    def test_redo_after_a_rename_shows_the_new_name(self):
        self.m.apply_preset("Focus")
        self.m.remember("Preset Reading")
        self.m.apply_preset("Reading")
        self.assertTrue(self.m.undo())
        self.assertEqual(self.active, "Focus")
        self.m.rename_preset("Reading", "Calm")
        self.assertTrue(self.m.redo())
        self.assertEqual(self.active, "Calm")

    def test_the_lights_that_come_back_after_someones_home_show_the_new_name(self):
        self.m.apply_preset("Focus")
        self.config["settings"]["presence_before"] = {"looks": {}, "preset": "Focus"}
        self.m.rename_preset("Focus", "Deep work")
        self.assertEqual(self.config["settings"]["presence_before"]["preset"], "Deep work")

    def test_a_timer_that_puts_the_preset_back_has_the_new_name(self):
        self.m.wallpaper._preset = self.m.breathe._preset = self.m.newyear._preset = self.m.wake._preset = "Focus"
        self.m.focus._before = ({}, "Focus")
        self.m.focus._captured = ({}, "Focus")
        self.m.rename_preset("Focus", "Deep work")
        self.assertEqual({self.m.wallpaper._preset, self.m.breathe._preset, self.m.newyear._preset,
                          self.m.wake._preset}, {"Deep work"})
        self.assertEqual((self.m.focus._before[1], self.m.focus._captured[1]), ("Deep work", "Deep work"))

    def test_a_preset_that_was_not_renamed_is_left_as_it_is(self):
        self.m.wallpaper._preset = "Reading"
        self.m.apply_preset("Reading")
        self.m.remember("x")
        self.m.rename_preset("Focus", "Deep work")
        self.assertEqual(self.m.wallpaper._preset, "Reading")
        self.assertEqual(self.m._steps[-1].preset, "Reading")


class CodeNames(Base):
    def code(self):
        return presetcode.encode("Shared", {"pc": [LightState().to_dict()], "room": [LightState().to_dict()]})

    def test_a_name_of_invisible_characters_is_no_name(self):
        before = self.m.preset_names()
        for name in ("​", "​​ ", "\x00\x01"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.m.add_preset_from_code(self.code(), name)
        self.assertEqual(self.m.preset_names(), before)

    def test_a_good_name_still_works(self):
        self.assertEqual(self.m.add_preset_from_code(self.code(), " Mine​ "), "Mine")
        self.assertEqual(self.m.add_preset_from_code(self.code()), "Shared")


class GroupRename(Base):
    def setUp(self):
        super().setUp()
        self.m.create_group("Desk", ["desk", "lamp"])
        self.m.create_group("Bed", ["strip"])

    def test_the_settings_that_name_the_group_follow_its_rename(self):
        s = self.config["settings"]
        s["attention_lights"] = "group:Desk"
        s["sound_alerts"] = {"on": True, "lights": "group:Desk", "kinds": {}}
        s["presence"] = {"on": True, "lights": "groups", "groups": ["Bed", "Desk"], "when": "time", "at": "17:30", "off": "23:30"}
        s["breathe_last"] = {"pattern": "box", "minutes": 3, "color": "blue", "group": "Desk"}
        self.m.rename_group("desk", "Office")
        self.assertEqual(s["attention_lights"], "group:Office")
        self.assertEqual(s["sound_alerts"]["lights"], "group:Office")
        self.assertEqual(s["presence"]["groups"], ["Bed", "Office"])
        self.assertEqual(s["breathe_last"]["group"], "Office")
        self.assertEqual(self.m.attention.pick(), "group:Office")
        self.assertEqual(self.m.soundalerts.pick(), "group:Office")

    def test_other_groups_are_left_as_they_are(self):
        s = self.config["settings"]
        s["attention_lights"] = "group:Bed"
        s["presence"] = {"on": True, "lights": "groups", "groups": ["Bed"], "when": "time", "at": "17:30", "off": "23:30"}
        self.m.rename_group("Desk", "Office")
        self.assertEqual(s["attention_lights"], "group:Bed")
        self.assertEqual(s["presence"]["groups"], ["Bed"])

    def test_a_light_choice_and_all_lights_are_left_alone(self):
        s = self.config["settings"]
        s["attention_lights"] = "light:desk"
        s["sound_alerts"] = {"on": False, "lights": "", "kinds": {}}
        self.m.rename_group("Desk", "Office")
        self.assertEqual(s["attention_lights"], "light:desk")
        self.assertEqual(s["sound_alerts"]["lights"], "")


if __name__ == "__main__":
    unittest.main()
