"""App-driven effects. The engine renders these for every device on a shared clock, so
the PC, the WLED strips and the Nanoleaf panels animate in sync."""

from __future__ import annotations

import bisect
import functools
import math
import random
import time

import numpy as np

try:        # np.clip is this very ufunc behind two wrappers (~0.7 us more a call, and a look makes a dozen)
    from numpy._core.umath import clip as _clip
except ImportError:         # (numpy 1: the same ufunc, kept in another place)
    from numpy.core.umath import clip as _clip

from . import albumcolors, appcolor, breathe, follow, keys, paintkeys, show, signals, sun
from .audio import FLASH_GAP, quiet
from .colors import RGB, hex_to_rgb, hsv, kelvin_to_rgb, lerp, scale
from .elite import LENGTH as ED_LENGTH
from .games import DOTA_LENGTH
from .lol import LENGTH
from .warthunder import LENGTH as WT_LENGTH
from .racing import LENGTH as RACING_LENGTH
from .rocket_league import BLUE as _RL_BLUE_RGB, LENGTH as RL_LENGTH, ORANGE as _RL_ORANGE_RGB
from .state import LightState


def rate(speed: int) -> float:
    """Map speed 1..100 to cycles per second on a log scale (~0.03 Hz .. 3 Hz)."""
    return 0.03 * (100 ** (speed / 100))


def _hash01(i: int, seed: int) -> float:
    h = (i * 374761393 + seed * 668265263) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return (h ^ (h >> 16)) / 0xFFFFFFFF


def _noise(x: float, seed: int) -> float:
    """Smooth 1-D value noise in 0..1."""
    i = math.floor(x)
    f = x - i
    a, b = _hash01(i, seed), _hash01(i + 1, seed)
    f = f * f * (3 - 2 * f)
    return a + (b - a) * f


STEPS_PER_SECOND = 2.5    # the most color changes a second that a look's own colors may make (they can be light and dark by turns)


def _own_pace(cycles: float, steps: int) -> float:
    """A look that runs through the person's own colors, `cycles` rounds a second with `steps` changes of
    color in a round: slowed so that it never makes more than STEPS_PER_SECOND of them (a light and a dark
    color by turns, one after the other, would be a flash each: three a second is the limit for people
    sensitive to flashing light)."""
    return min(cycles, STEPS_PER_SECOND / max(steps, 1))


def _places(n: int, ctx: dict) -> list[float]:
    """Where each LED sits, 0..1: along the light itself, or with "Flow across all lights"
    (ctx["flow"]) along the stage, so one animation runs from light to light."""
    return _places_arr(n, ctx).tolist()


@functools.lru_cache(maxsize=256)
def _places_of(n: int, flow: bool, start: float, end: float) -> np.ndarray:
    """The numbers of _places, as a read-only array: worked out once for each light (they are the same every frame)."""
    i = np.arange(n)
    out = start + (end - start) * (i + 0.5) / n if flow else i / max(n, 1)
    out.setflags(write=False)
    return out


def _places_arr(n: int, ctx: dict) -> np.ndarray:
    """_places as a read-only array, for the looks that work on a whole light at once."""
    if ctx.get("flow"):
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        return _places_of(n, True, float(start), float(end))
    return _places_of(n, False, 0.0, 0.0)


# From this many LEDs on a look draws the light in one go with numpy; a few LEDs are quicker in a plain loop (a
# numpy call costs ~20 us before it has done anything, a loop turn 0.4 us), and the numbers are the same either way.
VECTOR_FROM_HSV = 80
VECTOR_FROM_NOISE = 24
# ... and the music looks, each from where it has been measured to win (a look with a lot to set up goes later):
VECTOR_FROM = {"music_spectrum": 40, "music_ripple": 60, "music_vu": 32, "music_party": 56, "music_romantic": 32,
               "music_organ": 28, "music_bloom": 64, "music_meteor": 48, "music_fire": 28, "music_aurora": 36,
               "pc_load": 16, "wave": 28, "comet": 28, "twinkle": 28}


@functools.lru_cache(maxsize=256)
def _iota(n: int) -> np.ndarray:
    """0 .. n-1 as a read-only array (the LEDs of a light of n)."""
    out = np.arange(n)
    out.setflags(write=False)
    return out


@functools.lru_cache(maxsize=256)
def _along(n: int, d: int) -> np.ndarray:
    """i / d for every LED i of a light of n, as a read-only array: how far along the light each LED is."""
    out = np.arange(n) / d
    out.setflags(write=False)
    return out


def _tuples(a: np.ndarray) -> list[RGB]:
    """An n x 3 array of whole numbers as a list of (r, g, b): no list for each color on the way."""
    return list(zip(*a.T.tolist()))


def _hsv_arr(h: np.ndarray, s: float, v) -> np.ndarray:
    """hsv() of colors.py for a whole array of hues (and, if you like, an array of values), the very same numbers:
    colorsys's steps in the same order, so every color is the one the loop over hsv() gave. An n x 3 array of whole
    numbers (_hsv_np makes the list of colors of it; a look that goes on with the numbers asks for the array)."""
    s = min(1.0, max(0.0, s))
    if s == 0.0:
        return np.array([hsv(float(x), s, float(y)) for x, y in zip(h, np.broadcast_to(v, np.shape(h)))], dtype=np.int32).reshape(-1, 3)
    v = _clip(v, 0.0, 1.0)
    h6 = np.mod(h, 1.0) * 6.0
    i = h6.astype(np.int64)
    f = h6 - i
    p = np.broadcast_to(v * (1.0 - s), h6.shape)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    v = np.broadcast_to(v, h6.shape)
    k = i % 6
    out = np.stack([np.choose(k, (v, q, p, p, t, v)), np.choose(k, (t, v, v, q, p, p)), np.choose(k, (p, p, t, v, v, q))], axis=1)
    return (out * 255 + 0.5).astype(np.int32)


def _blend2(a: RGB, b: RGB, m: np.ndarray) -> list[RGB]:
    """lerp(a, b, m[i]) for every i, the very same numbers (the steps of lerp in the same order)."""
    a = np.array(a, float)
    return _tuples((a + (np.array(b, float) - a) * _clip(m, 0.0, 1.0)[:, None] + 0.5).astype(np.int64))


def _hsv_np(h: np.ndarray, s: float, v) -> list[RGB]:
    """_hsv_arr as a list of (r, g, b)."""
    return _tuples(_hsv_arr(h, s, v))


class Effect:
    id = ""
    name = ""
    group = "animation"   # "animation" or "music"
    uses: tuple[str, ...] = ("speed",)
    flows = False         # can run from light to light along the stage (_places)

    def render(self, t: float, n: int, st: LightState, mem: dict, ctx: dict) -> list[RGB]:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"id": self.id, "name": self.name, "uses": list(self.uses), "group": self.group, "flows": self.flows}


class Rainbow(Effect):
    """The rainbow, or with your own colors the same flow through them: each color blends into the
    next and the last into the first, so the picture keeps moving without a seam."""
    id, name = "rainbow", "Rainbow wave"
    uses = ("speed", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        own = own_colors(st)
        if own:
            shift = t * _own_pace(rate(st.speed) * 0.5, len(own))
            return _rgb(_through(own, (_places_arr(n, ctx) - shift) % 1.0, True))
        shift = t * rate(st.speed) * 0.5
        if n >= VECTOR_FROM_HSV:
            return _hsv_np(_places_arr(n, ctx) - shift, 1.0, 1.0)
        return [hsv(u - shift) for u in _places(n, ctx)]


class Spectrum(Effect):
    """The whole light changes color, round the wheel; with your own colors, through them one
    after another (the last back to the first)."""
    id, name = "spectrum", "Spectrum cycle"
    uses = ("speed", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        hue = t * rate(st.speed) * 0.25
        own = own_colors(st)
        if own:
            hue = t * _own_pace(rate(st.speed) * 0.25, len(own))
            u = np.array([hue - 0.5 * p for p in _places(n, ctx)] if ctx.get("flow") else [hue] * n, float) % 1.0
            return _rgb(_through(own, u, True))
        if ctx.get("flow"):                 # each light a step behind the one on its left
            if n >= VECTOR_FROM_HSV:
                return _hsv_np(hue - 0.5 * _places_arr(n, ctx), 1.0, 1.0)
            return [hsv(hue - 0.5 * u) for u in _places(n, ctx)]
        return [hsv(hue)] * n


class Breathing(Effect):
    id, name = "breathing", "Breathing"
    uses = ("speed", "color", "color2", "palette")
    flows = True

    def _one(self, phase: float, st, own=None) -> RGB:
        level = ((1 - math.cos(2 * math.pi * phase)) / 2) ** 1.5
        if own:     # each breath its own color, in order (the light is at its darkest when one gives way to the next)
            base = own[math.floor(phase) % len(own)]
        else:
            base = hex_to_rgb(st.color if math.floor(phase) % 2 == 0 else st.color2)
        return scale(base, 0.04 + 0.96 * level)

    def render(self, t, n, st, mem, ctx):
        phase = t * rate(st.speed) * 0.5
        own = own_colors(st)
        if ctx.get("flow"):                 # a breath that rolls across the room
            return [self._one(phase - 0.6 * u, st, own) for u in _places(n, ctx)]
        return [self._one(phase, st, own)] * n


class Breathe(Effect):
    """The breathing exercise (breathe.py): one calm color (the light's own color) that eases up as you
    breathe in, stays while you hold and eases down as you breathe out. The timer says when it began
    and which pattern it is (ctx["breathe"]); the brightness here only ever goes down from the light's
    own, which the engine applies after. Slow lights (Hue and the like) get the same curve, which is
    already slow. Without a timer (picked by hand) it is a steady glow."""
    id, name = breathe.EFFECT, "Breathe"
    group = "timer"                    # not in the picker: it only runs from the exercise
    uses = ()

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("breathe")
        f = breathe.level(g["age"], g["pattern"], g["breaths"]) if g else 1.0
        return [scale(hex_to_rgb(st.color), f)] * n


class Wave(Effect):
    id, name = "wave", "Color wave"
    uses = ("speed", "color", "color2", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        shift = t * rate(st.speed) * 0.5
        own = own_colors(st)
        if own:     # the wave swings from your first color to your last and back, through the ones between
            shift = t * _own_pace(rate(st.speed) * 0.5, 2 * (len(own) - 1))      # (a cycle goes up through the colors and back down)
            swing = np.array([(math.sin(2 * math.pi * (u - shift)) + 1) / 2 for u in _places(n, ctx)])
            return _rgb(_through(own, swing, False))
        a, b = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        if n >= VECTOR_FROM["wave"]:        # (the sines from the C library one by one, as they were: numpy's can differ in the last bit)
            swing = (np.array(list(map(math.sin, (2 * math.pi * (_places_arr(n, ctx) - shift)).tolist()))) + 1) / 2
            return _blend2(a, b, swing)
        return [lerp(a, b, (math.sin(2 * math.pi * (u - shift)) + 1) / 2) for u in _places(n, ctx)]


# OKLab (Björn Ottosson, 2020): a color space where equal steps look equal. A gradient goes
# from one color to the other through the hues between them on the color wheel (the shorter
# way round), with lightness and colorfulness changing evenly: red to blue passes a clear
# magenta, not the dark, muddy purple a blend of the RGB numbers gives, and not the grey that
# a straight line through OKLab gives between colors far apart on the wheel.
_LMS = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                 [0.2119034982, 0.6806995451, 0.1073969566],
                 [0.0883024619, 0.2817188376, 0.6299787005]])
_LAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                 [1.9779984951, -2.4285922050, 0.4505937099],
                 [0.0259040371, 0.7827717662, -0.8086757660]])


def _inverse3(m: np.ndarray) -> np.ndarray:
    """The inverse of a 3x3 matrix, worked out by hand. np.linalg.inv would wake numpy's math library
    (OpenBLAS) at import, which sets aside ~30 MB for good, long before any look needs it."""
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    cofactors = np.array([[e * i - f * h, c * h - b * i, b * f - c * e],
                          [f * g - d * i, a * i - c * g, c * d - a * f],
                          [d * h - e * g, b * g - a * h, a * e - b * d]])
    return cofactors / (a * cofactors[0, 0] + b * cofactors[1, 0] + c * cofactors[2, 0])


_LMS_INV, _LAB_INV = _inverse3(_LMS), _inverse3(_LAB)


def _matmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a @ b for two small matrices. The `@` of two matrices goes through OpenBLAS, which on its first
    use sets aside ~30 MB for good; a few colors a frame don't need it."""
    return np.einsum("ij,jk->ik", a, b)
GREY = 0.02     # colorfulness below which a color (white, grey, black) has no hue of its own


def _oklch(rgb: RGB) -> tuple[float, float, float]:
    return _oklch_of(tuple(rgb))


@functools.lru_cache(maxsize=512)       # (a look blends the same few colors every frame)
def _oklch_of(rgb: tuple) -> tuple[float, float, float]:
    c = np.array(rgb, float) / 255
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    lab = _LAB @ np.cbrt(_LMS @ lin)
    return float(lab[0]), float(np.hypot(lab[1], lab[2])), float(np.arctan2(lab[2], lab[1]))


def blend(a: RGB, b: RGB, u) -> np.ndarray:
    """Colors from a (u = 0) to b (u = 1) as an (n, 3) array of 0..255 (see OKLab above)."""
    u = _clip(np.asarray(u, float), 0.0, 1.0)
    (la, ca, ha), (lb, cb, hb) = _oklch(a), _oklch(b)
    if ca < GREY:           # white to red: only the red has a hue, so the white takes it on
        ha = hb
    if cb < GREY:
        hb = ha
    dh = (hb - ha + math.pi) % (2 * math.pi) - math.pi
    lum, chroma, hue = la + (lb - la) * u, ca + (cb - ca) * u, ha + dh * u
    return _from_lab(np.stack([lum, chroma * np.cos(hue), chroma * np.sin(hue)], axis=1))


def _from_lab(lab: np.ndarray) -> np.ndarray:
    """OKLab (n x 3) to sRGB, 0..255, whole numbers."""
    lin = _clip(_matmul(_matmul(lab, _LAB_INV.T) ** 3, _LMS_INV.T), 0.0, 1.0)
    return np.rint(np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055) * 255)


@functools.lru_cache(maxsize=64)
def _own_colors(hexes: tuple[str, ...]) -> tuple[RGB, ...]:
    out = []
    for h in hexes:
        r, g, b = show.led_color(h)     # (the light show's rule: a dark pick is lifted, a grey becomes a soft white)
        out.append((int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)))
    return tuple(out)


def own_colors(st: LightState) -> tuple[RGB, ...] | None:
    """The person's own colors for a look (2 to 5, made for LEDs), or None for the look's own."""
    hexes = tuple(st.my_colors or ())
    return _own_colors(hexes) if len(hexes) >= 2 else None


def _through(colors, u, cyclic: bool) -> np.ndarray:
    """The colors in order, blended as Gradient does, at places u (0..1) as an (n, 3) array: the
    first color at 0 and the last at 1, or with cyclic the last blending back into the first."""
    u = _clip(np.atleast_1d(np.asarray(u, float)), 0.0, 1.0)
    count = len(colors)
    parts = count if cyclic else count - 1
    pos = u * parts
    at = np.minimum(np.floor(pos).astype(int), parts - 1)
    frac = _clip(pos - at, 0.0, 1.0)
    # Every LED blends between the two colors of its own stretch, the very steps of blend() (a stretch's numbers are taken
    # from a table by the number of the stretch), all in one go instead of a blend for each stretch with LEDs in it.
    la, dl, ca, dc, ha, dh = _stretches(tuple(tuple(c) for c in colors), cyclic)
    return _from_lab(_lab_of(la[at] + dl[at] * frac, ca[at] + dc[at] * frac, ha[at] + dh[at] * frac))


def _lab_of(lum: np.ndarray, chroma: np.ndarray, hue: np.ndarray) -> np.ndarray:
    return np.stack([lum, chroma * np.cos(hue), chroma * np.sin(hue)], axis=1)


@functools.lru_cache(maxsize=64)
def _stretches(colors: tuple, cyclic: bool) -> tuple[np.ndarray, ...]:
    """For each stretch from one color to the next (the last back to the first with cyclic): the lightness, colorfulness
    and hue of its start and how far each changes along it, as blend() works them out (read-only arrays)."""
    count = len(colors)
    rows = []
    for k in range(count if cyclic else count - 1):
        (la, ca, ha), (lb, cb, hb) = _oklch(colors[k]), _oklch(colors[(k + 1) % count])
        if ca < GREY:
            ha = hb
        if cb < GREY:
            hb = ha
        rows.append((la, lb - la, ca, cb - ca, ha, (hb - ha + math.pi) % (2 * math.pi) - math.pi))
    out = tuple(np.array(column) for column in zip(*rows))
    for a in out:
        a.setflags(write=False)
    return out


