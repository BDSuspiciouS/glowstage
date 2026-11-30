import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import keys as key_table, paintkeys, presetcode
from glowstage.api import Api
from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.state import LightState, clean_paint, clean_paint_base
from tests.test_lock_keys import GX87, Keyboard, openrgb, qmk, razer

LOOK = paintkeys.EFFECT
UI = Path(__file__).parent.parent / "glowstage" / "ui"

LETTER_NAMES = [f"Key: {c}" for c in "QWERTYUIOP"] + ["Key: Escape", "Key: Left Shift", "Key: Space", "Key: Left Arrow"]


def labels(keys):
    return {k["label"]: k for k in keys}


class TheKeyMaps(unittest.TestCase):
    def check_keys(self, dev, keys):
        """What every key map must hold: whole pixels of this light, once each, and a place on the picture."""
        pixels = [k["pixel"] for k in keys]
        self.assertEqual(len(pixels), len(set(pixels)))
        for k in keys:
            self.assertTrue(0 <= k["pixel"] < dev.pixel_count, k)
            self.assertTrue(k["label"])
            self.assertTrue(k["w"] > 0 and k["h"] > 0)
            self.assertTrue(k["x"] >= 0 and k["y"] >= 0, k)
            for name in ("x", "y", "w", "h"):
                self.assertIsInstance(k[name], float)

    def test_qmk_has_every_led_of_the_layout(self):
        dev = qmk()
        keys = paintkeys.key_map(dev)
        self.check_keys(dev, keys)
        self.assertEqual({k["pixel"] for k in keys}, set(range(len(GX87))))

    def test_qmk_keys_are_named_and_where_the_led_is(self):
        dev = qmk()
        by = labels(paintkeys.key_map(dev))
        self.assertEqual(by["Esc"]["pixel"], dev.where[(6, 7)])
        self.assertEqual(by["Caps Lock"]["pixel"], dev.where[(11, 42)])
        self.assertEqual(by["Space"]["pixel"], dev.where[(84, 62)])
        self.assertEqual(by["Enter"]["pixel"], dev.where[(170, 42)])
        self.assertEqual(by["A"]["pixel"], dev.where[(28, 42)])
        self.assertGreater(by["Space"]["w"], 5)                                        # (the long key is drawn long)
        self.assertLess(by["Esc"]["y"], by["Tab"]["y"])                                # (rows go down)
        self.assertLess(by["Tab"]["x"] + by["Tab"]["w"] / 2, by["Q"]["x"] + by["Q"]["w"] / 2)
        for number in "1234567890":
            self.assertIn(number, by)

    def test_qmk_leds_that_are_no_key_are_kept_as_extra_lights(self):
        keys = paintkeys.key_map(qmk())
        extra = [k for k in keys if k["label"].startswith("Extra light")]
        self.assertTrue(extra)
        self.assertEqual(len({k["label"] for k in keys}), len(keys))                  # (no two keys share a name)

    def test_qmk_without_a_layout_has_no_keys(self):
        self.assertEqual(paintkeys.key_map(Keyboard("qmk:x", "qmk", 60)), [])

    def test_openrgb_keys_by_the_names_it_gives(self):
        dev = openrgb(LETTER_NAMES + ["Key: Number Pad 1", "LED 99"])
        keys = paintkeys.key_map(dev)
        self.check_keys(dev, keys)
        by = labels(keys)
        self.assertEqual(by["Q"]["pixel"], 0)
        self.assertEqual(by["Esc"]["pixel"], 10)
        self.assertEqual(by["Left Shift"]["pixel"], 11)
        self.assertEqual(by["Space"]["pixel"], 12)
        self.assertEqual(by["Left"]["pixel"], 13)
        self.assertEqual(len(keys), 14)                                                # (the number pad and the unnamed LED have no place: left out)
        q, w = by["Q"], by["W"]
        self.assertLess(q["x"], w["x"])
        self.assertEqual(q["y"], w["y"])
        self.assertGreater(by["Space"]["w"], by["Q"]["w"])

    def test_openrgb_places_come_from_the_key_table(self):
        by = labels(paintkeys.key_map(openrgb(LETTER_NAMES)))
        vk = ord("Q")
        self.assertAlmostEqual(by["Q"]["x"] + by["Q"]["w"] / 2, key_table.KEYS[vk][0] * key_table.WIDTH, places=2)
        self.assertAlmostEqual(by["Q"]["y"] + by["Q"]["h"] / 2, key_table.KEYS[vk][1] * key_table.HEIGHT, places=2)

    def test_openrgb_punctuation_and_forgiving_names(self):
        names = ["key: a", "KEY:S", "Key: -", "Key: Left Bracket", "Key: Forward Slash", "Key: Page Down", "Key: Left Control"]
        by = labels(paintkeys.key_map(openrgb(names)))
        self.assertEqual({k: by[k]["pixel"] for k in ("A", "S", "-", "[", "/", "Page Down", "Left Ctrl")},
                         {"A": 0, "S": 1, "-": 2, "[": 3, "/": 4, "Page Down": 5, "Left Ctrl": 6})

    def test_openrgb_with_too_few_named_keys_is_no_keyboard(self):
        self.assertEqual(paintkeys.key_map(openrgb(["Key: A", "Key: B"])), [])
        self.assertEqual(paintkeys.key_map(openrgb(["LED 1", "LED 2", "LED 3", "LED 4", "LED 5", "LED 6"])), [])

    def test_an_openrgb_zone_of_a_board_is_left_alone(self):
        self.assertEqual(paintkeys.key_map(openrgb(LETTER_NAMES, zones=["Header 1"])), [])

    def test_a_key_named_twice_is_the_first_one(self):
        dev = openrgb(["Key: Q", "Key: Q", "Key: W", "Key: E", "Key: R", "Key: T"])
        self.assertEqual(labels(paintkeys.key_map(dev))["Q"]["pixel"], 0)

    def test_razer_grid(self):
        dev = razer()
        keys = paintkeys.key_map(dev)
        self.check_keys(dev, keys)
        by = labels(keys)
        self.assertEqual(by["Caps Lock"]["pixel"], 1 * 6 + 3)           # (the same spot lockkeys.py lights)
        self.assertEqual(by["Scroll Lock"]["pixel"], 16 * 6 + 0)
        self.assertEqual(by["Esc"]["pixel"], 1 * 6 + 0)
        self.assertEqual(by["A"]["pixel"], 2 * 6 + 3)
        self.assertEqual(by["Space"]["pixel"], 7 * 6 + 5)
        self.assertGreater(len(keys), 80)
        self.assertLess(by["Esc"]["x"], by["F1"]["x"])

    def test_razer_that_is_no_keyboard_has_no_keys(self):
        self.assertEqual(paintkeys.key_map(razer(type_id="mouse")), [])
        self.assertEqual(paintkeys.key_map(razer(rows=1, cols=5)), [])

    def test_other_lights_have_none(self):
        self.assertEqual(paintkeys.key_map(Keyboard("wled:1", "wled", 60)), [])
        self.assertEqual(paintkeys.key_map(Keyboard("hue:1", "hue", 0)), [])
        self.assertFalse(paintkeys.has_keys(Keyboard("wled:1", "wled", 60)))

    def test_the_map_is_kept_until_the_light_changes(self):
        dev = qmk()
        first = paintkeys.key_map(dev)
        self.assertIs(paintkeys.key_map(dev), first)
        dev.fixture = {"geometry": list(dev.fixture["geometry"])}
        self.assertIsNot(paintkeys.key_map(dev), first)

    def test_the_groups(self):
        keys = paintkeys.key_map(qmk())
        by = {g["id"]: g for g in paintkeys.groups(keys)}
        self.assertEqual(set(by), {"letters", "numbers", "fkeys", "wasd", "arrows", "modifiers"})
        names = {k["pixel"]: k["label"] for k in keys}
        self.assertEqual(sorted(names[p] for p in by["wasd"]["pixels"]), ["A", "D", "S", "W"])
        self.assertEqual(sorted(names[p] for p in by["arrows"]["pixels"]), ["Down", "Left", "Right", "Up"])
        self.assertEqual(len(by["letters"]["pixels"]), 26)
        self.assertEqual(len(by["numbers"]["pixels"]), 10)
        self.assertEqual(len(by["fkeys"]["pixels"]), 12)
        self.assertIn("Left Shift", {names[p] for p in by["modifiers"]["pixels"]})

    def test_a_group_the_board_has_no_key_of_is_left_out(self):
        by = {g["id"] for g in paintkeys.groups(paintkeys.key_map(openrgb(LETTER_NAMES)))}
        self.assertIn("letters", by)
        self.assertNotIn("fkeys", by)

    def test_what_the_window_gets(self):
        dev = qmk()
        info = paintkeys.describe(dev)
        self.assertEqual(set(info), {"keys", "groups", "width", "height"})
        self.assertEqual(set(info["keys"][0]), {"pixel", "label", "x", "y", "w", "h"})       # (nothing internal travels)
        self.assertGreater(info["width"], 17)
        self.assertGreater(info["height"], 6)
        json.dumps(info)
        for k in info["keys"]:
            self.assertLessEqual(k["x"] + k["w"], info["width"] + 1e-6)
            self.assertLessEqual(k["y"] + k["h"], info["height"] + 1e-6)


