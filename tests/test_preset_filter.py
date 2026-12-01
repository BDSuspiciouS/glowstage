"""The "Find a preset" field of the Presets page: it filters the cards live by name, hides groups with no match,
says so when nothing matches, keeps its text across redraws and turns drag off while it filters. The code
(glowstage/ui/app.js) runs with Node (tests/preset_filter_runner.js) against a very small stand-in for the page."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "preset_filter_runner.js"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")

NAMES = ["Warm evening", "Cool morning", "Movie night", "Focus", "Sunset", "Ocean", "Forest", "Candle", "Reading"]
MUSIC = ["Party beat"]


def preset(name, music=False):
    return {"name": name, "colors": ["#ff8800"], "effects": ["music_party"] if music else []}


def many(n=10):
    base = [preset(x) for x in NAMES] + [preset(x, True) for x in MUSIC]
    return base[:n] if n <= len(base) else base + [preset(f"Extra {i}") for i in range(n - len(base))]


def run(presets, steps):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"presets": presets, "steps": steps}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PresetFilterTests(unittest.TestCase):
    def test_matching_ignores_case_and_word_order_and_takes_part_of_a_word(self):
        r = run(many(), [{"match": ["Warm evening", "warm ev"]}, {"match": ["Warm evening", "EVENING warm"]},
                         {"match": ["Warm evening", "arm"]}, {"match": ["Warm evening", "cold"]},
                         {"match": ["Warm evening", "warm  "]}])
        self.assertEqual([s["match"] for s in r], [True, True, True, False, True])

    def test_typing_filters_the_cards_and_hides_groups_with_no_match(self):
        r = run(many(), [{"draw": 1}, {"type": "warm ev"}, {"type": "party"}, {"type": "o"}])
        self.assertEqual(len(r[0]["cards"]), 10)
        self.assertEqual(r[0]["groups"][0], "Lighting")
        self.assertEqual(r[1]["cards"], ["Warm evening"])
        self.assertEqual(len(r[1]["groups"]), 1)                  # (the music group has no match: gone)
        self.assertEqual(r[2]["cards"], ["Party beat"])
        self.assertEqual(len(r[2]["groups"]), 1)                  # (and now the lighting group is gone)
        self.assertIn("Cool morning", r[3]["cards"])
        self.assertEqual(r[3]["empty"], [])

    def test_no_match_says_so_and_clear_brings_everything_back(self):
        r = run(many(), [{"type": "zzz"}, {"clear": 1}])
        self.assertEqual(r[0]["cards"], [])
        self.assertEqual(r[0]["empty"], ["No preset is called that"])
        self.assertEqual(r[0]["groups"], [])
        self.assertEqual(r[0]["status"], "0 presets")
        self.assertEqual(r[1]["value"], "")
        self.assertEqual(len(r[1]["cards"]), 10)
        self.assertEqual(r[1]["focus"], "field")

    def test_escape_clears_the_field(self):
        r = run(many(), [{"type": "focus"}, {"key": "Escape"}, {"key": "Escape"}])
        self.assertEqual(r[1]["value"], "")
        self.assertEqual(len(r[1]["cards"]), 10)
        self.assertTrue(r[1]["prevented"] and r[1]["stopped"])
        self.assertFalse(r[2]["stopped"])                         # (an empty field leaves Esc to the rest of the window)

    def test_enter_turns_on_the_one_match_only(self):
        r = run(many(), [{"type": "focus"}, {"key": "Enter"}, {"type": "o"}, {"key": "Enter"}, {"type": "zzz"}, {"key": "Enter"}])
        self.assertEqual(r[1]["calls"], ["Focus"])
        self.assertTrue(r[1]["prevented"])
        self.assertEqual(r[3]["calls"], ["Focus"])                # (several cards: nothing happens)
        self.assertEqual(r[5]["calls"], ["Focus"])                # (none: nothing happens)

    def test_arrow_down_moves_to_the_first_shown_card(self):
        r = run(many(), [{"type": "movie"}, {"key": "ArrowDown"}])
        self.assertTrue(r[1]["prevented"])
        self.assertTrue(r[1]["focus"].startswith("Movie night"))

    def test_the_field_shows_only_with_more_than_eight_presets(self):
        for n, hidden in ((8, True), (9, False), (10, False), (0, True)):
            with self.subTest(n=n):
                self.assertEqual(run(many(n) if n else [], [{"draw": 1}])[0]["fieldHidden"], hidden)
        # a query left over from when there were more does nothing with eight
        r = run(many(10), [{"type": "warm"}, {"presets": many(8)}])
        self.assertEqual(len(r[1]["cards"]), 8)
        self.assertTrue(r[1]["fieldHidden"])
        self.assertEqual(r[1]["status"], "")

    def test_the_query_survives_a_redraw(self):
        r = run(many(), [{"type": "sun"}, {"presets": many()}, {"redraw": 1}])
        for s in r:
            self.assertEqual(s["value"], "sun")
            self.assertEqual(s["cards"], ["Sunset"])
        self.assertEqual(r[2]["status"], "1 preset")

    def test_a_redraw_does_not_touch_the_text_being_typed(self):
        # the field is not part of what the page draws: its text is only set from the query when it is not in use
        r = run(many(), [{"type": "sun"}, {"presets": many()}])
        self.assertEqual(r[1]["focus"], "field")
        self.assertEqual(r[1]["value"], "sun")

    def test_drag_is_off_while_filtering_and_on_otherwise(self):
        r = run(many(), [{"draw": 1}, {"type": "o"}, {"type": ""}])
        self.assertTrue(all(r[0]["draggable"]))
        self.assertTrue(r[1]["cards"] and not any(r[1]["draggable"]))
        self.assertTrue(all(r[2]["draggable"]))

    def test_save_current_is_left_out_while_filtering(self):
        r = run(many(), [{"draw": 1}, {"type": "o"}, {"type": ""}])
        self.assertTrue(r[0]["hasSaveCurrent"])
        self.assertFalse(r[1]["hasSaveCurrent"])
        self.assertTrue(r[2]["hasSaveCurrent"])

    def test_the_status_counts_and_only_changes_with_the_count(self):
        r = run(many(), [{"draw": 1}, {"type": "warm"}, {"type": "warm "}, {"type": "e"}, {"type": ""}])
        self.assertEqual(r[0]["status"], "")
        self.assertEqual(r[1]["status"], "1 preset")
        self.assertEqual(r[2]["status"], "1 preset")
        self.assertRegex(r[3]["status"], r"^\d+ presets$")
        self.assertEqual(r[4]["status"], "")

    def test_the_markup_is_labelled_and_polite(self):
        self.assertRegex(INDEX, r'<input id="preset-find-input"[^>]*type="search"[^>]*aria-label="Find a preset"')
        self.assertRegex(INDEX, r'<p id="preset-find-status"[^>]*role="status"[^>]*aria-live="polite"')
        self.assertRegex(INDEX, r'<div id="preset-find"[^>]*\bhidden\b')
        self.assertIn(".preset-find[hidden]", CSS)


if __name__ == "__main__":
    unittest.main()
