"""I'm busy: one light that tells the house not to disturb you (busy.py). The clock, the wall clock, the calls and the lights are
stand-ins: nothing here reads the real camera or microphone, the real time of day or a real device. No thread is started
(the watcher is built with threaded=False); the one server is the phone remote on 127.0.0.1, only for the key."""

import datetime
import itertools
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import busy as busy_module, hotkeys, signals
from glowstage.api import Api
from glowstage.busy import BUSY_LEAST, FREE_LEAST, FREE_MOST, Busy, clean_minutes
from glowstage.config import DEFAULTS, Config
from glowstage.manager import DeviceManager
from glowstage.netwatch import NetWatch
from glowstage.overview import ITEMS, automatic_overview
from glowstage.rainwatch import RainWatch
from glowstage.remote import Remote
from glowstage.battery import BatteryEase
from glowstage.state import LightState
from tests.test_battery import LOW, PLUGGED, FakeLight
from tests.test_commands import CTX, run
from tests.test_tray_menu import build_items, by_text

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
SRC = ROOT / "glowstage"
WALL = 1_800_000_000.0          # the wall clock of every test here (whatever the real day is)
OWN = "#00ff00"


def at(wall: float) -> str:
    """The words for a time, the way busy.py says them (this PC's local time)."""
    return time.strftime("%H:%M", time.localtime(wall))


