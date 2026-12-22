"""Back to a preset you saved over or deleted (manager.undo_preset): its look, its place, its key and where else it
was chosen. What you changed since stays, and your lights don't change."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import hotkeys
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager


class FakeLight(Device):
    def __init__(self, dev_id):
        super().__init__(dev_id, dev_id)
        self.online = True

    def apply(self, state):
        pass


class BackToAPreset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i in ("desk", "lamp"):
            self.m._register(FakeLight(i))
        self.m.update(None, {"on": True, "mode": "color", "color": "#112233"})
        self.m.save_preset("Mine")

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def preset(self, name="Mine"):
        return next((p for p in self.config["presets"] if p["name"] == name), None)

    def color(self, name="Mine"):
        return self.preset(name)["states"]["desk"]["color"]

    def test_saved_over_comes_back_with_its_look_and_the_lights_stay(self):
        before = self.m.preset_names()
        self.m.update(None, {"color": "#ff0000"})
        self.m.save_preset("Mine", ["desk"])
        self.assertEqual(self.color(), "#ff0000")
        self.assertEqual(self.m.undo_preset(), "Mine")
        self.assertEqual(self.color(), "#112233")
        self.assertEqual(set(self.preset()["states"]), {"desk", "lamp"})
        self.assertEqual(self.m.preset_names(), before)
        self.assertEqual(self.m.states["desk"].color, "#ff0000")
        self.assertEqual(self.config["settings"]["active_preset"], "")      # (the lights don't show it)

    def test_a_built_in_one_saved_over_is_built_in_again(self):
        was = dict(self.preset("Focus"))
        self.m.save_preset("Focus")
        self.assertIn("states", self.preset("Focus"))
        self.m.undo_preset()
        self.assertEqual(self.preset("Focus"), was)

    def test_deleted_comes_back_in_its_place_with_its_key_and_choices(self):
        s = self.config["settings"]
        s["hotkey_keys"] = {hotkeys.named("Focus"): "Ctrl+Alt+F", "show": "Ctrl+Alt+S"}
        s["recent_presets"] = ["Reading", "Focus", "Mine"]
        s["cycle_last"] = {"names": ["Focus", "Reading", "Mine"], "minutes": 5, "shuffle": True}
        s["focus_last"] = {"look": "Focus", "work": 25}
        self.config.data["nanoleaf_touch"] = {"nano": {"on": True, "actions": {"tap": "preset:Focus", "double": "toggle"}}}
        names = self.m.preset_names()
        self.m.delete_preset("Focus")
        self.assertNotIn("Focus", self.m.preset_names())
        self.assertNotIn("Focus", s["recent_presets"])
        self.assertEqual(self.config.data["nanoleaf_touch"]["nano"]["actions"]["tap"], "none")
        self.assertEqual(self.m.undo_preset(), "Focus")
        self.assertEqual(self.m.preset_names(), names)
        self.assertEqual(s["hotkey_keys"], {hotkeys.named("Focus"): "Ctrl+Alt+F", "show": "Ctrl+Alt+S"})
        self.assertEqual(s["recent_presets"], ["Reading", "Focus", "Mine"])
        self.assertEqual(s["cycle_last"]["names"], ["Focus", "Reading", "Mine"])
        self.assertEqual(s["focus_last"]["look"], "Focus")
        self.assertEqual(self.config.data["nanoleaf_touch"]["nano"]["actions"], {"tap": "preset:Focus", "double": "toggle"})

    def test_what_you_changed_since_stays(self):
        s = self.config["settings"]
        s["recent_presets"] = ["Focus", "Mine"]
        self.m.delete_preset("Focus")
        now = s["recent_presets"] = ["Reading", "Mine"]
        self.m.undo_preset()
        self.assertEqual(s["recent_presets"], now)
        self.assertIn("Focus", self.m.preset_names())

    def test_once_only_and_the_last_one_only(self):
        self.m.delete_preset("Focus")
        self.m.delete_preset("Reading")
        self.assertEqual(self.m.undo_preset(), "Reading")
        with self.assertRaises(ValueError):
            self.m.undo_preset()
        self.assertNotIn("Focus", self.m.preset_names())

    def test_nothing_to_bring_back(self):
        for what, act in (("a new preset", lambda: self.m.save_preset("Another")),
                          ("a name that isn't there", lambda: self.m.delete_preset("No such preset"))):
            with self.subTest(what):
                act()
                with self.assertRaisesRegex(ValueError, "no preset to bring back"):
                    self.m.undo_preset()

    def test_a_new_one_with_the_name_of_the_deleted_one_is_never_replaced(self):
        self.m.delete_preset("Mine")
        self.m.update(None, {"color": "#00ff00"})
        self.m.save_preset("Mine")
        with self.assertRaisesRegex(ValueError, "already a preset called Mine"):
            self.m.undo_preset()
        self.assertEqual(self.color(), "#00ff00")

    def test_a_rename_ends_it(self):
        self.m.save_preset("Mine")
        self.m.rename_preset("Mine", "Ours")
        with self.assertRaises(ValueError):
            self.m.undo_preset()
        self.assertIsNone(self.preset())

    def test_it_is_saved(self):
        self.m.delete_preset("Mine")
        self.m.undo_preset()
        self.config.save_now()
        self.assertIn("Mine", [p["name"] for p in Config(self.config.path)["presets"]])


class FromTheWindow(unittest.TestCase):
    def test_the_window_asks_and_hears_the_name_or_why_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            try:
                api = Api(SimpleNamespace(config=m.config, manager=m))
                self.assertFalse(api.undo_preset()["ok"])
                self.assertTrue(api.delete_preset("Focus")["ok"])
                self.assertEqual(api.undo_preset(), {"ok": True, "result": "Focus"})
            finally:
                m._stop.set()


if __name__ == "__main__":
    unittest.main()
