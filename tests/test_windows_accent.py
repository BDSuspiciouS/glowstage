"""The "Windows accent color" look: the lights in Windows' own accent color, following it when it
changes. Windows is a fake here: the registry is never read."""

import unittest
from unittest import mock

from glowstage import effects
from glowstage.effects import ACCENT_FALLBACK, EFFECTS, accent_color, parse_accent

LOOK = EFFECTS["windows_accent"]


class Reading(unittest.TestCase):
    def setUp(self):
        effects._ACCENT[:] = [-1e9, None]

    def test_the_number_is_alpha_blue_green_red(self):
        self.assertEqual(parse_accent(0xFF810068), (0x68, 0x00, 0x81))
        self.assertEqual(parse_accent(0xFFD47800), (0x00, 0x78, 0xD4))      # (Windows' own blue)
        self.assertEqual(parse_accent(-8388504), parse_accent(0xFF800068))    # (a negative DWORD reads the same)
        self.assertIsNone(parse_accent("blue"))

    def test_windows_is_asked_at_most_every_two_seconds(self):
        asked = []
        read = lambda: asked.append(1) or 0xFFD47800
        for t in (0.0, 0.5, 1.9):
            self.assertEqual(accent_color(100 + t, read), (0, 120, 212))
        self.assertEqual(len(asked), 1)
        accent_color(102.5, read)
        self.assertEqual(len(asked), 2)

    def test_no_accent_color_is_a_warm_white(self):
        def fail():
            raise OSError("no such value")
        self.assertEqual(accent_color(0.0, fail), ACCENT_FALLBACK)


class TheLook(unittest.TestCase):
    def setUp(self):
        effects._ACCENT[:] = [-1e9, None]

    def colors(self, value, t, mem, n=3):
        with mock.patch.object(effects, "accent_color", lambda: parse_accent(value)):
            return LOOK.render(t, n, None, mem, {})

    def test_every_light_shows_it(self):
        self.assertEqual(self.colors(0xFFD47800, 0.0, {}, n=5), [(0, 120, 212)] * 5)

    def test_a_new_accent_color_glides_in(self):
        mem = {}
        self.colors(0xFFD47800, 0.0, mem)                       # (blue)
        halfway = self.colors(0xFF0000FF, 0.3, mem)[0]          # (red now)
        self.assertTrue(0 < halfway[0] < 255 and 0 < halfway[2] < 212)
        steps = [self.colors(0xFF0000FF, 0.3 + k / 30, mem)[0] for k in range(1, 120)]
        self.assertEqual(steps[-1], (255, 0, 0))
        jumps = [max(abs(a - b) for a, b in zip(x, y)) for x, y in zip(steps, steps[1:])]
        self.assertLess(max(jumps), 20)                          # (no flash: a glide)

    def test_it_takes_no_colors_or_speed(self):
        self.assertEqual(tuple(LOOK.uses), ())
        self.assertEqual(LOOK.name, "Windows accent color")


if __name__ == "__main__":
    unittest.main()
