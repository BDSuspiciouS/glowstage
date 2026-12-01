"""The same quick actions from every place that takes them: the command line (commandline.py), the /do links
(remote.py) and Ctrl+K. Each new flag and link does its action through a real manager with fake lights (the
timers that need a thread or a real light are stubbed), bad values are refused, a link needs the key, and the
changes are told in "Why did my lights change?" and covered by Undo as the window's own action is.

Nothing here starts the app, the tray or a real device: the one server is the phone remote on 127.0.0.1."""

import json
import shlex
import shutil
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from glowstage import commandline
from glowstage.api import Api
from glowstage.commandline import Command, parse
from glowstage.countdown import clean_label, clean_minutes
from glowstage.remote import MAX_COUNTDOWNS, Remote
from tests.test_commands import run as ctrl_k
from tests.test_undo import Base

ROOT = Path(__file__).parent.parent
SETUP_JS = ROOT / "glowstage" / "ui" / "setup.js"


def stub_timers(m) -> None:
    """The timers that would start a thread or need a real light are replaced; the lights are real (fake devices)."""
    m.busy = mock.Mock()
    m.busy.wanted.return_value = True
    m.countdown = mock.Mock()
    m.countdown.signature.return_value = []
    m.countdown.start.side_effect = lambda minutes, label="": (clean_minutes(minutes), clean_label(label))   # (the real checks)
    m.focus = mock.Mock()
    m.focus.active = False


