"""The effect engine's frame, made cheaper without changing a single color: the looks that drew every LED in a
Python loop (Rainbow, Spectrum with Flow, Fire, Aurora) now work on the whole light at once, the dimming and
balance tables are worked out once, and the engine asks which looks are shown once for a frame. Here the new
numbers are held against the old loops (kept in this file as the reference), and a whole frame of the engine,
through every step after the look (pulse, night limit, overlay, soften, balance), is held against what the
code before the change sent (a fingerprint of the frames of a run with a fixed clock). A guard on the time of
a frame with a realistic setup is the last test: generous, so that it holds on a busy PC.

The second pass did the same for the looks that were still heavy: the music looks that drew every LED in a Python
loop (Spectrum, Bass ripple, VU meter, Party, Romantic, Color organ, Center bloom, Meteor, Music fire, Northern
lights) draw whole lights with numpy above a size where that pays (each look has its own, in effects.VECTOR_FROM),
and Candle, Matrix and Fireworks, which were numpy already but did their setup again every frame, keep what
only depends on the light and the seed, and turn their numbers into colors faster. The looks that use
math.sin (Wave, Twinkle, Comet) are left alone: numpy's sine can differ from the C library's in the last bit."""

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
from glowstage.colors import hex_to_rgb, hsv, lerp, scale, scale_all
from glowstage.config import Config
from glowstage.effects import (EFFECTS, FIRE, _audio, _gated, _glide, _hash01, _hsv_np, _noise, _places, _places_arr, _rgb,
                               rate)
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


# ---- the music looks as they were: one turn of a loop for every LED ---------------------------------------

def old_music_spectrum(t, n, st, mem, ctx):
    a = _audio(ctx)
    bands = a["bands"]
    if a["silent"]:
        return [hsv(i / max(n, 1) * 0.78, 1, 0.12) for i in range(n)]
    if n == 1:
        k = max(range(len(bands)), key=bands.__getitem__)
        out = [hsv(k / (len(bands) - 1) * 0.78, 1, 0.15 + 0.85 * a["level"])]
    else:
        out = []
        for i in range(n):
            p = i / (n - 1)
            f = p * (len(bands) - 1)
            k = min(int(f), len(bands) - 2)
            v = bands[k] + (bands[k + 1] - bands[k]) * (f - k)
            out.append(hsv(p * 0.78, 1, 0.05 + 0.95 * v))
    return _rgb(_gated(mem, np.array(out, float), t))


def old_party(t, n, st, mem, ctx):
    a = _audio(ctx)
    punch = st.speed / 100
    if a["silent"]:
        hue = _glide(mem, "hue", mem.get("hue", 0.0) + 0.02, t, 0.5)
        return [hsv(hue + 0.1 * i / max(n, 1), 1, 0.35) for i in range(n)]
    step = 0.05 + 0.07 * punch
    hue = _glide(mem, "hue", a["beat_count"] * step, t, 0.6 - 0.4 * punch)
    env = _glide(mem, "env", a["level"], t, 0.08, 0.4)
    swell = math.exp(-a["since_beat"] / (0.25 + 0.35 * (1 - punch)))
    v = min(1.0, 0.4 + 0.35 * env + (0.15 + 0.15 * punch) * swell)
    return [hsv(hue + 0.1 * i / max(n, 1), 1, v) for i in range(n)]


def old_ripple(t, n, st, mem, ctx):
    a = _audio(ctx)
    travel = 0.6 + 1.6 * st.speed / 100
    base = 0.05 + (0.0 if a["silent"] else 0.18 * a["level"])
    out = []
    for i in range(n):
        x = i / max(n - 1, 1)
        v = base
        for age in a["beats_ago"]:
            d = abs(x - age * travel)
            if d < 0.12:
                v += (1 - d / 0.12) * math.exp(-age * 1.2)
        out.append(hsv(t * 0.04 + x * 0.35, 1, min(1.0, v)))
    return out


def old_vu(t, n, st, mem, ctx):
    a = _audio(ctx)
    low, high = hex_to_rgb(st.color), hex_to_rgb(st.color2)
    level = a["level"]
    peak = mem["peak"] = max(level, mem.get("peak", 0.0) - 0.012)
    if n <= 2:
        return [scale(lerp(low, high, level), 0.1 + 0.9 * level)] * n
    lit, top = level * n, min(n - 1, int(peak * n))
    out = []
    for i in range(n):
        x = i / (n - 1)
        if i < lit:
            out.append(lerp(low, high, x))
        elif i == top and peak > 0.05:
            out.append((255, 255, 255))
        else:
            out.append(scale(low, 0.04))
    return out


