"""Break reminders (reminders.py): a soft pulse to look away, stand up or drink water after a stretch of use.
The clock, the idle time, the away state, the pulse and everything that holds a reminder back are stand-ins,
and the steps are taken by hand (tick), so none of this depends on the time of day or on the PC it runs on.
Nothing real is touched: a temp settings file, fake lights, no OpenRGB, Razer, SteelSeries or network."""

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import reminders as rm
from glowstage.api import Api
from glowstage.config import DEFAULTS, Config
from glowstage.devices.base import Device
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager
from glowstage.reminders import KINDS, REST, SPACING, SPEC, Reminders, clean

MIN = 60.0
T0 = 10_000.0


def kind_on(every=None, on=True):
    return {"on": on, "every": every}


class FakeConfig(dict):
    def save_soon(self):
        self.saved = True


class Rig:
    """A Reminders on a manager made of stand-ins: `t` is the clock, the rest are what the checks answer."""

    def __init__(self, look=20, stand=None, water=None, lights=""):
        self.t = T0
        self.idle = 0.0
        self.away = SimpleNamespace(active=False)
        self.quiet, self.focus, self.wake, self.show = False, False, False, False
        self.screen, self.call = None, False
        self.notes = []                     # (time, color, ids, rounds)
        self.refuse = None                  # an error notify raises
        self.changes = 0
        groups = [{"name": "Desk", "ids": ["a", "b"]}]

        def notify(color, ids=None, rounds=1, now=None):
            if self.refuse is not None:
                raise self.refuse
            self.notes.append((self.t, color, ids, rounds))
            return 2

        self.m = SimpleNamespace(
            config=FakeConfig(settings={}),
            away=self.away,
            quiet=SimpleNamespace(active=lambda: self.quiet),
            focus=SimpleNamespace(active=False),
            oktowake=SimpleNamespace(active=False),
            show_running=lambda: self.show,
            attention=SimpleNamespace(notify=notify),
            devices={"a": object(), "b": object(), "c": object()},
            my_groups=lambda: groups,
            group_lights=lambda name: [i for g in groups if g["name"] == name for i in g["ids"]],
            _changed=lambda: setattr(self, "changes", self.changes + 1))
        self.r = Reminders(self.m, clock=lambda: self.t, idle=lambda: self.idle, call_check=lambda: self.call,
                           screen=lambda: self.screen)
        self.r._thread = Alive()            # (steps by hand; start() leaves it alone)
        self.setup(look, stand, water, lights)

    def setup(self, look=20, stand=None, water=None, lights=""):
        self.r.configure(kind_on(look or 20, bool(look)), kind_on(stand or 60, bool(stand)), kind_on(water or 60, bool(water)), lights)

    def run(self, minutes, step=5.0):
        """Time passes, looked at every `step` seconds."""
        end = self.t + minutes * MIN
        while self.t < end - 1e-9:
            self.t += min(step, end - self.t)
            self.r.tick(self.t)

    def colors(self):
        return [n[1] for n in self.notes]


class Alive:
    def is_alive(self):
        return True


