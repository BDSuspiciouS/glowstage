"""Color helpers shared by the devices, the effect engine and the UI bridge."""

from __future__ import annotations

import colorsys
import math
from functools import lru_cache

RGB = tuple[int, int, int]


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def hex_to_rgb(value: str) -> RGB:
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) != 6:
        return (255, 255, 255)
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def rgb_to_hex(rgb: RGB) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(clamp(c, 0, 255)) for c in rgb))


def hsv(h: float, s: float = 1.0, v: float = 1.0) -> RGB:
    """h, s, v in 0..1 (h wraps)."""
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, clamp(s), clamp(v))
    return (int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5))


def rgb_to_hsv(rgb: RGB) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255)


def scale(rgb: RGB, f: float) -> RGB:
    f = clamp(f)
    return (int(rgb[0] * f + 0.5), int(rgb[1] * f + 0.5), int(rgb[2] * f + 0.5))


@lru_cache(maxsize=128)
def level_table(f: float) -> tuple[int, ...]:
    """What each of the 256 levels becomes when scaled by f (0..1). Worked out once for each f: a light that
    is dimmed draws a frame thirty times a second with the very same f."""
    return tuple(int(i * f + 0.5) for i in range(256))


def scale_all(colors, f: float) -> list[RGB]:
    """scale() for a whole frame, the same numbers: one table of the 256 levels instead of three
    multiplications a pixel (a frame of 4000 LEDs: 0.13 ms instead of 0.66). A color that isn't three
    whole numbers from 0 to 255 goes the long way."""
    f = clamp(f)
    t = level_table(f)
    try:
        return [(t[r], t[g], t[b]) if r >= 0 and g >= 0 and b >= 0 else scale((r, g, b), f) for r, g, b in colors]
    except (TypeError, IndexError, ValueError):
        return [scale(c, f) for c in colors]


def lerp(a: RGB, b: RGB, t: float) -> RGB:
    t = clamp(t)
    return (
        int(a[0] + (b[0] - a[0]) * t + 0.5),
        int(a[1] + (b[1] - a[1]) * t + 0.5),
        int(a[2] + (b[2] - a[2]) * t + 0.5),
    )


def kelvin_to_rgb(kelvin: float) -> RGB:
    """Approximate black-body color (Tanner Helland's fit), 1000K..40000K."""
    t = clamp(kelvin, 1000, 40000) / 100
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * ((t - 60) ** -0.1332047592)
        g = 288.1221695283 * ((t - 60) ** -0.0755148492)
        b = 255.0
    return (int(clamp(r, 0, 255)), int(clamp(g, 0, 255)), int(clamp(b, 0, 255)))


# ---- real white: is this color a white a tunable-white light can make with its white LEDs? ----------------
#
# Lights with white LEDs (Hue, LIFX, WiZ, Govee, Yeelight, Nanoleaf) make a white much brighter and cleaner
# than they mix one from red, green and blue. So when the color to show IS a white (warm, neutral or cool),
# those lights get it as a color temperature. What counts as a white is decided in CIE 1960 uv, the plane
# where the colors of heated metal (candle, bulb, daylight) lie on one curve, the "black-body locus": a color
# is white when it is within WHITE_DUV of that curve. HSV saturation can't do this: a warm white of 2700 K
# has an HSV saturation of 0.66 and looks plainly white, while a pale green (240, 255, 240) has 0.06 and
# looks tinted. WHITE_DUV = 0.008 is a little more than the 0.006 that lighting standards allow a "white"
# bulb to be off the curve, and about the same as a saturation of 0.10 to 0.12 on a neutral white: the
# tints of a cream, a rose or an ice white still count (a white bulb shows them as the nearest white), a
# visibly green, pink, yellow or amber color doesn't and stays RGB.
WHITE_DUV = 0.008
WHITE_MIN_K = 2000        # warmer than a candle isn't a white: an orange or an amber (1800 K is (255, 126, 0)) stays a color
WHITE_MAX_K = 10000       # cooler than a clear blue sky isn't either


def _linear(c: int) -> float:
    c = c / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _locus_uv(t: float) -> tuple[float, float]:
    """(u, v) of a black body of t kelvin on CIE 1960 (Krystek's fit, good from 1000 to 15000 K)."""
    u = (0.860117757 + 1.54118254e-4 * t + 1.28641212e-7 * t * t) / (1 + 8.42420235e-4 * t + 7.08145163e-7 * t * t)
    v = (0.317398726 + 4.22806245e-5 * t + 4.20481691e-8 * t * t) / (1 - 2.89741816e-5 * t + 1.61456053e-7 * t * t)
    return u, v


@lru_cache(maxsize=1024)
def _white_point(rgb: RGB) -> tuple[int, float] | None:
    r, g, b = (_linear(c) for c in rgb)
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    d = x + 15 * y + 3 * z
    if d <= 0:
        return None
    u, v = 4 * x / d, 6 * y / d

    def off(t: float) -> float:
        lu, lv = _locus_uv(t)
        return (lu - u) ** 2 + (lv - v) ** 2

    t = min(range(1000, 15001, 50), key=off)         # (a coarse look along the curve, then a fine one)
    t = min(range(t - 50, t + 51, 5), key=off)
    duv = off(t) ** 0.5
    if duv > WHITE_DUV or not WHITE_MIN_K <= t <= WHITE_MAX_K:
        return None
    return int(round(t, -1)), round(1.0 - duv / WHITE_DUV, 3)


def white_point(rgb) -> tuple[int, float] | None:
    """(the color temperature in kelvin that this color is, how white it is from 0 to 1) when it is a
    white that a light's white LEDs can make, else None (a color, or black). 1 is exactly on the curve
    of the colors of heat; just above 0 is a white with the faintest tint that still counts. The
    brightness doesn't matter: (255, 166, 87) and (128, 83, 44) are the same 2600 K."""
    try:
        r, g, b = (max(0, min(255, int(c))) for c in rgb)
    except (TypeError, ValueError):
        return None
    if max(r, g, b) <= 0:
        return None
    return _white_point((r, g, b))