class Rig(unittest.TestCase):
    """One manager, one light (the door light, on, green, at 60%) and one other (the desk lamp), with the busy light
    in our hands: the clocks, the calls and the manager's lights are stand-ins."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = m = DeviceManager(self.config)
        self.door, self.desk = FakeLight("door", "room"), FakeLight("desk", "room")
        self.door.name, self.desk.name = "Door light", "Desk lamp"
        for d in (self.door, self.desk):
            m._register(d)
        self.sent = []
        m.workers["door"] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st), busy=False)
        m._applied.add("door")
        m.states["door"] = LightState.from_dict({"on": True, "mode": "color", "color": OWN, "brightness": 60})
        self.now, self.wall, self.call = 1000.0, WALL, False
        self.asked = 0
        self.b = m.busy = Busy(m, in_call=self.in_call, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        self.settings(busy_light="door", busy_free=False, busy_call=False)

    def tearDown(self):
        self.b.stop()
        self.m.micmute.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def in_call(self):
        self.asked += 1
        if isinstance(self.call, Exception):
            raise self.call
        return self.call

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def tick(self, seconds=0.0):
        """Time passes (both clocks), and the busy light looks."""
        self.now += seconds
        self.wall += seconds
        self.b.poll()

    def last(self):
        return self.sent[-1]

    def notes(self):
        return [c["what"] for c in reversed(self.m.change_log()) if c.get("kind") == "signal"]


class Saying(Rig):
    def test_it_is_off_without_a_light(self):
        self.settings(busy_light="")
        with self.assertRaises(ValueError):
            self.b.busy()
        with self.assertRaises(ValueError):
            self.b.free()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.b.summary(), "off")
        self.assertFalse(self.b.describe()["on"])

    def test_a_light_that_is_not_there_is_no_light(self):
        self.settings(busy_light="gone:lamp")
        self.assertEqual(self.b.light_id(), "")
        with self.assertRaises(ValueError):
            self.b.busy()

    def test_busy_turns_the_light_a_steady_red_at_its_own_brightness(self):
        self.assertEqual(self.b.busy(), "Busy")
        st = self.last()
        self.assertEqual((st.on, st.mode, st.color, st.pulse, st.brightness), (True, "color", signals.hex_color("busy"), 0, 60))
        self.assertEqual((self.b.painted, self.b.lit, self.b.state()), ("door", "busy", ("busy", "you")))
        self.assertEqual(self.m.states["door"].color, OWN)          # (nothing is saved: the light's own look is untouched)
        self.assertEqual(self.config.data["states"].get("door", {}).get("color", OWN), OWN)

    def test_a_light_that_is_off_is_switched_on_for_it_and_goes_off_again(self):
        self.m.states["door"] = self.m.states["door"].patched({"on": False})
        self.b.busy()
        st = self.last()
        self.assertEqual((st.on, st.color, st.brightness), (True, signals.hex_color("busy"), 100))
        self.b.free()
        self.assertFalse(self.last().on)                            # (its own state again: off)

    def test_a_very_dim_light_still_shows_it(self):
        self.m.states["door"] = self.m.states["door"].patched({"brightness": 5})
        self.b.busy()
        self.assertEqual(self.last().brightness, BUSY_LEAST)

    def test_free_gives_the_light_back_and_stays_dark_without_the_green(self):
        self.b.busy()
        self.assertEqual(self.b.free(), "Free")
        self.assertEqual(self.last().color, OWN)
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.b.state(), ("free", "you"))           # (said, but nothing to show)

    def test_free_with_the_option_is_a_soft_green(self):
        self.settings(busy_free=True)
        self.b.busy()
        self.b.free()
        st = self.last()
        self.assertEqual((st.color, st.pulse, st.brightness), (signals.hex_color("free"), 0, min(60, FREE_MOST)))
        self.assertEqual(self.b.painted, "door")
        self.assertEqual(self.b.lit, "free")

    def test_the_green_is_soft_on_a_bright_light_and_never_below_the_least(self):
        self.settings(busy_free=True)
        self.m.states["door"] = self.m.states["door"].patched({"brightness": 100})
        self.b.free()
        self.assertEqual(self.last().brightness, FREE_MOST)
        self.b.busy()
        self.m.states["door"] = self.m.states["door"].patched({"brightness": 3})
        self.b.free()
        self.assertEqual(self.last().brightness, FREE_LEAST)

    def test_free_without_saying_anything_before_shows_nothing_new(self):
        self.b.free()
        self.assertEqual(self.sent, [])

    def test_the_toggle_switches_between_busy_and_free(self):
        self.b.toggle()
        self.assertEqual(self.b.state()[0], "busy")
        self.b.toggle()
        self.assertEqual(self.b.state()[0], "free")
        self.b.toggle()
        self.assertEqual(self.b.state()[0], "busy")

    def test_busy_that_comes_from_a_call_is_switched_to_free_by_the_toggle(self):
        self.settings(busy_call=True)
        self.call = True
        self.b.changed()
        self.assertEqual(self.b.state(), ("busy", "call"))
        self.b.toggle()
        self.assertEqual(self.b.state(), ("free", "you"))

    def test_the_summary_says_what_is_going_on(self):
        self.assertEqual(self.b.summary(), "on (light door)")
        self.b.busy()
        self.assertEqual(self.b.summary(), "on (light door; busy (you); shown)")


class Timed(Rig):
    def test_busy_for_thirty_minutes_says_until_when(self):
        self.assertEqual(self.b.busy(30), "Busy until " + at(WALL + 30 * 60))
        self.assertEqual(self.b.describe()["until"], WALL + 30 * 60)
        self.assertEqual(self.b.describe()["text"], "Busy until " + at(WALL + 30 * 60))

    def test_it_ends_by_itself_and_the_light_goes_back(self):
        self.b.busy(30)
        self.tick(29 * 60)
        self.assertEqual(self.b.painted, "door")
        self.assertEqual(self.last().color, signals.hex_color("busy"))
        self.tick(60)
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.last().color, OWN)
        self.assertEqual(self.b.state(), ("", ""))
        self.assertEqual(self.b.said, "")

    def test_the_end_of_a_timed_busy_is_not_free_so_it_does_not_turn_green(self):
        self.settings(busy_free=True)
        self.b.busy(1)
        self.tick(61)
        self.assertEqual(self.last().color, OWN)
        self.assertIsNone(self.b.painted)

    def test_a_wall_clock_that_jumps_ahead_ends_it_too(self):
        self.b.busy(30)
        self.wall += 3 * 3600               # (the PC slept: the monotonic clock may not have counted it)
        self.b.poll()
        self.assertIsNone(self.b.painted)

    def test_a_monotonic_clock_that_runs_on_ends_it_too(self):
        self.b.busy(30)
        self.now += 31 * 60                 # (the wall clock was set back meanwhile)
        self.b.poll()
        self.assertIsNone(self.b.painted)

    def test_saying_it_again_moves_the_end(self):
        self.b.busy(30)
        self.tick(20 * 60)
        self.b.busy(60)
        self.tick(20 * 60)                  # (40 minutes in: the first one would be over)
        self.assertEqual(self.b.painted, "door")
        self.assertEqual(self.b.describe()["until"], WALL + 20 * 60 + 60 * 60)

    def test_busy_without_a_time_clears_an_earlier_time(self):
        self.b.busy(5)
        self.b.busy()
        self.tick(3600)
        self.assertEqual(self.b.painted, "door")
        self.assertEqual(self.b.describe()["until"], 0)
        self.assertEqual(self.b.line(), "Busy")

    def test_free_cancels_the_time(self):
        self.b.busy(5)
        self.b.free()
        self.tick(600)
        self.assertEqual(self.b.state(), ("free", "you"))
        self.assertEqual(self.last().color, OWN)

    def test_the_minutes_are_checked(self):
        for bad in (0, -5, 481, 1.5, "abc", "", True, [], {}, "1e3", "٣"):
            if bad == "":
                continue                    # ("" is no time: busy until you say you're free)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.b.busy(bad)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.b.state(), ("", ""))

    def test_the_minutes_that_are_fine(self):
        self.assertEqual([clean_minutes(v) for v in (None, "", 1, 480, "45", " 45 ", 45.0)], [None, None, 1, 480, 45, 45, 45])

    def test_the_thread_is_only_there_for_a_timer_or_the_call_option(self):
        self.assertFalse(self.b._needs_thread())
        self.b.busy()
        self.assertFalse(self.b._needs_thread())                    # (no time, no call option: nothing to watch)
        self.b.busy(10)
        self.assertTrue(self.b._needs_thread())
        self.b.free()
        self.assertFalse(self.b._needs_thread())
        self.settings(busy_call=True)
        self.assertTrue(self.b._needs_thread())

    def test_the_watcher_thread_is_started_when_needed_and_not_otherwise(self):
        b = Busy(self.m, in_call=lambda: False, clock=lambda: self.now, wall=lambda: self.wall)
        with mock.patch("glowstage.busy.threading.Thread") as thread:
            b.sync()
            thread.assert_not_called()
            b._until = (self.now + 60, self.wall + 60)
            b.sync()
            thread.assert_called_once()
            self.assertEqual(thread.call_args.kwargs["name"], "busy")
        b.stop()


class OnACall(Rig):
    def setUp(self):
        super().setUp()
        self.settings(busy_call=True)

    def test_a_call_makes_it_busy_and_the_end_of_the_call_ends_it(self):
        self.b.changed()
        self.assertEqual(self.sent, [])
        self.call = True
        self.tick(4)
        self.assertEqual(self.last().color, signals.hex_color("busy"))
        self.assertEqual((self.b.state(), self.b.line()), (("busy", "call"), "Busy: on a call"))
        self.call = False
        self.tick(4)
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.last().color, OWN)

    def test_without_the_option_a_call_changes_nothing_and_nothing_is_asked(self):
        self.settings(busy_call=False)
        self.b.changed()
        self.call = True
        self.tick(10)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.asked, 0)

    def test_the_calls_are_asked_every_few_seconds_not_every_look(self):
        self.b.changed()
        asked = self.asked
        self.tick(1)
        self.tick(1)
        self.assertEqual(self.asked, asked)
        self.tick(busy_module.CALL_POLL)
        self.assertEqual(self.asked, asked + 1)

    def test_what_you_say_yourself_wins_over_the_call(self):
        self.b.busy()
        self.call = True
        self.tick(4)
        self.call = False
        self.tick(4)
        self.assertEqual(self.b.state(), ("busy", "you"))           # (the call is over, you are still busy)
        self.assertEqual(self.b.painted, "door")
        self.assertEqual(self.b.line(), "Busy")

    def test_a_timed_busy_of_yours_that_ends_during_a_call_leaves_the_call_busy(self):
        self.call = True
        self.b.busy(1)
        self.tick(61)
        self.assertEqual(self.b.state(), ("busy", "call"))
        self.assertEqual(self.b.painted, "door")
        self.call = False
        self.tick(4)
        self.assertIsNone(self.b.painted)

    def test_free_during_a_call_holds_until_that_call_is_over_and_the_next_call_is_busy_again(self):
        self.call = True
        self.tick(4)
        self.b.free()
        self.assertEqual(self.b.state(), ("free", "you"))
        self.assertIsNone(self.b.painted)
        self.tick(4)
        self.assertIsNone(self.b.painted)                           # (still the same call)
        self.call = False
        self.tick(4)
        self.assertEqual(self.b.state(), ("", ""))                  # (that call is over: nothing said any more)
        self.call = True
        self.tick(4)
        self.assertEqual(self.b.state(), ("busy", "call"))

    def test_free_said_without_a_call_stays_until_you_say_something_else(self):
        self.b.free()
        self.call = True
        self.tick(4)
        self.assertEqual(self.b.state(), ("free", "you"))           # (what you said wins over the call that started later)
        self.call = False
        self.tick(4)
        self.assertEqual(self.b.state(), ("free", "you"))           # (it was not said for a call: it stays until you say something else)

    def test_switching_the_option_off_during_a_call_gives_the_light_back(self):
        self.call = True
        self.tick(4)
        self.assertEqual(self.b.painted, "door")
        self.settings(busy_call=False)
        self.b.changed()
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.last().color, OWN)

    def test_switching_the_option_on_during_a_call_shows_it_at_once(self):
        self.settings(busy_call=False)
        self.b.changed()
        self.call = True
        self.settings(busy_call=True)
        self.b.changed()
        self.assertEqual(self.b.painted, "door")

    def test_a_look_at_the_calls_that_fails_is_no_call(self):
        self.call = RuntimeError("the registry is gone")
        self.tick(10)
        self.assertEqual(self.b.state(), ("", ""))
        self.assertEqual(self.sent, [])

    def test_the_default_look_reads_calls_py_and_only_that(self):
        b = Busy(self.m, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        with mock.patch("glowstage.busy.calls.in_use", return_value={"camera": ["Zoom.exe"]}):
            self.assertTrue(b._in_call())
        with mock.patch("glowstage.busy.calls.in_use", return_value={}):
            self.assertFalse(b._in_call())
        b.stop()

    def test_a_call_while_no_light_is_chosen_does_nothing(self):
        self.settings(busy_light="")
        self.call = True
        self.b.changed()
        self.tick(10)
        self.assertEqual((self.sent, self.asked), ([], 0))

    def test_the_end_of_a_call_is_told_in_its_own_words(self):
        self.call = True
        self.tick(4)
        self.call = False
        self.tick(4)
        self.assertEqual(self.notes(), ["Busy: on a call", "Call is over: no longer busy"])


class TheLight(Rig):
    def test_a_light_you_leave_alone_is_not_used_even_when_chosen(self):
        self.m.set_locked("door", True)
        self.sent.clear()
        self.b.busy()
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.b.state(), ("busy", "you"))           # (it is said all the same: the phone and Home say so)
        self.assertEqual(self.notes(), [])                          # (and nothing is told about a light that doesn't show it)

    def test_choosing_another_light_moves_it_at_once(self):
        self.sent2 = []
        self.m.workers["desk"] = SimpleNamespace(submit=lambda st, instant=False: self.sent2.append(st), busy=False)
        self.m.states["desk"] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.b.busy()
        self.settings(busy_light="desk")
        self.b.changed()
        self.assertEqual(self.b.painted, "desk")
        self.assertEqual(self.last().color, OWN)                    # (the door light is its own again)
        self.assertEqual((self.sent2[-1].color, self.sent2[-1].brightness), (signals.hex_color("busy"), 80))

    def test_choosing_no_light_gives_it_back_and_forgets_what_was_said(self):
        self.b.busy(30)
        self.settings(busy_light="")
        self.b.changed()
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.last().color, OWN)
        self.assertEqual((self.b.said, self.b._until), ("", None))
        self.assertEqual(self.b.describe()["state"], "")

    def test_the_app_stopping_gives_the_light_back(self):
        self.b.busy()
        self.b.stop()
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.last().color, OWN)
        self.assertEqual(self.notes(), ["Busy"])                    # (nobody needs "no longer busy" when the app ends)

    def test_the_app_stopping_while_windows_shuts_down_lights_nothing(self):
        # (the PC's lights were switched off for the shutdown: their own look sent back now would light them again)
        self.b.busy()
        self.sent.clear()
        self.m.lights_off_for_shutdown = True
        self.b.stop()
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.sent, [])

    def test_the_words_never_fail_when_the_time_ends_between_two_looks_at_it(self):
        # (the tray asks for the words without our lock, while the watcher may end the time: it must read it once)
        class Flipping(Busy):
            reads = 0

            @property
            def _until(self):
                self.reads += 1
                return (1.0, WALL) if self.reads == 1 else None

            @_until.setter
            def _until(self, value):
                pass

        flip = Flipping(self.m, in_call=lambda: False, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        flip.said = "busy"
        self.assertEqual(flip.line(), f"Busy until {at(WALL)}")
        flip.stop()

    def test_a_free_said_just_as_a_call_begins_holds_only_until_that_call_is_over(self):
        self.settings(busy_call=True)
        self.b.busy()
        self.call = True                                            # (a call began since the last look: nobody asked yet)
        self.assertFalse(self.b.on_call)
        self.b.free()
        self.assertEqual(self.b.state(), ("free", "you"))
        self.call = False
        self.tick(4)
        self.assertEqual(self.b.state(), ("", ""))                  # (that call is over: nothing said any more)
        self.call = True
        self.tick(4)
        self.assertEqual(self.b.state(), ("busy", "call"))          # (and the next call is busy again)

    def test_nothing_is_kept_for_a_restart(self):
        self.b.busy(30)
        self.assertNotIn("busy", self.config.data)
        self.assertFalse([k for k in self.config.data["settings"] if k.startswith("busy") and k not in ("busy_light", "busy_free", "busy_call")])
        self.assertNotIn("busy", json.dumps(self.config.data["states"]))
        fresh = Busy(self.m, in_call=lambda: False, threaded=False)
        self.assertEqual((fresh.said, fresh.state()), ("", ("", "")))
        fresh.stop()

    def test_a_light_that_comes_back_online_is_red_again(self):
        self.b.busy()
        self.door.online = False
        self.sent.clear()
        self.door.online = True
        self.m._applied.add("door")
        self.m._came_online(self.door)
        self.assertEqual(self.sent[-1].color, signals.hex_color("busy"))

    def test_the_effects_engine_skips_it_and_not_the_other_lights(self):
        self.m.states["door"] = self.m.states["door"].patched({"mode": "effect", "effect": "rainbow"})
        self.door.streaming = True
        self.assertIn("door", [d.id for d, _ in self.m.stream_targets()])
        self.b.busy()
        self.assertNotIn("door", [d.id for d, _ in self.m.stream_targets()])
        self.b.free()
        self.assertIn("door", [d.id for d, _ in self.m.stream_targets()])

    def test_effective_is_the_busy_state_while_it_shows_and_the_light_own_state_otherwise(self):
        st = self.m.states["door"]
        self.assertIs(self.m.micmute.effective("door", st), st)
        self.b.busy()
        self.assertEqual(self.m.micmute.effective("door", st).color, signals.hex_color("busy"))
        self.assertIs(self.m.micmute.effective("desk", self.m.states["desk"]), self.m.states["desk"])
        self.b.free()
        self.assertIs(self.m.micmute.effective("door", st), st)

    def test_a_key_overlay_asking_for_the_light_state_gets_the_busy_color(self):
        self.b.busy()
        self.sent.clear()
        self.m.locks._get = lambda: set()
        self.m.hotkeyglow.reapply()
        self.m.timerkeys.reapply()
        self.assertTrue(all(s.color == signals.hex_color("busy") for s in self.sent), [s.color for s in self.sent])

    def test_the_balance_window_keeps_its_white_and_the_color_comes_when_it_closes(self):
        self.m._white["door"] = self.m.states["door"].patched({"color": "#ffffff"})
        self.sent.clear()
        self.b.busy()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.b.painted, "door")
        del self.m._white["door"]

    def test_the_color_blind_setting_gives_the_other_colors_and_recolors_a_light_that_shows_it(self):
        self.b.busy()
        self.assertEqual(self.last().color, "#ff1400")
        self.settings(colorblind_signals=True)
        self.b.changed()
        self.assertEqual(self.last().color, "#d55e00")              # (vermillion)
        self.settings(busy_free=True)
        self.b.free()
        self.assertEqual(self.last().color, "#2882e6")              # (blue)

    def test_the_colors_come_from_signals_and_the_pairs_stay_apart(self):
        for blind in (False, True):
            red, green = signals.pick("busy", blind), signals.pick("free", blind)
            self.assertNotEqual(red, green)
        self.assertEqual(signals.pick("busy", False), (255, 20, 0))
        self.assertEqual(signals.pick("busy", True), (213, 94, 0))      # (vermillion: not red, and darker)
        self.assertEqual(signals.pick("free", False), (40, 210, 90))
        self.assertEqual(signals.pick("free", True), (40, 130, 230))    # (blue: far from the vermillion for every kind of color blindness)
        self.assertNotEqual(signals.pick("busy", True), signals.pick("busy", False))

    def test_the_night_limit_is_applied_to_what_the_light_is_given(self):
        """manager.cap_for puts a ceiling on the device; the state sent is still the busy color (the ceiling is the device's)."""
        self.b.busy()
        self.m.night.cap_for = lambda dev_id: 30
        self.assertEqual(self.m.cap_for("door"), 30)
        st = self.m.micmute.effective("door", self.m.states["door"])
        self.assertEqual((st.color, st.on), (signals.hex_color("busy"), True))


class Chain(unittest.TestCase):
    """The microphone's mute, busy, no internet, rain and a low battery can all want one light. In front: mute, then busy,
    then no internet, rain and the battery; the ones behind wait without sending anything and are shown the moment the one in
    front lets go. Every order of starting is tried, with the ends in three orders (and one start with every order of ending),
    every combination of two to five, and the light is always what the one in front says."""

    RED, BUSY, ORANGE, BLUE, AMBER = "#ff0000", signals.hex_color("busy"), "#ff2800", "#4682ff", "#ff9600"
    NAMES = ("mute", "busy", "net", "rain", "battery")
    COLORS = dict(zip(NAMES, (RED, BUSY, ORANGE, BLUE, AMBER)))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = m = DeviceManager(self.config)
        self.light = FakeLight("keys")
        m._register(self.light)
        self.sent = []
        m.workers["keys"] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st), busy=False)
        m._applied.add("keys")
        m.states["keys"] = LightState.from_dict({"on": True, "mode": "color", "color": OWN, "brightness": 100})
        self.now = 1000.0
        self.net_up, self.rain_now, self.power, self.muted = True, False, PLUGGED, False
        self.on = set()                                  # what is true (not what is painted)
        self.config["settings"].update(mic_mute_light="", net_watch=True, net_watch_light="keys", rain_watch=True, rain_watch_light="keys",
                                       battery_low=15, battery_ease=False, busy_light="keys")
        self.net = m.netwatch = NetWatch(m, connectivity=lambda: 0x40 if self.net_up else 0x10, clock=lambda: self.now, threaded=False)
        self.rain = m.rainwatch = RainWatch(m, fetch=lambda url: {}, place=lambda: (0.0, 0.0), clock=lambda: self.now, wall=lambda: 5000.0, threaded=False)
        self.batt = m.battery = BatteryEase(m, power=lambda: self.power, threaded=False)
        self.busy = m.busy = Busy(m, in_call=lambda: False, clock=lambda: self.now, wall=lambda: WALL + self.now, threaded=False)
        m.micmute.mic = SimpleNamespace(muted=lambda: self.muted)

    def tearDown(self):
        for part in (self.net, self.rain, self.batt, self.busy):
            part.stop()
        self.m.micmute.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def look(self):
        """What every part does at its next look."""
        self.now += 6
        self.net.poll()
        self.rain.state = "now" if self.rain_now else "dry"
        self.rain._settle()
        self.batt.check()

    def start(self, which):
        if which == "mute":
            self.muted = True
            self.config["settings"]["mic_mute_light"] = "keys"
            self.m.micmute._show(True)
        elif which == "busy":
            self.busy.busy()
        elif which == "net":
            self.net_up = False
            self.net.poll()
            self.now += 25
            self.net.poll()
        elif which == "rain":
            self.rain_now = True
            self.rain.state = "now"
            self.rain._settle()
        else:
            self.power = LOW
            self.batt.check()
        self.on.add(which)
        self.look()

    def end(self, which):
        if which == "mute":
            self.muted = False
            self.m.micmute._show(False)
            self.config["settings"]["mic_mute_light"] = ""
        elif which == "busy":
            self.busy.free()
        elif which == "net":
            self.net_up = True
            self.net.poll()
        elif which == "rain":
            self.rain_now = False
            self.rain.state = "dry"
            self.rain._settle()
        else:
            self.power = PLUGGED
            self.batt.check()
        self.on.discard(which)
        self.look()

    def expected(self):
        for name in self.NAMES:
            if name in self.on:
                return self.COLORS[name]
        return OWN

    def shows(self):
        return self.sent[-1].color if self.sent else OWN

    def effective(self):
        return self.m.micmute.effective("keys", self.m.states["keys"]).color

    def check(self, step):
        self.assertEqual(self.shows(), self.expected(), (step, sorted(self.on)))
        self.assertEqual(self.effective(), self.expected(), (step, "effective", sorted(self.on)))

    def reset(self):
        self.tearDown()
        self.setUp()

    def test_every_order_of_starting_shows_the_one_in_front_and_three_orders_of_ending(self):
        runs = 0
        for starts in itertools.permutations(self.NAMES):
            ends_to_try = (self.NAMES, tuple(reversed(self.NAMES)), starts)       # (front first, back first, as it began)
            for ends in ends_to_try:
                with self.subTest(starts=starts, ends=ends):
                    self.reset()
                    for which in starts:
                        self.start(which)
                        self.check(("start", which))
                    self.assertTrue(self.busy.painted == "keys" and self.batt.painted == "keys" and self.m.micmute.painted == "keys", starts)
                    for which in ends:
                        self.end(which)
                        self.check(("end", which))
                    self.assertEqual(self.shows(), OWN)
                    self.assertEqual(self.effective(), OWN)
                    self.assertEqual((self.m.micmute.painted, self.busy.painted, self.net.painted, self.rain.painted, self.batt.painted), (None,) * 5)
                    runs += 1
        self.assertEqual(runs, 120 * 3)

    def test_one_start_with_every_order_of_ending(self):
        runs = 0
        for ends in itertools.permutations(self.NAMES):
            with self.subTest(ends=ends):
                self.reset()
                for which in reversed(self.NAMES):          # (the one in front starts last)
                    self.start(which)
                    self.check(("start", which))
                for which in ends:
                    self.end(which)
                    self.check(("end", which))
                self.assertEqual(self.shows(), OWN)
                runs += 1
        self.assertEqual(runs, 120)

    def test_every_combination_of_one_to_five_shows_the_one_in_front(self):
        for n in range(1, 6):
            for combo in itertools.combinations(self.NAMES, n):
                with self.subTest(combo=combo):
                    self.reset()
                    for which in reversed(combo):
                        self.start(which)
                    self.check(combo)
                    for which in combo:
                        self.end(which)
                        self.check(("end", which))
                    self.assertEqual(self.shows(), OWN)

    def test_busy_is_in_front_of_the_internet_rain_and_battery_and_behind_the_mute(self):
        for which in ("battery", "rain", "net"):
            self.start(which)
        self.assertEqual(self.shows(), self.ORANGE)
        self.start("busy")
        self.assertEqual(self.shows(), self.BUSY)
        self.start("mute")
        self.assertEqual(self.shows(), self.RED)
        self.end("mute")
        self.assertEqual(self.shows(), self.BUSY)
        self.end("busy")
        self.assertEqual(self.shows(), self.ORANGE)

    def test_the_ones_behind_busy_send_nothing_to_the_light_while_busy_holds_it(self):
        self.start("busy")
        self.sent.clear()
        for which in ("net", "rain", "battery"):
            self.start(which)
        self.assertTrue(all(s.color == self.BUSY for s in self.sent), [s.color for s in self.sent])
        self.assertTrue(self.rain.painted == "keys" and self.batt.painted == "keys")   # (they wait behind, ready)
        self.assertEqual(self.net.painted, None)                                        # (the internet one was refused: busy held it first)
        self.end("busy")
        self.assertEqual(self.shows(), self.ORANGE)

    def test_internet_that_holds_the_light_first_keeps_a_busy_that_comes_after_it_in_front(self):
        self.start("net")
        self.assertEqual(self.net.painted, "keys")
        self.start("busy")
        self.assertEqual(self.shows(), self.BUSY)
        self.end("busy")
        self.assertEqual(self.shows(), self.ORANGE)
        self.end("net")
        self.assertEqual(self.shows(), OWN)

    def test_the_chain_ends_in_the_light_own_state_when_nothing_is_shown(self):
        st = self.m.states["keys"]
        for part in (self.m.micmute, self.busy, self.net, self.rain, self.batt):
            self.assertIs(part.effective("keys", st), st)

    def test_the_effects_engine_skips_a_light_that_any_of_them_holds(self):
        for which in self.NAMES:
            self.reset()
            self.m.states["keys"] = self.m.states["keys"].patched({"mode": "effect", "effect": "rainbow"})
            self.light.streaming = True
            self.assertIn("keys", [d.id for d, _ in self.m.stream_targets()])
            self.start(which)
            self.assertNotIn("keys", [d.id for d, _ in self.m.stream_targets()], which)
            self.end(which)
            self.assertIn("keys", [d.id for d, _ in self.m.stream_targets()], which)

    def test_a_program_pulse_does_not_go_over_busy(self):
        from glowstage import attention
        self.assertFalse(attention._shows_something(self.m, "keys"))
        self.start("busy")
        self.assertTrue(attention._shows_something(self.m, "keys"))
        self.end("busy")
        self.assertFalse(attention._shows_something(self.m, "keys"))

    def test_the_battery_does_not_dim_the_light_that_shows_busy(self):
        self.start("busy")
        self.assertIn("keys", self.batt._exempt_ids())
        self.end("busy")
        self.assertNotIn("keys", self.batt._exempt_ids())

    def test_idle_dim_counts_it_as_a_light_that_keeps_its_color(self):
        self.start("busy")
        self.assertTrue(self.m.idledim._covered("keys"))
        self.end("busy")
        self.assertFalse(self.m.idledim._covered("keys"))


