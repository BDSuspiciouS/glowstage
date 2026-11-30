"""Three small races and one crash, made deterministic with events (no sleeping and hoping):
two downloads at once, a start right after a stop, and a Rocket League message nested too deep."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from glowstage import wallpaper
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.rocket_league import StreamParser, _team
from glowstage.updater import Updater

WAIT = 5.0


class OneDownload(unittest.TestCase):
    def test_two_starts_at_once_download_once(self):
        runs = []
        finish = threading.Event()
        inside, release = threading.Event(), threading.Event()
        calls = []

        def on_change():
            calls.append(1)
            if len(calls) == 1:             # the first caller is between its check and its thread
                inside.set()
                release.wait(WAIT)

        def fake_run(*args):
            runs.append(args)
            finish.wait(WAIT)

        u = Updater(on_change, lambda show: None)
        with mock.patch.object(Updater, "_run", lambda self, *a: fake_run(*a)), \
                mock.patch.object(Updater, "_run_quiet", lambda self, *a: fake_run(*a)):
            first = threading.Thread(target=u.start, args=(False,))
            first.start()
            self.assertTrue(inside.wait(WAIT))
            second = threading.Thread(target=u.start_quiet)
            second.start()
            second.join(0.3)                # fixed: it waits for the first; before: it was through already
            release.set()
            first.join(WAIT)
            second.join(WAIT)
            try:
                self.assertEqual(len(runs), 1)
            finally:
                finish.set()
                u._thread.join(WAIT)


class Parser(unittest.TestCase):
    def test_a_message_nested_too_deep_is_junk_and_the_next_one_still_comes(self):
        deep = '{"Event":"Deep","Data":' + "[" * 100_000 + "]" * 100_000 + "}"
        good = json.dumps({"Event": "MatchEnded", "Data": {"WinnerTeamNum": 1}})
        p = StreamParser()
        with self.assertLogs("glowstage.rocket_league", "INFO") as logs:
            out = p.feed((deep + good + deep).encode())
        self.assertEqual(out, [("MatchEnded", {"WinnerTeamNum": 1})])
        self.assertEqual(p.dropped, 2)
        self.assertEqual(len(logs.records), 1)      # logged once

    def test_deep_json_inside_a_data_string_stays_a_string(self):
        deep = "[" * 100_000 + "]" * 100_000
        out = StreamParser().feed(json.dumps({"Event": "X", "Data": deep}).encode())
        self.assertEqual(out, [("X", deep)])

    def test_infinity_is_no_team(self):
        self.assertIsNone(_team(float("inf")))
        self.assertIsNone(_team(float("-inf")))
        self.assertIsNone(_team(float("nan")))
        self.assertEqual(_team(1), 1)


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.addCleanup(self.m._stop.set)
        for i, group in (("lamp", "room"), ("strip", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 40})
        for part in (self.m.sleep, self.m.wake):
            part._thread = type("Alive", (), {"is_alive": lambda self: True})()

    def stop_then_start_while_the_loop_ends(self, feature, start):
        """The loop is inside the tick that tells it "over" (not holding the lock), you stop and
        start again, then the loop gets to leave. The feature must still be running afterwards."""
        in_tick, leave, again = threading.Event(), threading.Event(), threading.Event()
        count = []

        def tick(now):
            count.append(1)
            if len(count) == 1:
                in_tick.set()
                leave.wait(WAIT)
                return False                # (the stop made it say so)
            again.set()                     # the loop went round: it is running
            return True

        feature.tick = tick
        with mock.patch("glowstage.cycle.POLL", 0.01), mock.patch("glowstage.wallpaper.POLL", 0.01):
            start()                         # a real loop thread; its first tick waits in `tick`
            self.assertTrue(in_tick.wait(WAIT))
            first = feature._thread
            feature.cancel()
            start()                         # the old loop is still alive here
            leave.set()
            ran_again = again.wait(WAIT)
            feature.stop()
            first.join(WAIT)
        self.assertTrue(ran_again)
        self.assertTrue(feature.active)

    def test_presets_in_turn_start_right_after_a_stop(self):
        c = self.m.cycle
        names = ["Cozy", "Reading"]
        with mock.patch.object(self.m, "preset_names", lambda: names), \
                mock.patch.object(self.m, "apply_preset", lambda n: None):
            self.stop_then_start_while_the_loop_ends(c, lambda: c.start(names, 10, False, now=1_000_000.0))

    def test_following_the_wallpaper_start_right_after_a_stop(self):
        w = self.m.wallpaper
        with mock.patch.object(wallpaper, "stamp", lambda: ("same",)):
            self.stop_then_start_while_the_loop_ends(w, lambda: w.start(now=1_000_000.0))


if __name__ == "__main__":
    unittest.main()
