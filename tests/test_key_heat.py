"""Key heat: the keyboard as a heat map of your typing."""
import unittest

from glowstage.effects import EFFECTS, HEAT_SCALE
from glowstage.state import LightState

FX = EFFECTS["key_heat"]
A, B = (0.2, 0.4), (0.7, 0.4)       # two keys on the board


def state(**kw):
    return LightState().patched({"mode": "effect", "effect": "key_heat", **kw})


class Typist:
    """Runs the look at 30 frames a second, handing it the presses of the last three seconds like KeyWatcher.recent."""

    def __init__(self, n=30, geo=None, **kw):
        self.n, self.st, self.mem, self.t, self.log, self.geo = n, state(**kw), {}, 0.0, [], geo

    def frame(self, pressed=()):
        for p in pressed:
            self.log.append((self.t, *p))
        ctx = {"keys": [(self.t - w, x, y) for w, x, y in self.log if self.t - w <= 3.0]}
        if self.geo:
            ctx["fixture"] = {"geometry": self.geo}
        out = FX.render(self.t, self.n, self.st, self.mem, ctx)
        self.t += 1 / 30
        return out

    def run(self, seconds, every=None, key=A):
        out = []
        for i in range(int(seconds * 30)):
            out = self.frame([key] if every and i % every == 0 else ())
        return out


def warmth(c):
    return c[0] + c[1] - c[2]       # (blue is cold, red and green are warm)


class Heat(unittest.TestCase):
    def test_the_look_takes_speed_and_your_colors(self):
        self.assertIn("palette", FX.describe()["uses"])
        self.assertIn("speed", FX.describe()["uses"])

    def test_nothing_pressed_is_cold_deep_blue(self):
        self.assertEqual(set(Typist().run(1)), {HEAT_SCALE[0][1]})

    def test_heat_rises_with_presses_and_cools_over_time(self):
        w = Typist(speed=100)
        cold = max(warmth(c) for c in w.run(0.5))
        warm = max(warmth(c) for c in w.run(3, every=3))
        self.assertGreater(warm, cold + 100)
        after = max(warmth(c) for c in w.run(120))
        self.assertLess(after, warm - 100)

    def test_a_key_pressed_more_is_warmer(self):
        w = Typist(n=30)
        for i in range(120):
            w.frame([A] if i % 3 == 0 else [B] if i % 30 == 0 else [])
        out = w.run(0.5)
        self.assertGreater(warmth(out[int(A[0] * 30)]), warmth(out[int(B[0] * 30)]))

    def test_the_same_press_over_many_frames_counts_once(self):
        w = Typist()
        w.frame([A])
        for _ in range(60):             # (recent() hands back the same press for three seconds)
            w.frame()
        self.assertEqual(len(w.mem["seen"]), 1)
        self.assertLess(max(w.mem["goal"].values()), FX.GAIN + 1e-9)

    def test_a_bulb_shows_one_color(self):
        w = Typist(n=1)
        w.run(2, every=4)
        out = w.frame()
        self.assertEqual(len(out), 1)
        self.assertGreater(warmth(out[0]), warmth(HEAT_SCALE[0][1]))
        two = Typist(n=2)
        two.run(2, every=4)
        self.assertEqual(len(set(two.frame())), 1)

    def test_the_boards_own_led_positions_are_used(self):
        geo = [(i / 18.0, 0.4) for i in range(18)]      # (a row of LEDs along the board)
        first = Typist(n=18, geo=geo).run(2, every=3, key=(0.0, 0.4))
        self.assertEqual(max(range(18), key=lambda i: warmth(first[i])), 0)
        self.assertGreater(warmth(first[0]), warmth(first[-1]) + 100)
        last = Typist(n=18, geo=geo).run(2, every=3, key=(0.94, 0.4))
        self.assertEqual(max(range(18), key=lambda i: warmth(last[i])), 17)

    def test_a_strip_shows_the_board_from_left_to_right(self):
        out = Typist(n=30).run(2, every=3, key=(0.9, 0.4))
        self.assertGreater(warmth(out[27]), warmth(out[2]) + 100)

    def test_speed_changes_the_cooling(self):
        self.assertGreater(FX.cooling(1), 150)
        self.assertLess(FX.cooling(100), 20)
        self.assertTrue(40 < FX.cooling(50) < 80)
        left = {}
        for speed in (1, 100):
            w = Typist(speed=speed)
            w.run(3, every=3)
            left[speed] = max(warmth(c) for c in w.run(20))
        self.assertGreater(left[1], left[100] + 60)

    def test_your_own_colors_are_used(self):
        mine = ["#ff0000", "#00ff00", "#0000ff"]
        out = Typist(my_colors=mine).run(4, every=2)
        cold = Typist(my_colors=mine).run(0.5)
        self.assertNotEqual(out, cold)
        self.assertGreater(max(c[1] + c[2] for c in out), max(c[1] + c[2] for c in cold))
        self.assertNotEqual(out, Typist().run(4, every=2))

    def test_fast_typing_never_jumps_in_brightness(self):
        w = Typist(n=30)
        last, worst = None, 0
        for i in range(30 * 20):        # (8 presses a second, across five neighbouring keys)
            out = w.frame([(0.45 + 0.02 * (i % 5), 0.4)] if i % 4 == 0 else [])
            lum = [sum(c) for c in out]
            if last:
                worst = max(worst, max(abs(a - b) for a, b in zip(lum, last)))
            last = lum
        self.assertLess(worst, 30)          # (out of 765, from one frame to the next)

    def test_an_empty_light_and_missing_keys_are_fine(self):
        self.assertEqual(FX.render(0.0, 0, state(), {}, {}), [])
        self.assertEqual(len(FX.render(0.0, 5, state(), {}, {"keys": None})), 5)


if __name__ == "__main__":
    unittest.main()