class Gradient(Effect):
    """A still blend from the first color to the second along each light; with Flow one blend
    across the whole stage, every light taking the part where it stands (a bulb its one color).
    It doesn't move, so a light's colors are worked out once and kept until something changes."""
    id, name = "gradient", "Gradient"
    uses = ("color", "color2", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        own = own_colors(st)
        if ctx.get("flow"):
            places = tuple(_places(n, ctx))
        else:   # end to end: the last LED is the second color (a bulb takes the first)
            places = tuple(i / (n - 1) for i in range(n)) if n > 1 else (0.0,)
        key = (own, places) if own else (st.color, st.color2, places)
        if mem.get("key") != key:
            ramp = _through(own, places, False) if own else blend(hex_to_rgb(st.color), hex_to_rgb(st.color2), places)
            mem["key"], mem["colors"] = key, _rgb(ramp)
        return mem["colors"]


class Comet(Effect):
    id, name = "comet", "Comet"
    uses = ("speed", "color", "color2", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        head = t * rate(st.speed) * 0.5 % 1.0
        tail = 0.3 if ctx.get("flow") else max(2.0, n * 0.3) / n
        own = own_colors(st)
        if own:     # each pass a color of its own, in turn; every LED keeps the color of the head that lit it
            passes = t * rate(st.speed) * 0.5
            out = []
            for u in _places(n, ctx):
                behind = (head - u) % 1.0
                color = own[math.floor(passes - behind) % len(own)]
                out.append(scale(color, 0.06 + 0.94 * max(0.0, 1 - behind / tail) ** 2))
            return out
        color, bg = hex_to_rgb(st.color), scale(hex_to_rgb(st.color2), 0.06)
        if n >= VECTOR_FROM["comet"]:
            lit = np.maximum(0.0, 1 - ((head - _places_arr(n, ctx)) % 1.0) / tail)
            return _blend2(bg, color, np.array([q ** 2 for q in lit.tolist()]))     # (the square of a plain float, as it was)
        return [lerp(bg, color, max(0.0, 1 - ((head - u) % 1.0) / tail) ** 2) for u in _places(n, ctx)]


class Twinkle(Effect):
    id, name = "twinkle", "Starlight"
    uses = ("speed", "color", "color2", "palette")
    MAX_RATE = 2.9      # twinkles a second, for any star (three a second is the limit for people sensitive to flashing light)

    def render(self, t, n, st, mem, ctx):
        stars = mem.get("stars")
        if stars is None or len(stars) != n:
            rnd = random.Random(n)
            stars = mem["stars"] = [(rnd.uniform(0.5, 1.5), rnd.random()) for _ in range(n)]
            mem["star_k"], mem["star_p"] = np.array([k for k, _ in stars]), np.array([p for _, p in stars])
        r = rate(st.speed)
        own = own_colors(st)
        if own:     # every star twinkles in one of your colors, a new pick each time, and glows faintly in it between
            out = []
            for i, (k, p) in enumerate(stars):
                x = t * min(r * k, self.MAX_RATE) + p
                pick = own[int(_hash01(i, math.floor(x + 0.25)) * len(own)) % len(own)]    # (the pick changes in the dark half of the twinkle)
                out.append(scale(pick, 0.1 + 0.9 * max(0.0, math.sin(2 * math.pi * x)) ** 6))
            return out
        color, bg = hex_to_rgb(st.color), scale(hex_to_rgb(st.color2), 0.12)
        if n >= VECTOR_FROM["twinkle"]:
            turn = 2 * math.pi * (t * np.minimum(r * mem["star_k"], self.MAX_RATE) + mem["star_p"])
            lit = np.maximum(0.0, np.array(list(map(math.sin, turn.tolist()))))      # (the sines and the sixth powers of plain floats, as they were)
            return _blend2(bg, color, np.array([q ** 6 for q in lit.tolist()]))
        return [lerp(bg, color, max(0.0, math.sin(2 * math.pi * (t * min(r * k, self.MAX_RATE) + p))) ** 6) for k, p in stars]


FIRE = [(0, 0, 0), (120, 8, 0), (255, 50, 0), (255, 130, 10), (255, 210, 80)]


_FIRE_A = np.array(FIRE[:-1], float)
_FIRE_D = np.array(FIRE[1:], float) - _FIRE_A


class Fire(Effect):
    id, name = "fire", "Fire"

    def render(self, t, n, st, mem, ctx):
        r = rate(st.speed) * 4
        if n < VECTOR_FROM_NOISE:
            out = []
            for i in range(n):
                heat = 0.35 + 0.65 * (0.6 * _noise(t * r + i * 3.7, 1) + 0.4 * _noise(t * r * 2.3 + i * 5.1, 2))
                pos = heat * (len(FIRE) - 1)
                k = min(int(pos), len(FIRE) - 2)
                out.append(lerp(FIRE[k], FIRE[k + 1], pos - k))
            return out
        i = np.arange(n)
        heat = 0.35 + 0.65 * (0.6 * _noise_np(t * r + i * 3.7, 1) + 0.4 * _noise_np(t * r * 2.3 + i * 5.1, 2))
        pos = heat * (len(FIRE) - 1)
        k = np.minimum(pos.astype(np.int64), len(FIRE) - 2)
        f = _clip(pos - k, 0.0, 1.0)[:, None]
        return _tuples((_FIRE_A[k] + _FIRE_D[k] * f + 0.5).astype(np.int32))


class Aurora(Effect):
    id, name = "aurora", "Aurora"
    flows = True

    def render(self, t, n, st, mem, ctx):
        r = rate(st.speed)
        if n < VECTOR_FROM_NOISE:
            out = []
            for u in _places(n, ctx):
                x = u * 3
                hue = 0.33 + 0.42 * _noise(x + t * r, 3)            # green .. violet
                val = 0.25 + 0.75 * _noise(x * 1.7 - t * r * 1.3, 4)
                out.append(hsv(hue, 0.85, val))
            return out
        x = _places_arr(n, ctx) * 3
        hue = 0.33 + 0.42 * _noise_np(x + t * r, 3)            # green .. violet
        val = 0.25 + 0.75 * _noise_np(x * 1.7 - t * r * 1.3, 4)
        return _hsv_np(hue, 0.85, val)


# ---- ambient looks: calm ones for a room in the evening ------------------------------------

_CORNERS = np.array([[0], [1]], dtype=np.int64)       # (the two corners of a cell of the noise, as a column to add to a row of cells)


def _hash_np(i: np.ndarray, seed: int) -> np.ndarray:
    """_hash01 for a whole array of integers at once (same numbers, int64 instead of Python ints)."""
    h = (i * 374761393 + seed * 668265263) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return (h ^ (h >> 16)) / 0xFFFFFFFF


def _noise_np(x: np.ndarray, seed: int) -> np.ndarray:
    """_noise for a whole array: smooth 1-D value noise in 0..1."""
    i = np.floor(x)
    f = x - i
    i = i.astype(np.int64)
    ab = _hash_np(i + _CORNERS, seed)       # (both corners in one go: the same numbers, half the numpy calls)
    a, b = ab[0], ab[1]
    f = f * f * (3 - 2 * f)
    return a + (b - a) * f


def _noise_rows(xs: np.ndarray, seeds: tuple[int, ...]) -> np.ndarray:
    """_noise_np of every row of xs (k x n) with the seed of its row, in one go: the very same numbers."""
    i = np.floor(xs)
    f = xs - i
    i = i.astype(np.int64)
    sd = (np.array(seeds, dtype=np.int64) * 668265263)[:, None]
    ii = i + _CORNERS[:, :, None]
    h = (ii * 374761393 + sd) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    ab = (h ^ (h >> 16)) / 0xFFFFFFFF
    a, b = ab[0], ab[1]
    f = f * f * (3 - 2 * f)
    return a + (b - a) * f


def _by_cell(mem: dict, name: str, cell: np.ndarray, seed: int, offsets: tuple[int, ...]) -> tuple[np.ndarray, ...]:
    """_hash_np(cell, seed + k) for each k of offsets, worked out again only when a cell changes (a star or a firefly
    gets a new cell every few seconds, not every frame). The arrays are shared: a look must not change them."""
    key = cell.tobytes()
    got = mem.get(name)
    if got is None or got[0] != key or got[1] != seed:
        got = mem[name] = (key, seed, tuple(_hash_np(cell, seed + k) for k in offsets))
    return got[2]


_RAMPS: dict = {}       # (the stops of each ramp as arrays, made once: the ramps are fixed lists of this file)


def _ramp(v: np.ndarray, stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    """Colors along a ramp of (position, color) stops, for an array of positions: n x 3."""
    got = _RAMPS.get(id(stops))
    if got is None or got[0] is not stops:
        got = _RAMPS[id(stops)] = (stops, np.array([p for p, _ in stops], float),
                                   [np.array([c[k] for _, c in stops], float) for k in range(3)])
    return np.stack([np.interp(v, got[1], y) for y in got[2]], axis=1)


def _smooth(lo: float, hi: float, x: np.ndarray) -> np.ndarray:
    k = _clip((x - lo) / (hi - lo), 0.0, 1.0)
    return k * k * (3 - 2 * k)


CANDLE = [(0.0, (60, 12, 0)), (0.5, (235, 100, 6)), (1.0, (255, 190, 60))]   # deep amber .. warm yellow


class Candle(Effect):
    """A candle flame on every LED: layered noise for the soft flicker, each LED with its own
    phase so a strip looks like a row of candles, and now and then a gust that makes the flames
    dip and recover (it passes along the light, so the flames don't all dip at the same moment).
    Speed: how lively the flame is. Red >= green >= blue always: never white, never green."""
    id, name = "candle", "Candle"

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        k = st.speed / 100
        off, off13, off07, gap = _candle_row(n)
        x = t * (1.2 + 4.0 * k)
        three = _noise_rows(np.stack((x + off, x * 2.7 + off13, x * 6.1 + off07)), (11, 12, 13))
        flame = 0.5 * three[0] + 0.3 * three[1] + 0.2 * three[2]
        level = _clip(0.68 + (flame - 0.5) * (0.9 + 0.9 * k), 0.0, 1.0)
        period = 7.0 - 4.0 * k
        slot = math.floor(t / period)
        dip = np.zeros(n)
        for s in (slot - 1, slot):          # a gust can still be recovering from the slot before
            at = (s + 0.15 + 0.7 * _hash01(s, 21)) * period + gap
            d = t - at
            shape = np.where(d < 0, 0.0, np.where(d < 0.12, d / 0.12, np.exp(-(d - 0.12) / 0.7)))
            dip = np.maximum(dip, _candle_depth(n, s) * shape)
        return _rgb(_ramp(level * (1 - dip), CANDLE))


@functools.lru_cache(maxsize=64)
def _candle_row(n: int) -> tuple[np.ndarray, ...]:
    """What Candle needs of a light of n that does not change with the time: where each flame sits in the noise
    (three scales) and when the gust reaches it (read-only arrays)."""
    i = np.arange(n)
    off = i * 97.13
    rows = (off, off * 1.3, off * 0.7, i / n * 0.25)
    for a in rows:
        a.setflags(write=False)
    return rows


@functools.lru_cache(maxsize=256)
def _candle_depth(n: int, s: int) -> np.ndarray:
    """How deep the gust of slot s dips each flame of a light of n (0 for the flames it misses)."""
    i = np.arange(n)
    depth = (0.35 + 0.5 * _hash_np(i * 131 + s, 22)) * (_hash_np(i * 131 + s, 23) > 0.2)
    depth.setflags(write=False)
    return depth


OCEAN = [(0.0, (0, 18, 85)), (0.4, (0, 70, 160)), (0.75, (0, 150, 165))]
FOAM = np.array((190.0, 240.0, 250.0))   # pale cyan


class Ocean(Effect):
    """Slow waves of deep blue and teal rolling along the lights, with a little foam on the
    crests. Three waves of different lengths and a slow swell on top of them."""
    id, name = "ocean", "Ocean"
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        u = _places_arr(n, ctx)
        r = rate(st.speed) * 0.6
        tau = 2 * math.pi
        w = 0.5 + 0.5 * (0.55 * np.sin(tau * (u * 1.6 - t * r * 0.5)) + 0.3 * np.sin(tau * (u * 2.9 + t * r * 0.35 + 0.3))
                         + 0.15 * np.sin(tau * (u * 5.3 - t * r * 0.8)))
        v = _clip(w * (0.7 + 0.5 * _noise_np(u * 1.2 - t * r * 0.2, 31)), 0.0, 1.0)
        foam = (_smooth(0.8, 1.0, v) * 0.85)[:, None]
        base = _ramp(v, OCEAN)
        return _rgb(base + (FOAM - base) * foam)


LAVA_BG, LAVA_RED, LAVA_ORANGE, LAVA_MAGENTA = (np.array(c, float) for c in ((58, 8, 8), (170, 8, 24), (255, 105, 8), (225, 20, 120)))


class Lava(Effect):
    """A lava lamp: slow warm blobs that drift, merge and part along each light, on a dark warm
    background. Two noise fields moving in opposite directions make the blobs run into each
    other and pull apart. Own colors (deep red, orange, magenta) and only Speed: the colors are
    what makes it a lava lamp; with the app's usual violet and cyan it would be a different look."""
    id, name = "lava", "Lava lamp"
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        u = _places_arr(n, ctx)
        r = rate(st.speed) * 0.3
        field = 0.55 * _noise_np(u * 2.4 + t * r, 5) + 0.45 * _noise_np(u * 1.5 - t * r * 0.7 + 7, 6)
        blob = _smooth(0.38, 0.6, field)[:, None]     # (this noise sits mostly between 0.25 and 0.7)
        hot = _smooth(0.48, 0.7, field)[:, None]
        tint = _noise_np(u * 0.8 + t * r * 0.3, 8)[:, None]      # which blobs lean orange, which magenta
        core = LAVA_ORANGE + (LAVA_MAGENTA - LAVA_ORANGE) * tint
        out = LAVA_BG + (LAVA_RED - LAVA_BG) * blob
        return _rgb(out + (core - out) * hot)


STORM_SEED = random.getrandbits(24)    # one per run, shared by every light: the whole room hears the same storm
CLOUD = np.array((26.0, 34.0, 54.0))   # dim blue-grey
BOLT = np.array((225.0, 235.0, 255.0))  # cold white


class Storm(Effect):
    """Dim blue-grey clouds drifting, and every 4 to 15 seconds a lightning strike: two or three
    quick flashes within about 0.4 s, now and then a far one that is dimmer. Speed: how often.
    With Flow a strike has a place: it lights up that part of the stage most and the rest a little.
    The strikes are a fixed schedule from the run's seed, so every light sees the same ones, and
    a given time always gives the same colors.

    Safety: a strike is at least 4 s after the one before, and has at most three flashes, 0.13 s or
    more apart, so there are never more than three flashes in any second (the limit for people
    sensitive to flashing light, the same as impacts.py keeps for Screen + sound).
    Slow lights (Hue, Govee: ctx["fps"] <= SLOW_FPS) update every 0.1 s or slower and could miss a
    50 ms flash, so they get one flash held for 0.3 s instead of the flicker."""
    id, name = "storm", "Thunderstorm"
    flows = True
    HOLD = 0.3

    FIRST = 2.0     # the first block starts here
    BLOCK = 6.0     # seconds: time is cut into blocks this long, each holding at most one strike

    @staticmethod
    def _strike(b: int, seed: int) -> dict:
        """The strike of block b (a plain function of b and the seed, so t = 2.6e6 costs what t = 10 does)."""
        at = Storm.FIRST + b * Storm.BLOCK + (Storm.BLOCK - 4.0) * _hash01(b, seed + 1)
        far = _hash01(b, seed + 2) < 0.3
        if far:     # a far strike: two softer, slower flashes
            offs, power, tau = [0.0, 0.16], [0.35, 0.22], 0.14
        else:
            o1 = 0.13 + 0.04 * _hash01(b, seed + 3)
            o2 = o1 + 0.13 + 0.06 * _hash01(b, seed + 4)
            if _hash01(b, seed + 5) < 0.4:
                offs, power = [0.0, o1], [1.0, 0.7]
            else:
                offs, power = [0.0, o1, o2], [1.0, 0.55 + 0.2 * _hash01(b, seed + 6), 0.8]
            tau = 0.07
        return {"at": at, "offs": offs, "power": power, "tau": tau, "place": _hash01(b, seed + 7), "far": far}

    def _strikes(self, mem: dict, t: float, speed: int) -> list[dict]:
        """The strikes that can be going on at t: those of the last two blocks, in order. Time is cut into
        blocks of BLOCK seconds, each with a strike (or none: the slower the storm, the more blocks stay
        quiet) in its first BLOCK - 4 seconds, so two strikes are always 4 s or more apart, whatever the
        speed does. Like Fireworks' volleys, a plain function of the time and the run's seed."""
        seed = mem.setdefault("seed", STORM_SEED)
        b = math.floor((t - self.FIRST) / self.BLOCK)
        key = (b, seed, speed)
        if mem.get("block") != key:
            span = 15.5 - 12.0 * (speed - 1) / 99      # the gap is 4 s plus up to this much, as it was: 4..19 s slowest, 4..7.5 s fastest
            chance = min(1.0, self.BLOCK / (4.0 + span / 2))
            mem["block"], mem["made"] = key, max(0, b + 1)
            mem["strikes"] = [self._strike(k, seed) for k in (b - 1, b) if k >= 0 and _hash01(k, seed + 8) < chance]
        return mem["strikes"]

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        return _rgb(self._array(t, n, st, mem, ctx))

    def _array(self, t, n, st, mem, ctx) -> np.ndarray:
        """The colors as numbers before they are rounded (Weather outside goes on with them)."""
        u = _places_arr(n, ctx)
        clouds = 0.55 * _noise_np(u * 1.8 + t * 0.05, 41) + 0.45 * _noise_np(u * 4.1 - t * 0.08, 42)
        base = CLOUD * (0.3 + 0.7 * clouds)[:, None]
        strikes = self._strikes(mem, t, st.speed)
        if not strikes:
            return base
        starts = [s["at"] for s in strikes]
        s = strikes[max(0, bisect.bisect_right(starts, t) - 1)]
        d = t - s["at"]
        if d < 0 or d > 1.5:
            return base
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        if slow:    # one flash held long enough to be seen by a light that updates slowly
            level = s["power"][0] if d < self.HOLD else s["power"][0] * math.exp(-(d - self.HOLD) / 0.12)
        else:
            level = 0.0
            for off, power in zip(s["offs"], s["power"]):
                if d >= off:
                    level = max(level, power * math.exp(-(d - off) / s["tau"]))
        if level < 0.004:
            return base
        # Where it struck gets all of it, the rest of the stage a little. Without Flow the light is one place.
        w = 0.15 + 0.85 * np.exp(-((u - s["place"]) / 0.22) ** 2) if ctx.get("flow") else np.full(n, 0.8 + 0.2 * (1 - s["place"]))
        k = _clip(level * w, 0.0, 1.0)[:, None]
        return base + (BOLT - base) * k


# ---- looks for the holidays --------------------------------------------------------------------

HOLIDAY_SEED = random.getrandbits(24)   # one per run, shared by every light: the whole room sees the same snow
SNOW_NIGHT = np.array((7.0, 16.0, 52.0))      # deep winter-night blue
SNOW_ICY = np.array((38.0, 78.0, 150.0))      # what a bulb shows between flakes
SNOW_FLAKE = np.array((206.0, 226.0, 255.0))  # a flake: icy white
SNOW_GLINT = np.array((255.0, 255.0, 255.0))  # a flake that catches the light
SNOW_FLAKES = 8


def _mid_key(n: int, ctx: dict) -> tuple:
    """What _places_mid depends on, as something a cache can hold: (n, flow, start, end)."""
    if ctx.get("flow"):
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        return n, True, float(start), float(end)
    return n, False, 0.0, 0.0


@functools.lru_cache(maxsize=256)
def _mid_by(n: int, flow: bool, start: float, end: float) -> np.ndarray:
    """The numbers of _places_mid as a read-only array, worked out once for each light."""
    out = _places_of(n, True, start, end) if flow else (np.arange(n) + 0.5) / n
    if not flow:
        out.setflags(write=False)
    return out


def _places_mid(n: int, ctx: dict) -> np.ndarray:
    """Where each LED sits, 0..1, at the middle of its slot (_places puts a light's first LED at its start).
    A read-only array: the same one every frame."""
    return _mid_by(*_mid_key(n, ctx))


def _spacing(n: int, ctx: dict) -> float:
    """How far apart the LEDs are in those units (a lone bulb: a small share of the light)."""
    if ctx.get("flow"):
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        return max(end - start, 0.01) / n
    return 1.0 / n if n > 1 else 0.1


class Snow(Effect):
    """Snowfall: a deep winter-night blue with soft white flakes drifting down. Each flake is a
    soft spot that moves slowly along the light, towards its start: strips are normally wired
    from the bottom up, so the start is the bottom (a flat strip just sees flakes drift to the
    left). The flakes have a depth: the bigger and brighter ones are nearer and fall a little
    faster. Now and then a flake catches the light and glints, slowly (about a second), never a flash.
    A bulb stays an icy blue and brightens softly as a flake passes.
    Speed: how fast it snows. A flake's place is a plain sum of time and its seed (no state), so
    every light with the seed sees the same snow, and with Flow the flakes cross from light to light."""
    id, name = "snow", "Snowfall"
    flows = True

    def _flakes(self, mem: dict) -> dict:
        seed = mem.setdefault("seed", HOLIDAY_SEED)
        flakes = mem.get("flakes")
        if flakes is None or flakes["seed"] != seed:
            k = np.arange(SNOW_FLAKES)
            depth = _hash_np(k, seed + 2)
            flakes = mem["flakes"] = {
                "seed": seed, "start": _hash_np(k, seed + 1),
                "fall": 0.025 + 0.035 * depth,                  # of the light's length per second at speed 50
                "sigma": 0.008 + 0.014 * depth, "amp": 0.5 + 0.45 * depth,
                "glints": _hash_np(k, seed + 5) < 0.6, "period": 7.0 + 8.0 * _hash_np(k, seed + 6),
                "offset": _hash_np(k, seed + 7)}
        return flakes

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        return _rgb(self._array(t, n, st, mem, ctx))

    def _array(self, t, n, st, mem, ctx) -> np.ndarray:
        """The colors as numbers before they are rounded (Weather outside goes on with them)."""
        f = self._flakes(mem)
        u = _places_mid(n, ctx)
        bulb = n == 1
        few = slice(0, 6) if bulb and not ctx.get("flow") else slice(None)   # (a bulb sees a flake now and then, not a blizzard)
        speed = (rate(st.speed) / 0.3) ** 0.3        # 0.5 .. 2 times: a gentle range, so the fastest snow is still no flicker
        pos = (f["start"][few] - f["fall"][few] * speed * t) % 1.0      # (towards the start; wraps round)
        sigma = np.maximum(f["sigma"][few], 0.8 * _spacing(n, ctx))     # (never thinner than the LEDs: a flake between two would blink)
        d = (u[:, None] - pos[None, :] + 0.5) % 1.0 - 0.5
        spot = np.exp(-0.5 * (d / sigma) ** 2)
        phase = (t / f["period"][few] + f["offset"][few]) % 1.0
        glint = f["glints"][few] * np.sin(np.pi * _clip(phase / 0.07, 0.0, 1.0)) ** 2     # ~0.5 to 1 s up and down
        amp = f["amp"][few] + (1 - f["amp"][few]) * glint
        lit = 1 - np.prod(1 - amp * spot, axis=1)                        # flakes on top of each other don't add past full
        shine = _clip((glint * spot).sum(axis=1), 0.0, 1.0) * 0.55
        sky = (SNOW_ICY if bulb else SNOW_NIGHT) * (0.85 + 0.3 * _noise_np(u * 2.2 + t * 0.03, 51))[:, None]
        out = sky + (SNOW_FLAKE - sky) * lit[:, None]
        return out + (SNOW_GLINT - out) * shine[:, None]


BULBS = np.array(((240.0, 24.0, 16.0), (24.0, 190.0, 52.0), (255.0, 160.0, 24.0), (24.0, 70.0, 255.0)))   # red, green, gold, blue


class StringLights(Effect):
    """A string of colored bulbs: LEDs in groups of two to four lit in turn red, green, gold and
    blue, with a dark gap between the bulbs (on a light of 10 LEDs or more; a short one is a bulb
    per LED). Each bulb dims and brightens on its own, slowly, never off and never a flash.
    With Flow the bulbs are placed along the whole stage, so the string runs on from light to
    light. A bulb light cycles through the four colors, fading from one to the next.
    Speed: how lively the twinkle is (and how fast a bulb light changes color)."""
    id, name = "string_lights", "Holiday lights"
    uses = ("speed", "palette")
    flows = True
    STAGE_PITCH = 0.035         # with Flow: a bulb every 3.5 % of the stage

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        own = own_colors(st)
        bulbs = np.array(own, float) if own else BULBS      # (your colors take the place of red, green, gold and blue)
        seed = mem.setdefault("seed", HOLIDAY_SEED)
        speed = (rate(st.speed) / 0.3) ** 0.5       # 0.3 .. 3.2 times
        depth = 0.15 + 0.35 * st.speed / 100        # how far a bulb dims: a sixth .. half
        if n == 1:      # a bulb: the four colors in turn, a fade after a rest on each
            u = float(_places_mid(1, ctx)[0]) if ctx.get("flow") else 0.0
            pos = t * rate(st.speed) * 0.5 - (len(bulbs) * u if ctx.get("flow") else 0.0)    # (with Flow each bulb of the room a step ahead)
            i = math.floor(pos)
            mix = float(_smooth(0.55, 1.0, np.array([pos - i]))[0])
            color = blend(tuple(bulbs[i % len(bulbs)]), tuple(bulbs[(i + 1) % len(bulbs)]), [mix])[0]
            wave = math.sin(2 * math.pi * (t * (0.08 + 0.2 * _hash01(0, seed + 1)) * speed + _hash01(0, seed + 2)))
            return _rgb((color * (1 - depth * (0.5 + 0.5 * wave) * 0.6))[None, :])
        if ctx.get("flow"):
            x = _places_mid(n, ctx) / self.STAGE_PITCH
            plain = False
        else:
            pitch = 6 if n >= 24 else 3 if n >= 10 else 1      # LEDs per bulb and gap
            x = (np.arange(n) + 0.5) / pitch
            plain = pitch == 1
        bulb = np.floor(x).astype(np.int64)
        frac = x - bulb
        if plain:    # a short light: every LED a bulb, no gaps
            shape = np.ones(n)
        else:           # lit for the first two thirds of the slot, soft at both ends, dark for the rest
            shape = _smooth(0.0, 0.14, frac) * (1 - _smooth(0.54, 0.68, frac))
        freq = (0.08 + 0.2 * _hash_np(bulb, seed + 1)) * speed
        wave = np.sin(2 * math.pi * (t * freq + _hash_np(bulb, seed + 2)))
        return _rgb(bulbs[bulb % len(bulbs)] * (shape * (1 - depth * (0.5 + 0.5 * wave)))[:, None])


# What the candy cane is when the colors are still the app's usual violet and cyan: red and white.
APP_COLORS = (LightState().color.lower(), LightState().color2.lower())
CANE_RED, CANE_WHITE = (222, 18, 36), (255, 246, 238)


class CandyCane(Effect):
    """Stripes of the first color and the second moving slowly along the light, with soft edges,
    like a candy cane or a barber pole. While the colors are still the app's usual violet and
    cyan it is red and white; pick two colors for green and white, or anything else. A bulb fades
    between the two. With Flow the stripes run on across the whole stage. Speed: how fast they move.
    Nothing here is random, so every light shows the same stripes at the same time."""
    id, name = "candy_cane", "Candy cane"
    uses = ("speed", "color", "color2", "palette")
    flows = True
    STAGE_PAIRS = 8         # with Flow: a pair of stripes is an eighth of the stage

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        own = own_colors(st)
        if own:     # one stripe per color of yours (a pair of stripes is two, so the stripes keep their width)
            return self._own_stripes(t, n, st, ctx, np.array(own, float))
        if (st.color.lower(), st.color2.lower()) == APP_COLORS:
            a, b = np.array(CANE_RED, float), np.array(CANE_WHITE, float)
        else:
            a, b = np.array(hex_to_rgb(st.color), float), np.array(hex_to_rgb(st.color2), float)
        pairs = self.STAGE_PAIRS if ctx.get("flow") else min(max(n / 16, 1.0), 24.0)    # about 8 LEDs a stripe
        x = _places_mid(n, ctx) * pairs - t * rate(st.speed) * 0.35
        wave = np.cos(2 * math.pi * x)
        if n == 1:      # a bulb: a plain fade
            m = 0.5 + 0.5 * wave
        else:           # stripes: a flattened wave, so the colors hold and the edges are soft
            m = _smooth(0.0, 1.0, 0.5 + 0.5 * _clip(1.8 * wave, -1.0, 1.0))
        return _rgb(a + (b - a) * m[:, None])

    def _own_stripes(self, t, n, st, ctx, colors: np.ndarray) -> list[RGB]:
        count = len(colors)
        pairs = self.STAGE_PAIRS if ctx.get("flow") else min(max(n / 16, 1.0), 24.0)
        x = (_places_mid(n, ctx) * pairs - t * rate(st.speed) * 0.35) * 2 / count % 1.0
        if n == 1:      # a bulb: a fade through the colors
            return _rgb(_through(tuple(map(tuple, colors)), x, True))
        pos = x * count
        at = np.minimum(np.floor(pos).astype(int), count - 1)
        edge = _smooth(0.65, 1.0, pos - at)         # each stripe holds its color, then gives way softly to the next
        a, b = colors[at], colors[(at + 1) % count]
        return _rgb(a + (b - a) * edge[:, None])


# ---- Fireworks, and the countdown that leads up to them (newyear.py) ------------------------------

FW_NIGHT = np.array((3.0, 5.0, 16.0))          # the sky between the rockets: a deep night blue
FW_ROCKET = np.array((255.0, 190.0, 100.0))    # a rising rocket: a warm spark
FW_HOT = np.array((255.0, 244.0, 226.0))       # the heart of a burst
FW_EMBER = np.array((255.0, 168.0, 58.0))      # an ember is warm gold, mixed with the burst's own color
FW_COLORS = (np.array((255.0, 48.0, 40.0)), np.array((255.0, 188.0, 40.0)), np.array((48.0, 230.0, 96.0)),
             np.array((56.0, 116.0, 255.0)), np.array((255.0, 52.0, 200.0)), np.array((60.0, 220.0, 255.0)))   # red, gold, green, blue, pink, cyan
FW_RISE = 0.9           # seconds a rocket takes to rise
FW_LIFE = 3.4           # seconds a burst lasts: its bloom fades and its last embers go out
FW_REACH = 0.35         # how far along the light (or the stage) a rocket rises
FW_OFFSETS = (0.0, 0.65, 1.3)   # seconds between the bursts of one volley (two or three together)
FW_GAP = 0.6            # the least time between two bursts; the schedule below keeps to it
FW_EMBERS = 7           # embers in one burst
FW_MIN_PERIOD = 2.0     # the quickest a volley follows the one before
FW_SLOW_PERIOD = 3.6    # ... and on slow lights


def _fw_period(speed: int, slow: bool) -> float:
    """Seconds from one volley to the next: about 5.6 at speed 1, 3.2 at 50, 2 at 100 (slow lights: never under 3.6)."""
    period = max(FW_MIN_PERIOD, 3.2 / (rate(speed) / 0.3) ** 0.25)
    return max(period, FW_SLOW_PERIOD) if slow else period


def _s1(lo: float, hi: float, x: float) -> float:
    """A smoothstep of one number."""
    k = min(max((x - lo) / (hi - lo), 0.0), 1.0)
    return k * k * (3 - 2 * k)


def _fw_volley(s: int, speed: int, seed: int, slow: bool) -> list[dict]:
    """The bursts of volley number s: one, or two or three FW_OFFSETS apart."""
    period = _fw_period(speed, slow)
    start = s * period + FW_RISE + (period - 1.95) * _hash01(s, seed + 11)
    pick = _hash01(s, seed + 12)
    size = 1 if slow or pick < 0.55 else 2 if (pick < 0.88 or period < 3.0) else 3
    return [{"at": start + FW_OFFSETS[j], "k": s * 3 + j, "place": 0.3 + 0.6 * _hash01(s * 3 + j, seed + 13),
             "pick": _hash01(s * 3 + j, seed + 14)} for j in range(size)]


def fireworks_bursts(t: float, speed: int, seed: int, slow: bool = False) -> list[dict]:
    """The bursts a light may be showing at time t (a rocket on its way, a bloom, embers), from a fixed
    schedule that is a plain function of t and the seed (no state), so every light sees the same ones.

    The flash rule (the same limit as Thunderstorm keeps): a volley is one burst, or two or three
    FW_OFFSETS apart, and a volley sits in a slot of its own of `period` seconds, shifted inside it by
    at most period - 1.95 s. So between the last burst of one volley and the first of the next there
    are always at least FW_GAP (0.6) s, and two bursts are never closer than that: never more than two
    bursts begin in any second, never mind three. A slow light shows only the first burst of a volley,
    at least 1.9 s after the one before, as a soft swell."""
    period = _fw_period(speed, slow)
    first = max(0, math.floor((t - FW_RISE - (period - 1.95) - FW_OFFSETS[-1] - FW_LIFE) / period))
    return [b for s in range(first, math.floor(t / period) + 1) for b in _fw_volley(s, speed, seed, slow)
            if b["at"] - FW_RISE <= t <= b["at"] + FW_LIFE]


def fireworks_schedule(seconds: float, speed: int = 50, seed: int = HOLIDAY_SEED, slow: bool = False) -> list[float]:
    """When every burst begins in the first `seconds` seconds (the tests count them)."""
    period = _fw_period(speed, slow)
    return sorted(b["at"] for s in range(math.ceil(seconds / period) + 1)
                  for b in _fw_volley(s, speed, seed, slow) if b["at"] <= seconds)


@functools.lru_cache(maxsize=64)
def _embers(burst: int, seed: int) -> tuple[np.ndarray, ...]:
    """What a burst's embers are made of, from the burst's number and the seed alone: when each starts, how long it
    lives, where in its flicker it begins, how far it drifts from the burst's place and how wide it is. Worked out
    once for each burst (read-only arrays); the bursts of a light are the same for every frame of their life."""
    k = burst * 31 + np.arange(FW_EMBERS)
    out = (0.15 + 0.7 * _hash_np(k, seed + 21), 0.9 + 1.4 * _hash_np(k, seed + 22), _hash_np(k, seed + 23),
           (_hash_np(k, seed + 24) - 0.5) * 0.5, 0.006 + 0.006 * _hash_np(k, seed + 25))
    for a in out:
        a.setflags(write=False)
    return out


class Fireworks(Effect):
    """Fireworks: a dark night-blue room where rockets rise along the light (or the whole stage) as a
    warm spark with a short tail, then burst: a soft bloom of color grows from where they stopped,
    spreads to the lights around it and fades over a few seconds, with a handful of embers that
    glow and go out slowly. The colors are festive (red, gold, green, blue, pink, cyan), or your own
    colors one burst after the other with "My colors". A light on its own (a bulb, or one of under ten
    LEDs without Flow) swells softly as the rocket rises, glows in the burst's color and fades. Speed: how often rockets go up.

    Safety: never more than three flashes a second, in fact never more than two bursts begin in any
    second (fireworks_bursts keeps 0.6 s between any two), and a burst grows over 0.14 s and an ember
    over at least 0.45 s, so nothing strobes. "Soften flashes" (soft.py) turns every burst into a
    swell of 0.3 s on top of that. Slow lights (ctx["fps"] <= SLOW_FPS) get no rockets and a single burst
    at a time that swells over half a second, holds a moment and fades slowly. Nothing is random per
    run except the seed shared by every light, so with Flow the rockets cross from light to light."""
    id, name = "fireworks", "Fireworks"
    uses = ("speed", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        seed = mem.setdefault("seed", HOLIDAY_SEED)
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        own = own_colors(st)
        colors = [np.array(c, float) for c in own] if own else list(FW_COLORS)
        u = _places_mid(n, ctx)
        bulb = n == 1 and not ctx.get("flow")
        few = n < 10 and not ctx.get("flow")        # (a short light: no rocket to follow, it swells as one climbs)
        space = _spacing(n, ctx)
        out = FW_NIGHT * (0.8 + 0.4 * _noise_np(u * 2.4 + t * 0.02, 71))[:, None]
        for b in fireworks_bursts(t, st.speed, seed, slow):
            age = t - b["at"]
            color = colors[(b["k"] + seed) % len(colors)] if own else colors[int(b["pick"] * len(colors)) % len(colors)]
            out = out + (self._swell if slow else self._burst)(age, b, color, u, space, bulb, few, seed)
        return _rgb(out)

    @staticmethod
    def _burst(age, b, color, u, space, bulb, few, seed) -> np.ndarray:
        """What one burst adds to the light at `age` seconds from its bang (negative: the rocket on its way)."""
        n = len(u)
        add = np.zeros((n, 3))
        if age < 0:
            p = (age + FW_RISE) / FW_RISE
            fade = (1.0 - _s1(0.9, 1.0, p)) * _s1(0.0, 0.15, p)    # (a soft launch, gone as it bursts)
            if few:     # a bulb or a short light brightens softly as the rocket climbs
                return add + FW_ROCKET * (0.35 * p * p * fade)
            head = b["place"] - FW_REACH * (1.0 - p) ** 2        # (it slows as it climbs)
            d = u - head
            tail = max(0.06, 3 * space)
            spot = np.where(d <= 0, np.exp(d / tail), np.exp(-0.5 * (d / max(0.015, 1.2 * space)) ** 2))
            return add + FW_ROCKET * (0.85 * fade * spot)[:, None]
        env = _s1(0.0, 0.14, age) * math.exp(-age / 0.9)     # (it grows in 0.14 s, then fades)
        shade = FW_HOT + (color - FW_HOT) * _s1(0.0, 0.5, age)     # white-hot, then its own color
        shade = shade * (1.0 - 0.3 * _s1(0.6, 3.0, age))
        if bulb:
            core = np.ones(n)
        else:
            reach = 0.035 + 0.24 * (1.0 - math.exp(-age / 0.45))        # it spreads to the lights around it
            core = np.exp(-0.5 * ((u - b["place"]) / max(reach, 0.8 * space)) ** 2)
        add = add + shade * (env * core)[:, None]
        if not few and age < 0.12:     # (the spark stays a moment into the bloom, so there is no dark beat at the bang)
            d = u - b["place"]
            add = add + FW_ROCKET * (0.85 * (1.0 - _s1(0.0, 0.12, age)) * np.exp(-0.5 * (d / max(0.015, 1.2 * space)) ** 2))[:, None]
        ember = FW_EMBER * 0.55 + color * 0.45
        delay, life, turn, drift, width = _embers(b["k"], seed)
        q = _clip((age - delay) / life, 0.0, 1.0)
        glow = np.sin(np.pi * q) ** 2 * (0.65 + 0.35 * np.sin(2 * math.pi * (age * 2.0 + turn)))
        if bulb:
            return add + ember * min(0.3, 0.06 * float(glow.sum()))
        pos = b["place"] + drift - 0.04 * (age - delay)
        sigma = np.maximum(width, 0.7 * space)
        spot = np.exp(-0.5 * ((u[:, None] - pos[None, :]) / sigma[None, :]) ** 2) * glow[None, :]
        gentle = 0.8 - 0.45 * min(max((space - 0.02) / 0.08, 0.0), 1.0)      # (an ember on a short light is a big share of it: softer)
        return add + ember * (gentle * np.minimum(spot.sum(axis=1), 1.0))[:, None]

    @staticmethod
    def _swell(age, b, color, u, space, bulb, few, seed) -> np.ndarray:
        """The calm version for slow lights: no rocket, a bloom that swells over 0.5 s, holds and fades slowly."""
        n = len(u)
        if age < 0:
            return np.zeros((n, 3))
        env = _s1(0.0, 0.5, age) * (1.0 if age < 0.6 else math.exp(-(age - 0.6) / 1.2))
        core = np.ones(n) if bulb else np.exp(-0.5 * ((u - b["place"]) / max(0.25, 0.8 * space)) ** 2)
        return color * (0.9 * env * core)[:, None]


class Countdown(Effect):
    """The last ten seconds before the new year (newyear.py draws it with ctx["newyear"]["left"], the
    seconds to midnight): a sweep of warm light that shrinks along every light, a tenth every second (the
    whole light at ten, a tenth of it at one), from cool white to amber. It glides from one step to the
    next in 0.3 s and never flashes. A bulb dims in the same ten steps. Not in the picker: it only runs from the countdown."""
    id, name = "countdown", "New year countdown"
    group = "timer"
    uses = ()
    STEPS = 10
    COOL, WARM = np.array((200.0, 224.0, 255.0)), np.array((255.0, 150.0, 40.0))

    @classmethod
    def lit(cls, left: float) -> float:
        """The share of the light that is lit (0..1) with `left` seconds to go: whole tenths, gliding down."""
        left = min(max(left, 0.0), float(cls.STEPS))
        k = math.ceil(left)
        if k == 0:
            return 0.0
        return min(1.0, k / cls.STEPS + (1.0 / cls.STEPS) * (1.0 - _s1(0.0, 0.3, k - left)))

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        left = float((ctx.get("newyear") or {}).get("left", self.STEPS))
        share = self.lit(left)
        color = self.COOL + (self.WARM - self.COOL) * (1.0 - min(max(math.ceil(left), 1), self.STEPS) / self.STEPS)
        if n == 1:      # a bulb: ten steps of brightness
            return _rgb((FW_NIGHT + (color - FW_NIGHT) * (0.12 + 0.88 * share if left > 0 else 0.0))[None, :])
        u = (np.arange(n) + 0.5) / n
        edge = max(0.02, 1.5 / n)
        lit = _clip((share - u) / edge + 0.5, 0.0, 1.0) * min(1.0, share / edge)     # (nothing left lit at zero)
        return _rgb(FW_NIGHT + (color - FW_NIGHT) * lit[:, None])


# ---- more everyday looks: a summer night, rain, plasma and a sunset -----------------------------

NIGHT_SEED = random.getrandbits(24)    # one per run, shared by every light: the whole room sees the same fireflies and rain
DUSK = np.array((3.0, 20.0, 27.0))            # a summer night, green-blue and dark
DUSK_BULB = np.array((5.0, 28.0, 36.0))
FIREFLY = np.array((176.0, 220.0, 52.0))      # a soft yellow-green
FIREFLIES = 7


def _seed_of(mem: dict) -> int:
    return mem.setdefault("seed", NIGHT_SEED)


def _pace(speed: int, power: float) -> float:
    """1 at speed 50; a gentle range either side (a low power keeps the fastest setting calm)."""
    return (rate(speed) / 0.3) ** power


class Fireflies(Effect):
    """A summer night: a deep green-blue dusk with a handful of soft yellow-green glows. Each one
    slowly lights up, drifts a little along the light and fades, on its own rhythm, then rests and
    lights up again somewhere else. A bulb glows softly now and then. Speed: how quick the rhythms are.
    A firefly's place and brightness are a plain function of time and the run's seed (no state), so
    every light with the seed sees the same fireflies, and with Flow they live on the whole stage.
    Each cycle starts and ends dark, so a firefly never pops in or out."""
    id, name = "fireflies", "Fireflies"
    flows = True

    def _table(self, mem: dict) -> dict:
        seed = _seed_of(mem)
        table = mem.get("fireflies")
        if table is None or table["seed"] != seed:
            k = np.arange(FIREFLIES)
            table = mem["fireflies"] = {
                "seed": seed, "k": k, "period": 9.0 + 8.0 * _hash_np(k, seed + 1), "offset": _hash_np(k, seed + 2),
                "duty": 0.5 + 0.15 * _hash_np(k, seed + 3),         # the lit share of a cycle; the rest is rest
                "sigma": 0.02 + 0.015 * _hash_np(k, seed + 4), "drift": (_hash_np(k, seed + 5) - 0.5) * 0.12}
        return table

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        f = self._table(mem)
        seed = f["seed"]
        bulb = n == 1 and not ctx.get("flow")
        few = slice(0, 2) if bulb else slice(None)      # (a bulb glows now and then, not all the time)
        k, duty = f["k"][few], f["duty"][few]
        phase = t * _pace(st.speed, 0.35) / f["period"][few] + f["offset"][few]
        cycle = np.floor(phase)
        x = (phase - cycle) / duty                      # 0..1 while it is lit, past 1 while it rests
        env = np.sin(np.pi * _clip(x, 0.0, 1.0)) ** 2
        cell = k * 7919 + cycle.astype(np.int64)        # (a new place and strength every cycle)
        h7, h9, h6 = _by_cell(mem, "hashes", cell, seed, (7, 9, 6))
        amp = 0.6 + 0.4 * h7
        if bulb:    # it lights up in only about every other cycle of either of two fireflies
            amp = amp * (h9 < 0.55)
            lit = 1 - np.prod(1 - 0.8 * amp * env)
            return _rgb((DUSK_BULB + (FIREFLY - DUSK_BULB) * lit)[None, :])
        u = _places_mid(n, ctx)
        pos = 0.05 + 0.9 * h6 + f["drift"][few] * (x - 0.5)
        sigma = np.maximum(f["sigma"][few], 0.8 * _spacing(n, ctx))     # (never thinner than the LEDs)
        spot = np.exp(-0.5 * ((u[:, None] - pos[None, :]) / sigma) ** 2)
        lit = 1 - np.prod(1 - amp * env * spot, axis=1)
        sky = DUSK * (0.8 + 0.4 * _noise_np(u * 2.0 + t * 0.02, 61))[:, None]
        return _rgb(sky + (FIREFLY - sky) * lit[:, None])


RAIN_SKY = np.array((13.0, 21.0, 38.0))      # dark slate-blue
RAIN_DROP = np.array((150.0, 190.0, 250.0))
RAIN_SPLASH = np.array((190.0, 222.0, 255.0))
RAIN_LOW, RAIN_HIGH = np.array((22.0, 38.0, 70.0)), np.array((110.0, 158.0, 235.0))     # what a bulb shows, at its dimmest and brightest
RAIN_DROPS = 9


class Rain(Effect):
    """Rain: a dark slate-blue with thin drops running down the light, each a short bright head with
    a tail that fades behind it. They run towards the start of a light, the same way as Snowfall's
    flakes (strips are normally wired from the bottom up), but quicker and thinner, and the nearer
    ones are brighter. Some drops end in a splash: a soft glow at the start that spreads and fades.
    A bulb stays a cool blue and brightens softly now and then as a drop passes. Speed: how hard it
    rains. A drop's place is a plain function of time and the run's seed, so every light with the seed
    sees the same rain, and with Flow the drops run on from light to light."""
    id, name = "rain", "Rain"
    flows = True

    def _drops(self, mem: dict) -> dict:
        seed = _seed_of(mem)
        drops = mem.get("drops")
        if drops is None or drops["seed"] != seed:
            k = np.arange(RAIN_DROPS)
            depth = _hash_np(k, seed + 2)
            drops = mem["drops"] = {
                "seed": seed, "start": _hash_np(k, seed + 1), "fall": 0.07 + 0.07 * depth,   # of the length per second at speed 50
                "sigma": 0.013 + 0.006 * depth, "tail": 0.025 + 0.03 * depth, "amp": 0.45 + 0.35 * depth,
                "splash": (_hash_np(k, seed + 5) < 0.3) * (0.5 + 0.4 * _hash_np(k, seed + 6)),
                "period": 6.0 + 5.0 * _hash_np(k, seed + 7), "offset": _hash_np(k, seed + 8)}
        return drops

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        return _rgb(self._array(t, n, st, mem, ctx))

    def _array(self, t, n, st, mem, ctx) -> np.ndarray:
        """The colors as numbers before they are rounded (Weather outside goes on with them)."""
        f = self._drops(mem)
        seed = f["seed"]
        speed = _pace(st.speed, 0.25)
        if n == 1 and not ctx.get("flow"):     # a bulb: a cool blue that drifts, and brightens softly as a drop passes
            phase = (t * speed / f["period"][:4] + f["offset"][:4]) % 1.0
            pulse = f["amp"][:4] * 0.55 * np.sin(np.pi * _clip(phase / 0.3, 0.0, 1.0)) ** 2
            level = _clip(0.3 * float(_noise_np(np.array([t * 0.08]), seed + 3)[0]) + pulse.sum(), 0.0, 1.0)
            return (RAIN_LOW + (RAIN_HIGH - RAIN_LOW) * level)[None, :]
        u = _places_mid(n, ctx)
        space = _spacing(n, ctx)
        # On a short light a drop is a few whole LEDs wide, so fewer of them run at once (the count follows
        # the LED spacing, not the LED count, so with Flow two halves of a stage still show one rain).
        count = int(min(max(0.28 / (4.5 * space), 2), RAIN_DROPS))
        pace = f["fall"][:count] * speed
        pos = (f["start"][:count] - pace * t) % 1.0                      # (towards the start; wraps round)
        sigma = np.maximum(f["sigma"][:count], 2 * space)                 # (thin, but never thinner than the LEDs)
        tail = np.maximum(f["tail"][:count], 3 * space)
        d = u[:, None] - pos[None, :]
        head = np.exp(-0.5 * (d / sigma) ** 2)
        behind = np.exp(-np.maximum(d, 0.0) / tail) * (0.3 + 0.7 * head)     # (d > 0: behind the head, further from the start)
        shape = np.where(d < 0, head, behind)
        gate = _smooth(0.0, 0.05, pos) * (1 - _smooth(0.95, 1.0, pos))      # a drop fades out as it lands and in as it starts
        lit = 1 - np.prod(1 - f["amp"][:count] * gate * shape, axis=1)
        # A splash starts when a drop has just run off the start (it comes in again at the far end).
        age = (1.0 - pos) / np.maximum(pace, 1e-6)
        spread = 0.015 + 0.03 * np.minimum(age, 1.5)
        glow = f["splash"][:count] * _smooth(0.0, 0.15, age) * np.exp(-age / 0.45) * (age < 2.5)
        splash = 1 - np.prod(1 - glow * np.exp(-0.5 * (np.maximum(u[:, None] - 0.01, 0.0) / np.maximum(spread, space)) ** 2), axis=1)
        sky = RAIN_SKY * (0.8 + 0.4 * _noise_np(u * 2.0 + t * 0.04, 71))[:, None]
        out = sky + (RAIN_DROP - sky) * lit[:, None]
        return out + (RAIN_SPLASH - out) * (splash * 0.6)[:, None]


PLASMA_MAGENTA, PLASMA_CYAN = (255, 30, 170), (0, 215, 255)     # the plasma of the app's usual violet and cyan: these, with violet between


class Plasma(Effect):
    """Smooth flowing fields of color, like an old plasma screensaver: three slow sine fields of
    different lengths and speeds are mixed, and the mix picks a color between the first color and the
    second (through the hues between them, as Gradient does), while another slow wave dims and
    brightens it a little. While the colors are still the app's usual violet and cyan it is magenta,
    violet and cyan; pick two colors for anything else. With Flow one plasma covers the whole stage.
    Speed: how fast the fields move. Only the fields' starting points are random: they come from the
    run's seed, so every light shows the same plasma at the same time."""
    id, name = "plasma", "Plasma"
    uses = ("speed", "color", "color2", "palette")
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        seed = _seed_of(mem)
        own = own_colors(st)
        if own:
            a = b = None
        elif (st.color.lower(), st.color2.lower()) == APP_COLORS:
            a, b = PLASMA_MAGENTA, PLASMA_CYAN
        else:
            a, b = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        u = _places_mid(n, ctx)
        r, tau = rate(st.speed) * 0.35, 2 * math.pi
        if own:     # (five colors light and dark by turns, at the top speed, could flash four times a second)
            r = _own_pace(r, len(own) - 1)
        p = [_hash01(i, seed + 8) for i in range(6)]
        f1 = np.sin(tau * (u * 1.3 + t * r * 0.6 + p[0]))
        f2 = np.sin(tau * (u * 2.1 - t * r * 0.45 + p[1]))
        f3 = np.sin(tau * (u * 0.7 + 0.35 * math.sin(tau * (t * r * 0.3 + p[2])) + t * r * 0.2 + p[3]))
        mix = _smooth(0.1, 0.9, 0.5 + 0.5 * _clip(1.35 * (0.4 * f1 + 0.35 * f2 + 0.25 * f3), -1.0, 1.0))
        glow = 0.78 + 0.22 * (0.5 + 0.5 * np.sin(tau * (u * 1.7 - t * r * 0.35 + p[4])))
        shade = _through(own, mix, False) if own else blend(a, b, mix)     # (all your colors, first to last, where the fields go)
        return _rgb(shade * glow[:, None])


SUN_ORANGE, SUN_PINK, SUN_VIOLET = (232, 70, 4), (238, 56, 138), (62, 46, 208)
SUN_GLOW = np.array((255, 150, 30), float)
SUNSET = [(0.0, SUN_ORANGE), (0.5, SUN_PINK), (1.0, SUN_VIOLET)]


class Sunset(Effect):
    """A sunset: a slow gradient from deep orange at the start of a light, through pink, to a
    violet-blue at the end, sliding very slowly to and fro, with a soft golden glow where the sun sits
    low, near the orange end. A bulb slowly breathes through the same colors. With Flow one sunset
    spans the whole stage. Speed: how slowly it drifts. Only where the drift starts is random, and
    that comes from the run's seed, so every light shows the same sky at the same time."""
    id, name = "sunset", "Sunset"
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        seed = _seed_of(mem)
        p, tau = rate(st.speed) * 0.25, 2 * math.pi
        ph = [_hash01(i, seed + 9) for i in range(3)]
        if n == 1 and not ctx.get("flow"):      # a bulb: out through the whole sky and back
            x = np.array([0.5 - 0.5 * math.cos(tau * (t * p * 0.5 + ph[0]))])
            sun = (0.35 * (1 - x) ** 2)[:, None]
            base = _ramp(x, SUNSET)
            return _rgb(base + (SUN_GLOW - base) * sun)
        u = _places_mid(n, ctx)
        x = _clip(0.07 + 0.86 * u + 0.06 * math.sin(tau * (t * p * 0.5 + ph[0]))
                    + 0.05 * (_noise_np(u * 1.5 + t * p * 0.3, seed + 4) - 0.5), 0.0, 1.0)
        base = _ramp(x, SUNSET) * (0.85 + 0.15 * _noise_np(u * 2.5 - t * p * 0.2, seed + 5))[:, None]
        at = 0.16 + 0.06 * math.sin(tau * (t * p * 0.35 + ph[1]))       # where the sun sits, low at the orange end
        glow = (0.55 * np.exp(-0.5 * ((u - at) / 0.14) ** 2))[:, None]
        return _rgb(base + (SUN_GLOW - base) * glow)


class Typing(Effect):
    """Every key you press lights up and sends a ripple across the keyboard (where its LEDs are
    known: fixture "geometry"); every other light glows where the key sits on the board, left to
    right, with a ripple running both ways. Speed: how quickly it fades. Keys from keys.py."""
    id, name = "typing", "Typing ripples"
    uses = ("speed", "color", "color2")
    SPAN = 10.0     # a strip, a fan chain: as long as ten keys

    @staticmethod
    def _presses(t: float, n: int, mem: dict, presses) -> list:
        """The presses to show. A bulb (two LEDs or fewer) gets the whole ring from every press, so a press
        less than FLASH_GAP after the last one that counted is left out: never four flashes a second."""
        if n > 2:
            return presses
        seen, last = mem.setdefault("seen", []), mem.setdefault("last", -1e9)     # [(when, counted)], when the last one that counted was
        out = []
        for age, x, y in sorted(presses, reverse=True):         # (oldest first)
            at = t - age
            known = next((c for w, c in seen if abs(w - at) < 0.003), None)
            if known is None:
                known = at - last >= FLASH_GAP - 1e-6
                seen.append((at, known))
                if known:
                    last = mem["last"] = at
            if known:
                out.append((age, x, y))
        seen[:] = [(w, c) for w, c in seen if t - w < 10.0]     # (the presses are kept a second or two)
        return out

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        color, bg = np.array(hex_to_rgb(st.color), float), np.array(scale(hex_to_rgb(st.color2), 0.08), float)
        tau = 1.6 * 0.12 ** (st.speed / 100)      # how long a key glows: 1.6 s (slow) .. 0.2 s (fast)
        geo = (ctx.get("fixture") or {}).get("geometry")
        if mem.get("n") != n or mem.get("geo") is not geo:
            if geo and len(geo) == n:            # LED positions in key widths
                mem["pts"] = np.array(geo, float) * (keys.WIDTH, keys.HEIGHT)
            else:                                 # along the light
                mem["pts"] = np.stack([(np.arange(n) + 0.5) / n * self.SPAN, np.zeros(n)], axis=1)
            mem["n"], mem["geo"], mem["board"] = n, geo, bool(geo and len(geo) == n)
        pts = mem["pts"]
        presses = self._presses(t, n, mem, ctx.get("keys") or ())
        if not presses:     # (nothing pressed: every LED the background)
            return [tuple(int(v) for v in bg)] * n
        ages = np.array([p[0] for p in presses])
        xs, ys = np.array([p[1] for p in presses]), np.array([p[2] for p in presses])
        # Every press at once, one row each: the numbers of one press after the other (each row is what a press did),
        # added up in the same order, the first press first.
        if mem["board"]:
            d = np.hypot(pts[:, 0] - (xs * keys.WIDTH)[:, None], pts[:, 1] - (ys * keys.HEIGHT)[:, None])
        else:
            d = np.abs(pts[:, 0] - (xs * self.SPAN)[:, None])
        fade = np.array([math.exp(-age / tau) for age in ages.tolist()])
        fade_ring = np.array([math.exp(-age / (1.2 * tau)) for age in ages.tolist()])      # (the exponential of a plain float, as it was)
        rows = np.exp(-(d / 0.6) ** 2) * fade[:, None] + 0.6 * np.exp(-(d - (6.0 * ages / tau)[:, None]) ** 2) * fade_ring[:, None]
        level = rows[0].copy()
        for row in rows[1:]:
            level += row
        level = _clip(level, 0.0, 1.0)[:, None]
        return _tuples((bg + (color - bg) * level).astype(np.int64))


HEAT_SCALE = [(0.0, (6, 12, 58)), (0.35, (0, 130, 150)), (0.68, (255, 205, 40)), (1.0, (255, 62, 10))]   # (deep blue, teal, yellow, orange-red)


@functools.lru_cache(maxsize=64)
def _cold_keys(own, n: int) -> tuple[RGB, ...]:
    """What Key heat shows on a light of n LEDs when no key is warm: the first color of the ramp (or of the person's
    own colors, dimmed), the very numbers the general path gives for a level of nothing."""
    level = np.zeros(n)
    if own:
        return tuple(_rgb(_through(own, level, False) * (0.2 + 0.8 * level)[:, None]))
    return tuple(_rgb(_ramp(level, HEAT_SCALE)))


class KeyHeat(Effect):
    """Your keyboard as a heat map of your typing: every key you press warms its spot a little, the keys
    you use most glow warm, and the heat cools slowly (about a minute; Speed: slow about 3 minutes, fast
    about 15 seconds). From a dim deep blue through teal and yellow to orange-red, or through your own
    colors. Where the LEDs are known (fixture "geometry") each LED takes the heat of the keys around it;
    a strip shows the board left to right; a bulb shows how warm the whole keyboard is. Nothing flashes:
    one press adds only a part of the heat and the heat rises over a few frames. Only where the keys sit
    is kept, in memory, for this look (keys from keys.py)."""
    id, name = "key_heat", "Key heat"
    uses = ("speed", "palette")
    SPAN = 10.0         # a strip: as long as ten keys
    GAIN = 0.1          # one press adds this part of what is left up to full heat
    RISE = 0.4          # seconds the shown heat takes to follow a press (never a jump)
    REACH = 0.75        # how far a key's glow reaches, in key widths (a strip is wider)

    @staticmethod
    def cooling(speed: int) -> float:
        """Seconds for the heat to fall to a third: 3 minutes (slow) .. 15 seconds (fast), a minute by default."""
        return 180.0 * (15.0 / 180.0) ** ((max(1, min(100, int(speed))) - 1) / 99)

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        dt = min(max(0.0, t - mem.get("t", t)), 5.0)
        mem["t"] = t
        goal, shown = mem.setdefault("goal", {}), mem.setdefault("shown", {})       # {(x, y) of a key: heat}
        seen = mem.setdefault("seen", [])
        for age, x, y in ctx.get("keys") or ():
            at = t - age
            if any(abs(w - at) < 0.003 for w in seen):      # (recent() hands back the same press every frame)
                continue
            seen.append(at)
            key = (round(float(x), 3), round(float(y), 3))
            goal[key] = goal.get(key, 0.0) + self.GAIN * (1.0 - goal.get(key, 0.0))
            shown.setdefault(key, 0.0)
        seen[:] = [w for w in seen if t - w < 6.0]
        cool, rise = math.exp(-dt / self.cooling(st.speed)), 1 - math.exp(-dt / self.RISE)
        for key in list(goal):
            goal[key] *= cool
            shown[key] += (goal[key] - shown[key]) * rise
            if goal[key] < 0.002 and shown[key] < 0.002:
                del goal[key], shown[key]
        spots = list(shown)
        if not spots:       # (nobody has typed for a while: the same cold frame, worked out once)
            return list(_cold_keys(own_colors(st), n))
        heat = np.array([shown[k] for k in spots])
        geo = (ctx.get("fixture") or {}).get("geometry")
        if n <= 2:      # a bulb: how warm the whole keyboard is
            level = np.full(n, min(1.0, float(heat.sum()) / 4.0))
        else:
            kx, ky = np.array([k[0] for k in spots]), np.array([k[1] for k in spots])
            if geo and len(geo) == n:           # LED positions in key widths (worked out once for a board)
                if mem.get("geo") is not geo:
                    mem["geo"], mem["pts"] = geo, np.array(geo, float) * (keys.WIDTH, keys.HEIGHT)
                pts = mem["pts"]
                d = np.hypot(pts[:, 0:1] - kx * keys.WIDTH, pts[:, 1:2] - ky * keys.HEIGHT)
                reach = self.REACH
            else:                               # along the light, left to right
                d = np.abs((_iota(n)[:, None] + 0.5) / n * self.SPAN - kx * self.SPAN)
                reach = 1.1 * max(self.REACH, self.SPAN / n)
            level = _clip((np.exp(-(d / reach) ** 2) * heat).max(axis=1), 0.0, 1.0)
        own = own_colors(st)
        if own:
            return _rgb(_through(own, level, False) * (0.2 + 0.8 * level)[:, None])      # (cold is your first color, dimmed)
        return _rgb(_ramp(level, HEAT_SCALE))


class PcLoad(Effect):
    """How busy the PC is, as a bar along each light: filled up to the load, from the first color
    (idle) towards the second (busy) as the load rises; the rest glows dimly in the first color.
    With "Flow across all lights" one bar runs across the whole stage. The graphics card (ctx["gpu"])
    shows its own load, every other light the processor's. Loads from load.py."""
    id, name = "pc_load", "PC load"
    uses = ("color", "color2")
    flows = True
    GLIDE = 0.15        # seconds: the bar settles on a new load in ~0.4 s, so it never jitters

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        cpu, gpu = ctx.get("load") or (None, None)
        target = gpu if ctx.get("gpu") and gpu is not None else cpu
        target = min(1.0, max(0.0, target or 0.0))
        level = mem.get("level")
        if level is None:
            level = target
        else:
            level += (target - level) * (1 - math.exp(-max(0.0, t - mem.get("t", t)) / self.GLIDE))
        mem["level"], mem["t"] = level, t
        idle, busy = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        fill, dim = lerp(idle, busy, level), scale(idle, 0.12)
        flow = ctx.get("flow")
        if flow:                            # the bar spans the stage; each LED is a slice of it
            start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
            width = (end - start) / n
        if n >= VECTOR_FROM["pc_load"] and not (flow and width == 0):       # (a bar of no width goes the long way, as it always did)
            i = _iota(n)
            cover = (level - (start + i * width)) / width if flow else level * n - i
            part = _clip(cover, 0.0, 1.0)[:, None]
            dim_a = np.array(dim, float)
            return _tuples((dim_a + (np.array(fill, float) - dim_a) * part + 0.5).astype(np.int64))
        if flow:
            cover = [(level - (start + i * width)) / width for i in range(n)]
        else:
            cover = [level * n - i for i in range(n)]
        out = []
        for c in cover:                     # the LED at the bar's tip is only partly lit
            out.append(lerp(dim, fill, min(1.0, max(0.0, c))))
        return [(int(r), int(g), int(b)) for r, g, b in out]


class Daylight(Effect):
    """The light of the day where you live (sun.py): cool and bright by day, golden as the sun
    sets, warm in the evening, a low amber glow at night. One calm color for the whole room."""
    id, name = "daylight", "Follow the sun"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        return [sun.color()] * n


_ACCENT: list = [-1e9, None]           # (when Windows was last asked, the color it gave)
ACCENT_FALLBACK: RGB = (255, 214, 170)  # a warm white when Windows has no accent color to give


def parse_accent(value) -> RGB | None:
    """Windows keeps the accent color as one number, alpha-blue-green-red from high to low."""
    try:
        v = int(value) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return None
    return (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)


def accent_color(now: float | None = None, read=None) -> RGB:
    """Windows' accent color (Settings → Personalization → Colors), asked at most every few seconds
    however many lights show it. `read` gives the raw number (the registry; a fake in tests)."""
    now = time.monotonic() if now is None else now
    if now - _ACCENT[0] >= 2.0 or _ACCENT[1] is None:
        _ACCENT[0] = now
        try:
            if read is None:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
                    raw = winreg.QueryValueEx(key, "AccentColor")[0]
            else:
                raw = read()
            _ACCENT[1] = parse_accent(raw) or ACCENT_FALLBACK
        except (OSError, ImportError, ValueError):
            _ACCENT[1] = ACCENT_FALLBACK
    return _ACCENT[1]


class WindowsAccent(Effect):
    """Your lights in Windows' own accent color, the one of the Start menu and the taskbar: change it
    in Windows (or let Windows take it from your wallpaper) and the lights glide over to the new one
    within a few seconds. One calm color, nothing moves or flashes."""
    id, name = "windows_accent", "Windows accent color"
    uses = ()
    GLIDE = 0.6                         # seconds a new accent color takes to settle

    def render(self, t, n, st, mem, ctx):
        target = np.array(accent_color(), dtype=float)
        cur = mem.get("cur")
        if cur is None:
            cur = target
        else:
            k = 1 - math.exp(-max(0.0, t - mem.get("t", t)) / self.GLIDE)
            cur = cur + (target - cur) * k
        mem["cur"], mem["t"] = cur, t
        return [tuple(int(round(x)) for x in cur)] * n


class RiseGate:
    """A one-way limiter for brightness, so a strobing picture or a pounding bass can't flash a light more
    than three times a second (FLASH_GAP: the limit for people sensitive to flashing light). A LED that has
    just made a big rise (BIG of the range or more) holds back the next big rise until FLASH_GAP has
    passed; it may fall at once and rise in small steps, so a film's cuts, a few seconds apart, still show
    the moment they happen. One per light (kept in the look's memory)."""
    BIG = 0.4       # of the brightest channel's range: a bit under the half that counts as a flash

    def __init__(self):
        self.held = None
        self.risen = None

    def apply(self, target: np.ndarray, t: float) -> np.ndarray:
        """The colors (an (n, 3) array, 0..255) a light may show at time t for what it is asked to show."""
        if self.held is None or self.held.shape != target.shape:
            self.held, self.risen = target.copy(), np.full(len(target), -1e9)
            return self.held
        big = (target.max(axis=1) - self.held.max(axis=1)) / 255.0 >= self.BIG
        blocked = big & (t - self.risen < FLASH_GAP)
        self.risen = np.where(big & ~blocked, t, self.risen)
        self.held = np.where(blocked[:, None], self.held, target)
        return self.held


def _gated(mem: dict, target: np.ndarray, t: float) -> np.ndarray:
    gate = mem.get("gate")
    if gate is None:
        gate = mem["gate"] = RiseGate()
    return gate.apply(np.asarray(target, float), t)


class Screen(Effect):
    id, name = "screen", "Screen sync"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        """Every light takes the part of the screen where it sits on the stage: a strip above
        the monitor follows the picture from left to right, a bulb takes the whole screen."""
        shot = ctx.get("screen")
        if shot is None:
            target = np.zeros((n, 3))
        else:
            start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
            if mem.get("shot") is shot and mem.get("part") == (start, end, n):
                target = mem["shot_colors"]      # (the screen is read 15 times a second, the lights drawn 30: the same picture)
            else:
                target = shot.colors(start, end, n)
                mem["shot"], mem["part"], mem["shot_colors"] = shot, (start, end, n), target
        target = _gated(mem, target, t)      # (a strobing video can't pass straight to the lights: RiseGate)
        cur = mem.get("colors")
        if cur is None or len(cur) != n:
            cur = target
        else:   # glide (~0.08 s) so the lights don't flicker with every cut and scroll
            k = 1 - math.exp(-max(0.0, t - mem.get("t", t)) / 0.08)
            cur = cur + (target - cur) * k
        mem["colors"], mem["t"] = cur, t
        return [(int(r), int(g), int(b)) for r, g, b in cur]


FLASH = np.array((255.0, 236.0, 210.0))   # a muzzle flash: warm white


class ScreenSound(Screen):
    """Screen sync, and every loud, sudden sound (a shot, an explosion: impacts.py) flashes the
    lights on the side it came from: a shot on your left lights the left of the stage. Lights
    behind you (the "back" of the stage) flash along a little, wherever it came from."""
    id, name = "screen_sound", "Screen + sound"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        base = super().render(t, n, st, mem, ctx)
        hits = [(age, s, p) for age, s, p in (ctx.get("audio") or {}).get("impacts") or () if age < 0.6]
        if not hits or n == 0:
            return base
        start, end, layer = ctx.get("span", (0.0, 1.0, "front"))
        u = start + (end - start) * (np.arange(n) + 0.5) / n          # where each LED sits, 0 = left
        flash = np.zeros(n)
        for age, strength, pan in hits:
            k = strength * math.exp(-age / 0.09)
            if layer == "back":
                w = np.full(n, 0.55)
            else:
                w = 0.2 + 0.8 * np.exp(-((u - (0.5 + 0.5 * pan)) / 0.3) ** 2)
            flash = np.maximum(flash, k * w)
        rgb = np.array(base, float)
        out = rgb + (FLASH - rgb) * _clip(flash, 0, 1)[:, None]
        return [(int(r), int(g), int(b)) for r, g, b in out]


# ---- music: these react to whatever the PC is playing (see audio.py) -----------------------

def _audio(ctx: dict) -> dict:
    return ctx.get("audio") or quiet()


class MusicEffect(Effect):
    group = "music"


class PlainColor(Effect):
    """A plain color that pulses with the music (pulse.py) is streamed like a look: this is the
    look it draws, the color on every LED. It is not in EFFECTS, so it is never offered as a look."""
    id, name = "plain_color", "Plain color"
    uses = ("color",)

    def render(self, t, n, st, mem, ctx):
        return [hex_to_rgb(st.color)] * n


PLAIN = PlainColor()


class BeatPulse(MusicEffect):
    id, name = "music_pulse", "Beat pulse"
    uses = ("speed", "color", "color2")

    def render(self, t, n, st, mem, ctx):
        a = _audio(ctx)
        if a["silent"]:
            return [scale(hex_to_rgb(st.color), 0.3 + 0.08 * math.sin(t * 1.2))] * n
        base = hex_to_rgb(st.color if a["beat_count"] % 2 == 0 else st.color2)
        decay = 0.08 + 0.45 * (1 - st.speed / 100)        # higher speed = shorter, punchier flash
        flash = math.exp(-a["since_beat"] / decay)
        return [scale(base, max(0.12 + 0.35 * a["level"], flash))] * n


class MusicSpectrum(MusicEffect):
    id, name = "music_spectrum", "Spectrum"

    def render(self, t, n, st, mem, ctx):
        a = _audio(ctx)
        bands = a["bands"]
        if a["silent"]:
            if n >= VECTOR_FROM["music_spectrum"]:
                return _hsv_np(_along(n, max(n, 1)) * 0.78, 1.0, 0.12)
            return [hsv(i / max(n, 1) * 0.78, 1, 0.12) for i in range(n)]
        if n == 1:  # one light: the color of the loudest band
            k = max(range(len(bands)), key=bands.__getitem__)
            out = [hsv(k / (len(bands) - 1) * 0.78, 1, 0.15 + 0.85 * a["level"])]
        elif n >= VECTOR_FROM["music_spectrum"]:
            p = _along(n, n - 1)                          # bass on the left, treble on the right
            f = p * (len(bands) - 1)
            k = np.minimum(f.astype(np.int64), len(bands) - 2)
            b = np.array(bands, float)
            out = _hsv_arr(p * 0.78, 1.0, 0.05 + 0.95 * (b[k] + (b[k + 1] - b[k]) * (f - k)))
        else:
            out = []
            for i in range(n):
                p = i / (n - 1)                       # bass on the left, treble on the right
                f = p * (len(bands) - 1)
                k = min(int(f), len(bands) - 2)
                v = bands[k] + (bands[k + 1] - bands[k]) * (f - k)
                out.append(hsv(p * 0.78, 1, 0.05 + 0.95 * v))
        return _rgb(_gated(mem, np.array(out, float), t))      # (a kick drum at 240 BPM lifts every band four times a second: RiseGate)


def _glide(mem: dict, key: str, target: float, t: float, rise: float, fall: float | None = None) -> float:
    """Move mem[key] smoothly toward target: time constant `rise` going up, `fall` going down."""
    last_t = mem.get(key + "_t", t)
    value = mem.get(key, target)
    tau = rise if target >= value or fall is None else fall
    value += (target - value) * (1 - math.exp(-max(0.0, t - last_t) / max(tau, 1e-3)))
    mem[key], mem[key + "_t"] = value, t
    return value


class Party(MusicEffect):
    id, name = "music_party", "Party"

    def render(self, t, n, st, mem, ctx):
        a = _audio(ctx)
        punch = st.speed / 100
        if a["silent"]:
            hue = _glide(mem, "hue", mem.get("hue", 0.0) + 0.02, t, 0.5)
            if n >= VECTOR_FROM["music_party"]:
                return _hsv_np(hue + 0.1 * _iota(n) / max(n, 1), 1.0, 0.35)
            return [hsv(hue + 0.1 * i / max(n, 1), 1, 0.35) for i in range(n)]
        # Each beat moves the color a step around the wheel; the lights glide there instead of jumping.
        step = 0.05 + 0.07 * punch
        hue = _glide(mem, "hue", a["beat_count"] * step, t, 0.6 - 0.4 * punch)
        env = _glide(mem, "env", a["level"], t, 0.08, 0.4)
        swell = math.exp(-a["since_beat"] / (0.25 + 0.35 * (1 - punch)))
        v = min(1.0, 0.4 + 0.35 * env + (0.15 + 0.15 * punch) * swell)
        if n >= VECTOR_FROM["music_party"]:
            return _hsv_np(hue + 0.1 * _iota(n) / max(n, 1), 1.0, v)
        return [hsv(hue + 0.1 * i / max(n, 1), 1, v) for i in range(n)]


class BassRipple(MusicEffect):
    id, name = "music_ripple", "Bass ripple"

    def render(self, t, n, st, mem, ctx):
        a = _audio(ctx)
        travel = 0.6 + 1.6 * st.speed / 100          # strip lengths per second
        base = 0.05 + (0.0 if a["silent"] else 0.18 * a["level"])
        if n >= VECTOR_FROM["music_ripple"]:
            x = _along(n, max(n - 1, 1))
            v = np.full(n, base)
            for age in a["beats_ago"]:
                d = np.abs(x - age * travel)
                v = v + np.where(d < 0.12, (1 - d / 0.12) * math.exp(-age * 1.2), 0.0)
            return _hsv_np(t * 0.04 + x * 0.35, 1.0, np.minimum(1.0, v))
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


class VuMeter(MusicEffect):
    id, name = "music_vu", "VU meter"
    uses = ("speed", "color", "color2")

    def render(self, t, n, st, mem, ctx):
        a = _audio(ctx)
        low, high = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        level = a["level"]
        peak = mem["peak"] = max(level, mem.get("peak", 0.0) - 0.012)
        if n <= 2:
            return [scale(lerp(low, high, level), 0.1 + 0.9 * level)] * n
        lit, top = level * n, min(n - 1, int(peak * n))
        if n >= VECTOR_FROM["music_vu"]:
            x = _along(n, n - 1)[:, None]
            lo, hi = np.array(low, float), np.array(high, float)
            out = np.where(_iota(n)[:, None] < lit, (lo + (hi - lo) * x + 0.5).astype(np.int64), scale(low, 0.04))
            if peak > 0.05 and not top < lit:
                out[top] = (255, 255, 255)
            return _tuples(out)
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


class Romantic(MusicEffect):
    id, name = "music_romantic", "Romantic"
    uses = ("speed", "color", "color2")

    def render(self, t, n, st, mem, ctx):
        """Your two colors flowing slowly; brightness rides the music, bass leans toward the
        second color, and every beat sends a soft swell outward from the middle. No flashes."""
        a = _audio(ctx)
        c1, c2 = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        env = _glide(mem, "env", 0.3 if a["silent"] else a["level"], t, 0.18, 0.7)
        bass = _glide(mem, "bass", 0.0 if a["silent"] else a["bass"], t, 0.2, 0.8)
        r = rate(st.speed) * 0.25
        if n >= VECTOR_FROM["music_romantic"]:
            x = _along(n, max(n - 1, 1))
            wave = np.array([math.sin(u) for u in (2 * math.pi * (x * 1.2 - t * r)).tolist()])     # (math.sin, not numpy's: the last bit)
            mix = _clip(0.5 + 0.35 * wave + 0.5 * (bass - 0.35), 0.0, 1.0)
            swell = np.zeros(n)
            for age in a["beats_ago"]:
                d = np.abs(np.abs(x - 0.5) * 2 - age * 0.9)   # rings moving out from the center
                swell = swell + np.where(d < 0.35, (1 - d / 0.35) * math.exp(-age * 1.4) * 0.35, 0.0)
            texture = 0.85 + 0.15 * _noise_np(x * 3 + t * r * 2, 6)
            v = _clip(np.minimum(1.0, 0.12 + 0.88 * env * texture + swell), 0.0, 1.0)
            a1, a2 = np.array(c1, float), np.array(c2, float)
            mixed = (a1 + (a2 - a1) * mix[:, None] + 0.5).astype(np.int64)
            return _tuples((mixed * v[:, None] + 0.5).astype(np.int64))
        out = []
        for i in range(n):
            x = i / max(n - 1, 1)
            mix = 0.5 + 0.35 * math.sin(2 * math.pi * (x * 1.2 - t * r)) + 0.5 * (bass - 0.35)
            swell = 0.0
            for age in a["beats_ago"]:
                d = abs(abs(x - 0.5) * 2 - age * 0.9)   # rings moving out from the center
                if d < 0.35:
                    swell += (1 - d / 0.35) * math.exp(-age * 1.4) * 0.35
            texture = 0.85 + 0.15 * _noise(x * 3 + t * r * 2, 6)
            v = min(1.0, 0.12 + 0.88 * env * texture + swell)
            out.append(scale(lerp(c1, c2, min(1.0, max(0.0, mix))), v))
        return out


class ColorOrgan(MusicEffect):
    id, name = "music_organ", "Color organ"

    def render(self, t, n, st, mem, ctx):
        """The classic: bass lights red, mids green, treble blue. Along a strip the bass end
        sits on the left and the treble end on the right."""
        a = _audio(ctx)
        punch = st.speed / 100
        fall = 0.45 - 0.3 * punch
        b = _glide(mem, "b", a["bass"], t, 0.04, fall)
        m = _glide(mem, "m", a["mid"], t, 0.04, fall)
        h = _glide(mem, "h", a["treble"], t, 0.04, fall)
        if a["silent"]:
            b = m = h = 0.12
        if n >= VECTOR_FROM["music_organ"]:
            x = _along(n, max(n - 1, 1))
            rgb = np.stack((b * (0.55 + 0.45 * (1 - x)), m * (0.55 + 0.45 * (1 - np.abs(x - 0.5) * 2)), h * (0.55 + 0.45 * x)), axis=1)
            return _tuples((np.minimum(1.0, rgb) * 255).astype(np.int64))
        out = []
        for i in range(n):
            x = i / max(n - 1, 1)
            r = b * (0.55 + 0.45 * (1 - x))
            g = m * (0.55 + 0.45 * (1 - abs(x - 0.5) * 2))
            bl = h * (0.55 + 0.45 * x)
            out.append((int(min(1.0, r) * 255), int(min(1.0, g) * 255), int(min(1.0, bl) * 255)))
        return out


class CenterBloom(MusicEffect):
    id, name = "music_bloom", "Center bloom"
    uses = ("speed", "color", "color2")

    def render(self, t, n, st, mem, ctx):
        """A bar that grows out from the middle with the volume, color 1 in the center fading
        to color 2 at the edges; the last peak lingers as a soft glow."""
        a = _audio(ctx)
        c1, c2 = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        kick = math.exp(-a["since_beat"] / 0.25)
        target = 0.08 if a["silent"] else min(1.0, 0.75 * a["level"] + 0.35 * kick * a["bass"])
        size = _glide(mem, "size", target, t, 0.05, 0.35 - 0.25 * st.speed / 100)
        peak = mem["peak"] = max(size, mem.get("peak", 0.0) - 0.01)
        if n <= 2:
            return [scale(lerp(c1, c2, size), 0.1 + 0.9 * size)] * n
        if n >= VECTOR_FROM["music_bloom"]:
            d = np.abs(_along(n, n - 1) - 0.5) * 2         # 0 in the middle, 1 at the ends
            a1, a2 = np.array(c1, float), np.array(c2, float)
            lit = (a1 + (a2 - a1) * _clip(d, 0.0, 1.0)[:, None] + 0.5).astype(np.int64)
            glow = (a2 * _clip(0.25 * (1 - (d - size) / max(peak - size, 1e-3)), 0.0, 1.0)[:, None] + 0.5).astype(np.int64)
            out = np.where((d <= size)[:, None], lit, np.where((d <= peak)[:, None], glow, scale(c1, 0.04)))
            return _tuples(out)
        out = []
        for i in range(n):
            d = abs(i / (n - 1) - 0.5) * 2               # 0 in the middle, 1 at the ends
            if d <= size:
                out.append(lerp(c1, c2, d))
            elif d <= peak:
                out.append(scale(c2, 0.25 * (1 - (d - size) / max(peak - size, 1e-3))))
            else:
                out.append(scale(c1, 0.04))
        return out


class Sparkle(MusicEffect):
    id, name = "music_sparkle", "Sparkle"

    def render(self, t, n, st, mem, ctx):
        """Every beat throws a shower of colored sparks; the treble adds fine white glitter."""
        a = _audio(ctx)
        rnd = mem.setdefault("rnd", random.Random(n * 7919))
        sparks: dict = mem.setdefault("sparks", {})
        last = mem.get("beat", a["beat_count"])
        decay = 0.25 + 0.6 * (1 - st.speed / 100)
        # On a bulb or a few LEDs one spark is the whole light: every start (a beat's burst, glitter) waits
        # FLASH_GAP after the one before, so it never flashes four times a second.
        free = n > 4 or t - mem.get("started", -1e9) >= FLASH_GAP
        if not a["silent"]:
            if a["beat_count"] != last and free:         # new beat: a burst of sparks
                mem["started"], free = t, n > 4
                for _ in range(max(1, int(n * (0.12 + 0.2 * a["bass"])))):
                    sparks[rnd.randrange(n)] = (t, rnd.random(), 1.0)
            if rnd.random() < a["treble"] * 0.9 and free:    # glitter rides the hi-hats
                mem["started"], free = t, n > 4
                for _ in range(max(1, n // 40)):
                    sparks[rnd.randrange(n)] = (t, 0.0, 0.0)  # saturation 0 = white
        elif rnd.random() < 0.05 and free:
            mem["started"] = t
            sparks[rnd.randrange(n)] = (t, rnd.random(), 0.6)
        mem["beat"] = a["beat_count"]
        base = 0.03 + (0.0 if a["silent"] else 0.06 * a["level"])
        out = [hsv(0.75, 0.6, base)] * n
        for led, (born, hue, sat) in list(sparks.items()):
            v = math.exp(-(t - born) / (decay if sat else decay * 0.5))
            if v < 0.03 or led >= n:
                del sparks[led]
                continue
            out[led] = hsv(hue, sat, max(base, v))
        return out


class Meteor(MusicEffect):
    id, name = "music_meteor", "Meteor"

    def render(self, t, n, st, mem, ctx):
        """Each beat launches a meteor with a tail, alternately from the left and the right."""
        a = _audio(ctx)
        travel = 0.9 + 1.8 * st.speed / 100             # strip lengths per second
        tail = 0.28
        out = [(0, 0, 0)] * n if n else []
        if n == 0:
            return out
        base = scale(hsv(t * 0.02, 0.8, 1), 0.03 + (0.0 if a["silent"] else 0.05 * a["level"]))
        ages = a["beats_ago"]
        first = a["beat_count"] - len(ages) + 1
        if n >= VECTOR_FROM["music_meteor"]:
            out = np.tile(np.array(base, dtype=np.int64), (n, 1))
            x = _along(n, max(n - 1, 1))
            for j, age in enumerate(ages):
                index = first + j
                head = age * travel
                if head > 1 + tail:
                    continue
                d = head - (x if index % 2 == 0 else 1 - x)       # (alternate direction)
                lit = np.nonzero((d >= 0) & (d < tail))[0]
                if not len(lit):
                    continue
                fade = math.exp(-age * 0.6)
                v = np.array([q ** 2 for q in (1 - d[lit] / tail).tolist()]) * fade        # (the square of a plain float, as in the loop below)
                c = (np.array(hsv(_hash01(index, 11), 0.9, 1), float) * _clip(v, 0.0, 1.0)[:, None] + 0.5).astype(np.int64)
                out[lit] = np.maximum(out[lit], c)
            return _tuples(out)
        out = [base] * n
        for j, age in enumerate(ages):
            index = first + j
            head = age * travel
            if head > 1 + tail:
                continue
            color = hsv(_hash01(index, 11), 0.9, 1)
            fade = math.exp(-age * 0.6)
            for i in range(n):
                x = i / max(n - 1, 1)
                pos = x if index % 2 == 0 else 1 - x       # alternate direction
                d = head - pos
                if 0 <= d < tail:
                    v = (1 - d / tail) ** 2 * fade
                    c = scale(color, v)
                    out[i] = tuple(max(p, q) for p, q in zip(out[i], c))
        return out


class MusicFire(MusicEffect):
    id, name = "music_fire", "Music fire"

    def render(self, t, n, st, mem, ctx):
        """Flames that burn higher and flicker faster the louder the music gets."""
        a = _audio(ctx)
        env = _glide(mem, "env", 0.25 if a["silent"] else a["level"], t, 0.08, 0.5)
        kick = 0.0 if a["silent"] else math.exp(-a["since_beat"] / 0.3) * a["bass"]
        phase = mem["phase"] = mem.get("phase", 0.0) + max(0.0, t - mem.get("t", t)) * rate(st.speed) * (1.5 + 6 * env)
        mem["t"] = t
        glow = 0.35 + 0.65 * min(1.0, max(env, kick))   # the whole fire breathes with the music
        if n >= VECTOR_FROM["music_fire"]:
            i = _iota(n)
            flicker = 0.6 * _noise_np(phase + i * 3.7, 1) + 0.4 * _noise_np(phase * 2.3 + i * 5.1, 2)
            pos = np.minimum(1.0, 0.15 + (0.45 + 0.4 * env) * flicker + 0.25 * kick) * (len(FIRE) - 1)
            k = np.minimum(pos.astype(np.int64), len(FIRE) - 2)
            flame = (_FIRE_A[k] + _FIRE_D[k] * _clip(pos - k, 0.0, 1.0)[:, None] + 0.5).astype(np.int64)
            return _tuples((flame * min(1.0, max(0.0, glow)) + 0.5).astype(np.int64))
        out = []
        for i in range(n):
            flicker = 0.6 * _noise(phase + i * 3.7, 1) + 0.4 * _noise(phase * 2.3 + i * 5.1, 2)
            heat = min(1.0, 0.15 + (0.45 + 0.4 * env) * flicker + 0.25 * kick)
            pos = heat * (len(FIRE) - 1)
            k = min(int(pos), len(FIRE) - 2)
            out.append(scale(lerp(FIRE[k], FIRE[k + 1], pos - k), glow))
        return out


class NorthernLights(MusicEffect):
    id, name = "music_aurora", "Northern lights"

    def render(self, t, n, st, mem, ctx):
        """Aurora that flows faster and glows brighter with the energy of the music."""
        a = _audio(ctx)
        env = _glide(mem, "env", 0.2 if a["silent"] else a["level"], t, 0.15, 0.8)
        swell = 0.0 if a["silent"] else 0.25 * math.exp(-a["since_beat"] / 0.6)
        phase = mem["phase"] = mem.get("phase", 0.0) + max(0.0, t - mem.get("t", t)) * rate(st.speed) * (0.3 + 2.5 * env)
        mem["t"] = t
        if n >= VECTOR_FROM["music_aurora"]:
            x = _along(n, max(n, 1)) * 3
            hue = 0.33 + 0.42 * _noise_np(x + phase, 3)
            val = np.minimum(1.0, (0.2 + 0.6 * env + swell) * (0.35 + 0.65 * _noise_np(x * 1.7 - phase * 1.3, 4)))
            return _hsv_np(hue, 0.85, val)
        out = []
        for i in range(n):
            x = i / max(n, 1) * 3
            hue = 0.33 + 0.42 * _noise(x + phase, 3)
            val = min(1.0, (0.2 + 0.6 * env + swell) * (0.35 + 0.65 * _noise(x * 1.7 - phase * 1.3, 4)))
            out.append(hsv(hue, 0.85, val))
        return out


class Heartbeat(MusicEffect):
    id, name = "music_heart", "Heartbeat"
    uses = ("speed", "color", "color2")

    def render(self, t, n, st, mem, ctx):
        """A soft double beat (lub-dub) on every beat in color 1, settling into color 2."""
        a = _audio(ctx)
        c1, c2 = hex_to_rgb(st.color), hex_to_rgb(st.color2)
        if a["silent"]:
            s = t % 1.2                                    # a calm resting pulse without music
        else:
            s = a["since_beat"]
        width = 0.05 + 0.05 * (1 - st.speed / 100)
        lub = math.exp(-((s - 0.04) / width) ** 2)
        dub = 0.65 * math.exp(-((s - 0.04 - 3.2 * width) / width) ** 2)
        v = max(lub, dub)
        rest = 0.12 if a["silent"] else 0.1 + 0.15 * a["level"]
        return [scale(lerp(c2, c1, v), rest + (1 - rest) * v)] * n


class LightShow(MusicEffect):
    id, name = "music_show", "Light show"

    def render(self, t, n, st, mem, ctx):
        """A festival-style show across the whole room, run by show.ShowDirector: the engine
        works out one show frame per frame and every light draws its part of the stage."""
        frame = ctx.get("show")
        if frame is None:  # a still frame (the graphics card): festival colors side by side
            palette = show.STYLES["edm"].colors
            return [tuple(int(c * 255) for c in palette[i % len(palette)]) for i in range(n)]
        return show.render(frame, n, ctx.get("span", (0.0, 1.0, "front")), mem, ctx.get("fixture"),
                           ctx.get("slow", False))


# ---- games: these follow what happens in the game (see games.py) ----------------------------

_CT = np.array([40.0, 120.0, 255.0])      # Counter-Terrorists
_T = np.array([255.0, 135.0, 20.0])       # Terrorists
_NEUTRAL = np.array([170.0, 175.0, 200.0])
_RED = np.array([255.0, 0.0, 0.0])
_WHITE = np.array([255.0, 255.0, 255.0])
_BLAST = np.array([255.0, 190.0, 110.0])
_GOLD = np.array([255.0, 215.0, 120.0])
_FIRE = np.array([255.0, 90.0, 0.0])
_DEFUSE = np.array([170.0, 225.0, 255.0])   # ice white: shows on the blue of the CT side too


def _mix(out: np.ndarray, color: np.ndarray, k) -> np.ndarray:
    k = _clip(np.asarray(k, dtype=float), 0.0, 1.0)
    if k.ndim == 1:
        k = k[:, None]
    return out * (1 - k) + color * k


class CS2(Effect):
    """Counter-Strike 2, as the game tells it (games.CS2State): the room in your team's color
    with your health as a bar across the stage (the right side goes dark first), a red heartbeat
    when you're low, white when you're flashed, flicker when you burn, dim in a smoke. The bomb
    blinks red ever faster, the blast floods the room, a defuse flashes ice white, the round's winners
    sweep their color across, and every kill gives a short white pop (gold for a headshot)."""
    id, name = "game_cs2", "Counter-Strike 2"
    group = "game"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("game") or {}
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        if not g.get("inMatch"):    # in the menu: both sides' colors drift slowly across the room
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.8 - t * 0.05)))[:, None]
            return _rgb((_CT * u + _T * (1 - u)) * (0.35 + 0.08 * math.sin(t * 0.8)))
        team = {"CT": _CT, "T": _T}.get(g.get("team"), _NEUTRAL)
        ago = g.get("ago") or {}
        hp = max(0.0, min(1.0, (g.get("health") or 0) / 100))
        if not g.get("me"):                  # dead, watching a teammate
            out = np.tile(team * (0.08 + 0.03 * math.sin(t * 1.5)), (n, 1))
        elif g.get("phase") == "freezetime":  # buy time: the team color breathes
            out = np.tile(team * (0.45 + 0.2 * math.sin(t * 2.4)), (n, 1))
        elif hp <= 0:
            out = np.tile(_RED * 0.06, (n, 1))
        else:
            if n == 1:
                out = np.tile(team * (0.25 + 0.75 * hp), (1, 1))
            else:
                lit = _clip((hp - x) / 0.04 + 0.5, 0.0, 1.0)
                out = team[None, :] * (0.07 + 0.93 * lit[:, None])
            if hp < 0.3:                     # low: a red heartbeat
                out = _mix(out, _RED, 0.85 * math.exp(-((t * 1.6) % 1.0) * 7))
        bomb = g.get("bomb")
        if bomb is not None:                 # the C4 blinks faster and faster: once a second at the
            last = 1.0 / 2.8                 # plant, 2.8 a second at the end (under the three a second that
            k = (1.0 - last) / 40.0          # people sensitive to flashing light can take). The blink period shrinks with
            e = min(bomb, 40.0)              # time, so its phase is the integral of 1/period
            phase = -math.log(1 - k * e) / k + max(0.0, bomb - 40.0) / last
            if phase % 1.0 < 0.3:
                out = _mix(out, _RED, 0.75)
        if ago.get("exploded", 99) < 2.5:
            out = _mix(out, _BLAST, math.exp(-ago["exploded"] * 1.6))
        if ago.get("defused", 99) < 2.0:
            a = ago["defused"]
            out = _mix(out, _DEFUSE, 0.9 * math.exp(-a * 1.5) * (0.5 + 0.5 * math.cos(a * 14)))
        if ago.get("round_over", 99) < 4.0 and g.get("winTeam") in ("CT", "T"):
            a = ago["round_over"]
            wave = 0.5 + 0.5 * np.cos(2 * np.pi * (x - a * 0.8))
            out = _mix(out, _CT if g["winTeam"] == "CT" else _T, (1 - a / 4.0) * wave)
        if ago.get("headshot", 99) < 0.4:
            out = _mix(out, _GOLD, 0.8 * (1 - ago["headshot"] / 0.4))
        elif ago.get("kill", 99) < 0.35:
            out = _mix(out, _WHITE, 0.55 * (1 - ago["kill"] / 0.35))
        burning = g.get("burning") or 0.0
        if burning > 0:
            flicker = np.array([_noise(i * 0.7 + t * 9, 11) for i in range(n)])
            # (fire over the team color, not mixed with it: blue and orange half-and-half look purple)
            out = _mix(out, _FIRE * (0.55 + 0.45 * flicker[:, None]), min(1.0, burning * 1.3))
        out = out * (1 - 0.65 * (g.get("smoked") or 0.0))
        return _rgb(_mix(out, _WHITE, g.get("flashed") or 0.0))


_ORDER = np.array([30.0, 110.0, 255.0])       # League: the blue side
_CHAOS = np.array([255.0, 40.0, 30.0])        # ... and the red side
_COLD = np.array([90.0, 100.0, 125.0])        # dead: a cold grey
_KILL = np.array([255.0, 200.0, 40.0])        # your kill: gold
_MULTI = np.array([255.0, 240.0, 150.0])      # a multikill: the same gold, brighter
_BARON = np.array([135.0, 30.0, 235.0])
_HERALD = np.array([205.0, 120.0, 255.0])
_LOSS = np.array([110.0, 8.0, 8.0])
_DRAGONS = {                                  # each dragon in its own color
    "fire": (255.0, 70.0, 10.0), "water": (0.0, 200.0, 190.0), "earth": (190.0, 120.0, 30.0),
    "air": (200.0, 230.0, 255.0), "hextech": (0.0, 230.0, 255.0), "chemtech": (60.0, 255.0, 60.0),
    "elder": (225.0, 200.0, 255.0),
}


class LeagueOfLegends(Effect):
    """League of Legends, as the game tells it (lol.LolState): the room in your team's color
    (blue side blue, red side red) with your health as a bar across the stage, a dim cold grey
    while you're dead with the respawn bar filling back up, a gold flash for your kill (brighter
    and longer for a multikill), a sweep when your team gets the ace, your team's dragon in the
    dragon's color, the baron in purple, the herald in violet. The enemy taking an objective
    doesn't flash. The end holds gold for a win and a dim red for a loss.

    Safety: lol.py only starts a flash when the one before is over (and never closer than 0.34 s),
    so there are never more than three flashes in any second, like Storm and Counter-Strike 2.
    Slow lights (Hue, Govee: ctx["fps"] <= SLOW_FPS) get each flash held, not decayed, for at
    least 0.3 s, so they show it at all."""
    id, name = "game_lol", "League of Legends"
    group = "game"
    uses = ()
    HOLD = 0.3
    RESULT_HOLD, RESULT_FADE = 5.0, 1.5

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("lol") or {}
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        result = next((k for k in ("win", "lose") if ago.get(k, 99) < self.RESULT_HOLD + self.RESULT_FADE), None)
        if not g.get("inMatch") and result is None:   # no match: both sides' colors drift slowly across the room
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.8 - t * 0.05)))[:, None]
            return _rgb((_ORDER * u + _CHAOS * (1 - u)) * (0.35 + 0.08 * math.sin(t * 0.8)))
        team = {"ORDER": _ORDER, "CHAOS": _CHAOS}.get(g.get("team"), _NEUTRAL)
        if g.get("dead"):                     # dead: dim grey, and the respawn bar fills with your team's color
            back = np.tile(_COLD * (0.10 + 0.02 * math.sin(t * 1.5)), (n, 1))
            back_up = max(0.0, min(1.0, g.get("respawn") or 0.0))
            if n == 1:
                out = _mix(back, team * 0.5, back_up)
            else:
                out = _mix(back, team * 0.5, _clip((back_up - x) / 0.04 + 0.5, 0.0, 1.0))
        else:
            hp = max(0.0, min(1.0, g.get("health") if g.get("health") is not None else 1.0))
            if n == 1:
                out = np.tile(team * (0.25 + 0.75 * hp), (1, 1))
            else:
                lit = _clip((hp - x) / 0.04 + 0.5, 0.0, 1.0)
                out = team[None, :] * (0.07 + 0.93 * lit[:, None])
        for kind, color, power in (("my_kill", _KILL, 0.8), ("multikill", _MULTI, 1.0),
                                   ("dragon", np.array(_DRAGONS.get(str(g.get("dragon") or "").lower(), _DRAGONS["hextech"])), 0.9),
                                   ("baron", _BARON, 0.9), ("herald", _HERALD, 0.85)):
            a, length = ago.get(kind, 99), LENGTH[kind]
            if a < length:
                level = power if slow and a < max(length, self.HOLD) else power * (1 - a / length)
                out = _mix(out, color, level)
        a = ago.get("ace", 99)
        if a < LENGTH["ace"]:
            if n == 1 or slow:                # one light, or one that is too slow to show a sweep: a held flash
                out = _mix(out, team * 0.4 + _WHITE * 0.6, 0.85 if slow else 0.85 * (1 - a / LENGTH["ace"]))
            else:                             # a bright band running from the left across the stage
                p = a / LENGTH["ace"]
                out = _mix(out, team * 0.4 + _WHITE * 0.6, 0.9 * np.exp(-((x - (p * 1.4 - 0.2)) / 0.16) ** 2))
        if result:                            # the end: gold held for a win, a dim red for a loss
            a = ago[result]
            level = 1.0 if a < self.RESULT_HOLD else 1 - (a - self.RESULT_HOLD) / self.RESULT_FADE
            out = _mix(out, _KILL if result == "win" else _LOSS, max(0.0, level) * (0.85 if result == "win" else 0.9))
        return _rgb(out)


