"""The volume on the number keys of a keyboard when it changes (volume.py). Nothing here reads or
changes the real volume: Windows is a fake, and the clock is the test's own."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import micmute, volume
from glowstage.api import Api
from glowstage.colors import scale
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from glowstage.volume import MUTED, MUTED_LEVEL, ROW, SHOW_FOR, UNLIT, WHITE, VolumeKeys, bar, row_leds
from tests import test_lock_keys as lk

LOOK = (10, 20, 30)


class FakeSpeakers:
    """The playback device as two numbers; `broken` makes every read fail."""

    def __init__(self, level=0.5, muted=False):
        self.level, self.muted, self.broken, self.reads = level, muted, False, 0

    def read(self):
        self.reads += 1
        if self.broken:
            raise OSError("no playback device")
        return self.level, self.muted


class FindingTheRow(unittest.TestCase):
    def test_the_gx87_has_the_whole_row_left_to_right(self):
        kb = lk.qmk()
        keys = row_leds(kb)
        self.assertEqual(len(keys), 10)
        xs = [kb.fixture["geometry"][i][0] for i in keys]
        self.assertEqual(xs, sorted(xs))

    def test_openrgb_by_the_names_it_gives(self):
        names = ["Key: Escape"] + [f"Key: {k}" for k in ROW] + ["Key: Number Pad 1"]
        self.assertEqual(row_leds(lk.openrgb(names)), list(range(1, 11)))

    def test_a_keyboard_with_only_some_of_the_row_gets_nothing(self):
        self.assertEqual(row_leds(lk.openrgb([f"Key: {k}" for k in "12345"])), [])

    def test_the_number_pad_is_not_the_row(self):
        self.assertEqual(row_leds(lk.openrgb([f"Key: Number Pad {k}" for k in ROW])), [])

    def test_razer_keyboard_grid(self):
        self.assertEqual(row_leds(lk.razer()), [c * 6 + 1 for c in range(2, 12)])

    def test_other_lights_get_nothing(self):
        self.assertEqual(row_leds(lk.Keyboard("wled:1", "wled", 60)), [])
        self.assertEqual(row_leds(lk.razer(type_id="mouse")), [])


class TheBar(unittest.TestCase):
    def test_nothing_and_everything(self):
        self.assertEqual(bar(0.0, False, 10, WHITE), [scale(WHITE, UNLIT)] * 10)
        self.assertEqual(bar(1.0, False, 10, WHITE), [WHITE] * 10)

    def test_the_key_it_ends_in_is_lit_as_far_as_it_is_filled(self):
        row = bar(0.45, False, 10, WHITE)
        self.assertEqual(row[:4], [WHITE] * 4)
        self.assertEqual(row[4], scale(WHITE, UNLIT + (1 - UNLIT) * 0.5))
        self.assertEqual(row[5:], [scale(WHITE, UNLIT)] * 5)

    def test_muted_is_a_red_row(self):
        self.assertEqual(bar(0.8, True, 10, WHITE), [scale(MUTED, MUTED_LEVEL)] * 10)

    def test_out_of_range_is_held_in(self):
        self.assertEqual(bar(1.7, False, 4, WHITE), [WHITE] * 4)
        self.assertEqual(bar(-1, False, 4, WHITE), [scale(WHITE, UNLIT)] * 4)

    def test_your_color(self):
        self.assertEqual(bar(1.0, False, 2, (0, 255, 100)), [(0, 255, 100)] * 2)


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now = 1000.0
        self.sp = FakeSpeakers()
        self.vk = self.m.volume = VolumeKeys(self.m, self.sp, clock=lambda: self.now)
        self.kb = lk.qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.vk.stop()
        self.m.micmute.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def stream(self, dev=None, brightness=100):
        """The light in effect mode, and one frame of the engine with the look drawing LOOK."""
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                      "brightness": brightness})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]

    def turn(self, level=None, muted=None):
        """The volume is changed (in Windows), and the watcher looks."""
        if level is not None:
            self.sp.level = level
        if muted is not None:
            self.sp.muted = muted
        self.vk.poll()

    def row(self, frame):
        return [frame[i] for i in row_leds(self.kb)]


class TheSetting(Setup):
    def test_off_by_default_in_white(self):
        s = Config(Path(self.tmp.name) / "fresh.json")["settings"]
        self.assertFalse(s["volume_keys"])
        self.assertEqual(s["volume_color"], "")

    def test_off_reads_nothing_and_shows_nothing(self):
        self.vk.sync()
        self.assertFalse(self.vk.running())
        self.vk.poll()
        self.turn(0.9)
        self.assertEqual(set(self.stream()), {LOOK})

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("volume_keys", True)["ok"])
        self.assertTrue(self.m.config["settings"]["volume_keys"])
        self.assertTrue(self.vk.showing())          # (switched on: you see once where it shows)
        self.assertTrue(api.set_setting("volume_color", "#00FF64")["ok"])
        self.assertEqual(self.m.config["settings"]["volume_color"], "#00ff64")
        self.assertFalse(api.set_setting("volume_color", "green")["ok"])
        self.assertEqual(self.m.config["settings"]["volume_color"], "#00ff64")
        self.assertTrue(api.set_setting("volume_keys", False)["ok"])
        self.assertFalse(self.vk.showing())

    def test_without_a_keyboard_it_isnt_wanted(self):
        self.m.devices.pop(self.kb.id)
        self.settings(volume_keys=True)
        self.assertFalse(self.vk.wanted())
        self.vk.sync()
        self.assertFalse(self.vk.running())

    def test_the_watcher_starts_and_stops(self):
        self.settings(volume_keys=True)
        self.vk.sync()
        self.assertTrue(self.vk.running())
        self.settings(volume_keys=False)
        deadline = time.monotonic() + 3
        while self.vk.running() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.vk.running())

    def test_describe_and_the_report(self):
        self.assertEqual(self.vk.summary(), "off")
        self.settings(volume_keys=True)
        d = self.vk.describe()
        self.assertTrue(d["on"])
        self.assertEqual([k["id"] for k in d["keyboards"]], ["qmk:gx87"])
        self.assertIn("qmk:gx87", self.vk.summary())


class Showing(Setup):
    def setUp(self):
        super().setUp()
        self.settings(volume_keys=True)
        self.vk.poll()              # (the first reading: only remembered)

    def test_starting_up_is_no_change(self):
        self.assertFalse(self.vk.showing())
        self.assertEqual(set(self.stream()), {LOOK})

    def test_a_change_fills_the_row(self):
        self.turn(0.7)
        row = self.row(self.stream())
        self.assertEqual(row, bar(0.7, False, 10, WHITE))
        self.assertEqual(row[:7], [WHITE] * 7)

    def test_only_the_number_keys(self):
        self.turn(0.7)
        frame = self.stream()
        keys = set(row_leds(self.kb))
        self.assertEqual({c for i, c in enumerate(frame) if i not in keys}, {LOOK})

    def test_a_tiny_wobble_is_no_change(self):
        self.turn(0.5 + volume.STEP / 2)
        self.assertFalse(self.vk.showing())

    def test_muting_shows_a_red_row(self):
        self.turn(muted=True)
        self.assertEqual(self.row(self.stream()), [scale(MUTED, MUTED_LEVEL)] * 10)

    def test_muting_shows_an_orange_row_with_colour_blind_friendly_signals(self):
        self.settings(colorblind_signals=True)
        self.turn(muted=True)
        self.assertEqual(self.row(self.stream()), [scale((255, 105, 0), MUTED_LEVEL)] * 10)
        self.settings(colorblind_signals=False)
        self.assertEqual(self.row(self.stream()), [scale(MUTED, MUTED_LEVEL)] * 10)

    def test_a_bar_that_is_not_muted_is_the_same_with_the_setting(self):
        self.assertEqual(bar(0.45, False, 10, WHITE, True), bar(0.45, False, 10, WHITE))
        self.assertEqual(bar(0.8, True, 10, WHITE, True), [scale((255, 105, 0), MUTED_LEVEL)] * 10)

    def test_it_goes_after_a_moment(self):
        self.turn(0.8)
        self.now += SHOW_FOR - 0.1
        self.vk.poll()
        self.assertTrue(self.vk.showing())
        self.now += 0.2
        self.assertIsNone(self.vk.overlay(self.kb, 100))      # (the frames stop showing it at once)
        self.vk.poll()
        self.assertEqual(self.vk.until, 0.0)
        self.assertEqual(set(self.stream()), {LOOK})

    def test_each_change_keeps_it_longer(self):
        self.turn(0.6)
        self.now += SHOW_FOR - 0.2
        self.turn(0.65)
        self.now += SHOW_FOR - 0.2
        self.assertTrue(self.vk.showing())
        self.assertEqual(self.row(self.stream()), bar(0.65, False, 10, WHITE))

    def test_at_the_brightness_of_the_light_and_in_your_color(self):
        self.settings(volume_color="#00ff64")
        self.turn(1.0)
        self.assertEqual(self.row(self.stream(brightness=50)), [scale((0, 255, 100), 0.5)] * 10)

    def test_other_lights_are_left_alone(self):
        other = lk.Keyboard("wled:1", "wled", 30)
        self.m._register(other)
        self.turn(0.9)
        self.assertEqual(set(self.stream(other)), {LOOK})

    def test_a_keyboard_without_the_row_is_left_alone(self):
        small = lk.openrgb(["Key: Escape", "Key: Caps Lock"])
        self.m._register(small)
        self.turn(0.9)
        self.assertEqual(set(self.stream(small)), {LOOK})

    def test_no_playback_device_shows_nothing_and_raises_nothing(self):
        self.sp.broken = True
        self.turn(0.2)
        self.turn(0.9)
        self.assertFalse(self.vk.showing())
        self.sp.broken = False
        self.turn()
        self.assertTrue(self.vk.showing())     # (back: the volume did change meanwhile)

    def test_together_with_the_lock_keys_and_the_mute(self):
        self.settings(lock_keys=True, lock_keys_which=["caps"], mic_mute_key="esc")
        self.m.locks._on = frozenset({"caps"})
        self.m.micmute.lit = True
        self.turn(1.0)
        frame = self.stream()
        leds = lk.find_leds(self.kb)
        self.assertEqual(frame[leds["caps"]], lk.WHITE)
        self.assertEqual(frame[micmute.key_leds(self.kb)["esc"]], micmute.RED)
        self.assertEqual(self.row(frame), [WHITE] * 10)


class APlainColor(Setup):
    def setUp(self):
        super().setUp()
        self.settings(volume_keys=True)
        self.sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})
        self.vk.poll()

    def test_is_sent_again_when_it_shows_and_when_it_goes(self):
        self.assertEqual(self.sent, [])
        self.turn(0.3)
        self.assertEqual(len(self.sent), 1)
        self.vk.poll()
        self.assertEqual(len(self.sent), 1)      # (nothing changed: nothing sent)
        self.now += SHOW_FOR + 0.1
        self.vk.poll()
        self.assertEqual(len(self.sent), 2)      # (and its own color again)
        self.vk.poll()
        self.assertEqual(len(self.sent), 2)

    def test_its_frame_has_the_row(self):
        self.turn(1.0)
        st = self.m.states[self.kb.id]
        self.kb.show_plain((0, 0, 255), st)
        self.assertEqual(self.row(self.kb.frames[-1]), [WHITE] * 10)

    def test_a_light_that_is_off_is_not_sent(self):
        self.m.states[self.kb.id] = LightState.from_dict({"on": False, "mode": "color", "color": "#0000ff"})
        self.turn(0.9)
        self.assertEqual(self.sent, [])

    def test_its_own_lighting_is_not_drawn_on(self):
        self.m._applied.discard(self.kb.id)
        self.turn(0.9)
        self.assertEqual(self.sent, [])


class Windows(unittest.TestCase):
    def test_the_speakers_are_the_playback_side(self):
        self.assertEqual(volume.Speakers.FLOW, micmute.RENDER)
        self.assertEqual(micmute.Endpoints.FLOW, micmute.CAPTURE)


if __name__ == "__main__":
    unittest.main()
