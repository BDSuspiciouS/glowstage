"""Glowstage says on Home when it started again by itself (a frozen window, a crash). The copy that starts the new one
passes `--restarted=<frozen|crash>@<time>` (the app's own watchdog, and Glowstage Service after a crash code or after a
frozen app went silent); the new copy reads it once, Home shows one quiet note with Report a problem and Dismiss, and it
is gone after Dismiss and at the next normal start. Everything is faked: no process, service or window. The note's code is
cut out of glowstage/ui/app.js and run with Node (tests/started_again_runner.js)."""

import json
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module
from glowstage import app as app_module
from glowstage import commandline, restarted
from glowstage.service import Watchdog

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "started_again_runner.js"
NOW = 1_800_000_000.0


class Parsing(unittest.TestCase):
    def test_the_argument_has_the_kind_and_the_time_in_one_word(self):
        self.assertEqual(restarted.argument("frozen", 1_800_000_123.9), "--restarted=frozen@1800000123")
        self.assertEqual(restarted.argument("crash", 5), "--restarted=crash@5")

    def test_good_values(self):
        for kind in ("frozen", "crash"):
            got = restarted.parse(["--minimized", f"--restarted={kind}@1799999000", "--autostart"], now=NOW)
            self.assertEqual(got, {"kind": kind, "at": 1_799_999_000})

    def test_a_good_kind_without_a_time_shows_without_a_time(self):
        self.assertEqual(restarted.parse(["--restarted=crash"], now=NOW), {"kind": "crash", "at": None})
        self.assertEqual(restarted.parse(["--restarted", "frozen"], now=NOW), {"kind": "frozen", "at": None})

    def test_a_bad_time_is_left_out_and_the_kind_stays(self):
        for bad in ("abc", "-5", "0", "12.5", "", "99999999999999999999", str(int(NOW) + 100_000)):
            self.assertEqual(restarted.parse([f"--restarted=frozen@{bad}"], now=NOW), {"kind": "frozen", "at": None}, bad)

    def test_unknown_or_missing_values_are_not_a_restart(self):
        for argv in ([], ["--minimized"], ["--restarted"], ["--restarted="], ["--restarted=lunch@1799999000"],
                     ["--restarted=@1799999000"], ["--restarted", "--minimized"], ["--restarted", "nonsense"],
                     ["restarted=frozen"], ["--restartedfrozen"], ["--restarted-frozen"]):
            self.assertIsNone(restarted.parse(argv, now=NOW), argv)

    def test_the_old_bare_option_is_ignored_safely(self):
        self.assertIsNone(restarted.parse(["--minimized", "--restarted"], now=NOW))

    def test_the_light_commands_skip_it(self):
        got = commandline.parse(["--restarted=crash@1799999000", "--minimized"])
        self.assertEqual((got.asked, got.problems), (False, []))
        got = commandline.parse(["--restarted", "frozen", "--off"])
        self.assertTrue(got.asked)
        self.assertEqual(got.problems, [])


class Starts(unittest.TestCase):
    """The three ways Glowstage starts again by itself, and what each passes."""

    def test_the_apps_own_watchdog_says_frozen(self):
        fake = SimpleNamespace(config=SimpleNamespace(save_now=lambda: None))
        with mock.patch.object(app_module, "may_restart_after_freeze", return_value=True), \
                mock.patch.object(app_module.subprocess, "Popen") as popen, \
                mock.patch.object(app_module.os, "_exit"), mock.patch.object(app_module.logging, "shutdown"), \
                mock.patch.object(restarted.time, "time", return_value=NOW + 0.5):
            app_module.App._window_stuck(fake)
        args = popen.call_args.args[0]
        self.assertIn("--restarted=frozen@1800000000", args)
        self.assertIn("--after", args)
        self.assertEqual(restarted.parse(args[1:], now=NOW), {"kind": "frozen", "at": 1_800_000_000})

    def test_the_service_after_a_crash_says_crash_and_keeps_its_own_args(self):
        started = []
        wd = Watchdog(lambda s, a: started.append((s, list(a))) or 5, wait=lambda pid, cancel: 0xC0000005,
                      session_active=lambda s: True, delay=0, clock=lambda: NOW + 0.7)
        cancel = threading.Event()
        wd._watched[10] = (4, cancel)
        wd._run(10, 4, cancel)
        self.assertEqual(started, [(4, ["--minimized", "--restarted=crash@1800000000"])])

    def test_the_service_after_a_silent_app_says_frozen(self):
        started, clock = [], [1000.0]
        wd = Watchdog(lambda s, a: started.append((s, list(a))) or 5, wait=lambda pid, cancel: cancel.wait(30) and None,
                      session_active=lambda s: True, now=lambda: clock[0], delay=0, end=lambda pid, same: "ended",
                      clock=lambda: NOW + 0.7)
        self.addCleanup(wd.stop)
        wd.watch(10, 4, 60.0, r"C:\Program Files\Glowstage\Glowstage.exe", 555)
        clock[0] += 400
        with self.assertLogs("glowstage.service"):
            self.assertEqual(wd.check(), [10])
        self.assertEqual(started, [(4, ["--minimized", "--restarted=frozen@1800000000"])])