class SavingTheColors(unittest.TestCase):
    def test_a_state_holds_them(self):
        st = LightState.from_dict({"paint": {"3": "#FF0000", "12": "#00ff00"}, "paint_base": "#222222"})
        self.assertEqual(st.paint, {"3": "#ff0000", "12": "#00ff00"})
        self.assertEqual(st.paint_base, "#222222")
        again = LightState.from_dict(json.loads(json.dumps(st.to_dict())))
        self.assertEqual((again.paint, again.paint_base), (st.paint, st.paint_base))

    def test_an_old_state_has_nothing_painted(self):
        st = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.assertEqual(st.paint, {})
        self.assertEqual(st.paint_base, "#505050")

    def test_a_patch_replaces_the_painting(self):
        st = LightState(paint={"1": "#111111"}).patched({"paint": {"2": "#222222"}, "paint_base": "#303030"})
        self.assertEqual((st.paint, st.paint_base), ({"2": "#222222"}, "#303030"))
        self.assertEqual(st.patched({"color": "#123456"}).paint, {"2": "#222222"})        # (another change leaves it)

    def test_cleaning_bad_values(self):
        self.assertEqual(clean_paint({"1": "red", "2": "#12345", "x": "#ffffff", "-4": "#ffffff", "5": "#ABCDEF", 7: "#010203",
                                      "5000": "#ffffff", "1.5": "#ffffff", None: "#ffffff", "9": None}),
                         {"5": "#abcdef", "7": "#010203"})
        for bad in (None, "text", 5, [("1", "#ffffff")], ["#ffffff"]):
            self.assertEqual(clean_paint(bad), {})
        self.assertEqual(clean_paint({True: "#ffffff"}), {})
        self.assertEqual(list(clean_paint({"10": "#000001", "2": "#000002"})), ["2", "10"])    # (in the order of the pixels)
        self.assertEqual(clean_paint_base(" #ABCDEF "), "#abcdef")
        for bad in (None, "", "red", "#fff", 12, "#gggggg"):
            self.assertEqual(clean_paint_base(bad), "#505050")

    def test_a_damaged_setting_never_stops_a_light_loading(self):
        st = LightState.from_dict({"paint": "garbage", "paint_base": ["x"], "color": "#101010"})
        self.assertEqual((st.paint, st.paint_base, st.color), ({}, "#505050", "#101010"))

    def test_it_is_capped(self):
        many = {str(i): "#010101" for i in range(3000)}
        self.assertLessEqual(len(clean_paint(many)), 1024)


