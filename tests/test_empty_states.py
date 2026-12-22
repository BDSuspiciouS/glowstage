"""The window for a first start and for the empty and error states: no lights, every light offline, no presets.
Counts that read right at zero and one, controls that say why they do nothing instead of doing nothing, an empty
list that says what to do, and a tour that doesn't point at what isn't there. The code is cut out of
glowstage/ui/*.js and run with Node (tests/empty_states_runner.js); the mock flags are read from mock.js."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "empty_states_runner.js"


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Words(unittest.TestCase):
    def setUp(self):
        self.r = run({
            "case": "words",
            "counts": [[0, 0, 0, False], [1, 1, 0, False], [0, 1, 0, False], [2, 3, 1, True]],
            "shows": [[0, 0, 0, 0], [0, 0, 0, 2], [0, 0, 2, 2], [0, 1, 0, 1], [0, 3, 0, 3], [0, 2, 1, 3], [1, 1, 0, 1],
                      [3, 3, 0, 3], [6, 0, 0, 9, 0]],
            "presetCounts": [0, 1, 38],
            "openrgb": [{"path": ""}, {"path": "C:\\OpenRGB.exe"}, None],
        })

    def test_the_count_under_your_lights(self):
        self.assertEqual(self.r["count"], ["", "1 of 1 light on", "0 of 1 light on", "2 of 3 lights on · 1 left alone · light show running"])

    def test_one_light_is_not_lights(self):
        self.assertEqual(self.r["lights"], ["0 lights", "1 light", "2 lights"])

    def test_the_line_under_light_show(self):
        self.assertEqual(self.r["show"], [
            "No lights yet", "No light is answering right now", "Every light sits the show out", "Uses your light",
            "Uses all 3 lights", "Uses 2 lights, 1 sits it out", "Running on 1 of 1 light", "Running on 3 of 3 lights",
            "Set to run, but no light is answering right now"])

    def test_the_link_above_the_presets(self):
        self.assertEqual(self.r["presets"], ["Save your first preset", "All 1 preset", "All 38 presets"])

    def test_the_empty_home_says_what_is_missing_and_what_to_do(self):
        without, with_exe, unknown = self.r["emptyText"]
        self.assertTrue(without["pc"] and unknown["pc"])
        self.assertFalse(with_exe["pc"])
        self.assertIn("OpenRGB", without["text"])
        self.assertNotIn("OpenRGB", with_exe["text"])
        for t in (without, with_exe):
            self.assertIn("on the same Wi-Fi or network", t["text"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class NoLights(unittest.TestCase):
    def test_controls_say_why_and_ask_the_app_for_nothing(self):
        r = run({"case": "noLightsControls"})
        self.assertEqual(r["calls"], [])           # no update, no preset, no show sent to an app with nothing to light
        self.assertEqual(r["modals"], [])          # and no empty "Save as preset" window with no lights to pick
        self.assertEqual(len(r["toasts"]), 4)
        for t in r["toasts"]:
            self.assertFalse(t["bad"])
            self.assertIn("Find lights in Setup", t["text"])
            self.assertEqual(t["action"], ["Setup"])    # one button to the place that helps
        self.assertNotIn("left alone", " ".join(t["text"] for t in r["toasts"]))   # ("Every light is left alone" was the old answer to All on)

    def test_the_tour_leaves_out_what_changes_lights(self):
        r = run({"case": "wizard"})
        self.assertNotIn("pulse", r["without"])          # (it would open a panel with nothing to change)
        self.assertIn("pulse", r["withLights"])
        self.assertEqual(len(r["withLights"]), len(r["without"]) + 1)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class LightShowStart(unittest.TestCase):
    def test_every_light_sits_it_out_starts_nothing(self):
        # (an empty list of lights means every light to the app: it would start the show on the ones left out)
        r = run({"case": "showStart", "devices": [["a", True, True, None], ["b", True, True, None]], "excluded": ["a", "b"]})
        self.assertEqual(r["calls"], [])
        self.assertEqual(r["toasts"], ["Every light sits this show out. Press Choose next to Lights in the show to bring some back."])

    def test_no_light_answering_starts_nothing(self):
        r = run({"case": "showStart", "devices": [["a", False, True, None]], "excluded": []})
        self.assertEqual(r["calls"], [])
        self.assertEqual(r["toasts"], ["No light is answering right now, so the show has nothing to run on."])

    def test_it_starts_on_the_lights_that_join(self):
        r = run({"case": "showStart", "devices": [["a", True, True, None], ["b", True, True, None], ["c", False, True, None]],
                 "excluded": ["b"]})
        self.assertEqual(r["toasts"], [])
        self.assertEqual(r["calls"], [["send", ["a"], "effect"]])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AllOffline(unittest.TestCase):
    def test_all_on_says_nothing_lit_up(self):
        r = run({"case": "allOffline"})
        self.assertEqual(r["calls"], ["applyNow"])      # still sent: the lights take it when they come back
        self.assertEqual(len(r["toasts"]), 1)
        self.assertIn("No light is answering right now", r["toasts"][0])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class EmptyLists(unittest.TestCase):
    def test_no_presets_offers_the_first_one(self):
        r = run({"case": "presetPage", "presets": []})
        self.assertIn("No presets yet", r["text"])
        self.assertEqual(r["buttons"], ["Save your first preset"])

    def test_presets_are_listed_as_before(self):
        r = run({"case": "presetPage", "presets": [{"name": "Warm white"}]})
        self.assertNotIn("No presets yet", r["text"])
        self.assertIn("Warm white", r["text"])

    def test_setup_says_what_to_check_when_no_light_is_found(self):
        r = run({"case": "setupSections", "devices": [], "openrgb": {"status": "connected", "path": "x", "autoLaunch": True}})
        self.assertIn("same Wi-Fi or network", r["lights"])
        self.assertIn("Find new lights", r["lights"])
        self.assertIn("no PC devices found yet", r["pc"])
        self.assertNotIn("0 PC devices", r["pc"])


class Preview(unittest.TestCase):
    """The flags that show these states in a browser are written down at the top of mock.js and the page has what they need."""

    def test_the_flags_are_explained_at_the_top(self):
        top = (UI / "mock.js").read_text(encoding="utf-8").split("(() => {", 1)[0]
        for flag in ("?fresh", "?nolights", "?alloffline", "?nopresets"):
            self.assertIn(flag, top)

    def test_the_empty_states_have_their_buttons_and_text(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        for needed in ('id="home-pc"', 'id="plot-pc"', 'id="home-actions"', 'id="home-presets-head"'):
            self.assertIn(needed, html)
        self.assertEqual(html.count('class="empty-text"'), 2)

    def test_openrgb_not_found_does_not_point_at_a_setting_that_is_not_there(self):
        src = (ROOT / "glowstage" / "devices" / "openrgb_dev.py").read_text(encoding="utf-8")
        self.assertNotIn("Set its path in Settings", src)


if __name__ == "__main__":
    unittest.main()
