"""Countdown, the kitchen timer in light (countdown.py): the timer itself on a clock of the test's own and a
stand-in for the pulse, and where you can use it: the manager, the window's calls, the tray, the F-keys, the
phone remote, the /do/countdown links and Ctrl+K (commands.js, run with Node). No real light, no network
beyond the remote's own loopback port, and no real wait: the test moves the clock by hand."""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import countdown as cd
from glowstage.api import Api
from glowstage.config import Config
from glowstage.countdown import COLOR, MAX_COUNTDOWNS, Countdown, clean_label, clean_minutes, clock_text
from glowstage.devices.base import Device
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager
from glowstage.remote import Remote
from glowstage.timerkeys import COUNTDOWN, SLEEP, WORK, TimerKeys
from glowstage.tray import Tray, tray_lines

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
T0 = 5_000.0                 # the clock's start (monotonic)
W0 = 1_700_000_000.0         # ... and the wall clock's


class Clock:
    """Monotonic and wall time, moved by hand. `asleep` seconds pass on the wall clock only (the PC slept and
    monotonic didn't count it); `set_wall` sets the wall clock without time passing."""

    def __init__(self):
        self.mono, self.wall = T0, W0

    def advance(self, seconds, asleep=0.0):
        self.mono += seconds
        self.wall += seconds + asleep

    def set_wall(self, delta):
        self.wall += delta


class FakeAttention:
    def __init__(self):
        self.calls = []
        self.error = None

    def notify(self, color, ids=None, rounds=1, now=None):
        self.calls.append((color, ids, rounds))
        if self.error is not None:
            raise self.error
        return 2


class FakeManager:
    def __init__(self):
        self.attention = FakeAttention()
        self.changes = 0

    def _changed(self):
        self.changes += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.m = FakeManager()
        self.c = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        self.c._thread = type("Alive", (), {"is_alive": lambda self: True})()      # (looked at by hand here)
        self.addCleanup(self.c.stop)

    def tick(self, seconds=0.0, asleep=0.0):
        self.clock.advance(seconds, asleep)
        return self.c.tick()

    def pulses(self):
        return len(self.m.attention.calls)

    def items(self):
        return (self.c.describe() or {"items": []})["items"]


