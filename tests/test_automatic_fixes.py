"""What changes the lights by itself, for hours, unattended, must survive odd settings and odd
answers, never be kept as your own look, and put your look back right (also for a light you locked
meanwhile)."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage.config import Config
from glowstage.cycle import PresetCycle
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.obs import ObsWatcher
from glowstage.wallpaper import LOOK_EVERY, WallpaperFollow


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True
        self.pixel_count = 10

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        for dev_id in ("lamp", "desk"):
            self.m._register(FakeLight(dev_id))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456"})
        self.m.config.save_now()

    def tearDown(self):
        self.m._stop.set()
        with self.m.config.lock:             # (a save that is still on its timer must not write into the folder as it goes)
            self.m.config.closed = True
        self.tmp.cleanup()

    def saved(self, dev_id="lamp"):
        self.m.config.save_now()
        return json.loads(self.path.read_text(encoding="utf-8"))["states"][dev_id]


class OddSettings(Base):
    """A settings file edited by hand, or from an older version, must not end the loop that looks
    at the PC every second."""

    def test_rules_survive_settings_of_the_wrong_shape(self):
        m = self.m
        m.config.data["app_looks"] = ["photoshop.exe", {"exe": "gimp.exe"}, {"exe": "ok.exe", "action": "screen"}, 5]
        m.config["settings"]["obs_scenes"] = ["Gameplay"]
        m.config["settings"]["auto_game"] = 5
        m.config["settings"]["auto_live"] = ["preset:Gaming"]
        m.games.settings["racing"] = "yes"
        m.games.settings["wt"] = 3
        rules = m.automations.rules()
        self.assertEqual(rules["app:ok.exe"], "screen")
        self.assertNotIn("app:gimp.exe", rules)
        self.assertEqual((rules["scene"], rules["game"], rules["live"], rules["racing"], rules["wt"]), ("", "", "", "", ""))

    def test_a_pause_that_is_not_a_number_is_no_pause(self):
        self.m.config["settings"]["auto_paused_until"] = "tomorrow"
        self.assertEqual(self.m.automations.paused_until(), 0.0)
        self.assertEqual(self.m.snapshot()["autoPaused"], 0.0)

    def test_the_loop_goes_on_after_a_failed_look(self):
        a = self.m.automations
        calls = []
        real = a.rules

        def rules():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("odd answer")
            return real()

        a.rules = rules
        original = a._stop.wait
        waits = []

        def wait(timeout):
            waits.append(timeout)
            return len(waits) > 3       # three looks, then stop

        a._stop.wait = wait
        a._run()
        self.assertGreaterEqual(len(calls), 3)      # (it kept looking after the first one raised)
        a._stop.wait = original

    def test_the_obs_watcher_goes_on_with_a_setting_that_is_not_a_dict(self):
        self.m.config.data["obs"] = "on"
        watcher = ObsWatcher(self.m.config)
        self.assertFalse(watcher.settings["on"])
        self.assertEqual(watcher.scene_look(), "")
        self.m.config.data["obs"] = {"on": True, "port": 4455, "password": 12345, "when": "both"}
        self.assertEqual(watcher.settings["password"], "")
        self.assertIsNone(watcher._password())

    def test_the_obs_watcher_survives_a_failing_callback(self):
        self.m.config.data["obs"] = {"on": True, "port": 4455, "password": "", "when": "both"}
        seen = []

        def boom():
            seen.append(1)
            if len(seen) <= 2:
                raise RuntimeError("the window callback broke")

        def refused(host, port):
            raise ConnectionRefusedError()

        watcher = ObsWatcher(self.m.config, on_change=boom, connect=refused, retry=0.01)
        watcher.start()
        try:
            deadline = time.monotonic() + 3
            # (the callback is only called when the status changes, which it does once: the failing call is in when
            # `seen` has one; waiting for a third call never came true and always ran out the whole three seconds)
            while time.monotonic() < deadline and not (len(seen) >= 1 and watcher._thread.is_alive()):
                time.sleep(0.02)
            time.sleep(0.2)
            self.assertTrue(watcher._thread.is_alive())
        finally:
            watcher.stop()

    def test_deleting_a_preset_with_a_damaged_last_choice(self):
        self.m.config["settings"]["cycle_last"] = "Cozy"
        self.m.cycle.forget("Cozy")
        self.m.cycle.rename("Cozy", "Warm")
        self.m.config["settings"]["cycle_last"] = {"names": "Cozy"}
        self.m.cycle.forget("Cozy")


class PutBack(Base):
    def test_a_light_locked_during_the_look_still_comes_back(self):
        a = self.m.automations
        rules = {"game": "screen", "music": ""}
        a.step(0.0, rules, "game", 0.0)
        a.step(10.0, rules, "game", 0.0)
        self.assertEqual(a.active, "game")
        self.assertEqual(self.m.states["lamp"].effect, "screen")
        self.m.config.data["locked"] = ["lamp"]         # (you leave it alone from now on)
        a.step(20.0, rules, None, 0.0)
        a.step(30.0, rules, None, 0.0)
        self.assertIsNone(a.active)
        self.assertEqual((self.m.states["lamp"].mode, self.m.states["lamp"].color), ("color", "#123456"))

    def test_a_locked_light_you_changed_yourself_stays_as_you_set_it(self):
        a = self.m.automations
        rules = {"game": "screen", "music": ""}
        a.step(0.0, rules, "game", 0.0)
        a.step(10.0, rules, "game", 0.0)
        self.m.config.data["locked"] = ["lamp"]
        self.m.update(["lamp"], {"mode": "color", "color": "#ff0000"}, by_hand=True)
        a.step(20.0, rules, None, 0.0)
        a.step(30.0, rules, None, 0.0)
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")

    def test_renaming_the_preset_that_was_on_before(self):
        self.m.save_preset("Cozy")
        self.m.apply_preset("Cozy")
        a = self.m.automations
        rules = {"game": "screen", "music": ""}
        a.step(0.0, rules, "game", 0.0)
        a.step(10.0, rules, "game", 0.0)
        self.m.rename_preset("Cozy", "Warm")
        a.step(20.0, rules, None, 0.0)
        a.step(30.0, rules, None, 0.0)
        self.assertEqual(self.m.config["settings"]["active_preset"], "Warm")


class NotSavedAsYours(Base):
    def test_coming_back_from_away_does_not_save_the_automatic_look(self):
        self.m.config["settings"]["away_lights"] = "all"
        a = self.m.automations
        rules = {"game": "screen", "music": ""}
        a.step(0.0, rules, "game", 0.0)
        a.step(10.0, rules, "game", 0.0)
        self.m.away.set("locked", True)
        self.m.away.set("locked", False)
        self.assertTrue(self.m.states["lamp"].on)
        self.assertEqual((self.saved()["mode"], self.saved()["color"]), ("color", "#123456"))

    def test_someones_home_keeps_the_look_from_before_not_a_games(self):
        a = self.m.automations
        rules = {"game": "screen", "music": ""}
        a.step(0.0, rules, "game", 0.0)
        a.step(10.0, rules, "game", 0.0)
        self.assertEqual(self.m.states["lamp"].effect, "screen")
        self.m.presence.configure(True, "room", [], "time", "17:30", "23:30", now=time.time())
        before = self.m.config["settings"]["presence_before"]["looks"]["lamp"]
        self.assertEqual((before["mode"], before["color"]), ("color", "#123456"))


class Clock(Base):
    def test_presets_in_turn_when_the_clock_is_set_back(self):
        self.m.save_preset("Cozy")
        self.m.save_preset("Reading")
        cycle = PresetCycle(self.m)
        cycle.start(["Cozy", "Reading"], 5, now=100000.0)
        self.assertEqual(cycle.next_at, 100300.0)
        cycle.tick(100000.0 - 7200)             # (the clock went back two hours)
        self.assertLessEqual(cycle.next_at, 100000.0 - 7200 + 300)

    def test_following_the_wallpaper_when_the_clock_is_set_back(self):
        follow = WallpaperFollow(self.m)
        with mock.patch("glowstage.wallpaper.stamp", return_value=("x",)):
            follow.start(now=100000.0)
            follow.tick(100000.0 - 7200)
        self.assertLessEqual(follow.next_look, 100000.0 - 7200 + LOOK_EVERY)


class AwayBack(Base):
    def test_a_failed_return_does_not_hold_for_good(self):
        self.m.config["settings"]["away_lights"] = "all"
        self.m.away.set("locked", True)
        with mock.patch.object(self.m, "away_back", side_effect=RuntimeError("worker gone")):
            with self.assertRaises(RuntimeError):
                self.m.away.set("locked", False)
        self.assertFalse(self.m.away.active)
        time.sleep(0.01)
        with mock.patch("glowstage.away.SETTLE", 0.0):
            self.assertFalse(self.m.away.holding)


if __name__ == "__main__":
    unittest.main()
