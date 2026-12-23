"""Calmer at night (showcalm.py): while quiet hours are on and inside their hours the light show runs as if
Soften flashes were on (no strobes, swells instead of flashes) at 60% of the slider's intensity, and glides
into and out of that. The clock is a datetime we hand in, the sound is a fake (no microphone, speaker or
sound device is opened) and the lights are fake strips."""

import contextlib
import datetime
import tempfile
import unittest
from pathlib import Path

from glowstage import showcalm
from glowstage.api import Api
from glowstage.config import Config, DEFAULTS
from glowstage.devices.base import Device
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.quiet import QuietHours
from glowstage.showcalm import FACTOR, RAMP, ShowCalm
from tests import test_api_inputs
from tests.test_flash_rule import FPS, brightness, flash_starts, worst_second

ROOT = Path(__file__).resolve().parent.parent
DARK, FULL = (0, 0, 0), (255, 255, 255)


def at(hour, minute=0, second=0):
    return datetime.datetime(2026, 11, 28, hour, minute, second)


class FakeStrip(Device):
    def __init__(self, dev_id):
        super().__init__(dev_id, dev_id)
        self.online, self.streaming, self.pixel_count = True, True, 4
        self.frames = []

    def apply(self, state):
        pass

    def send_frame(self, colors):
        self.frames.append(colors)