class Told(Rig):
    """"Why did my lights change?": signals with no Undo step, one for the start and one for the end."""

    def test_busy_until_and_the_end(self):
        self.b.busy(30)
        self.assertEqual(self.notes(), ["Busy until " + at(WALL + 30 * 60)])
        self.tick(30 * 60)
        self.assertEqual(self.notes()[-1], "No longer busy")

    def test_busy_without_a_time_and_free(self):
        self.b.busy()
        self.b.free()
        self.assertEqual(self.notes(), ["Busy", "Free"])

    def test_the_green_is_told_as_free_and_its_end_is_not_a_second_one(self):
        self.settings(busy_free=True)
        self.b.busy()
        self.b.free()
        self.assertEqual(self.notes(), ["Busy", "Free"])

    def test_they_are_signals_for_the_light_with_no_step_to_undo(self):
        before = self.m.can_undo()
        self.b.busy(30)
        entry = self.m.change_log()[0]
        self.assertEqual((entry["kind"], entry["lights"], entry["by"]), ("signal", ["Door light"], "Busy"))
        self.assertEqual(self.m.can_undo(), before)

    def test_not_one_for_every_look(self):
        self.b.busy(30)
        for _ in range(5):
            self.tick(60)
        self.assertEqual(self.notes(), ["Busy until " + at(WALL + 30 * 60)])

    def test_a_new_time_is_told_again(self):
        self.b.busy(30)
        self.b.busy(60)
        self.assertEqual(self.notes(), ["Busy until " + at(WALL + 30 * 60), "Busy until " + at(WALL + 60 * 60)])

    def test_free_when_nothing_was_shown_tells_nothing(self):
        self.b.free()
        self.assertEqual(self.notes(), [])


