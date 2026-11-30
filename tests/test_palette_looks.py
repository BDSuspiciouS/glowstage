"""Your own colors for the everyday looks: LightState.my_colors, 2 to 5 colors that take the place of
the look's own (or of color and color2). Looks that don't use them ignore them, and none at all
(empty) gives exactly the frames of before."""

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from glowstage import api as api_module, show
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.effects import EFFECTS, blend, own_colors, rate, _through
from glowstage.manager import DeviceManager
from glowstage.state import LightState, clean_my_colors

MINE = ["#ff2200", "#22ff00", "#0044ff", "#ffcc00", "#ff00cc"]
PALETTE_LOOKS = ("rainbow", "spectrum", "breathing", "wave", "gradient", "comet", "twinkle",
                 "string_lights", "candy_cane", "fireworks", "matrix", "starfield", "disco_ball", "plasma", "key_heat")
PLAIN_LOOKS = ("fire", "aurora", "candle", "ocean", "lava", "storm", "snow", "fireflies", "rain", "sunset")
FLOW = {"flow": True, "span": (0.0, 1.0, "front")}


def mine(colors=MINE, **extra):
    return LightState().patched({"mode": "effect", "my_colors": list(colors), **extra})


def render(fx, t, n, st, ctx=None, mem=None):
    return np.array(EFFECTS[fx].render(t, n, st, {"seed": 7} if mem is None else mem, ctx or {}), float)


def each_frame(fx, st, n=40, seconds=20.0, fps=10, ctx=None):
    mem = {"seed": 7}
    return np.array([EFFECTS[fx].render(i / fps, n, st, mem, ctx or {}) for i in range(int(seconds * fps))], float)


def distance_to(pixels, path):
    """For each pixel, how far it is from the nearest color of the path (RGB steps)."""
    p = pixels.reshape(-1, 1, 3)
    return np.sqrt(((p - np.asarray(path, float)[None]) ** 2).sum(axis=2)).min(axis=1)


def proportion_ok(pixel, color, tol=0.06):
    """The pixel is the color at some brightness from 0 to 1 (a dimmed color, same hue)."""
    c = np.asarray(color, float)
    k = float(pixel @ c) / float(c @ c)
    return 0.0 <= k <= 1.02 and np.abs(pixel - c * k).max() <= tol * 255 + 2


def dimmed_palette_color(pixel, colors, tol=0.06):
    return any(proportion_ok(pixel, c, tol) for c in colors)


class RoundTrip(unittest.TestCase):
    def test_a_state_with_colors_keeps_them(self):
        st = LightState.from_dict(mine().to_dict())
        self.assertEqual(st.my_colors, MINE)

    def test_none_is_none(self):
        st = LightState()
        self.assertEqual(st.my_colors, [])
        self.assertEqual(LightState.from_dict(st.to_dict()).my_colors, [])

    def test_a_saved_state_from_before_loads_unchanged(self):
        old = {"on": True, "brightness": 80, "mode": "effect", "color": "#123456", "color2": "#654321",
               "effect": "wave", "speed": 30, "native": None, "palette": 7}
        st = LightState.from_dict(old)
        self.assertEqual(st.my_colors, [])
        self.assertEqual(st.palette, 7)          # (the WLED palette keeps its own place)
        self.assertEqual((st.color, st.color2, st.effect, st.speed), ("#123456", "#654321", "wave", 30))

    def test_two_states_do_not_share_the_list(self):
        a, b = LightState(), LightState()
        a.my_colors.append("#ff0000")
        self.assertEqual(b.my_colors, [])

    def test_patched_sets_and_clears(self):
        st = LightState().patched({"my_colors": ["#FF0000", "#00ff00"]})
        self.assertEqual(st.my_colors, ["#ff0000", "#00ff00"])
        self.assertEqual(st.patched({"my_colors": []}).my_colors, [])
        self.assertEqual(st.patched({"speed": 10}).my_colors, ["#ff0000", "#00ff00"])

    def test_damaged_values_become_the_looks_own(self):
        for bad in ("nope", 5, ["#ff0000"], ["#ff0000", "#ff0000"], ["red", "blue"], [None, None], {"a": 1}):
            self.assertEqual(LightState.from_dict({"my_colors": bad}).my_colors, [], bad)
        self.assertEqual(clean_my_colors(MINE + ["#000000"]), MINE)         # (the sixth is left out)
        self.assertEqual(clean_my_colors(["#ff0000", "junk", "#00ff00"]), ["#ff0000", "#00ff00"])