def _sig(name: str, blind: bool) -> np.ndarray:
    """A signal's color (signals.py) as the arrays the looks use: the usual one, or the color-blind friendly one."""
    return np.array(signals.pick(name, blind), dtype=float)


_RADIANT = _sig("side_radiant", False)        # Dota: Radiant, a clear green
_DIRE = _sig("side_dire", False)              # ... and Dire, a clear red
_DAWN = np.array([255.0, 205.0, 130.0])       # the warm light of the day
_DUSK = np.array([50.0, 80.0, 255.0])         # ... and the blue of the night
_MANA = np.array([40.0, 120.0, 255.0])
_ROSHAN = np.array([150.0, 50.0, 255.0])      # Roshan and the aegis: purple, turning gold


class Dota2(Effect):
    """Dota 2, as the game tells it (games.DotaState): the room in your side's color (Radiant a
    clear green, Dire a clear red; blue and orange with "Color-blind friendly signals", signals.py) that follows the map's day and night (the day brighter and warmer,
    the night dimmer and bluer), your health as a bar across the stage, your mana as a blue bar on
    the PC's own lights, a dim cold grey while you're dead with the respawn bar filling back up,
    a gold flash for your kill, a purple flash turning gold when your team kills Roshan or you pick
    up the aegis, a short desaturated dip when you're stunned or hexed (a dip, not a flash), gold held
    for a win and a dim red for a loss.

    Safety: games.py only starts a flash when the one before is over (and never closer than 0.34 s),
    so there are never more than three flashes in any second, like League and Storm. Slow lights
    (ctx["fps"] <= SLOW_FPS) get each flash held, not decayed, for at least 0.35 s."""
    id, name = "game_dota", "Dota 2"
    group = "game"
    uses = ()
    HOLD = 0.35
    DIP = 0.8
    RESULT_HOLD, RESULT_FADE = 5.0, 1.5
    FLASHES = (("my_kill", _KILL, 0.8), ("aegis", None, 0.9), ("roshan", None, 1.0))

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("dota") or {}
        blind = bool(ctx.get("blind"))        # (Color-blind friendly signals: the two sides are blue and orange, not green and red)
        radiant, dire = _sig("side_radiant", blind), _sig("side_dire", blind)
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        result = next((k for k in ("win", "lose") if ago.get(k, 99) < self.RESULT_HOLD + self.RESULT_FADE), None)
        if not g.get("inMatch") and result is None:   # no match: both sides' colors drift slowly across the room
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.8 - t * 0.05)))[:, None]
            return _rgb((radiant * u + dire * (1 - u)) * (0.35 + 0.08 * math.sin(t * 0.8)))
        # Day and night: eased, so the room slowly turns with the map instead of jumping.
        want = 1.0 if g.get("daytime", True) else 0.0
        day = want if "day" not in mem else mem["day"] + (want - mem["day"]) * min(1.0, max(0.0, t - mem["t"]) * 0.8)
        mem["day"], mem["t"] = day, t
        base = {"radiant": radiant, "dire": dire}.get(g.get("team"), _NEUTRAL)
        team = (base * 0.82 + _DAWN * 0.18) * day + (base * 0.78 + _DUSK * 0.22) * 0.6 * (1 - day)
        if g.get("alive") is False:           # dead: dim grey, and the respawn bar fills with your side's color
            back = np.tile(_COLD * (0.10 + 0.02 * math.sin(t * 1.5)), (n, 1))
            back_up = max(0.0, min(1.0, g.get("respawn") or 0.0))
            if n == 1:
                out = _mix(back, team * 0.5, back_up)
            else:
                out = _mix(back, team * 0.5, _clip((back_up - x) / 0.04 + 0.5, 0.0, 1.0))
        else:
            hp = max(0.0, min(1.0, g.get("health") if g.get("health") is not None else 1.0))
            if n == 1:
                out = np.tile(team * (0.25 + 0.75 * hp), (1, 1))
            else:
                lit = _clip((hp - x) / 0.04 + 0.5, 0.0, 1.0)
                out = team[None, :] * (0.07 + 0.93 * lit[:, None])
                mana = max(0.0, min(1.0, g.get("mana") if g.get("mana") is not None else 1.0))
                if start >= 0.7:              # the PC's own lights stand at the right: each shows mana as a blue bar
                    along = (x - start) / max(end - start, 1e-6)
                    out = _mix(out, _MANA, 0.55 * _clip((mana - along) / 0.06 + 0.5, 0.0, 1.0))
        a = ago.get("dip", 99)
        if a < self.DIP:                      # stunned or hexed: the colors drain for a moment and come back
            k = 0.7 if slow else 0.7 * math.sin(math.pi * a / self.DIP)
            grey = out.mean(axis=1, keepdims=True) * 0.7
            out = out * (1 - k) + grey * k
        for kind, color, power in self.FLASHES:
            a, length = ago.get(kind, 99), DOTA_LENGTH[kind]
            if a < length:
                level = power if slow and a < max(length, self.HOLD) else power * (1 - a / length)
                if color is None:             # purple at the start, gold at the end
                    p = min(1.0, a / length)
                    color = _ROSHAN * (1 - p) + _GOLD * p
                out = _mix(out, color, level)
        if result:                            # the end: gold held for a win, a dim red for a loss
            a = ago[result]
            level = 1.0 if a < self.RESULT_HOLD else 1 - (a - self.RESULT_HOLD) / self.RESULT_FADE
            out = _mix(out, _KILL if result == "win" else _LOSS, max(0.0, level) * (0.85 if result == "win" else 0.9))
        return _rgb(out)