class Overview(Rig):
    def items(self):
        return [i for i in automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12, 0)) if i["id"] == "busy"]

    def test_a_chosen_light_alone_is_not_something_that_is_on(self):
        self.assertEqual(self.items(), [])

    def test_it_is_there_while_you_are_busy(self):
        self.b.busy(30)
        (item,) = self.items()
        self.assertEqual((item["title"], item["go"]), ("Busy light", "busy"))
        self.assertEqual(item["detail"], f"Busy until {at(WALL + 30 * 60)}: Door light is red.")

    def test_it_is_there_while_the_call_option_is_on(self):
        self.settings(busy_call=True)
        (item,) = self.items()
        self.assertEqual(item["detail"], "Door light turns red while you're on a call (a camera or microphone in use).")

    def test_both_at_once(self):
        self.settings(busy_call=True)
        self.b.busy()
        self.assertEqual(self.items()[0]["detail"],
                         "Busy: Door light is red. Door light turns red while you're on a call (a camera or microphone in use).")

    def test_free_with_the_green_is_there_and_without_it_is_not(self):
        self.b.free()
        self.assertEqual(self.items(), [])
        self.settings(busy_free=True)
        self.assertEqual(self.items()[0]["detail"], "You're free: Door light is a soft green.")

    def test_without_a_light_it_is_never_there(self):
        self.settings(busy_call=True, busy_light="")
        self.assertEqual(self.items(), [])

    def test_a_damaged_setting_does_not_raise(self):
        self.settings(busy_light=["x"], busy_call="yes")
        self.assertEqual(self.items(), [])

    def test_its_place_is_after_the_mute_and_before_the_internet(self):
        names = [f.__name__ for f in ITEMS]
        self.assertEqual(names.index("busy_light"), names.index("mic_mute") + 1)
        self.assertEqual(names.index("internet_down"), names.index("busy_light") + 1)