class Lift(unittest.TestCase):
    def test_a_grey_becomes_a_soft_white_and_a_dark_pick_is_lifted(self):
        grey, dark, plain = own_colors(mine(["#808080", "#100000", "#ff2200"]))
        self.assertGreater(grey[0], grey[2])                   # (warm, not a dim grey)
        self.assertGreaterEqual(min(grey), 100)
        self.assertGreaterEqual(max(dark), 160)
        self.assertGreater(dark[0], 10 * max(dark[1], 1))      # (still red)
        self.assertEqual(plain, (255, 34, 0))                  # (a good color stays as it is)

    def test_the_same_rule_as_the_light_show(self):
        for h in ("#808080", "#100000", "#ff2200", "#000000", "#f0f0f0"):
            want = tuple(int(x * 255 + 0.5) for x in show.led_color(h))
            self.assertEqual(own_colors(mine([h, "#ff0000"]))[0], want, h)

    def test_a_look_shows_the_lifted_color(self):
        st = mine(["#100000", "#001000"], speed=50)
        peak = render("breathing", 0.5 / (rate(50) * 0.5), 1, st)[0]      # (the middle of the first breath: brightest)
        self.assertGreaterEqual(peak.max(), 160)

    def test_no_colors_or_one_is_the_looks_own(self):
        self.assertIsNone(own_colors(LightState()))
        st = LightState()
        st.my_colors = ["#ff0000"]              # (set by hand, past the cleaning)
        self.assertIsNone(own_colors(st))


class Only(unittest.TestCase):
    """Each look shows only your colors: the dark and solid ones as a color at some brightness, the
    blending ones on the path between neighbours."""

    def test_solid_looks(self):
        own = own_colors(mine())
        for fx in ("breathing", "comet", "twinkle", "string_lights"):
            for ctx in ({}, FLOW):
                for n in (1, 12, 40):
                    if fx == "string_lights" and n == 1:
                        continue            # (one bulb fades from color to color: it blends, see below)
                    frames = each_frame(fx, mine(), n=n, ctx=ctx, seconds=8)
                    for frame in frames[::7]:
                        for pixel in frame:
                            self.assertTrue(dimmed_palette_color(pixel, own), (fx, n, pixel))

    def test_blending_looks(self):
        own = own_colors(mine())
        path_open = _through(own, np.linspace(0, 1, 6000), False)
        path_loop = _through(own, np.linspace(0, 1, 6000), True)
        paths = {"rainbow": path_loop, "spectrum": path_loop, "wave": path_open, "gradient": path_open}
        for fx, path in paths.items():
            for ctx in ({}, FLOW):
                frames = each_frame(fx, mine(), n=40, ctx=ctx, seconds=6)
                self.assertLess(distance_to(frames[::3], path).max(), 4.0, (fx, bool(ctx)))

    def test_plasma_stays_on_the_path_a_little_dimmed(self):
        own = own_colors(mine())
        path = _through(own, np.linspace(0, 1, 4000), False)
        glows = [path * g for g in np.linspace(0.76, 1.0, 9)]
        frames = each_frame("plasma", mine(), n=40, seconds=10)
        near = np.min([distance_to(frames[::4], g) for g in glows], axis=0)
        self.assertLess(near.max(), 6.0)

    def test_candy_cane_blends_only_neighbours(self):
        own = np.array(own_colors(mine()), float)
        count = len(own)
        frames = each_frame("candy_cane", mine(), n=64, seconds=8)
        for pixel in frames[::5].reshape(-1, 3):
            ok = any(np.abs(pixel - (own[k] + (own[(k + 1) % count] - own[k]) * m)).max() <= 2.0
                     for k in range(count) for m in np.linspace(0, 1, 101))
            self.assertTrue(ok, pixel)

    def test_two_to_five_colors_all_work(self):
        for count in range(2, 6):
            st = mine(MINE[:count])
            for fx in PALETTE_LOOKS:
                for n in (1, 5, 30):
                    out = render(fx, 3.3, n, st)
                    self.assertEqual(out.shape, (n, 3), (fx, count, n))
                    self.assertTrue(np.isfinite(out).all())
                    self.assertTrue(((out >= 0) & (out <= 255)).all())