class TheLook(unittest.TestCase):
    def render(self, n=8, **state):
        st = LightState.from_dict({"mode": "effect", "effect": LOOK, **state})
        return EFFECTS[LOOK].render(0.0, n, st, {}, {})

    def test_it_is_a_look_of_the_animations(self):
        fx = EFFECTS[LOOK]
        self.assertEqual((fx.id, fx.name, fx.group), ("my_keyboard", "My keyboard", "animation"))
        self.assertEqual(fx.describe()["uses"], [])

    def test_painted_keys_and_the_base_color(self):
        out = self.render(paint={"1": "#ff0000", "4": "#00ff00"}, paint_base="#101010")
        self.assertEqual(out[1], (255, 0, 0))
        self.assertEqual(out[4], (0, 255, 0))
        self.assertEqual([c for i, c in enumerate(out) if i not in (1, 4)], [(16, 16, 16)] * 6)

    def test_nothing_painted_is_the_base_color_everywhere(self):
        self.assertEqual(self.render(), [(80, 80, 80)] * 8)
        self.assertEqual(self.render(paint_base="#0a0b0c"), [(10, 11, 12)] * 8)

    def test_exact_colors_a_dark_one_stays_dark(self):
        self.assertEqual(self.render(paint={"0": "#000000"})[0], (0, 0, 0))

    def test_a_pixel_beyond_the_light_is_ignored(self):
        out = self.render(n=4, paint={"2": "#ff0000", "40": "#00ff00"})
        self.assertEqual(len(out), 4)
        self.assertEqual(out[2], (255, 0, 0))

    def test_it_follows_a_change_at_once(self):
        mem = {}
        st = LightState.from_dict({"mode": "effect", "effect": LOOK, "paint": {"0": "#ff0000"}})
        fx = EFFECTS[LOOK]
        self.assertEqual(fx.render(0, 3, st, mem, {})[0], (255, 0, 0))
        self.assertEqual(fx.render(1, 3, st.patched({"paint": {"0": "#0000ff"}}), mem, {})[0], (0, 0, 255))
        self.assertEqual(fx.render(2, 3, st.patched({"paint": {}, "paint_base": "#070707"}), mem, {})[0], (7, 7, 7))