class Flags(unittest.TestCase):
    """Reading the new options."""

    def test_every_new_flag(self):
        cases = {
            ("--next-preset",): Command(next_preset=True),
            ("--brighter",): Command(nudge=10),
            ("--dimmer",): Command(nudge=-10),
            ("--show", "on"): Command(show="on"),
            ("--show", "OFF"): Command(show="off"),
            ("--show=toggle",): Command(show="toggle"),
            ("--busy",): Command(busy="busy"),
            ("--busy", "30"): Command(busy="busy", busy_minutes=30),
            ("--busy=480",): Command(busy="busy", busy_minutes=480),
            ("--free",): Command(busy="free"),
            ("--countdown", "10"): Command(countdown=10),
            ("--countdown", "10", "Tea"): Command(countdown=10, countdown_label="Tea"),
            ("--countdown=180",): Command(countdown=180),
            ("--sleep", "30"): Command(sleep=30),
            ("--sleep", "240"): Command(sleep=240),
            ("--sleep", "cancel"): Command(sleep=0),
            ("--focus", "start"): Command(focus="start"),
            ("--focus", "Stop"): Command(focus="stop"),
            ("--pause",): Command(pause=60),
            ("--pause", "180"): Command(pause=180),
            ("--pause", "tomorrow"): Command(pause="tomorrow"),
            ("--resume",): Command(resume=True),
        }
        for argv, want in cases.items():
            with self.subTest(argv=argv):
                got = parse(list(argv))
                self.assertTrue(got.asked)
                self.assertEqual(got.command, want)
                self.assertEqual(got.problems, [])

    def test_a_value_is_not_taken_from_the_next_option(self):
        got = parse(["--busy", "--on", "--pause", "--minimized"])
        self.assertEqual(got.command, Command(power="on", busy="busy", pause=60))
        self.assertEqual(got.problems, [])
        got = parse(["--countdown", "5", "--on"])
        self.assertEqual(got.command, Command(power="on", countdown=5))

    def test_bad_values_are_refused_and_named(self):
        for argv in (["--show", "maybe"], ["--show"], ["--sleep", "0"], ["--sleep", "241"], ["--sleep", "-5"],
                     ["--sleep", "abc"], ["--sleep", "4.5"], ["--sleep"], ["--countdown", "0"], ["--countdown", "181"],
                     ["--countdown", "ten"], ["--countdown", "-1"], ["--countdown", "١٠"], ["--countdown"],
                     ["--busy", "0"], ["--busy", "481"], ["--busy", "soon"], ["--busy", "-30"], ["--pause", "30"],
                     ["--pause", "2h"], ["--pause", "0"], ["--focus", "pause"], ["--focus"], ["--busy=x"]):
            with self.subTest(argv=argv):
                got = parse(argv)
                self.assertTrue(got.asked)                          # (it was meant as a command: no window)
                self.assertEqual(len(got.problems), 1, got.problems)
                self.assertTrue(got.command.is_empty(), got.command)

    def test_a_bad_busy_time_does_not_make_it_busy_for_good(self):
        self.assertIsNone(parse(["--busy", "999"]).command.busy)
        self.assertIsNone(parse(["--pause", "45"]).command.pause)

    def test_a_label_has_no_control_characters_and_a_limit(self):
        got = parse(["--countdown", "10", "Tea\n\tfor two\x1b"])
        self.assertEqual(got.command.countdown_label, "Tea for two")
        long = parse(["--countdown", "10", "x" * 31])
        self.assertEqual(long.command.countdown, 10)                # (the timer still starts; only the label is refused)
        self.assertIsNone(long.command.countdown_label)
        self.assertEqual(len(long.problems), 1)
        self.assertEqual(parse(["--countdown", "10", "x" * 30]).command.countdown_label, "x" * 30)
        blank = parse(["--countdown", "10", " \n "])
        self.assertIsNone(blank.command.countdown_label)

    def test_options_that_contradict_each_other(self):
        self.assertEqual(parse(["--brighter", "--dimmer"]).command.nudge, -10)
        self.assertEqual(len(parse(["--brighter", "--dimmer"]).problems), 1)
        got = parse(["--busy", "--free"])
        self.assertEqual((got.command.busy, len(got.problems)), ("free", 1))
        got = parse(["--free", "--busy", "20"])
        self.assertEqual((got.command.busy, got.command.busy_minutes, len(got.problems)), ("busy", 20, 1))
        got = parse(["--pause", "--resume"])
        self.assertEqual((got.command.resume, got.command.pause, len(got.problems)), (True, None, 1))
        got = parse(["--resume", "--pause", "180"])
        self.assertEqual((got.command.pause, got.command.resume, len(got.problems)), (180, None, 1))
        got = parse(["--preset", "Cozy", "--next-preset"])
        self.assertEqual((got.command.preset, got.command.next_preset, len(got.problems)), ("Cozy", None, 1))

    def test_the_commands_listed_in_setup_cover_every_new_option(self):
        listed = " ".join(options for options, _ in commandline.HELP)
        for flag in ("--next-preset", "--brighter", "--dimmer", "--show", "--busy", "--free", "--countdown", "--sleep",
                     "--focus", "--pause", "--resume"):
            self.assertIn(flag, listed)
        for options, text in commandline.HELP:                      # (and each one reads back, as test_command_line checks too)
            got = parse(shlex.split(options))
            self.assertFalse(got.command.is_empty(), options)
            self.assertEqual(got.problems, [], options)
            self.assertTrue(text)

    def test_a_file_is_checked_again(self):
        got = Command.from_dict({"show": "sideways", "nudge": 500, "busy": "maybe", "busy_minutes": 5, "countdown": 999,
                                 "countdown_label": "x", "sleep": 999, "focus": "dance", "pause": 45, "resume": "yes",
                                 "next_preset": 1})
        self.assertTrue(got.is_empty(), got)
        good = Command(next_preset=True, nudge=-10, show="toggle", busy="busy", busy_minutes=30, countdown=10,
                       countdown_label="Tea", sleep=0, focus="start", pause="tomorrow")
        self.assertEqual(Command.from_dict(good.to_dict()), good)
        self.assertEqual(Command.from_dict(Command(resume=True).to_dict()), Command(resume=True))
        self.assertIsNone(Command.from_dict({"busy": "free", "busy_minutes": 5}).busy_minutes)   # (minutes go with busy only)
        self.assertEqual(Command.from_dict({"countdown": 10, "countdown_label": "a\nb"}).countdown_label, "a b")
        self.assertIsNone(Command.from_dict({"countdown": 10, "countdown_label": "x" * 31}).countdown_label)
        self.assertIsNone(Command.from_dict({"countdown_label": "alone"}).countdown_label)
        for bad in (True, "10", 11):
            self.assertIsNone(Command.from_dict({"nudge": bad}).nudge)