class Settings(Rig):
    def api(self):
        return Api(SimpleNamespace(config=self.config, manager=self.m))

    def test_the_defaults_are_off_and_no_light(self):
        s = DEFAULTS["settings"]
        self.assertEqual((s["busy_light"], s["busy_free"], s["busy_call"]), ("", False, False))

    def test_the_manager_has_one_and_stops_it(self):
        real = DeviceManager(Config(Path(self.tmp.name) / "other.json"))
        self.assertIsInstance(real.busy, Busy)
        real.busy.stop()
        real._stop.set()

    def test_the_light_is_checked(self):
        api = self.api()
        self.assertTrue(api.set_setting("busy_light", "desk")["ok"])
        self.assertEqual(self.config["settings"]["busy_light"], "desk")
        self.assertFalse(api.set_setting("busy_light", "nothing:here")["ok"])
        self.assertEqual(self.config["settings"]["busy_light"], "desk")
        self.assertTrue(api.set_setting("busy_light", "")["ok"])
        self.assertEqual(self.config["settings"]["busy_light"], "")
        for bad in (5, ["desk"], {"a": 1}):
            self.assertFalse(api.set_setting("busy_light", bad)["ok"] and self.config["settings"]["busy_light"] != "", bad)

    def test_the_switches_take_on_and_off_only(self):
        api = self.api()
        for key in ("busy_free", "busy_call"):
            self.assertTrue(api.set_setting(key, True)["ok"])
            self.assertIs(self.config["settings"][key], True)
            for bad in ("abc", 40, None, [], "true"):
                self.assertFalse(api.set_setting(key, bad)["ok"], (key, bad))
            self.assertIs(self.config["settings"][key], True)

    def test_choosing_the_light_through_the_api_tells_the_watcher(self):
        api = self.api()
        self.b.said = "busy"                        # (as if you were busy on a light that is no longer the chosen one)
        self.assertTrue(api.set_setting("busy_light", "")["ok"])
        self.assertEqual(self.b.said, "")

    def test_the_call_option_through_the_api_is_looked_at_at_once(self):
        api = self.api()
        self.settings(busy_call=False)
        self.call = True
        self.assertTrue(api.set_setting("busy_call", True)["ok"])
        self.assertEqual(self.b.state(), ("busy", "call"))
        self.assertTrue(api.set_setting("busy_call", False)["ok"])
        self.assertEqual(self.b.state(), ("", ""))

    def test_the_color_blind_setting_recolors_the_light_that_shows_it(self):
        api = self.api()
        self.b.busy()
        self.assertTrue(api.set_setting("colorblind_signals", True)["ok"])
        self.assertEqual(self.last().color, "#d55e00")

    def test_the_calls_of_the_window(self):
        api = self.api()
        r = api.set_busy(30)
        self.assertTrue(r["ok"])
        self.assertEqual(r["result"]["text"], "Busy until " + at(WALL + 30 * 60))
        self.assertEqual(api.set_busy(None)["result"]["text"], "Busy")
        self.assertEqual(api.set_free()["result"]["text"], "Free")
        for bad in (0, 481, "x", True, 2.5, [1]):
            self.assertFalse(api.set_busy(bad)["ok"], bad)
        self.assertEqual(self.b.state(), ("free", "you"))           # (a refused one changes nothing)

    def test_the_calls_without_a_light_say_what_to_do(self):
        self.settings(busy_light="")
        api = self.api()
        for call in (lambda: api.set_busy(30), api.set_free):
            r = call()
            self.assertFalse(r["ok"])
            self.assertIn("Choose a light", r["error"])

    def test_the_state_of_the_window_has_it(self):
        app = SimpleNamespace(config=self.config, manager=self.m)
        d = self.m.busy.describe()
        self.assertEqual(sorted(d), ["call", "choices", "free", "light", "on", "shown", "source", "state", "text", "until"])
        self.assertIn('"busy": self._m.busy.describe()', (SRC / "api.py").read_text(encoding="utf-8"))
        self.assertIs(app.manager, self.m)

    def test_the_report_names_it(self):
        self.assertIn("busy light", (SRC / "diagnostics.py").read_text(encoding="utf-8"))
        self.assertIn("door", self.b.summary())