class OnTheKeyboard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.kb = qmk()
        self.strip = Keyboard("wled:1", "wled", 30)
        self.m._register(self.kb)
        self.m._register(self.strip)

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def frame(self, dev, now=None):
        dev.streaming = True
        self.m.engine._last.clear()
        self.m.engine._frame(time.monotonic() if now is None else now)
        return dev.frames[-1]

    def test_it_draws_on_the_keyboard_with_brightness_and_the_night_limit(self):
        esc = labels(paintkeys.key_map(self.kb))["Esc"]["pixel"]
        self.m.update(None, {"mode": "effect", "effect": LOOK, "on": True, "brightness": 50,
                             "paint": {str(esc): "#ff8000"}, "paint_base": "#404040"})
        frame = self.frame(self.kb)
        self.assertEqual(frame[esc], (128, 64, 0))
        self.assertEqual(frame[(esc + 1) % len(frame)], (32, 32, 32))
        self.kb.cap = 20
        frame = self.frame(self.kb)
        self.assertEqual(frame[esc], (51, 26, 0))

    def test_overlays_still_go_on_top(self):
        caps = labels(paintkeys.key_map(self.kb))["Caps Lock"]["pixel"]
        self.m.update(None, {"mode": "effect", "effect": LOOK, "on": True, "paint": {str(caps): "#ff0000"}})
        self.m.overlay = lambda dev, level: {caps: (1, 2, 3)} if dev.id == self.kb.id else None
        self.assertEqual(self.frame(self.kb)[caps], (1, 2, 3))

    def test_a_light_that_has_no_keys_is_not_given_the_look(self):
        self.m.update(None, {"mode": "effect", "effect": LOOK, "on": True})
        self.assertEqual(self.m.states[self.kb.id].effect, LOOK)
        self.assertNotEqual(self.m.states[self.strip.id].effect, LOOK)
        self.m.update([self.strip.id], {"mode": "effect", "effect": LOOK}, by_hand=True)
        self.assertNotEqual(self.m.states[self.strip.id].effect, LOOK)

    def test_it_is_for_the_snapshot_to_say_which_lights_have_keys(self):
        flags = {d["id"]: d["keys"] for d in self.m.snapshot()["devices"]}
        self.assertEqual(flags, {self.kb.id: True, self.strip.id: False})
        self.assertIn(LOOK, [e["id"] for e in self.m.snapshot()["effects"]])

    def test_painting_changes_only_that_light_and_is_saved(self):
        self.m.update([self.kb.id], {"mode": "effect", "effect": LOOK, "paint": {"3": "#ff0000", "bad": "#00ff00"}}, by_hand=True)
        self.assertEqual(self.m.states[self.kb.id].paint, {"3": "#ff0000"})
        self.assertEqual(self.m.config["states"][self.kb.id]["paint"], {"3": "#ff0000"})
        self.assertEqual(self.m.states[self.strip.id].paint, {})

    def test_a_preset_keeps_it(self):
        self.m.update([self.kb.id], {"mode": "effect", "effect": LOOK, "on": True, "paint": {"2": "#123456", "9": "#abcdef"},
                                     "paint_base": "#202020"}, by_hand=True)
        self.m.save_preset("Painted", [self.kb.id])
        saved = next(p for p in self.m.config["presets"] if p["name"] == "Painted")["states"][self.kb.id]
        self.assertEqual((saved["effect"], saved["paint"], saved["paint_base"]), (LOOK, {"2": "#123456", "9": "#abcdef"}, "#202020"))
        self.m.update([self.kb.id], {"mode": "color", "paint": {}, "paint_base": "#999999"}, by_hand=True)
        self.m.apply_preset("Painted")
        st = self.m.states[self.kb.id]
        self.assertEqual((st.mode, st.effect, st.paint, st.paint_base), ("effect", LOOK, {"2": "#123456", "9": "#abcdef"}, "#202020"))

    def test_a_preset_from_an_old_version_keeps_what_was_painted_for_it_no_longer_matters(self):
        self.m.config.data["presets"].append({"name": "Old", "states": {self.kb.id: {"on": True, "mode": "effect", "effect": "rainbow"}}})
        self.m.apply_preset("Old")
        st = self.m.states[self.kb.id]
        self.assertEqual((st.effect, st.paint), ("rainbow", {}))

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        got = api.paint_keys(self.kb.id)
        self.assertTrue(got["ok"])
        self.assertEqual(len(got["result"]["keys"]), len(GX87))
        self.assertFalse(api.paint_keys(self.strip.id)["ok"])
        self.assertFalse(api.paint_keys("nothing:here")["ok"])
        self.assertTrue(api.update([self.kb.id], {"mode": "effect", "effect": LOOK, "paint": {"0": "#ff00ff"}}, True)["ok"])
        self.assertEqual(self.m.states[self.kb.id].paint, {"0": "#ff00ff"})

    def test_all_three_kinds_have_a_map_to_paint(self):
        for dev in (qmk(), openrgb(LETTER_NAMES), razer()):
            self.assertTrue(paintkeys.has_keys(dev), dev.id)