class InTheEngine(unittest.TestCase):
    """The engine drawing the light show on one fake strip, a fake show director and a clock we move."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.d = FakeStrip("a")
        self.m._register(self.d)
        self.m.update(None, {"on": True, "mode": "effect", "effect": "music_show", "speed": 80})
        self.e = self.m.engine
        self.e.show.update = self.fake_show
        self.e.audio._ensure_thread = lambda: None      # (the light show asks for the sound: no listening thread here)
        self.clock = at(12)
        self.m.quiet = QuietHours(self.m, clock=lambda: self.clock)
        self.given = []                                 # (intensity, strobe) the director was given, each frame
        self.t = 1000.0
        self.look = FULL

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def fake_show(self, heard, now, intensity, strobe, sync):
        self.given.append((intensity, strobe))
        return {}

    def quiet(self, on=True, **kw):
        self.m.config["settings"]["quiet_hours"] = {"on": on, "from": "23:00", "to": "07:00", "baby": True,
                                                    "scripts": False, "same_as_night": False, **kw}

    def run_frames(self, n, look=None, seconds=None):
        """n frames at FPS (or the frames of `seconds`); each draws the look `look` (a color, or a function of the frame number)."""
        n = round(seconds * FPS) if seconds is not None else n
        out = []
        real = EFFECTS["music_show"].render
        for k in range(n):
            what = look if look is not None else self.look
            color = what(k) if callable(what) else what
            EFFECTS["music_show"].render = lambda *a, c=color: [c] * 4
            try:
                self.e._frame(self.t)
            finally:
                EFFECTS["music_show"].render = real
            out.append(self.d.frames[-1][0])
            self.t += 1 / FPS
        return out

    # ---- the rule ------------------------------------------------------------------------------

    def test_by_day_nothing_changes(self):
        self.quiet()
        self.run_frames(3)
        self.assertEqual(self.given[-1], (0.8, True))

    def test_inside_quiet_hours_no_strobes_and_a_lower_intensity(self):
        self.quiet()
        self.clock = at(23, 30)
        self.run_frames(3)
        intensity, strobe = self.given[-1]
        self.assertFalse(strobe)
        self.assertAlmostEqual(intensity, 0.8 * FACTOR)
        self.assertLess(intensity, 0.8)

    def test_a_show_that_starts_in_the_night_is_calm_from_its_first_frame(self):
        self.quiet()
        self.clock = at(2)
        self.run_frames(1)
        self.assertAlmostEqual(self.given[0][0], 0.8 * FACTOR)
        self.assertFalse(self.given[0][1])

    def test_quiet_hours_off_means_unchanged(self):
        self.quiet(on=False)
        self.clock = at(2)
        self.run_frames(3)
        self.assertEqual(self.given[-1], (0.8, True))

    def test_the_setting_off_means_unchanged(self):
        self.quiet()
        self.m.config["settings"]["show_calmer_night"] = False
        self.clock = at(2)
        self.run_frames(3)
        self.assertEqual(self.given[-1], (0.8, True))

    def test_the_strobe_setting_off_stays_off_by_day(self):
        self.quiet()
        self.m.config["settings"]["show_strobe"] = False
        self.run_frames(2)
        self.assertFalse(self.given[-1][1])

    def test_the_night_window_over_midnight_and_its_edges(self):
        self.quiet()
        for when, calm in ((at(22, 59), False), (at(23, 0), True), (at(6, 59), True), (at(7, 0), False)):
            self.clock = when
            self.setUp_level_snap()
            self.run_frames(1)
            self.assertEqual(not self.given[-1][1], calm, when)

    def setUp_level_snap(self):
        self.e.showcalm._at = None      # (as if the show had just started)

    def test_the_other_lights_are_not_softened(self):
        """Only the lights that run the show are softened: a rainbow next to it still jumps."""
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "speed": 50})
        self.quiet()
        self.clock = at(2)
        self.run_frames(1)      # (no show: nothing calm is asked for)
        self.assertEqual(self.e.showcalm.level, 0.0)
        self.assertEqual(self.given, [])

    def test_a_light_that_shows_what_the_show_shows_swells_too(self):
        """A lamp set to "Same as" a show light (straight or through another lamp) would flash with every beat
        while the show's own lights swell: it is softened at night as well."""
        lamp, far = FakeStrip("lamp"), FakeStrip("far")
        self.m._register(lamp)
        self.m._register(far)
        self.m.update(["lamp"], {"on": True, "mode": "effect", "effect": "follow", "follow": "a"})
        self.m.update(["far"], {"on": True, "mode": "effect", "effect": "follow", "follow": "lamp"})
        blink = lambda k: FULL if (k // 3) % 2 == 0 else DARK
        self.quiet()
        self.run_frames(60, look=blink)
        by_day = [brightness(f[0])[0] for f in lamp.frames]
        self.assertGreater(len(flash_starts(by_day)), 5)            # (by day it flashes with the show)
        lamp.frames.clear()
        far.frames.clear()
        self.clock = at(2)
        self.e.showcalm._at = None
        self.run_frames(60, look=blink)
        for light in (lamp, far):
            night = [brightness(f[0])[0] for f in light.frames][12:]
            self.assertEqual(flash_starts(night), [], light.id)
            self.assertLess(max(night), 0.9, light.id)

    # ---- the swell and the boundary ------------------------------------------------------------

    def test_beats_swell_in_the_night_and_flash_by_day(self):
        blink = lambda k: FULL if (k // 3) % 2 == 0 else DARK       # (five flashes a second, as a strobe would)
        self.quiet()
        day = [brightness(c)[0] for c in self.run_frames(60, look=blink)]
        self.clock = at(2)
        self.e.showcalm._at = None
        night = [brightness(c)[0] for c in self.run_frames(60, look=blink)][10:]     # (the first frames are the look itself: the swell starts from it)
        self.assertGreater(len(flash_starts(day)), 5)               # (the detector sees the day's flashes)
        self.assertEqual(flash_starts(night), [])                   # ... and no flash at night: a swell
        self.assertLessEqual(worst_second(flash_starts(night)), 3)
        self.assertLess(max(night), 0.9)                            # (a 0.1 s beat never reaches full)

    def test_the_hours_starting_while_the_show_runs_glides(self):
        self.quiet()
        self.clock = at(22, 59, 50)
        self.run_frames(FPS)                                        # (a second by day)
        self.clock = at(23, 0)
        steps = []
        for _ in range(round((RAMP + 5) * FPS)):
            self.run_frames(1)
            steps.append(self.given[-1][0])
        diffs = [abs(b - a) for a, b in zip([0.8] + steps, steps)]
        self.assertLess(max(diffs), 0.8 * (1 - FACTOR) / RAMP / FPS * 1.01 + 1e-9)     # (never more than one slow step)
        self.assertAlmostEqual(steps[-1], 0.8 * FACTOR)
        self.assertFalse(self.given[-1][1])
        self.assertAlmostEqual(steps[round(RAMP * FPS / 2)], 0.8 * (1 - (1 - FACTOR) / 2), places=1)   # (halfway on the way)

    def test_the_hours_ending_glide_back_and_the_strobes_wait_for_it(self):
        self.quiet()
        self.clock = at(6, 59, 50)
        self.run_frames(FPS)
        self.assertFalse(self.given[-1][1])
        self.clock = at(7, 0)
        out = []
        for _ in range(round((RAMP + 5) * FPS)):
            self.run_frames(1)
            out.append(self.given[-1])
        diffs = [abs(b[0] - a[0]) for a, b in zip([self.given[0]] + out, out)]
        self.assertLess(max(diffs), 0.8 * (1 - FACTOR) / RAMP / FPS * 1.01 + 1e-9)
        self.assertFalse(out[FPS][1])                               # (still calm a second later)
        self.assertEqual(out[-1], (0.8, True))                      # (lively again at the end)

    def test_no_light_jumps_at_the_boundary(self):
        """A steady look keeps its brightness across the start and the end of the hours; a beat only swells."""
        self.quiet()
        self.clock = at(22, 59, 59)
        before = self.run_frames(FPS // 2, look=FULL)
        self.clock = at(23, 0)
        after = self.run_frames(FPS * 2, look=FULL)
        series = [brightness(c)[0] for c in before + after]
        self.assertLess(max(abs(b - a) for a, b in zip(series, series[1:])), 0.01)
        self.clock = at(7, 0)
        after = self.run_frames(FPS * 2, look=FULL)
        series = [brightness(c)[0] for c in after]
        self.assertLess(max(abs(b - a) for a, b in zip(series, series[1:])), 0.01)

    def test_the_night_limits_ceiling_still_applies(self):
        self.quiet()
        self.clock = at(2)
        self.d.cap = 30
        out = self.run_frames(20, look=FULL)
        self.assertLessEqual(max(max(c) for c in out), round(255 * 0.30) + 1)


class Pieces(unittest.TestCase):
    def test_the_level_is_the_target_without_a_show_before(self):
        class M:
            config = {"settings": {}}
            quiet = type("Q", (), {"active": lambda s: True, "settings": {"on": True}, "until": lambda s: at(7)})()
        c = ShowCalm(M())
        self.assertEqual(c.update(10.0), 1.0)
        self.assertEqual(c.update(500.0), 1.0)          # (a long gap: starts at the target)

    def test_the_intensity_at_each_level(self):
        self.assertAlmostEqual(ShowCalm.intensity(1.0, 1.0), FACTOR)
        self.assertAlmostEqual(ShowCalm.intensity(0.5, 1.0), 0.5 * FACTOR)
        self.assertEqual(ShowCalm.intensity(0.7, 0.0), 0.7)
        self.assertLess(ShowCalm.intensity(0.7, 0.4), 0.7)


class State(unittest.TestCase):
    """The data the Light show page's note reads (describe), and the setting's default and check."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.clock = at(12)
        self.m.quiet = QuietHours(self.m, clock=lambda: self.clock)

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def quiet(self, on=True):
        self.m.config["settings"]["quiet_hours"] = {"on": on, "from": "23:00", "to": "07:00", "baby": True,
                                                    "scripts": False, "same_as_night": False}

    def test_quiet_hours_off_it_follows_them(self):
        self.assertEqual(self.m.engine.showcalm.describe(), {"on": True, "quietOn": False, "active": False, "until": ""})

    def test_by_day_it_is_not_in_effect(self):
        self.quiet()
        self.assertEqual(self.m.engine.showcalm.describe(), {"on": True, "quietOn": True, "active": False, "until": ""})

    def test_at_night_it_says_until_when(self):
        self.quiet()
        self.clock = at(23, 30)
        self.assertEqual(self.m.engine.showcalm.describe(), {"on": True, "quietOn": True, "active": True, "until": "07:00"})

    def test_switched_off_it_is_not_in_effect(self):
        self.quiet()
        self.clock = at(23, 30)
        self.m.config["settings"]["show_calmer_night"] = False
        d = self.m.engine.showcalm.describe()
        self.assertFalse(d["on"])
        self.assertFalse(d["active"])

    def test_the_default_is_on(self):
        self.assertIs(DEFAULTS["settings"]["show_calmer_night"], True)
        self.assertIs(self.m.config["settings"]["show_calmer_night"], True)

    def test_the_state_the_window_gets_carries_it(self):
        src = (ROOT / "glowstage" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"showCalm": self._m.engine.showcalm.describe()', src)

    def test_the_setting_is_checked_like_the_other_switches(self):
        src = (ROOT / "glowstage" / "api.py").read_text(encoding="utf-8")
        self.assertIn("isinstance(DEFAULTS[\"settings\"].get(key), bool)", src)       # (a switch must be on or off)
        self.assertEqual(showcalm.KEY, "show_calmer_night")


class Validation(unittest.TestCase):
    """The setting through the real Api, built the way test_api_inputs builds it (no light, service or window is real)."""
    stubs, build = test_api_inputs.ApiInputs.stubs, test_api_inputs.ApiInputs.build

    def test_on_or_off_and_nothing_else(self):
        with contextlib.ExitStack() as stack:
            for patch in self.stubs():
                stack.enter_context(patch)
            app, _ = self.build()
            api = Api(app)
            self.assertTrue(api.set_setting("show_calmer_night", False)["ok"])
            self.assertIs(app.config["settings"]["show_calmer_night"], False)
            self.assertTrue(api.set_setting("show_calmer_night", True)["ok"])
            self.assertIs(app.config["settings"]["show_calmer_night"], True)
            for bad in ("abc", 40, None, "true", [], {}):
                self.assertFalse(api.set_setting("show_calmer_night", bad)["ok"], bad)
            self.assertIs(app.config["settings"]["show_calmer_night"], True)
            self.assertEqual(api.get_state()["result"]["showCalm"], {"on": True, "quietOn": False, "active": False, "until": ""})


class Wiring(unittest.TestCase):
    """The pieces of the window, by reading the sources (the browser isn't run here)."""

    def read(self, *path):
        return (ROOT.joinpath(*path)).read_text(encoding="utf-8")

    def test_the_light_show_page_has_the_switch_and_the_note(self):
        html = self.read("glowstage", "ui", "index.html")
        self.assertIn('id="show-calm"', html)
        self.assertIn('data-find="show_calmer_night"', html)
        self.assertIn("Calmer at night", html)
        self.assertIn('id="show-calm-note"', html)
        self.assertLess(html.index('id="show-strobe"'), html.index('id="show-calm"'))      # (near the strobe)

    def test_the_page_says_it_follows_quiet_hours_and_the_note(self):
        js = self.read("glowstage", "ui", "app.js")
        self.assertIn('"Needs quiet hours"', js)      # (with "Set them" beside it: the way there, tests/test_show_join.py)
        self.assertIn("Set quiet hours in Setup → Schedule.", self.read("glowstage", "ui", "index.html"))
        self.assertIn("Calmer now: quiet hours until ${calm.until}", js)
        self.assertIn("Off tonight: the show is calmer in quiet hours", js)        # (the strobe switch says why it rests)
        self.assertIn('"set_setting", "show_calmer_night"', js)
        self.assertIn("S.data.showCalm", js)

    def test_the_quiet_hours_hint_mentions_the_show(self):
        js = self.read("glowstage", "ui", "setup.js")
        self.assertIn("The light show is calmer in these hours too", js)
        self.assertIn("Calmer at night", js)

    def test_ctrl_k_finds_it(self):
        js = self.read("glowstage", "ui", "commands.js")
        self.assertIn('name: "Calmer light show at night"', js)
        self.assertIn('go: "show:#show-calm"', js)

    def test_the_mock_shows_the_note_with_nightshow(self):
        js = self.read("glowstage", "ui", "mock.js")
        self.assertIn("?nightshow", js)
        self.assertIn("/[?&]nightshow\\b/", js)
        self.assertIn("showCalm:", js)
        self.assertIn('until: NIGHTSHOW ? "07:00" : ""', js)

    def test_the_engine_uses_it(self):
        src = self.read("glowstage", "engine.py")
        self.assertIn("ShowCalm.intensity(", src)
        self.assertIn("and not soft and not calm", src)


if __name__ == "__main__":
    unittest.main()
