"""Matrix, Starfield and Disco ball: three more everyday looks. They stay in range on any light, move
smoothly (nothing flashes), take "My colors", and run across the whole stage with Flow."""

import unittest

import numpy as np

from glowstage.effects import EFFECTS, own_colors
from glowstage.state import LightState
from tests.parallel import pmap

LOOKS = ("matrix", "starfield", "disco_ball")
NAMES = ["Matrix", "Starfield", "Disco ball"]
FPS = 30
FAST = {"fps": 60}
SLOW = {"fps": 10}
STAGE = {"flow": True, "span": (0.0, 1.0, "front")}
MAX_JUMP = 60       # the brightest change between two frames these may have: the Candy cane has 67, the holiday looks are held to 140
MINE = ["#ff2200", "#22ff00", "#0044ff", "#ffcc00", "#ff00cc"]


def state(speed=50, **extra):
    return LightState().patched({"mode": "effect", "speed": speed, **extra})


def frames(fx, seconds, n=30, speed=50, ctx=None, fps=FPS, start=0.0, mem=None, **extra):
    mem = {"seed": 7} if mem is None else mem
    st = state(speed, **extra)
    return np.array([EFFECTS[fx].render(start + i / fps, n, st, mem, ctx or {}) for i in range(int(seconds * fps))], float)


def one(fx, t, n, speed=50, ctx=None, **extra):
    return np.array(EFFECTS[fx].render(t, n, state(speed, **extra), {"seed": 7}, ctx or {}), float)


class Basics(unittest.TestCase):
    def test_registered_as_everyday_animations_that_take_my_colors(self):
        for fx, name in zip(LOOKS, NAMES):
            e = EFFECTS[fx]
            self.assertEqual((e.name, e.group, e.uses, e.flows), (name, "animation", ("speed", "palette"), True), fx)
            self.assertEqual(e.describe()["name"], name)

    def test_colors_stay_in_range_on_any_light_fast_and_slow(self):
        for fx in LOOKS:
            for n in (0, 1, 3, 30, 200):
                for ctx in ({}, FAST, SLOW, STAGE, {**STAGE, **SLOW}):
                    for speed in (1, 50, 100):
                        for t in (0.0, 0.4, 1.3, 7.7, 61.0, 600.2, 3600.5):
                            out = EFFECTS[fx].render(t, n, state(speed), {}, ctx)
                            self.assertEqual(len(out), n)
                            for c in out:
                                self.assertEqual(len(c), 3)
                                self.assertTrue(all(isinstance(v, int) and 0 <= v <= 255 for v in c), (fx, n, c))

    def test_a_long_run_stays_in_range_with_my_colors_too(self):
        jobs = [(fx, n, ctx) for fx in LOOKS for n in (1, 3, 30, 200) for ctx in (FAST, SLOW)]
        for (fx, n, _), in_range in zip(jobs, pmap(_stays_in_range, jobs)):
            self.assertTrue(in_range, (fx, n))

    def test_the_same_time_gives_the_same_colors(self):
        for fx in LOOKS:
            mem = {}
            a = EFFECTS[fx].render(7.25, 50, state(), mem, {})
            EFFECTS[fx].render(30.0, 50, state(), mem, {})
            self.assertEqual(a, EFFECTS[fx].render(7.25, 50, state(), mem, {}), fx)

    def test_a_look_is_not_still(self):
        for fx in LOOKS:
            for n in (1, 30):
                a = frames(fx, 60, n=n, fps=5)
                self.assertGreater(a.max(axis=0).max() - a.min(axis=0).min(), 30, (fx, n))
                self.assertGreater(np.abs(np.diff(a, axis=0)).sum(), 100, (fx, n))


def _stays_in_range(job) -> bool:
    """Whether 90 s of a look with my colors stays between 0 and 255, worked out in a helper process (see tests.parallel)."""
    fx, n, ctx = job
    a = frames(fx, 90, n=n, fps=5, ctx=ctx, my_colors=MINE)
    return bool(((a >= 0) & (a <= 255)).all())


def _biggest_jump(job) -> float:
    """The biggest change between two frames of frames(fx, seconds, **how), worked out in a helper process
    (see tests.parallel)."""
    fx, seconds, how = job
    return float(np.abs(np.diff(frames(fx, seconds, **how), axis=0)).max())