class Character(unittest.TestCase):
    def test_twinkle_stays_mostly_dark_with_bright_stars_in_your_colors(self):
        own = own_colors(mine())
        frames = each_frame("twinkle", mine(), n=60, seconds=30)
        level = frames.max(axis=2)
        self.assertLess(level.mean(), 0.3 * 255)
        self.assertLess(np.median(level), 0.2 * 255)
        bright = frames[level > 0.9 * 255]
        self.assertGreater(len(bright), 20)
        seen = {min(range(len(own)), key=lambda k: float(np.abs(p - own[k]).sum())) for p in bright}
        self.assertEqual(seen, set(range(len(own))))          # (every one of your colors twinkles)

    def test_breathing_goes_through_each_color_in_turn(self):
        own = own_colors(mine())
        st = mine(speed=50)
        period = 1 / (rate(50) * 0.5)
        for breath in range(2 * len(own)):
            peak = render("breathing", (breath + 0.5) * period, 1, st)[0]
            self.assertLessEqual(np.abs(peak - np.array(own[breath % len(own)], float)).max(), 1.0, breath)

    def test_breathing_two_colors_alternate_as_before(self):
        st = mine(["#ff0000", "#0000ff"], speed=50)
        period = 1 / (rate(50) * 0.5)
        a, b = (render("breathing", (k + 0.5) * period, 1, st)[0] for k in (0, 1))
        self.assertGreater(a[0], 200)
        self.assertGreater(b[2], 200)

    def test_gradient_goes_through_the_colors_in_order(self):
        own = own_colors(mine())
        n = 33                                                # (the stops fall on LEDs 0, 8, 16, 24, 32)
        out = render("gradient", 0.0, n, mine())
        for k, at in enumerate(range(0, n, 8)):
            self.assertLessEqual(np.abs(out[at] - np.array(own[k], float)).max(), 3.0, k)
        for k, at in enumerate(range(4, n, 8)):               # (halfway between two stops: a blend of those two)
            want = blend(own[k], own[k + 1], [0.5])[0]
            self.assertLessEqual(np.abs(out[at] - want).max(), 3.0, k)

    def test_gradient_blends_in_oklch_like_two_colors_do(self):
        out = render("gradient", 0.0, 21, mine(["#ff0000", "#0000ff"]))
        want = blend(own_colors(mine(["#ff0000", "#0000ff"]))[0], own_colors(mine(["#ff0000", "#0000ff"]))[1],
                     [i / 20 for i in range(21)])
        self.assertLessEqual(np.abs(out - want).max(), 1.0)

    def test_gradient_with_flow_gives_a_light_its_part_of_the_whole(self):
        own = own_colors(mine())
        ctx = {"flow": True, "span": (0.8, 1.0, "front")}
        out = render("gradient", 0.0, 1, mine(), ctx)[0]
        want = blend(own[3], own[4], [0.6])[0]       # (a light at 0.9 of the stage: 60 % of the way from the fourth color to the fifth)
        self.assertLessEqual(np.abs(out - want).max(), 3.0)

    def test_a_still_gradient_is_worked_out_once(self):
        mem = {}
        st = mine()
        first = EFFECTS["gradient"].render(0.0, 30, st, mem, {})
        self.assertIs(EFFECTS["gradient"].render(5.0, 30, st, mem, {}), first)
        changed = EFFECTS["gradient"].render(5.0, 30, st.patched({"my_colors": MINE[:3]}), mem, {})
        self.assertIsNot(changed, first)

    def test_comet_head_takes_one_color_per_pass(self):
        own = own_colors(mine())
        n = 20
        st = mine(speed=50)
        step = 1 / (rate(50) * 0.5)                           # a pass takes this long
        for k in range(2 * len(own)):
            out = render("comet", (k + 0.5) * step, n, st)
            head = out[n // 2]
            self.assertLessEqual(np.abs(head - np.array(own[k % len(own)], float)).max(), 1.0, k)
            tail = out[n // 2 - 3]                           # (behind the head: the same color, dimmer)
            self.assertTrue(proportion_ok(tail, own[k % len(own)]))
            self.assertLess(tail.max(), head.max())

    def test_rainbow_flows_through_your_colors_and_comes_round(self):
        own = own_colors(mine())
        period = 1 / (rate(50) * 0.5)
        a = render("rainbow", 1.7, 30, mine())
        b = render("rainbow", 1.7 + period, 30, mine())
        self.assertLessEqual(np.abs(a - b).max(), 1.0)        # (round once and it is the same picture)
        frames = each_frame("rainbow", mine(), n=30, seconds=12)
        for c in own:
            self.assertLess(distance_to(frames.reshape(-1, 3)[::5], [c]).min(), 12.0)

    def test_rainbow_without_colors_is_still_the_rainbow(self):
        out = render("rainbow", 2.0, 10, LightState())
        self.assertGreater(len({tuple(p) for p in out}), 8)
        self.assertGreater(out.max(axis=1).min(), 250)        # (full colors)

    def test_spectrum_cycles_through_each_color_and_flow_staggers(self):
        own = own_colors(mine())
        frames = each_frame("spectrum", mine(), n=4, seconds=40, fps=5)
        for frame in frames[:3]:
            self.assertEqual(len({tuple(p) for p in frame}), 1)        # (one color over the whole light)
        for c in own:
            self.assertLess(distance_to(frames[:, 0], [c]).min(), 12.0)
        out = render("spectrum", 4.0, 8, mine(), FLOW)
        self.assertGreater(len({tuple(p) for p in out}), 4)            # (with Flow each light a step behind)

    def test_wave_swings_between_first_and_last(self):
        own = own_colors(mine())
        frames = each_frame("wave", mine(), n=60, seconds=6)
        flat = frames.reshape(-1, 3)
        self.assertLess(distance_to(flat[::3], [own[0]]).min(), 8.0)
        self.assertLess(distance_to(flat[::3], [own[-1]]).min(), 8.0)

    def test_string_lights_bulbs_take_your_colors_in_turn(self):
        own = own_colors(mine())
        out = render("string_lights", 1.0, 60, mine())        # (6 LEDs a bulb, the lit part first in each)
        for bulb in range(10):
            pixel = out[bulb * 6 + 2]
            self.assertTrue(proportion_ok(pixel, own[bulb % len(own)]), (bulb, pixel))
            self.assertGreater(pixel.max(), 100)
        self.assertLess(out[5].max(), 5)                       # (a dark gap between the bulbs)

    def test_a_string_light_bulb_fades_through_the_colors(self):
        own = own_colors(mine())
        frames = each_frame("string_lights", mine(), n=1, seconds=60, fps=5)
        for c in own:
            self.assertLess(distance_to(frames[:, 0], [c]).min(), 20.0)

    def test_candy_cane_stripes_follow_your_order(self):
        own = np.array(own_colors(mine()), float)
        count = len(own)
        out = render("candy_cane", 0.0, 96, mine())
        cores = [int(np.argmin(np.abs(p - own).sum(axis=1))) for p in out if np.abs(p - own).sum(axis=1).min() <= 3]   # (the middle of each stripe, not its soft edge)
        runs = [k for i, k in enumerate(cores) if i == 0 or k != cores[i - 1]]
        self.assertGreaterEqual(len(runs), count)
        for a, b in zip(runs, runs[1:]):
            self.assertEqual(b, (a + 1) % count)

    def test_candy_cane_with_your_colors_is_not_red_and_white(self):
        out = render("candy_cane", 0.0, 64, mine(["#00cc44", "#ffffff"]))
        self.assertGreater(out[:, 1].max(), 180)
        self.assertLess(out[:, 0].min(), 40)

    def test_plasma_uses_all_of_your_colors_over_time(self):
        own = own_colors(mine())
        frames = each_frame("plasma", mine(), n=60, seconds=60, fps=4).reshape(-1, 3)
        for c in (own[0], own[-1]):
            self.assertLess(distance_to(frames[::2], [np.array(c) * g for g in (0.8, 0.9, 1.0)]).min(), 40.0)


class Unchanged(unittest.TestCase):
    def test_an_empty_palette_is_exactly_todays_frames(self):
        for fx in PALETTE_LOOKS:
            for ctx in ({}, FLOW):
                for n in (1, 9, 30):
                    plain = LightState().patched({"mode": "effect", "color": "#ff8800", "color2": "#0088ff"})
                    empty = plain.patched({"my_colors": []})
                    for t in (0.0, 0.7, 5.3):
                        a = EFFECTS[fx].render(t, n, plain, {"seed": 7}, ctx)
                        b = EFFECTS[fx].render(t, n, empty, {"seed": 7}, ctx)
                        self.assertEqual(a, b, (fx, n, t))

    def test_one_color_is_not_a_palette(self):
        plain = LightState().patched({"color": "#ff8800", "color2": "#0088ff"})
        one = LightState.from_dict({**plain.to_dict(), "my_colors": ["#00ff00"]})
        for fx in PALETTE_LOOKS:
            self.assertEqual(EFFECTS[fx].render(1.3, 12, plain, {"seed": 7}, {}), EFFECTS[fx].render(1.3, 12, one, {"seed": 7}, {}), fx)

    def test_the_two_color_looks_still_use_color_and_color2(self):
        st = LightState().patched({"color": "#ff0000", "color2": "#0000ff"})
        out = render("wave", 0.0, 40, st)
        self.assertGreater(out[:, 0].max(), 240)
        self.assertGreater(out[:, 2].max(), 240)
        mid = np.array(EFFECTS["gradient"].render(0.0, 3, st, {}, {}), float)
        self.assertEqual(tuple(mid[0]), (255, 0, 0))
        self.assertEqual(tuple(mid[2]), (0, 0, 255))

    def test_looks_without_palette_support_ignore_it(self):
        for fx in PLAIN_LOOKS:
            plain = LightState().patched({"mode": "effect"})
            theirs = plain.patched({"my_colors": MINE})
            self.assertNotIn("palette", EFFECTS[fx].uses, fx)
            for t in (0.0, 2.5):
                a = EFFECTS[fx].render(t, 20, plain, {"seed": 7}, {})
                b = EFFECTS[fx].render(t, 20, theirs, {"seed": 7}, {})
                self.assertEqual(a, b, fx)

    def test_which_looks_take_a_palette(self):
        took = {fx for fx, e in EFFECTS.items() if "palette" in e.uses}
        self.assertEqual(took, set(PALETTE_LOOKS))
        for fx in PALETTE_LOOKS:
            self.assertIn("speed" if fx not in ("gradient",) else "color", EFFECTS[fx].uses)
        self.assertIn("palette", EFFECTS["wave"].describe()["uses"])


class FakeLight(Device):
    def __init__(self, dev_id):
        super().__init__(dev_id, dev_id)
        self.online = True

    def apply(self, state):
        pass


class SavedAndApplied(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        self.m._register(FakeLight("desk"))
        self.m._register(FakeLight("shelf"))
        self.api = api_module.Api(SimpleNamespace(manager=self.m))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_the_light_keeps_its_colors_in_the_saved_config(self):
        self.m.update(["desk"], {"mode": "effect", "effect": "wave", "my_colors": MINE[:3]})
        self.assertEqual(self.m.config["states"]["desk"]["my_colors"], MINE[:3])
        self.assertEqual(LightState.from_dict(self.m.config["states"]["desk"]).my_colors, MINE[:3])
        self.assertEqual(self.m.states["shelf"].my_colors, [])

    def test_a_preset_saves_and_brings_back_the_colors(self):
        self.m.update(None, {"mode": "effect", "effect": "twinkle", "my_colors": MINE[:4]})
        self.m.save_preset("Party")
        saved = next(p for p in self.m.config["presets"] if p["name"] == "Party")
        self.assertEqual(saved["states"]["desk"]["my_colors"], MINE[:4])
        self.m.update(None, {"mode": "color", "color": "#112233", "my_colors": []})
        self.assertEqual(self.m.states["desk"].my_colors, [])
        self.m.apply_preset("Party")
        for dev in ("desk", "shelf"):
            self.assertEqual(self.m.states[dev].my_colors, MINE[:4])
            self.assertEqual(self.m.states[dev].effect, "twinkle")

    def test_a_preset_from_before_brings_the_looks_own_colors(self):
        self.m.update(None, {"mode": "effect", "effect": "wave", "my_colors": MINE[:3]})
        old = {k: v for k, v in LightState().patched({"mode": "effect", "effect": "comet"}).to_dict().items() if k != "my_colors"}
        self.m.config.data["presets"].append({"name": "Old", "states": {"desk": old, "shelf": old}})
        self.m.apply_preset("Old")
        self.assertEqual(self.m.states["desk"].effect, "comet")
        self.assertEqual(self.m.states["desk"].my_colors, [])

    def test_a_built_in_preset_does_not_keep_the_colors_from_before(self):
        self.m.update(None, {"my_colors": MINE[:3]})
        name = next(p["name"] for p in self.m.config["presets"] if "states" not in p and p.get("all", {}).get("mode") == "effect")
        self.m.apply_preset(name)
        self.assertEqual(self.m.states["desk"].my_colors, [])

    def test_switching_a_preset_that_only_turns_lights_off_keeps_them(self):
        self.m.update(None, {"mode": "effect", "effect": "wave", "my_colors": MINE[:3]})
        self.m.config.data["presets"].append({"name": "Dark", "states": {"desk": {"on": False}, "shelf": {"on": False}}})
        self.m.apply_preset("Dark")
        self.assertEqual(self.m.states["desk"].my_colors, MINE[:3])

    def test_the_api_takes_none_or_two_to_five_colors(self):
        self.assertTrue(self.api.update(["desk"], {"my_colors": MINE[:2]})["ok"])
        self.assertEqual(self.m.states["desk"].my_colors, MINE[:2])
        self.assertTrue(self.api.update(["desk"], {"my_colors": MINE})["ok"])
        self.assertTrue(self.api.update(["desk"], {"my_colors": ["#FF0000", "#00FF00"]})["ok"])
        self.assertEqual(self.m.states["desk"].my_colors, ["#ff0000", "#00ff00"])
        self.assertTrue(self.api.update(["desk"], {"my_colors": []})["ok"])
        self.assertEqual(self.m.states["desk"].my_colors, [])

    def test_the_api_refuses_the_rest_and_changes_nothing(self):
        self.api.update(["desk"], {"my_colors": MINE[:3]})
        for bad in (["#ff0000"], MINE + ["#000000"], ["red", "blue"], ["#ff000", "#00ff00"], "#ff0000", 5,
                    ["#ff0000", "#ff0000"], [["#ff0000"], ["#00ff00"]]):
            r = self.api.update(["desk"], {"my_colors": bad, "speed": 99})
            self.assertFalse(r["ok"], bad)
            self.assertTrue(r["error"], bad)
            self.assertEqual(self.m.states["desk"].my_colors, MINE[:3], bad)
            self.assertNotEqual(self.m.states["desk"].speed, 99, bad)


if __name__ == "__main__":
    unittest.main()
