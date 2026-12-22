"""What the scale test with fifty lights turned up: dimming a frame by a table gives the very same colors,
a light that is slow to take its frames no longer holds up all the others, the blends of a look's own
colors are worked out once, Screen sync reads each picture once, and a beat's age is never below nothing."""

import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from glowstage import audio, effects
from glowstage.colors import scale, scale_all
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk


class DimmingByTable(unittest.TestCase):
    def test_the_same_colors_as_one_by_one(self):
        rnd = random.Random(7)
        colors = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(2000)]
        colors += [(0, 0, 0), (255, 255, 255), (1, 254, 128)]
        for f in (0.0, 0.01, 0.13, 0.5, 0.7, 0.999, 1.0, 1.5, -1.0):
            with self.subTest(f=f):
                self.assertEqual(scale_all(colors, f), [scale(c, f) for c in colors])

    def test_odd_colors_go_the_long_way(self):
        for odd in ([(1.5, 2, 3)], [(300, 0, 0)], [(-4, 9, 9), (10, 20, 30)], [(1, 2, 3, 4)]):
            with self.subTest(colors=odd):
                self.assertEqual(scale_all(odd, 0.5), [scale(c, 0.5) for c in odd])

    def test_nothing_to_dim(self):
        self.assertEqual(scale_all([], 0.4), [])


class SlowLight(lk.Keyboard):
    clock = None        # the test's own clock (Clock)

    def send_frame(self, colors):
        self.clock.now += 0.04
        super().send_frame(colors)


class Clock:
    """The engine's clock, moved on by the test alone: a busy PC doesn't make a quick light look slow."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):        # (everything else is the real time)
        return getattr(time, name)


class ASlowLight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.clock = SlowLight.clock = Clock()
        p = mock.patch("glowstage.engine.time", self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.slow, self.fast = SlowLight("slow", "openrgb", 10), lk.Keyboard("fast", "wled", 10)
        for d in (self.slow, self.fast):
            d.max_fps = 30
            self.m._register(d)
            d.streaming = True
            self.m.states[d.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_gets_fewer_frames_and_the_others_all_of_theirs(self):
        start = self.clock.now + 100
        for k in range(30):                          # (a second, at 30 frames a second)
            self.m.engine._frame(start + k / 30)
        self.assertEqual(len(self.fast.frames), 30)
        self.assertLessEqual(len(self.slow.frames), 10)        # (it rests three times as long as it took)
        self.assertGreaterEqual(len(self.slow.frames), 3)      # (but it isn't dropped)

    def test_one_that_is_quick_again_gets_every_frame_again(self):
        start = self.clock.now + 100
        self.m.engine._frame(start)
        self.assertIn("slow", self.m.engine._rest)
        self.slow.send_frame = lambda colors: self.slow.frames.append(list(colors))
        for k in range(1, 31):
            self.m.engine._frame(start + 1 + k / 30)
        self.assertNotIn("slow", self.m.engine._rest)
        self.assertEqual(len(self.slow.frames), 31)


class OwnColorBlends(unittest.TestCase):
    def test_worked_out_once_and_the_same_as_before(self):
        a, b = (17, 99, 201), [203, 41, 7]               # (a list too: from the settings)
        first = effects.blend(a, b, [0.0, 0.5, 1.0])
        hits = effects._oklch_of.cache_info().hits
        again = effects.blend(a, tuple(b), [0.0, 0.5, 1.0])
        self.assertEqual(first.tolist(), again.tolist())
        self.assertGreaterEqual(effects._oklch_of.cache_info().hits - hits, 2)   # (other tests' lights may blend too)
        self.assertEqual(first[0].round().tolist(), [17, 99, 201])
        self.assertEqual(first[-1].round().tolist(), [203, 41, 7])


class CountingShot:
    def __init__(self, value):
        self.value, self.asked = value, 0

    def colors(self, start, end, n):
        self.asked += 1
        return np.full((n, 3), float(self.value))


class ScreenSyncTwiceAPicture(unittest.TestCase):
    def test_the_same_picture_is_read_once_and_a_new_one_again(self):
        look, st, mem = effects.EFFECTS["screen"], LightState(), {}
        shot = CountingShot(100)
        for k in range(3):
            look.render(10 + k / 30, 4, st, mem, {"screen": shot, "span": (0.0, 1.0, "front")})
        self.assertEqual(shot.asked, 1)
        look.render(11, 4, st, mem, {"screen": shot, "span": (0.0, 0.5, "front")})     # (the light moved on the stage)
        self.assertEqual(shot.asked, 2)
        new = CountingShot(200)
        out = look.render(12, 4, st, mem, {"screen": new, "span": (0.0, 0.5, "front")})
        self.assertEqual(new.asked, 1)
        self.assertGreaterEqual(out[0][0], 198)      # (it glides there in a tenth of a second or so)


class BeatAge(unittest.TestCase):
    def test_never_below_nothing(self):
        mem = {}
        audio.beat_age(mem, {"beats_ago": [0.1]}, 100.0)
        self.assertGreaterEqual(audio.beat_age(mem, {"beats_ago": [0.1]}, 90.0), 0.0)    # (a clock that went back)


if __name__ == "__main__":
    unittest.main()
