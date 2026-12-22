"""The tabs of a light's panel: the third one, a light's built-in effects, is only there for one light that has them.
The code is cut out of glowstage/ui/app.js and run with Node (tests/panel_tabs_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "panel_tabs_runner.js"
TWO, THREE = ["color", "effects"], ["color", "effects", "native"]


def light(dev_id, kind="wled", native=True, online=True):
    return {"id": dev_id, "name": dev_id.title(), "kind": kind, "hasNative": native, "online": online, "state": {}}


LIGHTS = [light("strip"), light("core", "openrgb", native=False), light("gone", online=False),
          light("silent", native=False, online=False), light("hue", "hue", native=False, online=False)]


def run(steps, devices=None):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"devices": devices or LIGHTS, "steps": steps}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhichSelections(unittest.TestCase):
    def tabs(self, selected):
        return run([{"select": selected}])[0]["tabs"]

    def test_only_one_light_with_its_own_effects(self):
        self.assertEqual(self.tabs(["strip"]), THREE)
        self.assertEqual(self.tabs(["core"]), TWO)
        self.assertEqual(self.tabs(["strip", "gone"]), TWO)       # several, or a group
        self.assertEqual(self.tabs(None), TWO)                    # all lights

    def test_an_offline_light_keeps_it_and_says_so(self):
        for dev in ("gone", "silent"):                            # (silent: offline, its effects were never heard)
            last = run([{"select": [dev]}, {"tab": "native"}, {"draw": True}])[-1]
            self.assertEqual(last["tabs"], THREE)
            self.assertEqual(last["empty"], f"{dev.title()} is offline")
            self.assertFalse(last["body"])
        self.assertEqual(self.tabs(["hue"]), TWO)                 # a brand without effects of its own


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheRememberedTab(unittest.TestCase):
    def test_a_light_without_it_opens_on_effects_and_the_choice_stays(self):
        r = run([{"select": ["strip"]}, {"tab": "native"}, {"select": ["core"]}, {"select": None}, {"select": ["strip"]}])
        self.assertEqual([s["tab"] for s in r[1:]], ["native", "effects", "effects", "native"])
        self.assertEqual(r[2]["panels"], ["effects"])
        self.assertEqual(r[2]["selected"], ["effects"])

    def test_opening_the_panel_again_brings_it_back(self):
        r = run([{"select": ["strip"]}, {"tab": "native"}, {"open": True}])
        self.assertEqual(r[-1]["tab"], "native")

    def test_a_tab_you_pick_replaces_it(self):
        r = run([{"select": ["strip"]}, {"tab": "native"}, {"select": ["core"]}, {"tab": "color"}, {"select": ["strip"]}])
        self.assertEqual(r[-1]["tab"], "color")

    def test_asking_for_it_where_it_is_not_falls_back(self):
        r = run([{"select": ["core"]}, {"tab": "native"}])
        self.assertEqual((r[-1]["tab"], r[-1]["panels"]), ("effects", ["effects"]))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Polls(unittest.TestCase):
    def test_the_same_data_moves_nothing(self):
        r = run([{"select": ["strip"]}, {"tab": "native"}, {"focus": "search"}, {"poll": True}, {"poll": True}])
        self.assertEqual((r[-1]["tab"], r[-1]["focus"]), ("native", "native-search"))

    def test_effects_that_arrive_do_not_pull_you_off_your_tab(self):
        r = run([{"select": ["strip"]}, {"tab": "native"}, {"select": ["core"]},
                 {"set": ["core", {"hasNative": True}]}, {"poll": True}])
        self.assertEqual((r[-1]["tabs"], r[-1]["tab"]), (THREE, "effects"))

    def test_a_tab_that_goes_away_hands_the_keyboard_to_effects(self):
        for where in ("search", "native"):
            r = run([{"select": ["silent"]}, {"tab": "native"}, {"focus": where},
                     {"set": ["silent", {"online": True}]}, {"poll": True}])
            self.assertEqual((r[-1]["tabs"], r[-1]["tab"], r[-1]["focus"]), (TWO, "effects", "tabbtn-effects"))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Keys(unittest.TestCase):
    def test_arrows_go_round_the_two_tabs(self):
        r = run([{"select": None}, {"focus": "color"}, {"key": "ArrowRight"}, {"key": "ArrowRight"}, {"key": "ArrowLeft"},
                 {"key": "Home"}, {"key": "End"}])
        self.assertEqual([s["tab"] for s in r[2:]], ["effects", "color", "effects", "color", "effects"])
        for s in r[2:]:
            self.assertEqual(s["selected"], [s["tab"]])
            self.assertEqual(s["stops"], [s["tab"]])
            self.assertEqual(s["focus"], "tabbtn-" + s["tab"])


if __name__ == "__main__":
    unittest.main()
