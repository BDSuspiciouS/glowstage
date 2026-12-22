"""The welcome tour: three steps in which you do things (your lights, where they are, a first look).

Runs the real code in node (tests/tour_runner.js) and reads the source for the links under "More to discover": each
points at a target showNew knows and a Setup section that exists.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage import whatsnew
from glowstage.config import DEFAULT_PRESETS

TESTS = Path(__file__).resolve().parent
UI = TESTS.parent / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")


def run(case):
    r = subprocess.run([shutil.which("node"), str(TESTS / "tour_runner.js")], input=json.dumps(case),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def block(name):
    body = SETUP[SETUP.index("const %s = [" % name):]
    return body[:body.index("];\n") + 2]


def more_items():
    return re.findall(r'\["([^"]+)", "([^"]+)"\]', block("WIZ_MORE"))


class Links(unittest.TestCase):
    def test_three_steps(self):
        steps = re.search(r"const WIZ_STEPS = \[(.*?)\];", SETUP).group(1)
        self.assertEqual(steps, '"Your lights", "Where they are", "First look"')

    def test_at_most_five_short_plain_links(self):
        items = more_items()
        self.assertTrue(1 <= len(items) <= 5)
        self.assertEqual(len({where for where, _ in items}), len(items))
        for _, title in items:
            self.assertLessEqual(len(title.split()), 5, title)
            self.assertNotIn("!", title)
            self.assertEqual(title, title[0].upper() + title[1:])
            self.assertNotRegex(title, r"\b(colour|favourite|grey)\b")      # US spelling

    def test_links_point_at_real_places(self):
        for where, _ in more_items():
            self.assertTrue(where in whatsnew.GOES or where == "pulse", where)
            if where.startswith("setup:"):
                self.assertIn(f'id: "set-{where[6:]}"', SETUP)
            else:
                self.assertIn(f'if (where === "{where}")', APP)

    def test_each_link_closes_the_tour_then_shows_it(self):
        self.assertIn("await finishWizard(); showNew(where);", SETUP)

    def test_the_tiles_are_presets_the_app_ships(self):
        shipped = [p["name"] for p in DEFAULT_PRESETS]
        picked = re.findall(r'"([^"]+)"', block("WIZ_PRESETS"))
        self.assertEqual(len(picked), 6)
        self.assertEqual([n for n in shipped if n in picked], picked)      # in the order of the app's own list

    def test_the_last_button_says_done(self):
        self.assertIn('step === WIZ_STEPS.length - 1 ? "Done" : "Next"', SETUP)
        self.assertIn("if (S.wiz.step >= WIZ_STEPS.length - 1) return finishWizard();", SETUP)
        self.assertIn('$("#wizard-skip").hidden = step === WIZ_STEPS.length - 1;', SETUP)
        self.assertIn('aria-labelledby="wizard-title"', (UI / "index.html").read_text(encoding="utf-8"))
        self.assertIn("$(\"#wizard-next\").focus();", SETUP)     # focus goes to the tour's button when it opens

    def test_the_mock_can_show_the_tour(self):
        mock = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("setup_done: !/[?&]tour\\b/.test(location.search)", mock)


def span(start, end, layer="front", custom=False):
    return {"start": start, "end": end, "layer": layer, "custom": custom}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Tour(unittest.TestCase):
    LIGHTS = [{"id": "keys", "kind": "qmk"}, {"id": "shelf"}, {"id": "wall", "kind": "nanoleaf"}, {"id": "bulb", "pixels": 1}]
    STAGE = {"keys": span(0.22, 0.52), "shelf": span(0.68, 0.0, custom=True), "wall": span(0, 1, "back"), "bulb": span(0, 1, "back")}

    def places(self, clicks):
        return run({"case": "places", "step": 1, "devices": self.LIGHTS, "stage": dict(self.STAGE), "clicks": clicks})

    def written(self, step):
        self.assertEqual(len(step["calls"]), 1, step)
        fn, dev, to = step["calls"][0]
        self.assertEqual(fn, "set_stage")
        return dev, None if to is None else [round(to[0], 3), round(to[1], 3), to[2]]

    def test_the_place_shown_is_the_light_s_own(self):
        self.assertEqual(self.places([])["shown"], {"keys": ["Middle"], "shelf": ["Left"], "wall": ["Back wall"], "bulb": ["Back wall"]})

    def test_the_four_places_keep_the_width_and_the_direction(self):
        r = self.places([["keys", "left"], ["keys", "right"], ["keys", "back"], ["shelf", "right"], ["shelf", "middle"],
                         ["bulb", "right"], ["wall", "middle"]])
        got = [self.written(s) for s in r["after"]]
        self.assertEqual(got, [("keys", [0, 0.3, "front"]), ("keys", [0.7, 1, "front"]), ("keys", [0, 1, "back"]),
                               ("shelf", [1, 0.32, "front"]), ("shelf", [0.84, 0.16, "front"]),
                               ("bulb", [0.93, 1, "front"]), ("wall", [0.33, 0.67, "front"])])
        self.assertEqual([s["shown"] for s in r["after"]],
                         [["Left"], ["Right"], ["Back wall"], ["Right"], ["Middle"], ["Right"], ["Middle"]])

    def test_the_chosen_place_writes_nothing_and_the_first_one_comes_back_exactly(self):
        r = self.places([["keys", "middle"], ["keys", "left"], ["keys", "middle"], ["shelf", "right"], ["shelf", "left"]])
        self.assertEqual(r["after"][0]["calls"], [])
        self.assertEqual(self.written(r["after"][2]), ("keys", None))          # (it was Glowstage's own guess: back to that)
        self.assertEqual(self.written(r["after"][4]), ("shelf", [0.68, 0, "front"]))

    def test_a_light_across_the_whole_front_can_still_go_left(self):
        r = run({"case": "places", "step": 1, "devices": [{"id": "bar"}], "stage": {"bar": span(0, 1)}, "clicks": [["bar", "left"]]})
        self.assertEqual(r["shown"], {"bar": ["Middle"]})
        self.assertEqual(self.written(r["after"][0]), ("bar", [0, 0.5, "front"]))

    def presets(self):
        return [{"name": p["name"], "effects": [], "colors": []} for p in DEFAULT_PRESETS]

    def test_a_preset_click_turns_it_on_and_the_tour_stays(self):
        r = run({"case": "preset", "step": 2, "devices": [{"id": "a"}], "presets": self.presets(), "pick": "Cozy"})
        self.assertEqual(r["tiles"], ["Rainbow", "Warm white", "Cozy", "Chill", "Cyberpunk", "Party"])
        self.assertEqual(r["calls"], [["apply_preset", "Cozy"]])
        self.assertTrue(r["open"])
        self.assertEqual(r["on"], ["Cozy"])
        self.assertEqual(r["undo"], ["Cozy is on"])          # (the same message with Undo as anywhere)
        self.assertEqual(r["focus"], "preset:Cozy")

    def test_a_deleted_preset_is_made_up_for(self):
        presets = [p for p in self.presets() if p["name"] not in ("Cozy", "Party")]
        r = run({"case": "preset", "step": 2, "devices": [{"id": "a"}], "presets": presets, "pick": "Rainbow"})
        self.assertEqual(r["tiles"], ["Rainbow", "Warm white", "Follow the sun", "Focus", "Chill", "Cyberpunk"])

    def test_nothing_is_built_again_when_nothing_changed(self):
        r = run({"case": "redraw", "devices": [{"id": "a"}, {"id": "b"}]})
        self.assertTrue(r["same"])
        self.assertEqual(r["dot"], "#00ff00")          # (painted in place)
        self.assertTrue(r["rebuilt"])                  # (a new light: the list is built again ...)
        self.assertTrue(r["focus"])                    # (... with the focus and the scroll where they were)
        self.assertEqual(r["scroll"], 40)
        self.assertEqual(r["afterNext"], ["wizard-title", 0])

    def test_without_lights_there_are_no_dead_buttons(self):
        r = run({"case": "none", "presets": self.presets(), "openrgb": {"status": "connected", "path": "x"}})
        first, places, look = r["steps"]
        self.assertEqual(first["buttons"], ["Add by address"])
        self.assertEqual(places["buttons"], [])
        self.assertEqual(look["buttons"], ["Games", "Automatic looks", "Schedules", "Phone remote"])
        for step in r["steps"]:
            self.assertNotRegex(step["text"], r"\[object|undefined|NaN|!")

    def test_lights_and_an_unpaired_bridge_show_in_their_groups(self):
        r = run({"case": "none", "devices": [{"id": "gpu", "group": "pc"}, {"id": "lamp", "paired": False, "online": False}],
                 "hubs": [{"id": "hub", "name": "Hue bridge", "kind": "hue", "paired": False}],
                 "openrgb": {"status": "offline", "path": "x", "message": "OpenRGB isn't running"}, "presets": self.presets()})
        first = r["steps"][0]
        self.assertEqual(first["buttons"], ["Find", "Pair", "Pair", "Start OpenRGB"])
        for words in ("In your PC", "In your room", "Hue bridge", "Still looking…", "No RGB in your PC? Just press Next."):
            self.assertIn(words, first["text"])
        for step in r["steps"]:
            self.assertNotRegex(step["text"], r"\[object|undefined|NaN")


if __name__ == "__main__":
    unittest.main()