class Running(Base):
    """The new options on the lights, with the calls the window uses."""

    def setUp(self):
        super().setUp()
        stub_timers(self.m)
        self.m.save_preset("Movie night")

    def by(self):
        return [(c["what"], c["by"]) for c in self.m.change_log()]

    def test_the_next_preset(self):
        names = self.m.preset_names()
        self.m.apply_preset(names[0])
        before = self.look()
        self.assertTrue(commandline.run(self.m, Command(next_preset=True)))
        self.assertEqual(self.m.config["settings"]["active_preset"], names[1])
        self.assertTrue(self.m.undo())                              # (one Undo step)
        self.assertEqual(self.m.config["settings"]["active_preset"], names[0])
        self.assertEqual(self.look(), before)

    def test_the_next_preset_goes_round_the_corner(self):
        names = self.m.preset_names()
        self.m.apply_preset(names[-1])
        commandline.run(self.m, Command(next_preset=True))
        self.assertEqual(self.m.config["settings"]["active_preset"], names[0])

    def test_the_next_preset_is_told_as_the_command_line(self):
        self.m._changes.clear()
        commandline.run(self.m, Command(next_preset=True))
        self.assertEqual({by for _, by in self.by()}, {"Command line"})

    def test_the_next_preset_with_more_in_one_command_is_one_undo_step(self):
        before = self.look()
        commandline.run(self.m, Command(next_preset=True, brightness=7))
        self.assertEqual(self.m.states["desk"].brightness, 7)
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)

    def test_brighter_and_dimmer_step_by_ten(self):
        commandline.run(self.m, Command(nudge=10))
        self.assertEqual({self.m.states[i].brightness for i in ("desk", "lamp")}, {60})
        commandline.run(self.m, Command(nudge=-10))
        commandline.run(self.m, Command(nudge=-10))
        self.assertEqual({self.m.states[i].brightness for i in ("desk", "lamp")}, {40})

    def test_brighter_stops_at_the_ends_and_leaves_lights_that_are_off(self):
        self.m.update(["lamp"], {"on": False})
        self.m.update(None, {"brightness": 95})
        commandline.run(self.m, Command(nudge=10))
        self.assertEqual(self.m.states["desk"].brightness, 100)
        self.assertEqual(self.m.states["lamp"].brightness, 95)
        self.m.update(None, {"brightness": 3})
        commandline.run(self.m, Command(nudge=-10))
        self.assertEqual(self.m.states["desk"].brightness, 1)

    def test_brighter_is_told_as_the_command_line(self):
        self.m._changes.clear()
        commandline.run(self.m, Command(nudge=10))
        self.assertEqual({by for _, by in self.by()}, {"Command line"})

    def test_the_light_show_on_off_and_toggle(self):
        self.assertFalse(self.m.show_running())
        commandline.run(self.m, Command(show="on"))
        self.assertTrue(self.m.show_running())
        commandline.run(self.m, Command(show="on"))                 # (already on: nothing changes, no extra Undo step)
        self.assertTrue(self.m.show_running())
        commandline.run(self.m, Command(show="off"))
        self.assertFalse(self.m.show_running())
        commandline.run(self.m, Command(show="toggle"))
        self.assertTrue(self.m.show_running())
        commandline.run(self.m, Command(show="toggle"))
        self.assertFalse(self.m.show_running())

    def test_the_light_show_is_one_undo_step_and_told_as_the_command_line(self):
        before = self.look()
        self.m._changes.clear()
        self.assertTrue(commandline.run(self.m, Command(show="on")))
        self.assertEqual(self.by()[0][1], "Command line")
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)
        self.assertFalse(self.m.show_running())

    def test_off_with_nothing_to_stop_changes_nothing(self):
        self.assertFalse(commandline.run(self.m, Command(show="off")))
        self.assertFalse(self.m.can_undo())

    def test_busy_and_free(self):
        commandline.run(self.m, Command(busy="busy"))
        self.m.busy.busy.assert_called_once_with(None)
        commandline.run(self.m, Command(busy="busy", busy_minutes=45))
        self.m.busy.busy.assert_called_with(45)
        commandline.run(self.m, Command(busy="free"))
        self.m.busy.free.assert_called_once_with()

    def test_busy_without_a_light_is_refused_in_words_and_does_not_raise(self):
        self.m.busy.wanted.return_value = False
        with self.assertLogs("glowstage.commandline", "WARNING") as logged:
            commandline.run(self.m, Command(busy="busy"))
            commandline.run(self.m, Command(busy="free"))
        self.assertIn("Choose a light for busy first", logged.output[0])
        self.m.busy.busy.assert_not_called()
        self.m.busy.free.assert_not_called()

    def test_a_countdown_with_and_without_a_label(self):
        commandline.run(self.m, Command(countdown=10))
        self.m.countdown.start.assert_called_with(10, "")
        commandline.run(self.m, Command(countdown=5, countdown_label="Tea"))
        self.m.countdown.start.assert_called_with(5, "Tea")

    def test_a_refused_countdown_is_logged(self):
        self.m.countdown.start.side_effect = ValueError("3 countdowns are running already: stop one first")
        with self.assertLogs("glowstage.commandline", "WARNING") as logged:
            commandline.run(self.m, Command(countdown=5))
        self.assertIn("--countdown", logged.output[0])

    def test_the_sleep_timer_starts_and_cancels(self):
        commandline.run(self.m, Command(sleep=30))
        self.assertTrue(self.m.sleep.active)
        self.assertAlmostEqual(self.m.sleep.until - self.m.sleep.started, 30 * 60, delta=2)
        commandline.run(self.m, Command(sleep=0))
        self.assertFalse(self.m.sleep.active)

    def test_the_sleep_timer_with_every_light_off_is_refused_and_does_not_raise(self):
        self.m.update(None, {"on": False})
        with self.assertLogs("glowstage.commandline", "WARNING") as logged:
            commandline.run(self.m, Command(sleep=30))
        self.assertIn("--sleep", logged.output[0])
        self.assertFalse(self.m.sleep.active)

    def test_the_focus_timer_starts_with_one_undo_step_and_stops(self):
        def start() -> None:
            self.m.update(None, {"mode": "color", "color": "#00ff00"})      # (the work look)
        self.m.focus.start_last.side_effect = start
        before = self.look()
        commandline.run(self.m, Command(focus="start"))
        self.m.focus.start_last.assert_called_once_with()
        self.assertNotEqual(self.look(), before)
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)
        commandline.run(self.m, Command(focus="stop"))
        self.m.focus.cancel.assert_called_once_with()

    def test_a_refused_focus_start_keeps_undo_as_it_was(self):
        self.m.focus.start_last.side_effect = ValueError("Switch some lights on first")
        with self.assertLogs("glowstage.commandline", "WARNING"):
            commandline.run(self.m, Command(focus="start"))
        self.assertFalse(self.m.can_undo())

    def test_pause_and_resume_the_automatic_looks(self):
        commandline.run(self.m, Command(pause=60))
        self.assertTrue(self.m.automations.paused_until())
        commandline.run(self.m, Command(resume=True))
        self.assertFalse(self.m.automations.paused_until())
        commandline.run(self.m, Command(pause="tomorrow"))
        self.assertGreater(self.m.automations.paused_until(), 0)
        commandline.run(self.m, Command(pause=180))
        self.assertTrue(self.m.automations.paused_until())

    def test_pause_with_a_length_the_window_does_not_offer_is_refused(self):
        with self.assertLogs("glowstage.commandline", "WARNING"):
            commandline.run(self.m, Command(pause=45))      # (only reachable by a file that was edited by hand and slipped through)
        self.assertFalse(self.m.automations.paused_until())

    def test_a_group_is_not_pretended_for_options_that_reach_every_light(self):
        self.m.create_group("Bed", ["lamp"])
        with self.assertLogs("glowstage.commandline", "INFO") as logged:
            commandline.run(self.m, Command(group="Bed", nudge=10))
        self.assertIn("doesn't narrow", logged.output[0])

    def test_everything_in_one_command(self):
        commandline.run(self.m, Command(next_preset=True, nudge=-10, show="on", sleep=30, countdown=3, busy="busy"))
        self.assertTrue(self.m.sleep.active)
        self.m.countdown.start.assert_called_once()
        self.m.busy.busy.assert_called_once()