def old_romantic(t, n, st, mem, ctx):
    a = _audio(ctx)
    c1, c2 = hex_to_rgb(st.color), hex_to_rgb(st.color2)
    env = _glide(mem, "env", 0.3 if a["silent"] else a["level"], t, 0.18, 0.7)
    bass = _glide(mem, "bass", 0.0 if a["silent"] else a["bass"], t, 0.2, 0.8)
    r = rate(st.speed) * 0.25
    out = []
    for i in range(n):
        x = i / max(n - 1, 1)
        mix = 0.5 + 0.35 * math.sin(2 * math.pi * (x * 1.2 - t * r)) + 0.5 * (bass - 0.35)
        swell = 0.0
        for age in a["beats_ago"]:
            d = abs(abs(x - 0.5) * 2 - age * 0.9)
            if d < 0.35:
                swell += (1 - d / 0.35) * math.exp(-age * 1.4) * 0.35
        texture = 0.85 + 0.15 * _noise(x * 3 + t * r * 2, 6)
        v = min(1.0, 0.12 + 0.88 * env * texture + swell)
        out.append(scale(lerp(c1, c2, min(1.0, max(0.0, mix))), v))
    return out


def old_organ(t, n, st, mem, ctx):
    a = _audio(ctx)
    punch = st.speed / 100
    fall = 0.45 - 0.3 * punch
    b = _glide(mem, "b", a["bass"], t, 0.04, fall)
    m = _glide(mem, "m", a["mid"], t, 0.04, fall)
    h = _glide(mem, "h", a["treble"], t, 0.04, fall)
    if a["silent"]:
        b = m = h = 0.12
    out = []
    for i in range(n):
        x = i / max(n - 1, 1)
        r = b * (0.55 + 0.45 * (1 - x))
        g = m * (0.55 + 0.45 * (1 - abs(x - 0.5) * 2))
        bl = h * (0.55 + 0.45 * x)
        out.append((int(min(1.0, r) * 255), int(min(1.0, g) * 255), int(min(1.0, bl) * 255)))
    return out


def old_bloom(t, n, st, mem, ctx):
    a = _audio(ctx)
    c1, c2 = hex_to_rgb(st.color), hex_to_rgb(st.color2)
    kick = math.exp(-a["since_beat"] / 0.25)
    target = 0.08 if a["silent"] else min(1.0, 0.75 * a["level"] + 0.35 * kick * a["bass"])
    size = _glide(mem, "size", target, t, 0.05, 0.35 - 0.25 * st.speed / 100)
    peak = mem["peak"] = max(size, mem.get("peak", 0.0) - 0.01)
    if n <= 2:
        return [scale(lerp(c1, c2, size), 0.1 + 0.9 * size)] * n
    out = []
    for i in range(n):
        d = abs(i / (n - 1) - 0.5) * 2
        if d <= size:
            out.append(lerp(c1, c2, d))
        elif d <= peak:
            out.append(scale(c2, 0.25 * (1 - (d - size) / max(peak - size, 1e-3))))
        else:
            out.append(scale(c1, 0.04))
    return out


def old_meteor(t, n, st, mem, ctx):
    a = _audio(ctx)
    travel = 0.9 + 1.8 * st.speed / 100
    tail = 0.28
    out = [(0, 0, 0)] * n if n else []
    if n == 0:
        return out
    base = scale(hsv(t * 0.02, 0.8, 1), 0.03 + (0.0 if a["silent"] else 0.05 * a["level"]))
    out = [base] * n
    ages = a["beats_ago"]
    first = a["beat_count"] - len(ages) + 1
    for j, age in enumerate(ages):
        index = first + j
        head = age * travel
        if head > 1 + tail:
            continue
        color = hsv(_hash01(index, 11), 0.9, 1)
        fade = math.exp(-age * 0.6)
        for i in range(n):
            x = i / max(n - 1, 1)
            pos = x if index % 2 == 0 else 1 - x
            d = head - pos
            if 0 <= d < tail:
                v = (1 - d / tail) ** 2 * fade
                c = scale(color, v)
                out[i] = tuple(max(p, q) for p, q in zip(out[i], c))
    return out


