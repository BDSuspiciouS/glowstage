"""OK to wake (oktowake.py): one lamp amber from bedtime, green from the wake time, then back as it was.
The clock is handed in (tick(now)), so none of this depends on the time of day."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage import oktowake
from glowstage.colors import hex_to_rgb
from glowstage.config import Config, DEFAULTS
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.oktowake import AMBER, BLUE, BLUE_BRIGHT, FADE, GREEN, GREEN_BRIGHT, clean, look, next_bedtime, window

WED = datetime.date(2026, 6, 10)         # a Wednesday


def at(day_offset, hh, mm, ss=0, base=WED):
    return datetime.datetime.combine(base + datetime.timedelta(days=day_offset), datetime.time(hh, mm, ss))


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Alive:
    def is_alive(self):
        return True


class Base(unittest.TestCase):
    lights = (("lamp", "room"), ("strip", "room"), ("case", "pc"))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.build()

    def build(self):
        self.config = Config(self.path)
        self.m = DeviceManager(self.config)
        for i, group in self.lights:
            self.m._register(FakeLight(i, group))
        self.ok = self.m.oktowake
        self.ok.clock = lambda: at(0, 12, 0)    # (switching it on looks at the clock: midday, not the real evening)
        self.ok._thread = Alive()               # steps by hand here
        self.m.wake._thread = Alive()

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def look_of_lamp(self, **patch):
        self.m.update(None, {"on": False, "mode": "color", "color": "#123456", "brightness": 40, **patch})

    def switch_on(self, light="lamp"):
        self.ok.configure(True, light, "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 8, 30)

    def st(self, i="lamp"):
        return self.m.states[i]


class TheWindow(unittest.TestCase):
    S = clean({"on": True, "light": "lamp", "bed": "19:30", "wake": "07:00", "days": [0, 1, 2, 3, 4, 5, 6], "dim": 8, "minutes": 30})

    def test_amber_from_bedtime_over_midnight_to_the_wake_time(self):
        for now in (at(0, 19, 30), at(0, 23, 59), at(1, 0, 0), at(1, 6, 59, 59)):
            with self.subTest(now=now):
                self.assertEqual(window(self.S, now).phase, "amber")
        self.assertIsNone(window(self.S, at(0, 19, 29, 59)))

    def test_green_from_the_wake_time_for_the_minutes_set(self):
        self.assertEqual(window(self.S, at(1, 7, 0)).phase, "green")
        self.assertEqual(window(self.S, at(1, 7, 29, 59)).phase, "green")
        self.assertIsNone(window(self.S, at(1, 7, 30)))
        self.assertIsNone(window(self.S, at(1, 12, 0)))

    def test_a_night_inside_one_day_works_too(self):         # (a nap: 13:00 to 14:30)
        nap = clean({**self.S, "bed": "13:00", "wake": "14:30"})
        self.assertEqual(window(nap, at(0, 13, 30)).phase, "amber")
        self.assertEqual(window(nap, at(0, 14, 40)).phase, "green")
        self.assertIsNone(window(nap, at(0, 12, 59)))

    def test_the_days_are_the_mornings(self):
        weekdays = clean({**self.S, "days": [0, 1, 2, 3, 4]})
        self.assertEqual(window(weekdays, at(0, 22, 0)).phase, "amber")         # Wednesday evening: Thursday morning
        self.assertEqual(window(weekdays, at(2, 2, 0)).phase, "amber")          # Friday 02:00: Thursday's night
        self.assertIsNone(window(weekdays, at(2, 22, 0)))                       # Friday evening: Saturday morning is a weekend
        self.assertIsNone(window(weekdays, at(3, 22, 0)))                       # Saturday evening: Sunday
        self.assertEqual(window(weekdays, at(4, 22, 0)).phase, "amber")         # Sunday evening: Monday morning
        self.assertEqual(window(weekdays, at(5, 7, 10)).phase, "green")         # Monday morning
        weekend = clean({**self.S, "days": [5, 6]})
        self.assertEqual(window(weekend, at(2, 22, 0)).phase, "amber")          # Friday evening: Saturday morning
        self.assertIsNone(window(weekend, at(0, 22, 0)))

    def test_the_green_of_one_morning_and_the_amber_of_the_evening_never_meet(self):
        s = clean({**self.S, "bed": "19:30", "wake": "20:00", "minutes": 60})     # (a night of 30 minutes, 60 of green: 23 hours between)
        self.assertEqual(window(s, at(0, 19, 45)).phase, "amber")
        self.assertEqual(window(s, at(0, 20, 30)).phase, "green")
        self.assertIsNone(window(s, at(0, 21, 5)))

    def test_the_next_bedtime(self):
        weekend = clean({**self.S, "days": [5, 6]})
        self.assertEqual(next_bedtime(weekend, at(0, 12, 0)), at(2, 19, 30))      # Friday evening, for Saturday morning
        self.assertEqual(next_bedtime(self.S, at(0, 20, 0)), at(1, 19, 30))

    def test_the_look_fades_from_amber_to_green(self):
        self.assertEqual(look("amber", 8), (AMBER, 8))
        self.assertEqual(look("green", 8, 0), (AMBER, 8))
        color, bright = look("green", 8, FADE)
        self.assertEqual((hex_to_rgb(color), bright), (GREEN, GREEN_BRIGHT))
        steps = [look("green", 8, FADE * k / 8) for k in range(9)]
        self.assertEqual([b for _, b in steps], sorted(b for _, b in steps))
        self.assertEqual([hex_to_rgb(c)[0] for c, _ in steps], sorted((hex_to_rgb(c)[0] for c, _ in steps), reverse=True))
        self.assertLess(max(abs(steps[k + 1][1] - steps[k][1]) for k in range(8)), 5)      # (no jump: small steps)


class OnTheLamp(Base):
    def setUp(self):
        super().setUp()
        self.look_of_lamp()
        self.switch_on()

    def test_nothing_before_bedtime_and_nothing_while_switched_off(self):
        self.ok.tick(at(0, 19, 29))
        self.assertEqual((self.st().on, self.st().color), (False, "#123456"))
        self.assertFalse(self.ok.active)
        self.ok.configure(False, "lamp", "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 8, 30)
        self.ok.tick(at(0, 23, 0))
        self.assertFalse(self.st().on)

    def test_amber_and_dim_from_bedtime_and_the_others_stay(self):
        self.m.update(["strip"], {"on": True, "brightness": 77}, by_hand=True)
        self.m.config["settings"]["active_preset"] = "Cozy"
        self.ok.tick(at(0, 19, 30))
        lamp = self.st()
        self.assertEqual((lamp.on, lamp.mode, lamp.color, lamp.brightness), (True, "color", AMBER, 8))
        self.assertEqual(self.st("strip").brightness, 77)
        self.assertEqual(self.config["settings"]["active_preset"], "Cozy")       # (one lamp is not "no preset")
        self.ok.tick(at(0, 23, 15))
        self.assertEqual(self.st().color, AMBER)
        self.assertEqual(self.ok.phase, "amber")

    def test_the_amber_is_not_saved(self):
        self.ok.tick(at(0, 21, 0))
        self.assertEqual(self.config["states"]["lamp"]["color"], "#123456")
        self.assertFalse(self.config["states"]["lamp"]["on"])

    def test_green_at_the_wake_time_after_a_fade_and_then_back_as_it_was(self):
        self.ok.tick(at(0, 21, 0))
        self.ok.tick(at(1, 6, 59, 59))
        self.assertEqual(self.st().color, AMBER)
        seen = []
        for tenth in range(0, 60, 5):                        # a look every half second from 07:00:00 to 07:00:05
            self.ok.tick(at(1, 7, 0) + datetime.timedelta(seconds=tenth / 10))
            seen.append((self.st().color, self.st().brightness))
        self.assertEqual(seen[0], (AMBER, 8))
        self.assertEqual((hex_to_rgb(seen[-1][0]), seen[-1][1]), (GREEN, GREEN_BRIGHT))
        self.assertEqual([b for _, b in seen], sorted(b for _, b in seen))
        self.assertGreater(len(set(seen)), 4)                # (a fade of steps, not one jump)
        self.assertEqual(self.ok.phase, "green")
        self.ok.tick(at(1, 7, 29, 59))
        self.assertEqual(hex_to_rgb(self.st().color), GREEN)
        self.ok.tick(at(1, 7, 30))
        lamp = self.st()
        self.assertEqual((lamp.on, lamp.color, lamp.brightness), (False, "#123456", 40))       # off, as before bedtime
        self.assertFalse(self.ok.active)
        self.ok.tick(at(1, 7, 31))
        self.assertFalse(self.st().on)

    def test_a_lamp_that_was_on_goes_back_on(self):
        self.look_of_lamp(on=True, color="#00ffaa", brightness=65)
        self.ok.tick(at(0, 22, 0))
        self.assertEqual(self.st().color, AMBER)
        self.ok.tick(at(1, 8, 0))
        self.assertEqual((self.st().on, self.st().color, self.st().brightness), (True, "#00ffaa", 65))

    def test_the_dim_level_is_the_one_set(self):
        self.ok.configure(True, "lamp", "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 3, 15)
        self.ok.tick(at(0, 22, 0))
        self.assertEqual(self.st().brightness, 3)
        self.ok.tick(at(1, 7, 14))
        self.ok.tick(at(1, 7, 15))
        self.assertFalse(self.ok.active)                    # (15 minutes of green)

    def test_only_the_days_chosen(self):
        self.ok.configure(True, "lamp", "19:30", "07:00", [5, 6], 8, 30)
        self.ok.tick(at(0, 22, 0))                          # Wednesday evening
        self.assertFalse(self.st().on)
        self.ok.tick(at(2, 22, 0))                          # Friday evening: Saturday morning
        self.assertEqual(self.st().color, AMBER)


class Restart(Base):
    def test_started_in_the_middle_of_the_night_it_shows_amber_again(self):
        self.look_of_lamp(on=True, color="#00ffaa", brightness=65)
        self.switch_on()
        self.ok.tick(at(0, 23, 0))
        self.config.save_now()
        self.m._stop.set()
        self.build()                                         # (Glowstage starts again at 03:10)
        self.assertEqual((self.st().color, self.st().brightness), ("#00ffaa", 65))      # (what was saved: the look from before bedtime)
        self.ok.tick(at(1, 3, 10))
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
        self.ok.tick(at(1, 7, 31))                           # and at the end it is back to the saved look
        self.assertEqual((self.st().on, self.st().color, self.st().brightness), (True, "#00ffaa", 65))

    def test_started_in_the_green_it_shows_green_for_what_is_left(self):
        self.look_of_lamp()
        self.switch_on()
        self.config.save_now()
        self.m._stop.set()
        self.build()
        self.ok.tick(at(1, 7, 12))
        self.assertEqual(hex_to_rgb(self.st().color), GREEN)
        self.ok.tick(at(1, 7, 30))
        self.assertFalse(self.st().on)

    def test_started_by_day_it_shows_nothing(self):
        self.look_of_lamp()
        self.switch_on()
        self.ok.tick(at(1, 14, 0))
        self.assertFalse(self.st().on)

    def test_the_light_not_there_yet_is_waited_for(self):
        self.look_of_lamp()
        self.switch_on()
        self.config["settings"]["ok_to_wake"]["light"] = "late"       # (a network lamp that has not been found yet)
        self.ok.tick(at(0, 22, 0))
        self.assertFalse(self.ok.active)
        self.m._register(FakeLight("late"))
        self.ok.tick(at(0, 22, 0, 4))
        self.assertEqual(self.st("late").color, AMBER)


class SleepAndHibernate(Base):
    def setUp(self):
        super().setUp()
        self.look_of_lamp()
        self.switch_on()

    def test_a_pc_that_wakes_in_the_morning_shows_green_without_a_fade(self):
        self.ok.tick(at(0, 22, 0))
        self.ok.tick(at(1, 7, 10))
        self.assertEqual((hex_to_rgb(self.st().color), self.st().brightness), (GREEN, GREEN_BRIGHT))

    def test_a_pc_that_wakes_after_the_green_puts_the_lamp_back(self):
        self.ok.tick(at(0, 22, 0))
        self.ok.tick(at(1, 11, 0))
        self.assertFalse(self.ok.active)
        self.assertEqual((self.st().on, self.st().color), (False, "#123456"))

    def test_a_pc_that_wakes_in_the_night_shows_amber(self):
        self.ok.tick(at(0, 18, 0))
        self.ok.tick(at(1, 2, 0))
        self.assertEqual(self.st().color, AMBER)

    def test_the_lamp_is_not_started_again_and_again(self):
        self.ok.tick(at(0, 22, 0))
        touched = self.m.touches("lamp")
        for minute in range(1, 30):
            self.ok.tick(at(0, 22, minute))
        self.assertEqual(self.m.touches("lamp"), touched)


class DaylightSaving(Base):
    def setUp(self):
        super().setUp()
        self.look_of_lamp()
        self.switch_on()

    def test_the_clock_going_forward_in_the_night_keeps_the_amber_and_the_wake_time_is_still_07_00(self):
        base = datetime.date(2026, 3, 28)               # (the night before the clocks go forward in Europe)
        self.ok.tick(at(0, 22, 0, base=base))
        self.ok.tick(at(1, 1, 59, base=base))
        touched = self.m.touches("lamp")
        self.ok.tick(at(1, 3, 0, base=base))            # 02:00 never happens: the clock shows 03:00
        self.assertEqual(self.st().color, AMBER)
        self.assertEqual(self.m.touches("lamp"), touched)
        self.ok.tick(at(1, 6, 59, base=base))
        self.assertEqual(self.st().color, AMBER)
        self.ok.tick(at(1, 7, 0, base=base))
        self.assertEqual(self.ok.phase, "green")

    def test_the_clock_going_back_does_not_start_the_amber_again(self):
        base = datetime.date(2026, 10, 24)              # (the night before the clocks go back)
        self.ok.tick(at(0, 22, 0, base=base))
        self.ok.tick(at(1, 2, 59, base=base))
        touched = self.m.touches("lamp")
        self.ok.tick(at(1, 2, 0, base=base))            # 02:00 to 03:00 happens twice
        self.ok.tick(at(1, 2, 59, base=base))
        self.assertEqual(self.m.touches("lamp"), touched)
        self.assertEqual(self.st().color, AMBER)
        self.ok.tick(at(1, 6, 59, 59, base=base))
        self.assertEqual(self.ok.phase, "amber")
        self.ok.tick(at(1, 7, 0, base=base))
        self.assertEqual(self.ok.phase, "green")

    def test_the_clock_is_the_wall_clock_not_a_count_of_seconds(self):
        # (a night of 11.5 hours on the clock is 12.5 hours long when the clock went back: the lamp follows the clock)
        self.assertEqual(oktowake.night_length("19:30", "07:00"), 11 * 60 + 30)


class WithTheRest(Base):
    def setUp(self):
        super().setUp()
        self.look_of_lamp()
        self.m.update(["strip"], {"on": True, "brightness": 50, "color": "#ff0000"}, by_hand=True)
        self.switch_on()
        self.ok.tick(at(0, 22, 0))

    def test_nothing_automatic_reaches_the_lamp_while_it_is_held(self):
        self.m.set_power_all(False)                                    # All off
        self.m.update(None, {"color": "#0000ff"})
        self.m.apply_preset(self.m.preset_names()[0])
        self.assertEqual((self.st().on, self.st().color, self.st().brightness), (True, AMBER, 8))
        self.assertNotIn("lamp", self.m.targets())
        self.assertIn("strip", self.m.targets())

    def test_you_at_the_lamp_take_it_back_for_the_night(self):
        self.m.update(["lamp"], {"on": False}, by_hand=True)
        self.ok.tick(at(0, 22, 0, 5))
        self.assertFalse(self.ok.active)
        self.assertFalse(self.st().on)
        self.ok.tick(at(0, 23, 0))
        self.assertFalse(self.st().on)                                # (not started again tonight)
        self.assertEqual(self.m.held_ids(), set())
        self.m.update(None, {"on": True})                             # (and it is free for the rest again)
        self.assertTrue(self.st().on)
        self.ok.tick(at(1, 22, 0))                                    # the next night it is held again
        self.assertEqual(self.st().color, AMBER)

    def test_a_light_you_leave_alone_works_too(self):
        self.m.set_locked("lamp", True)
        self.ok.tick(at(0, 22, 0, 3))                                 # (still held: the lock changed no look)
        self.assertEqual(self.st().color, AMBER)
        self.ok.tick(at(1, 7, 30))
        self.assertFalse(self.st().on)
        self.ok.tick(at(1, 22, 0))
        self.assertEqual(self.st().color, AMBER)

    def test_a_locked_lamp_picked_here_is_held_from_the_start(self):
        self.ok.cancel()
        self.m.set_locked("lamp", True)
        self.ok._done = None
        self.ok.tick(at(1, 22, 0))
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))

    def test_the_night_limit_still_keeps_to_its_ceiling(self):
        self.m.night.applied = 5
        self.m.night.tick = lambda *a, **k: False
        self.assertEqual(self.m.night.cap_for("lamp"), 5)             # (held is not "left alone" for the limit)
        self.assertEqual(self.m.night.cap_for("strip"), 5)

    def test_quiet_hours_have_no_say(self):
        self.assertFalse(hasattr(self.m.quiet, "oktowake"))
        self.assertEqual(self.st().color, AMBER)

    def test_the_wake_up_sunrise_skips_the_lamp(self):
        self.m.wake.start(30)
        self.assertNotIn("lamp", self.m.wake._lights)
        self.assertIn("strip", self.m.wake._lights)
        self.m.wake.tick(self.m.wake.started + 20 * 60)
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
        self.m.wake.tick(self.m.wake.started + 30 * 60)               # (the sunrise ends fully light, not on the lamp)
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
        self.assertEqual(self.st("strip").brightness, 100)

    def test_a_sunrise_that_runs_when_bedtime_comes_lets_the_lamp_go(self):
        self.ok.cancel()
        self.ok._done = None
        self.m.wake.start(30)
        self.assertIn("lamp", self.m.wake._lights)
        self.ok.tick(at(1, 22, 0))
        self.m.wake.tick(self.m.wake.started + 10 * 60)
        self.m.wake.tick(self.m.wake.started + 30 * 60)
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
        self.assertEqual(self.ok.phase, "amber")

    def test_a_sunrise_that_only_has_the_lamp_to_wake_with_says_so(self):
        self.config.data["hidden"] = ["strip", "case"]       # (every other light hidden: the sunrise has nothing left)
        with self.assertRaises(ValueError):
            self.m.wake.start(30)

    def test_shutdown_leaves_the_held_lamp_on(self):
        self.assertIn("lamp", self.m.left_alone_ids())

    def test_every_change_is_logged_as_ok_to_wake(self):
        log = self.m.change_log()
        self.assertEqual((log[0]["by"], log[0]["what"]), ("OK to wake", "Stay in bed"))
        self.ok.tick(at(1, 7, 0))
        self.ok.tick(at(1, 7, 0, 2))
        self.ok.tick(at(1, 7, 0, 4))
        self.assertEqual((self.m.change_log()[0]["by"], self.m.change_log()[0]["what"]), ("OK to wake", "You can get up"))
        self.ok.tick(at(1, 7, 30))
        self.assertEqual((self.m.change_log()[0]["by"], self.m.change_log()[0]["what"]), ("OK to wake", "Back to how it was"))
        self.assertEqual([c["by"] for c in self.m.change_log()[:3]], ["OK to wake"] * 3)
        self.assertEqual(len([c for c in self.m.change_log() if c["what"] == "You can get up"]), 1)      # (the fade is one entry)

    def test_undo_is_not_touched(self):
        self.m.remember("Your change")
        self.m.update(["strip"], {"brightness": 20}, by_hand=True)
        steps = [(s["id"], s["what"]) for s in self.m.undo_history()["steps"]]
        can = self.m.can_undo()
        self.ok.tick(at(1, 7, 0))
        self.ok.tick(at(1, 7, 30))
        self.assertEqual([(s["id"], s["what"]) for s in self.m.undo_history()["steps"]], steps)
        self.assertEqual(self.m.can_undo(), can)
        self.assertEqual(self.m.undo_history()["redo"], [])

    def test_undo_while_held_leaves_the_lamp_and_never_puts_the_amber_back_later(self):
        self.ok.cancel()
        self.ok._done = None
        self.m.update(["strip"], {"brightness": 20}, by_hand=True)    # (nothing remembered: a step by hand)
        self.m.remember("Strip dimmed")
        self.m.update(["strip"], {"brightness": 90}, by_hand=True)
        self.ok.tick(at(1, 22, 0))
        self.assertTrue(self.m.undo())
        self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
        self.ok.tick(at(2, 7, 30))
        self.m.remember("later")
        self.m.update(["strip"], {"brightness": 10}, by_hand=True)
        self.assertTrue(self.m.undo())
        self.assertEqual((self.st().on, self.st().color), (False, "#123456"))   # (the lamp is as before bedtime, not amber)

    def test_try_it_shows_amber_then_green_then_the_lamp_as_it_was(self):
        self.ok.cancel()
        self.ok._done = at(0, 7, 0)
        self.ok.tick(at(1, 12, 0))
        clock = {"t": 1000.0}
        with mock.patch.object(oktowake.time, "monotonic", lambda: clock["t"]):
            self.ok.try_now()
            self.assertTrue(self.ok.trial)
            self.assertEqual((self.st().color, self.st().brightness), (AMBER, 8))
            clock["t"] += 4.9
            self.ok.tick(at(1, 12, 0))
            self.assertEqual(self.st().color, AMBER)
            clock["t"] += 0.2                                          # 5.1 s: the fade begins
            self.ok.tick(at(1, 12, 0))
            self.assertEqual(self.ok.phase, "green")
            self.assertNotEqual(self.st().color, AMBER)
            clock["t"] += FADE + 1
            self.ok.tick(at(1, 12, 0))
            self.assertEqual((hex_to_rgb(self.st().color), self.st().brightness), (GREEN, GREEN_BRIGHT))
            clock["t"] += 5
            self.ok.tick(at(1, 12, 0))
        self.assertFalse(self.ok.trial)
        self.assertFalse(self.ok.active)
        self.assertEqual((self.st().on, self.st().color), (False, "#123456"))

    def test_try_it_needs_a_light_and_leaves_a_real_night_alone(self):
        with self.assertRaises(ValueError):
            self.ok.try_now()                                         # (the lamp is held for real now)
        self.ok.cancel()
        self.config["settings"]["ok_to_wake"]["light"] = ""
        with self.assertRaises(ValueError):
            self.ok.try_now()


class TheSetting(Base):
    def test_the_defaults_are_off_and_in_the_settings_file_defaults(self):
        self.assertEqual(clean(None), DEFAULTS["settings"]["ok_to_wake"])
        self.assertFalse(DEFAULTS["settings"]["ok_to_wake"]["on"])
        self.assertIn(DEFAULTS["settings"]["ok_to_wake"]["dim"], oktowake.DIM_CHOICES)
        self.assertEqual(self.ok.settings["on"], False)

    def test_odd_settings_in_the_file_become_the_default(self):
        d = DEFAULTS["settings"]["ok_to_wake"]
        for raw in ("x", 5, [], {"bed": 5, "wake": None}, {"bed": "25:00"}, {"bed": "07:00", "wake": "07:00"}, {"days": "all"},
                    {"days": [9]}, {"days": []}, {"days": [True]}, {"dim": 99}, {"dim": "8"}, {"minutes": 7}, {"minutes": 1.5},
                    {"light": 5}, {"on": "yes"}, {"bed": "19:30", "wake": "19:35"}, {"bed": "07:30", "wake": "07:00"},
                    {"bed": "19:30", "wake": "19:40", "minutes": 60}):
            with self.subTest(raw=raw):
                got = clean(raw)
                self.assertEqual(set(got), set(d))
                self.assertEqual(got["on"], False)
                self.assertTrue(oktowake._fits(got["bed"], got["wake"], got["minutes"]))
                self.assertTrue(got["days"])
        self.assertEqual(clean({"on": True, "light": "lamp"})["on"], True)

    def test_a_file_with_nothing_of_it_loads_with_the_default(self):
        self.config["settings"].pop("ok_to_wake", None)
        self.assertEqual(self.ok.settings, DEFAULTS["settings"]["ok_to_wake"])
        self.ok.tick(at(0, 22, 0))
        self.assertFalse(self.ok.active)

    def test_configure_saves_and_checks(self):
        self.ok.configure(True, "lamp", "20:00", "06:45", [0, 1, 2, 3, 4], 5, 60)
        self.assertEqual(self.config["settings"]["ok_to_wake"],
                         {"on": True, "light": "lamp", "bed": "20:00", "wake": "06:45", "days": [0, 1, 2, 3, 4], "dim": 5, "minutes": 60})
        before = dict(self.config["settings"]["ok_to_wake"])
        bad = [(True, "", "20:00", "06:45", [0], 5, 60), (True, "nope", "20:00", "06:45", [0], 5, 60),
               (True, "lamp", "8pm", "06:45", [0], 5, 60), (True, "lamp", "20:00", "20:00", [0], 5, 60),
               (True, "lamp", "20:00", "06:45", [], 5, 60), (True, "lamp", "20:00", "06:45", [7], 5, 60),
               (True, "lamp", "20:00", "06:45", [0], 4, 60), (True, "lamp", "20:00", "06:45", [0], 5, 45),
               (True, "lamp", "20:00", "20:05", [0], 5, 60), (True, "lamp", "20:00", "13:00", [0], 5, 60),
               (True, "lamp", "06:00", "05:30", [0], 5, 60), (True, "lamp", "20:00", "06:45", "x", 5, 60),
               (True, "lamp", "20:00", "06:45", [0], True, 60)]
        for args in bad:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    self.ok.configure(*args)
        self.assertEqual(self.config["settings"]["ok_to_wake"], before)

    def test_it_can_be_saved_off_without_a_light(self):
        self.ok.configure(False, "", "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 8, 30)
        self.assertEqual(self.config["settings"]["ok_to_wake"]["light"], "")

    def test_switching_it_off_in_the_night_puts_the_lamp_back_at_once(self):
        self.look_of_lamp()
        self.switch_on()
        self.ok.tick(at(0, 22, 0))
        self.assertEqual(self.st().color, AMBER)
        with mock.patch.object(self.ok, "clock", lambda: at(0, 22, 5)):
            self.ok.configure(False, "lamp", "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 8, 30)
        self.assertFalse(self.ok.active)
        self.assertEqual(self.st().color, "#123456")

    def test_another_lamp_takes_over_from_the_first(self):
        self.look_of_lamp()
        self.switch_on()
        self.ok.tick(at(0, 22, 0))
        with mock.patch.object(self.ok, "clock", lambda: at(0, 22, 5)):
            self.ok.configure(True, "strip", "19:30", "07:00", [0, 1, 2, 3, 4, 5, 6], 8, 30)
        self.assertEqual(self.st("strip").color, AMBER)
        self.assertEqual(self.st("lamp").color, "#123456")

    def test_describe_says_what_comes_next(self):
        self.switch_on()
        d = self.ok.describe(at(0, 12, 0))
        self.assertEqual((d["on"], d["phase"], d["text"]), (True, "", "Starts at 19:30 tonight."))
        self.assertEqual(d["dimChoices"], list(oktowake.DIM_CHOICES))
        self.assertIn("tomorrow", self.ok.describe(at(0, 21, 0))["text"])
        self.ok.tick(at(0, 21, 0))
        self.assertIn("Stay in bed", self.ok.describe(at(0, 21, 0))["text"])


class ColourBlindFriendly(Base):
    """"Color-blind friendly signals": the wake time is a dim calm blue, not green (amber and green look alike to many)."""

    def blind(self, on):
        self.config["settings"]["colorblind_signals"] = on

    def test_the_look_is_blue_and_dimmer_than_the_green(self):
        self.assertEqual(look("amber", 8, 0, True), (AMBER, 8))
        color, bright = look("green", 8, FADE, True)
        self.assertEqual((hex_to_rgb(color), bright), (BLUE, BLUE_BRIGHT))
        self.assertLess(BLUE_BRIGHT, GREEN_BRIGHT)          # (a LED's blue is very strong)
        r, g, b = BLUE
        self.assertTrue(b > g > r)                          # blue, not green
        self.assertEqual(look("green", 8, FADE), look("green", 8, FADE, False))
        steps = [look("green", 8, FADE * k / 8, True)[1] for k in range(9)]
        self.assertEqual(steps, sorted(steps))              # still a fade from the amber

    def test_the_lamp_turns_blue_at_the_wake_time_and_amber_stays_amber(self):
        self.look_of_lamp()
        self.switch_on()
        self.blind(True)
        self.ok.tick(at(0, 21, 0))
        self.assertEqual(self.st().color, AMBER)
        self.ok.tick(at(1, 7, 10))
        self.assertEqual((hex_to_rgb(self.st().color), self.st().brightness), (BLUE, BLUE_BRIGHT))
        self.assertIn("blue", self.ok.describe(at(1, 7, 10))["text"])
        self.assertNotIn("green", self.ok.describe(at(1, 7, 10))["text"])

    def test_it_is_green_when_the_setting_is_off(self):
        self.look_of_lamp()
        self.switch_on()
        self.ok.tick(at(0, 21, 0))
        self.ok.tick(at(1, 7, 10))
        self.assertEqual((hex_to_rgb(self.st().color), self.st().brightness), (GREEN, GREEN_BRIGHT))
        self.assertIn("green", self.ok.describe(at(1, 7, 10))["text"])

    def test_switching_the_setting_in_the_green_takes_effect_at_the_next_look_without_a_restart(self):
        self.look_of_lamp()
        self.switch_on()
        self.ok.tick(at(0, 21, 0))
        self.ok.tick(at(1, 7, 10))
        self.assertEqual(hex_to_rgb(self.st().color), GREEN)
        self.blind(True)
        self.ok.tick(at(1, 7, 10, 5))
        self.assertEqual((hex_to_rgb(self.st().color), self.st().brightness), (BLUE, BLUE_BRIGHT))
        self.assertTrue(self.ok.active)                     # (still the same night: it wasn't taken for a change by hand)
        self.blind(False)
        self.ok.tick(at(1, 7, 10, 10))
        self.assertEqual(hex_to_rgb(self.st().color), GREEN)

    def test_the_trial_says_blue_too(self):
        self.look_of_lamp()
        self.switch_on()
        self.blind(True)
        self.ok.try_now()
        self.assertEqual(self.ok.describe()["text"], "Showing amber, then blue: this is what the lamp does.")


if __name__ == "__main__":
    unittest.main()
