"""Fixes from a review of the idle dim, the schedule skip and the drop count:
- closing Glowstage while the lights are dimmed gives them their own look back (a ceiling is only in memory, so a network
  light would stay dim), and a look that was under way can't dim after that;
- the window, the tray and the phone are told about a dim and its end after the manager's lock is let go;
- two threads marking one light offline at the same moment count one drop;
- "Skip the next one" in What's switched on isn't offered for a wake-up that has begun (it would skip tomorrow's).
Fake lights and fixed times only: no real light, no OpenRGB, Razer, SteelSeries or network, and no real clock."""

import datetime
import tempfile
import threading
import time
import unittest
from pathlib import Path

from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview
from tests.test_idle_dim import MIN, Rig


class ClosingWhileDimmed(Rig):
    def test_closing_gives_the_lights_their_own_look_back(self):
        self.dim()
        self.assertEqual((self.fan.cap, self.keys.cap), (20, 12))
        self.d.stop()
        self.settle()
        self.assertIsNone(self.fan.cap)
        self.assertIsNone(self.keys.cap)
        self.assertFalse(self.d.active)
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (100, 60))      # (sent again, not just forgotten)

    def test_a_look_under_way_does_not_dim_again_after_closing(self):
        self.d.stop()
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.assertEqual({d.cap for d in (self.fan, self.keys, self.lamp)}, {None})

    def test_closing_with_nothing_dimmed_changes_nothing(self):
        self.d.stop()
        self.assertFalse(self.d.active)
        self.assertEqual(self.log(), [])         # (no "Back at their own brightness" for a dim that never was)


class TellingTheRest(Rig):
    def test_listeners_are_told_without_the_manager_lock_held(self):
        held, told = [], []

        def listener():
            held.append(self.m.lock._is_owned())
            told.append(self.d.active)
        self.m.listeners.append(listener)
        self.look(10 * MIN)
        self.assertEqual(told, [True])           # (the dim started, and the rest was told)
        self.look(0)
        self.assertEqual(told, [True, False])    # (and when it ended)
        self.assertEqual(held, [False, False])


class Racing(Device):
    """A light whose "was it online" read takes a moment: another thread gets in between the read and the write."""
    _answers = False

    @property
    def _online(self):
        value = self._answers
        time.sleep(0.05)
        return value

    @_online.setter
    def _online(self, value):
        self._answers = value


class OneDropForOneChange(unittest.TestCase):
    def test_two_threads_marking_a_light_offline_count_one_drop(self):
        light = Racing("racer", "racer")
        drops = []
        light.on_drop = drops.append
        light.online = True
        gate = threading.Barrier(2)

        def mark():
            gate.wait()
            light.online = False
        threads = [threading.Thread(target=mark) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(len(drops), 1)
        self.assertFalse(light.online)

    def test_the_callback_runs_outside_the_lock(self):
        light = Racing("racer", "racer")
        light.online = True
        other = []
        light.on_drop = lambda dev: other.append(self.other_thread_can_mark(dev))
        light.online = False
        self.assertEqual(other, [True])

    @staticmethod
    def other_thread_can_mark(dev):
        done = []
        t = threading.Thread(target=lambda: (setattr(dev, "online", False), done.append(True)))
        t.start()
        t.join(2)
        return bool(done)


class SkipOfferedOnlyForWhatCanBeSkipped(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m.config.data["schedules"] = [{"time": "07:00", "days": list(range(7)), "action": "wake:30", "enabled": True}]

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def schedules(self, now):
        return [i for i in automatic_overview(self.m, now) if i["id"] == "schedules"][0]

    def test_a_wake_up_that_has_not_begun_can_be_skipped(self):
        got = self.schedules(datetime.datetime(2026, 11, 30, 6, 0, 0))
        self.assertEqual(got["skip"]["label"], "Wake-up at 07:00")

    def test_a_wake_up_that_has_begun_is_next_but_has_no_skip_button(self):
        got = self.schedules(datetime.datetime(2026, 11, 30, 6, 45, 0))
        self.assertIn("Next: Wake-up at 07:00.", got["detail"])
        self.assertNotIn("skip", got)

    def test_when_the_next_one_is_skipped_the_one_after_has_no_button_that_would_do_nothing(self):
        self.m.skip_next_schedule(0, dict(self.m.config.data["schedules"][0]), datetime.datetime(2026, 11, 30, 5, 0, 0))
        got = self.schedules(datetime.datetime(2026, 11, 30, 5, 0, 0))
        self.assertIn("Skipping", got["detail"])
        self.assertNotIn("skip", got)


if __name__ == "__main__":
    unittest.main()
