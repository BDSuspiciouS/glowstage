"""The effect engine's frame, made cheaper without changing a single color: the looks that drew every LED in a
Python loop (Rainbow, Spectrum with Flow, Fire, Aurora) now work on the whole light at once, the dimming and
balance tables are worked out once, and the engine asks which looks are shown once for a frame. Here the new
numbers are held against the old loops (kept in this file as the reference), and a whole frame of the engine,
through every step after the look (pulse, night limit, overlay, soften, balance), is held against what the
code before the change sent (a fingerprint of the frames of a run with a fixed clock). A guard on the time of
a frame with a realistic setup is the last test: generous, so that it holds on a busy PC."""

import hashlib
import itertools
import math
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from glowstage import audio, effects, engine
from glowstage.colors import hsv, lerp, scale, scale_all
from glowstage.config import Config
from glowstage.effects import EFFECTS, FIRE, _hsv_np, _noise, _places, _places_arr
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk

FPS = 30


# ---- the loops as they were: the reference -----------------------------------------------------------

def old_rainbow(t, n, st, ctx):
    shift = t * (0.03 * (100 ** (st.speed / 100))) * 0.5
    return [hsv(u - shift) for u in _places(n, ctx)]


def old_spectrum_flow(t, n, st, ctx):
    hue = t * (0.03 * (100 ** (st.speed / 100))) * 0.25
    return [hsv(hue - 0.5 * u) for u in _places(n, ctx)]


def old_fire(t, n, st, ctx):
    r = 0.03 * (100 ** (st.speed / 100)) * 4
    out = []
    for i in range(n):
        heat = 0.35 + 0.65 * (0.6 * _noise(t * r + i * 3.7, 1) + 0.4 * _noise(t * r * 2.3 + i * 5.1, 2))
        pos = heat * (len(FIRE) - 1)
        k = min(int(pos), len(FIRE) - 2)
        out.append(lerp(FIRE[k], FIRE[k + 1], pos - k))
    return out


def old_aurora(t, n, st, ctx):
    r = 0.03 * (100 ** (st.speed / 100))
    out = []
    for u in _places(n, ctx):
        x = u * 3
        hue = 0.33 + 0.42 * _noise(x + t * r, 3)
        val = 0.25 + 0.75 * _noise(x * 1.7 - t * r * 1.3, 4)
        out.append(hsv(hue, 0.85, val))
    return out


def old_places(n, ctx):
    if ctx.get("flow"):
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        return [start + (end - start) * (i + 0.5) / n for i in range(n)]
    return [i / max(n, 1) for i in range(n)]


def state(effect, **kw):
    return LightState.from_dict({"on": True, "mode": "effect", "effect": effect, **kw})


FLOWS = ({}, {"flow": True, "span": (0.0, 1.0, "front")}, {"flow": True, "span": (0.72, 0.9, "front")},
         {"flow": True, "span": (0.9, 0.1, "front")})


