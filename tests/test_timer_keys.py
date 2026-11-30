"""The focus and sleep timers on the F-keys of a keyboard (timerkeys.py). Nothing here touches real
lights: the keyboards are recorders, and the timers are set by hand on a clock of the test's own."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage.api import Api
from glowstage.colors import hex_to_rgb, scale
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from glowstage.timerkeys import BREAK, SLEEP, WORK, TimerKeys, left_of, row_leds
from glowstage.volume import UNLIT, bar
from tests import test_lock_keys as lk

LOOK = (10, 20, 30)


class FindingTheRow(unittest.TestCase):
    def test_the_gx87_has_f1_to_f12_left_to_right(self):
        kb = lk.qmk()
        keys = row_leds(kb)
        self.assertEqual(len(keys), 12)
        xs = [kb.fixture["geometry"][i][0] for i in keys]
        self.assertEqual(xs, sorted(xs))

    def test_openrgb_by_name(self):
        names = ["Key: Escape"] + [f"Key: F{i}" for i in range(1, 13)]
        self.assertEqual(row_leds(lk.openrgb(names)), list(range(1, 13)))

    def test_razer_grid(self):
        self.assertEqual(row_leds(lk.razer()), [c * 6 for c in range(3, 15)])

    def test_a_board_without_most_of_the_row_gets_nothing(self):
        self.assertEqual(row_leds(lk.openrgb([f"Key: F{i}" for i in range(1, 6)])), [])
        self.assertEqual(row_leds(lk.Keyboard("wled:1", "wled", 60)), [])


class HowMuchIsLeft(unittest.TestCase):
    def test_left_of(self):
        self.assertEqual(left_of(100, 200, 100), 1.0)
        self.assertEqual(left_of(100, 200, 150), 0.5)
        self.assertEqual(left_of(100, 200, 250), 0.0)
        self.assertEqual(left_of(100, 200, 50), 1.0)
        self.assertEqual(left_of(100, 100, 100), 0.0)


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now = 10_000.0
        self.tk = self.m.timerkeys = TimerKeys(self.m, clock=lambda: self.now)
        self.kb = lk.qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.tk.stop()
        self.m.focus.stop()
        self.m.sleep.stop()
        self.m.volume.stop()
        self.m.micmute.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def focus(self, phase="work", minutes_left=25.0, work=25, rest=5):
        f = self.m.focus
        f.phase, f.work, f.rest = phase, work, rest
        f.at = self.now + minutes_left * 60

    def sleep(self, minutes=30, gone=0.0):
        s = self.m.sleep
        s.started = self.now - gone * 60
        s.until = s.started + minutes * 60

    def stream(self, brightness=100):
        self.kb.streaming = True
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                          "brightness": brightness})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return self.kb.frames[-1]

    def row(self, frame):
        return [frame[i] for i in row_leds(self.kb)]


class TheSetting(Setup):
    def test_off_by_default(self):
        self.assertFalse(Config(Path(self.tmp.name) / "fresh.json")["settings"]["timer_keys"])

    def test_off_shows_nothing_even_with_a_timer(self):
        self.focus()
        self.assertIsNone(self.tk.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("timer_keys", True)["ok"])
        self.assertTrue(self.m.config["settings"]["timer_keys"])
        self.assertTrue(api.set_setting("timer_keys", 0)["ok"])
        self.assertIs(self.m.config["settings"]["timer_keys"], False)

    def test_describe_and_the_report(self):
        self.assertEqual(self.tk.summary(), "off")
        self.settings(timer_keys=True)
        self.assertEqual([k["id"] for k in self.tk.describe()["keyboards"]], ["qmk:gx87"])
        self.assertIn("qmk:gx87", self.tk.summary())


class Showing(Setup):
    def setUp(self):
        super().setUp()
        self.settings(timer_keys=True)

    def test_no_timer_no_keys(self):
        self.assertIsNone(self.tk.overlay(self.kb, 100))
        self.assertFalse(self.tk.wanted())

    def test_a_fresh_focus_round_lights_the_whole_row_warm_white(self):
        self.focus(minutes_left=25)
        self.assertEqual(self.row(self.stream()), [WORK] * 12)

    def test_it_empties_as_the_minutes_go(self):
        self.focus(minutes_left=12.5)            # (half of 25)
        self.assertEqual(self.row(self.stream()), bar(0.5, False, 12, WORK))
        row = self.row(self.stream())
        self.assertEqual(row[:6], [WORK] * 6)
        self.assertEqual(row[6:], [scale(WORK, UNLIT)] * 6)

    def test_a_break_is_green(self):
        self.focus(phase="break", minutes_left=5, rest=5)
        self.assertEqual(self.row(self.stream()), [BREAK] * 12)

    def test_a_break_is_blue_with_colour_blind_friendly_signals_and_live(self):
        self.focus(phase="break", minutes_left=5, rest=5)
        self.assertEqual(self.row(self.stream()), [BREAK] * 12)
        self.settings(colorblind_signals=True)             # (switched on while the timer runs: the next frame)
        self.assertEqual(self.row(self.stream()), [hex_to_rgb("#56b4e9")] * 12)
        self.settings(colorblind_signals=False)
        self.assertEqual(self.row(self.stream()), [BREAK] * 12)

    def test_work_and_sleep_keep_their_colors_with_colour_blind_friendly_signals(self):
        self.settings(colorblind_signals=True)
        self.focus(minutes_left=25)
        self.assertEqual(self.row(self.stream()), [WORK] * 12)
        self.m.focus.phase = ""
        self.sleep(minutes=30, gone=15)
        self.assertEqual(self.row(self.stream()), bar(0.5, False, 12, SLEEP))

    def test_the_sleep_timer_is_amber(self):
        self.sleep(minutes=30, gone=15)
        self.assertEqual(self.row(self.stream()), bar(0.5, False, 12, SLEEP))

    def test_focus_goes_before_sleep(self):
        self.sleep(minutes=30)
        self.focus(minutes_left=25)
        self.assertEqual(self.row(self.stream())[0], WORK)

    def test_only_the_f_keys(self):
        self.focus()
        frame = self.stream()
        keys = set(row_leds(self.kb))
        self.assertEqual({c for i, c in enumerate(frame) if i not in keys}, {LOOK})

    def test_at_the_brightness_of_the_light(self):
        self.focus()
        self.assertEqual(self.row(self.stream(brightness=50)), [scale(WORK, 0.5)] * 12)

    def test_the_watcher_runs_only_while_a_timer_runs(self):
        self.assertFalse(self.tk.wanted())
        self.focus()
        self.assertTrue(self.tk.wanted())
        self.tk.sync()
        self.assertTrue(self.tk.running())
        self.m.focus.phase = ""
        deadline = time.monotonic() + 4
        while self.tk.running() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.tk.running())


class APlainColor(Setup):
    def setUp(self):
        super().setUp()
        self.settings(timer_keys=True)
        self.sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})

    def test_sent_again_only_when_the_bar_moves_enough_to_see(self):
        self.focus(minutes_left=25)
        self.tk.poll()
        self.assertEqual(len(self.sent), 1)
        self.now += 5                       # (5 s of 25 min: nothing to see)
        self.tk.poll()
        self.assertEqual(len(self.sent), 1)
        self.now += 60
        self.tk.poll()
        self.assertEqual(len(self.sent), 2)

    def test_and_once_more_when_the_timer_ends(self):
        self.focus()
        self.tk.poll()
        self.m.focus.phase = ""
        self.tk.poll()
        self.assertEqual(len(self.sent), 2)
        self.tk.poll()
        self.assertEqual(len(self.sent), 2)

    def test_its_frame_has_the_row(self):
        self.focus(minutes_left=25)
        self.kb.show_plain((0, 0, 255), self.m.states[self.kb.id])
        self.assertEqual(self.row(self.kb.frames[-1]), [WORK] * 12)

    def test_its_own_lighting_is_not_drawn_on(self):
        self.m._applied.discard(self.kb.id)
        self.focus()
        self.tk.poll()
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
