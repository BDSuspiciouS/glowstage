"""The Light show page says which lights move and why the others don't, offers a way on ("Add them", "Set them", the link to
Soften flashes) and keeps the line under the title and the "Lights in the show" row in step. The page's code runs in Node
(tests/show_join_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
APP = (UI / "app.js").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
STAGE = (UI / "stage.js").read_text(encoding="utf-8")

NAMES = ["Keyboard", "Desk strip", "Monitor", "Shapes", "Bedside lamp"]
PLAY = {"on": True, "mode": "effect", "effect": "music_show"}
COLOR = {"on": True, "mode": "color"}
OFF = {"on": False, "mode": "color"}
GLOW = {"on": True, "mode": "effect", "effect": "aurora"}
START = {"mode": "effect", "on": True, "effect": "music_show"}


def lights(*states, offline=()):
    return [{"id": n, "name": n, "online": n not in offline, "hidden": False, "state": dict(s)} for n, s in zip(NAMES, states)]


def run(case):
    out = subprocess.run(["node", str(Path(__file__).parent / "show_join_runner.js")], input=json.dumps(case),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT, timeout=60).stdout
    for bad in ("[object", "undefined", "NaN"):
        assert bad not in out, out
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Words(unittest.TestCase):
    def says(self, line, row, add="", **case):
        page = run(case)["page"]
        self.assertEqual((page["line"], page["row"], page["add"]), (line, row, add))
        return page

    # ---- no show running: "N of M", the same numbers as the line

    def test_no_lights(self):
        self.says("No lights yet", "No lights yet")

    def test_all_join(self):
        self.says("Uses all 3 lights", "3 of 3", lights=lights(COLOR, COLOR, OFF))

    def test_only_one_light(self):
        self.says("Uses your light", "1 of 1", lights=lights(COLOR))

    def test_some_excluded(self):
        self.says("Uses 2 lights, 1 sits it out", "2 of 3 · Monitor sits it out", lights=lights(COLOR, COLOR, COLOR),
                  excluded=["Monitor"])

    def test_some_offline(self):
        self.says("Uses 1 of 3 lights", "1 of 3 · 2 aren't answering", lights=lights(COLOR, COLOR, COLOR, offline=NAMES[1:3]))

    def test_one_that_is_not_paired_yet_is_not_called_silent(self):
        found = lights(COLOR, COLOR, COLOR, offline=NAMES[1:3])
        found[1]["paired"] = False
        self.says("Uses 1 of 3 lights", "1 of 3 · 1 isn't answering · 1 not paired", lights=found)
        self.says("Uses 1 of 2 lights", f"1 of 2 · {NAMES[1]} isn't paired", lights=found[:2])

    def test_some_locked(self):
        self.says("Uses 2 of 3 lights", "2 of 3 · Monitor is left alone", lights=lights(COLOR, COLOR, COLOR), locked=["Monitor"])

    def test_none_can_join(self):
        self.says("Every light sits the show out", "0 of 2 · 2 sit it out", lights=lights(COLOR, COLOR), excluded=NAMES[:2])
        self.says("No light is answering right now", "0 of 2 · 2 aren't answering",
                  lights=lights(COLOR, COLOR, offline=NAMES[:2]))
        self.says("Every light is left alone", "0 of 2 · 2 left alone", lights=lights(COLOR, COLOR), locked=NAMES[:2])
        self.says("No light can join the show right now", "0 of 2 · Keyboard sits it out · Desk strip isn't answering",
                  lights=lights(COLOR, COLOR, offline=["Desk strip"]), excluded=["Keyboard"])

    def test_start_says_why_when_every_light_is_left_alone(self):
        self.assertIn("left alone", run({"lights": lights(COLOR, COLOR), "locked": NAMES[:2]})["problem"])
        self.assertEqual(run({"lights": lights(COLOR, COLOR), "locked": ["Keyboard"]})["problem"], "")

    # ---- the show runs: what each light is doing; the parts add up to the line's total

    def test_all_moving(self):
        self.says("Running on 3 of 3 lights", "All 3 moving", lights=lights(PLAY, PLAY, PLAY))

    def test_only_one_light_moving(self):
        self.says("Running on 1 of 1 light", "Your light is moving", lights=lights(PLAY))

    def test_a_color_of_its_own(self):
        page = self.says("Running on 1 of 2 lights", "1 moving · Desk strip has its own color", "Add it", lights=lights(PLAY, COLOR))
        self.assertEqual(page["addName"], "Add it to the show: Desk strip")
        page = self.says("Running on 1 of 3 lights", "1 moving · 2 have their own color", "Add them", lights=lights(PLAY, COLOR, COLOR))
        self.assertEqual(page["addName"], "Add them to the show: Desk strip, Monitor")

    def test_an_effect_of_its_own_and_a_light_that_is_off(self):
        self.says("Running on 1 of 3 lights", "1 moving · Desk strip has its own look · Monitor is off", "Add them",
                  lights=lights(PLAY, GLOW, OFF))

    def test_excluded_locked_and_offline(self):
        self.says("Running on 2 of 5 lights",
                  "2 moving · Monitor sits it out · Shapes is left alone · Bedside lamp isn't answering",
                  lights=lights(PLAY, PLAY, COLOR, COLOR, PLAY, offline=["Bedside lamp"]), excluded=["Monitor"], locked=["Shapes"])

    def test_the_lights_that_run_it_stopped_answering(self):
        self.says("Set to run, but the lights running it aren't answering",
                  "None moving · Desk strip has its own color · Keyboard isn't answering", "Add it",
                  lights=lights(PLAY, COLOR, offline=["Keyboard"]))
        self.says("Set to run, but no light is answering right now", "None moving · Keyboard isn't answering",
                  lights=lights(PLAY, offline=["Keyboard"]))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AddThem(unittest.TestCase):
    def test_it_starts_the_show_on_those_lights_only(self):
        case = {"lights": lights(PLAY, COLOR, OFF, COLOR, COLOR, offline=["Bedside lamp"]), "locked": ["Shapes"], "add": True}
        out = run(case)
        self.assertEqual(out["calls"], [["applyNow", ["Desk strip", "Monitor"], START]])
        self.assertEqual(out["undo"], ["2 lights joined the show"])
        self.assertEqual(out["after"]["add"], "")
        self.assertEqual(out["after"]["row"], "3 moving · Shapes is left alone · Bedside lamp isn't answering")
        self.assertTrue(out["focus"])                      # (the button left: the focus is on Choose)

    def test_a_light_that_sits_out_is_not_touched(self):
        out = run({"lights": lights(PLAY, COLOR, COLOR), "excluded": ["Monitor"], "add": True})
        self.assertEqual(out["calls"], [["applyNow", ["Desk strip"], START]])
        self.assertEqual(out["undo"], ["Desk strip joined the show"])

    def test_it_is_not_there_without_a_show(self):
        self.assertEqual(run({"lights": lights(COLOR, COLOR)})["page"]["add"], "")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Quiet(unittest.TestCase):
    OFF_NOW = {"on": False, "from": "23:00", "to": "07:00", "baby": False, "scripts": True, "same_as_night": False, "nightOn": False}

    def test_without_quiet_hours_there_is_a_way_to_set_them(self):
        page = run({"quiet": self.OFF_NOW})["page"]
        self.assertEqual((page["calm"], page["set"]), ("Needs quiet hours", True))

    def test_with_quiet_hours_the_row_says_when(self):
        page = run({"quiet": {**self.OFF_NOW, "on": True, "hours": ["22:00", "06:30"]}})["page"]
        self.assertEqual((page["calm"], page["set"]), ("In quiet hours, 22:00 to 06:30", False))

    def test_save_switches_them_on_and_keeps_the_rest(self):
        out = run({"quiet": self.OFF_NOW, "save": ["22:15", None]})
        self.assertEqual(out["fields"], [["Quiet from", "23:00", False], ["Quiet until", "07:00", False]])
        self.assertIn("the show plays calmer, and nothing else flashes your lights by itself", out["text"])
        self.assertEqual(out["calls"], [["set_quiet_hours", True, "22:15", "07:00", False, True, False]])
        self.assertIs(out["result"], True)

    def test_the_night_limits_hours_stay_its_own(self):
        quiet = {**self.OFF_NOW, "same_as_night": True, "nightOn": True, "nightHours": ["21:00", "08:00"]}
        out = run({"quiet": quiet, "save": [None, None]})
        self.assertEqual(out["fields"], [["Quiet from", "21:00", True], ["Quiet until", "08:00", True]])
        self.assertEqual(out["calls"], [["set_quiet_hours", True, "23:00", "07:00", False, True, True]])

    def test_the_apps_own_check_is_shown(self):
        out = run({"quiet": self.OFF_NOW, "save": [None, "23:00"], "refuse": "Quiet hours have to start and end at different times"})
        self.assertEqual(out["result"], "Quiet hours have to start and end at different times")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Strobe(unittest.TestCase):
    def test_softened_flashes_link_to_the_setting(self):
        page = run({"settings": {"soft_flashes": True}})["page"]
        self.assertEqual((page["strobe"], page["where"]), ("Off: flashes are softened", True))
        self.assertFalse(run({})["page"]["where"])
        self.assertIn('$("#show-strobe-where").addEventListener("click", () => findSetting("soft_flashes"))', APP)
        self.assertIn('go: "soft_flashes"', (UI / "commands.js").read_text(encoding="utf-8"))


class Page(unittest.TestCase):
    def test_the_buttons_are_not_inside_a_label(self):
        for label in re.findall(r"<label\b.*?</label>", HTML, re.S):
            self.assertNotIn("<button", label)

    def test_the_lights_row_keeps_its_height(self):
        self.assertRegex(CSS, r"\.show-lights-val \{[^}]*height: 2\.8em; overflow: hidden")

    def test_arrange_shows_one_sentence_and_folds_the_rest(self):
        a = STAGE.index("  if (!d) {\n    fill(box")
        part = STAGE[a:STAGE.index("keepFocus();", a)]
        self.assertIn('"Drag a light to move it, drag its ends to make it wider."', part)
        self.assertIn('foldable("stage:more", "More"', part)
        self.assertLess(part.index("foldable("), part.index("With the keyboard"))
        self.assertLess(part.index("foldable("), part.index("back wall"))
        self.assertIn("Stage editor. Up and Down pick a light", STAGE)      # (the stage keeps its whole description)


if __name__ == "__main__":
    unittest.main()
