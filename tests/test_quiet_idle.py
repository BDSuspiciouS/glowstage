"""A quiet idle: while nothing happens (plain colors, every feature off) the app's threads sleep instead of
waking every second or thirty times a second, and they still react at once when something does happen."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import automations, commandline, engine
from glowstage.config import Config
from glowstage.devices.razer_chroma import RazerChroma
from glowstage.manager import DeviceManager, DeviceWorker
from glowstage.mqtt import HomeAssistant
from glowstage.state import LightState
from tests import test_lock_keys as lk


def wait_for(check, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


class Recording(threading.Event):
    """An Event that writes down how long each wait was asked to last (None: for good)."""

    def __init__(self):
        super().__init__()
        self.asked = []

    def wait(self, timeout=None):
        self.asked.append(timeout)
        return super().wait(timeout)


class RecordingNap(automations.Nap):
    """The automations' stop flag, writing down how long each wait was asked to last."""

    def __init__(self):
        super().__init__()
        self.asked = []

    def wait(self, timeout=None):
        self.asked.append(timeout)
        return super().wait(timeout)


class Manager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)

    def tearDown(self):
        self.m._stop.set()
        self.m.engine.stop()
        self.m.automations.stop()
        self.tmp.cleanup()


class EngineSleeps(Manager):
    def setUp(self):
        super().setUp()
        self.kb = lk.Keyboard("kb", "wled", 5)
        self.m._register(self.kb)
        self.kb.streaming = True
        self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff8800"})
        self.frames = []
        real = self.m.engine._frame
        self.m.engine._frame = lambda now: (self.frames.append(now), real(now))[1]

    def test_no_look_means_few_wakeups(self):
        self.m.engine.start()
        time.sleep(1.5)
        # (it drew thirty frames a second before, with nothing to draw)
        self.assertLessEqual(len(self.frames), 10)

    def test_a_look_that_starts_is_drawn_at_once(self):
        with mock.patch.object(engine, "IDLE_CHECK", 30.0):    # (so only the wake-up can be what makes it quick)
            self.m.engine.start()
            self.assertTrue(wait_for(lambda: self.frames))
            time.sleep(0.2)
            seen = len(self.kb.frames)
            self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
            at = time.monotonic()
            self.m._changed()
            self.assertTrue(wait_for(lambda: len(self.kb.frames) > seen, 10.0))
            self.assertLess(time.monotonic() - at, 5.0)            # (the idle check is 30 seconds: only the wake-up is quick)

    def test_a_look_that_is_on_keeps_its_pace(self):
        self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.m.engine.start()
        time.sleep(1.0)
        self.assertGreaterEqual(len(self.kb.frames), 15)

    def test_the_look_ending_puts_it_to_sleep_again(self):
        self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.m.engine.start()
        self.assertTrue(wait_for(lambda: self.kb.frames))
        self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff8800"})
        time.sleep(0.2)
        before = len(self.frames)
        time.sleep(1.0)
        self.assertLessEqual(len(self.frames) - before, 8)

    def test_a_light_that_finishes_applying_wakes_the_engine(self):
        woken = []
        worker = DeviceWorker(self.kb, lambda d, e: self.fail(e), on_applied=lambda: woken.append(1))
        worker.submit(LightState.from_dict({"on": True, "mode": "color", "color": "#112233"}))
        self.assertTrue(wait_for(lambda: woken))
        self.assertIs(self.m.workers["kb"].on_applied.__self__, self.m.engine)    # (the manager's own workers do it too)


class MqttSleeps(Manager):
    def test_off_the_pump_sleeps_until_something_changes(self):
        ha = HomeAssistant(self.m, self.config, pc="testpc", coalesce=0.01)    # (switched off: no connection)
        ha._kick = Recording()
        ha.start()
        try:
            self.assertTrue(wait_for(lambda: ha._kick.asked))
            ha._kick.set()                                  # (a change)
            self.assertTrue(wait_for(lambda: len(ha._kick.asked) >= 2))
            # (it asked for 5 seconds again and again: twelve wake-ups a minute for nothing)
            self.assertEqual(ha._kick.asked, [None, None])
        finally:
            ha.stop()


