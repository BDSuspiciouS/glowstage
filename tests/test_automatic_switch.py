"""What's switched on, the switches: off really is off, on gives back exactly what was there, what can't be
switched is refused with a reason, lists lose nothing and a damaged settings file never makes a call raise.
No microphone, network or thread is started: the parts that would are stood in for."""
import copy
import logging
import unittest
from types import SimpleNamespace
from unittest import mock

from glowstage import overview
from glowstage.api import Api
from glowstage.config import DEFAULTS
from tests.test_overview import MONDAY_NOON, Base

KEEPS_BUTTON = {"games", "obs_scenes", "app_looks", "remote", "mqtt"}


class Switching(Base):
    def run(self, result=None):
        logging.disable(logging.CRITICAL)          # (the refused calls are logged: not needed in the test output)
        try:
            return super().run(result)
        finally:
            logging.disable(logging.NOTSET)

    def setUp(self):
        super().setUp()
        quiet = ("idledim", "battery", "locks", "signalkeys", "micmute", "busy", "netwatch", "rainwatch", "airwatch", "volume",
                 "timerkeys", "gamekeys", "hotkeyglow", "attention", "soundalerts")
        for part, name in [(p, "changed") for p in quiet] + [("newyear", "set_enabled"), ("oktowake", "start"), ("oktowake", "tick"),
                                                              ("reminders", "start"), ("presence", "_begin"), ("presence", "_end")]:
            patch = mock.patch.object(getattr(self.m, part), name)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(self.m.battery, "present", return_value=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.hotkeys = mock.Mock()
        self.api = Api(SimpleNamespace(manager=self.m, config=self.config, hotkeys=self.hotkeys))

    def switch(self, id_, on):
        return self.api.automatic_switch(id_, on)

    def done(self, id_, on):
        got = self.switch(id_, on)
        self.assertTrue(got["ok"], (id_, on, got))
        return [i["id"] for i in got["result"]]

    def there_and_back(self, id_, keys):
        """Off: gone from the list. On: back, and every setting is exactly what it was."""
        self.assertTrue(self.one(id_).get("off"), id_)
        before = {k: copy.deepcopy(self.s[k]) for k in keys}
        self.assertNotIn(id_, self.done(id_, False))
        self.assertNotIn(id_, self.done(id_, False))          # (a double click keeps what it was)
        self.assertNotEqual({k: self.s[k] for k in keys}, before)
        self.assertIn(id_, self.done(id_, True))
        self.assertEqual({k: self.s[k] for k in keys}, before, id_)


class Settings(Switching):
    ON = {
        "auto_game": {"auto_game": "preset:Gaming"}, "auto_video": {"auto_video": "screen"}, "auto_call": {"auto_call": "preset:Focus"},
        "auto_live": {"auto_live": "preset:Focus"}, "auto_show": {"auto_show": True}, "away_lights": {"away_lights": "all"},
        "idle_dim": {"idle_dim": 10}, "battery": {"battery_ease": True, "battery_low": 15}, "attention": {"attention": True},
        "mic_mute": {"mic_mute_key": "scroll", "mic_mute_light": "lamp"}, "busy": {"busy_light": "lamp", "busy_call": True},
        "net_watch": {"net_watch": True}, "rain_watch": {"rain_watch": True}, "air_watch": {"air_watch": True},
        "lock_keys": {"lock_keys": True}, "volume_keys": {"volume_keys": True}, "timer_keys": {"timer_keys": True},
        "game_keys": {"game_keys": True}, "hotkey_glow": {"hotkey_keys_glow": True}, "newyear": {"newyear_countdown": True},
        "hotkeys": {"hotkeys": True}, "auto_update": {"auto_update": True},
    }

    def test_every_setting_goes_off_and_comes_back_as_it_was(self):
        self.assertEqual(set(self.ON), set(overview.SETTINGS))
        for id_, values in self.ON.items():
            with self.subTest(id=id_):
                self.s.update(copy.deepcopy(DEFAULTS["settings"]))
                self.s.update(values)
                self.there_and_back(id_, list(overview.SETTINGS[id_]))

    def test_hotkeys_are_really_stopped(self):
        self.s["hotkeys"] = True
        self.done("hotkeys", False)
        self.hotkeys.set_enabled.assert_called_with(False)

    def test_a_choice_made_meanwhile_stays(self):
        self.s["auto_game"] = "preset:Gaming"
        self.done("auto_game", False)
        self.s["auto_game"] = "preset:Focus"
        self.done("auto_game", True)
        self.assertEqual(self.s["auto_game"], "preset:Focus")

    def test_on_without_knowing_what_it_was_is_refused(self):
        got = self.switch("auto_game", True)
        self.assertEqual(got, {"ok": False, "error": overview.FORGOTTEN})

    def test_a_preset_that_is_gone_is_said_not_set(self):
        self.s["auto_game"] = "preset:Gone"
        self.done("auto_game", False)
        self.assertFalse(self.switch("auto_game", True)["ok"])
        self.assertEqual(self.s["auto_game"], "")


class Parts(Switching):
    ON = {
        "night_limit": ("night_limit", {"on": True, "from": "22:00", "to": "06:00", "max": 30}),
        "quiet_hours": ("quiet_hours", {"on": True, "from": "21:00", "to": "06:30", "baby": True, "scripts": True, "same_as_night": False}),
        "ok_to_wake": ("ok_to_wake", {"on": True, "light": "lamp", "bed": "19:30", "wake": "07:00", "days": [0, 1], "dim": 10, "minutes": 30}),
        "presence": ("presence", {"on": True, "lights": "room", "groups": [], "when": "time", "at": "18:00", "off": "23:15"}),
        "sound_alerts": ("sound_alerts", {"on": True}),
        "clap": ("clap", {"on": True, "lights": "all"}),
    }

    def test_every_part_goes_off_and_keeps_your_choices(self):
        self.assertEqual(set(self.ON), set(overview.PARTS))
        for id_, (key, value) in self.ON.items():
            with self.subTest(id=id_):
                self.s[key] = copy.deepcopy(value)
                self.assertTrue(self.one(id_)["off"])
                self.assertNotIn(id_, self.done(id_, False))
                self.assertFalse(self.s[key]["on"])
                self.assertIn(id_, self.done(id_, True))
                self.assertTrue(self.s[key]["on"])
                for k, v in value.items():
                    self.assertEqual(self.s[key][k], v, (id_, k))

    def test_no_switch_while_the_ok_to_wake_lamp_is_gone(self):
        self.s["ok_to_wake"] = {**self.ON["ok_to_wake"][1], "light": "gone"}
        self.assertNotIn("off", self.one("ok_to_wake"))
        self.assertFalse(self.switch("ok_to_wake", False)["ok"])


class Lists(Switching):
    def entries(self):
        every = list(range(7))
        return [{"time": "19:30", "days": every, "action": "preset:Cozy", "enabled": True, "skip": "2026-12-01"},
                {"time": "07:00", "days": every, "action": "wake:30", "enabled": True},
                {"time": "23:00", "days": every, "action": "off", "enabled": False}]

    def setUp(self):
        super().setUp()
        self.config.data["schedules"] = self.entries()

    def on_times(self):
        return [s["time"] for s in self.config.data["schedules"] if s["enabled"]]

    def test_the_schedules_all_go_off_and_the_same_ones_come_back(self):
        left = self.done("schedules", False)
        self.assertNotIn("schedules", left)
        self.assertNotIn("wake_up", left)
        self.assertEqual(self.on_times(), [])
        self.assertEqual(len(self.config.data["schedules"]), 3)
        self.done("schedules", True)
        self.assertEqual(self.config.data["schedules"], self.entries())     # (the paused one stays paused, the skip is kept)

    def test_the_wake_up_alone(self):
        left = self.done("wake_up", False)
        self.assertIn("schedules", left)
        self.assertEqual(self.on_times(), ["19:30"])
        self.done("wake_up", True)
        self.assertEqual(self.config.data["schedules"], self.entries())

    def test_the_wake_up_can_come_back_from_all_the_schedules(self):
        self.done("schedules", False)
        self.done("wake_up", True)
        self.assertEqual(self.on_times(), ["07:00"])
        self.done("schedules", True)
        self.assertEqual(self.on_times(), ["19:30", "07:00"])

    def test_break_reminders(self):
        self.s["break_reminders"] = {"look": {"on": True, "every": 30}, "stand": {"on": False, "every": 60},
                                     "water": {"on": True, "every": 90}, "lights": ""}
        before = copy.deepcopy(self.s["break_reminders"])
        self.assertNotIn("break_reminders", self.done("break_reminders", False))
        self.assertFalse(any(self.s["break_reminders"][k]["on"] for k in ("look", "stand", "water")))
        self.done("break_reminders", True)
        self.assertEqual(self.s["break_reminders"], before)


class Stops(Switching):
    def test_what_runs_has_a_stop_that_ends_it(self):
        starts = {"countdown": lambda: self.m.countdown.start(5, "Tea"), "sleep": lambda: self.m.sleep.start(30),
                  "cycle": lambda: self.m.cycle.start(self.m.preset_names()[:2], 10), "focus": lambda: self.m.focus.start(25, 5, 2, ""),
                  "paused": lambda: self.m.automations.pause(60)}
        for id_, start in starts.items():          # (one at a time: a timer can end another)
            with self.subTest(id=id_):
                start()
                got = self.one(id_)
                self.assertEqual(got["stop"], "Resume" if id_ == "paused" else "Stop")
                self.assertNotIn("off", got)
                self.assertNotIn(id_, self.done(id_, False))
                self.assertFalse(self.switch(id_, True)["ok"])

    def test_the_light_show(self):
        self.m.update(None, {"on": True, "mode": "effect", "effect": "music_show"})
        self.assertNotIn("show", self.done("show", False))
        self.assertFalse(self.m.show_running())

    def test_every_stop_names_a_call_that_is_there(self):
        for _word, call in overview.STOPS.values():
            if call:
                self.assertTrue(callable(getattr(self.api, call, None)), call)


class Refused(Switching):
    def test_an_unknown_id_and_the_ones_without_a_switch(self):
        for id_ in ["nonsense", ""] + sorted(KEEPS_BUTTON):
            for on in (True, False):
                with self.subTest(id=id_, on=on):
                    self.assertEqual(self.switch(id_, on), {"ok": False, "error": overview.CANT})
        for bad in (None, 5, ["hotkeys"], "x" * 200):
            self.assertFalse(self.switch(bad, False)["ok"])
        self.assertFalse(self.switch("hotkeys", "no")["ok"])

    def test_the_ones_without_a_switch_are_not_marked(self):
        self.config.data["remote"]["on"] = True
        self.config.data["mqtt"]["on"] = True
        self.config.data["games"]["lol"] = True
        self.config.data["app_looks"] = [{"exe": "a.exe", "name": "A", "action": "screen"}]
        self.s["obs_scenes"] = {"Chat": "preset:Focus"}
        got = self.items()
        self.assertEqual({i["id"] for i in got}, KEEPS_BUTTON)
        for i in got:
            self.assertNotIn("off", i)
            self.assertNotIn("stop", i)

    def test_a_damaged_settings_file_never_raises(self):
        ids = [*overview.SETTINGS, *overview.PARTS, *overview.LISTS, *overview.STOPS]
        for junk in (None, 5, "x", [], {}, {"on": True, "from": 3}):
            for key in list(self.s):
                if key != "presets_version":
                    self.s[key] = junk
            self.config.data["schedules"] = junk
            for id_ in ids:
                for on in (False, True):
                    with self.subTest(junk=junk, id=id_, on=on):
                        got = self.switch(id_, on)
                        self.assertIn("ok", got)
                        if not got["ok"]:
                            self.assertTrue(got["error"])


if __name__ == "__main__":
    unittest.main()