class Links(Base):
    """The /do links, called straight on the remote (no server)."""

    def setUp(self):
        super().setUp()
        stub_timers(self.m)
        self.r = Remote(self.m, self.m.config, host="127.0.0.1")
        self.m.save_preset("Movie night")

    def link(self, *parts):
        return self.r.link(list(parts))

    def by(self):
        return [(c["what"], c["by"]) for c in self.m.change_log()]

    def test_next_preset(self):
        names = self.m.preset_names()
        self.m.apply_preset(names[0])
        before = self.look()
        self.m._changes.clear()
        self.assertEqual(self.link("next-preset"), (200, {"ok": True, "action": "next-preset"}))
        self.assertEqual(self.m.config["settings"]["active_preset"], names[1])
        self.assertEqual({by for _, by in self.by()}, {"Link or Stream Deck"})
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)

    def test_next_preset_takes_no_value(self):
        self.assertEqual(self.link("next-preset", "3")[0], 404)

    def test_dimmer_is_darker(self):
        self.assertEqual(self.link("dimmer")[0], 200)
        self.assertEqual({self.m.states[i].brightness for i in ("desk", "lamp")}, {40})
        self.assertEqual(self.link("brighter")[0], 200)
        self.assertEqual(self.link("darker")[0], 200)
        self.assertEqual(self.link("dimmer", "5")[0], 404)
        self.assertEqual({self.m.states[i].brightness for i in ("desk", "lamp")}, {40})

    def test_the_light_show_on_off_toggle_and_the_older_words(self):
        for word, running in (("on", True), ("on", True), ("off", False), ("toggle", True), ("toggle", False),
                              ("start", True), ("stop", False)):
            with self.subTest(word=word):
                self.assertEqual(self.link("show", word)[0], 200)
                self.assertEqual(self.m.show_running(), running)

    def test_the_light_show_by_link_is_told_and_undoable(self):
        before = self.look()
        self.m._changes.clear()
        self.link("show", "on")
        self.assertEqual(self.by()[0][1], "Link or Stream Deck")
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)

    def test_the_light_show_refuses_other_words(self):
        for bad in ("maybe", "1", ""):
            self.assertEqual(self.link("show", bad)[0], 404)
        self.assertEqual(self.link("show")[0], 404)
        self.assertEqual(self.link("show", "on", "now")[0], 404)
        self.assertFalse(self.m.show_running())

    def test_focus_start_and_stop(self):
        def start() -> None:
            self.m.update(None, {"mode": "color", "color": "#00ff00"})
        self.m.focus.start_last.side_effect = start
        before = self.look()
        self.assertEqual(self.link("focus", "start"), (200, {"ok": True, "action": "focus/start"}))
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look(), before)
        self.assertEqual(self.link("focus", "stop")[0], 200)
        self.m.focus.cancel.assert_called_once_with()

    def test_focus_without_lights_is_a_refusal_that_keeps_undo(self):
        self.m.focus.start_last.side_effect = ValueError("Switch some lights on first")
        self.assertEqual(self.link("focus", "start"), (409, {"ok": False, "error": "Switch some lights on first"}))
        self.assertFalse(self.m.can_undo())

    def test_focus_refuses_other_words(self):
        for parts in (("focus",), ("focus", "pause"), ("focus", "start", "now"), ("focus", "25")):
            self.assertEqual(self.link(*parts)[0], 404, parts)
        self.m.focus.start_last.assert_not_called()

    def test_pause_without_a_length_is_an_hour(self):
        self.assertEqual(self.link("pause")[0], 200)
        self.assertTrue(self.m.automations.paused_until())
        self.assertEqual(self.link("resume")[0], 200)
        self.assertFalse(self.m.automations.paused_until())
        self.assertEqual(self.link("pause", "45")[0], 400)
        self.assertEqual(self.link("pause", "60", "x")[0], 404)

    def test_the_links_that_were_there_are_still_there(self):
        for parts in (("on",), ("off",), ("toggle",), ("preset", "Movie night"), ("brightness", "30"), ("brighter",),
                      ("darker",), ("color", "ff8800"), ("effect", "fire"), ("sleep", "30"), ("sleep", "cancel"),
                      ("countdown", "10"), ("countdown", "10", "Tea"), ("busy",), ("busy", "30"), ("free",),
                      ("pause", "60"), ("pause", "tomorrow"), ("resume",), ("undo",)):
            self.m.update(None, {"on": True})
            with self.subTest(parts=parts):
                self.assertIn(self.link(*parts)[0], (200, 409), parts)

    def test_busy_free_countdown_and_sleep_by_link(self):
        self.assertEqual(self.link("busy", "30")[0], 200)
        self.m.busy.busy.assert_called_with(30)
        self.assertEqual(self.link("free")[0], 200)
        self.m.busy.free.assert_called_once_with()
        self.assertEqual(self.link("countdown", "10", "Tea")[0], 200)
        self.m.countdown.start.assert_called_with(10, "Tea")
        self.assertEqual(self.link("sleep", "30")[0], 200)
        self.assertTrue(self.m.sleep.active)

    def test_bad_values_are_refused(self):
        for parts, status in ((("busy", "0"), 400), (("busy", "481"), 400), (("busy", "x"), 400), (("busy", "-5"), 400),
                              (("countdown", "x"), 400), (("countdown", "10", "x" * 31), 400),
                              (("countdown", "10", "a\x00b"), 400), (("sleep", "0"), 400), (("sleep", "241"), 400),
                              (("sleep", "x"), 400), (("sleep", "-5"), 400), (("brightness", "101"), 400),
                              (("preset", "No such preset"), 404), (("flash", "red"), 400)):
            with self.subTest(parts=parts):
                self.assertEqual(self.link(*parts)[0], status)
        self.m.busy.busy.assert_not_called()
        self.assertFalse(self.m.sleep.active)

    def test_a_countdown_when_three_run(self):
        self.m.countdown.signature.return_value = [1] * MAX_COUNTDOWNS
        self.assertEqual(self.link("countdown", "5")[0], 409)