class AutomationsSleep(Manager):
    def setUp(self):
        super().setUp()
        self.a = self.m.automations
        self.a._stop = RecordingNap()
        self.looks = []
        real = self.a.rules
        self.a.rules = lambda: (self.looks.append(1), real())[1]
        patches = [mock.patch.object(automations, "full_screen", lambda: (None,)),
                   mock.patch.object(automations, "open_exes", lambda: set())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_every_rule_off_it_naps_long(self):
        self.a.start()
        self.assertTrue(wait_for(lambda: len(self.a._stop.asked) >= 2))
        self.assertEqual(self.a._stop.asked[:2], [1.0, automations.IDLE_POLL])

    def test_a_changed_setting_makes_it_look_at_once(self):
        self.a.start()
        self.assertTrue(wait_for(lambda: len(self.a._stop.asked) >= 2))
        looked = len(self.looks)
        self.config["settings"]["auto_game"] = "screen"
        at = time.monotonic()
        self.config.save_soon()
        self.assertTrue(wait_for(lambda: len(self.looks) > looked, 1.0))
        self.assertLess(time.monotonic() - at, 0.5)
        self.assertTrue(wait_for(lambda: len(self.a._stop.asked) >= 3))
        self.assertEqual(self.a._stop.asked[-1], 1.0)       # (a rule is on: the one-second pace stays)

    def test_with_a_rule_on_a_save_does_not_speed_it_up(self):
        self.config["settings"]["auto_game"] = "screen"
        self.a.start()
        self.assertTrue(wait_for(lambda: len(self.a._stop.asked) >= 2))
        looked = len(self.looks)
        for _ in range(5):
            self.config.save_soon()
        time.sleep(0.3)
        self.assertEqual(len(self.looks), looked)           # (the counts and settle times are made of one look a second)


class ConfigWatchers(unittest.TestCase):
    def test_a_save_tells_the_watchers_and_one_that_fails_is_no_harm(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(Path(tmp) / "config.json")
            told = []
            config.watchers.extend([lambda: 1 / 0, lambda: told.append(1)])
            with self.assertLogs("glowstage.config", "ERROR"):
                config.save_soon()
            config.save_now()
            self.assertEqual(told, [1])


class CommandsSleep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.box = commandline.CommandBox(Path(self.tmp.name) / "box", f"Glowstage.Test.Quiet{time.time_ns()}")
        self.waits = []
        real = commandline.winutil.wait_event
        self.patch = mock.patch.object(commandline.winutil, "wait_event",
                                       lambda handle, ms: (self.waits.append(ms), real(handle, ms))[1])
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.box.stop()
        self.tmp.cleanup()

    def test_with_nothing_waiting_it_does_not_look_twice_a_second(self):
        self.box.serve(lambda c: None)
        self.assertTrue(wait_for(lambda: self.waits))
        self.assertEqual(self.waits[0], commandline.IDLE_MS)
        self.assertGreaterEqual(commandline.IDLE_MS, 5000)

    def test_a_command_still_arrives_at_once_and_stopping_is_quick(self):
        got = []
        self.box.serve(got.append)
        self.assertTrue(wait_for(lambda: self.waits))
        sender = commandline.CommandBox(self.box.folder, self.box.event_name)
        at = time.monotonic()
        sender.send(commandline.Command(brightness=40))
        self.assertTrue(wait_for(lambda: got, 10.0))
        self.assertLess(time.monotonic() - at, 2.0)         # (it sleeps five seconds: only the event is quick)
        at = time.monotonic()
        self.box.stop()
        self.assertLess(time.monotonic() - at, 2.0)        # (it sleeps five seconds: stop() wakes it)


class RazerWritersWait(unittest.TestCase):
    @staticmethod
    def writers():
        return [t for t in threading.enumerate() if t.name.startswith("writer:razer:")]

    def test_a_type_that_is_never_offered_has_no_thread(self):
        before = len(self.writers())
        provider = RazerChroma({"on": False})
        self.assertEqual(len(self.writers()), before)      # (it was one thread for each of the six types, doing nothing)
        light = provider._made["keyboard"]
        light.show_color((10, 20, 30), LightState())
        self.assertTrue(wait_for(lambda: len(self.writers()) == before + 1))
        light.close()
        self.assertTrue(wait_for(lambda: len(self.writers()) == before))

    def test_closed_before_a_frame_it_never_starts(self):
        before = len(self.writers())
        light = RazerChroma({"on": False})._made["mouse"]
        light.close()
        light.show_color((1, 2, 3), LightState())
        time.sleep(0.1)
        self.assertEqual(len(self.writers()), before)


if __name__ == "__main__":
    unittest.main()