_RL_BLUE = np.array(_RL_BLUE_RGB, dtype=float)       # Rocket League: the game says the team colors; these are the fallback and the idle drift
_RL_ORANGE = np.array(_RL_ORANGE_RGB, dtype=float)
_DEMO = np.array([255.0, 50.0, 190.0])                # your demolition: hot pink, which shows on both sides' colors
_SAVE = np.array([170.0, 225.0, 255.0])               # a save: ice white


class RocketLeague(Effect):
    """Rocket League, as the game tells it (rocket_league.RocketLeagueState): the room in your
    team's color (the game's own team colors, made vivid) with your boost as a bar across the stage,
    a slow shimmer along the bar while you're supersonic, a big sweep in your color when your team
    scores (with gold on top when it was you), a short dim in their color when they score, a short
    flash for your saves and demolitions, dim grey while your car is demolished until it's back, a
    slow pulse in overtime, your color held for a win and dim for a loss.

    Safety: rocket_league.py only starts a flash when the one before is over (and never closer than
    0.34 s), so there are never more than three flashes in any second, like League, Dota and Storm.
    The shimmer moves along the bar at 2.5 Hz and only changes the bar by a third: a slow ripple, not
    a flash. Slow lights (ctx["fps"] <= SLOW_FPS) get each flash held, not decayed, for at least 0.35 s."""
    id, name = "game_rl", "Rocket League"
    group = "game"
    uses = ()
    HOLD = 0.35
    DIM = 1.5
    RESULT_HOLD, RESULT_FADE = 5.0, 1.5
    FLASHES = (("demo", _DEMO, 0.8), ("save", _SAVE, 0.8), ("epic_save", _WHITE, 1.0))

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("rl") or {}
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        result = next((k for k in ("win", "lose") if ago.get(k, 99) < self.RESULT_HOLD + self.RESULT_FADE), None)
        if not g.get("inMatch") and result is None:   # no match: both teams' colors drift slowly across the room
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.8 - t * 0.05)))[:, None]
            return _rgb((_RL_BLUE * u + _RL_ORANGE * (1 - u)) * (0.35 + 0.08 * math.sin(t * 0.8)))
        team = np.array(g.get("color") or _NEUTRAL, dtype=float)
        other = np.array(g.get("other") or _NEUTRAL, dtype=float)
        if g.get("demolished"):               # your car is gone: dim grey until it's back
            out = np.tile(_COLD * (0.10 + 0.02 * math.sin(t * 1.5)), (n, 1))
        else:
            boost = max(0.0, min(1.0, g.get("boost") or 0.0))
            if n == 1:
                out = np.tile(team * (0.2 + 0.8 * boost), (1, 1))
                if g.get("supersonic"):
                    out = _mix(out, _WHITE, 0.2 * (0.5 + 0.5 * math.sin(2 * math.pi * t * 1.5)))
            else:
                lit = _clip((boost - x) / 0.04 + 0.5, 0.0, 1.0)
                out = team[None, :] * (0.12 + 0.88 * lit[:, None])
                if g.get("supersonic"):       # a ripple running along the bar, only where the bar is lit
                    out = _mix(out, _WHITE, 0.35 * (0.5 + 0.5 * np.sin(2 * np.pi * (x * 8 - t * 2.5))) * lit)
        if g.get("overtime"):                 # overtime: the room slowly breathes (easing in over the first seconds)
            ease = min(1.0, ago.get("overtime", 99) / 2.0)
            out = out * (1 - 0.35 * ease * (0.5 - 0.5 * math.sin(2 * math.pi * t * 0.4)))
        a = ago.get("goal_against", 99)
        if a < self.DIM:                      # they scored: a short dim in their color (a dip, not a flash)
            k = 0.7 if slow else 0.7 * math.sin(math.pi * a / self.DIM)
            out = _mix(out * (1 - 0.5 * k), other * 0.3, 0.45 * k)
        for kind, color, power in self.FLASHES:
            a, length = ago.get(kind, 99), RL_LENGTH[kind]
            if a < length:
                level = power if slow and a < max(length, self.HOLD) else power * (1 - a / length)
                out = _mix(out, color, level)
        for kind in ("goal_for", "my_goal"):
            a, length = ago.get(kind, 99), RL_LENGTH[kind]
            if a >= length:
                continue
            sweep = team * 0.6 + _WHITE * 0.4
            if n == 1 or slow:                # one light, or one that is too slow to show a sweep: a held flash
                out = _mix(out, sweep, 0.85 if slow else 0.85 * (1 - a / length))
            else:                             # a bright band running across the stage, the room lifted behind it
                p = a / length
                band = np.maximum(0.95 * np.exp(-((x - (p * 1.5 - 0.25)) / 0.2) ** 2), 0.35 * (1 - p))
                out = _mix(out, sweep, band)
            if kind == "my_goal":             # you scored: gold on top
                out = _mix(out, _GOLD, 0.6 if slow and a < max(length, self.HOLD) else 0.6 * (1 - a / length))
        if result:                            # the end: your color held for a win, dim for a loss
            a = ago[result]
            level = max(0.0, 1.0 if a < self.RESULT_HOLD else 1 - (a - self.RESULT_HOLD) / self.RESULT_FADE)
            if result == "win":
                out = _mix(out, team * 0.85 + _WHITE * 0.15, level * 0.9)
            else:
                out = _mix(out, _COLD * 0.12, level * 0.85)
        return _rgb(out)


