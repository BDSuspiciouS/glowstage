"""The window's black box (webfix.watch) also asks Windows whether the window's own thread answers: once a
window of Glowstage stayed frozen ("Not responding") while the page inside it still answered, and nothing was
written. Now hang.log gets where every thread is, and a window that stays frozen makes Glowstage start again
(App._window_stuck), at most a few times in half an hour."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import app as app_module
from glowstage import webfix


class Page:
    def evaluate_js(self, script):
        return 1


def run_watch(hung, seconds=0.6, on_stuck=None):
    stop = threading.Event()
    t = threading.Thread(target=webfix.watch, args=(Page(), stop, on_stuck), kwargs={"hung": hung, "every": 0.01}, daemon=True)
    t.start()
    time.sleep(seconds)
    stop.set()
    t.join(2)


class Watch(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        for name, value in (("APP_DIR", self.dir), ("HANG_AFTER", 0.05), ("STUCK_AFTER", 0.2)):
            p = mock.patch.object(webfix, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_window_windows_calls_hung_is_written_down_and_started_again_once(self):
        calls = []
        with self.assertLogs("glowstage.webfix", "WARNING") as logs:
            run_watch(lambda: True, on_stuck=lambda: calls.append(1))
        self.assertEqual(calls, [1])                                   # (once, however long it stays frozen)
        text = (self.dir / "hang.log").read_text(encoding="utf-8")
        self.assertIn("the window hasn't answered Windows for", text)
        self.assertIn("Thread", text)                                  # (where every thread was)
        self.assertTrue(any("frozen for" in line for line in logs.output))

    def test_a_window_that_answers_is_left_alone(self):
        calls = []
        run_watch(lambda: False, on_stuck=lambda: calls.append(1))
        self.assertEqual(calls, [])
        self.assertFalse((self.dir / "hang.log").exists())

    def test_a_short_freeze_that_ends_starts_nothing(self):
        # (frozen for 0.1 s, then fine: shorter than STUCK_AFTER, and the clock starts again at the next freeze)
        t0 = time.monotonic()
        calls = []
        run_watch(lambda: (time.monotonic() - t0) % 0.3 < 0.1, seconds=0.9, on_stuck=lambda: calls.append(1))
        self.assertEqual(calls, [])

    def test_a_failing_restart_doesnt_end_the_watch(self):
        def boom():
            raise RuntimeError("no")
        with self.assertLogs("glowstage.webfix", "ERROR"):
            run_watch(lambda: True, on_stuck=boom)

    def test_windows_says_no_window_of_these_tests_is_hung(self):
        self.assertFalse(webfix.our_window_hung())


class StartingAgain(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_at_most_three_times_in_half_an_hour(self):
        allowed = [app_module.may_restart_after_freeze(self.dir, now=1000.0 + i) for i in range(4)]
        self.assertEqual(allowed, [True, True, True, False])
        self.assertTrue(app_module.may_restart_after_freeze(self.dir, now=1000.0 + app_module.FREEZE_WINDOW + 5))

    def test_a_broken_note_doesnt_stop_it(self):
        (self.dir / "frozen-restarts.json").write_text("{nonsense", encoding="utf-8")
        self.assertTrue(app_module.may_restart_after_freeze(self.dir, now=5.0))
        self.assertEqual(json.loads((self.dir / "frozen-restarts.json").read_text(encoding="utf-8")), [5.0])

    def stuck(self, allowed=True):
        saved = []
        fake = SimpleNamespace(config=SimpleNamespace(save_now=lambda: saved.append(1)))
        with mock.patch.object(app_module, "may_restart_after_freeze", return_value=allowed), \
                mock.patch.object(app_module.subprocess, "Popen") as popen, \
                mock.patch.object(app_module.os, "_exit") as exit_, \
                mock.patch.object(app_module.logging, "shutdown"):
            app_module.App._window_stuck(fake)
        return saved, popen, exit_

    def test_a_frozen_window_saves_starts_a_new_copy_with_its_window_and_ends_this_one(self):
        saved, popen, exit_ = self.stuck()
        self.assertEqual(saved, [1])
        args = popen.call_args.args[0]
        self.assertIn("--after", args)
        self.assertNotIn("--minimized", args)                          # (the user was looking at it: the window comes back)
        exit_.assert_called_once_with(0)                               # (not the crash code: the service mustn't start one too)

    def test_too_many_freezes_leave_it_alone(self):
        saved, popen, exit_ = self.stuck(allowed=False)
        self.assertEqual(saved, [])
        popen.assert_not_called()
        exit_.assert_not_called()


if __name__ == "__main__":
    unittest.main()
