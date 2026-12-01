"""Same as another light: a light that shows, live, what another light shows. Fake lights and a clock the test
sets, so a frame is a frame: a plain color followed, a moving look followed a frame later, lights of other
lengths, brightness and off, circles refused and survived, a light that is offline or removed, overlays that are
not copied, the ceilings of the follower only, and what the window and the app say about it.

Nothing real is touched: a temp settings file, fake lights, no OpenRGB, Razer, SteelSeries or network search."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import follow, remote
from glowstage.api import Api
from glowstage.colors import hex_to_rgb
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.state import LightState

UI = Path(__file__).parent.parent / "glowstage" / "ui"
START = 5000.0
STEP = 0.05          # (seconds between two frames: each light is due every time)


class Lamp(Device):
    """A light that records the frames it is sent."""

    def __init__(self, dev_id, pixels, name=None):
        super().__init__(dev_id, name or dev_id)
        self.pixel_count, self.online, self.streaming = pixels, True, True
        self.frames = []

    def apply(self, state):
        pass

    def send_frame(self, colors):
        self.frames.append(list(colors))


PAINT = {str(i): c for i, c in enumerate(["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "#ffffff", "#800000", "#008000", "#000080"])}


class Rig(unittest.TestCase):
    """A keyboard of ten keys (the light that is followed) and a lamp of one bulb (the one that follows)."""

    first = ("kb", "lamp")      # the order the lights are drawn in (registered in)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.lights = {}
        for i in self.first:
            self.add(i, 10 if i == "kb" else 1)
        self.k = 0
        self.show("kb", mode="effect", effect="spectrum", speed=100)      # (the whole keyboard goes round the colors: its average moves too)
        self.show("lamp", mode="effect", effect="follow", follow="kb")

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def add(self, dev_id, pixels):
        dev = Lamp(dev_id, pixels, dev_id.capitalize())
        self.lights[dev_id] = dev
        self.m._register(dev)
        dev.streaming = True
        self.m.states[dev_id] = LightState()
        return dev

    def show(self, dev_id, **fields):
        self.m.states[dev_id] = self.m.states[dev_id].patched({"on": True, **fields})

    def tick(self, n=1):
        for _ in range(n):
            self.k += 1
            self.m.engine._frame(START + self.k * STEP)

    def sent(self, dev_id):
        return self.lights[dev_id].frames


class APlainColor(Rig):
    def setUp(self):
        super().setUp()
        self.show("kb", mode="color", color="#336699")

    def test_the_lamp_takes_the_color(self):
        self.tick(3)
        self.assertEqual(self.sent("lamp")[-1], [(51, 102, 153)])
        self.assertEqual(self.sent("kb"), [])        # (a plain color is not streamed: the keyboard shows it itself)

    def test_a_color_changed_by_hand_reaches_the_lamp_at_once(self):
        self.tick(2)
        self.show("kb", color="#ff8800")
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [(255, 136, 0)])      # (a plain color is read from the state, not a frame behind)

    def test_a_bulb_that_is_not_in_an_effect_is_followed_too(self):
        self.show("kb", mode="color", color="#102030", brightness=50)
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [(8, 16, 24)])      # (its brightness comes with it)

    def test_a_builtin_effect_of_the_light_is_its_main_color(self):
        self.show("kb", mode="native", native="12", color="#abcdef")
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [hex_to_rgb("#abcdef")])


class AMovingLook(Rig):
    def check(self):
        self.tick(8)
        kb, lamp = self.sent("kb"), self.sent("lamp")
        self.assertEqual(len(kb), len(lamp))
        self.assertNotEqual(kb[3], kb[4])                  # (it does move)
        for k in range(1, len(kb)):
            # one frame later: what the lamp shows now is the average of what the keyboard showed in the frame before
            self.assertEqual(lamp[k], follow.fit(kb[k - 1], 1), k)

    def test_one_frame_behind(self):
        self.check()

    def test_the_first_frame_is_the_plain_color_not_a_crash(self):
        self.tick(1)
        self.assertEqual(len(self.sent("lamp")[0]), 1)       # (no frame yet: the color of the light until there is one)

    def test_a_look_that_changes_is_not_followed_in_its_old_frames(self):
        self.tick(3)
        self.show("kb", mode="effect", effect="gradient", color="#ff0000", color2="#ff0000")
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [(255, 0, 0)])      # (the keyboard's color: not the last frame of the rainbow)

    def test_what_a_pulse_adds_is_part_of_the_look(self):
        self.m.engine.audio.request = lambda: {}       # (no real sound: the pulse gets a quiet room)
        self.show("kb", mode="color", color="#ffffff", pulse=50)
        self.tick(4)
        self.assertEqual(self.sent("lamp")[-1], follow.fit(self.sent("kb")[-2], 1))      # (a plain color that pulses is streamed as a look of its own)


class AMovingLookDrawnLast(AMovingLook):
    first = ("lamp", "kb")        # (the follower is drawn before the light it follows: still one frame behind, not none)

    def test_the_same_one_frame_behind(self):
        self.check()


class FitToTheLight(unittest.TestCase):
    RED, BLUE = (255, 0, 0), (0, 0, 255)

    def test_a_bulb_takes_the_average_of_the_frame(self):
        self.assertEqual(follow.fit([self.RED, self.BLUE, self.RED, self.BLUE], 1), [(128, 0, 128)])
        self.assertEqual(follow.fit([(10, 20, 30)] * 7, 1), [(10, 20, 30)])

    def test_one_color_fills_the_light(self):
        self.assertEqual(follow.fit([(1, 2, 3)], 4), [(1, 2, 3)] * 4)

    def test_the_same_length_is_the_same_frame(self):
        frame = [(1, 2, 3), (40, 50, 60), (7, 8, 9)]
        self.assertEqual(follow.fit(frame, 3), frame)

    def test_a_longer_light_is_a_stretched_frame_with_no_steps(self):
        out = follow.fit([self.RED, self.BLUE], 8)
        self.assertEqual(len(out), 8)
        self.assertEqual(out[0], self.RED)
        self.assertEqual(out[-1], self.BLUE)
        reds = [c[0] for c in out]
        self.assertEqual(reds, sorted(reds, reverse=True))       # (red fades out evenly along it)
        self.assertEqual(len(set(out)), 6)         # (the two ends hold the ends of the source, between them an even blend)

    def test_a_shorter_light_is_a_squeezed_frame_by_averages(self):
        frame = [(0, 0, 0), (100, 0, 0), (200, 0, 0), (50, 0, 0)]
        self.assertEqual(follow.fit(frame, 2), [(50, 0, 0), (125, 0, 0)])
        three = follow.fit([(0, 0, 0), (60, 0, 0), (120, 0, 0)], 2)       # (three into two: the middle key is shared by both)
        self.assertEqual(three, [(20, 0, 0), (100, 0, 0)])

    def test_no_color_is_lost_for_a_whole_frame(self):
        total = lambda frame: sum(c[0] for c in frame)       # noqa: E731
        frame = [(i * 9, 0, 0) for i in range(30)]
        for n in (1, 4, 7, 10, 29):
            self.assertAlmostEqual(total(follow.fit(frame, n)) / n, total(frame) / 30, delta=1.0)

    def test_nothing_to_show_is_the_calm_color(self):
        self.assertEqual(follow.fit([], 3), [follow.CALM] * 3)
        self.assertEqual(follow.fit([self.RED], 0), [])


class LightsOfOtherLengths(Rig):
    first = ("kb", "strip", "lamp")

    def setUp(self):
        super().setUp()
        self.add("strip", 25)
        self.m.states["strip"] = LightState()
        self.show("strip", mode="effect", effect="follow", follow="kb")
        self.show("kb", mode="effect", effect="my_keyboard", paint=PAINT, paint_base="#000000")

    def test_each_light_has_the_frame_the_size_it_needs(self):
        self.tick(3)
        kb = self.sent("kb")[-2]
        strip, lamp = self.sent("strip")[-1], self.sent("lamp")[-1]
        self.assertEqual(len(strip), 25)
        self.assertEqual(strip, follow.fit(kb, 25))
        self.assertEqual(strip[0], hex_to_rgb("#ff0000"))
        self.assertEqual(strip[-1], hex_to_rgb("#000080"))
        self.assertEqual(lamp, follow.fit(kb, 1))
        self.assertEqual(len(lamp), 1)

    def test_a_bulb_followed_by_a_strip(self):
        self.show("kb", mode="color", color="#00ff80")
        self.tick(2)
        self.assertEqual(set(self.sent("strip")[-1]), {(0, 255, 128)})


class BrightnessAndOff(Rig):
    def setUp(self):
        super().setUp()
        self.show("kb", mode="color", color="#c8c8c8")

    def test_its_brightness_comes_with_it(self):
        self.show("kb", brightness=50)
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [(100, 100, 100)])

    def test_and_the_lamps_own_brightness_is_on_top(self):
        self.show("kb", brightness=50)
        self.show("lamp", brightness=50)
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [(50, 50, 50)])

    def test_off_is_off_not_a_dim_look(self):
        self.show("kb", mode="effect", effect="rainbow")
        self.tick(3)
        self.show("kb", on=False)
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [(0, 0, 0)])
        self.show("kb", on=True)
        self.tick(3)
        self.assertNotEqual(self.sent("lamp")[-1], [(0, 0, 0)])        # (and back on it comes back)

    def test_the_lamp_itself_off_is_not_drawn(self):
        self.show("lamp", on=False)
        self.tick(2)
        self.assertEqual(self.sent("lamp"), [])


class Circles(Rig):
    def setUp(self):
        super().setUp()
        self.add("desk", 3)
        self.m.states["desk"] = LightState()
        self.api = Api(SimpleNamespace(manager=self.m, config=self.m.config))

    def refused(self, ids, patch, words=""):
        before = {i: self.m.states[i].to_dict() for i in self.m.states}
        r = self.api.update(ids, patch)
        self.assertFalse(r["ok"], patch)
        self.assertIn(words, r["error"])
        self.assertEqual({i: self.m.states[i].to_dict() for i in self.m.states}, before)       # (nothing changed)
        return r["error"]

    def test_the_other_way_round_is_refused_in_plain_words(self):
        said = self.refused(["kb"], {"mode": "effect", "effect": "follow", "follow": "lamp"}, "already follows Kb")
        self.assertEqual(said, "Lamp already follows Kb, straight or through other lights. Choose another light, so they don't follow each other in a circle.")

    def test_a_longer_circle_is_refused(self):
        r = self.api.update(["desk"], {"mode": "effect", "effect": "follow", "follow": "lamp"})       # (desk > lamp > kb: a chain, fine)
        self.assertTrue(r["ok"], r)
        said = self.refused(["kb"], {"mode": "effect", "effect": "follow", "follow": "desk"}, "already follows")       # (kb > desk > lamp > kb)
        self.assertIn("Desk already follows Kb", said)

    def test_a_chain_is_fine(self):
        self.show("kb", mode="color", color="#102030")
        r = self.api.update(["desk"], {"mode": "effect", "effect": "follow", "follow": "lamp"})       # (desk > lamp > kb)
        self.assertTrue(r["ok"], r)
        self.tick(4)
        self.assertEqual(self.sent("desk")[-1], [(16, 32, 48)] * 3)       # (and it works, a frame later for each step)

    def test_a_light_cannot_follow_itself(self):
        self.refused(["lamp"], {"follow": "lamp"}, "A light can't follow itself")
        self.refused(["desk"], {"mode": "effect", "effect": "follow", "follow": "desk"}, "A light can't follow itself")

    def test_a_light_that_is_not_there_or_none_chosen(self):
        self.refused(["desk"], {"mode": "effect", "effect": "follow", "follow": "gone"}, "isn't there any more")
        self.refused(["desk"], {"mode": "effect", "effect": "follow"}, "Choose a light to follow")

    def test_the_lights_that_change_together_are_looked_at_together(self):
        # (all lights follow the keyboard: the keyboard would follow itself)
        self.refused(["kb", "desk"], {"mode": "effect", "effect": "follow", "follow": "kb"}, "can't follow itself")
        r = self.api.update(["desk", "lamp"], {"mode": "effect", "effect": "follow", "follow": "kb"})
        self.assertTrue(r["ok"], r)

    def test_a_light_that_does_not_run_the_look_does_not_count(self):
        self.show("kb", mode="color")      # (its choice is kept, but it follows nobody now)
        self.m.states["kb"] = self.m.states["kb"].patched({"follow": "lamp"})
        r = self.api.update(["desk"], {"mode": "effect", "effect": "follow", "follow": "kb"})
        self.assertTrue(r["ok"], r)

    def test_the_wrong_kind_of_value_is_a_plain_no(self):
        self.assertFalse(self.api.update(["desk"], {"follow": 7})["ok"])
        self.assertFalse(self.api.update(["desk"], {"follow": "x" * 300})["ok"])

    def test_a_circle_that_is_there_anyway_shows_the_calm_color_and_nothing_hangs(self):
        # (an old settings file, or two presets: kb > lamp > kb)
        self.show("kb", mode="effect", effect="follow", follow="lamp")
        self.show("desk", mode="effect", effect="follow", follow="kb")      # (desk follows a light that is in a circle)
        self.tick(6)
        calm = [follow.CALM]
        self.assertEqual(self.sent("lamp")[-1], calm)
        self.assertEqual(self.sent("kb")[-1], calm * 10)
        self.assertEqual(self.sent("desk")[-1], calm * 3)          # (it takes what that light shows, which is calm too)

    def test_a_light_that_follows_itself_in_an_old_file_is_calm_too(self):
        self.show("lamp", follow="lamp")
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [follow.CALM])

    def test_the_walk_always_ends(self):
        states = {"a": LightState(mode="effect", effect="follow", follow="b"), "b": LightState(mode="effect", effect="follow", follow="c"),
                  "c": LightState(mode="effect", effect="follow", follow="b")}
        self.assertFalse(follow.closes_cycle(states, "z", "a"))       # (a circle that z isn't in)
        self.assertTrue(follow.closes_cycle(states, "c", "a"))
        self.assertFalse(follow.closes_cycle({}, "a", "b"))
        self.assertFalse(follow.closes_cycle(states, "a", ""))


class WhenTheOtherLightIsAway(Rig):
    def test_offline_keeps_the_last_colors_calmly(self):
        self.tick(5)
        last = self.sent("kb")[-1]
        self.lights["kb"].online = False
        self.tick(1)
        held = self.sent("lamp")[-1]
        self.assertEqual(held, follow.fit(last, 1))
        self.tick(5)
        self.assertEqual([f for f in self.sent("lamp")[-5:]], [held] * 5)      # (still: it doesn't go on without frames)
        self.lights["kb"].online = True
        self.tick(3)
        self.assertNotEqual(self.sent("lamp")[-1], held)                      # (and moves again with it)

    def test_a_plain_color_offline_stays_its_color(self):
        self.show("kb", mode="color", color="#336699")
        self.lights["kb"].online = False
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [(51, 102, 153)])

    def test_removed_falls_back_to_the_calm_color(self):
        self.tick(3)
        del self.m.devices["kb"], self.m.states["kb"]
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [follow.CALM])
        self.assertNotIn("kb", self.m.engine._looks)
        self.assertEqual(self.m.states["lamp"].follow, "kb")           # (still the choice: the window says "(light removed)")

    def test_it_follows_again_when_the_light_comes_back(self):
        del self.m.devices["kb"]
        self.tick(1)
        self.m.devices["kb"] = self.lights["kb"]
        self.tick(4)
        self.assertEqual(self.sent("lamp")[-1], follow.fit(self.sent("kb")[-2], 1))

    def test_no_light_chosen_is_calm(self):
        self.show("lamp", follow="")
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [follow.CALM])

    def test_moving_looks_paused_on_battery_show_as_the_plain_color(self):
        self.show("kb", color="#336699")
        self.lights["kb"].plain_only = True
        self.tick(3)
        self.assertEqual(self.sent("lamp")[-1], [(51, 102, 153)])


class OverlaysAreNotCopied(Rig):
    def test_the_red_mute_key_stays_on_the_keyboard(self):
        self.show("kb", mode="effect", effect="my_keyboard", paint=PAINT, paint_base="#000000")
        self.m.overlay = lambda dev, level: {0: (9, 9, 9), 9: (1, 2, 3)} if dev.id == "kb" else None      # (Caps Lock and the muted microphone)
        self.tick(3)
        kb, lamp = self.sent("kb")[-1], self.sent("lamp")[-1]
        self.assertEqual((kb[0], kb[9]), ((9, 9, 9), (1, 2, 3)))
        expected = follow.fit([hex_to_rgb(PAINT[str(i)]) for i in range(10)], 1)          # (the painted keys as they are)
        self.assertEqual(lamp, expected)
        self.assertNotEqual(lamp, follow.fit(kb, 1))

    def test_a_light_that_is_painted_over_keeps_the_last_look(self):
        # (busy or a muted microphone paints the whole light: the engine leaves it alone, and the lamp keeps what the look was)
        self.tick(4)
        last = self.sent("kb")[-1]
        self.m.busy.painted = "kb"
        self.tick(3)
        self.assertEqual(self.sent("lamp")[-1], follow.fit(last, 1))
        self.assertEqual(len(self.sent("kb")), 4)


class CeilingsAreTheFollowers(Rig):
    def setUp(self):
        super().setUp()
        self.show("kb", mode="color", color="#c8c8c8")

    def test_the_night_limit_on_the_follower_only(self):
        self.lights["lamp"].cap = 50
        self.tick(2)
        self.assertEqual(self.sent("lamp")[-1], [(100, 100, 100)])

    def test_a_limit_on_the_followed_light_does_not_dim_the_follower(self):
        self.show("kb", mode="effect", effect="my_keyboard", paint={"0": "#c8c8c8"}, paint_base="#c8c8c8")
        self.lights["kb"].cap = 25
        self.tick(3)
        self.assertEqual(self.sent("kb")[-1][0], (50, 50, 50))           # (the keyboard is at its own limit)
        self.assertEqual(self.sent("lamp")[-1], [(200, 200, 200)])       # (the lamp has none)

    def test_and_the_follower_has_its_own(self):
        self.show("kb", mode="effect", effect="my_keyboard", paint={"0": "#c8c8c8"}, paint_base="#c8c8c8")
        self.lights["kb"].cap = 25
        self.lights["lamp"].cap = 50
        self.tick(3)
        self.assertEqual(self.sent("kb")[-1][0], (50, 50, 50))
        self.assertEqual(self.sent("lamp")[-1], [(100, 100, 100)])

    def test_the_ceilings_are_worked_out_for_each_light(self):
        night = EFFECTS[follow.EFFECT]
        self.assertEqual(night.id, "follow")
        src = (UI.parent / "engine.py").read_text(encoding="utf-8")
        self.assertIn("min(st.brightness, dev.cap)", src)           # (the one place the limit is applied: on the light that is drawn)
        self.assertLess(src.index("drawn[dev.id] ="), src.index("min(st.brightness, dev.cap)"))      # (the frame is kept before it)


class SoftenFlashes(Rig):
    def test_the_follower_is_softened_as_any_look(self):
        self.m.config["settings"]["soft_flashes"] = True
        self.show("kb", mode="color", color="#ffffff")
        self.tick(6)
        self.assertEqual(self.sent("lamp")[-1], [(255, 255, 255)])
        self.show("kb", color="#000000")
        self.tick(1)
        dark = self.sent("lamp")[-1][0]
        self.assertGreater(dark[0], 100)           # (the white dims over a fifth of a second, not at once)
        self.tick(6)
        self.assertEqual(self.sent("lamp")[-1], [(0, 0, 0)])

    def test_without_it_at_once(self):
        self.show("kb", mode="color", color="#ffffff")
        self.tick(4)
        self.show("kb", color="#000000")
        self.tick(1)
        self.assertEqual(self.sent("lamp")[-1], [(0, 0, 0)])


class TheLookItself(unittest.TestCase):
    def test_it_is_a_look_with_its_own_words(self):
        fx = EFFECTS["follow"]
        self.assertEqual((fx.id, fx.name, fx.group, fx.uses, fx.flows), ("follow", "Same as another light", "animation", (), False))
        self.assertEqual(fx.describe()["name"], "Same as another light")

    def test_with_nothing_handed_over_it_is_calm_and_still(self):
        a = EFFECTS["follow"].render(1.0, 4, LightState(), {}, {})
        b = EFFECTS["follow"].render(9.0, 4, LightState(), {}, {})
        self.assertEqual(a, [follow.CALM] * 4)
        self.assertEqual(a, b)

    def test_old_settings_have_nobody_and_damaged_ones_too(self):
        self.assertEqual(LightState.from_dict({}).follow, "")
        self.assertEqual(LightState.from_dict({"follow": 5}).follow, "")
        self.assertEqual(LightState.from_dict({"follow": " kb "}).follow, "kb")
        self.assertEqual(LightState.from_dict({"follow": "kb"}).to_dict()["follow"], "kb")

    def test_it_is_not_on_the_phone(self):
        self.assertNotIn("follow", dict(remote.LOOKS))
        src = (UI.parent / "remote.py").read_text(encoding="utf-8")
        self.assertIn("Same as another light", src)          # (and the file says why)

    def test_a_shared_preset_code_gives_it_as_a_plain_color(self):
        from glowstage import presetcode
        state = LightState().patched({"mode": "effect", "effect": "follow", "follow": "kb", "color": "#123456"}).to_dict()
        run = presetcode._run(state)
        self.assertNotIn("fx", run)
        self.assertEqual(run["c"], "#123456")

    def test_the_command_line_does_not_offer_it(self):
        from glowstage import commandline
        self.assertIsNone(commandline._effect_id("Same as another light"))
        self.assertIsNone(commandline._effect_id("follow"))
        self.assertEqual(commandline._effect_id("rainbow"), "rainbow")


class Lights(unittest.TestCase):
    """Use this look on...: the light it follows goes with the look, and a light that would follow itself gets a plain color."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        for i in ("kb", "lamp", "strip"):
            self.m._register(Lamp(i, 1))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456"})
        self.m.update(["lamp"], {"mode": "effect", "effect": "follow", "follow": "kb"})
        self.api = Api(SimpleNamespace(manager=self.m, config=self.m.config))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_the_look_goes_with_the_light_it_follows(self):
        r = self.api.use_look_on("lamp", {"kind": "lights", "ids": ["strip"]}, False)
        self.assertTrue(r["ok"], r)
        st = self.m.states["strip"]
        self.assertEqual((st.mode, st.effect, st.follow), ("effect", "follow", "kb"))
        self.assertEqual(r["result"]["near"], [])

    def test_the_light_that_is_followed_gets_its_plain_color_instead(self):
        r = self.api.use_look_on("lamp", {"kind": "lights", "ids": ["kb", "strip"]}, False)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.m.states["kb"].mode, "color")
        self.assertEqual(self.m.states["strip"].effect, "follow")
        self.assertEqual([x["name"] for x in r["result"]["near"]], ["kb"])
        self.assertIn("follow", r["result"]["near"][0]["why"])

    def test_a_look_that_follows_nobody_leaves_no_choice_behind(self):
        self.m.update(["strip"], {"mode": "effect", "effect": "rainbow"})
        self.m.states["strip"] = self.m.states["strip"].patched({"follow": "kb"})
        r = self.api.use_look_on("strip", {"kind": "lights", "ids": ["kb"]}, False)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.m.states["kb"].follow, "")