_GREEN_LED = _sig("rev_low", False)                   # racing: the rev lights of a real wheel, low to high
_YELLOW_LED = _sig("rev_mid", False)
_RED_LED = _sig("rev_high", False)
_BLIND_REVS = (_sig("rev_low", True), _sig("rev_mid", True), _sig("rev_high", True))   # blue, yellow, orange
_LIMIT_BLUE = np.array([20.0, 60.0, 255.0])            # at the limiter
_AMBER = np.array([255.0, 140.0, 0.0])                 # a yellow flag, a safety car
_DRS_GREEN = _sig("drs", False)
_PURPLE = np.array([170.0, 40.0, 255.0])               # a fastest lap
_START_RED = np.array([255.0, 0.0, 0.0])


def _rev_colors(x: np.ndarray, blind: bool = False) -> np.ndarray:
    """The color of the rev lights at each place on the stage (0 left .. 1 right): green, then yellow, then red near the top
    (blue, yellow and orange with `blind`: "Color-blind friendly signals")."""
    first, second, third = _BLIND_REVS if blind else (_GREEN_LED, _YELLOW_LED, _RED_LED)
    to_yellow = _clip((x - 0.5) / 0.15, 0.0, 1.0)[:, None]
    to_red = _clip((x - 0.75) / 0.15, 0.0, 1.0)[:, None]
    low = first * (1 - to_yellow) + second * to_yellow
    return low * (1 - to_red) + third * to_red