class Starting(Base):
    def test_nothing_runs_to_begin_with(self):
        self.assertFalse(self.c.active)
        self.assertIsNone(self.c.describe())
        self.assertIsNone(self.c.closest())
        self.assertFalse(self.c.tick())

    def test_one_with_a_label(self):
        number = self.c.start(10, "Tea")
        self.assertTrue(self.c.active)
        (item,) = self.items()
        self.assertEqual((item["id"], item["label"], item["name"], item["minutes"], item["state"], item["left"]),
                         (number, "Tea", "Tea", 10, "running", 600))
        self.assertEqual(item["clock"], "10:00")
        self.assertEqual(item["text"], "Tea: 10:00 left")
        self.assertAlmostEqual(item["at"], W0 + 600, delta=1)
        self.assertEqual(self.m.changes, 1)

    def test_without_a_label_it_is_called_by_its_minutes(self):
        self.c.start(5)
        self.assertEqual(self.items()[0]["name"], "5 min")

    def test_it_counts_down(self):
        self.c.start(3)
        self.tick(61)
        self.assertEqual(self.items()[0]["left"], 119)
        self.assertEqual(self.items()[0]["clock"], "1:59")

    def test_the_lights_are_left_alone_while_it_runs(self):
        self.c.start(2, "Eggs")
        for _ in range(10):
            self.tick(10)
        self.assertEqual(self.m.attention.calls, [])
        self.assertEqual(self.items()[0]["state"], "running")

    def test_several_at_once_each_on_its_own_time(self):
        a, b, c = self.c.start(5, "Tea"), self.c.start(10, "Pizza"), self.c.start(30)
        self.assertEqual(len({a, b, c}), 3)
        self.assertEqual([i["label"] for i in self.items()], ["Tea", "Pizza", ""])
        self.tick(5 * 60)
        self.assertEqual([i["state"] for i in self.items()], ["ringing", "running", "running"])
        self.assertEqual(self.pulses(), 1)

    def test_three_is_the_most(self):
        for _ in range(MAX_COUNTDOWNS):
            self.c.start(5)
        with self.assertRaises(ValueError) as e:
            self.c.start(5)
        self.assertIn("3 countdowns", str(e.exception))
        self.assertEqual(len(self.items()), 3)

    def test_room_again_after_one_is_stopped(self):
        ids = [self.c.start(5) for _ in range(3)]
        self.assertTrue(self.c.cancel(ids[1]))
        self.c.start(7)
        self.assertEqual(len(self.items()), 3)

    def test_minutes_that_are_refused(self):
        for bad in (0, -1, 181, 10 ** 9, "x", "", "1e3", None, True, False, 1.5, float("nan"), float("inf"), [5], {"a": 1}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.c.start(bad)
        self.assertFalse(self.c.active)
        self.assertEqual(self.m.changes, 0)

    def test_minutes_that_are_fine(self):
        for good, expected in ((1, 1), (180, 180), ("10", 10), (" 7 ", 7), (12.0, 12)):
            self.assertEqual(clean_minutes(good), expected)

    def test_labels_that_are_refused(self):
        for bad in ("x" * 31, 5, ["Tea"], {"a": 1}, "Te\x00a", "bell\x07"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.c.start(10, bad)
        self.assertFalse(self.c.active)

    def test_labels_that_are_fine(self):
        self.assertEqual(clean_label("x" * 30), "x" * 30)
        self.assertEqual(clean_label("  Tea   time "), "Tea time")
        self.assertEqual(clean_label(None), "")
        self.assertEqual(clean_label(""), "")
        self.assertEqual(clean_label("Thé à la menthe"), "Thé à la menthe")

    def test_a_refused_start_changes_nothing(self):
        self.c.start(5, "Tea")
        before = self.c.describe()
        for args in ((0, "x"), (10, "y" * 40)):
            with self.assertRaises(ValueError):
                self.c.start(*args)
        self.assertEqual(self.c.describe()["items"], before["items"])

    def test_the_clock_text(self):
        self.assertEqual([clock_text(s) for s in (0, 0.2, 59, 60, 272, 3599, 3600, 3725)],
                         ["0:00", "0:01", "0:59", "1:00", "4:32", "59:59", "1:00:00", "1:02:05"])


class Ringing(Base):
    def test_not_before_its_time(self):
        self.c.start(3, "Tea")
        self.assertTrue(self.tick(179))
        self.assertEqual(self.pulses(), 0)
        self.assertFalse(self.c.ringing)

    def test_when_the_time_is_up_the_lights_pulse_orange_three_times(self):
        self.c.start(3, "Tea")
        changes = self.m.changes
        self.assertTrue(self.tick(180))
        self.assertEqual(self.m.attention.calls, [("#ff8a1f", None, 3)])
        self.assertEqual(COLOR, "#ff8a1f")
        self.assertTrue(self.c.ringing)
        (item,) = self.items()
        self.assertEqual((item["state"], item["left"], item["text"]), ("ringing", 0, "Tea is done"))
        self.assertEqual(self.m.changes, changes + 1)       # (the window and the tray are told)

    def test_it_pulses_again_every_30_seconds(self):
        self.c.start(1)
        self.tick(60)
        self.assertEqual(self.pulses(), 1)
        self.tick(29)
        self.assertEqual(self.pulses(), 1)
        self.tick(1)
        self.assertEqual(self.pulses(), 2)
        self.tick(30)
        self.assertEqual(self.pulses(), 3)
        for _ in range(29):         # (looking every second in between adds nothing)
            self.tick(1)
        self.assertEqual(self.pulses(), 3)
        self.tick(1)
        self.assertEqual(self.pulses(), 4)

    def test_done_ends_it_and_no_more_pulses_come(self):
        self.c.start(1, "Tea")
        self.tick(60)
        self.assertEqual(self.c.done(), 1)
        self.assertFalse(self.c.active)
        self.assertFalse(self.c.tick())
        self.tick(300)
        self.assertEqual(self.pulses(), 1)
        self.assertFalse(self.c.ringing)

    def test_done_leaves_the_ones_that_run(self):
        self.c.start(1, "Tea")
        self.c.start(20, "Laundry")
        self.tick(60)
        self.assertEqual(self.c.done(), 1)
        self.assertEqual([(i["label"], i["state"]) for i in self.items()], [("Laundry", "running")])
        self.assertEqual(self.c.done(), 0)

    def test_done_for_one_of_two_that_ring(self):
        a, b = self.c.start(1, "A"), self.c.start(1, "B")
        self.tick(60)
        self.assertEqual(self.pulses(), 1)       # (one pulse covers both)
        self.assertEqual(self.c.done(b), 1)
        self.assertEqual([i["label"] for i in self.items()], ["A"])
        self.assertEqual(self.c.done(a + 99), 0)
        self.assertEqual(self.c.done(a), 1)

    def test_done_does_not_stop_one_that_still_runs_by_its_number(self):
        n = self.c.start(10)
        self.assertEqual(self.c.done(n), 0)
        self.assertTrue(self.c.active)

    def test_it_is_over_after_ten_minutes(self):
        self.c.start(1, "Tea")
        self.tick(60)
        for _ in range(19):
            self.tick(30)
        self.assertEqual(self.pulses(), 20)       # (at 0, 30, ... 570 seconds)
        self.assertTrue(self.c.active)
        self.assertFalse(self.tick(30))           # (600 seconds: over, with no pulse of its own)
        self.assertFalse(self.c.active)
        self.assertEqual(self.pulses(), 20)
        self.assertIsNone(self.c.describe())

    def test_the_ten_minutes_count_from_when_it_began_to_ring(self):
        self.c.start(1, "A")
        self.tick(60)
        self.c.start(30, "B")
        self.tick(599)
        self.assertEqual([i["label"] for i in self.items()], ["A", "B"])
        self.tick(1)
        self.assertEqual([i["label"] for i in self.items()], ["B"])

    def test_a_light_that_cant_show_it_now_is_tried_again_at_the_next_pulse(self):
        self.m.attention.error = ValueError("No light can show it now: they're off or left alone")
        self.c.start(1)
        self.tick(60)
        self.assertTrue(self.c.ringing)               # (it still rings: the window says so)
        self.m.attention.error = None
        self.tick(30)
        self.assertEqual(self.pulses(), 2)
        self.assertTrue(self.c.ringing)

    def test_a_pulse_that_breaks_does_not_kill_the_timer(self):
        self.m.attention.error = RuntimeError("boom")
        self.c.start(1)
        with self.assertLogs("glowstage.countdown", "ERROR"):
            self.assertTrue(self.tick(60))
        self.m.attention.error = None
        self.tick(30)
        self.assertEqual(self.pulses(), 2)

    def test_quiet_hours_are_not_asked(self):
        """A countdown you set yourself shows at night too: the pulse is asked for whatever the quiet hours say."""
        self.m.quiet = mock.Mock(**{"holds.return_value": True, "active.return_value": True})
        self.c.start(1)
        self.tick(60)
        self.assertEqual(self.pulses(), 1)
        self.m.quiet.holds.assert_not_called()


class Stopping(Base):
    def test_cancel_one_that_runs(self):
        a, b = self.c.start(5, "A"), self.c.start(6, "B")
        self.assertTrue(self.c.cancel(a))
        self.assertEqual([i["label"] for i in self.items()], ["B"])
        self.tick(6 * 60)
        self.assertEqual(self.pulses(), 1)

    def test_cancel_one_that_rings(self):
        n = self.c.start(1)
        self.tick(60)
        self.assertTrue(self.c.cancel(n))
        self.assertFalse(self.c.active)

    def test_cancel_all(self):
        for m in (5, 6, 7):
            self.c.start(m)
        changes = self.m.changes
        self.assertTrue(self.c.cancel())
        self.assertFalse(self.c.active)
        self.assertEqual(self.m.changes, changes + 1)
        self.tick(600)
        self.assertEqual(self.pulses(), 0)

    def test_cancel_something_that_isnt_there(self):
        self.assertFalse(self.c.cancel())
        self.c.start(5)
        changes = self.m.changes
        self.assertFalse(self.c.cancel(999))
        self.assertTrue(self.c.active)
        self.assertEqual(self.m.changes, changes)

    def test_a_cancelled_one_does_not_come_back_with_the_next(self):
        a = self.c.start(5)
        self.c.cancel(a)
        b = self.c.start(5)
        self.assertNotEqual(a, b)


class TheClock(Base):
    def test_a_clock_set_back_changes_nothing(self):
        self.c.start(10)
        self.tick(60)
        self.clock.set_wall(-3600)
        self.tick(1)
        self.assertEqual(self.items()[0]["left"], 539)

    def test_a_clock_set_forward_a_little_changes_nothing(self):
        self.c.start(10)
        self.tick(60)
        self.clock.set_wall(20)
        self.tick(1)
        self.assertEqual(self.items()[0]["left"], 539)

    def test_a_pc_that_sleeps_through_the_end_rings_when_it_wakes(self):
        """Monotonic didn't count the sleep: the wall clock shows how long it was."""
        self.c.start(10, "Pizza")
        self.tick(60)
        self.tick(1, asleep=3600)
        self.assertTrue(self.c.ringing)
        self.assertEqual(self.pulses(), 1)

    def test_a_pc_that_sleeps_part_of_the_way_loses_that_time(self):
        self.c.start(30, "Laundry")
        self.tick(60)
        self.tick(1, asleep=600)
        self.assertEqual(self.items()[0]["left"], 30 * 60 - 61 - 600)
        self.assertFalse(self.c.ringing)

    def test_a_clock_that_counts_the_sleep_itself_is_not_counted_twice(self):
        self.c.start(30, "Laundry")
        self.tick(60)
        self.tick(3600 * 0 + 600)         # (monotonic and wall both moved 10 minutes: nothing to add)
        self.assertEqual(self.items()[0]["left"], 30 * 60 - 660)

    def test_it_does_not_ring_early_after_a_sleep_that_ended_before_the_time(self):
        self.c.start(60)
        self.tick(1, asleep=1800)
        self.assertFalse(self.c.ringing)
        self.assertEqual(self.items()[0]["left"], 3600 - 1 - 1800)

    def test_the_bar_of_the_f_keys_loses_the_sleep_too(self):
        """Half of 10 minutes slept away: the bar shows half, not a full bar that then empties in half the time."""
        self.c.start(10)
        self.tick(1, asleep=300)
        self.assertAlmostEqual(self.c.closest(), (600 - 1 - 300) / 600)

    def test_a_ringing_one_is_not_moved_by_a_sleep(self):
        self.c.start(1)
        self.tick(60)
        self.tick(5, asleep=100)
        self.assertEqual(self.items()[0]["state"], "ringing")


class ForTheFKeys(Base):
    def test_the_one_that_ends_first_and_how_much_is_left(self):
        self.c.start(30)
        self.c.start(10)
        self.assertEqual(self.c.closest(), 1.0)
        self.tick(300)
        self.assertAlmostEqual(self.c.closest(), 0.5)          # (the 10 minute one: half)
        self.tick(300)
        self.assertAlmostEqual(self.c.closest(), 1 - 600 / 1800)     # (it rings: the 30 minute one is the one that runs)

    def test_one_that_rings_has_no_bar(self):
        self.c.start(1)
        self.tick(60)
        self.assertIsNone(self.c.closest())


class Threads(unittest.TestCase):
    """The real thread, polling every few milliseconds on the test's clock."""

    def setUp(self):
        self.clock = Clock()
        self.m = FakeManager()
        self.rang = threading.Event()
        self.m.attention.notify = lambda *a, **k: self.rang.set() or 1
        self.c = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        patch = mock.patch.object(cd, "POLL", 0.01)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.c.stop)

    def test_no_thread_until_there_is_one(self):
        self.assertIsNone(self.c._thread)

    def test_the_thread_rings_it_and_ends_when_nothing_is_left(self):
        self.c.start(1, "Tea")
        thread = self.c._thread
        self.assertTrue(thread.is_alive())
        self.assertTrue(thread.daemon)
        self.clock.advance(60)
        self.assertTrue(self.rang.wait(3), "it didn't ring")
        self.c.done()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(self.c._thread)

    def test_cancelling_the_last_ends_the_thread(self):
        self.c.start(5)
        thread = self.c._thread
        self.c.cancel()
        thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_a_new_one_after_the_thread_ended_starts_another(self):
        self.c.start(5)
        first = self.c._thread
        self.c.cancel()
        first.join(3)
        self.c.start(5)
        self.assertIsNot(self.c._thread, first)
        self.assertTrue(self.c._thread.is_alive())

    def test_one_thread_for_several(self):
        self.c.start(5)
        thread = self.c._thread
        self.c.start(6)
        self.c.start(7)
        self.assertIs(self.c._thread, thread)

    def test_stop_ends_the_thread_and_refuses_new_ones(self):
        self.c.start(5)
        thread = self.c._thread
        self.c.stop()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(ValueError):
            self.c.start(5)
        self.assertFalse(self.rang.is_set())

    def test_starting_and_stopping_from_two_threads_at_once(self):
        failed = []

        def work():
            try:
                for _ in range(50):
                    try:
                        n = self.c.start(5)
                    except ValueError:
                        continue
                    self.c.cancel(n)
                    self.c.describe()
            except Exception as e:      # (anything but the refusals above)
                failed.append(e)
        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(failed, [])


class RealManager(unittest.TestCase):
    """The manager owns it, tells the window and the tray, and stops it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.clock = Clock()
        self.m.countdown = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        self.m.countdown._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.pulses = []
        self.m.attention.notify = lambda color, ids=None, rounds=1, now=None: self.pulses.append((color, ids, rounds)) or 1

    def tearDown(self):
        self.m.countdown.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def test_the_manager_has_it_and_stops_it(self):
        fresh = DeviceManager(Config(Path(self.tmp.name) / "other.json"))
        self.assertIsInstance(fresh.countdown, Countdown)
        fresh.countdown.start(5)
        thread = fresh.countdown._thread
        self.assertTrue(thread.is_alive())
        fresh.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_the_window_is_told_when_one_starts_rings_and_ends(self):
        told = []
        self.m.listeners.append(lambda: told.append(1))
        revision = self.m.revision
        n = self.m.countdown.start(1, "Tea")
        self.assertEqual((len(told), self.m.revision), (1, revision + 1))
        self.clock.advance(60)
        self.m.countdown.tick()
        self.assertEqual(len(told), 2)
        self.m.countdown.done(n)
        self.assertEqual(len(told), 3)

    def test_it_changes_nothing_in_the_lights(self):
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "brightness": 60, "mode": "color", "color": "#123456"})
        before, revision = self.m.states["desk"].to_dict(), self.m.can_undo()
        self.m.countdown.start(1)
        self.clock.advance(60)
        self.m.countdown.tick()
        self.assertEqual(self.m.states["desk"].to_dict(), before)
        self.assertEqual(self.m.can_undo(), revision)
        self.assertEqual(self.pulses, [(COLOR, None, 3)])

    def test_the_sleep_and_focus_timers_are_left_alone(self):
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True})
        self.m.sleep.start(30)
        self.m.countdown.start(5)
        self.assertTrue(self.m.sleep.active)
        self.m.focus.start(25, 5, 2, "")
        self.assertTrue(self.m.focus.active)
        self.assertTrue(self.m.countdown.active)
        self.m.focus.stop()
        self.m.sleep.stop()

    def test_the_tray_line(self):
        self.assertFalse([line for line in tray_lines(self.m) if "Countdown" in line])
        self.m.countdown.start(10, "Tea")
        line = next(line for line in tray_lines(self.m) if "Countdown" in line)
        self.assertTrue(line.startswith("Countdown Tea until "), line)
        self.clock.advance(600)
        self.m.countdown.tick()
        self.assertIn("Countdown Tea is done", tray_lines(self.m))

    def tray(self):
        tray = Tray.__new__(Tray)       # (without starting the icon)
        tray.app = SimpleNamespace(manager=self.m, config=self.config, show_window=lambda: None, show_window_soon=lambda: None)
        return tray

    def with_more(self):
        """The top level of the tray menu, then what is under More."""
        items = list(self.tray()._items())
        more = next(i for i in items if str(i.text) == "More")
        return items + list(more.submenu.items)

    def countdown_menu(self):
        timers = next(i for i in self.tray()._items() if str(i.text) == "Timers")
        return next(i for i in timers.submenu.items if str(i.text) == "Countdown")

    def test_the_tray_menu_starts_one(self):
        menu = self.countdown_menu()
        entries = list(menu.submenu.items)
        self.assertEqual([str(i.text) for i in entries], ["5 minutes", "10 minutes", "15 minutes", "30 minutes"])
        entries[1](None)
        (item,) = self.m.countdown.describe()["items"]
        self.assertEqual((item["minutes"], item["label"]), (10, ""))

    def test_the_tray_menu_stops_one_and_says_done_while_one_rings(self):
        self.m.countdown.start(1, "Tea & toast")
        self.m.countdown.start(20, "Laundry")
        texts = [str(i.text) for i in self.tray()._items()]
        self.assertTrue(texts[1].startswith("Stop Tea && toast (until "), texts)
        self.assertTrue(texts[2].startswith("Stop Laundry (until "), texts)
        self.clock.advance(60)
        self.m.countdown.tick()
        items = list(self.tray()._items())
        texts = [str(i.text) for i in items]
        self.assertEqual(texts[1], "Done with Tea && toast")     # (at the top level, right under "Open")
        next(i for i in items if str(i.text) == texts[1])(None)
        self.assertEqual([i["label"] for i in self.m.countdown.describe()["items"]], ["Laundry"])
        self.assertFalse([t for t in (str(i.text) for i in self.tray()._items()) if t.startswith("Done")])
        items = list(self.tray()._items())
        next(i for i in items if str(i.text).startswith("Stop Laundry"))(None)
        self.assertIsNone(self.m.countdown.describe())

    def test_the_tray_start_entries_are_greyed_out_when_three_run(self):
        menu = self.countdown_menu()
        for _ in range(3):
            self.m.countdown.start(5)
        self.assertFalse(any(i.enabled for i in list(menu.submenu.items)[:4]))
        self.assertTrue(menu.submenu.items[0].enabled is False)

    def test_the_tray_menu_is_rebuilt_when_one_rings(self):
        before = self.m.countdown.signature()
        self.m.countdown.start(1)
        mid = self.m.countdown.signature()
        self.clock.advance(60)
        self.m.countdown.tick()
        after = self.m.countdown.signature()
        self.assertEqual(len({before, mid, after}), 3)

    def test_a_restart_waits_for_it(self):
        from glowstage.app import App
        self.assertFalse(self.m.countdown.active)
        busy = App._busy_for_update(SimpleNamespace(manager=self.m))
        self.assertFalse(busy)
        self.m.countdown.start(5)
        self.assertTrue(App._busy_for_update(SimpleNamespace(manager=self.m)))


class FakeLight(Device):
    def __init__(self, dev_id):
        super().__init__(dev_id, dev_id)
        self.online = True

    def apply(self, state):
        pass


class OnTheFKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.clock = Clock()
        self.m.countdown = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        self.m.countdown._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.tk = TimerKeys(self.m, clock=lambda: 10_000.0)
        self.m.config["settings"]["timer_keys"] = True

    def tearDown(self):
        self.m.countdown.stop()
        self.tk.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def test_the_countdown_shows_in_its_orange(self):
        self.assertIsNone(self.tk.now_showing())
        self.m.countdown.start(10)
        self.clock.advance(300)
        color, left = self.tk.now_showing()
        self.assertEqual(color, COUNTDOWN)
        self.assertEqual(COUNTDOWN, (0xff, 0x8a, 0x1f))
        self.assertAlmostEqual(left, 0.5)

    def test_the_one_closest_to_its_end(self):
        self.m.countdown.start(30)
        self.m.countdown.start(10)
        self.clock.advance(540)
        self.assertAlmostEqual(self.tk.now_showing()[1], 60 / 600)

    def test_the_focus_timer_and_the_sleep_timer_come_first(self):
        self.m.countdown.start(10)
        self.m.sleep.started, self.m.sleep.until = 10_000.0, 10_000.0 + 1800
        self.assertEqual(self.tk.now_showing()[0], SLEEP)
        self.m.focus.phase, self.m.focus.work, self.m.focus.at = "work", 25, 10_000.0 + 1500
        self.assertEqual(self.tk.now_showing()[0], WORK)

    def test_off_when_the_setting_is_off(self):
        self.m.config["settings"]["timer_keys"] = False
        self.m.countdown.start(10)
        self.assertIsNone(self.tk.now_showing())

    def test_nothing_when_it_rings(self):
        self.m.attention.notify = lambda *a, **k: 1
        self.m.countdown.start(1)
        self.clock.advance(60)
        self.m.countdown.tick()
        self.assertIsNone(self.tk.now_showing())


class ThroughTheWindowsCalls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.clock = Clock()
        self.m.countdown = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        self.m.countdown._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.m.attention.notify = lambda *a, **k: 1
        self.api = Api(SimpleNamespace(config=self.config, manager=self.m, hotkeys=Hotkeys(self.m), remote=mock.MagicMock(**{"describe.return_value": {}}),
                                       online=mock.MagicMock(**{"update.return_value": None, "donate_links.return_value": []}),
                                       updater=mock.MagicMock(**{"describe.return_value": {}}), update_result=""))

    def tearDown(self):
        self.m.countdown.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def test_start_stop_and_done(self):
        r = self.api.start_countdown(10, "Tea")
        self.assertTrue(r["ok"])
        n = r["result"]["id"]
        self.assertTrue(self.api.start_countdown(1)["ok"])
        self.assertEqual(len(self.m.countdown.describe()["items"]), 2)
        self.assertTrue(self.api.stop_countdown(n)["ok"])
        self.assertEqual([i["minutes"] for i in self.m.countdown.describe()["items"]], [1])
        self.clock.advance(60)
        self.m.countdown.tick()
        self.assertTrue(self.m.countdown.ringing)
        self.assertTrue(self.api.done_countdown(None)["ok"])
        self.assertFalse(self.m.countdown.active)

    def test_stop_all(self):
        self.api.start_countdown(5)
        self.api.start_countdown(6)
        self.assertTrue(self.api.stop_countdown(None)["ok"])
        self.assertFalse(self.m.countdown.active)

    def test_what_is_refused_says_why(self):
        for args, words in (((0, ""), "between 1 and 180"), ((181, ""), "between 1 and 180"), (("x", ""), "between 1 and 180"),
                            ((10, "y" * 31), "30 characters")):
            r = self.api.start_countdown(*args)
            self.assertFalse(r["ok"])
            self.assertIn(words, r["error"])
        for _ in range(3):
            self.api.start_countdown(5)
        r = self.api.start_countdown(5)
        self.assertFalse(r["ok"])
        self.assertIn("3 countdowns", r["error"])

    def test_the_state_the_window_reads(self):
        self.assertIsNone(self.api.get_state()["result"]["countdown"])
        self.api.start_countdown(10, "Tea")
        state = self.api.get_state()["result"]["countdown"]
        self.assertEqual(state["max"], 3)
        self.assertEqual(state["choices"], [3, 5, 10, 15, 30])
        self.assertEqual((state["items"][0]["name"], state["items"][0]["state"], state["items"][0]["clock"]), ("Tea", "running", "10:00"))
        json.dumps(state)

    def test_the_window_calls_exist_with_these_names(self):
        for name in ("start_countdown", "stop_countdown", "done_countdown"):
            self.assertTrue(callable(getattr(Api, name)))
        js = (UI / "app.js").read_text(encoding="utf-8")
        for name in ("start_countdown", "stop_countdown", "done_countdown"):
            self.assertIn(f'"{name}"', js)


class RemoteBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i in ("desk", "lamp"):
            self.m._register(FakeLight(i))
        self.m.update(None, {"on": True, "brightness": 60})
        self.clock = Clock()
        self.m.countdown = Countdown(self.m, clock=lambda: self.clock.mono, wall=lambda: self.clock.wall)
        self.m.countdown._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.pulses = []
        self.m.attention.notify = lambda color, ids=None, rounds=1, now=None: self.pulses.append((color, ids, rounds)) or 1
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m.countdown.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def ring(self, seconds=60):
        self.clock.advance(seconds)
        self.m.countdown.tick()


class TheLinks(RemoteBase):
    def call(self, path):
        req = urllib.request.Request(f"{self.base}/do/{path}?k={self.key}")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_start_by_minutes(self):
        status, body = self.call("countdown/10")
        self.assertEqual((status, body), (200, {"ok": True, "action": "countdown/10"}))
        (item,) = self.m.countdown.describe()["items"]
        self.assertEqual((item["minutes"], item["label"]), (10, ""))

    def test_with_a_label(self):
        self.assertEqual(self.call("countdown/15/Pizza")[0], 200)
        self.assertEqual(self.call("countdown/5/Tea%20time")[0], 200)
        self.assertEqual([i["label"] for i in self.m.countdown.describe()["items"]], ["Pizza", "Tea time"])

    def test_done_ends_the_ones_that_ring(self):
        self.call("countdown/1")
        self.call("countdown/20")
        self.ring()
        self.assertEqual(self.call("countdown/done"), (200, {"ok": True, "action": "countdown/done"}))
        self.assertEqual([i["minutes"] for i in self.m.countdown.describe()["items"]], [20])

    def test_done_when_nothing_rings_is_fine(self):
        self.assertEqual(self.call("countdown/done")[0], 200)

    def test_bad_minutes(self):
        for path in ("countdown/0", "countdown/181", "countdown/9999", "countdown/soon", "countdown/-5", "countdown/1.5", "countdown/12345"):
            self.assertEqual(self.call(path)[0], 400, path)
        self.assertFalse(self.m.countdown.active)

    def test_a_bad_label(self):
        status, body = self.call("countdown/10/" + "x" * 31)
        self.assertEqual(status, 400)
        self.assertIn("30 characters", body["error"])
        self.assertFalse(self.m.countdown.active)

    def test_too_many_parts(self):
        self.assertEqual(self.call("countdown/10/Tea/extra")[0], 404)
        self.assertEqual(self.call("countdown")[0], 404)
        self.assertEqual(self.call("countdown/done/now")[0], 400)

    def test_the_fourth_is_refused(self):
        for _ in range(3):
            self.assertEqual(self.call("countdown/5")[0], 200)
        status, body = self.call("countdown/5")
        self.assertEqual(status, 409)
        self.assertIn("3 countdowns", body["error"])

    def test_it_needs_the_key(self):
        req = urllib.request.Request(f"{self.base}/do/countdown/10?k=wrong")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(e.exception.code, 403)
        self.assertFalse(self.m.countdown.active)

    def test_it_is_not_an_undo_step(self):
        steps = self.m.can_undo()
        self.call("countdown/10")
        self.assertEqual(self.m.can_undo(), steps)
        self.assertEqual([i["state"] for i in self.m.countdown.describe()["items"]], ["running"])
        self.assertEqual(self.pulses, [])


class OnThePhone(RemoteBase):
    def post(self, body):
        req = urllib.request.Request(f"{self.base}/api/do?k={self.key}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def state(self):
        with urllib.request.urlopen(f"{self.base}/api/state?k={self.key}", timeout=5) as r:
            return json.loads(r.read())

    def test_the_state_has_the_choices_and_nothing_running(self):
        c = self.state()["countdown"]
        self.assertEqual((c["items"], c["choices"], c["ringing"], c["full"]), ([], [3, 5, 10, 15, 30], False, False))

    def test_start_see_stop(self):
        status, body = self.post({"do": "countdown", "action": "start", "minutes": 10})
        self.assertEqual(status, 200)
        (item,) = body["state"]["countdown"]["items"]
        self.assertEqual((item["minutes"], item["state"], item["left"]), (10, "running", 600))
        status, body = self.post({"do": "countdown", "action": "stop", "id": item["id"]})
        self.assertEqual(body["state"]["countdown"]["items"], [])

    def test_with_a_label(self):
        status, body = self.post({"do": "countdown", "action": "start", "minutes": 5, "label": "Tea"})
        self.assertEqual(body["state"]["countdown"]["items"][0]["name"], "Tea")

    def test_it_rings_and_done(self):
        self.post({"do": "countdown", "action": "start", "minutes": 3})
        self.post({"do": "countdown", "action": "start", "minutes": 30})
        self.ring(180)
        c = self.state()["countdown"]
        self.assertTrue(c["ringing"])
        self.assertEqual([i["state"] for i in c["items"]], ["ringing", "running"])
        status, body = self.post({"do": "countdown", "action": "done"})
        self.assertEqual([i["minutes"] for i in body["state"]["countdown"]["items"]], [30])
        self.assertFalse(body["state"]["countdown"]["ringing"])

    def test_full(self):
        for _ in range(3):
            self.post({"do": "countdown", "action": "start", "minutes": 5})
        self.assertTrue(self.state()["countdown"]["full"])
        self.assertEqual(self.post({"do": "countdown", "action": "start", "minutes": 5})[0], 400)

    def test_what_is_refused(self):
        for body in ({"do": "countdown", "action": "explode"}, {"do": "countdown"},
                     {"do": "countdown", "action": "start"}, {"do": "countdown", "action": "start", "minutes": 0},
                     {"do": "countdown", "action": "start", "minutes": 181}, {"do": "countdown", "action": "start", "minutes": "x"},
                     {"do": "countdown", "action": "start", "minutes": 5, "label": "x" * 31},
                     {"do": "countdown", "action": "start", "minutes": 5, "label": ["a"]},
                     {"do": "countdown", "action": "stop", "id": "1"}, {"do": "countdown", "action": "stop", "id": True},
                     {"do": "countdown", "action": "done", "id": [1]}):
            status, answer = self.post(body)
            self.assertEqual(status, 400, body)
            self.assertFalse(answer["ok"])
        self.assertFalse(self.m.countdown.active)

    def test_the_page_has_what_it_needs(self):
        html = (UI / "phone.html").read_text(encoding="utf-8")
        for needle in ('id="countdown-list"', 'id="countdown-choices"', 'do: "countdown"', "renderCountdown"):
            self.assertIn(needle, html)


class WindowAndPreview(unittest.TestCase):
    def test_home_has_the_button_and_the_script_opens_it(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="countdown"', html)
        app = (UI / "app.js").read_text(encoding="utf-8")
        self.assertIn('$("#countdown").addEventListener("click", openCountdown)', app)
        for part in ("function openCountdown", "function tickCountdowns", "async function doneCountdown", "async function stopCountdown"):
            self.assertIn(part, app)

    def test_the_preview_fakes_it(self):
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        for needle in ("start_countdown", "stop_countdown", "done_countdown", "countdownState", "?countdown"):
            self.assertIn(needle, mock_js)

    def test_the_scripts_are_valid(self):
        if not shutil.which("node"):
            self.skipTest("needs Node on the PATH")
        for name in ("app.js", "mock.js", "commands.js"):
            out = subprocess.run(["node", "--check", str(UI / name)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(out.returncode, 0, f"{name}: {out.stderr}")


RUNNER = Path(__file__).parent / "commands_runner.js"
CTX = {"presets": ["Rainbow", "Focus", "Warm white"], "groups": [{"name": "Desk"}], "lights": [{"id": "kb", "name": "Keyboard", "group": "pc"}],
       "effects": [], "showOn": False, "focus": {"lastWork": 25, "lastRest": 5}}


def parse(inputs):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"ctx": CTX, "inputs": inputs}), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return {text: found for text, found in json.loads(out)}


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class CtrlK(unittest.TestCase):
    def check(self, table):
        got = parse(list(table))
        for text, expected in table.items():
            self.assertEqual([c["label"] for c in got[text]], expected, f"for {text!r}")

    def test_start(self):
        self.check({
            "countdown 10": ["Countdown: 10 minutes"],
            "countdown 10 tea": ["Countdown: Tea, 10 minutes"],
            "Countdown Pizza 15": ["Countdown: Pizza, 15 minutes"],
            "countdown 10min": ["Countdown: 10 minutes"],
            "countdown 1h": ["Countdown: 1 hour"],
            "countdown 1.5h laundry": ["Countdown: Laundry, 1 hour 30 minutes"],
            "countdown half an hour": ["Countdown: 30 minutes"],
            "start a countdown for 5 minutes": ["Countdown: 5 minutes"],
            "set a countdown of 3": ["Countdown: 3 minutes"],
            "countdown 180": ["Countdown: 3 hours"],
        })

    def test_the_action(self):
        got = parse(["countdown 10 tea", "countdown 10"])
        self.assertEqual(got["countdown 10 tea"][0]["action"], {"type": "countdown", "minutes": 10, "label": "Tea"})
        self.assertEqual(got["countdown 10"][0]["action"], {"type": "countdown", "minutes": 10, "label": ""})

    def test_what_is_not_a_countdown(self):
        self.check({
            "countdown": [],
            "countdown 0": [],
            "countdown 181": [],
            "countdown 2.5": [],
            "countdown 30 seconds": [],          # (not 30 minutes with a label "Seconds")
            "countdown 10 sec tea": [],
            "countdown tea": [],
            "countdown 10 a label that is much too long for it": [],
        })

    def test_stop_and_done(self):
        self.check({
            "stop countdown": ["Stop the countdown"],
            "stop the countdown": ["Stop the countdown"],
            "cancel countdown": ["Stop the countdown"],
            "countdown off": ["Stop the countdown"],
            "countdown done": ["Stop the countdown"],
            "done": ["Done: stop the countdown"],
            "Done": ["Done: stop the countdown"],
        })
        self.assertEqual(parse(["done"])["done"][0]["action"], {"type": "countdownStop"})

    def test_the_other_timers_still_read_as_they_did(self):
        self.check({"sleep 30": ["Sleep timer: 30 minutes"], "focus 25": ["Focus timer: 25 minutes"], "done with the desk": []})


if __name__ == "__main__":
    unittest.main()