def old_music_fire(t, n, st, mem, ctx):
    a = _audio(ctx)
    env = _glide(mem, "env", 0.25 if a["silent"] else a["level"], t, 0.08, 0.5)
    kick = 0.0 if a["silent"] else math.exp(-a["since_beat"] / 0.3) * a["bass"]
    phase = mem["phase"] = mem.get("phase", 0.0) + max(0.0, t - mem.get("t", t)) * rate(st.speed) * (1.5 + 6 * env)
    mem["t"] = t
    glow = 0.35 + 0.65 * min(1.0, max(env, kick))
    out = []
    for i in range(n):
        flicker = 0.6 * _noise(phase + i * 3.7, 1) + 0.4 * _noise(phase * 2.3 + i * 5.1, 2)
        heat = min(1.0, 0.15 + (0.45 + 0.4 * env) * flicker + 0.25 * kick)
        pos = heat * (len(FIRE) - 1)
        k = min(int(pos), len(FIRE) - 2)
        out.append(scale(lerp(FIRE[k], FIRE[k + 1], pos - k), glow))
    return out


def old_music_aurora(t, n, st, mem, ctx):
    a = _audio(ctx)
    env = _glide(mem, "env", 0.2 if a["silent"] else a["level"], t, 0.15, 0.8)
    swell = 0.0 if a["silent"] else 0.25 * math.exp(-a["since_beat"] / 0.6)
    phase = mem["phase"] = mem.get("phase", 0.0) + max(0.0, t - mem.get("t", t)) * rate(st.speed) * (0.3 + 2.5 * env)
    mem["t"] = t
    out = []
    for i in range(n):
        x = i / max(n, 1) * 3
        hue = 0.33 + 0.42 * _noise(x + phase, 3)
        val = min(1.0, (0.2 + 0.6 * env + swell) * (0.35 + 0.65 * _noise(x * 1.7 - phase * 1.3, 4)))
        out.append(hsv(hue, 0.85, val))
    return out


MUSIC_LOOPS = {"music_spectrum": old_music_spectrum, "music_party": old_party, "music_ripple": old_ripple, "music_vu": old_vu,
               "music_romantic": old_romantic, "music_organ": old_organ, "music_bloom": old_bloom, "music_meteor": old_meteor,
               "music_fire": old_music_fire, "music_aurora": old_music_aurora}


def sound(rnd, silent=False):
    """A random heard stream: the loudness, the bands, the beats (none to three) and the time since the last."""
    q = audio.quiet()
    ago = rnd.uniform(0, 0.6)
    q.update(level=rnd.uniform(0, 1.2), bands=[rnd.uniform(0, 1) for _ in range(audio.BANDS)], bass=rnd.random(),
             mid=rnd.random(), treble=rnd.random(), since_beat=ago,
             beats_ago=[ago + 0.5 * k + rnd.uniform(0, 0.3) for k in range(rnd.choice((0, 1, 2, 3)))],
             beat_count=rnd.randrange(0, 400), silent=silent)
    return q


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


# Sizes on both sides of every switch from the loop to numpy (effects.VECTOR_FROM), and the ones a light really has.
MUSIC_SIZES = (1, 2, 3, 7, 15, 23, 24, 25, 27, 28, 29, 31, 32, 33, 35, 36, 37, 39, 40, 41, 47, 48, 49, 55, 56, 57, 59, 60, 61,
               63, 64, 65, 70, 92, 200, 600)