class CountingUse(unittest.TestCase):
    def test_a_reminder_comes_after_its_minutes_of_use_and_not_before(self):
        rig = Rig(look=20)
        rig.run(19)
        self.assertEqual(rig.notes, [])
        rig.run(1.1)
        self.assertEqual(rig.colors(), [SPEC["look"]["color"]])
        self.assertEqual(rig.notes[0][3], SPEC["look"]["rounds"])
        self.assertIsNone(rig.notes[0][2])                 # (every light)

    def test_it_comes_again_after_the_same_stretch(self):
        rig = Rig(look=20)
        rig.run(41)
        self.assertEqual(len(rig.notes), 2)
        self.assertGreaterEqual(rig.notes[1][0] - rig.notes[0][0], 20 * MIN)

    def test_every_kind_has_its_own_color_and_pulses_once_or_twice(self):
        rig = Rig(look=20, stand=30, water=60)
        rig.run(61)
        by_color = {n[1] for n in rig.notes}
        self.assertEqual(by_color, {SPEC[k]["color"] for k in KINDS})
        self.assertEqual(len(by_color), 3)
        for k in KINDS:
            self.assertIn(SPEC[k]["rounds"], (1, 2))

    def test_time_away_does_not_count_but_a_short_break_is_no_reset(self):
        rig = Rig(look=20)
        rig.run(10)
        rig.away.active = True              # (locked for 2 minutes)
        rig.run(2)
        rig.away.active = False
        rig.run(9)                          # 19 minutes of use in all
        self.assertEqual(rig.notes, [])
        rig.run(1.2)
        self.assertEqual(len(rig.notes), 1)

    def test_five_minutes_away_starts_every_reminder_from_zero(self):
        rig = Rig(look=20, stand=30)
        rig.run(15)
        rig.away.active = True
        rig.run(5)
        rig.away.active = False
        rig.run(14)
        self.assertEqual(rig.notes, [])                    # (15 + 14 would have been 29 minutes of use)
        rig.run(6.5)                                       # 20 minutes since you were back
        self.assertEqual(rig.colors(), [SPEC["look"]["color"]])

    def test_no_input_for_five_minutes_does_not_count_and_is_a_break(self):
        rig = Rig(look=20)
        rig.run(15)
        rig.idle = 3 * MIN                                 # (less than 5 minutes without input: still use)
        rig.run(1)
        rig.idle = REST + 1                                # (5 minutes without input: away)
        rig.run(4)
        rig.idle = 0.0                                     # (back at the keyboard)
        rig.run(10)
        self.assertEqual(rig.notes, [])
        rig.run(10.5)
        self.assertEqual(len(rig.notes), 1)

    def test_a_look_that_comes_very_late_is_not_use(self):
        rig = Rig(look=20)
        rig.run(10)
        rig.t += 8 * MIN                                   # (the PC slept: no looks for 8 minutes)
        rig.r.tick(rig.t)
        rig.run(15)                                        # 10 + 15 would be 25 minutes of use
        self.assertEqual(rig.notes, [])
        rig.run(5.5)
        self.assertEqual(len(rig.notes), 1)

    def test_a_short_gap_between_two_looks_counts_for_nothing_and_resets_nothing(self):
        rig = Rig(look=20)
        rig.run(10)
        rig.t += 2 * MIN
        rig.r.tick(rig.t)
        rig.run(9)
        self.assertEqual(rig.notes, [])
        rig.run(1.2)
        self.assertEqual(len(rig.notes), 1)

    def test_a_kind_that_is_off_never_pulses_or_counts(self):
        rig = Rig(look=20, stand=None, water=None)
        rig.run(130)
        self.assertEqual({n[1] for n in rig.notes}, {SPEC["look"]["color"]})
        rig.setup(look=None)
        rig.notes.clear()
        rig.run(130)
        self.assertEqual(rig.notes, [])