class Racing(Effect):
    """Racing games, as they tell it (racing.RacingState: Forza, the F1 games, iRacing and Assetto Corsa): rev lights like a
    real wheel's, the engine's revs filling the stage from left to right in green, then yellow, then
    red near the top (blue, yellow and orange, and an ice white DRS edge, with "Color-blind friendly
    signals" on, signals.py). At the limiter the whole bar pulses blue. F1 start lights: one to five red
    blocks as they come on, all gone together at lights out. A yellow flag or a safety car: an amber
    band pulsing slowly. DRS open: a green edge on both ends. Your fastest lap: a purple sweep. The
    chequered flag: a slow black and white checker scrolling by.

    Safety: racing.py starts a limiter pulse or a sweep only when the one before is over (and never
    closer than 0.34 s), so there are never more than three in any second, like League, Dota and
    Rocket League. The amber band breathes at 0.5 Hz and the checker scrolls so that a place changes
    every second or so: slow, not flashing. Slow lights (ctx["fps"] <= SLOW_FPS) can't show a rev bar
    at 60 Hz: they show the revs as one calm color, green to red, smoothed over a second, and skip the
    limiter pulse."""
    id, name = "game_racing", "Racing"
    group = "game"
    uses = ()
    HOLD = 0.35
    OUT_HOLD = 0.5            # the start lights all gone: dark this long
    CHEQUERED = 15.0          # seconds the checker shows after the flag
    SMOOTH = 0.8              # seconds the calm color of a slow light takes to follow the revs

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("racing") or {}
        blind = bool(ctx.get("blind"))    # (Color-blind friendly signals: the revs run blue, yellow, orange)
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        if not g.get("inRace"):           # no race: a dim red and amber drift, the pit lane waiting
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.6 - t * 0.05)))[:, None]
            return _rgb((_START_RED * 0.8 * u + _AMBER * (1 - u)) * (0.22 + 0.05 * math.sin(t * 0.8)))
        lights = int(g.get("startLights") or 0)
        if lights:                        # the start lights: blocks of red, one more each time
            if n == 1 or slow:
                return _rgb(np.tile(_START_RED * (0.2 * lights), (n, 1)))
            block = np.minimum((x * 5).astype(int), 4)
            inside = np.abs((x * 5) % 1.0 - 0.5) < 0.38           # (a dark gap between the blocks)
            return _rgb(_START_RED[None, :] * ((block < lights) & inside)[:, None])
        if ago.get("lights_out", 99) < self.OUT_HOLD:             # lights out: all of them go off at once
            return _rgb(np.zeros((n, 3)))
        if ago.get("chequered", 99) < self.CHEQUERED:             # the flag: a slow checker, black and white
            if n == 1 or slow:
                return _rgb(np.tile(_WHITE * (0.55 + 0.4 * math.sin(2 * math.pi * t * 0.3)), (n, 1)))
            wave = _clip(np.sin(2 * np.pi * (x * 4 - t * 0.25)) * 3, -1.0, 1.0)
            return _rgb(_WHITE[None, :] * (0.5 + 0.5 * wave)[:, None])
        f = max(0.0, min(1.0, g.get("rpm") or 0.0))
        if n == 1 or slow:                # one light, or one too slow for a bar: the revs as a calm color
            last = mem.get("t")
            k = 1.0 if last is None else 1 - math.exp(-max(0.0, min(1.0, t - last)) / self.SMOOTH)
            mem["f"] = f if "f" not in mem else mem["f"] + (f - mem["f"]) * k
            mem["t"] = t
            level = mem["f"]
            out = np.tile(_rev_colors(np.array([level]), blind)[0] * (0.35 + 0.55 * level), (n, 1))
        else:
            lit = _clip((f - x) / 0.03 + 0.5, 0.0, 1.0)
            out = _rev_colors(x, blind) * (0.05 + 0.95 * lit)[:, None]
        drs = _sig("drs", blind)
        if g.get("drs") and n > 1 and not slow:                   # DRS is open: a green edge on both ends (ice white with `blind`)
            edge = _clip((0.1 - np.minimum(x, 1 - x)) / 0.03 + 0.5, 0.0, 1.0)
            out = _mix(out, drs, edge)
        elif g.get("drs"):
            out = _mix(out, drs, 0.25)
        if g.get("caution"):              # a yellow flag or the safety car: an amber band, breathing slowly
            breathe = 0.5 + 0.5 * math.sin(2 * math.pi * t * 0.5)
            if n == 1 or slow:
                out = _mix(out, _AMBER, 0.55)
            else:
                band = _clip((0.2 - np.abs(x - 0.5)) / 0.06 + 0.5, 0.0, 1.0)
                out = _mix(out, _AMBER, band * (0.45 + 0.5 * breathe))
        a = ago.get("limiter", 99)
        if not slow and a < RACING_LENGTH["limiter"]:             # at the limiter: the whole bar pulses blue
            out = _mix(out, _LIMIT_BLUE, 0.95)
        a, length = ago.get("fastest", 99), RACING_LENGTH["fastest"]
        if a < length:                    # your fastest lap: a purple band running across, the room lifted behind it
            if n == 1 or slow:
                out = _mix(out, _PURPLE, 0.85)
            else:
                p = a / length
                band = np.maximum(0.95 * np.exp(-((x - (p * 1.5 - 0.25)) / 0.2) ** 2), 0.35 * (1 - p))
                out = _mix(out, _PURPLE, band)
        return _rgb(out)