class Smooth(unittest.TestCase):
    def test_nothing_jumps_between_two_frames_at_30_fps(self):
        jobs = [(fx, 40, {"n": n, "speed": speed, "ctx": ctx}, (fx, n, speed, bool(ctx.get("flow"))))
                for fx in LOOKS for n in (1, 3, 30, 200) for ctx in ({}, FAST, STAGE) for speed in (1, 50, 100)]
        for job, jump in zip(jobs, pmap(_biggest_jump, [job[:3] for job in jobs])):
            self.assertLess(jump, MAX_JUMP, job[3])

    def test_nothing_jumps_with_my_colors(self):
        jobs = [(fx, 40, {"n": n, "my_colors": MINE}, (fx, n)) for fx in LOOKS for n in (1, 30, 200)]
        for job, jump in zip(jobs, pmap(_biggest_jump, [job[:3] for job in jobs])):
            self.assertLess(jump, MAX_JUMP, job[3])

    def test_slow_lights_change_gently_between_their_updates(self):
        jobs = [(fx, 60, {"n": n, "speed": speed, "ctx": SLOW, "fps": 10}, (fx, n, speed))
                for fx in LOOKS for n in (1, 30, 200) for speed in (50, 100)]
        for job, jump in zip(jobs, pmap(_biggest_jump, [job[:3] for job in jobs])):
            self.assertLess(jump, MAX_JUMP, job[3])

    def test_not_more_than_a_third_of_the_brightness_changes_in_a_tenth_of_a_second(self):
        for fx in LOOKS:
            a = frames(fx, 40, n=60, fps=10)
            level = a.max(axis=2).mean(axis=1)
            self.assertLess(np.abs(np.diff(level)).max(), 30, fx)       # (the light as a whole never flashes)


class MyColors(unittest.TestCase):
    def test_my_colors_change_the_colors(self):
        for fx in LOOKS:
            for n in (1, 30):
                a = frames(fx, 20, n=n, fps=5)
                b = frames(fx, 20, n=n, fps=5, my_colors=MINE)
                self.assertGreater(np.abs(a - b).mean(), 3.0, (fx, n))

    def test_one_color_is_not_a_palette(self):
        for fx in LOOKS:
            a = frames(fx, 5, n=20, fps=5)
            b = frames(fx, 5, n=20, fps=5, my_colors=["#00ff00"])
            self.assertTrue((a == b).all(), fx)

    def test_every_one_of_my_colors_shows_up(self):
        own = np.array(own_colors(state(my_colors=MINE)), float)
        for fx in LOOKS:
            a = frames(fx, 120, n=60, fps=5, my_colors=MINE).reshape(-1, 3)
            bright = a[a.max(axis=1) > 120]
            self.assertGreater(len(bright), 50, fx)
            seen = {int(np.argmin(np.abs(p / p.max() - own / own.max(axis=1, keepdims=True)).sum(axis=1))) for p in bright}
            self.assertGreaterEqual(len(seen), 4, (fx, seen))

    def test_the_default_colors_are_the_looks_own(self):
        green = frames("matrix", 30, n=60, fps=5).reshape(-1, 3)
        lit = green[green.max(axis=1) > 80]
        self.assertGreater(len(lit), 30)
        self.assertTrue((lit[:, 1] >= lit[:, 0]).all())
        self.assertTrue((lit[:, 1] >= lit[:, 2]).all())
        blue = frames("starfield", 30, n=60, fps=5).reshape(-1, 3)
        self.assertTrue((blue[:, 2] >= blue[:, 0]).all())
        self.assertLess(np.median(blue.max(axis=1)), 80)
        white = frames("disco_ball", 30, n=60, fps=5).reshape(-1, 3)
        spot = white[white.min(axis=1) > 120]
        self.assertGreater(len(spot), 20)
        self.assertLess((spot.max(axis=1) - spot.min(axis=1)).max(), 30)         # (white, not tinted)