class State(unittest.TestCase):
    """The state field: there until Dismiss (also after the page loads again), gone after it, none at a normal start."""

    def api(self, argv):
        app = mock.MagicMock()      # (every part of the app is a stand-in; the real window and lights are not touched)
        app.restarted_after = restarted.parse(argv, now=NOW)
        app.config = mock.MagicMock()
        app.config.__getitem__.side_effect = lambda key: {} if key == "settings" else mock.MagicMock()
        api = api_module.Api.__new__(api_module.Api)
        api._app = app
        return api, app

    def state(self, api):
        m = mock.MagicMock()
        m.snapshot.return_value = {}
        api._app.manager = m
        api._app.hotkeys = mock.MagicMock()
        api._app.hotkeys.taken = {}
        api._app.hotkeys.actions.return_value = []
        with mock.patch.object(api_module.winutil, "autostart_enabled", return_value=False), \
                mock.patch.object(api, "_ask_support", return_value=False, create=True), \
                mock.patch.object(api_module.whatsnew, "card", return_value=None):
            return api.get_state.__wrapped__(api)

    def test_the_page_gets_it_until_it_is_dismissed(self):
        api, app = self.api(["--minimized", "--restarted=crash@1799999000"])
        self.assertEqual(self.state(api)["restartedAfter"], {"kind": "crash", "at": 1_799_999_000})
        self.assertEqual(self.state(api)["restartedAfter"], {"kind": "crash", "at": 1_799_999_000})   # (a reload before Dismiss: still there)
        self.assertEqual(api.restarted_seen(), {"ok": True, "result": None})
        self.assertIsNone(self.state(api)["restartedAfter"])
        self.assertIsNone(app.restarted_after)

    def test_a_normal_start_has_none(self):
        api, _ = self.api(["--minimized", "--autostart"])
        self.assertIsNone(self.state(api)["restartedAfter"])

    def test_an_app_without_the_field_gives_none(self):
        api, app = self.api([])
        del app.restarted_after
        self.assertIsNone(self.state(api)["restartedAfter"])

    def test_the_app_reads_it_from_its_own_arguments_at_start(self):
        source = (ROOT / "glowstage" / "app.py").read_text(encoding="utf-8")
        self.assertIn("self.restarted_after = restarted.parse(sys.argv[1:])", source)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Note(unittest.TestCase):
    def run_note(self, info):
        out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"info": info}), capture_output=True, text=True,
                             encoding="utf-8", check=True, cwd=ROOT).stdout
        return json.loads(out)

    def test_the_words_for_a_frozen_window(self):
        got = self.run_note({"kind": "frozen", "at": 1796288860})
        self.assertEqual(got["text"], "Glowstage stopped responding at clock:1796288860 and started again.")

    def test_the_words_for_a_crash(self):
        got = self.run_note({"kind": "crash", "at": 1796288860})
        self.assertEqual(got["text"], "Glowstage closed unexpectedly at clock:1796288860 and started again.")

    def test_without_a_time_the_sentence_stays_whole(self):
        self.assertEqual(self.run_note({"kind": "crash", "at": None})["text"], "Glowstage closed unexpectedly and started again.")
        self.assertEqual(self.run_note({"kind": "frozen"})["text"], "Glowstage stopped responding and started again.")

    def test_one_sentence_without_blame_or_exclamation_marks(self):
        for kind in ("frozen", "crash"):
            text = self.run_note({"kind": kind, "at": 1796288860})["text"]
            self.assertNotIn("!", text)
            self.assertEqual(text.count("."), 1)

    def test_no_note_for_nothing_or_an_unknown_kind(self):
        for info in (None, {}, {"kind": "lunch", "at": 5}):
            got = self.run_note(info)
            self.assertEqual((got["text"], got["note"]), ("", None))

    def test_two_buttons_report_and_dismiss(self):
        for kind in ("frozen", "crash"):
            got = self.run_note({"kind": kind, "at": 1796288860})
            self.assertEqual(got["role"], "status")
            self.assertEqual(got["heading"], [got["text"]])
            self.assertEqual(got["buttons"], ["Report a problem", "Dismiss"])
            self.assertEqual(got["afterReport"], ["openReport"])
            self.assertEqual(got["afterDismiss"], [["call", "restarted_seen"], "renderHomeNotes"])
            self.assertTrue(got["closed"])


class Wiring(unittest.TestCase):
    def test_home_shows_it_at_the_top_and_a_reload_does_not_bring_it_back(self):
        js = (UI / "app.js").read_text(encoding="utf-8")
        self.assertIn("const again = !S.restartedClosed && S.data.restartedAfter;", js)
        self.assertIn("startedAgainNote(again || null)", js)
        self.assertIn("again && [again.kind, again.at]", js)       # (the notes are rebuilt when it changes)
        self.assertLess(js.index("asking ? h("), js.index("startedAgainNote(again || null)"))
        self.assertLess(js.index("startedAgainNote(again || null)"), js.index("wake ? h("))

    def test_the_mock_has_a_flag_and_the_dismiss_call(self):
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("restarted=(frozen|crash)", mock_js)
        self.assertIn("restartedAfter: RESTARTED ?", mock_js)
        self.assertIn("restarted_seen: () => { data.restartedAfter = null;", mock_js)


if __name__ == "__main__":
    unittest.main()
