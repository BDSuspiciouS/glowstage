"""Fireworks, and the countdown to the new year (effects.py, newyear.py)."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from glowstage import newyear, show
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.effects import (EFFECTS, FW_COLORS, FW_GAP, FW_LIFE, FW_RISE, Countdown, fireworks_bursts,
                               fireworks_schedule, own_colors)
from glowstage.manager import DeviceManager
from glowstage.soft import FALL, RISE, Softener
from glowstage.state import LightState
from tests.parallel import pmap

FPS = 30
STAGE = {"flow": True, "span": (0.0, 1.0, "front")}
SLOW = {"fps": show.SLOW_FPS}
FAST = {"fps": 60}
MINE = ["#ff2200", "#22ff00", "#0044ff", "#ffcc00", "#ff00cc"]
D = datetime.datetime


def state(speed=50, **extra):
    return LightState().patched({"mode": "effect", "effect": "fireworks", "speed": speed, **extra})


def frames(seconds, n=8, speed=50, ctx=None, start=0.0, **extra):
    st, mem = state(speed, **extra), {"seed": 7}
    return np.array([EFFECTS["fireworks"].render(start + i / FPS, n, st, mem, ctx or {}) for i in range(int(seconds * FPS))], float)


def _most_flashes_in_a_second(job) -> int:
    """The most flashes (a rise of a fifth of full brightness within a quarter of a second) the light of three
    LEDs shows in any second of five minutes, worked out in a helper process (see tests.parallel)."""
    speed, ctx = job
    a = frames(300, n=3, speed=speed, ctx=ctx)
    level = a.mean(axis=(1, 2)) / 255
    ahead = int(0.25 * FPS)
    rises = (level[ahead:] - level[:-ahead]) > 0.2
    starts = [i for i in range(len(rises)) if rises[i] and (i == 0 or not rises[i - 1])]
    return max((sum(1 for j in starts if i <= j < i + FPS) for i in starts), default=0)


def _softened(n: int) -> tuple:
    """Two minutes of the fireworks on n lights, raw and through the Softener: the fastest rise and the fastest
    fall of any LED once softened, the brightest it gets, and the fastest rise before softening. Worked out in a
    helper process (see tests.parallel)."""
    raw = frames(120, n=n, ctx=STAGE if n > 1 else {})
    soft, out = Softener(), []
    for i, row in enumerate(raw):
        out.append(soft.apply("light", [tuple(c) for c in row], i / FPS))
    out = np.array(out, float)
    step = np.diff(out, axis=0)
    return float(step.max()), float(step.min()), float(out.max()), float(np.abs(np.diff(raw, axis=0)).max())


class TheLook(unittest.TestCase):
    def test_registered_with_the_december_looks(self):
        fx = EFFECTS["fireworks"]
        self.assertEqual((fx.name, fx.group, fx.uses, fx.flows), ("Fireworks", "animation", ("speed", "palette"), True))
        self.assertEqual(fx.describe()["name"], "Fireworks")

    def test_the_countdown_look_is_not_in_the_picker(self):
        self.assertEqual(EFFECTS["countdown"].group, "timer")

    def test_stays_in_range_for_any_number_of_lights_fast_and_slow(self):
        for n in (0, 1, 3, 100):
            for ctx in (FAST, SLOW, {**STAGE, **FAST}, {**STAGE, **SLOW}, {}):
                for speed in (1, 50, 100):
                    for t in (0.0, 0.4, 1.3, 2.2, 7.7, 61.0, 3600.5):
                        out = EFFECTS["fireworks"].render(t, n, state(speed), {}, ctx)
                        self.assertEqual(len(out), n)
                        for c in out:
                            self.assertEqual(len(c), 3)
                            self.assertTrue(all(isinstance(v, int) and 0 <= v <= 255 for v in c), c)

    def test_the_same_time_gives_the_same_colors(self):
        mem = {}
        a = EFFECTS["fireworks"].render(7.25, 50, state(), mem, {})
        EFFECTS["fireworks"].render(30.0, 50, state(), mem, {})
        self.assertEqual(a, EFFECTS["fireworks"].render(7.25, 50, state(), mem, {}))

    def test_something_is_going_on(self):
        a = frames(30, n=40, ctx=STAGE)
        self.assertGreater(a.max(), 200)                       # a burst gets bright
        self.assertGreater((a.max(axis=2) < 40).mean(), 0.2)   # and the sky is dark between them

    def test_every_light_sees_the_same_fireworks_and_flow_runs_them_across(self):
        left, right = {"flow": True, "span": (0.0, 0.5, "front")}, {"flow": True, "span": (0.5, 1.0, "front")}
        for t in (0.0, 2.7, 9.1):
            whole = np.array(EFFECTS["fireworks"].render(t, 100, state(), {"seed": 7}, STAGE))
            halves = np.concatenate([EFFECTS["fireworks"].render(t, 50, state(), {"seed": 7}, c) for c in (left, right)])
            self.assertTrue(np.array_equal(whole, halves), t)
        self.assertNotEqual(EFFECTS["fireworks"].render(1.3, 6, state(), {}, {**STAGE, "span": (0.0, 0.3, "front")}),
                            EFFECTS["fireworks"].render(1.3, 6, state(), {}, {**STAGE, "span": (0.7, 1.0, "front")}))

    def test_a_rocket_rises_along_the_stage_and_bursts_where_it_stopped(self):
        burst = fireworks_bursts(3.0, 50, 7)[0]
        at, place = burst["at"], burst["place"]
        st, mem = state(), {"seed": 7}

        def lit(t):
            row = np.array(EFFECTS["fireworks"].render(t, 100, st, mem, STAGE), float)
            return row.sum(axis=1)
        heads = []
        for t in (at - 0.7, at - 0.45, at - 0.2):
            row = lit(t) - lit(t).min()
            heads.append(int(np.argmax(row)))
        self.assertLess(heads[0], heads[1])
        self.assertLess(heads[1], heads[2])                      # (it climbs, towards the end of the stage)
        self.assertLess(abs(heads[2] / 100 - place), 0.15)
        after = lit(at + 0.4)
        self.assertLess(abs(int(np.argmax(after)) / 100 - place), 0.1)    # (the bloom is where it stopped)
        self.assertGreater(after[int(place * 100) - 15:int(place * 100) + 15].min(), after[:5].mean() + 40)   # (and it spreads to what's around it)

    def test_it_fades_to_the_dark_sky_with_a_few_embers_on_the_way(self):
        sched = fireworks_schedule(900.0, 1, 7)         # (a burst with no other one near it)
        at = next(a for i, a in enumerate(sched) if 0 < i < len(sched) - 1 and a - sched[i - 1] >= 4 and sched[i + 1] - a >= 4.5)
        st, mem = state(1), {"seed": 7}
        mean = lambda t: np.array(EFFECTS["fireworks"].render(t, 100, st, mem, STAGE), float).mean()      # noqa: E731
        self.assertGreater(mean(at + 0.3), mean(at + 2.0))
        self.assertGreater(mean(at + 2.0), mean(at + 3.35))
        self.assertLess(mean(at + 3.35), 12)                     # (back to the dark sky)
        late = np.array([EFFECTS["fireworks"].render(at + 1.6 + i / FPS, 100, st, mem, STAGE) for i in range(FPS)], float)
        self.assertGreater(late.max(), 120)                      # (an ember still glows)

    def test_festive_colors_without_your_own(self):
        a = frames(60, n=60, ctx=STAGE).reshape(-1, 3)
        bright = a[a.max(axis=1) > 200]
        seen = {min(range(len(FW_COLORS)), key=lambda k: float(np.abs(p / p.max() * 255 - FW_COLORS[k]).sum())) for p in bright[::7]}
        self.assertGreaterEqual(len(seen), 4)

    def test_with_my_colors_the_bursts_take_them(self):
        own = [np.array(c, float) for c in own_colors(state(my_colors=MINE))]
        a = frames(90, n=60, ctx=STAGE, my_colors=MINE).reshape(-1, 3)
        bloom = a[(a.max(axis=1) > 180)]
        used = set()
        for p in bloom[::5]:
            hue = p / p.max()
            if hue.min() < 0.55:        # (not the white-hot heart of a burst)
                used.add(min(range(len(own)), key=lambda k: float(np.abs(hue - own[k] / own[k].max()).sum())))
        self.assertEqual(used, set(range(len(own))))             # (every one of your colors gets a burst)

    def test_one_color_is_no_palette(self):
        plain, one = state(), state(my_colors=["#00ff00"])
        self.assertEqual(EFFECTS["fireworks"].render(1.3, 12, plain, {"seed": 7}, {}), EFFECTS["fireworks"].render(1.3, 12, one, {"seed": 7}, {}))


class FlashRule(unittest.TestCase):
    def test_never_more_than_three_bursts_start_in_any_second(self):
        for speed in (1, 25, 50, 75, 100):
            for seed in (7, 123456, 9999999):
                for slow in (False, True):
                    sched = fireworks_schedule(3 * 3600.0, speed, seed, slow)
                    self.assertGreater(len(sched), 100)
                    worst = 0
                    for i, a in enumerate(sched):
                        worst = max(worst, sum(1 for b in sched[i:i + 4] if b < a + 1.0 + 1e-9))   # (a closed second from each burst)
                    self.assertLessEqual(worst, 3, (speed, seed, slow))
                    self.assertLessEqual(worst, 2, (speed, seed, slow))       # (the schedule is kinder than the rule)
                    gaps = np.diff(sched)
                    self.assertGreaterEqual(gaps.min(), FW_GAP - 1e-9, (speed, seed, slow))

    def test_the_bursts_you_can_see_are_those_of_the_schedule(self):
        sched = fireworks_schedule(600.0, 100, 7)
        for t in np.arange(30.0, 300.0, 0.37):
            seen = [b["at"] for b in fireworks_bursts(float(t), 100, 7)]
            for a in seen:
                self.assertTrue(any(abs(a - s) < 1e-9 for s in sched), (t, a))
            self.assertTrue(all(-FW_RISE <= t - a <= FW_LIFE for a in seen))
            self.assertLessEqual(len(seen), 6)

    def test_what_you_see_never_flashes_more_than_three_times_a_second(self):
        # (measured on the pictures: the brightness of a light of three LEDs, a rise of a fifth of full
        # brightness within a quarter of a second counts as a flash)
        jobs = [(speed, ctx) for speed in (1, 50, 100) for ctx in ({}, SLOW)]
        for (speed, ctx), worst in zip(jobs, pmap(_most_flashes_in_a_second, jobs)):
            self.assertLessEqual(worst, 3, (speed, bool(ctx)))

    def test_a_burst_does_not_pop_in(self):
        a = frames(120, n=40, ctx=STAGE)
        whole = a.mean(axis=(1, 2))
        self.assertLess(np.abs(np.diff(whole)).max(), 25)   # (the room as a whole takes several frames to light up: a tenth of full a frame at most)
        quiet = frames(5, n=1, ctx={})
        self.assertLess(np.abs(np.diff(quiet, axis=0)).max(), 100)

    def test_soft_flashes_turn_bursts_into_soft_swells(self):
        for n, (rise, fall, top, quicker) in zip((1, 3, 100), pmap(_softened, (1, 3, 100))):
            self.assertLessEqual(rise, 255 / (RISE * FPS) + 1, n)   # (no LED rises faster than the softened limit)
            self.assertGreaterEqual(fall, -255 / (FALL * FPS) - 1, n)
            self.assertGreater(top, 150, n)                         # (the burst is still there, only softer)
            self.assertGreater(quicker, rise, n)                    # (it was quicker before)

    def test_slow_lights_get_a_calm_version(self):
        sched = fireworks_schedule(3600.0, 100, 7, slow=True)
        self.assertGreaterEqual(np.diff(sched).min(), 1.9)               # (at least 1.9 s between bursts, and one at a time)
        a = frames(120, n=1, speed=100, ctx=SLOW, start=1.0)
        self.assertLess(np.abs(np.diff(a, axis=0)).max(), 40)             # (swells over half a second)
        for t in np.arange(0.0, 120.0, 0.5):
            self.assertLessEqual(len(fireworks_bursts(float(t), 100, 7, True)), 3)
        first = sched[0]
        rocket = np.array(EFFECTS["fireworks"].render(first - 0.45, 20, state(), {"seed": 7}, SLOW), float)
        self.assertLess(rocket.max(), 40)                                # (no rocket on the way: just the dark sky)
        self.assertGreater(np.array(EFFECTS["fireworks"].render(first + 0.8, 20, state(), {"seed": 7}, SLOW), float).max(), 150)


class Lights(unittest.TestCase):
    def test_the_countdown_look_steps_down_a_tenth_a_second(self):
        out = []
        for left in range(10, 0, -1):
            row = np.array(EFFECTS["countdown"].render(0.0, 100, state(), {}, {"newyear": {"left": left - 0.5}}), float)
            out.append(int((row.max(axis=1) > 60).sum()))
        for k, lit in zip(range(10, 0, -1), out):
            self.assertLessEqual(abs(lit - 10 * k), 3, (k, lit))
        self.assertEqual(sorted(out, reverse=True), out)
        self.assertEqual(len(set(out)), 10)

    def test_it_glides_between_steps_and_is_dark_at_zero(self):
        shares = [Countdown.lit(10 - i / 100) for i in range(0, 1000)]       # (down to 0.01 s before midnight)
        self.assertEqual(shares[0], 1.0)
        self.assertTrue(all(b <= a + 1e-12 for a, b in zip(shares, shares[1:])))          # (only ever shrinks)
        self.assertLess(max(a - b for a, b in zip(shares, shares[1:])), 0.02)             # (never a jump)
        self.assertEqual(Countdown.lit(0.0), 0.0)
        dark = np.array(EFFECTS["countdown"].render(0.0, 30, state(), {}, {"newyear": {"left": 0.0}}), float)
        self.assertLess(dark.max(), 30)

    def test_a_bulb_dims_in_the_same_steps_and_nothing_flashes(self):
        levels = [np.array(EFFECTS["countdown"].render(0.0, 1, state(), {}, {"newyear": {"left": 10 - i / FPS}}), float).sum() for i in range(10 * FPS)]
        self.assertTrue(all(b <= a + 1e-9 for a, b in zip(levels, levels[1:])))
        self.assertLess(max(a - b for a, b in zip(levels, levels[1:])), 80)
        for n in (1, 3, 100):
            out = EFFECTS["countdown"].render(0.0, n, state(), {}, {})
            self.assertEqual(len(out), n)


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("lamp", "room"), ("strip", "room"), ("case", "pc")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 40})
        self.m.update(["strip"], {"brightness": 70})
        self.ny = self.m.newyear
        alive = type("Alive", (), {"is_alive": lambda self: True})()   # steps by hand here
        for t in (self.ny, self.m.cycle, self.m.sleep, self.m.wake, self.m.focus, self.m.breathe):
            t._thread = alive
        self.config["settings"]["newyear_countdown"] = True
        self.before = self.looks()

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def looks(self):
        return {i: st.to_dict() for i, st in self.m.states.items()}

    def effects(self):
        return {i: (st.mode, st.effect) for i, st in self.m.states.items()}

    def at(self, text):
        return D.fromisoformat(text)

    def go_to(self, text):
        self.ny.tick(self.at(text))


class Countdown10(Base):
    def test_it_starts_at_23_59_50_on_new_years_eve(self):
        self.ny.tick(self.at("2026-12-31T23:59:49.900"))
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)
        self.ny.tick(self.at("2026-12-31T23:59:50"))
        self.assertTrue(self.ny.active)
        self.assertEqual(self.ny.phase, "count")
        self.assertEqual(set(self.effects().values()), {("effect", "countdown")})

    def test_not_on_any_other_day(self):
        for day in ("2026-12-30T23:59:55", "2026-12-31T12:00:00", "2026-12-31T23:30:00", "2027-01-01T00:00:00", "2027-01-01T23:59:55",
                    "2026-11-30T23:59:55", "2026-06-30T23:59:55", "2024-02-29T23:59:55", "2026-01-31T23:59:55"):
            with self.subTest(day=day):
                self.ny.tick(self.at(day))
                self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_nothing_while_it_is_switched_off(self):
        self.config["settings"]["newyear_countdown"] = False
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2026-12-31T23:59:58")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_it_counts_down_with_the_clock_and_steps_each_second(self):
        self.go_to("2026-12-31T23:59:50")
        run = self.ny._timing
        self.assertAlmostEqual(run[1], 10.0)
        self.assertEqual(self.ny.snapshot(run[0])["left"], 10.0)
        self.assertAlmostEqual(self.ny.snapshot(run[0] + 3.0)["left"], 7.0)
        seen = []
        for second in range(10):
            left = 10 - second - 0.5
            row = np.array(EFFECTS["countdown"].render(0.0, 50, state(), {}, {"newyear": {"left": left}}), float)
            seen.append(int((row.max(axis=1) > 60).sum()))
            self.go_to(f"2026-12-31T23:59:{50 + second:02d}.500")
            self.assertEqual(self.ny.phase, "count")
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertEqual(len(set(seen)), 10)

    def test_the_fireworks_start_at_midnight(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2026-12-31T23:59:59.900")
        self.assertEqual(self.ny.phase, "count")
        self.go_to("2027-01-01T00:00:00")
        self.assertEqual(self.ny.phase, "show")
        self.assertEqual(set(self.effects().values()), {("effect", "fireworks")})
        self.assertTrue(all(st.on for st in self.m.states.values()))

    def test_the_lights_go_back_after_ten_minutes(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:00:00")
        self.go_to("2027-01-01T00:09:59.900")
        self.assertEqual(self.ny.phase, "show")
        self.go_to("2027-01-01T00:10:00")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_the_dates_around_a_leap_day_and_the_year_change(self):
        self.go_to("2028-12-31T23:59:50")
        self.assertEqual(self.ny.phase, "count")
        self.go_to("2029-01-01T00:00:00")
        self.assertEqual(self.ny.phase, "show")
        self.go_to("2029-01-01T00:10:00")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_it_starts_when_the_pc_wakes_inside_the_ten_seconds(self):
        self.go_to("2026-12-31T23:59:56")
        self.assertEqual(self.ny.phase, "count")
        self.assertAlmostEqual(self.ny._timing[1], 4.0)

    def test_a_pc_that_wakes_after_midnight_starts_nothing(self):
        self.go_to("2027-01-01T00:05:00")
        self.assertFalse(self.ny.active)
        self.go_to("2027-01-01T00:00:03")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_a_pc_that_slept_through_midnight_gives_the_lights_back_without_fireworks(self):
        self.go_to("2026-12-31T23:59:55")
        self.assertEqual(self.ny.phase, "count")
        self.go_to("2027-01-01T00:05:00")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)
        self.assertNotIn(("effect", "fireworks"), set(self.effects().values()))

    def test_a_late_tick_just_after_midnight_still_fires(self):
        self.go_to("2026-12-31T23:59:58")
        self.go_to("2027-01-01T00:00:02")
        self.assertEqual(self.ny.phase, "show")

    def test_a_pc_that_slept_in_the_fireworks_gives_the_lights_back(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:00:00")
        self.go_to("2027-01-01T03:00:00")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_a_clock_set_back_ends_it(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2026-12-31T22:59:55")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_it_runs_once_a_year(self):
        self.go_to("2026-12-31T23:59:52")
        self.m.update(None, {"mode": "color", "color": "#ff0000"})        # (you change every light: it's over)
        self.go_to("2026-12-31T23:59:53")
        self.assertFalse(self.ny.active)
        self.go_to("2026-12-31T23:59:55")
        self.assertFalse(self.ny.active)
        self.assertTrue(all(st.color == "#ff0000" for st in self.m.states.values()))

    def test_it_runs_again_next_year(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:10:00")
        self.assertFalse(self.ny.active)
        self.go_to("2027-12-31T23:59:50")
        self.assertTrue(self.ny.active)


class Respect(Base):
    def test_switching_it_off_cancels_a_running_countdown(self):
        self.go_to("2026-12-31T23:59:53")
        self.assertTrue(self.ny.active)
        self.config["settings"]["newyear_countdown"] = False
        self.ny.set_enabled(False)
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_switching_it_off_ends_the_fireworks_too(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:00:00")
        self.config["settings"]["newyear_countdown"] = False
        self.go_to("2027-01-01T00:00:01")           # (the next look at the clock sees it, whoever switched it)
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_locked_lights_are_left_alone(self):
        self.config.data["locked"] = ["lamp"]
        before = self.m.states["lamp"].to_dict()
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:00:00")
        self.assertEqual(self.m.states["lamp"].to_dict(), before)
        self.assertEqual(self.m.states["strip"].effect, "fireworks")
        self.go_to("2027-01-01T00:10:00")
        self.assertEqual(self.looks(), self.before)

    def test_lights_that_are_off_stay_off(self):
        self.m.update(["case"], {"on": False})
        before = self.looks()
        self.go_to("2026-12-31T23:59:50")
        self.assertEqual(self.m.states["case"].to_dict(), before["case"])
        self.go_to("2027-01-01T00:10:00")
        self.go_to("2027-01-01T00:10:01")
        self.assertEqual(self.looks(), before)

    def test_nothing_starts_when_no_light_is_on(self):
        self.m.update(None, {"on": False})
        before = self.looks()
        self.go_to("2026-12-31T23:59:50")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), before)

    def test_a_light_you_change_is_yours_the_others_go_on(self):
        self.go_to("2026-12-31T23:59:50")
        self.m.update(["lamp"], {"mode": "color", "color": "#00ff00"})
        self.go_to("2026-12-31T23:59:51")
        self.assertTrue(self.ny.active)
        self.assertEqual(self.m.states["lamp"].color, "#00ff00")
        self.assertEqual(self.m.states["lamp"].mode, "color")
        self.go_to("2027-01-01T00:00:00")
        self.assertEqual(self.m.states["lamp"].mode, "color")              # (not taken over again at midnight)
        self.assertEqual(self.m.states["strip"].effect, "fireworks")
        self.go_to("2027-01-01T00:10:00")
        self.assertEqual(self.m.states["lamp"].color, "#00ff00")
        self.assertEqual(self.m.states["strip"].to_dict(), self.before["strip"])

    def test_changing_every_light_ends_it(self):
        self.go_to("2026-12-31T23:59:50")
        self.m.update(None, {"mode": "color", "color": "#ff00ff"})
        self.go_to("2026-12-31T23:59:51")
        self.assertFalse(self.ny.active)
        self.assertTrue(all(st.color == "#ff00ff" for st in self.m.states.values()))

    def test_undo_during_the_fireworks_is_a_change_by_hand(self):
        self.go_to("2026-12-31T23:59:50")
        self.go_to("2027-01-01T00:00:00")
        self.m.update(["strip"], {"brightness": 10})
        self.go_to("2027-01-01T00:00:01")
        self.assertEqual(self.m.states["strip"].brightness, 10)            # (kept as you set it)
        self.assertEqual(self.m.states["strip"].to_dict(), {**self.before["strip"], "brightness": 10})    # (its old look back, with that)
        self.assertEqual(self.m.states["lamp"].effect, "fireworks")
        self.go_to("2027-01-01T00:10:00")
        self.assertEqual(self.m.states["strip"].brightness, 10)
        self.assertEqual(self.m.states["lamp"].to_dict(), self.before["lamp"])

    def test_someones_home_mode_and_automatic_looks_win(self):
        with mock.patch.object(type(self.m.presence), "active", new_callable=mock.PropertyMock, return_value=True):
            self.go_to("2026-12-31T23:59:50")
        self.assertFalse(self.ny.active)
        self.go_to("2026-12-31T23:59:55")
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_a_focus_timer_starting_ends_it(self):
        self.go_to("2026-12-31T23:59:50")
        self.m.focus.start(25, 5, 1, "", now=1_000_000.0)
        self.assertFalse(self.ny.active)

    def test_it_waits_while_you_are_away(self):
        self.go_to("2026-12-31T23:59:50")
        with mock.patch.object(type(self.m.away), "holding", new_callable=mock.PropertyMock, return_value=True):
            self.go_to("2027-01-01T00:00:00")
        self.assertEqual(self.ny.phase, "count")                              # (the lights are left alone)


class TryItNow(Base):
    def test_the_same_countdown_and_thirty_seconds_of_fireworks(self):
        now = self.at("2026-06-15T14:00:00")
        self.ny.try_now(now)
        self.assertTrue(self.ny.active and self.ny.trial)
        self.assertEqual(self.ny.phase, "count")
        self.assertEqual(set(self.effects().values()), {("effect", "countdown")})
        self.assertAlmostEqual(self.ny._timing[1], 10.0)
        self.ny.tick(now + datetime.timedelta(seconds=9.9))
        self.assertEqual(self.ny.phase, "count")
        self.ny.tick(now + datetime.timedelta(seconds=10))
        self.assertEqual(self.ny.phase, "show")
        self.assertEqual(set(self.effects().values()), {("effect", "fireworks")})
        self.ny.tick(now + datetime.timedelta(seconds=39.9))
        self.assertEqual(self.ny.phase, "show")
        self.ny.tick(now + datetime.timedelta(seconds=40))
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_it_works_with_the_switch_off_and_the_switch_stays_as_it_was(self):
        self.config["settings"]["newyear_countdown"] = False
        now = self.at("2026-03-03T09:00:00")
        self.ny.try_now(now)
        self.ny.tick(now + datetime.timedelta(seconds=1))
        self.assertTrue(self.ny.active)
        self.ny.tick(now + datetime.timedelta(seconds=40))
        self.assertFalse(self.ny.active)
        self.assertFalse(self.config["settings"]["newyear_countdown"])
        self.assertEqual(self.looks(), self.before)

    def test_stopping_it_gives_the_lights_back(self):
        now = self.at("2026-03-03T09:00:00")
        self.ny.try_now(now)
        self.ny.tick(now + datetime.timedelta(seconds=12))
        self.ny.cancel()
        self.assertFalse(self.ny.active)
        self.assertEqual(self.looks(), self.before)

    def test_it_needs_a_light_that_is_on(self):
        self.m.update(None, {"on": False})
        with self.assertRaises(ValueError):
            self.ny.try_now(self.at("2026-03-03T09:00:00"))
        self.assertFalse(self.ny.active)

    def test_trying_twice_begins_again_from_the_lights_as_they_were(self):
        now = self.at("2026-03-03T09:00:00")
        self.ny.try_now(now)
        self.ny.try_now(now + datetime.timedelta(seconds=3))
        self.ny.cancel()
        self.assertEqual(self.looks(), self.before)

    def test_it_says_what_it_does(self):
        self.assertEqual(self.ny.describe(self.at("2026-06-01T10:00:00"))["text"], "Starts at 23:59:50 on 31 December 2026.")
        self.assertEqual(self.ny.describe(self.at("2027-01-01T00:20:00"))["text"], "Starts at 23:59:50 on 31 December 2027.")
        self.assertTrue(self.ny.describe()["on"])
        self.config["settings"]["newyear_countdown"] = False
        self.assertEqual(self.ny.describe(), {"on": False, "phase": "", "trial": False, "text": ""})


if __name__ == "__main__":
    unittest.main()