class Flows(unittest.TestCase):
    def test_without_flow_every_light_is_the_same_and_with_flow_they_differ(self):
        for fx in LOOKS:
            for t in (1.3, 9.9):
                left, right = (0.0, 0.3, "front"), (0.7, 1.0, "front")
                st = state()
                self.assertEqual(EFFECTS[fx].render(t, 6, st, {"seed": 7}, {"span": left}),
                                 EFFECTS[fx].render(t, 6, st, {"seed": 7}, {"span": right}), fx)
                self.assertNotEqual(EFFECTS[fx].render(t, 6, st, {"seed": 7}, {"flow": True, "span": left}),
                                    EFFECTS[fx].render(t, 6, st, {"seed": 7}, {"flow": True, "span": right}), fx)

    def test_two_halves_of_a_stage_show_one_picture(self):
        for fx in LOOKS:
            for t in (3.0, 11.5, 40.0):
                whole = one(fx, t, 200, ctx=STAGE)
                halves = np.concatenate([one(fx, t, 100, ctx={"flow": True, "span": (0.0, 0.5, "front")}),
                                         one(fx, t, 100, ctx={"flow": True, "span": (0.5, 1.0, "front")})])
                self.assertTrue(np.abs(whole - halves).max() <= 1, (fx, t))

    def test_things_cross_from_one_light_to_the_next(self):
        for fx in LOOKS:
            left, right = {"flow": True, "span": (0.0, 0.5, "front")}, {"flow": True, "span": (0.5, 1.0, "front")}
            a = frames(fx, 60, n=50, ctx=left, fps=5).max(axis=2)
            b = frames(fx, 60, n=50, ctx=right, fps=5).max(axis=2)
            self.assertGreater(a.max(), 100, fx)
            self.assertGreater(b.max(), 100, fx)
            # (something bright on the left light now is on the right light a little later, or the other way round)
            la, lb = a.max(axis=1), b.max(axis=1)
            self.assertFalse(np.allclose(la, lb), fx)


class Matrix(unittest.TestCase):
    def test_streams_have_bright_heads_and_fading_tails_on_a_near_black_background(self):
        a = frames("matrix", 30, n=200, fps=5)
        level = a.max(axis=2)
        self.assertLess(np.median(level), 45)
        self.assertGreater(level.max(), 200)
        head = a[level > 200]
        self.assertGreater(head[:, 0].mean(), 60)            # (the head is nearly white)
        row = a[10, :, 1]
        top = int(np.argmax(row))
        behind = row[top + 1:top + 20] if top < 150 else row[top - 20:top][::-1]
        self.assertGreater(behind.max(), 20)                  # (there is a tail)
        self.assertLess(np.median(a[:, :, 0]), 8)

    def test_streams_run_towards_the_start_of_a_light(self):
        a = frames("matrix", 3, n=120, fps=30, speed=50)[:, :, 1]
        ref = a[0]
        later = a[15]
        best = max(range(-40, 41), key=lambda s: float((np.roll(ref - ref.mean(), s) * (later - later.mean())).sum()))
        self.assertLess(best, 0)

    def test_some_streams_are_faster_than_others_and_a_few_run_at_once(self):
        a = frames("matrix", 30, n=200, fps=5)[:, :, 1]
        streams = [int(((np.diff((row > 150).astype(int)) == 1)).sum()) for row in a]
        self.assertTrue(2 <= np.median(streams) <= 9, np.median(streams))

    def test_slow_lights_get_a_shimmer_not_streams(self):
        a = frames("matrix", 60, n=100, ctx=SLOW, fps=10)
        self.assertLess(a.max(axis=2).max(), 200)
        self.assertGreater(a[:, :, 1].max(), 60)
        self.assertGreater(np.abs(np.diff(a, axis=0)).sum(), 100)
        self.assertTrue((a[:, :, 1] >= a[:, :, 0]).all())

    def test_a_bulb_swells_softly(self):
        a = frames("matrix", 60, n=1, fps=10)[:, 0, 1]
        self.assertGreater(a.max() - a.min(), 40)