class SameColorsAsTheLoops(unittest.TestCase):
    def check(self, look, old, flows=FLOWS, sizes=(0, 1, 2, 7, 23, 24, 70, 79, 80, 92, 600)):
        rnd = random.Random(11)
        times = [0.0, 0.033, 1.5, 61.2, 3600.7, 86400.123] + [rnd.uniform(0, 5000) for _ in range(6)]
        for ctx in flows:
            for n in sizes:
                for speed in (1, 37, 50, 100):
                    st = state(look, speed=speed)
                    for t in times:
                        with self.subTest(look=look, n=n, speed=speed, t=t, ctx=ctx):
                            self.assertEqual(EFFECTS[look].render(t, n, st, {}, dict(ctx)), old(t, n, st, dict(ctx)))

    def test_rainbow(self):
        self.check("rainbow", old_rainbow)

    def test_spectrum_with_flow(self):
        self.check("spectrum", old_spectrum_flow, flows=FLOWS[1:])

    def test_fire(self):
        self.check("fire", old_fire, flows=FLOWS[:1])

    def test_aurora(self):
        self.check("aurora", old_aurora)

    def test_places(self):
        for ctx in FLOWS:
            for n in (0, 1, 3, 92, 600):
                self.assertEqual(_places(n, dict(ctx)), old_places(n, dict(ctx)))
                self.assertEqual(_places_arr(n, dict(ctx)).tolist(), old_places(n, dict(ctx)))

    def test_the_places_are_not_to_be_changed_by_a_look(self):
        places = _places_arr(24, {})
        with self.assertRaises(ValueError):
            places[0] = 5.0

    def test_hsv_for_a_whole_array(self):
        rnd = random.Random(5)
        hues = [rnd.uniform(-3, 3) for _ in range(4000)] + [0.0, 1.0, -1e-20, 1 / 6, 2 / 6, 5 / 6, 0.9999999999999999, -0.0]
        for s in (0.0, 0.3, 0.85, 1.0):
            for v in (0.0, 0.5, 1.0):
                with self.subTest(s=s, v=v):
                    self.assertEqual(_hsv_np(np.array(hues), s, v), [hsv(h, s, v) for h in hues])
        vals = np.array([rnd.uniform(0, 1) for _ in hues])
        self.assertEqual(_hsv_np(np.array(hues), 0.85, vals), [hsv(h, 0.85, float(v)) for h, v in zip(hues, vals)])


class TablesGiveTheSameNumbers(unittest.TestCase):
    def test_dimming_by_any_level(self):
        rnd = random.Random(3)
        colors = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(500)] + [(0, 0, 0), (255, 255, 255)]
        for f in [0.0, 0.5, 0.7, 1.0, 1.7, -2.0] + [rnd.random() for _ in range(300)]:      # (more levels than the cache holds)
            self.assertEqual(scale_all(colors, f), [scale(c, f) for c in colors])

    def test_balancing_a_frame(self):
        rnd = random.Random(9)
        colors = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(500)] + [(0, 0, 0), (255, 255, 255)]
        for warmth, top, order in ((0, 100, "RGB"), (40, 100, "RGB"), (-60, 80, "GRB"), (0, 55, "BRG"), (100, 100, "RBG")):
            dev = lk.Keyboard("x", "x", 3)
            dev.set_balance(warmth, top, order)
            expected = [dev.balanced(c) for c in colors]
            with self.subTest(warmth=warmth, top=top, order=order):
                self.assertEqual(dev.balanced_frame(colors), expected)

    def test_odd_colors_in_a_balanced_frame_go_the_long_way(self):
        dev = lk.Keyboard("x", "x", 3)
        dev.set_balance(40, 90, "GRB")
        for odd in ([(1.5, 2, 3), (4, 5, 6)], [(300, 0, 0)], [(-4, 9, 9), (10, 20, 30)]):
            self.assertEqual(dev.balanced_frame(odd), [dev.balanced(c) for c in odd])


# ---- a whole frame of the engine ------------------------------------------------------------------------