_ED_HUD = np.array([255.0, 113.0, 0.0])               # Elite Dangerous: the orange of the cockpit HUD (#FF7100)
_ED_ARMED = np.array([255.0, 48.0, 8.0])              # hardpoints out: brighter and redder
_ED_CRUISE = np.array([15.0, 45.0, 235.0])            # supercruise: a deep blue
_ED_DOCK = np.array([255.0, 190.0, 130.0])            # docked or landed: a soft warm white
_ED_BLUE = np.array([40.0, 110.0, 255.0])             # the frame shift drive
_ED_STREAK = np.array([170.0, 205.0, 255.0])          # the streaks of a hyperspace jump
_ED_AMBER = np.array([255.0, 150.0, 0.0])             # low fuel
_ED_HOT = np.array([255.0, 60.0, 0.0])                # overheating
_ED_NIGHT = np.array([30.0, 255.0, 70.0])             # night vision
_ED_ALERT = np.array([255.0, 15.0, 10.0])             # shields down, hull damage, danger


class EliteDangerous(Effect):
    """Elite Dangerous, as its own files tell it (elite.EliteState): the room in the dim orange of the
    cockpit HUD, brighter and redder with the hardpoints out, a deep blue drift in supercruise, a
    soft warm white while docked or landed, everything dimmer in silent running and tinted green in
    night vision. The frame shift drive charges as a blue swell that rises; a hyperspace jump is one
    white flash and then blue streaks running along the stage until you arrive. Shields down: a red
    flash and the base turns redder until they are back. Hull damage: a short red pop. Overheating:
    an orange-red pulse. Low fuel: a slow amber blink. In danger or interdicted: a slow red pulse.
    A kill (bounty, combat bond, player kill): a gold flash. Destroyed: fade to dark, and the base
    comes back slowly when you are back in a ship.

    Safety: elite.py only starts a flash when the one before is over (and never closer than 0.34 s),
    so there are never more than three flashes in any second, like League, Dota and Rocket League.
    The pulses and the blink are 0.4 to 0.9 Hz sines, the streaks two wide soft bands moving slowly
    (about a pass a second at any one place): none of it flashes. Slow lights (ctx["fps"] <= SLOW_FPS)
    get each flash held, not decayed, for at least 0.35 s, and no streaks, a calm blue instead.
    "Soften flashes" works on top of all this, like on every look (soft.py)."""
    id, name = "game_elite", "Elite Dangerous"
    group = "game"
    uses = ()
    HOLD = 0.35
    CHARGE = 4.0                          # seconds the charging swell takes to rise
    FADE_OUT, FADE_IN = 1.5, 8.0          # destroyed: seconds to dark; and back, once you are in a ship again
    FLASHES = (("shields", _ED_ALERT, 0.85), ("hull", _ED_ALERT, 0.7), ("kill", _KILL, 0.85), ("jump", _WHITE, 0.9))
    STREAKS = ((0.7, 0.0, 0.16), (0.5, 0.55, 0.2))      # (stage widths a second, where it starts, how wide)

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("elite") or {}
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        silent = 0.45 if g.get("silent") else 1.0
        dead = bool(g.get("dead"))
        if g.get("docked"):
            base = np.tile(_ED_DOCK * (0.26 + 0.02 * math.sin(t * 0.6)), (n, 1))
        elif g.get("supercruise"):        # a deep blue drifting slowly along the stage
            u = (0.5 + 0.5 * np.sin(2 * np.pi * (x * 0.6 - t * 0.04)))[:, None]
            base = _ED_CRUISE[None, :] * (0.26 + 0.12 * u)
        elif g.get("hardpoints"):
            base = np.tile(_ED_ARMED * (0.38 + 0.03 * math.sin(t * 1.1)), (n, 1))
        else:
            base = np.tile(_ED_HUD * (0.22 + 0.02 * math.sin(t * 0.7)), (n, 1))
        if g.get("shieldsDown"):          # the shields are gone: the base turns redder until they are back
            base = _mix(base, _ED_ALERT * 0.5, 0.55)
        if g.get("night"):                # night vision: the same light, in green
            base = _mix(base, _ED_NIGHT * (base.mean(axis=1, keepdims=True) / 128), 0.6)
        out = base * silent
        if not dead:
            jump = g.get("jump") or ""
            if g.get("charging"):         # the drive charges: a blue swell that rises and holds
                p = max(0.0, min(1.0, (ago.get("charge") or 0.0) / self.CHARGE))
                out = _mix(out, _ED_BLUE * 0.8, (0.12 + 0.5 * p * p * (3 - 2 * p)) * silent)
            elif jump == "supercruise":   # the jump into supercruise: the swell stays up until you are there
                out = _mix(out, _ED_BLUE * 0.8, 0.62 * silent)
            elif jump == "hyperspace":    # after the white flash: blue, with streaks running along the stage
                a = ago.get("jump", 99)
                ramp = max(0.0, min(1.0, (a - 0.4) / 0.6))
                out = _mix(out, _ED_BLUE * 0.7, 0.75 * silent)
                if n == 1 or slow:
                    out = _mix(out, _ED_STREAK * 0.8, ramp * (0.2 + 0.08 * math.sin(2 * math.pi * t * 0.6)) * silent)
                else:
                    band = np.zeros(n)
                    for speed, first, width in self.STREAKS:
                        pos = (t * speed + first) % 1.4 - 0.2
                        band = np.maximum(band, np.exp(-((x - pos) / width) ** 2))
                    out = _mix(out, _ED_STREAK, 0.65 * ramp * band * silent)
            elif ago.get("arrive", 99) < 1.5:       # you are there: the streaks ease out
                out = _mix(out, _ED_STREAK * 0.7, 0.35 * (1 - ago["arrive"] / 1.5) * silent)
            if g.get("hot"):
                out = _mix(out, _ED_HOT, 0.5 * (0.5 + 0.5 * math.sin(2 * math.pi * t * 0.9)) * silent)
            if g.get("lowFuel"):          # a slow amber blink
                out = _mix(out, _ED_AMBER, 0.45 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 2.5)) * silent)
            if g.get("danger"):
                out = _mix(out, _ED_ALERT, (0.7 if g.get("interdicted") else 0.5) * (0.5 + 0.5 * math.sin(2 * math.pi * t * 0.5)) * silent)
            for kind, color, power in self.FLASHES:
                a, length = ago.get("flash_" + kind, 99), ED_LENGTH[kind]
                if a < length:
                    level = power if slow and a < max(length, self.HOLD) else power * (1 - a / length)
                    out = _mix(out, color, level * (0.7 if g.get("silent") else 1.0))
        if dead:                          # destroyed: fade to dark and stay there
            out = out * max(0.0, 1 - ago.get("died", 99) / self.FADE_OUT)
        else:
            a = ago.get("resurrect", 99)
            if a < self.FADE_IN:          # back in a ship: the base comes back slowly
                p = max(0.0, a / self.FADE_IN)
                out = out * (p * p * (3 - 2 * p))
        return _rgb(out)


def _rgb(arr: np.ndarray) -> list[RGB]:
    return _tuples(_clip(arr, 0, 255).astype(int))      # (a list for the whole array, not a turn of the loop for each color)


_WT_OLIVE = np.array([95.0, 120.0, 30.0])      # War Thunder: the calm base, olive
_WT_ORANGE = np.array([255.0, 120.0, 20.0])    # ... orange on the way to the top (the low, middle and top colors: signals.py)
_WT_HOT = np.array([255.0, 238.0, 205.0])      # WEP, the afterburner: white-hot
_WT_AMBER = np.array([255.0, 160.0, 0.0])      # low fuel
_WT_LOST = np.array([255.0, 15.0, 10.0])       # you were lost: red


def _wt_colors(x: np.ndarray, blind: bool = False) -> np.ndarray:
    """The color of the bar at each place on the stage (0 left .. 1 right): olive, khaki, orange, red near the top
    (blue, pale blue, orange and orange-red with `blind`: "Color-blind friendly signals")."""
    x = np.asarray(x, dtype=float)
    low, mid, high = (_sig("wt_low", blind), _sig("wt_mid", blind), _sig("wt_high", blind))
    to_khaki = _clip(x / 0.45, 0.0, 1.0)[:, None]
    to_orange = _clip((x - 0.45) / 0.3, 0.0, 1.0)[:, None]
    to_red = _clip((x - 0.8) / 0.15, 0.0, 1.0)[:, None]
    out = low * (1 - to_khaki) + mid * to_khaki
    out = out * (1 - to_orange) + _WT_ORANGE * to_orange
    return out * (1 - to_red) + high * to_red


class WarThunder(Effect):
    """War Thunder, as the game tells it (warthunder.WtState): your throttle (aircraft) or engine
    revs (tank) as a bar across the stage, olive while it is low, warmer as it rises, a red edge near
    the top (blue, pale blue, orange and an orange-red edge with "Color-blind friendly signals" on,
    signals.py); over 100% throttle (WEP, the afterburner) the top turns white-hot. Low fuel (under 15%):
    a slow amber blink. Your kill: a gold flash. You were shot down, destroyed or crashed: a red
    flash fading to dark, which stays until you are in your next vehicle. In the hangar, a menu, or
    while the game doesn't answer: a slow calm olive glow. Kills and losses only show once you've
    typed your in-game name in Setup → Games.

    Safety: warthunder.py only starts a flash when the one before is over (and never closer than
    0.34 s), so there are never more than three flashes in any second, like League and Storm. The
    low fuel blink breathes at about 0.5 Hz. Slow lights (ctx["fps"] <= SLOW_FPS) get each flash
    held, not decayed, for at least 0.3 s, and the bar as one calm color."""
    id, name = "game_wt", "War Thunder"
    group = "game"
    uses = ()
    HOLD = 0.3
    BLINK = 0.5               # Hz of the low fuel blink

    def render(self, t, n, st, mem, ctx):
        g = ctx.get("wt") or {}
        blind = bool(ctx.get("blind"))    # (Color-blind friendly signals: the bar runs from blue to orange, not olive to red)
        start, end, _ = ctx.get("span", (0.0, 1.0, "front"))
        x = start + (end - start) * (np.arange(n) + 0.5) / n      # where each pixel sits: 0 left .. 1 right
        ago = g.get("ago") or {}
        slow = (ctx.get("fps") or 100) <= show.SLOW_FPS
        lost = ago.get("death", 99) < WT_LENGTH["death"]
        if g.get("dead") and not lost:    # lost, and not in a new vehicle yet: dark
            return _rgb(np.tile(_WT_OLIVE * 0.04, (n, 1)))
        if not g.get("inVehicle") and not lost:   # the hangar, a menu, no answer: a slow calm glow
            return _rgb(np.tile(_WT_OLIVE * (0.32 + 0.08 * math.sin(t * 0.7)), (n, 1))
                        * (0.85 + 0.15 * np.sin(2 * np.pi * (x * 0.6 - t * 0.04)))[:, None])
        f = max(0.0, min(1.0, g.get("level") or 0.0))
        wep = bool(g.get("wep"))
        if n == 1 or slow:                # one light, or one too slow for a bar: the level as one calm color
            last = mem.get("t")
            k = 1.0 if last is None else 1 - math.exp(-max(0.0, min(1.0, t - last)) / 0.5)
            mem["f"] = f if "f" not in mem else mem["f"] + (f - mem["f"]) * k
            mem["t"] = t
            out = np.tile(_wt_colors(np.array([mem["f"]]), blind)[0] * (0.3 + 0.6 * mem["f"]), (n, 1))
            if wep:
                out = _mix(out, _WT_HOT, 0.6)
        else:
            lit = _clip((f - x) / 0.03 + 0.5, 0.0, 1.0)
            out = _wt_colors(x, blind) * (0.06 + 0.94 * lit)[:, None]
            if wep:                       # WEP: the top of the bar white-hot
                out = _mix(out, _WT_HOT, _clip((x - 0.7) / 0.2, 0.0, 1.0) * lit * 0.9)
        if g.get("lowFuel"):              # under 15% fuel: amber, slowly breathing
            out = _mix(out, _WT_AMBER, 0.15 + 0.5 * (0.5 + 0.5 * math.sin(2 * math.pi * t * self.BLINK)))
        a, length = ago.get("my_kill", 99), WT_LENGTH["my_kill"]
        if a < length:                    # your kill: gold
            out = _mix(out, _KILL, 0.8 if slow else 0.8 * (1 - a / length))
        a, length = ago.get("death", 99), WT_LENGTH["death"]
        if a < length:                    # lost: red, fading to dark
            level = 0.95 if slow and a < max(length, self.HOLD) else 0.95 * (1 - a / length)
            out = _mix(out * (1 - a / length), _WT_LOST, level)
        return _rgb(out)


