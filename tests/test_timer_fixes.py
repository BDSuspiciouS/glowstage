"""Bugs found in a review of the timers and the keys (focus.py, timer.py, hotkeys.py, tray.py): each
test here failed before its fix. Nothing real is registered or started; the clock is handed in."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage.breathe import BreatheTimer
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.focus import BREAK_COLOR
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager
from tests.test_focus import Base as FocusBase, REST, T0, WORK


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class FocusWhileAway(FocusBase):
    """You lock the PC for longer than a round: the work look must still come back."""

    def leave(self):
        self.m.config["settings"]["away_lights"] = "all"
        self.m.away.set("locked", True)

    def come_back(self):
        self.m.away.set("locked", False)
        self.m.away.back_at = -1e9

    def test_away_through_a_whole_round_keeps_the_work_look(self):
        self.go_to_break(rounds=3)
        self.leave()
        t_work = T0 + WORK + REST
        self.assertTrue(self.f.tick(t_work))                    # (the break ended: work, unseen)
        t_break = t_work + WORK
        self.assertTrue(self.f.tick(t_break))                   # (and the next break began, still unseen)
        self.assertEqual(self.f.phase, "break")
        self.come_back()
        self.assertTrue(self.f.tick(t_break + 30))
        self.assertEqual(set(self.colors().values()), {BREAK_COLOR})
        self.assertTrue(self.f.tick(t_break + REST))
        self.assertEqual(self.f.phase, "work")
        self.assertEqual(set(self.colors().values()), {"#123456"})     # (not green for good)

    def test_stopping_after_a_break_that_ended_while_away_gives_the_lights_back(self):
        self.go_to_break()
        self.leave()
        self.assertTrue(self.f.tick(T0 + WORK + REST))          # (work again, but the lights are still green)
        self.assertEqual(self.f.phase, "work")
        self.come_back()                                        # (they come on in the break's green)
        self.f.cancel()
        self.assertEqual(set(self.colors().values()), {"#123456"})

    def test_stopping_in_work_with_nothing_pending_leaves_a_change_of_yours(self):
        self.go_to_break()
        self.assertTrue(self.f.tick(T0 + WORK + REST))
        self.m.update(None, {"color": "#abcdef"})
        self.f.cancel()
        self.assertEqual(set(self.colors().values()), {"#abcdef"})


class FocusAndTheSleepTimer(FocusBase):
    def test_a_focus_timer_ends_a_sleep_timer_and_gives_the_brightness_back(self):
        before = {i: st.brightness for i, st in self.m.states.items()}
        self.m.sleep.start(30)
        self.m.sleep.tick(self.m.sleep.started + 15 * 60)       # (halfway: the lights are dimmed)
        self.assertNotEqual({i: st.brightness for i, st in self.m.states.items()}, before)
        self.f.start(25, 5, 3, "", now=T0)
        self.assertFalse(self.m.sleep.active)
        self.assertEqual({i: st.brightness for i, st in self.m.states.items()}, before)


class ARefusedStartKeepsTheHistory(FocusBase):
    def test_undo_and_redo_stay_when_a_timer_cant_start(self):
        self.m.remember("All off")
        self.m.set_power_all(False)
        self.assertTrue(self.m.undo())
        self.m.remember("All off")
        self.m.set_power_all(False)                    # (now every light is off, and there is a step to undo)
        self.assertTrue(self.m.undo())
        self.assertTrue(self.m.can_redo())
        self.m.update(None, {"on": False})
        steps = [s.what for s in self.m._steps]
        with self.assertRaises(ValueError):
            with self.m.remembered("Focus timer"):
                self.f.start(25, 5, 3, "", now=T0)     # (no light on: refused)
        self.assertEqual([s.what for s in self.m._steps], steps)
        self.assertTrue(self.m.can_redo())

    def test_a_start_that_works_is_a_step_to_undo(self):
        with self.m.remembered("Focus timer"):
            self.f.start(25, 5, 3, "", now=T0)
        self.assertEqual(self.m._steps[-1].what, "Focus timer")


class ARefusedFocusStopsNothing(FocusBase):
    def test_presets_in_turn_go_on_when_a_focus_timer_cant_start(self):
        self.m.update(None, {"on": False})
        self.m.save_preset("Dark one")
        self.m.save_preset("Dark two")
        self.m.cycle.start(["Dark one", "Dark two"], 5, now=T0)
        self.assertTrue(self.m.cycle.active)
        with self.assertRaises(ValueError):
            self.f.start(25, 5, 3, "", now=T0)         # (every light is off: refused)
        self.assertTrue(self.m.cycle.active)            # (and what ran goes on)
        self.assertFalse(self.f.active)


class FocusClockAndLocks(FocusBase):
    def test_a_clock_set_back_doesnt_make_the_phase_longer(self):
        self.f.start(25, 5, 3, "", now=T0)
        self.assertTrue(self.f.tick(T0 + 60))
        back = T0 - 3600                                        # (set back an hour by hand)
        self.assertTrue(self.f.tick(back))
        self.assertLessEqual(self.f.at - back, WORK)
        self.assertTrue(self.f.tick(back + WORK))
        self.assertEqual(self.f.phase, "break")

    def test_lights_you_lock_in_a_break_are_not_left_green_when_the_timer_ends(self):
        self.go_to_break()
        for i in ("lamp", "strip", "case"):
            self.m.set_locked(i, True)                          # (nothing is left for the timer to watch)
        self.assertFalse(self.f.tick(T0 + WORK + 60))
        self.assertFalse(self.f.active)
        self.assertEqual(set(self.colors().values()), {"#123456"})

    def test_switching_off_in_a_break_still_leaves_the_lights_off(self):
        self.go_to_break()
        self.m.update(None, {"on": False})
        self.assertFalse(self.f.tick(T0 + WORK + 60))
        self.assertFalse(any(st.on for st in self.m.states.values()))


class FocusLastChoice(FocusBase):
    def test_a_choice_that_isnt_offered_falls_back_so_a_start_still_works(self):
        self.config["settings"]["focus_last"] = {"work": 7, "rest": "x", "rounds": 99, "look": ["a"]}
        self.assertEqual(self.f.last(), {"work": 25, "rest": 5, "rounds": 4, "look": ""})
        self.f.start_last()                                     # (the tray, a hotkey and the phone start like this)
        self.assertTrue(self.f.active)

    def test_numbers_as_text_are_read(self):
        self.config["settings"]["focus_last"] = {"work": "45", "rest": 10.0, "rounds": "2", "look": ""}
        self.assertEqual(self.f.last(), {"work": 45, "rest": 10, "rounds": 2, "look": ""})

    def test_a_choice_of_the_wrong_type_is_the_default(self):
        for bad in ("oops", ["x"], 5, True):
            self.config["settings"]["focus_last"] = bad
            self.assertEqual(self.f.last()["work"], 25)
            self.f.rename("A", "B")                             # (a preset renamed or deleted must not fail on it either)
            self.f.forget("B")


class SleepClockSetBack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "brightness": 80})
        self.t = self.m.sleep
        self.t._thread = type("Alive", (), {"is_alive": lambda self: True})()   # steps by hand here

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_a_clock_set_back_never_makes_a_light_brighter_than_its_own(self):
        self.t.start(30)
        start = self.t.started
        self.t.tick(start + 10 * 60)
        dimmed = self.m.states["desk"].brightness
        back = start - 3000                                     # (the clock was set back by hand)
        self.assertTrue(self.t.tick(back))
        self.assertLessEqual(self.m.states["desk"].brightness, dimmed)
        self.assertAlmostEqual(self.t.until - back, 20 * 60, delta=1)    # (the 20 minutes that were left are still 20)
        self.t.tick(back + 20 * 60)
        self.assertFalse(self.m.states["desk"].on)
        self.assertEqual(self.m.states["desk"].brightness, 80)


class HotkeySettingsOfTheWrongType(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m._register(FakeLight("lamp"))
        self.hk = Hotkeys(self.m)          # (no thread: nothing is registered in Windows)

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_a_key_can_still_be_changed_when_the_saved_keys_are_null_or_a_list(self):
        for bad in (None, [], "Ctrl+Alt+L"):
            self.m.config["settings"]["hotkey_keys"] = bad
            self.assertEqual(self.hk.set_key("focus", "Ctrl+Alt+F"), "Ctrl+Alt+F")
            self.assertEqual(self.hk.keys()["focus"], "Ctrl+Alt+F")
            self.hk.clear_key("show")
            self.assertEqual(self.hk.keys()["show"], "")

    def test_a_preset_can_still_get_a_key_when_the_saved_keys_are_null(self):
        self.m.save_preset("Cozy")
        self.m.config["settings"]["hotkey_keys"] = None
        self.hk.add_preset("Cozy")
        self.assertIn("preset:Cozy", self.m.config["settings"]["hotkey_keys"])


class TrayWhileBreathingEnds(FocusBase):
    def test_the_tooltip_survives_an_exercise_that_ended_a_moment_ago(self):
        from glowstage.tray import tray_lines
        with mock.patch.object(BreatheTimer, "active", new_callable=mock.PropertyMock, return_value=True), \
                mock.patch.object(BreatheTimer, "describe", return_value=None):
            self.assertNotIn("Breathing", " ".join(tray_lines(self.m)))


if __name__ == "__main__":
    unittest.main()
