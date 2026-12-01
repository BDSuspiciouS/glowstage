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
only depends on the light and the seed, and turn their numbers into colors faster.

The third pass took what was left. Wave, Comet and Starlight draw whole lights with numpy too, but still take every sine
and power one by one from the C library (numpy's can differ in the last bit); PC load and Typing ripples work on a whole
light (Typing on all the presses at once); Key heat keeps its cold frame; the colors in order (the person's own colors,
Album colors) are blended for every LED in one go; Weather outside goes on with the numbers of rain, snow and storm
without a list of colors on the way; and the helpers every look uses lost some calls (np.clip without its wrappers, the
two corners of the noise in one add, the stops of a ramp as arrays, the hashes of a star or a firefly kept until the cell
changes). Everything is held to the code before, the way the second pass did it: deterministic engine runs for each
look (RUNS against BEFORE), wide grids of sizes, speeds, flows, moments and colors (DIGESTS against WIDE_BEFORE), and the
old loops kept in this file as the reference for the looks that got new paths. The looks that only draw with numpy and
spend their time in about a hundred calls (Ocean, Lava, Snowfall, Rain, Starfield, ...) have no other way to be cheaper
than fewer calls, and those are time-bounded here, not changed."""

import hashlib
import itertools
import json
import math
import os
import random
import re
import subprocess
import sys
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
        self.assertEqual(set(effects.VECTOR_FROM), set(MUSIC_LOOPS) | set(AMBIENT_LOOPS))


# ---- the third pass: Wave, Comet, Starlight, PC load and Typing ripples as they were --------------------------

def old_wave_plain(t, n, st, ctx):
    shift = t * rate(st.speed) * 0.5
    a, b = hex_to_rgb(st.color), hex_to_rgb(st.color2)
    return [lerp(a, b, (math.sin(2 * math.pi * (u - shift)) + 1) / 2) for u in old_places(n, ctx)]


def old_comet_plain(t, n, st, ctx):
    if n == 0:
        return []
    head = t * rate(st.speed) * 0.5 % 1.0
    tail = 0.3 if ctx.get("flow") else max(2.0, n * 0.3) / n
    color, bg = hex_to_rgb(st.color), scale(hex_to_rgb(st.color2), 0.06)
    return [lerp(bg, color, max(0.0, 1 - ((head - u) % 1.0) / tail) ** 2) for u in old_places(n, ctx)]


def old_twinkle_plain(t, n, st, mem, ctx):
    stars = mem.get("stars")
    if stars is None or len(stars) != n:
        rnd = random.Random(n)
        stars = mem["stars"] = [(rnd.uniform(0.5, 1.5), rnd.random()) for _ in range(n)]
    r = rate(st.speed)
    color, bg = hex_to_rgb(st.color), scale(hex_to_rgb(st.color2), 0.12)
    return [lerp(bg, color, max(0.0, math.sin(2 * math.pi * (t * min(r * k, effects.Twinkle.MAX_RATE) + p))) ** 6) for k, p in stars]


def old_pc_load(t, n, st, mem, ctx):
    if n == 0:
        return []
    cpu, gpu = ctx.get("load") or (None, None)
    target = gpu if ctx.get("gpu") and gpu is not None else cpu
    target = min(1.0, max(0.0, target or 0.0))
    level = mem.get("level")
    if level is None:
        level = target
    else:
        level += (target - level) * (1 - math.exp(-max(0.0, t - mem.get("t", t)) / effects.PcLoad.GLIDE))
    mem["level"], mem["t"] = level, t
    idle, busy = hex_to_rgb(st.color), hex_to_rgb(st.color2)
    fill, dim = lerp(idle, busy, level), scale(idle, 0.12)
    if ctx.get("flow"):
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        width = (end - start) / n
        cover = [(level - (start + i * width)) / width for i in range(n)]
    else:
        cover = [level * n - i for i in range(n)]
    out = []
    for c in cover:
        out.append(lerp(dim, fill, min(1.0, max(0.0, c))))
    return [(int(r), int(g), int(b)) for r, g, b in out]


def old_typing(t, n, st, mem, ctx):
    from glowstage import keys
    if n == 0:
        return []
    color, bg = np.array(hex_to_rgb(st.color), float), np.array(scale(hex_to_rgb(st.color2), 0.08), float)
    tau = 1.6 * 0.12 ** (st.speed / 100)
    geo = (ctx.get("fixture") or {}).get("geometry")
    if mem.get("n") != n or mem.get("geo") is not geo:
        if geo and len(geo) == n:
            mem["pts"] = np.array(geo, float) * (keys.WIDTH, keys.HEIGHT)
        else:
            mem["pts"] = np.stack([(np.arange(n) + 0.5) / n * effects.Typing.SPAN, np.zeros(n)], axis=1)
        mem["n"], mem["geo"], mem["board"] = n, geo, bool(geo and len(geo) == n)
    pts = mem["pts"]
    level = np.zeros(n)
    for age, x, y in effects.Typing._presses(t, n, mem, ctx.get("keys") or ()):
        if mem["board"]:
            d = np.hypot(pts[:, 0] - x * keys.WIDTH, pts[:, 1] - y * keys.HEIGHT)
        else:
            d = np.abs(pts[:, 0] - x * effects.Typing.SPAN)
        glow = np.exp(-(d / 0.6) ** 2) * math.exp(-age / tau)
        ring = 0.6 * np.exp(-((d - 6.0 * age / tau) / 1.0) ** 2) * math.exp(-age / (1.2 * tau))
        level += glow + ring
    level = np.clip(level, 0.0, 1.0)[:, None]
    out = bg + (color - bg) * level
    return [(int(r), int(g), int(b)) for r, g, b in out]


AMBIENT_LOOPS = {"pc_load": old_pc_load, "wave": old_wave_plain, "comet": old_comet_plain, "twinkle": old_twinkle_plain}
AMBIENT_SIZES = (1, 2, 3, 7, 15, 16, 17, 23, 24, 25, 27, 28, 29, 31, 32, 33, 40, 64, 92, 200, 600)


class SameColorsAsTheAmbientLoops(unittest.TestCase):
    """Wave, Comet and Starlight (their sines and powers still taken one by one: numpy's can differ in the last bit), PC load
    and Typing ripples against the loops they were, for every size round the switch, speed, pair of colors, flow and moment:
    as shipped, with numpy drawing at every size and with the loop at every size."""

    def each_switch(self, look):
        for value in (None, 1, 10 ** 9):
            patch = mock.patch.dict(effects.VECTOR_FROM, {look: value}) if value else mock.patch.dict(effects.VECTOR_FROM)
            with patch:
                yield value

    def check_plain(self, look, old, flows=FLOWS[:3]):
        rnd = random.Random(14)
        times = [0.0, 0.033, 1.5, 61.2, 3600.7, 86400.123] + [rnd.uniform(0, 5000) for _ in range(4)]
        for switch in self.each_switch(look):
            for ctx in flows:
                for n in AMBIENT_SIZES:
                    for speed in (1, 37, 100):
                        for colors in (("#ff3300", "#0044ff"), ("#00ff88", "#ffee00")):
                            st = state(look, speed=speed, color=colors[0], color2=colors[1])
                            mem_new, mem_old = {}, {}
                            for t in times:
                                got = EFFECTS[look].render(t, n, st, mem_new, dict(ctx))
                                want = old(t, n, st, dict(ctx)) if look != "twinkle" else old(t, n, st, mem_old, dict(ctx))
                                if got != want:
                                    self.fail(f"{look}: n={n} speed={speed} colors={colors} t={t} ctx={ctx} switch={switch}: "
                                              f"{[(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w][:3]}")

    def test_wave(self):
        self.check_plain("wave", old_wave_plain)

    def test_comet(self):
        self.check_plain("comet", old_comet_plain)

    def test_starlight(self):
        self.check_plain("twinkle", old_twinkle_plain)

    def test_pc_load(self):
        rnd = random.Random(15)
        for switch in self.each_switch("pc_load"):
            for ctx in FLOWS:
                for n in AMBIENT_SIZES:
                    for colors in (("#ff3300", "#0044ff"), ("#00ff88", "#ffee00")):
                        st = state("pc_load", color=colors[0], color2=colors[1])
                        mem_new, mem_old = {}, {}
                        t = rnd.uniform(0, 5000)
                        for k in range(12):
                            t += rnd.choice((0.033, 0.033, 0.1, 0.5, 7.3))
                            c = dict(ctx, load=(rnd.choice((0.0, 1.0, rnd.random())), rnd.random()), gpu=k % 3 == 0)
                            got, want = EFFECTS["pc_load"].render(t, n, st, mem_new, dict(c)), old_pc_load(t, n, st, mem_old, dict(c))
                            if got != want:
                                self.fail(f"pc_load: n={n} colors={colors} k={k} ctx={ctx} switch={switch}")

    def test_a_bar_of_no_width_goes_the_long_way(self):
        """A light that spans nothing of the stage crashed before (a division by zero); it still does, not a wrong color."""
        ctx = {"flow": True, "span": (0.5, 0.5, "front"), "load": (0.5, 0.5)}
        for n in (3, 40):
            with self.assertRaises(ZeroDivisionError):
                EFFECTS["pc_load"].render(1.0, n, state("pc_load"), {}, dict(ctx))

    def test_typing_ripples(self):
        rnd = random.Random(16)
        for n in (1, 2, 3, 7, 24, 92, 600):
            for board in (False, True):
                for speed in (1, 50, 100):
                    st = state("typing", speed=speed, color="#ff3300", color2="#0044ff")
                    mem_new, mem_old = {}, {}
                    fixture = {"geometry": [((i % 23) / 23, (i // 23) / 4) for i in range(n)]} if board else None
                    t = rnd.uniform(0, 5000)
                    for k in range(14):
                        t += rnd.choice((0.033, 0.033, 0.1, 0.5))
                        presses = sorted(((rnd.uniform(0, 3), rnd.random(), rnd.random()) for _ in range(rnd.choice((0, 1, 2, 3, 5, 9)))),
                                         reverse=True)
                        ctx = {"keys": presses, "fixture": fixture}
                        got, want = EFFECTS["typing"].render(t, n, st, mem_new, dict(ctx)), old_typing(t, n, st, mem_old, dict(ctx))
                        if got != want:
                            self.fail(f"typing: n={n} board={board} speed={speed} k={k} presses={len(presses)}: "
                                      f"{[(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w][:3]}")

    def test_key_heat_goes_cold_with_the_colors_of_the_general_path(self):
        """Nobody typing: the cold frame that is worked out once for each size is what the ramp gives for a level of nothing."""
        own = effects.own_colors(state("key_heat", my_colors=OWN))
        for n in (1, 2, 3, 24, 92, 600):
            zero = np.zeros(n)
            self.assertEqual(list(effects._cold_keys(None, n)), _rgb(effects._ramp(zero, effects.HEAT_SCALE)))
            self.assertEqual(list(effects._cold_keys(own, n)), _rgb(effects._through(own, zero, False) * (0.2 + 0.8 * zero)[:, None]))
        # ... and a keyboard that was typed on and is left alone cools down to it, frame by frame the same as the ramp says
        for look_kw in ({}, {"my_colors": OWN}):
            st, mem = state("key_heat", speed=100, **look_kw), {}
            cold = None
            for k in range(300):
                t = 10.0 + k * 1.0
                keys_now = [(0.2, 0.3, 0.4), (0.5, 0.6, 0.2)] if k < 3 else []
                got = EFFECTS["key_heat"].render(t, 24, st, mem, {"keys": keys_now})
                if not mem["shown"]:
                    cold = cold or got
                    self.assertEqual(got, list(effects._cold_keys(effects.own_colors(st), 24)))
            self.assertIsNotNone(cold, "the heat never went out")

    def test_the_colors_in_order_are_the_blends_of_each_stretch(self):
        """_through blends every LED in one go; it was a blend for each stretch between two colors that has LEDs in it."""
        def old_through(colors, u, cyclic):
            u = np.clip(np.atleast_1d(np.asarray(u, float)), 0.0, 1.0)
            count = len(colors)
            parts = count if cyclic else count - 1
            pos = u * parts
            at = np.minimum(np.floor(pos).astype(int), parts - 1)
            frac = pos - at
            out = np.empty((len(u), 3))
            for k in range(parts):
                hit = at == k
                if hit.any():
                    out[hit] = effects.blend(colors[k], colors[(k + 1) % count], frac[hit])
            return out

        rnd = random.Random(33)
        palettes = [effects.own_colors(state("rainbow", my_colors=OWN)), ((255, 255, 255), (255, 0, 0)), ((0, 0, 0), (255, 255, 255), (10, 200, 30)),
                    ((120, 120, 120), (121, 120, 120)), ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255)),
                    [np.array((255.0, 40.0, 0.0)), np.array((0.0, 30.0, 255.0))], ((30, 30, 30), (230, 60, 40), (30, 90, 200), (20, 20, 30))]
        for colors in palettes:
            for cyclic in (False, True):
                parts = len(colors) if cyclic else len(colors) - 1
                for n in (1, 2, 3, 24, 92, 600):
                    u = np.array([rnd.random() for _ in range(n)] + [0.0, 1.0] + [k / parts for k in range(parts + 1)] + [rnd.uniform(-0.3, 1.3)])
                    self.assertEqual(effects._through(colors, u, cyclic).tolist(), old_through(colors, u, cyclic).tolist())

    def test_the_ramps_are_the_ramps(self):
        rnd = random.Random(2)
        v = np.array([rnd.uniform(-0.2, 1.2) for _ in range(300)])
        for stops in (effects.OCEAN, effects.CANDLE, effects.SUNSET, effects.HEAT_SCALE):
            old = np.stack([np.interp(v, [p for p, _ in stops], [c[k] for _, c in stops]) for k in range(3)], axis=1)
            self.assertEqual(effects._ramp(v, stops).tolist(), old.tolist())

    def test_clip_is_what_np_clip_is(self):
        rnd = random.Random(4)
        for _ in range(50):
            a = np.array([rnd.uniform(-5, 300) for _ in range(rnd.randrange(1, 90))])
            for lo, hi in ((0.0, 1.0), (0, 255), (-1.0, 1.0), (2, 9)):
                self.assertEqual(effects._clip(a, lo, hi).tolist(), np.clip(a, lo, hi).tolist())
        self.assertEqual(int(effects._clip(0.28 / (4.5 * 0.04), 2, 9)), int(np.clip(0.28 / (4.5 * 0.04), 2, 9)))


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


OWN = ["#ff2200", "#22ff00", "#0033ff"]       # (the person's own colors)
WIDE_SIZES = (0,1, 2, 3, 4, 6, 8, 9, 10, 11, 15, 16, 23, 24, 25, 32, 40, 48, 64, 80, 92, 128, 200, 600)
APP_DEFAULT = (effects.APP_COLORS[0], effects.APP_COLORS[1])      # (the colors a light has until someone picks others)


def presses_at(t, n, k):
    """The ctx of Typing and Key heat: a press every 0.37 s somewhere on the board, and the keyboard's own LED places for
    the sizes where there is a board (92)."""
    out = [(t - k2 * 0.37, (k2 * 0.137) % 1.0, (k2 * 0.31) % 1.0) for k2 in range(int(t / 0.37) - 8, int(t / 0.37) + 1)
           if t - k2 * 0.37 <= 3.0]
    ctx = {"keys": out}
    if n == 92:
        ctx["fixture"] = {"geometry": [((i % 23) / 23, (i // 23) / 4) for i in range(n)]}
    return ctx


def load_at(t, n, k):
    return {"load": (0.45 + 0.4 * math.sin(t * 2), 0.3 + 0.3 * math.cos(t)), "gpu": k % 3 == 0}


def weather_of(kind, day=True, temp=12.0):
    return lambda t, n, k: {"weather": {"kind": kind, "day": day, "temp": temp}}


def wide_digest(look, extra=None, colors=("#ff3300", "#0044ff"), when=(0.0, 5000.0), **state_kw):
    """A fingerprint of what a look draws for a wide grid of sizes (every size where a look may switch from its loop to numpy,
    a bulb, a light of nothing), speeds, flows, moments, slow lights now and then and colors (the look's own, a pair, the
    person's own), with the seeds of the run fixed. `extra(t, n, k)` adds what a look is told besides (keys, load, weather)."""
    h = hashlib.sha256()
    rnd = random.Random(31)
    with mock.patch.object(effects, "HOLIDAY_SEED", 99), mock.patch.object(effects, "NIGHT_SEED", 1234), \
            mock.patch.object(effects, "STORM_SEED", 777):
        for flow in FLOWS:
            for n in WIDE_SIZES:
                for speed in (1, 37, 100):
                    st = state(look, speed=speed, color=colors[0], color2=colors[1], **state_kw)
                    mem = {}
                    t = rnd.uniform(*when)
                    for k in range(10):
                        t += rnd.choice((0.033, 0.033, 0.1, 0.5, 7.3))
                        ctx = dict(flow, fps=10 if k % 5 == 4 else 30)
                        if extra:
                            ctx.update(extra(t, n, k))
                        h.update(repr(EFFECTS[look].render(t, n, st, mem, ctx)).encode())
    return h.hexdigest()[:16]


# The looks of the third pass, each as the digest tests run it: (look, what it is told, colors, the person's colors, when).
DIGESTS = {
    "rainbow, own colors": dict(look="rainbow", my_colors=OWN),
    "spectrum, own colors": dict(look="spectrum", my_colors=OWN),
    "gradient": dict(look="gradient"),
    "gradient, own colors": dict(look="gradient", my_colors=OWN),
    "matrix, own colors": dict(look="matrix", my_colors=OWN),
    "wave": dict(look="wave"),
    "wave, own colors": dict(look="wave", my_colors=OWN),
    "wave, the app's colors": dict(look="wave", colors=APP_DEFAULT),
    "comet": dict(look="comet"),
    "comet, own colors": dict(look="comet", my_colors=OWN),
    "twinkle": dict(look="twinkle"),
    "twinkle, own colors": dict(look="twinkle", my_colors=OWN),
    "ocean": dict(look="ocean"),
    "lava": dict(look="lava"),
    "storm": dict(look="storm", when=(960.0, 1040.0)),
    "snow": dict(look="snow"),
    "holiday lights": dict(look="string_lights"),
    "holiday lights, own colors": dict(look="string_lights", my_colors=OWN),
    "candy cane": dict(look="candy_cane"),
    "candy cane, the app's colors": dict(look="candy_cane", colors=APP_DEFAULT),
    "candy cane, own colors": dict(look="candy_cane", my_colors=OWN),
    "fireflies": dict(look="fireflies"),
    "rain": dict(look="rain"),
    "starfield": dict(look="starfield"),
    "starfield, own colors": dict(look="starfield", my_colors=OWN),
    "disco ball": dict(look="disco_ball"),
    "disco ball, own colors": dict(look="disco_ball", my_colors=OWN),
    "plasma": dict(look="plasma"),
    "plasma, the app's colors": dict(look="plasma", colors=APP_DEFAULT),
    "plasma, own colors": dict(look="plasma", my_colors=OWN),
    "sunset": dict(look="sunset"),
    "typing ripples": dict(look="typing", extra=presses_at, when=(100.0, 5000.0)),
    "key heat": dict(look="key_heat", extra=presses_at, when=(100.0, 5000.0)),
    "key heat, own colors": dict(look="key_heat", extra=presses_at, my_colors=OWN, when=(100.0, 5000.0)),
    "typing ripples, nobody typing": dict(look="typing", extra=lambda t, n, k: {"keys": []}),
    "key heat, nobody typing": dict(look="key_heat", extra=lambda t, n, k: {"keys": []}),
    "key heat, own colors, nobody typing": dict(look="key_heat", extra=lambda t, n, k: {"keys": []}, my_colors=OWN),
    "pc load": dict(look="pc_load", extra=load_at),
    "weather: rain": dict(look="weather", extra=weather_of("rain", True, 8.0)),
    "weather: snow at night": dict(look="weather", extra=weather_of("snow", False, -3.0)),
    "weather: a storm": dict(look="weather", extra=weather_of("storm", True, 31.0), when=(960.0, 1040.0)),
    "weather: sunny": dict(look="weather", extra=weather_of("sunny", True, 25.0)),
    "weather: clouds": dict(look="weather", extra=weather_of("clouds", True, 5.0)),
    "weather: overcast at night": dict(look="weather", extra=weather_of("overcast", False, None)),
    "weather: fog": dict(look="weather", extra=weather_of("fog", True, 12.0)),
    "weather: unknown": dict(look="weather"),
    "album colors": dict(look="album_colors", extra=lambda t, n, k: {"album": {"colors": [(230, 60, 40), (30, 90, 200), (240, 200, 60), (20, 20, 30)]}}),
    "album colors, nothing playing": dict(look="album_colors"),
}


def digest_of(name):
    return wide_digest(**DIGESTS[name])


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


class SameColorsAsBeforeOnAWideGrid(unittest.TestCase):
    """The looks of the third pass, held against what the code before it drew (WIDE_BEFORE): for every size round each switch
    from a loop to numpy, a bulb and a light of nothing, three speeds, four flows, moments (a strike of lightning among
    them), slow lights now and then and colors (the look's own, the app's, a pair, the person's own)."""

    def test_every_look_has_its_digest_from_before(self):
        self.assertEqual(set(DIGESTS), set(WIDE_BEFORE))

    def test_every_look_draws_what_it_drew(self):
        for name in DIGESTS:
            with self.subTest(name):
                self.assertEqual(digest_of(name), WIDE_BEFORE[name])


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


class FakeKeys:
    """Key presses on a fixed schedule (one every 0.37 s, somewhere on the board, kept three seconds), from the clock the
    test gives the run: nothing watches the keyboard."""

    def recent(self, now):
        c, out = Heard.clock, []
        for k in range(int(c / 0.37) - 8, int(c / 0.37) + 1):
            if k >= 0 and c - k * 0.37 <= 3.0:
                out.append((c - k * 0.37, (k * 0.137) % 1.0, (k * 0.31) % 1.0))
        return out


class FakeLoad:
    """A processor and a graphics card that are busy by turns."""

    def request(self, now):
        return 0.45 + 0.4 * math.sin(Heard.clock * 2), 0.3 + 0.3 * math.cos(Heard.clock)


class FakeWeather:
    def __init__(self, weather):
        self.weather = weather

    def request(self, now):
        return self.weather


class FakeAlbum:
    def __init__(self, colors):
        self.colors = colors

    def request(self, now):
        return {"colors": self.colors} if self.colors else {}

    def release(self):
        pass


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


def run(look, frames=45, soft=False, flow=False, balance=False, painted=False, cap=None, hush=False, weather=None, album=None,
        start=1000.0, **state_kw):
    """The frames every light was sent in a run with a fixed clock, as a fingerprint."""
    real_rng = np.random.default_rng
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.object(engine, "SLOW_SEND", 1e9), \
            mock.patch.object(effects, "NIGHT_SEED", 1234), \
            mock.patch.object(effects, "HOLIDAY_SEED", 99), \
            mock.patch.object(effects, "STORM_SEED", 777), \
            mock.patch.object(Heard, "hush", hush), \
            mock.patch.object(np.random, "default_rng", lambda *a: real_rng(42)):    # (the clock of the sends, and every die, are fixed)
        m, devs = setup(tmp, look, **state_kw)
        m.engine.show._rng = random.Random(5)
        m.engine.keys, m.engine.load, m.engine.weather, m.engine.album = FakeKeys(), FakeLoad(), FakeWeather(weather), FakeAlbum(album)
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
                m.engine._frame(start + k / FPS)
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

STRIKE = 1016.65                              # (the clock of a run that has a strike of lightning in it, with the seed of the run)
RAINY = {"kind": "rain", "day": True, "temp": 8.0}

# The third pass: the looks that still were heavy.
RUNS.update({
    "wave": ("wave", {}),
    "wave, own colors, flow, dimmed": ("wave", {"flow": True, "brightness": 70, "my_colors": OWN}),
    "comet": ("comet", {"brightness": 85}),
    "comet, flow, own colors": ("comet", {"flow": True, "my_colors": OWN}),
    "twinkle": ("twinkle", {}),
    "twinkle, own colors, soft": ("twinkle", {"soft": True, "my_colors": OWN}),
    "ocean": ("ocean", {}),
    "ocean with flow, dimmed, balanced": ("ocean", {"flow": True, "brightness": 70, "balance": True}),
    "lava": ("lava", {}),
    "lava with flow, soft": ("lava", {"flow": True, "soft": True}),
    "storm, a strike": ("storm", {"start": STRIKE}),
    "storm with flow, a strike, soft": ("storm", {"flow": True, "soft": True, "start": STRIKE}),
    "snow": ("snow", {}),
    "snow with flow, dimmed": ("snow", {"flow": True, "brightness": 60}),
    "holiday lights": ("string_lights", {}),
    "holiday lights with flow, own colors": ("string_lights", {"flow": True, "my_colors": OWN}),
    "candy cane": ("candy_cane", {}),
    "candy cane with flow, own colors": ("candy_cane", {"flow": True, "my_colors": OWN}),
    "fireflies": ("fireflies", {}),
    "fireflies with flow": ("fireflies", {"flow": True, "balance": True}),
    "rain": ("rain", {}),
    "rain with flow, dimmed": ("rain", {"flow": True, "brightness": 70}),
    "starfield": ("starfield", {}),
    "starfield with flow, own colors": ("starfield", {"flow": True, "my_colors": OWN}),
    "disco ball": ("disco_ball", {}),
    "disco ball with flow, own colors": ("disco_ball", {"flow": True, "my_colors": OWN}),
    "plasma": ("plasma", {}),
    "plasma, own colors, painted keys": ("plasma", {"my_colors": OWN, "painted": True}),
    "sunset": ("sunset", {}),
    "sunset with flow": ("sunset", {"flow": True}),
    "typing ripples": ("typing", {"frames": 90}),
    "typing ripples, soft, painted keys": ("typing", {"frames": 90, "soft": True, "painted": True}),
    "key heat": ("key_heat", {"frames": 90}),
    "key heat, own colors": ("key_heat", {"frames": 90, "my_colors": OWN}),
    "pc load": ("pc_load", {}),
    "pc load with flow, dimmed": ("pc_load", {"flow": True, "brightness": 70}),
    "weather: rain": ("weather", {"weather": RAINY}),
    "weather: snow at night, with flow": ("weather", {"weather": {"kind": "snow", "day": False, "temp": -3.0}, "flow": True}),
    "weather: a storm": ("weather", {"weather": {"kind": "storm", "day": True, "temp": 31.0}, "start": STRIKE}),
    "weather: sunny": ("weather", {"weather": {"kind": "sunny", "day": True, "temp": 25.0}}),
    "weather: clouds with flow": ("weather", {"weather": {"kind": "clouds", "day": True, "temp": 5.0}, "flow": True}),
    "weather: overcast at night": ("weather", {"weather": {"kind": "overcast", "day": False, "temp": None}}),
    "weather: fog": ("weather", {"weather": {"kind": "fog", "day": True, "temp": 12.0}}),
    "weather: unknown": ("weather", {}),
    "album colors": ("album_colors", {"album": [(230, 60, 40), (30, 90, 200), (240, 200, 60), (20, 20, 30)]}),
    "album colors, nothing playing, with flow": ("album_colors", {"flow": True}),
})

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
    "wave": ("acac906883d4b97e", 465),
    "wave, own colors, flow, dimmed": ("b1b3f2265d43f846", 465),
    "comet": ("6a9d99c20acde82a", 465),
    "comet, flow, own colors": ("cc789797bd9810a7", 465),
    "twinkle": ("a198ae22bceb8784", 465),
    "twinkle, own colors, soft": ("87553af35e535e43", 465),
    "ocean": ("cfa5eda0ac3f387d", 465),
    "ocean with flow, dimmed, balanced": ("729e430c1def1b6d", 465),
    "lava": ("47993b550d0c8c6b", 465),
    "lava with flow, soft": ("16ea0a47e08b80d7", 465),
    "storm, a strike": ("4bac899bd18acd33", 465),
    "storm with flow, a strike, soft": ("227faae3125a1a2c", 465),
    "snow": ("84cdb82ecf1f3db8", 465),
    "snow with flow, dimmed": ("96909bcf1e606493", 465),
    "holiday lights": ("848a1989180d2b43", 465),
    "holiday lights with flow, own colors": ("3d98a589bdf4bda7", 465),
    "candy cane": ("cceec12fac2f3a19", 465),
    "candy cane with flow, own colors": ("c6d40e0b4ecea702", 465),
    "fireflies": ("6276eee6610e295e", 465),
    "fireflies with flow": ("b5b48ad178f947f0", 465),
    "rain": ("a210ebb6525a7bd3", 465),
    "rain with flow, dimmed": ("09d7a68ba7548312", 465),
    "starfield": ("50f16d20072b50e0", 465),
    "starfield with flow, own colors": ("b9155099228d2748", 465),
    "disco ball": ("0d48d335ab28b1f8", 465),
    "disco ball with flow, own colors": ("8c4b9fb00ce364fa", 465),
    "plasma": ("ac861548130f2ce2", 465),
    "plasma, own colors, painted keys": ("ad4156d864d44d06", 465),
    "sunset": ("e85cfcf598319d60", 465),
    "sunset with flow": ("7bb85abdb910f251", 465),
    "typing ripples": ("b6c570fee05377b3", 930),
    "typing ripples, soft, painted keys": ("f13f7ba77a2ead48", 930),
    "key heat": ("e2ace1c88f3007ef", 930),
    "key heat, own colors": ("4b3140428e753e74", 930),
    "pc load": ("9bbd47a2845af74f", 465),
    "pc load with flow, dimmed": ("20f9967cf3233141", 465),
    "weather: rain": ("387d87e21157ebea", 465),
    "weather: snow at night, with flow": ("27560b046f131acc", 465),
    "weather: a storm": ("cc8b90104693cc9e", 465),
    "weather: sunny": ("887c679aad095b03", 465),
    "weather: clouds with flow": ("2ddde848c1dff0a2", 465),
    "weather: overcast at night": ("aa7f032a5822bf8e", 465),
    "weather: fog": ("24ccbd4e6a1350f7", 465),
    "weather: unknown": ("5dbb99bfb332bd5a", 465),
    "album colors": ("d4b40d0b3df7ec1c", 465),
    "album colors, nothing playing, with flow": ("bb7653c0237c311c", 465),
}

# What the grids of sizes, speeds, flows and moments drew (wide_digest) before the change.
WIDE_BEFORE = {
    "rainbow, own colors": "c4435699300a072c",
    "spectrum, own colors": "7a1cd0cca0c7a10e",
    "gradient": "c09655ae863421b7",
    "gradient, own colors": "fa42777de75aaaa3",
    "matrix, own colors": "6a49d59ba8d705f9",
    "wave": "f24a7c3a3cd74f20",
    "wave, own colors": "f97457bb22b7ba7d",
    "wave, the app's colors": "2ed407a7e9435713",
    "comet": "c8678523a3726208",
    "comet, own colors": "842b3b8494c83916",
    "twinkle": "5c7307a886d4468e",
    "twinkle, own colors": "6e2aef4b89626bee",
    "ocean": "3fdc51bdbb672c8b",
    "lava": "618eaaf11c41b67a",
    "storm": "54e9ba66f0bb4c6a",
    "snow": "97d2c59b7f52be2c",
    "holiday lights": "b0d8593634af7d28",
    "holiday lights, own colors": "54349588ac36f15e",
    "candy cane": "1978d6c46c62c076",
    "candy cane, the app's colors": "ef8bb1f0278fc2e1",
    "candy cane, own colors": "628de790ab917097",
    "fireflies": "d9bba50f204b5e49",
    "rain": "0e1eb51e947b2c47",
    "starfield": "4d659ae793c333c6",
    "starfield, own colors": "4a2216009f514c2d",
    "disco ball": "a53829fc413b3f47",
    "disco ball, own colors": "77adbe5717f32e9a",
    "plasma": "5811dbda6654685f",
    "plasma, the app's colors": "b09ceb1d1dc9da08",
    "plasma, own colors": "a3d09d69d2ec72e2",
    "sunset": "e30d74e56dbbe84a",
    "typing ripples": "cc1b530ec4621b7a",
    "key heat": "f5fdc79e1d4d5ee8",
    "key heat, own colors": "d1ae1583a0605464",
    "typing ripples, nobody typing": "d759bdb704b435c2",
    "key heat, nobody typing": "d70e3fac2afd222e",
    "key heat, own colors, nobody typing": "f9ef3462a0894728",
    "pc load": "ef42c029a68d3e53",
    "weather: rain": "b876c71e92bdc481",
    "weather: snow at night": "570142a17a604001",
    "weather: a storm": "b2287475d4756684",
    "weather: sunny": "3fb55db0863843e2",
    "weather: clouds": "f6d17867658610ce",
    "weather: overcast at night": "5a52acfb4334c72d",
    "weather: fog": "e5710b57098d2759",
    "weather: unknown": "0b4538ad8016e200",
    "album colors": "c4bbf5ad8fec8f65",
    "album colors, nothing playing": "17a5cff93eba40fa",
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


# The third pass: (look, the most milliseconds a frame of the 13 lights may take): about twice what the look takes now (PC load is
# well under what it took; for the others, which got leaner by less, this guards against a step back).
AMBIENT_FRAME = (("wave", 0.55), ("comet", 0.6), ("twinkle", 0.8), ("pc_load", 0.5), ("typing", 0.85), ("key_heat", 1.0),
                 ("ocean", 1.1), ("lava", 1.6), ("storm", 1.0), ("snow", 1.5), ("string_lights", 1.1), ("fireflies", 1.1),
                 ("rain", 1.7), ("starfield", 1.7), ("disco_ball", 1.4), ("plasma", 1.3), ("sunset", 1.2), ("weather", 1.8),
                 ("album_colors", 1.4))
# ... and for one strip of 600 LEDs.
AMBIENT_STRIP = (("wave", 0.15), ("comet", 0.16), ("twinkle", 0.22), ("pc_load", 0.075), ("typing", 0.22), ("key_heat", 0.3),
                 ("ocean", 0.17), ("lava", 0.22), ("storm", 0.2), ("snow", 0.32), ("string_lights", 0.15), ("fireflies", 0.2),
                 ("rain", 0.37), ("starfield", 0.3), ("disco_ball", 0.25), ("plasma", 0.28), ("sunset", 0.26), ("weather", 0.5))


FRESH = os.environ.get("GLOWSTAGE_TIMING_FRESH") == "1"


def fresh_verdict(result: unittest.TestResult) -> dict:
    """What the fresh process tells the suite: {"ran": tests run, "bad": {test method name: what went wrong}}. A failure
    inside a subTest counts for its test, and trouble that belongs to no test (the class's setUpClass or tearDownClass)
    is kept under its own description: the suite fails on every name it can't match to a test, so nothing the fresh
    process complained about goes unnoticed."""
    bad: dict[str, str] = {}
    for found, text in result.failures + result.errors:
        name = getattr(getattr(found, "test_case", found), "_testMethodName", None) or found.id()
        bad[name] = bad[name] + "\n" + text if name in bad else text
    return {"ran": result.testsRun, "bad": bad}


class FreshVerdictTest(unittest.TestCase):
    """What the fresh process reports back must not lose a failure, whatever kind it is."""

    @staticmethod
    def outcome(case):
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
        return fresh_verdict(result)

    def test_a_failure_inside_a_subtest_counts_for_its_test(self):
        class Case(unittest.TestCase):
            def test_slow_look(self):
                with self.subTest("comet"):
                    self.fail("too slow")

            def test_fine(self):
                pass
        got = self.outcome(Case)
        self.assertEqual(got["ran"], 2)
        self.assertEqual(list(got["bad"]), ["test_slow_look"])
        self.assertIn("too slow", got["bad"]["test_slow_look"])

    def test_trouble_in_the_class_is_not_lost(self):
        class Case(unittest.TestCase):
            @classmethod
            def tearDownClass(cls):
                raise RuntimeError("the class could not be cleaned up")

            def test_fine(self):
                pass
        got = self.outcome(Case)
        self.assertEqual(got["ran"], 1)
        self.assertEqual(len(got["bad"]), 1)
        name, text = next(iter(got["bad"].items()))
        self.assertNotEqual(name, "test_fine")       # (it belongs to no test: the suite fails on it)
        self.assertIn("could not be cleaned up", text)

    def test_two_failures_of_one_test_are_both_kept(self):
        class Case(unittest.TestCase):
            def test_slow_look(self):
                for look in ("wave", "comet"):
                    with self.subTest(look):
                        self.fail(f"{look} too slow")
        text = self.outcome(Case)["bad"]["test_slow_look"]
        self.assertIn("wave too slow", text)
        self.assertIn("comet too slow", text)


class FrameTime(unittest.TestCase):
    """Upper bounds, about twice what the looks take now and well under what they took as loops.

    Timed in a process of their own: in the full suite, threads that earlier tests left running share this
    process's interpreter and make every timing two or three times slower, so the numbers would say nothing
    about the looks. The class runs once more in a fresh interpreter (GLOWSTAGE_TIMING_FRESH=1) and each test
    here passes or fails with what it measured there."""

    fresh: dict | None = None       # {"ran": n, "bad": {test name: what went wrong}} from the fresh process
    fresh_output = ""

    @classmethod
    def setUpClass(cls):
        if FRESH:
            return
        root = Path(__file__).resolve().parent.parent
        code = ("import json, unittest\n"
                f"suite = unittest.defaultTestLoader.loadTestsFromName({__name__ + '.FrameTime'!r})\n"
                "result = unittest.TestResult()\n"
                "suite.run(result)\n"
                f"from {__name__} import fresh_verdict\n"
                "print('FRESH RESULT ' + json.dumps(fresh_verdict(result)))\n")
        run = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=900,
                             encoding="utf-8", errors="replace",
                             env={**os.environ, "GLOWSTAGE_TIMING_FRESH": "1", "PYTHONIOENCODING": "utf-8"})
        cls.fresh_output = (run.stdout + run.stderr)[-4000:]
        found = re.search(r"^FRESH RESULT (.*)$", run.stdout, re.MULTILINE)
        cls.fresh = json.loads(found.group(1)) if found else None

    def setUp(self):
        if FRESH:
            return
        tests = unittest.defaultTestLoader.getTestCaseNames(type(self))
        if not self.fresh or self.fresh.get("ran") != len(tests):
            self.fail(f"the timings didn't all run in a fresh process:\n{self.fresh_output}")
        stray = {name: text for name, text in self.fresh["bad"].items() if name not in tests}
        if stray:       # (trouble of no test's own, say in the class's setUpClass: not a pass)
            self.fail("the fresh process had trouble besides the tests:\n" + "\n".join(stray.values()))
        trouble = self.fresh["bad"].get(self._testMethodName)
        if trouble:
            self.fail(f"in a fresh process:\n{trouble}")

    def run(self, result=None):
        # (outside the fresh process the measuring body is not run again: setUp already took its verdict)
        if not FRESH:
            method = getattr(self, self._testMethodName)
            setattr(self, self._testMethodName, lambda: None)
            try:
                return super().run(result)
            finally:
                setattr(self, self._testMethodName, method)
        return super().run(result)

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

    def test_a_frame_of_13_lights_with_the_looks_of_the_third_pass(self):
        """The same, for the looks that were left (before: Wave 0.5, Comet 0.55, Starlight 0.6, PC load 0.9, Typing ripples 1.3
        with keys pressed, Rain 1.1, Weather outside in rain 1.3 ms). The keys, the load, the weather and the cover are made up."""
        for look, limit in AMBIENT_FRAME:
            with tempfile.TemporaryDirectory() as tmp:
                m, devs = setup(tmp, look, brightness=85)
                m.engine.keys, m.engine.load, m.engine.weather, m.engine.album = FakeKeys(), FakeLoad(), FakeWeather(RAINY), FakeAlbum(None)
                try:
                    clock = itertools.count(1)
                    Heard.clock = 1.0
                    m.engine._frame(1000.0)
                    ms = settled(lambda: best_of(4, lambda: [m.engine._frame(1000.0 + next(clock) / FPS) for _ in range(60)]) / 60 * 1000, limit)
                    print(f"{look}, 13 lights: {ms:.3f} ms/frame")
                    self.assertLess(ms, limit, look)
                finally:
                    m._stop.set()

    def test_a_strip_of_600_leds_with_the_looks_of_the_third_pass(self):
        Heard.clock = 1.0
        for look, limit in AMBIENT_STRIP:
            st, mem = state(look), {}
            ctx = {"audio": Heard().request(), "flow": False, "span": (0.0, 1.0, "front"), "fps": 30, "weather": RAINY, **presses_at(20.0, 600, 0),
                   **load_at(20.0, 600, 0)}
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
