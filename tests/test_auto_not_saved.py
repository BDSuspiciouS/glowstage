"""An automatic look (a game, a full-screen video, music, an app, an OBS scene) is not saved as the
lights' own state: quitting, a crash or Windows shutting down while it runs brings your own look back
at the next start, not the automatic one."""

import json
import tempfile
import unittest
from pathlib import Path

from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager


class FakeLight(Device):
    def __init__(self, dev_id):
        super().__init__(dev_id, dev_id)
        self.online = True
        self.pixel_count = 10

    def apply(self, state):
        pass


class AutomaticLooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        self.m._register(FakeLight("lamp"))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456"})
        self.m.config.save_now()

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def saved(self):
        self.m.config.save_now()
        return json.loads(self.path.read_text(encoding="utf-8"))["states"]["lamp"]

    def test_screen_sync_from_a_game_is_for_now_only(self):
        self.assertTrue(self.m.automations._do("screen"))
        self.assertEqual(self.m.states["lamp"].effect, "screen")
        self.assertEqual((self.saved()["mode"], self.saved()["color"]), ("color", "#123456"))

    def test_the_light_show_and_game_looks_too(self):
        for action, effect in (("show", "music_show"), ("game:cs2", "game_cs2"), ("game:racing", "game_racing")):
            with self.subTest(action=action):
                self.m.automations._do(action)
                self.assertEqual(self.m.states["lamp"].effect, effect)
                self.assertEqual(self.saved()["mode"], "color")

    def test_a_preset_from_an_app_or_a_scene_too(self):
        self.m.save_preset("Gaming")
        self.m.update(None, {"color": "#abcdef"})
        self.m.config.save_now()
        self.m.automations._do("preset:Gaming")
        self.assertEqual(self.m.states["lamp"].color, "#123456")
        self.assertEqual(self.saved()["color"], "#abcdef")

    def test_your_look_put_back_is_saved_again(self):
        before = self.m.looks()
        self.m.automations._do("screen")
        self.m.restore_looks(before, "")
        self.assertEqual(self.saved()["mode"], "color")

    def test_a_preset_you_choose_yourself_is_saved(self):
        self.m.save_preset("Mine")
        self.m.update(None, {"color": "#abcdef"})
        self.m.apply_preset("Mine")
        self.assertEqual(self.saved()["color"], "#123456")


if __name__ == "__main__":
    unittest.main()