class HeldBack(unittest.TestCase):
    """Each of these holds a reminder that is due; it shows once when it is over."""

    HOLDS = (("quiet hours", lambda rig, on: setattr(rig, "quiet", on)),
             ("the focus timer", lambda rig, on: setattr(rig.m.focus, "active", on)),
             ("the light show", lambda rig, on: setattr(rig, "show", on)),
             ("a full-screen game", lambda rig, on: setattr(rig, "screen", "game" if on else None)),
             ("a full-screen video", lambda rig, on: setattr(rig, "screen", "video" if on else None)),
             ("a call", lambda rig, on: setattr(rig, "call", on)))

    def test_it_waits_and_then_shows_once(self):
        for name, hold in self.HOLDS:
            with self.subTest(hold=name):
                rig = Rig(look=20)
                hold(rig, True)
                rig.run(75)                                # (three intervals fall in it)
                self.assertEqual(rig.notes, [], name)
                hold(rig, False)
                rig.run(0.5)
                self.assertEqual(len(rig.notes), 1, name)
                rig.run(10)                                # (no pile-up of the ones that were missed)
                self.assertEqual(len(rig.notes), 1, name)

    def test_the_count_starts_again_after_a_held_one_is_shown(self):
        rig = Rig(look=20)
        rig.quiet = True
        rig.run(25)
        rig.quiet = False
        rig.run(0.2)
        shown = rig.notes[0][0]
        rig.run(19)
        self.assertEqual(len(rig.notes), 1)
        rig.run(1.5)
        self.assertEqual(len(rig.notes), 2)
        self.assertGreaterEqual(rig.notes[1][0] - shown, 20 * MIN)

    def test_use_is_not_counted_while_a_reminder_waits(self):
        rig = Rig(look=20)
        rig.show = True
        rig.run(60)
        rig.show = False
        rig.run(0.2)
        self.assertEqual(len(rig.notes), 1)
        rig.notes.clear()
        rig.run(19)
        self.assertEqual(rig.notes, [])

    def test_a_held_reminder_is_dropped_by_a_break_of_five_minutes(self):
        rig = Rig(look=20)
        rig.call = True
        rig.run(25)
        rig.away.active = True
        rig.run(5.5)
        rig.away.active = False
        rig.call = False
        rig.run(5)
        self.assertEqual(rig.notes, [])

    def test_nothing_shows_while_you_are_away_and_it_comes_when_you_are_back(self):
        rig = Rig(look=20)
        rig.run(19.9)
        rig.away.active = True
        rig.run(2)                                         # (due now, but nobody looks)
        self.assertEqual(rig.notes, [])
        rig.away.active = False
        rig.run(0.5)
        self.assertEqual(len(rig.notes), 1)

    def test_a_check_that_fails_does_not_stop_the_reminders(self):
        rig = Rig(look=20)
        rig.r._call_check = mock.Mock(side_effect=OSError("registry"))
        rig.run(21)
        self.assertEqual(len(rig.notes), 1)


class InTurn(unittest.TestCase):
    def test_two_due_together_show_one_after_the_other_never_at_once(self):
        rig = Rig(look=30, stand=30, water=None)
        for _ in range(int(31 * MIN / 5)):
            before = len(rig.notes)
            rig.t += 5
            rig.r.tick(rig.t)
            self.assertLessEqual(len(rig.notes) - before, 1)
        self.assertEqual(rig.colors(), [SPEC["look"]["color"], SPEC["stand"]["color"]])
        self.assertGreaterEqual(rig.notes[1][0] - rig.notes[0][0], SPACING)
        self.assertLess(rig.notes[1][0] - rig.notes[0][0], SPACING + 6)

    def test_three_due_together_come_in_the_same_order_each_time(self):
        rig = Rig(look=30, stand=30, water=60)
        rig.run(61)
        first_three = rig.colors()[:3]
        self.assertEqual(first_three[:2], [SPEC["look"]["color"], SPEC["stand"]["color"]])
        self.assertEqual(len(rig.notes), 5)      # (look and stand at 30 and 60, the water at 60)
        self.assertEqual(rig.colors()[2:], [SPEC["look"]["color"], SPEC["stand"]["color"], SPEC["water"]["color"]])

    def test_held_ones_come_in_turn_when_the_hold_ends(self):
        rig = Rig(look=20, stand=30, water=60)
        rig.m.focus.active = True
        rig.run(65)
        self.assertEqual(rig.notes, [])
        rig.m.focus.active = False
        rig.run(1)
        self.assertEqual(rig.colors(), [SPEC[k]["color"] for k in KINDS])
        times = [n[0] for n in rig.notes]
        self.assertTrue(all(b - a >= SPACING for a, b in zip(times, times[1:])))

    def test_no_light_that_can_show_it_skips_it_and_counting_starts_again(self):
        rig = Rig(look=20)
        rig.refuse = ValueError("No light can show it now: they're off or left alone")
        rig.run(21)
        self.assertEqual(rig.notes, [])
        rig.refuse = None
        rig.run(10)
        self.assertEqual(rig.notes, [])                    # (not tried again until the next 20 minutes)
        rig.run(10.5)
        self.assertEqual(len(rig.notes), 1)

    def test_a_pulse_that_blows_up_does_not_kill_the_looking(self):
        rig = Rig(look=20)
        rig.refuse = RuntimeError("boom")
        with self.assertLogs("glowstage.reminders", level="ERROR"):
            rig.run(21)
        rig.refuse = None
        rig.run(20.5)
        self.assertEqual(len(rig.notes), 1)