class SameColorsAsTheMusicLoops(unittest.TestCase):
    def check(self, look, old):
        """The look against its loop, for every size, speed, pair of colors, sound (silent now and then) and moment, with
        a memory of its own for each (the glide of a look goes on from frame to frame): as shipped, and with numpy
        drawing at every size (the switch put to 1)."""
        for switch in (None, 1):
            patch = mock.patch.dict(effects.VECTOR_FROM, {k: 1 for k in effects.VECTOR_FROM}) if switch else mock.patch.dict(effects.VECTOR_FROM)
            with patch:
                rnd = random.Random(21)
                for n in MUSIC_SIZES:
                    for speed in (1, 37, 100):
                        for colors in (("#ff3300", "#0044ff"), ("#00ff88", "#ffee00")):
                            st = state(look, speed=speed, color=colors[0], color2=colors[1])
                            mem_new, mem_old = {}, {}
                            t = rnd.uniform(0, 5000)
                            for k in range(10):
                                t += rnd.choice((0.033, 0.033, 0.1, 0.5, 7.3))
                                ctx = {"audio": sound(rnd, silent=k % 5 == 4), "flow": False, "span": (0.0, 1.0, "front")}
                                got, want = EFFECTS[look].render(t, n, st, mem_new, dict(ctx)), old(t, n, st, mem_old, dict(ctx))
                                if got != want:
                                    self.fail(f"{look}: n={n} speed={speed} colors={colors} k={k} switch={switch}: "
                                              f"{[(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w][:3]} ({len(got)} vs {len(want)})")

    def test_spectrum(self):
        self.check("music_spectrum", old_music_spectrum)

    def test_party(self):
        self.check("music_party", old_party)

    def test_bass_ripple(self):
        self.check("music_ripple", old_ripple)

    def test_vu_meter(self):
        self.check("music_vu", old_vu)

    def test_romantic(self):
        self.check("music_romantic", old_romantic)

    def test_color_organ(self):
        self.check("music_organ", old_organ)

    def test_center_bloom(self):
        self.check("music_bloom", old_bloom)

    def test_meteor(self):
        self.check("music_meteor", old_meteor)

    def test_music_fire(self):
        self.check("music_fire", old_music_fire)

    def test_northern_lights(self):
        self.check("music_aurora", old_music_aurora)

    def test_every_look_that_was_changed_has_its_switch(self):
        self.assertEqual(set(effects.VECTOR_FROM), set(MUSIC_LOOPS))


def grid_digest(look):
    """A fingerprint of what a look draws for a grid of sizes, speeds, flows, moments and kinds of light (a slow one now and
    then), with the seeds of the run fixed. The looks that were numpy already are held against this: the digest of the code
    before the change is GRID_BEFORE."""
    h = hashlib.sha256()
    rnd = random.Random(8)
    with mock.patch.object(effects, "HOLIDAY_SEED", 99), mock.patch.object(effects, "NIGHT_SEED", 1234):
        for flow in FLOWS[:3]:
            for n in (0, 1, 2, 3, 7, 15, 23, 24, 25, 70, 79, 92, 300, 600):
                for speed in (1, 37, 100):
                    st = state(look, speed=speed, color="#ff3300", color2="#0044ff")
                    mem = {}
                    t = rnd.uniform(0, 5000)
                    for k in range(12):
                        t += rnd.choice((0.033, 0.033, 0.1, 0.5, 7.3))
                        ctx = dict(flow, fps=10 if k % 5 == 4 else 30)
                        h.update(repr(EFFECTS[look].render(t, n, st, mem, ctx)).encode())
    return h.hexdigest()[:16]


GRID_BEFORE = {
    "candle": "23f09a2f7a33d7e9",
    "matrix": "33d3a149f2c8984e",
    "fireworks": "c31d43756a93b67d",
}      # (from the code before the change)