class Links(Rig):
    """/do/busy, /do/busy/<minutes> and /do/free: the same key and the same checks as every other link."""

    def setUp(self):
        super().setUp()
        self.r = Remote(self.m, self.config, host="127.0.0.1")

    def tearDown(self):
        self.r.stop()
        super().tearDown()

    def link(self, *parts):
        return self.r.link(list(parts))

    def test_busy_and_free(self):
        self.assertEqual(self.link("busy"), (200, {"ok": True, "action": "busy"}))
        self.assertEqual(self.b.state(), ("busy", "you"))
        self.assertEqual(self.link("free"), (200, {"ok": True, "action": "free"}))
        self.assertEqual(self.b.state(), ("free", "you"))

    def test_busy_for_minutes(self):
        self.assertEqual(self.link("busy", "30"), (200, {"ok": True, "action": "busy/30"}))
        self.assertEqual(self.b.line(), "Busy until " + at(WALL + 30 * 60))
        self.tick(30 * 60)
        self.assertEqual(self.b.state(), ("", ""))

    def test_a_slash_at_the_end_is_fine(self):
        self.assertEqual(self.link("busy", "")[0], 200)
        self.assertEqual(self.link("free", "")[0], 200)

    def test_the_minutes_are_checked(self):
        for bad, words in (("0", "Choose between 1 and 480"), ("481", "Choose between 1 and 480"), ("99999", "Minutes must be a number"),
                           ("abc", "Minutes must be a number"), ("-5", "Minutes must be a number"), ("3.5", "Minutes must be a number"),
                           ("٣", "Minutes must be a number"), ("30 ", "Minutes must be a number")):
            with self.subTest(bad=bad):
                code, body = self.link("busy", bad)
                self.assertEqual(code, 400, bad)
                self.assertFalse(body["ok"])
                self.assertIn(words, body["error"])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.b.state(), ("", ""))

    def test_too_many_parts_or_unknown_words_are_unknown_actions(self):
        for parts in (("busy", "30", "extra"), ("free", "5"), ("busy", "30", "30"), ("busyy",), ("busy", "toggle")):
            with self.subTest(parts=parts):
                self.assertEqual(self.link(*parts)[0], 400 if parts == ("busy", "toggle") else 404)
        self.assertEqual(self.sent, [])

    def test_without_a_light_it_says_so_and_changes_nothing(self):
        self.settings(busy_light="")
        for parts in (("busy",), ("busy", "30"), ("free",)):
            code, body = self.link(*parts)
            self.assertEqual(code, 409)
            self.assertIn("Choose a light for busy", body["error"])
        self.assertEqual(self.sent, [])

    def test_it_is_no_step_of_undo(self):
        before = self.m.can_undo()
        self.link("busy")
        self.link("free")
        self.assertEqual(self.m.can_undo(), before)

    def test_the_key_is_needed_over_http_and_the_right_one_works(self):
        self.r.set_on(True)
        base, key = self.r.url().split("/?")[0], self.r.settings["token"]

        def get(path, k):
            try:
                with urllib.request.urlopen(f"{base}/do/{path}?k={k}", timeout=5) as resp:
                    return resp.status, json.loads(resp.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        self.assertEqual(get("busy/30", "wrong")[0], 403)
        self.assertEqual(get("busy", "")[0], 403)
        self.assertEqual(self.sent, [])
        self.assertEqual(get("busy/30", key), (200, {"ok": True, "action": "busy/30"}))
        self.assertEqual(self.b.state(), ("busy", "you"))
        self.assertEqual(get("free", key), (200, {"ok": True, "action": "free"}))

    def test_the_setup_page_offers_the_links(self):
        text = (UI / "setup.js").read_text(encoding="utf-8")
        for needle in ('["busy", "I\'m busy', '["busy/30", "Busy for 30 minutes', '["free", "I\'m free"]'):
            self.assertIn(needle, text, needle)


class Phone(Rig):
    def setUp(self):
        super().setUp()
        self.r = Remote(self.m, self.config, host="127.0.0.1")

    def tearDown(self):
        self.r.stop()
        super().tearDown()

    def test_the_toggle_the_minutes_and_free(self):
        self.r.act({"do": "busy", "action": "toggle"})
        self.assertEqual(self.b.state(), ("busy", "you"))
        self.r.act({"do": "busy", "action": "toggle"})
        self.assertEqual(self.b.state(), ("free", "you"))
        self.r.act({"do": "busy", "action": "busy", "minutes": 45})
        self.assertEqual(self.b.line(), "Busy until " + at(WALL + 45 * 60))
        self.r.act({"do": "busy", "action": "free"})
        self.assertEqual(self.b.state(), ("free", "you"))

    def test_odd_requests_are_refused_with_our_words(self):
        for req in ({"do": "busy"}, {"do": "busy", "action": "explode"}, {"do": "busy", "action": 5}, {"do": "busy", "action": "busy", "minutes": 0},
                    {"do": "busy", "action": "busy", "minutes": "x"}, {"do": "busy", "action": "busy", "minutes": [30]}):
            with self.subTest(req=req), self.assertRaises(ValueError):
                self.r.act(req)
        self.assertEqual(self.sent, [])

    def test_without_a_light_it_says_what_to_do(self):
        self.settings(busy_light="")
        with self.assertRaisesRegex(ValueError, "Choose a light"):
            self.r.act({"do": "busy", "action": "toggle"})

    def test_it_is_no_step_of_undo(self):
        before = self.m.can_undo()
        self.r.act({"do": "busy", "action": "busy"})
        self.assertEqual(self.m.can_undo(), before)

    def test_the_state_tells_the_phone(self):
        self.assertEqual(self.r.state()["busy"]["state"], "")
        self.r.act({"do": "busy", "action": "busy", "minutes": 30})
        s = self.r.state()["busy"]
        self.assertEqual((s["on"], s["state"], s["text"]), (True, "busy", "Busy until " + at(WALL + 30 * 60)))
        self.settings(busy_light="")
        self.assertFalse(self.r.state()["busy"]["on"])

    def test_the_page_has_the_button_and_asks_the_authenticated_api(self):
        page = (UI / "phone.html").read_text(encoding="utf-8")
        for needle in ('id="busy"', 'role="switch"', 'act({ do: "busy", action: "toggle" })', '"soundalerts", "busy"', "s.busy"):
            self.assertIn(needle, page, needle)

    @unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
    def test_the_sample_backend_of_the_phone_page_does_the_same(self):
        def mock_run(search):
            out = subprocess.run(["node", str(Path(__file__).parent / "busy_mock_runner.js"), str(UI / "phone-mock.js"), search],
                                 capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
            return json.loads(out)
        searches = ("?mock", "?mock&busy", "?mock&busy=call", "?mock&busy=nolight")
        with ThreadPoolExecutor(len(searches)) as pool:        # (four separate Node starts: no reason to wait for them in turn)
            got, busy, call, nolight = pool.map(mock_run, searches)
        self.assertNotIn("error", got)
        self.assertEqual((got["first"]["on"], got["first"]["state"]), (True, ""))
        self.assertEqual(got["toggle"]["state"], "busy")
        self.assertEqual(got["toggleAgain"]["state"], "free")
        self.assertTrue(got["minutes"]["text"].startswith("Busy until "))
        self.assertEqual(got["free"]["state"], "free")
        self.assertFalse(got["badMinutes"]["ok"])
        self.assertFalse(got["badAction"]["ok"])
        self.assertFalse(got["canUndo"])
        self.assertEqual(busy["first"]["state"], "busy")
        self.assertEqual(call["first"]["text"], "Busy: on a call")
        self.assertFalse(nolight["first"]["on"])


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class CtrlK(unittest.TestCase):
    """The parser in commands.js, run with Node: "busy", "busy 45", "free"."""

    def labels(self, *texts):
        got = run(list(texts))
        return {t: [c["label"] for c in got[t]] for t in texts}

    def test_busy_and_busy_for_a_time(self):
        got = run(["busy", "busy 45", "i'm busy", "im busy 30 min", "busy for an hour", "busy 1h", "busy 1.5 hours", "busy half an hour",
                   "BUSY 480", "busy 1", "I'm busy for 2 hours"])
        wanted = {"busy": ("I'm busy", None), "busy 45": ("Busy for 45 minutes", 45), "i'm busy": ("I'm busy", None),
                  "im busy 30 min": ("Busy for 30 minutes", 30), "busy for an hour": ("Busy for 1 hour", 60), "busy 1h": ("Busy for 1 hour", 60),
                  "busy 1.5 hours": ("Busy for 1 hour 30 minutes", 90), "busy half an hour": ("Busy for 30 minutes", 30),
                  "BUSY 480": ("Busy for 8 hours", 480), "busy 1": ("Busy for 1 minute", 1), "I'm busy for 2 hours": ("Busy for 2 hours", 120)}
        for text, (label, minutes) in wanted.items():
            with self.subTest(text=text):
                self.assertEqual(got[text][0]["label"], label)
                self.assertEqual(got[text][0]["action"], {"type": "busy", "minutes": minutes})

    def test_free(self):
        got = run(["free", "i'm free", "im free", "not busy", "stop busy", "end busy", "I am free", "cancel busy"])
        for text, found in got.items():
            with self.subTest(text=text):
                self.assertEqual((found[0]["label"], found[0]["action"]), ("I'm free", {"type": "free"}))

    def test_not_free_is_busy(self):
        got = run(["not free"])
        self.assertEqual(got["not free"][0]["action"], {"type": "busy", "minutes": None})

    def test_what_is_not_a_time_or_not_clear_is_no_busy_command(self):
        texts = ["busy 0", "busy 481", "busy 600", "busy 2.5", "busy tea", "busy and free", "busy 30 seconds", "busy red", "desk busy", "free pizza",
                 "busy 99999", "stop busy 5"]
        got = run(texts)
        for text in texts:
            with self.subTest(text=text):
                self.assertFalse([c for c in got[text] if c["action"]["type"] in ("busy", "free")], got[text])

    def test_other_commands_are_as_they_were(self):
        got = run(["sleep 45", "countdown 10 tea", "focus", "pause 1h", "desk red", "dim"])
        self.assertEqual(got["sleep 45"][0]["action"]["type"], "sleep")
        self.assertEqual(got["countdown 10 tea"][0]["action"]["type"], "countdown")
        self.assertEqual(got["desk red"][0]["action"]["type"], "color")

    def test_the_context_is_not_needed(self):
        got = run(["busy"], ctx={"presets": [], "groups": [], "lights": [], "effects": []})
        self.assertEqual(got["busy"][0]["action"], {"type": "busy", "minutes": None})
        self.assertEqual(CTX["groups"][0]["name"], "Desk")


class Hotkey(unittest.TestCase):
    def test_it_is_an_action_without_a_key_until_you_give_it_one(self):
        self.assertEqual(hotkeys.DEFAULTS["busy"], "")
        self.assertIn("busy", [a[0] for a in hotkeys.ACTIONS])
        self.assertEqual(hotkeys.keys_from({}, [])["busy"], "")

    def test_a_key_of_your_own_can_be_given(self):
        keys = hotkeys.keys_from({"hotkey_keys": {"busy": "Ctrl+Alt+B"}}, [])
        self.assertEqual(keys["busy"], "Ctrl+Alt+B")

    def test_the_press_toggles_through_the_manager(self):
        pressed = []
        m = SimpleNamespace(busy=SimpleNamespace(toggle=lambda: pressed.append(1)))
        hotkeys.Hotkeys(m)._pressed("busy")
        self.assertEqual(pressed, [1])

    def test_a_press_without_a_light_chosen_is_quiet(self):
        def refuse():
            raise ValueError("Choose a light for busy first")
        m = SimpleNamespace(busy=SimpleNamespace(toggle=refuse))
        hotkeys.Hotkeys(m)._pressed("busy")         # (no exception, no log of an error)

    def test_the_hotkey_glow_knows_the_kind(self):
        from glowstage.hotkeyglow import kind_of
        self.assertEqual(kind_of("busy"), "other")


class Tray(Rig):
    def test_the_menu_has_the_four_entries(self):
        item = by_text(build_items(self.m), "Busy")
        self.assertEqual([s.text for s in item.submenu.items], ["I'm busy", "Busy for 30 minutes", "Busy for an hour", "I'm free"])

    def test_they_do_what_they_say(self):
        item = by_text(build_items(self.m), "Busy")
        entries = {s.text: s for s in item.submenu.items}
        entries["I'm busy"](None)
        self.assertEqual(self.b.line(), "Busy")
        entries["Busy for 30 minutes"](None)
        self.assertEqual(self.b.line(), "Busy until " + at(WALL + 30 * 60))
        entries["Busy for an hour"](None)
        self.assertEqual(self.b.line(), "Busy until " + at(WALL + 3600))
        entries["I'm free"](None)
        self.assertEqual(self.b.state(), ("free", "you"))

    def test_without_a_light_they_are_greyed_out_and_say_where_to_choose_one(self):
        self.settings(busy_light="")
        item = by_text(build_items(self.m), "Busy")
        texts = [getattr(s, "text", None) for s in item.submenu.items]
        self.assertEqual(texts[:4], ["I'm busy", "Busy for 30 minutes", "Busy for an hour", "I'm free"])
        self.assertIn("Choose a light in Setup, Automatic", texts)
        self.assertFalse(any(s.enabled for s in item.submenu.items[:4]))
        item.submenu.items[0](None)                         # (a click that came in anyway: no error)
        self.assertEqual(self.sent, [])

    def test_the_tooltip_line_says_it_while_busy(self):
        from glowstage.tray import tray_lines
        self.assertFalse([l for l in tray_lines(self.m) if "Busy" in l])
        self.b.busy(30)
        self.assertIn("Busy until " + at(WALL + 30 * 60), tray_lines(self.m))


class Window(unittest.TestCase):
    """The window and the phone, read from their source: where the rows and buttons are, with the marks the jumps use."""

    @classmethod
    def setUpClass(cls):
        read = lambda name: (UI / name).read_text(encoding="utf-8")
        cls.setup, cls.app, cls.commands, cls.mock = read("setup.js"), read("app.js"), read("commands.js"), read("mock.js")
        cls.phone, cls.phone_mock = read("phone.html"), read("phone-mock.js")

    def test_the_setup_row_is_in_signals_with_its_mark(self):
        self.assertEqual(self.setup.count('"data-find": "busy"'), 1)
        body = self.setup[self.setup.index("function automaticSection()"):self.setup.index("function scheduleSection()")]
        signals_at = body.index('text: "Signals"')
        self.assertLess(signals_at, body.index("busyRows()"))
        self.assertLess(body.index("rainWatchRows()"), body.index("busyRows()"))
        self.assertLess(body.index("busyRows()"), body.index("When you're away or idle"))
        for heading in ("Games, videos and calls", "Music and apps", "Signals", "When you're away or idle"):
            self.assertEqual(body.count(f'text: "{heading}"'), 1, heading)

    def test_the_row_and_its_texts(self):
        fn = self.setup[self.setup.index("function busyRows()"):self.setup.index('/* "Sound alerts in light"')]
        for needle in ["Show when I'm busy", "Show a soft green when I'm free", "Show busy while I'm on a call", "I'm busy", "Busy for 30 minutes",
                       "Busy for an hour", "I'm free", 'save("busy_light"', 'save("busy_free"', 'save("busy_call"', 'say("set_busy", null)',
                       'say("set_busy", 30)', 'say("set_busy", 60)', 'say("set_free")', "Busy isn't remembered when Glowstage restarts",
                       "No light"]:
            self.assertIn(needle, fn, needle)
        self.assertIn('busy: ["on", "light", "text", "call", "free"]', self.setup)

    def test_home_shows_a_note_while_busy_with_a_way_out(self):
        for needle in ["busyNow", 'note-busy', 'text: "I\'m free", onclick: sayFree', "busyNow.text", "S.data.busy", "Busy isn't remembered"]:
            self.assertIn(needle, self.app, needle)
        self.assertIn('callRaw("set_busy"', self.app)
        self.assertIn('callRaw("set_free")', self.app)

    def test_ctrl_k_has_the_actions_the_command_and_the_setting(self):
        for needle in ['add(0, "I\'m busy"', 'add(0, "Busy for 30 minutes"', 'add(0, "Busy for an hour"', 'add(0, "I\'m free"', 'case "busy":', 'case "free":']:
            self.assertIn(needle, self.app, needle)
        self.assertIn("busyCommand", self.commands)
        self.assertIn('{ name: "Show when I\'m busy", where: "Setup · Automatic", go: "busy"', self.commands)
        self.assertIn('{ type: "busy", minutes', self.commands)

    def test_the_overview_goes_to_the_row(self):
        self.assertIn('"busy"', (SRC / "overview.py").read_text(encoding="utf-8"))

    def test_the_mock_has_it(self):
        for needle in ["?busy", "busy_light:", "busyMock", "set_busy:", "set_free:", '"Busy light"', "busy.on", '["busy", "I\'m busy, or I\'m free (the busy light)", ""]']:
            self.assertIn(needle, self.mock, needle)
        for needle in ["busy=call", "busy: r =>", "busyState", "Busy: on a call"]:
            self.assertIn(needle, self.phone_mock, needle)

    def test_the_hotkey_list_of_the_mock_has_the_actions_of_hotkeys_py(self):
        for action in hotkeys.ACTIONS:
            self.assertIn(f'["{action[0]}", "{action[1]}", "{action[2]}"]', self.mock, action[0])

    @unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
    def test_every_script_still_parses(self):
        for name in ("app.js", "setup.js", "commands.js", "mock.js", "phone-mock.js"):
            out = subprocess.run(["node", "--check", str(UI / name)], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, f"{name}: {out.stderr}")


if __name__ == "__main__":
    unittest.main()