class SettingsChangedLive(unittest.TestCase):
    def test_switching_a_kind_off_forgets_its_count(self):
        rig = Rig(look=20)
        rig.run(15)
        rig.setup(look=None)
        rig.setup(look=20)
        rig.run(10)
        self.assertEqual(rig.notes, [])                    # (counted from zero: 10 minutes, not 25)
        rig.run(10.5)
        self.assertEqual(len(rig.notes), 1)

    def test_switching_a_kind_off_while_it_waits_cancels_it(self):
        rig = Rig(look=20)
        rig.quiet = True
        rig.run(25)
        rig.setup(look=None)
        rig.quiet = False
        rig.run(5)
        self.assertEqual(rig.notes, [])

    def test_a_longer_interval_is_used_at_once(self):
        rig = Rig(look=20)
        rig.run(15)
        rig.setup(look=45)
        rig.run(25)                                        # (40 minutes of use: the old interval would have fired)
        self.assertEqual(rig.notes, [])
        rig.run(5.5)
        self.assertEqual(len(rig.notes), 1)

    def test_a_shorter_interval_is_used_at_once_on_what_was_counted(self):
        rig = Rig(look=45)
        rig.run(25)
        rig.setup(look=20)
        rig.run(0.2)
        self.assertEqual(len(rig.notes), 1)

    def test_a_kind_switched_on_later_counts_from_then(self):
        rig = Rig(look=20, stand=None)
        rig.run(50)
        rig.setup(look=20, stand=30)
        rig.notes.clear()
        rig.run(25)
        self.assertNotIn(SPEC["stand"]["color"], rig.colors())
        rig.run(6)
        self.assertIn(SPEC["stand"]["color"], rig.colors())

    def test_the_lights_it_pulses_are_the_ones_chosen(self):
        rig = Rig(look=20, lights="group:Desk")
        rig.run(21)
        self.assertEqual(rig.notes[0][2], ["a", "b"])
        rig.setup(look=20, lights="light:c")
        rig.notes.clear()
        rig.run(21)
        self.assertEqual(rig.notes[0][2], ["c"])
        rig.setup(look=20, lights="")
        rig.notes.clear()
        rig.run(21)
        self.assertIsNone(rig.notes[0][2])

    def test_a_group_that_is_gone_is_every_light(self):
        rig = Rig(look=20)
        rig.m.config["settings"][rm.SETTING] = {**clean(None), "lights": "group:Gone"}
        self.assertIsNone(rig.r.lights())