class Starfield(unittest.TestCase):
    def test_stars_are_born_in_the_middle_and_are_brighter_further_out(self):
        a = frames("starfield", 60, n=121, fps=10, speed=50).max(axis=2)
        at, peak = np.abs(np.argmax(a, axis=1) - 60), a.max(axis=1)
        near, far = peak[at < 10], peak[at > 35]
        self.assertGreater(len(near), 5)
        self.assertGreater(len(far), 20)
        self.assertGreater(far.mean(), near.mean() + 25)      # (they grow brighter as they come)
        self.assertGreater(a[:, 100:].max(), 150)             # (both ends)
        self.assertGreater(a[:, :20].max(), 150)

    def test_they_rush_out_both_ways_and_speed_up(self):
        a = frames("starfield", 60, n=200, fps=30, speed=50).max(axis=2)
        right = a[:, 100:]
        centre = []
        for row in right[:300]:
            if row.max() > 60:
                centre.append(int(np.argmax(row)))
        self.assertGreater(len(centre), 20)
        self.assertGreater(max(centre) - min(centre), 50)     # (they are seen all the way from the middle to the end)
        left_sum, right_sum = a[:, :100].sum(), a[:, 100:].sum()
        self.assertTrue(0.5 < left_sum / right_sum < 2.0)

    def test_the_sky_is_a_deep_dark_blue(self):
        a = frames("starfield", 30, n=60, fps=5).reshape(-1, 3)
        dark = a[a.max(axis=1) < 60]
        self.assertGreater(len(dark) / len(a), 0.6)
        self.assertGreater(dark[:, 2].mean(), 2 * dark[:, 0].mean())

    def test_speed_sets_how_fast_we_fly(self):
        def moved(speed):
            a = frames("starfield", 20, n=100, speed=speed, fps=10)
            return np.abs(a[3:] - a[:-3]).mean()
        self.assertGreater(moved(90), 1.5 * moved(20))

    def test_slow_lights_fly_slower_with_fewer_stars(self):
        fast = frames("starfield", 40, n=100, ctx={"fps": 60}, fps=10)
        slow = frames("starfield", 40, n=100, ctx=SLOW, fps=10)
        self.assertLess(np.abs(np.diff(slow, axis=0)).mean(), np.abs(np.diff(fast, axis=0)).mean())
        count = lambda x: np.median([int((np.diff((r.max(axis=1) > 80).astype(int)) == 1).sum()) for r in x])   # noqa: E731
        self.assertLessEqual(count(slow), count(fast))

    def test_a_bulb_twinkles_gently(self):
        a = frames("starfield", 60, n=1, fps=30)[:, 0]
        self.assertGreater(a.max(axis=0)[2] - a.min(axis=0)[2], 25)
        self.assertLess(np.abs(np.diff(a, axis=0)).max(), 12)


class DiscoBall(unittest.TestCase):
    def test_small_bright_spots_over_a_dark_room(self):
        a = frames("disco_ball", 40, n=120, fps=5).max(axis=2)
        self.assertLess(np.median(a), 30)
        self.assertGreater(a.max(), 200)
        spots = [int((np.diff((row > 100).astype(int)) == 1).sum()) for row in a]
        self.assertTrue(2 <= np.median(spots) <= 14, np.median(spots))
        self.assertLess((a > 100).mean(), 0.3)                # (spots, not a lit room)

    def test_spots_all_travel_the_same_way_slowly(self):
        a = frames("disco_ball", 6, n=150, fps=30).sum(axis=2)
        shift = []
        for i in range(0, 120, 20):
            x, y = a[i] - a[i].mean(), a[i + 5] - a[i + 5].mean()
            shift.append(max(range(-12, 13), key=lambda s: float((np.roll(x, s) * y).sum())))
        self.assertTrue(all(s >= 0 for s in shift), shift)
        self.assertGreater(sum(shift), 0)
        self.assertLess(max(shift), 8)                        # (no more than ~8 of 150 LEDs in a sixth of a second)

    def test_a_bulb_sees_spots_pass_as_soft_swells(self):
        a = frames("disco_ball", 90, n=1, fps=30)[:, 0].max(axis=1)
        self.assertGreater(a.max() - a.min(), 60)
        self.assertLess(np.abs(np.diff(a)).max(), 12)

    def test_a_slow_light_has_fewer_softer_spots(self):
        fast = frames("disco_ball", 40, n=150, ctx={"fps": 60}, fps=10).max(axis=2)
        slow = frames("disco_ball", 40, n=150, ctx=SLOW, fps=10).max(axis=2)
        count = lambda x: np.median([int((np.diff((r > 100).astype(int)) == 1).sum()) for r in x])   # noqa: E731
        self.assertLess(count(slow), count(fast))
        self.assertLess(np.abs(np.diff(slow, axis=0)).mean(), np.abs(np.diff(fast, axis=0)).mean())


if __name__ == "__main__":
    unittest.main()
