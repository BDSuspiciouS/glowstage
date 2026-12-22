"""Home with no light at all: one row per situation, each with a button that does it or goes there. The code is cut
out of glowstage/ui/app.js and run with Node (tests/start_screen_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "start_screen_runner.js"
APP = (UI / "app.js").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")


def data(**more):
    return {"devices": [], "hubs": [], "drivers": [{"kind": "hue", "title": "Philips Hue"}],
            "openrgb": {"status": "connected", "path": "C:\\OpenRGB.exe"}, **more}


def run(steps, d=None):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"data": d or data(), "steps": steps}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


class TheRows(unittest.TestCase):
    def test_each_situation_has_a_row_and_a_button(self):
        start = HTML[HTML.index('id="home-start"'):HTML.index('id="home-presets-head"')]
        for title, button in (("Lights on your network", "Find lights"), ("RGB inside your PC", "Set up PC lighting"),
                              ("A light that doesn't show up", "Add by address"),
                              ("Not sure where to start?", "Welcome tour")):
            self.assertIn(f"<h2>{title}</h2>", start)
            self.assertIn(f">{button}</button>", start)

    def test_the_buttons_do_it_or_go_there(self):
        for wire in ('$("#start-find").addEventListener("click", findLights)',
                     '$("#start-pc").addEventListener("click", () => showNew("setup:pc"))',
                     '$("#start-address").addEventListener("click", addByAddress)',
                     '$("#start-tour").addEventListener("click", openWizard)'):
            self.assertIn(wire, APP)
        address = APP[APP.index("function addByAddress()"):APP.index('/** The line under "Your lights"')]
        self.assertIn('goToSection("add-section")', address)
        self.assertIn("landOn(field, field)", address)

    def test_the_status_line_is_hidden_without_lights(self):
        self.assertIn('$("#home-sub").hidden = !S.data.devices.length;', APP)

    def test_the_light_show_sends_you_to_the_same_search(self):
        stage = (UI / "stage.js").read_text(encoding="utf-8")
        click = stage[stage.index('$("#plot-setup")'):stage.index('$("#plot-pc")')]
        self.assertIn('go("home")', click)
        self.assertIn("findLights()", click)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheSearch(unittest.TestCase):
    def test_it_shows_that_it_looks_and_then_what_came_of_it(self):
        before, looking, again, after = run(["draw", "find", "find", "wait"])
        self.assertEqual((before["button"], before["status"]), ("Find lights", ""))
        self.assertEqual((looking["button"], looking["busy"], looking["dot"]), ("Looking…", "true", True))
        self.assertIn("Looking for lights", looking["status"])
        self.assertGreaterEqual(looking["waits"], 10000)                # (a search takes up to ten seconds)
        self.assertEqual(again["calls"], ["search"])                    # a second press while it looks asks nothing
        self.assertEqual((after["button"], after["busy"], after["dot"]), ("Search again", "false", False))
        self.assertIn("No lights found", after["status"])

    def test_a_refused_search_claims_nothing(self):
        after = run(["draw", "refuse", "find"])[-1]
        self.assertEqual((after["button"], after["status"], after["waits"]), ("Find lights", "", None))

    def test_a_light_that_turns_up_ends_it(self):
        after = run(["draw", "find", {"data": {"devices": [{"id": "a"}]}}, "draw"])[-1]
        self.assertEqual((after["start"], after["waits"]), (False, None))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatTheAppKnows(unittest.TestCase):
    def pc(self, **openrgb):
        return run(["draw"], data(openrgb=openrgb))[0]["pc"]

    def test_the_pc_row_follows_openrgb(self):
        self.assertIn("running but hasn't found anything", self.pc(status="connected", path="x"))
        self.assertIn("Needs OpenRGB", self.pc(status="offline", path=""))
        self.assertIn("Getting OpenRGB", self.pc(status="offline", path="", install={"state": "downloading"}))
        self.assertTrue(self.pc(status="stopped", path="x", message="OpenRGB stopped").startswith("OpenRGB stopped. "))
        self.assertIn("detecting devices... Razer", self.pc(status="launching", path="x", message="Starting OpenRGB and detecting devices..."))

    def test_a_bridge_waiting_to_be_paired_gets_its_own_row(self):
        hubs = [{"id": "hue:1", "kind": "hue", "name": "", "paired": False}, {"id": "dmx:1", "kind": "dmx", "name": "Node"}]
        drawn, pressed = run(["draw", "pair"], data(hubs=hubs))
        self.assertEqual(len(drawn["pairs"]), 1)
        self.assertIn("Philips Hue needs pairing", drawn["pairs"][0])
        self.assertEqual(pressed["paired"], ["hue:1"])

    def test_hidden_lights_keep_the_old_empty_home(self):
        r = run(["draw"], data(devices=[{"id": "a", "hidden": True}]))[0]
        self.assertEqual((r["start"], r["oldButtons"]), (False, True))


if __name__ == "__main__":
    unittest.main()
