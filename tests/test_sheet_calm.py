"""The panel of a light and the Balance window show only what does something: the "Pulse with the music" switch (and the few
words about which lights it is for), the light show's one short line, and the Balance window's two parts.

Runs the page's own code with Node (tests/sheet_calm_runner.js)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

RUNNER = Path(__file__).parent / "sheet_calm_runner.js"
EFFECTS = [{"id": "fire", "group": "anim"}, {"id": "music_party", "group": "music"}, {"id": "screen_sound", "group": "screen"}]
ODD = ("[object", "undefined", "NaN")


def run(job):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(job), capture_output=True, text=True, encoding="utf-8", timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


def light(ident, name="Desk", kind="wled", **state):
    return {"id": ident, "name": name, "kind": kind, "state": {"mode": "color", "on": True, "pulse": 0, **state}}


def moving(ident, **more):
    return light(ident, mode="effect", effect="music_party", **more)


def pulse(*devices, **more):
    return run({"case": "pulse", "effects": EFFECTS, "devices": list(devices), **more})


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class PulseRow(unittest.TestCase):
    def test_all_move_to_the_music(self):
        r = pulse(moving("a"), light("b", mode="effect", effect="screen_sound", pulse=40))
        self.assertTrue(r["effects"]["hidden"])
        self.assertFalse(r["color"]["hidden"])
        self.assertEqual(r["color"]["for"], "Starts when you pick a color")
        self.assertEqual(r["color"]["note"], "")

    def test_some_move(self):
        r = pulse(moving("a"), light("b", "Desk strip"), moving("c"))
        for tab in ("color", "effects"):
            self.assertFalse(r[tab]["hidden"])
            self.assertEqual(r[tab]["for"], "Only for Desk strip")
        r = pulse(moving("a"), light("b"), light("c", mode="effect", effect="fire"))
        self.assertEqual(r["effects"]["for"], "For 2 of 3 lights")

    def test_the_switch_shows_a_light_it_does_something_for(self):
        r = pulse(moving("a"), light("b", pulse=60))
        self.assertTrue(r["effects"]["checked"])
        self.assertTrue(r["effects"]["strength"])
        self.assertEqual(r["effects"]["note"], "The light swells on each beat.")

    def test_none_move(self):
        r = pulse(light("a"), light("b", mode="effect", effect="fire"))
        for tab in ("color", "effects"):
            self.assertEqual((r[tab]["hidden"], r[tab]["for"], r[tab]["note"]), (False, "", ""))
        self.assertEqual(set(r["more"].values()), {""})

    def test_a_built_in_effect(self):
        r = pulse(light("a", mode="native", native="1", pulse=40))
        self.assertTrue(r["effects"]["hidden"])
        self.assertEqual((r["color"]["for"], r["color"]["note"]), ("Starts when you pick a color", ""))

    def test_one_light(self):
        r = pulse(light("a", pulse=40))
        self.assertEqual((r["effects"]["hidden"], r["effects"]["for"]), (False, ""))
        self.assertIn("eases back", r["more"]["pulse-tab-effects"])

    def test_the_graphics_card_never_pulses(self):
        r = pulse(light("a", kind="asrock_gpu"))
        self.assertTrue(r["effects"]["hidden"])
        self.assertEqual(r["color"]["for"], "This light can't pulse")

    def test_a_light_left_alone_is_not_counted_for_all_lights(self):
        r = pulse(light("a"), moving("b"), locked=["b"])
        self.assertEqual(r["effects"]["for"], "")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ShortLine(unittest.TestCase):
    def test_it_stays_one_short_line_whatever_the_show_says(self):
        full = {"style": "Techno", "ai": True, "aiError": "", "genres": ["Techno", "Electronic music"], "mood": "Exciting",
                "section": "drop", "bpm": 128, "half": False, "chord": "Am in C"}
        shows = [full, None, {}, {**full, "genres": [], "mood": "", "chord": "", "bpm": 0}, {**full, "half": True},
                 {**full, "ai": False}, {**full, "ai": False, "aiError": "The AI could not start because a file is missing " * 3},
                 {**full, "section": "silent"}, {"section": "odd"}]
        r = run({"case": "live", "shows": shows, "heard": []})
        self.assertEqual(r["lines"][0]["live"], "Techno · drop · 128 BPM")
        for one in r["lines"]:
            self.assertLessEqual(len(one["live"]), 40, one["live"])
            self.assertNotIn("\n", one["live"])
            self.assertEqual(one["drawn"], "Now: Light show" + one["live"])
            for bad in ODD:
                self.assertNotIn(bad, one["drawn"])

    def test_the_full_words_are_under_how_it_works(self):
        r = run({"case": "live", "shows": [], "heard": ["AI hears Techno · drop.", "AI hears House · break.", ""]})
        self.assertEqual([h["words"] for h in r["heard"]], ["AI hears Techno · drop.How.", "AI hears House · break.How.", "How."])
        self.assertTrue(all(h["same"] for h in r["heard"]))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Balance(unittest.TestCase):
    def open(self, **balance):
        return run({"case": "balance", "device": {"id": "a", "name": "Desk strip", "online": True, "balance": balance}})

    def test_two_parts_and_the_fold_is_closed_while_the_order_is_as_it_comes(self):
        r = self.open(warmth=0, max=100, order="RGB")
        first = r["steps"][0]
        self.assertEqual((first["open"], first["summary"], first["idle"]), (False, "Wrong colors?", [True, True]))
        self.assertIn("Match your other lights", first["text"])
        self.assertLess(first["text"].index("Show white on this light"), first["text"].index("White balance"))
        for label in ("Reset white balance", "Reset brightness at 100%", "Show white on this light"):
            self.assertIn(label, first["labels"])

    def test_a_changed_order_opens_the_fold_and_is_named(self):
        first = self.open(order="GRB")["steps"][0]
        self.assertEqual((first["open"], first["summary"]), (True, "Wrong colors?Now GRB order"))
        self.assertIn("Color order: GRB", first["text"])

    def test_reset_is_there_only_when_there_is_something_to_reset(self):
        steps = self.open()["steps"]
        self.assertEqual([s["idle"] for s in steps[:3]], [[True, True], [False, False], [True, True]])
        self.assertEqual(steps[3]["summary"], "Wrong colors?Now GRB order")

    def test_no_odd_words(self):
        r = self.open(warmth=-20, max=50, order="BGR")
        for step in r["steps"]:
            for bad in ODD:
                self.assertNotIn(bad, step["text"])


if __name__ == "__main__":
    unittest.main()