class WithTheKey(Base):
    """Over HTTP on this PC only: every new link needs the key."""

    def setUp(self):
        super().setUp()
        stub_timers(self.m)
        self.r = Remote(self.m, self.m.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        super().tearDown()

    def get(self, path, key=None):
        url = f"{self.base}/do/{path}" + ("" if key is None and False else f"?k={self.key if key is None else key}")
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            e.read()
            return e.code

    NEW = ("next-preset", "dimmer", "show/on", "show/off", "show/toggle", "focus/start", "focus/stop", "pause", "resume",
           "countdown/5/Tea", "sleep/30", "busy/30", "free")

    def test_every_new_link_needs_the_key(self):
        for path in self.NEW:
            with self.subTest(path=path):
                self.assertEqual(self.get(path, key=""), 403)
                self.assertEqual(self.get(path, key="wrong"), 403)
                self.assertEqual(self.get(path, key=self.key[:-1]), 403)
        self.assertFalse(self.m.show_running())
        self.assertFalse(self.m.sleep.active)
        self.m.busy.busy.assert_not_called()
        self.m.focus.start_last.assert_not_called()

    def test_with_the_key_they_work(self):
        for path in self.NEW:
            with self.subTest(path=path):
                self.assertEqual(self.get(path), 200)

    def test_the_old_key_stops_working_for_them_too(self):
        old = self.key
        self.r.new_link()
        self.assertEqual(self.get("next-preset", key=old), 403)
        self.assertEqual(self.get("next-preset", key=self.r.settings["token"]), 200)


# One row per action: (what it is, the command line, the link). The same actions, in both places.
TABLE = (
    ("on", ["--on"], "on"),
    ("off", ["--off"], "off"),
    ("toggle", ["--toggle"], "toggle"),
    ("preset", ["--preset", "Movie night"], "preset/Movie%20night"),
    ("next preset", ["--next-preset"], "next-preset"),
    ("brightness", ["--brightness", "30"], "brightness/30"),
    ("brighter", ["--brighter"], "brighter"),
    ("dimmer", ["--dimmer"], "dimmer"),
    ("show on", ["--show", "on"], "show/on"),
    ("show off", ["--show", "off"], "show/off"),
    ("show toggle", ["--show", "toggle"], "show/toggle"),
    ("busy", ["--busy"], "busy"),
    ("busy for a while", ["--busy", "30"], "busy/30"),
    ("free", ["--free"], "free"),
    ("countdown", ["--countdown", "10"], "countdown/10"),
    ("countdown with a label", ["--countdown", "10", "Tea"], "countdown/10/Tea"),
    ("sleep", ["--sleep", "30"], "sleep/30"),
    ("sleep cancel", ["--sleep", "cancel"], "sleep/cancel"),
    ("focus start", ["--focus", "start"], "focus/start"),
    ("focus stop", ["--focus", "stop"], "focus/stop"),
    ("pause", ["--pause", "60"], "pause/60"),
    ("pause tomorrow", ["--pause", "tomorrow"], "pause/tomorrow"),
    ("resume", ["--resume"], "resume"),
    ("color", ["--color", "ff8800"], "color/ff8800"),
    ("effect", ["--effect", "fire"], "effect/fire"),
    ("group", ["--group", "Bed", "--off"], "group/Bed/off"),
    ("flash", ["--flash", "00e05a", "--times", "2"], "flash/00e05a/2"),
)


class SameActions(Base):
    """The command line and the links offer the same set of actions, and do the same thing for each."""

    def setUp(self):
        super().setUp()
        stub_timers(self.m)
        self.m.create_group("Bed", ["lamp"])
        self.m.save_preset("Movie night")
        self.r = Remote(self.m, self.m.config, host="127.0.0.1")

    def test_every_row_reads_on_the_command_line_and_works_as_a_link(self):
        for what, argv, link in TABLE:
            with self.subTest(what=what):
                got = parse(argv)
                self.assertTrue(got.asked)
                self.assertEqual(got.problems, [], argv)
                self.assertFalse(got.command.is_empty(), argv)
                self.m.update(None, {"on": True})
                with mock.patch.object(self.m.attention, "notify", return_value=2):
                    status, body = self.r.link([part for part in link.replace("%20", " ").split("/")])
                self.assertEqual((status, body["ok"]), (200, True), link)

    def test_the_two_places_have_the_same_flags_as_links(self):
        """Each flag has a link of the same name and each link a flag. (--group and --times shape other options: a group
        has links of its own, /do/group/<name>/..., and --times goes with --flash. A link for Undo and one for the sound
        alerts exist with no flag: they were not asked for.)"""
        import inspect
        import re
        from glowstage.remote import Remote as R
        in_table = {flag for _, argv, _ in TABLE for flag in argv if flag.startswith("--")}
        known = (set(commandline.POWER) | set(commandline.VALUED) | set(commandline.OPTIONAL)
                 | {"--next-preset", "--brighter", "--dimmer", "--free", "--resume"})
        self.assertEqual(known - in_table, set(), "a flag with no row in the table")
        flags = {f[2:] for f in known} - {"times", "group"}
        links = {link.split("/")[0] for _, _, link in TABLE} - {"group"}
        self.assertEqual(flags, links)
        source = inspect.getsource(R._link)
        offered = set(re.findall(r'action == "([a-z-]+)"', source))
        for group in re.findall(r'action in \(([^)]*)\)', source):
            offered |= set(re.findall(r'"([a-z-]+)"', group))
        self.assertEqual(offered - {"group"}, links | {"undo", "soundalerts", "darker"})     # (darker: the older word for dimmer)

    def test_the_effects_match_for_the_actions_that_change_lights(self):
        """The same action by command line on one manager and by link on another leaves the lights alike."""
        for what, argv, link in TABLE:
            if what in ("color", "effect", "group", "flash", "show on", "show off", "show toggle", "preset", "next preset"):
                continue
            with self.subTest(what=what):
                one, two = self.twin(), self.twin()
                commandline.run(one, parse(argv).command)
                with mock.patch.object(two, "attention"):
                    Remote(two, two.config, host="127.0.0.1").link(link.split("/"))
                self.assertEqual(one.looks(), two.looks())
                self.assertEqual(self.timer_calls(one), self.timer_calls(two))

    def test_the_effects_match_for_presets_and_the_show(self):
        for what, argv, link in TABLE:
            if what not in ("show on", "show toggle", "preset", "next preset", "show off"):
                continue
            with self.subTest(what=what):
                one, two = self.twin(), self.twin()
                if what == "show off":
                    one.start_show()
                    two.start_show()
                commandline.run(one, parse(argv).command)
                Remote(two, two.config, host="127.0.0.1").link(link.replace("%20", " ").split("/"))
                self.assertEqual(one.looks(), two.looks())
                self.assertEqual(one.config["settings"]["active_preset"], two.config["settings"]["active_preset"])
                self.assertEqual(one.can_undo(), two.can_undo())

    def twin(self):
        from glowstage.config import Config
        from glowstage.manager import DeviceManager
        from tests.test_undo import FakeLight
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        m = DeviceManager(Config(Path(tmp.name) / "config.json"))
        for i in ("desk", "lamp"):
            m._register(FakeLight(i))
        m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 50})
        m.sleep._thread = type("Alive", (), {"is_alive": lambda self: True})()
        m.save_preset("Movie night")
        stub_timers(m)
        self.addCleanup(m._stop.set)
        return m

    @staticmethod
    def timer_calls(m):
        return (m.busy.mock_calls, m.countdown.start.mock_calls, m.focus.mock_calls, bool(m.sleep.active),
                bool(m.automations.paused_until()))

    def test_the_setup_list_has_every_link(self):
        text = SETUP_JS.read_text(encoding="utf-8")
        start = text.index("function linksPart")
        part = text[start:text.index("Backups: a copy", start)]
        for _, _, link in TABLE:
            if link.split("/")[0] in ("preset", "group", "flash", "color", "effect", "brightness"):
                continue          # (made from your presets and groups, or with a color or a level to swap)
            self.assertIn(f'["{link}"', part, link)
        self.assertIn("${r.api}/${v}?k=${r.key}", part)             # (the key is in the link, as in the others)