class Shutdown(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(look=20)
        self.rig.r._thread = None
        self.patch = mock.patch.object(rm, "POLL", 0.01)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.rig.r.stop()
        t = self.rig.r._thread
        if t is not None and hasattr(t, "join"):
            t.join(2)

    def test_there_is_a_thread_only_while_a_kind_is_on(self):
        r = self.rig.r
        self.assertIsNone(r._thread)
        r.start()
        thread = r._thread
        self.assertTrue(thread.is_alive())
        self.rig.setup(look=None)
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(r._thread)
        self.rig.setup(look=20)                            # (switched on again: a new thread)
        self.assertTrue(r._thread.is_alive())

    def test_no_thread_at_all_when_every_kind_is_off(self):
        self.rig.setup(look=None)
        self.rig.r.start()
        self.assertIsNone(self.rig.r._thread)

    def test_stop_ends_the_thread_and_nothing_starts_it_again(self):
        r = self.rig.r
        r.start()
        thread = r._thread
        r.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.rig.setup(look=20)
        r.start()
        self.assertFalse(r._thread is not None and r._thread.is_alive())

    def test_the_thread_keeps_going_when_a_step_fails(self):
        r = self.rig.r
        calls = []
        orig = r.tick

        def tick(now=None):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return orig(now)

        r.tick = tick
        with self.assertLogs("glowstage.reminders", level="ERROR"):
            r.start()
            deadline = threading.Event()
            for _ in range(200):
                if len(calls) >= 3:
                    break
                deadline.wait(0.01)
        self.assertGreaterEqual(len(calls), 3)


class TryIt(unittest.TestCase):
    def test_it_shows_the_pulse_now_whatever_holds_the_rest(self):
        rig = Rig(look=None)                               # (every kind off)
        rig.quiet = rig.call = rig.show = True
        for kind in KINDS:
            rig.r.try_now(kind)
        self.assertEqual(rig.colors(), [SPEC[k]["color"] for k in KINDS])
        self.assertEqual([n[3] for n in rig.notes], [SPEC[k]["rounds"] for k in KINDS])

    def test_it_does_not_touch_the_counting(self):
        rig = Rig(look=20)
        rig.run(15)
        rig.r.try_now("look")
        rig.notes.clear()
        rig.run(5.5)
        self.assertEqual(len(rig.notes), 1)

    def test_it_says_why_it_could_not(self):
        rig = Rig(look=20)
        rig.refuse = ValueError("No light can show it now: they're off or left alone")
        with self.assertRaisesRegex(ValueError, "No light"):
            rig.r.try_now("water")
        for bad in ("", "rest", None, 5, ["look"]):
            with self.subTest(kind=bad):
                with self.assertRaises(ValueError):
                    rig.r.try_now(bad)

    def test_it_uses_the_lights_chosen(self):
        rig = Rig(look=None, lights="group:Desk")
        rig.r.try_now("stand")
        self.assertEqual(rig.notes[0][2], ["a", "b"])


class TheSetting(unittest.TestCase):
    def test_everything_is_off_to_begin_with_and_the_defaults_match_the_file(self):
        d = DEFAULTS["settings"]["break_reminders"]
        self.assertEqual(clean(None), d)
        self.assertEqual(rm.DEFAULT, d)
        for kind in KINDS:
            self.assertFalse(d[kind]["on"])
            self.assertIn(d[kind]["every"], SPEC[kind]["choices"])
        self.assertEqual((d["look"]["every"], d["stand"]["every"], d["water"]["every"]), (20, 60, 60))

    def test_the_intervals_offered(self):
        self.assertEqual(SPEC["look"]["choices"], (20, 30, 45))
        self.assertEqual(SPEC["stand"]["choices"], (30, 45, 60, 90))
        self.assertEqual(SPEC["water"]["choices"], (60, 90, 120))

    def test_odd_settings_in_the_file_become_the_default(self):
        d = DEFAULTS["settings"]["break_reminders"]
        for raw in ("x", 5, [], {"look": 5}, {"look": {"every": 7}}, {"look": {"every": "20"}}, {"look": {"every": True}},
                    {"stand": {"on": "yes", "every": 61}}, {"water": {"every": 20}}, {"lights": 5}, {"lights": "x" * 500}):
            with self.subTest(raw=raw):
                got = clean(raw)
                self.assertEqual(set(got), set(d))
                for kind in KINDS:
                    self.assertFalse(got[kind]["on"])
                    self.assertIn(got[kind]["every"], SPEC[kind]["choices"])
                self.assertIsInstance(got["lights"], str)
        self.assertEqual(clean({"stand": {"on": True, "every": 90}})["stand"], {"on": True, "every": 90})

    def test_configure_saves_and_checks(self):
        rig = Rig(look=None)
        rig.r.configure(kind_on(30), kind_on(45), kind_on(120, False), "group:Desk")
        self.assertEqual(rig.m.config["settings"][rm.SETTING],
                         {"look": {"on": True, "every": 30}, "stand": {"on": True, "every": 45},
                          "water": {"on": False, "every": 120}, "lights": "group:Desk"})
        before = dict(rig.m.config["settings"][rm.SETTING])
        good = [kind_on(20), kind_on(60), kind_on(60)]
        bad = [(kind_on(25), good[1], good[2], ""), (good[0], kind_on(120), good[2], ""), (good[0], good[1], kind_on(45), ""),
               (kind_on("20"), good[1], good[2], ""), (kind_on(True), good[1], good[2], ""), (kind_on(None), good[1], good[2], ""),
               (None, good[1], good[2], ""), ("x", good[1], good[2], ""), ([], good[1], good[2], ""), ({}, good[1], good[2], ""),
               (good[0], good[1], good[2], "group:Nope"), (good[0], good[1], good[2], "light:zzz"), (good[0], good[1], good[2], "x")]
        for args in bad:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    rig.r.configure(*args)
        self.assertEqual(rig.m.config["settings"][rm.SETTING], before)

    def test_only_the_settings_are_saved(self):
        rig = Rig(look=20)
        rig.run(25)
        self.assertEqual(set(rig.m.config["settings"]), {rm.SETTING})
        self.assertEqual(set(rig.m.config["settings"][rm.SETTING]), {"look", "stand", "water", "lights"})

    def test_the_counting_starts_from_zero_in_a_new_instance(self):
        rig = Rig(look=20)
        rig.run(15)
        again = Reminders(rig.m, clock=lambda: rig.t, idle=lambda: 0.0, call_check=lambda: False, screen=lambda: None)
        again._thread = Alive()
        rig.notes.clear()
        for _ in range(int(10 * MIN / 5)):
            rig.t += 5
            again.tick(rig.t)
        self.assertEqual(rig.notes, [])                    # (a restarted app: 10 minutes, not 25)

    def test_describe_says_what_the_window_needs(self):
        rig = Rig(look=30, stand=None, water=None, lights="group:Desk")
        d = rig.r.describe()
        self.assertTrue(d["on"])
        self.assertEqual(d["lights"], "group:Desk")
        self.assertEqual(d["groups"], ["Desk"])
        self.assertEqual([k["key"] for k in d["kinds"]], list(KINDS))
        look = d["kinds"][0]
        self.assertEqual((look["on"], look["every"], look["choices"]), (True, 30, [20, 30, 45]))
        self.assertEqual(look["hint"], "Every 30 minutes at the PC: look at something far away for 20 seconds.")
        self.assertEqual(look["title"], "Look away")
        self.assertEqual(d["kinds"][1]["hint"], "Every 60 minutes at the PC: stand up and move around.")
        self.assertEqual(d["kinds"][2]["hint"], "Every 60 minutes at the PC: drink some water.")
        rig.setup(look=None)
        self.assertFalse(rig.r.describe()["on"])

    def test_the_colors_are_calm_distinct_and_not_red_or_green(self):
        from glowstage.colors import hex_to_rgb
        colors = [SPEC[k]["color"] for k in KINDS]
        self.assertEqual(len(set(colors)), 3)
        for c in colors:
            r, g, b = hex_to_rgb(c)
            self.assertFalse(r > 200 and g < 120, c)       # (nothing that says "stop")
        self.assertGreater(hex_to_rgb(SPEC["stand"]["color"])[0], hex_to_rgb(SPEC["stand"]["color"])[2])    # amber: warm
        self.assertGreater(hex_to_rgb(SPEC["water"]["color"])[2], hex_to_rgb(SPEC["water"]["color"])[0])    # sky blue: blue


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class WithTheRealManager(unittest.TestCase):
    """The parts the window and the app use: the manager's own Reminders, the settings file and the Api."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("lamp", "room"), ("case", "pc")):
            self.m._register(FakeLight(i, group))
        self.r = self.m.reminders
        self.r._thread = Alive()
        self.pulses = []
        self.m.attention.notify = lambda color, ids=None, rounds=1, now=None: self.pulses.append((color, ids, rounds)) or 1
        self.api = Api(SimpleNamespace(config=self.config, manager=self.m, hotkeys=Hotkeys(self.m),
                                       remote=mock.MagicMock(**{"describe.return_value": {}}),
                                       online=mock.MagicMock(**{"update.return_value": None, "donate_links.return_value": []}),
                                       updater=mock.MagicMock(**{"describe.return_value": {}}), update_result=""))

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def look(self, **over):
        return {"on": True, "every": 20, **over}

    def test_the_manager_has_it_and_a_fresh_file_has_it_off(self):
        self.assertIsInstance(self.r, Reminders)
        self.assertEqual(self.r.settings, DEFAULTS["settings"]["break_reminders"])
        self.assertFalse(self.r.active)
        self.assertEqual(self.config["settings"]["break_reminders"], DEFAULTS["settings"]["break_reminders"])

    def test_a_file_without_it_loads_with_the_default(self):
        self.config["settings"].pop("break_reminders", None)
        self.assertEqual(self.r.settings, DEFAULTS["settings"]["break_reminders"])
        self.assertFalse(self.r.describe()["on"])

    def test_the_manager_stops_it_with_the_app(self):
        self.r._thread = None
        with mock.patch.object(rm, "POLL", 0.01):
            self.api.set_break_reminders(self.look(), self.look(every=60), self.look(every=60, on=False), "")
            thread = self.r._thread
            self.assertTrue(thread.is_alive())
            self.m.stop()
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_the_window_saves_and_tries_through_the_api(self):
        r = self.api.set_break_reminders(self.look(every=30), self.look(every=90), self.look(every=60, on=False), "light:lamp")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.config["settings"]["break_reminders"],
                         {"look": {"on": True, "every": 30}, "stand": {"on": True, "every": 90},
                          "water": {"on": False, "every": 60}, "lights": "light:lamp"})
        state = self.api.get_state()["result"]
        self.assertEqual(state["breakReminders"]["lights"], "light:lamp")
        self.assertEqual(state["breakReminders"]["kinds"][0]["every"], 30)
        self.assertTrue(self.api.try_break_reminder("water")["ok"])
        self.assertEqual(self.pulses, [(SPEC["water"]["color"], ["lamp"], SPEC["water"]["rounds"])])

    def test_the_api_says_why_it_refuses(self):
        before = dict(self.config["settings"]["break_reminders"])
        for args in ((self.look(every=25), self.look(), self.look(), ""), (None, self.look(), self.look(), ""),
                     (self.look(), self.look(), self.look(every=30), ""), (self.look(), self.look(), self.look(), "group:Nope")):
            with self.subTest(args=args):
                r = self.api.set_break_reminders(*args)
                self.assertFalse(r["ok"])
                self.assertTrue(r["error"])
        self.assertEqual(self.config["settings"]["break_reminders"], before)
        r = self.api.try_break_reminder("rest")
        self.assertFalse(r["ok"])
        self.assertIn("Choose", r["error"])
        self.assertFalse(self.api.set_break_reminders(self.look())["ok"])                  # (a window a version behind)

    def test_set_setting_leaves_it_to_its_own_call(self):
        r = self.api.set_setting("break_reminders", {"look": {"on": True, "every": 20}})
        self.assertFalse(r["ok"])
        self.assertFalse(self.r.active)

    def test_a_manager_without_lights_shows_nothing_and_does_not_fail(self):
        self.m.attention.notify = mock.Mock(side_effect=ValueError("No light can show it now: they're off or left alone"))
        r = self.api.try_break_reminder("look")
        self.assertFalse(r["ok"])
        self.assertIn("No light", r["error"])


if __name__ == "__main__":
    unittest.main()