class WhenSharedAsACode(unittest.TestCase):
    def test_a_code_never_carries_one_keyboards_keys(self):
        state = LightState.from_dict({"mode": "effect", "effect": LOOK, "color": "#336699", "paint": {"1": "#ff0000"}}).to_dict()
        code = presetcode.encode("Mine", {"pc": [state]})
        run = presetcode.decode(code)["groups"]["pc"][0]
        self.assertEqual((run["mode"], run["effect"], run["color"]), ("color", None, "#336699"))

    def test_a_code_that_names_the_look_shows_its_color(self):
        data = {"v": 1, "name": "x", "groups": {"pc": [{"fx": LOOK, "c": "#112233"}]}}
        import base64, zlib
        raw = base64.urlsafe_b64encode(zlib.compress(json.dumps(data).encode())).decode().rstrip("=")
        run = presetcode.decode("GLOWSTAGE1:" + raw)["groups"]["pc"][0]
        self.assertEqual((run["mode"], run["color"]), ("color", "#112233"))


class TheWindow(unittest.TestCase):
    def test_the_files(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        index = (UI / "index.html").read_text(encoding="utf-8")
        mock = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn('callRaw("paint_keys", id)', app)
        self.assertIn('id="fx-paint"', index)
        self.assertIn("paint_keys", mock)
        self.assertIn('"my_keyboard"', mock)

    def test_keys_are_buttons_named_by_their_label(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        start = app.index("async function openPaintKeys")
        body = app[start:app.index("/* Weather outside", start)]
        self.assertIn('h("button", { class: "paint-key"', body)
        self.assertIn('"aria-label": k.label', body)
        for key in ("ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown"):
            self.assertIn(key, body)
        css = (UI / "style.css").read_text(encoding="utf-8")
        self.assertIn(".paint-key:focus-visible", css)


if __name__ == "__main__":
    unittest.main()