class WeatherOutside(Effect):
    """The weather where you live (weather.py), as a look. Sunny: warm bright light. A few clouds: the
    same, with slow soft shade drifting along. Overcast: a soft grey-blue. Rain, snow and thunderstorm
    are the Rain, Snowfall and Thunderstorm looks (so a storm's flashes keep to the three-a-second rule
    and "Soften flashes" works on them too). Fog: a pale, still white. At night everything is dimmer and
    bluer. The temperature tints it a little: cold a touch bluer, hot a touch warmer. With no weather
    yet (or none for 3 hours) it is a calm soft warm white. Nothing here moves fast or flashes except
    the thunderstorm. With Flow the drifting shade and the rain and snow run on from light to light."""
    id, name = "weather", "Weather outside"
    uses = ()
    flows = True
    UNKNOWN = np.array(kelvin_to_rgb(2700), float) * 0.55
    SUNNY = np.array(kelvin_to_rgb(3300), float) * 0.95
    OVERCAST = np.array((112.0, 134.0, 166.0))
    FOG = np.array((200.0, 206.0, 216.0)) * 0.7
    NIGHT_BLUE = np.array((70.0, 92.0, 180.0))
    NIGHT = 0.3             # how bright night is, of the day's light

    @staticmethod
    def _tint(rgb: np.ndarray, temp) -> np.ndarray:
        """Cold a touch bluer, hot a touch warmer (10 to 15 % at most, at -8 and 32 degrees)."""
        if temp is None:
            return rgb
        k = max(-1.0, min(1.0, (temp - 12.0) / 20.0))
        return rgb * np.array((1 + 0.1 * k, 1.0, 1 - 0.15 * k))

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        w = ctx.get("weather")
        if not w:
            return _rgb(np.tile(self.UNKNOWN, (n, 1)))
        kind, day, temp = w.get("kind"), w.get("day", True), w.get("temp")
        if kind in ("rain", "snow", "storm"):
            look = EFFECTS["storm" if kind == "storm" else kind]
            # (the look's colors as whole numbers, without the list of colors on the way)
            out = np.floor(_clip(look._array(t, n, st, mem.setdefault(kind, {}), ctx), 0.0, 255.0))
            if not day:     # (these are night-time looks already: a little dimmer, no more)
                out = out * 0.8
            return _rgb(self._tint(out, temp))
        u = _places_arr(n, ctx)
        drift = 0.55 * _noise_np(u * 1.4 + t * 0.02, 91) + 0.45 * _noise_np(u * 3.1 - t * 0.035, 92)
        if kind == "sunny":
            base = np.tile(self.SUNNY, (n, 1))
        elif kind == "clouds":
            base = self.SUNNY * (0.5 + 0.5 * _smooth(0.25, 0.75, drift))[:, None]      # (a cloud's shade passes slowly over the warm light)
        elif kind == "overcast":
            base = self.OVERCAST * (0.88 + 0.2 * drift)[:, None]
        else:       # fog: still and pale
            base = np.tile(self.FOG, (n, 1))
        base = self._tint(base, temp)
        if not day:     # dimmer and bluer
            base = (base * 0.5 + self.NIGHT_BLUE * (base.max(axis=1, keepdims=True) / 255.0) * 0.5) * self.NIGHT
        return _rgb(base)


class AppYoureIn(Effect):
    """The color of the program in front (appcolor.py): Discord's blurple while you chat, Spotify's green,
    VS Code's blue; any other program shows the main color of its icon (or the one color you picked). When
    you switch programs the color glides over to the new one, so it is calm: still, and nothing flashes.
    Before any program is known it is a soft warm white."""
    id, name = "app_color", "The app you're in"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        got = ctx.get("appcolor") or {}
        return [tuple(got.get("rgb") or hex_to_rgb(appcolor.START))] * n


class SameAsAnotherLight(Effect):
    """The look of another light, live (follow.py): the desk lamp shows what the keyboard shows, a bulb shows
    the TV backlight's screen sync. The light follows the frame the other light drew in the pass before (so it
    is a thirtieth of a second behind), its look only: not the red of a muted microphone, the lock keys or a busy
    glow that the other light shows on top. A light with many pixels following one with many pixels shows the
    other's frame stretched or squeezed to fit; a bulb shows its average. It takes the other light's brightness
    (off is off); this light's own brightness, the night limit and the other ceilings apply on top, to this light
    only. The engine hands it what to show (ctx["followed"]); with no light to follow (none chosen, the light is
    gone, or a circle of lights that follow each other) it is a calm soft warm white, and nothing moves or flashes."""
    id, name = follow.EFFECT, "Same as another light"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        got = ctx.get("followed")
        return follow.fit(got, n) if got else [follow.CALM] * n


class AlbumColors(Effect):
    """The colors of the cover art of what the PC is playing (albumcolors.py): a slow, calm flow of the
    cover's three to five colors along the light, drifting like Plasma's fields but never fast. When the
    song changes the colors glide over to the new cover's over about two seconds; with nothing playing the
    last cover's colors stay; before any cover is known it is a quiet warm palette. Speed: how fast the
    colors drift (slowly at its fastest: a color takes a few seconds to pass). The colors are the cover's,
    so your own colors don't apply. With Flow one drift runs across the whole stage. It is the same on
    every light at the same time (no seed), and a light and a dark color never change places faster than
    _own_pace allows, so nothing flashes."""
    id, name = "album_colors", "Album colors"
    uses = ("speed",)
    flows = True

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        got = ctx.get("album") or {}
        colors = got.get("colors") or albumcolors.neutral_slots()
        tau = 2 * math.pi
        r = _own_pace(rate(st.speed) * 0.1, len(colors))      # (rounds of the colors a second: 0.003 to 0.3)
        u = _places_mid(n, ctx)
        x = (u * 0.7 + t * r) % 1.0      # (a little under one round of the colors along the light)
        glow = 0.88 + 0.12 * np.sin(tau * (u * 1.3 - t * r * 0.8))      # (a soft swell of light, so one color alone still lives)
        return _rgb(_through(colors, x, True) * glow[:, None])


# ---- three more everyday looks: falling code, a flight through space and a mirror ball ----------


def _step(ctx: dict) -> float:
    """How long a light holds one frame, in seconds (a slow light holds it much longer than 1/30 s)."""
    return 1.0 / min(30.0, max(float(ctx.get("fps") or 30.0), 1.0))


def _slow(ctx: dict) -> bool:
    return (ctx.get("fps") or 100) <= show.SLOW_FPS


MATRIX_BG = np.array((0.0, 4.0, 1.0))          # near black
MATRIX_HAZE = np.array((0.0, 14.0, 5.0))       # the faint green that drifts in it
MATRIX_CODE = np.array((0.0, 255.0, 70.0))     # the tail of a stream: code green
MATRIX_HEAD = np.array((205.0, 255.0, 215.0))  # the head: nearly white
MATRIX_STREAMS = 5
MATRIX_REACH = 5.0                             # a tail is this many of its lengths long before it is gone


@functools.lru_cache(maxsize=256)
def _matrix_cells(n: int, flow: bool, start: float, end: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """How fast the code of each LED's cell shimmers and where in its round it starts: they only depend on the
    light and the seed, so they are worked out once (read-only arrays)."""
    cell = np.floor(_mid_by(n, flow, start, end) * 96).astype(np.int64)
    out = (0.5 + 0.8 * _hash_np(cell, seed + 61), _hash_np(cell, seed + 62))
    for a in out:
        a.setflags(write=False)
    return out


class Matrix(Effect):
    """Matrix: streams of code falling along the light, each a bright head with a green tail that fades
    and flickers behind it, on a near-black background with a faint drifting green. Streams run towards
    the start of a light (like Rain and Snowfall), each at its own speed and length, a few at a time.
    Your own colors take the place of the green, one color for each pass of a stream. A bulb brightens
    softly as a stream passes. Slow lights (ctx["fps"] <= SLOW_FPS) get no streams, just a slow shimmer
    of greens. Speed: how fast the streams run. A stream's place is a plain function of time and the
    run's seed (no state), so every light with the seed sees the same code and with Flow the streams
    run on from light to light. A head is never narrower than it moves in eight frames, and a stream
    comes in and goes out beyond the ends of the light, so nothing jumps or flashes."""
    id, name = "matrix", "Matrix"
    uses = ("speed", "palette")
    flows = True

    def _table(self, mem: dict) -> dict:
        seed = _seed_of(mem)
        table = mem.get("matrix")
        if table is None or table["seed"] != seed:
            k = np.arange(MATRIX_STREAMS)
            table = mem["matrix"] = {
                "seed": seed, "k": k, "start": _hash_np(k, seed + 51), "run": 0.08 + 0.12 * _hash_np(k, seed + 52),
                "tail": 0.04 + 0.07 * _hash_np(k, seed + 53), "sigma": 0.012 + 0.008 * _hash_np(k, seed + 54),
                "amp": 0.6 + 0.4 * _hash_np(k, seed + 55)}
        return table

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        f = self._table(mem)
        seed = f["seed"]
        own = own_colors(st)
        code = [np.array(c, float) for c in own] if own else [MATRIX_CODE]
        u = _places_mid(n, ctx)
        space = _spacing(n, ctx)
        pace = _pace(st.speed, 0.3)
        drift = _noise_np(u * 2.6 - t * 0.04 * pace, seed + 57)
        if own:     # (near black with a faint wash of your first color)
            bg = code[0] * (0.012 + 0.05 * drift)[:, None]
        else:
            bg = MATRIX_BG * (0.8 + 0.4 * _noise_np(u * 2.0 + t * 0.03, seed + 56))[:, None] + MATRIX_HAZE * drift[:, None]
        if _slow(ctx):      # a slow shimmer of greens (or of your colors), no streams
            x = 0.55 * _noise_np(u * 2.2 + t * 0.05 * pace, seed + 58) + 0.45 * _noise_np(u * 4.5 - t * 0.04 * pace, seed + 59)
            base = _through(code, _noise_np(u * 1.5 + t * 0.02, seed + 60), False) if own else MATRIX_CODE[None, :]
            return _rgb(bg + base * (0.6 * _smooth(0.25, 0.85, x))[:, None])
        count = int(_clip(0.28 / (4.5 * space), 2, MATRIX_STREAMS))
        k = f["k"][:count]
        run = f["run"][:count] * pace
        tail = np.maximum(f["tail"][:count], np.maximum(3 * space, 8.0 * run * _step(ctx)))     # (nor shorter)
        sigma = np.maximum(f["sigma"][:count], np.maximum(1.5 * space, 8.0 * run * _step(ctx)))     # (a head is never narrower than eight frames' move)
        length = 1.0 + MATRIX_REACH * tail + 3 * sigma
        x = f["start"][:count] * length - run * t
        cycle = np.floor(x / length)
        head = x - cycle * length - MATRIX_REACH * tail                   # (it runs from beyond the far end to beyond the start)
        strength = f["amp"][:count] * (1.0 - _smooth(1.0 + sigma, 1.0 + 3 * sigma, head))      # (it comes in from beyond the far end)
        d = u[:, None] - head[None, :]
        tip = np.exp(-0.5 * (d / sigma[None, :]) ** 2)
        pace_of, phase_of = _matrix_cells(*_mid_key(n, ctx), seed)
        flick = 1.0 - 0.35 * (0.5 + 0.5 * np.sin(2 * math.pi * (t * pace_of + phase_of)))   # (code that shimmers, slowly)
        shimmer = 1.0 - (1.0 - flick[:, None]) * _smooth(0.0, 2.0, d / sigma[None, :])       # (the code flickers behind the head, not in it)
        behind = np.exp(-np.maximum(d, 0.0) / tail[None, :]) * (0.25 + 0.75 * tip) * shimmer
        shape = np.where(d < 0, tip, behind) * strength[None, :]
        tints = np.array([code[int(c) % len(code)] for c in k + seed + cycle.astype(np.int64)])        # (the color of each stream's pass)
        hot = tints + (MATRIX_HEAD - tints) * 0.75
        add = _matmul(shape, tints) + _matmul((tip * strength[None, :]) ** 2, hot - tints)       # (the head glows whiter than its tail)
        return _rgb(bg + np.minimum(add, 255.0))


STAR_SKY = np.array((2.0, 4.0, 20.0))          # deep dark blue
STAR_HAZE = np.array((6.0, 14.0, 52.0))        # a faint glow where the stars come from
STAR_FAR = np.array((120.0, 160.0, 255.0))     # a star far away: blue
STAR_NEAR = np.array((236.0, 242.0, 255.0))    # a star close by: blue-white
STARS = 8
STAR_LIFE = 0.7       # the share of a star's cycle it is in sight; the rest it is dark


class Starfield(Effect):
    """Starfield: a flight through space. Points of blue-white light appear in the middle of the stage
    and rush out to both ends, slowly at first and faster as they come, growing brighter and leaving a
    short streak behind, over a deep dark blue. They run along the light itself, or with Flow along the
    whole stage from its middle. Your own colors tint the stars, one color for each star that is born.
    A light on its own (a bulb) shows a gentle twinkle. Slow lights (ctx["fps"] <= SLOW_FPS) fly
    slower with fewer stars. Speed: how fast we fly. A star's place and brightness are a plain
    function of time and the run's seed (no state), so every light with the seed sees the same sky.
    A star grows in over a fifth of its way and fades out at the ends, and is never narrower than it
    moves in six frames, so nothing pops or flashes."""
    id, name = "starfield", "Starfield"
    uses = ("speed", "palette")
    flows = True

    def _table(self, mem: dict) -> dict:
        seed = _seed_of(mem)
        table = mem.get("starfield")
        if table is None or table["seed"] != seed:
            k = np.arange(STARS)
            table = mem["starfield"] = {
                "seed": seed, "k": k, "period": 3.5 + 4.0 * _hash_np(k, seed + 71), "offset": _hash_np(k, seed + 72),
                "bright": 0.65 + 0.35 * _hash_np(k, seed + 73)}
        return table

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        f = self._table(mem)
        seed = f["seed"]
        slow = _slow(ctx)
        own = own_colors(st)
        u = _places_mid(n, ctx)
        space = _spacing(n, ctx)
        bulb = n == 1 and not ctx.get("flow")
        pace = _pace(st.speed, 0.3) * (0.4 if slow else 1.0)
        few = slice(0, 3) if bulb else slice(0, 5 if slow else STARS)
        k, bright = f["k"][few], f["bright"][few]
        phase = t * pace * (0.5 if bulb else 1.0) / f["period"][few] + f["offset"][few]
        cycle = np.floor(phase)
        p = np.minimum((phase - cycle) / STAR_LIFE, 1.0)
        cell = k * 7919 + cycle.astype(np.int64)
        h74, h76 = _by_cell(mem, "hashes", cell, seed, (74, 76))
        side = np.where(h74 < 0.5, -1.0, 1.0)
        env = _smooth(0.0, 0.2, p) * (0.08 + 0.92 * p ** 1.5) * (1.0 - _smooth(0.66, 1.0, p))
        if own:
            tint = np.array([own[int(c) % len(own)] for c in k + seed + cycle.astype(np.int64)], float) * 0.5 + 0.5 * STAR_NEAR
        else:
            tint = STAR_FAR + (STAR_NEAR - STAR_FAR) * (p ** 0.6)[:, None]
        if bulb:        # a gentle twinkle: now and then a star swells and fades
            w = bright * 0.7 * np.sin(np.pi * p) ** 2
            return _rgb(STAR_SKY * 1.6 + (w[:, None] * tint).sum(axis=0)[None, :])
        sky = STAR_SKY * (0.8 + 0.4 * _noise_np(u * 2.2 + t * 0.02, seed + 75))[:, None]
        glow = STAR_HAZE * (0.35 * np.exp(-0.5 * ((u - 0.5) / 0.18) ** 2))[:, None]
        pos = 0.5 + (h76 - 0.5) * 0.03 + side * 0.9 * p ** 2.2         # (it speeds up as it comes; 0.5 is the middle)
        moves = 0.9 * 2.2 * p ** 1.2 * pace / (f["period"][few] * STAR_LIFE)                              # (how far it goes in a second)
        sigma = np.maximum(0.007 + 0.012 * p, np.maximum(1.5 * space, 6.0 * moves * _step(ctx)))
        streak = np.maximum(0.02 + 0.07 * p, np.maximum(2 * space, 6.0 * moves * _step(ctx)))
        d = (u[:, None] - pos[None, :]) * side[None, :]            # (> 0: further out than the star)
        tip = np.exp(-0.5 * (d / sigma[None, :]) ** 2)
        shape = np.where(d > 0, tip, np.exp(d / streak[None, :]) * (0.3 + 0.7 * tip))
        add = (shape * (env * bright)[None, :]) @ tint
        return _rgb(sky + glow + np.minimum(add, 255.0))


DISCO_BG = np.array((5.0, 5.0, 12.0))          # a dark room
DISCO_SPOT = np.array((255.0, 250.0, 240.0))   # a spot of light: white
DISCO_SPOTS = 9
DISCO_MARGIN = 0.25                            # a spot starts and ends this far outside the light


class DiscoBall(Effect):
    """Disco ball: small bright spots of light that sweep across the lights the way a mirror ball throws
    them round a room. They all travel the same way, each at its own slow pace, swelling and easing
    softly as they go, in white or in your own colors (one color for each pass of a spot), over a dark
    room. A bulb sees the spots go by as soft swells. Slow lights (ctx["fps"] <= SLOW_FPS) get fewer,
    slower and softer spots. Speed: how fast the ball turns. A spot's place is a plain function of
    time and the run's seed (no state), so every light with the seed sees the same spots, and with Flow
    they run on from light to light. A spot comes in and goes out from beyond the end of the light,
    swells with a slow sine and is never narrower than it moves in eight frames, so nothing flashes."""
    id, name = "disco_ball", "Disco ball"
    uses = ("speed", "palette")
    flows = True

    def _table(self, mem: dict) -> dict:
        seed = _seed_of(mem)
        table = mem.get("disco")
        if table is None or table["seed"] != seed:
            k = np.arange(DISCO_SPOTS)
            table = mem["disco"] = {
                "seed": seed, "k": k, "start": _hash_np(k, seed + 81), "run": 0.05 + 0.08 * _hash_np(k, seed + 82),
                "sigma": 0.008 + 0.010 * _hash_np(k, seed + 83), "period": 3.5 + 4.0 * _hash_np(k, seed + 84),
                "offset": _hash_np(k, seed + 85)}
        return table

    def render(self, t, n, st, mem, ctx):
        if n == 0:
            return []
        f = self._table(mem)
        seed = f["seed"]
        slow = _slow(ctx)
        own = own_colors(st)
        u = _places_mid(n, ctx)
        space = _spacing(n, ctx)
        pace = _pace(st.speed, 0.4) * (0.5 if slow else 1.0)
        count = int(_clip(0.8 / (3 * space), 3, DISCO_SPOTS))
        if slow:
            count = max(3, count * 2 // 3)
        k = f["k"][:count]
        run = f["run"][:count] * pace
        sigma = np.maximum(np.maximum(f["sigma"][:count], min(1.5 * space, 0.18)), 8.0 * run * _step(ctx))
        if slow:
            sigma = sigma * 1.4
        length = 1.0 + 2 * DISCO_MARGIN
        x = f["start"][:count] * length + run * t
        cycle = np.floor(x / length)
        pos = x - cycle * length - DISCO_MARGIN
        gate = _smooth(-DISCO_MARGIN, -DISCO_MARGIN / 5, pos) * (1.0 - _smooth(1.0 + DISCO_MARGIN / 5, 1.0 + DISCO_MARGIN, pos))
        swell = 0.3 + 0.7 * (0.5 + 0.5 * np.sin(2 * math.pi * (t / f["period"][:count] + f["offset"][:count])))
        shape = np.exp(-0.5 * ((u[:, None] - pos[None, :]) / sigma[None, :]) ** 2) * (0.9 * swell * gate)[None, :]
        wash = 0.8 + 0.4 * _noise_np(u * 2.0 + t * 0.02, seed + 86)
        if own:
            tints = np.array([own[int(c) % len(own)] for c in k + seed + cycle.astype(np.int64)], float) * 0.8 + DISCO_SPOT * 0.2
            bg = np.array(own[0], float) * (0.03 * wash)[:, None]
        else:
            tints = np.tile(DISCO_SPOT, (count, 1))
            bg = DISCO_BG * wash[:, None]
        return _rgb(bg + np.minimum(_matmul(shape, tints), 255.0))


class MyKeyboard(Effect):
    """The keys of a per-key keyboard in the colors you painted on them (paintkeys.py; state.paint, by pixel),
    every key you didn't paint in the color you chose for those (state.paint_base). Nothing moves, so the
    frame is worked out once and kept until the painting changes. A light with no painted keys, or one that
    has no keys (it is only offered for keyboards, but a look can be carried over), shows the base color."""
    id, name = paintkeys.EFFECT, "My keyboard"
    uses = ()

    def render(self, t, n, st, mem, ctx):
        key = (n, tuple(st.paint.items()), st.paint_base)
        if mem.get("key") != key:
            base = hex_to_rgb(st.paint_base)
            colors = [base] * n
            for i, color in st.paint.items():
                if int(i) < n:
                    colors[int(i)] = hex_to_rgb(color)
            mem["key"], mem["colors"] = key, colors
        return mem["colors"]


EFFECTS: dict[str, Effect] = {e.id: e for e in (
    Rainbow(), Spectrum(), Breathing(), Breathe(), Wave(), Gradient(), Comet(), Twinkle(), Fire(), Aurora(), Candle(), Ocean(), Lava(), Storm(), Snow(), StringLights(), CandyCane(), Fireworks(), Fireflies(), Rain(), Matrix(), Starfield(), DiscoBall(), Plasma(), Sunset(), Typing(), KeyHeat(), MyKeyboard(), PcLoad(), Daylight(), WeatherOutside(), AppYoureIn(), AlbumColors(), SameAsAnotherLight(), WindowsAccent(), Countdown(),
    Screen(), ScreenSound(),
    LightShow(), Party(), BassRipple(), MusicSpectrum(), BeatPulse(), VuMeter(), Romantic(),
    ColorOrgan(), CenterBloom(), Sparkle(), Meteor(), MusicFire(), NorthernLights(), Heartbeat(), CS2(), LeagueOfLegends(), Dota2(), RocketLeague(), Racing(), EliteDangerous(), WarThunder(),
)}
MUSIC_EFFECTS = {e.id for e in EFFECTS.values() if e.group == "music"}
HEARING_EFFECTS = MUSIC_EFFECTS | {"screen_sound"}        # ask the audio analysis for its picture
SCREEN_EFFECTS = {"screen", "screen_sound"}               # ask for the screen
GAME_EFFECTS = {e.id for e in EFFECTS.values() if e.group == "game"}