class TheWindow(Base):
    def test_the_window_steps_to_the_next_preset(self):
        app = type("A", (), {"manager": self.m, "config": self.m.config})()
        names = self.m.preset_names()
        self.m.apply_preset(names[0])
        self.assertEqual(Api(app).next_preset(), {"ok": True, "result": None})
        self.assertEqual(self.m.config["settings"]["active_preset"], names[1])
        self.assertTrue(self.m.undo())

    def test_without_presets_it_says_so(self):
        app = type("A", (), {"manager": self.m, "config": self.m.config})()
        for name in list(self.m.preset_names()):
            self.m.delete_preset(name)
        got = Api(app).next_preset()
        self.assertFalse(got["ok"])
        self.assertEqual(got["error"], "There are no presets yet")


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class CtrlK(unittest.TestCase):
    CTX = {"presets": ["Cozy", "Next preset day"], "groups": [], "lights": [], "effects": [], "showOn": False}

    def test_next_preset_is_a_command(self):
        got = ctrl_k(["next preset", "Next Preset", "next presets", "please next preset", "next", "next preset day", "next preset now"],
                     self.CTX)
        self.assertEqual([c["action"] for c in got["next preset"]], [{"type": "nextPreset"}])
        self.assertEqual([c["label"] for c in got["next preset"]], ["Next preset"])
        self.assertEqual([c["action"] for c in got["Next Preset"]], [{"type": "nextPreset"}])
        self.assertEqual([c["action"] for c in got["next presets"]], [{"type": "nextPreset"}])
        self.assertEqual([c["action"] for c in got["please next preset"]], [{"type": "nextPreset"}])
        for other in ("next", "next preset day", "next preset now"):
            self.assertNotIn({"type": "nextPreset"}, [c["action"] for c in got[other]], other)

    def test_a_preset_really_called_that_wins(self):
        ctx = {**self.CTX, "presets": ["Next preset"]}
        got = ctrl_k(["next preset"], ctx)
        self.assertNotIn({"type": "nextPreset"}, [c["action"] for c in got["next preset"]])


if __name__ == "__main__":
    unittest.main()