class Heard:
    """A fake heard stream with a beat every half second, from the clock the test gives it: nothing is opened."""
    source, device, device_kind = "", "", "local"
    clock = 0.0

    def request(self, pc_sound=False):
        q, t = audio.quiet(), Heard.clock
        ago = t % 0.5
        q.update(level=0.5 + 0.3 * math.sin(t), bands=[abs(math.sin(t * (i + 1))) * 0.6 for i in range(audio.BANDS)],
                 bass=0.6, mid=0.4, treble=0.3, since_beat=ago, beats_ago=[ago, ago + 0.5], beat_count=int(t // 0.5),
                 silent=False, rms=0.3, bass_raw=0.5, high_raw=0.3, bpm=120.0, bpm_conf=0.8, grid_ago=ago, grid_conf=0.7,
                 hit_ago=ago, hat_ago=ago * 2)
        return q


def setup(tmp, looks, **state_kw):
    """13 lights: a per-key keyboard, a GPU on three channels, a strip, three fans, a mousepad, four bulbs.
    `looks`: one look for all of them, or a list that the lights take in turn."""
    m = DeviceManager(Config(Path(tmp) / "config.json"))      # (nothing is started: no OpenRGB, Razer, SteelSeries or discovery)
    m.engine.audio = Heard()
    m.engine._epoch = 0.0
    spec = [("kb", "qmk", 92, "pc", 30), ("gpu0", "asrock_gpu", 70, "pc", 30), ("gpu1", "asrock_gpu", 70, "pc", 30),
            ("gpu2", "asrock_gpu", 60, "pc", 30), ("strip", "wled", 600, "room", 30), ("fan0", "openrgb", 24, "pc", 30),
            ("fan1", "openrgb", 24, "pc", 30), ("fan2", "openrgb", 24, "pc", 30), ("pad", "openrgb", 15, "pc", 30),
            ("bulb0", "hue", 1, "room", 10), ("bulb1", "hue", 1, "room", 10), ("bulb2", "hue", 1, "room", 10),
            ("bulb3", "hue", 1, "room", 10)]
    devs = []
    for k, (dev_id, kind, count, group, fps) in enumerate(spec):
        dev = lk.Keyboard(dev_id, kind, count, {"geometry": [((i % 23) / 23, (i // 23) / 4) for i in range(count)]} if dev_id == "kb" else None)
        dev.group, dev.max_fps = group, fps
        m._register(dev)
        dev.streaming = True
        look = looks if isinstance(looks, str) else looks[k % len(looks)]
        m.states[dev_id] = LightState.from_dict({"on": True, "mode": "effect", "effect": look, **state_kw})
        devs.append(dev)
    return m, devs


def run(look, frames=45, soft=False, flow=False, balance=False, painted=False, cap=None, **state_kw):
    """The frames every light was sent in a run with a fixed clock, as a fingerprint."""
    real_rng = np.random.default_rng
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.object(engine, "SLOW_SEND", 1e9), \
            mock.patch.object(effects, "NIGHT_SEED", 1234), \
            mock.patch.object(np.random, "default_rng", lambda *a: real_rng(42)):    # (the clock of the sends, and every die, are fixed)
        m, devs = setup(tmp, look, **state_kw)
        m.engine.show._rng = random.Random(5)
        try:
            m.config["settings"]["soft_flashes"] = soft
            m.config["settings"]["flow"] = flow
            if balance:
                for dev in devs[::2]:
                    dev.set_balance(30, 90, "GRB")
            if cap:
                devs[4].cap = cap
            if painted:
                m.overlay = lambda dev, level: {1: (255, 0, 0), 5: (0, 0, 255), 500: (9, 9, 9)} if dev.id in ("kb", "strip") else None
            for k in range(frames):
                Heard.clock = k / FPS
                m.engine._frame(1000.0 + k / FPS)
            h = hashlib.sha256()
            for dev in devs:
                h.update(dev.id.encode())
                for frame in dev.frames:
                    h.update(repr(frame).encode())
            return h.hexdigest()[:16], sum(len(d.frames) for d in devs)
        finally:
            m._stop.set()


MIXED = ["rainbow", "plasma", "fire", "comet", "twinkle", "gradient", "aurora", "spectrum", "wave"]

RUNS = {
    "rainbow": ("rainbow", {}),
    "rainbow, dimmed, balanced, soft, painted keys, night limit": ("rainbow", {"brightness": 70, "soft": True, "balance": True, "painted": True, "cap": 40}),
    "spectrum with flow": ("spectrum", {"flow": True}),
    "fire, dimmed and balanced": ("fire", {"brightness": 60, "balance": True}),
    "aurora with flow, soft": ("aurora", {"flow": True, "soft": True}),
    "plasma with flow": ("plasma", {"flow": True}),
    "rainbow pulsing with the music": ("rainbow", {"pulse": 60}),
    "nine looks at once, with flow and painted keys": (MIXED, {"flow": True, "painted": True, "brightness": 85}),
    "the light show": ("music_show", {}),
    "a plain color": ("plain_color", {}),
}

# What the code before the change sent: (fingerprint of the frames, how many frames), for each run above.
BEFORE = {
    "rainbow": ("a8ee29bbf2c5b1e4", 465),
    "rainbow, dimmed, balanced, soft, painted keys, night limit": ("878e813e9021d4a7", 465),
    "spectrum with flow": ("8ed734526444e556", 465),
    "fire, dimmed and balanced": ("933e6ca6e58ceaf0", 465),
    "aurora with flow, soft": ("931d37f51c18048c", 465),
    "plasma with flow": ("0c5f4ab0e39db082", 465),
    "rainbow pulsing with the music": ("91b625a3b12dde93", 465),
    "nine looks at once, with flow and painted keys": ("d5c7d50bb4161ee7", 465),
    "the light show": ("76f1b1df7b46b422", 465),
    "a plain color": ("8568b3f09cec1120", 465),
}


class SameFramesAsBefore(unittest.TestCase):
    def test_a_run_is_the_same_every_time(self):
        for name, (look, kw) in RUNS.items():
            with self.subTest(name):
                self.assertEqual(run(look, **kw), run(look, **kw))

    def test_every_frame_is_what_it_was(self):
        for name, (look, kw) in RUNS.items():
            with self.subTest(name):
                self.assertEqual(run(look, **kw), BEFORE[name])


def best_of(runs, work):
    """The quickest of a few timings (a busy PC slows some of them, never all)."""
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - start)
    return best


class FrameTime(unittest.TestCase):
    """Upper bounds, about twice what the looks take now and well under what they took as loops."""

    def test_a_frame_of_13_lights(self):
        """The realistic setup (about 1000 LEDs on 13 lights), the engine's whole frame, milliseconds a frame."""
        for look, limit in (("rainbow", 1.5), ("fire", 1.2), ("aurora", 1.3)):
            with tempfile.TemporaryDirectory() as tmp:
                m, devs = setup(tmp, look, brightness=85)
                try:
                    clock = itertools.count(1)       # (a clock that only goes on: a light that was drawn a moment ago is not drawn again)
                    m.engine._frame(1000.0)
                    ms = best_of(4, lambda: [m.engine._frame(1000.0 + next(clock) / FPS) for _ in range(60)]) / 60 * 1000
                    print(f"{look}, 13 lights: {ms:.3f} ms/frame")
                    self.assertLess(ms, limit, look)
                finally:
                    m._stop.set()

    def test_a_strip_of_600_leds(self):
        for look, limit in (("rainbow", 0.25), ("fire", 0.8), ("aurora", 0.8)):
            st, mem, ctx = state(look), {}, {}
            EFFECTS[look].render(0.0, 600, st, mem, ctx)
            ms = best_of(5, lambda: [EFFECTS[look].render(k / FPS, 600, st, mem, ctx) for k in range(40)]) / 40 * 1000
            print(f"{look}, 600 LEDs: {ms:.3f} ms/frame")
            self.assertLess(ms, limit, look)

    def test_dimming_and_balancing_a_strip(self):
        colors = [(i % 256, (i * 7) % 256, (i * 13) % 256) for i in range(600)]
        dev = lk.Keyboard("x", "x", 600)
        dev.set_balance(30, 90, "GRB")
        ms = best_of(5, lambda: [dev.balanced_frame(scale_all(colors, 0.7 + k / 1000)) for k in range(40)]) / 40 * 1000
        print(f"dim + balance, 600 LEDs: {ms:.3f} ms/frame")
        self.assertLess(ms, 0.5)


if __name__ == "__main__":
    unittest.main()