class TheWindow(unittest.TestCase):
    """The window is wired to it (read as source: it runs in the browser)."""

    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "app.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.html = (UI / "index.html").read_text(encoding="utf-8")
        cls.cmds = (UI / "commands.js").read_text(encoding="utf-8")

    def test_the_mock_has_the_look_and_refuses_circles(self):
        self.assertIn('["follow", "Same as another light", []]', self.mock)
        self.assertIn("so they don't follow each other in a circle", self.mock)
        self.assertIn("A light can't follow itself", self.mock)
        self.assertIn("Choose a light to follow", self.mock)

    def test_the_card_has_a_swatch_a_palette_and_a_preview(self):
        self.assertEqual(self.app.count("  follow: "), 4)         # (the swatch, the palette, the preview and the note)
        self.assertIn("  follow: (t, n) =>", self.app)

    def test_the_description_and_the_choice_of_light(self):
        self.assertIn('  follow: ["This light shows', self.app)
        note = self.app[self.app.index('  follow: ["This light shows'):]
        note = note[:note.index('\n')]
        for words in ("what another light shows", "not what the other light shows on top", "keeps its last colors", "calm warm white"):
            self.assertIn(words, note)
        self.assertIn('id="fx-follow-pick"', self.html)
        self.assertIn('"(light removed)"', self.app)
        self.assertIn('Choose a light', self.app)
        self.assertIn('"#fx-follow-pick"', self.app)             # (Ctrl+K lands on it)

    def test_the_choice_is_sent_and_circles_are_greyed_out(self):
        self.assertIn('sendTargets({ follow: e.target.value }, "follow")', self.app)
        self.assertIn("function followCloses(", self.app)
        self.assertIn("(already follows this light)", self.app)
        self.assertIn("disabled: circle", self.app)
        self.assertIn("function startFollow()", self.app)
        self.assertIn("e.id === FOLLOW_ID ? startFollow()", self.app)

    def test_only_for_one_light_that_has_another_to_follow(self):
        self.assertIn("card.hidden = !(ids.length === 1 && followCandidates(ids[0]).length)", self.app)
        self.assertIn("ids.length === 1", self.app[self.app.index("function renderFollowPick"):])

    def test_ctrl_k_finds_the_setting_but_a_typed_command_does_not_use_it(self):
        self.assertIn('go: "fx:follow"', self.cmds)
        self.assertIn('e.id === "follow"', self.cmds)

    def test_the_engine_hands_the_look_what_it_follows(self):
        engine = (UI.parent / "engine.py").read_text(encoding="utf-8")
        self.assertIn('ctx["followed"] = self._followed(dev, st, states) if st.effect == follow.EFFECT else None', engine)
        self.assertIn("self._looks.update(drawn)", engine)


if __name__ == "__main__":
    unittest.main()
