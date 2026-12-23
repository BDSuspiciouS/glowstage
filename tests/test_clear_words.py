"""The sidebar's dots say what they mean (Setup: what needs you, and a click lands there; Light show: it is playing), and the
Color & effects panel's tab and button say what they do ("Built-in effects", "Copy to other lights…"), also findable by the old
words in Ctrl+K. The dot's words and the click run in Node (tests/clear_words_runner.js) with a small stand-in for the page."""

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")


def run(case):
    out = subprocess.run(["node", str(Path(__file__).parent / "clear_words_runner.js")], input=json.dumps(case),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def light(name, **kw):
    return {"id": name, "name": name, "paired": True, "hidden": False, "online": True, **kw}


class SetupDot(unittest.TestCase):
    def test_nothing_needs_you(self):
        r = run({"data": {"devices": [light("Desk")]}})
        self.assertTrue(r["badgeHidden"])
        self.assertIsNone(r["need"])
        self.assertEqual(r["setupName"], "Setup")

    def test_one_light_is_named(self):
        r = run({"data": {"devices": [light("Desk"), light("Floor lamp", paired=False)]}, "buttons": ["Pair Floor lamp"]})
        self.assertFalse(r["badgeHidden"])
        self.assertEqual(r["need"], "Floor lamp isn't paired yet")
        self.assertEqual(r["badgeLabel"], "Floor lamp isn't paired yet")
        self.assertEqual(r["badgeTitle"], "Floor lamp isn't paired yet")
        self.assertEqual(r["setupName"], "Setup, Floor lamp isn't paired yet")

    def test_several_lights_are_counted_and_a_hidden_one_is_not(self):
        r = run({"data": {"devices": [light("A", paired=False), light("B", paired=False), light("C", paired=False, hidden=True)]}})
        self.assertEqual(r["need"], "A and B need pairing")         # (two: by name)
        r = run({"data": {"devices": [light("A", paired=False), light("B", paired=False), light("D", paired=False)]}})
        self.assertEqual(r["need"], "3 lights need pairing")

    def test_a_hub(self):
        r = run({"data": {"hubs": [{"id": "h", "kind": "hue", "name": "Hue bridge", "paired": False}]}, "buttons": ["Pair Hue bridge"]})
        self.assertEqual(r["need"], "Hue bridge isn't paired yet")
        self.assertEqual(r["landed"][0]["label"], "Pair Hue bridge")

    def test_a_light_and_a_hub(self):
        r = run({"data": {"devices": [light("A", paired=False)], "hubs": [{"id": "h", "kind": "hue", "paired": False}]}})
        self.assertEqual(r["need"], "A and Hue bridge need pairing")   # (two: by name)
        r = run({"data": {"devices": [light("A", paired=False), light("B", paired=False)], "hubs": [{"id": "h", "kind": "hue", "paired": False}]}})
        self.assertEqual(r["need"], "3 lights and bridges need pairing")

    def test_the_service_that_doesnt_answer(self):
        for sv, words in (({"installed": True, "running": True, "reachable": False}, "Glowstage Service doesn't answer"),
                          ({"installed": True, "running": False}, "Glowstage Service isn't running")):
            r = run({"data": {"service": sv}, "service_row": True})
            self.assertEqual(r["need"], words)
            self.assertEqual(r["setupName"], "Setup, " + words)

    def test_a_service_that_is_fine_or_not_installed_is_quiet(self):
        for sv in ({"installed": True, "running": True, "reachable": True}, {"installed": False, "running": False}, {}):
            self.assertIsNone(run({"data": {"service": sv}})["need"])

    def test_the_service_and_a_light_together(self):
        r = run({"data": {"devices": [light("A", paired=False)], "service": {"installed": True, "running": False}}})
        self.assertEqual(r["need"], "2 things need you in Setup")


class TheTabs(unittest.TestCase):
    def test_each_tab_that_needs_you_says_its_own_part(self):
        both = run({"data": {"devices": [light("A", paired=False)], "service": {"installed": True, "running": False}}})
        self.assertEqual(both["tabNeeds"], {"lights": "A isn't paired yet", "app": "Glowstage Service isn't running"})
        self.assertEqual(run({"data": {"service": {"installed": True, "running": True, "reachable": False}}})["tabNeeds"],
                         {"app": "Glowstage Service doesn't answer"})


class TheClick(unittest.TestCase):
    def test_lands_on_the_first_light_that_needs_pairing(self):
        r = run({"data": {"devices": [light("A", paired=False), light("B", paired=False)]}, "buttons": ["Pair B", "Pair A"]})
        self.assertEqual(r["tabs"], ["lights"])
        self.assertEqual(r["landed"], [{"service": False, "label": "Pair A", "control": "Pair A"}])

    def test_lands_on_the_service_row(self):
        r = run({"data": {"service": {"installed": True, "running": True, "reachable": False}}, "service_row": True})
        self.assertEqual(r["tabs"], ["app"])
        self.assertEqual(r["landed"][0]["service"], True)

    def test_the_click_is_wired_to_setup_only_while_the_dot_shows(self):
        self.assertIn('b.dataset.page === "setup" && !$("#nav-badge").hidden ? setupNeeds() : null', APP)
        self.assertIn("landOnSetupNeed(need)", APP)


class LiveDot(unittest.TestCase):
    def test_its_name(self):
        self.assertIn('id="nav-live" class="live-dot" role="img" aria-label="Light show is playing" title="Light show is playing"', HTML)

    def test_the_button_follows(self):
        playing = run({"data": {"show": {"on": True}}})
        self.assertFalse(playing["liveHidden"])
        self.assertEqual(playing["showName"], "Light show, playing now")
        self.assertEqual(run({"data": {}})["showName"], "Light show")


class Sheet(unittest.TestCase):
    def test_the_tab_and_the_button(self):
        self.assertIn('id="tabbtn-native" data-tab="native" aria-controls="tab-native" aria-selected="false" tabindex="-1" '
                      'title="Effects the light itself has">Built-in effects</button>', HTML)
        self.assertIn('id="use-look"', HTML)
        self.assertIn(">Copy to other lights…</button>", HTML)
        self.assertNotIn(">Built-in</button>", HTML)
        self.assertNotIn("Use this look on…", HTML)

    def test_ctrl_k_finds_it_by_both_wordings(self):
        line = next(l for l in APP.splitlines() if '"Copy this look to other lights"' in l)
        for word in ("use this look on other lights", "copy", "apply"):
            self.assertIn(word, line)
        line = next(l for l in APP.splitlines() if "Copy the look of ${l.name} to other lights" in l)
        self.assertIn("use the look of", line)

    def test_the_dialog_says_copy(self):
        self.assertIn('title: `Copy the look of ${src.name}`', APP)
        self.assertIn('ok: "Copy look"', APP)


if __name__ == "__main__":
    unittest.main()