class SameColorsAsBeforeOnAGrid(unittest.TestCase):
    """Candle, Matrix and Fireworks were numpy before and still are: what they keep from frame to frame (the hashes of a light,
    the embers of a burst) and the way they turn numbers into colors changed, not a single color."""

    def test_candle(self):
        self.assertEqual(grid_digest("candle"), GRID_BEFORE["candle"])

    def test_matrix(self):
        self.assertEqual(grid_digest("matrix"), GRID_BEFORE["matrix"])

    def test_fireworks(self):
        self.assertEqual(grid_digest("fireworks"), GRID_BEFORE["fireworks"])

    def test_the_numbers_a_light_keeps_are_not_to_be_changed_by_a_look(self):
        for array in (effects._iota(24), effects._along(24, 23), effects._mid_by(24, False, 0.0, 0.0), effects._candle_depth(24, 3),
                      effects._embers(3, 5)[0], effects._matrix_cells(24, False, 0.0, 0.0, 5)[1]):
            with self.assertRaises(ValueError):
                array[0] = 5

    def test_the_noise_of_many_rows_is_the_noise_of_each(self):
        rnd = random.Random(2)
        xs = np.array([[rnd.uniform(-50, 5e5) for _ in range(40)] for _ in range(3)])
        got = effects._noise_rows(xs, (11, 12, 13))
        for row, seed in zip(range(3), (11, 12, 13)):
            self.assertEqual(got[row].tolist(), [_noise(float(x), seed) for x in xs[row]])
            self.assertEqual(effects._noise_np(xs[row], seed).tolist(), [_noise(float(x), seed) for x in xs[row]])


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
    hush = False        # (a stream with nothing in it: the music looks have a calm side too)

    def request(self, pc_sound=False):
        q, t = audio.quiet(), Heard.clock
        ago = t % 0.5
        q.update(level=0.5 + 0.3 * math.sin(t), bands=[abs(math.sin(t * (i + 1))) * 0.6 for i in range(audio.BANDS)],
                 bass=0.6, mid=0.4, treble=0.3, since_beat=ago, beats_ago=[ago, ago + 0.5], beat_count=int(t // 0.5),
                 silent=Heard.hush, rms=0.3, bass_raw=0.5, high_raw=0.3, bpm=120.0, bpm_conf=0.8, grid_ago=ago, grid_conf=0.7,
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


def run(look, frames=45, soft=False, flow=False, balance=False, painted=False, cap=None, hush=False, **state_kw):
    """The frames every light was sent in a run with a fixed clock, as a fingerprint."""
    real_rng = np.random.default_rng
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.object(engine, "SLOW_SEND", 1e9), \
            mock.patch.object(effects, "NIGHT_SEED", 1234), \
            mock.patch.object(effects, "HOLIDAY_SEED", 99), \
            mock.patch.object(Heard, "hush", hush), \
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
    "fireworks with flow": ("fireworks", {"flow": True}),
    "fireworks, dimmed, soft": ("fireworks", {"brightness": 70, "soft": True}),
    "matrix, balanced, painted keys": ("matrix", {"balance": True, "painted": True}),
    "matrix with flow": ("matrix", {"flow": True}),
    "candle, night limit": ("candle", {"cap": 40}),
    "candle with flow, dimmed": ("candle", {"flow": True, "brightness": 60}),
    "spectrum on the music": ("music_spectrum", {}),
    "spectrum on the music, silent, painted keys": ("music_spectrum", {"hush": True, "painted": True}),
    "bass ripple": ("music_ripple", {}),
    "VU meter, balanced": ("music_vu", {"balance": True}),
    "party": ("music_party", {}),
    "party, silent": ("music_party", {"hush": True}),
    "romantic": ("music_romantic", {"brightness": 80}),
    "color organ": ("music_organ", {}),
    "center bloom": ("music_bloom", {"soft": True}),
    "meteor": ("music_meteor", {}),
    "music fire": ("music_fire", {}),
    "music fire, silent": ("music_fire", {"hush": True}),
    "northern lights, pulsing": ("music_aurora", {"pulse": 50}),
    "sparkle, heartbeat and beat pulse": (["music_sparkle", "music_heart", "music_pulse"], {}),
    "all the music looks at once": (list(MUSIC_LOOPS) + ["music_sparkle", "music_heart", "music_pulse", "music_show"], {"flow": True}),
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
    "fireworks with flow": ("9d3f9b29cc3cccfe", 465),
    "fireworks, dimmed, soft": ("03a89e47f31de7a6", 465),
    "matrix, balanced, painted keys": ("cd5d18e1087db976", 465),
    "matrix with flow": ("bb7df0d76835fa21", 465),
    "candle, night limit": ("dc1f3f13f4752e9f", 465),
    "candle with flow, dimmed": ("1ef1ae00b9c33484", 465),
    "spectrum on the music": ("7dc62373fcb688f7", 465),
    "spectrum on the music, silent, painted keys": ("be9b2d50bec4769f", 465),
    "bass ripple": ("5180aae92d05415d", 465),
    "VU meter, balanced": ("3f896aa890c7e677", 465),
    "party": ("d18282895672ca63", 465),
    "party, silent": ("f7d3d924b9b52bb8", 465),
    "romantic": ("3b268e6c4fb61bbe", 465),
    "color organ": ("f5769461864e6f15", 465),
    "center bloom": ("171211346451e8ab", 465),
    "meteor": ("1fefcd43b305c92c", 465),
    "music fire": ("f3d7f2226bed0a52", 465),
    "music fire, silent": ("ca3ce5f86c90d674", 465),
    "northern lights, pulsing": ("980f3a09ebe47cb3", 465),
    "sparkle, heartbeat and beat pulse": ("48b9ecc8856d23ff", 465),
    "all the music looks at once": ("4f3583d7c7bf6721", 465),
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


def settled(measure, limit, tries=3):
    """`measure()` (ms), measured again while it is over `limit`, up to `tries` times: in the full suite helper processes
    run beside this one and can slow a whole round of timings now and then, but not three in a row."""
    ms = measure()
    for _ in range(tries - 1):
        if ms < limit:
            break
        ms = min(ms, measure())
    return ms


# (look, the most milliseconds a frame of the 13 lights may take): about twice what the look takes now, and under what it took.
HEAVY_FRAME = (("fireworks", 1.6),
               ("matrix", 1.7),
               ("candle", 1.4),
               ("music_spectrum", 1.1),
               ("music_ripple", 0.85),
               ("music_vu", 0.45),
               ("music_party", 0.8),
               ("music_romantic", 1.4),
               ("music_organ", 0.55),
               ("music_bloom", 0.65),
               ("music_meteor", 0.8),
               ("music_fire", 1.2),
               ("music_aurora", 1.3),
               ("music_show", 0.9))
# ... and for one strip of 600 LEDs.
HEAVY_STRIP = (("fireworks", 0.4),
               ("matrix", 0.6),       # (0.18 on its own, but ~0.5 in the full suite on a busy PC: this catches a real step back)
               ("candle", 0.22),
               ("music_spectrum", 0.22),
               ("music_ripple", 0.16),
               ("music_vu", 0.08),
               ("music_party", 0.14),
               ("music_romantic", 0.28),
               ("music_organ", 0.08),
               ("music_bloom", 0.12),
               ("music_meteor", 0.14),
               ("music_fire", 0.18),
               ("music_aurora", 0.22))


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
                    ms = settled(lambda: best_of(4, lambda: [m.engine._frame(1000.0 + next(clock) / FPS) for _ in range(60)]) / 60 * 1000, limit)
                    print(f"{look}, 13 lights: {ms:.3f} ms/frame")
                    self.assertLess(ms, limit, look)
                finally:
                    m._stop.set()

    def test_a_frame_of_13_lights_with_the_looks_of_the_second_pass(self):
        """The same, for the looks that were still heavy (before: Fireworks 1.8, Matrix 1.9, Candle 1.9, Music fire 1.9, Northern
        lights 1.6, Romantic 1.7, Spectrum 1.4, Bass ripple 0.9 ms)."""
        for look, limit in HEAVY_FRAME:
            with tempfile.TemporaryDirectory() as tmp:
                m, devs = setup(tmp, look, brightness=85)
                try:
                    clock = itertools.count(1)
                    Heard.clock = 1.0
                    m.engine._frame(1000.0)
                    ms = settled(lambda: best_of(4, lambda: [m.engine._frame(1000.0 + next(clock) / FPS) for _ in range(60)]) / 60 * 1000, limit)
                    print(f"{look}, 13 lights: {ms:.3f} ms/frame")
                    self.assertLess(ms, limit, look)
                finally:
                    m._stop.set()

    def test_a_strip_of_600_leds_with_the_looks_of_the_second_pass(self):
        Heard.clock = 1.0
        ctx = {"audio": Heard().request(), "flow": False, "span": (0.0, 1.0, "front"), "fps": 30}
        for look, limit in HEAVY_STRIP:
            st, mem = state(look), {}
            EFFECTS[look].render(0.0, 600, st, mem, dict(ctx))
            ms = settled(lambda: best_of(5, lambda: [EFFECTS[look].render(20.0 + k / FPS, 600, st, mem, dict(ctx)) for k in range(40)]) / 40 * 1000, limit)
            print(f"{look}, 600 LEDs: {ms:.3f} ms/frame")
            self.assertLess(ms, limit, look)

    def test_a_strip_of_600_leds(self):
        for look, limit in (("rainbow", 0.25), ("fire", 0.8), ("aurora", 0.8)):
            st, mem, ctx = state(look), {}, {}
            EFFECTS[look].render(0.0, 600, st, mem, ctx)
            ms = settled(lambda: best_of(5, lambda: [EFFECTS[look].render(k / FPS, 600, st, mem, ctx) for k in range(40)]) / 40 * 1000, limit)
            print(f"{look}, 600 LEDs: {ms:.3f} ms/frame")
            self.assertLess(ms, limit, look)

    def test_dimming_and_balancing_a_strip(self):
        colors = [(i % 256, (i * 7) % 256, (i * 13) % 256) for i in range(600)]
        dev = lk.Keyboard("x", "x", 600)
        dev.set_balance(30, 90, "GRB")
        ms = settled(lambda: best_of(5, lambda: [dev.balanced_frame(scale_all(colors, 0.7 + k / 1000)) for k in range(40)]) / 40 * 1000, 0.5)
        print(f"dim + balance, 600 LEDs: {ms:.3f} ms/frame")
        self.assertLess(ms, 0.5)


if __name__ == "__main__":
    unittest.main()
