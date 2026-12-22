"""The "Find a look" field of the Effects tab: it filters the look cards live by name (and group name), hides groups
with no match, says so when nothing matches, keeps its text across redraws, leaves the looks that are hidden for the
target hidden, and a jump to a look clears a filter that hides it. The code (glowstage/ui/app.js) runs with Node
(tests/look_filter_runner.js) against a very small stand-in for the page."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "look_filter_runner.js"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")

EFFECTS = [
    {"id": "rainbow", "name": "Rainbow wave", "group": "animation"},
    {"id": "fire", "name": "Fire", "group": "animation"},
    {"id": "aurora", "name": "Aurora", "group": "animation"},
    {"id": "my_keyboard", "name": "My keyboard", "group": "animation"},
    {"id": "follow", "name": "Same as another light", "group": "animation"},
    {"id": "music_fire", "name": "Music fire", "group": "music"},
    {"id": "music_party", "name": "Party", "group": "music"},
    {"id": "music_vu", "name": "VU meter", "group": "music"},
]
for e in EFFECTS:
    e.setdefault("uses", ["speed"])


def run(steps, effects=None):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"effects": effects or EFFECTS, "steps": steps}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class LookFilterTests(unittest.TestCase):
    def test_matching_ignores_case_and_word_order_and_takes_part_of_a_word(self):
        r = run([{"match": ["rainbow", "rain wa"]}, {"match": ["rainbow", "WAVE rainbow"]}, {"match": ["rainbow", "ainb"]},
                 {"match": ["rainbow", "fire"]}, {"match": ["rainbow", "  "]}, {"match": ["music_party", "music"]},
                 {"match": ["rainbow", "music"]}])
        self.assertEqual([s["match"] for s in r], [True, True, True, False, True, True, False])

    def test_no_text_shows_every_look_and_says_nothing(self):
        r = run([{"redraw": 1}])
        self.assertEqual(len(r[0]["cards"]), 8)
        self.assertEqual(r[0]["groups"], ["anim", "pc", "music"])
        self.assertEqual((r[0]["status"], r[0]["emptyShown"]), ("", False))

    def test_typing_filters_the_cards_and_hides_groups_with_no_match(self):
        r = run([{"type": "fire"}, {"type": "party"}, {"type": "aur"}])
        self.assertEqual(r[0]["cards"], ["fire", "music_fire"])
        self.assertEqual(r[0]["groups"], ["anim", "music"])
        self.assertEqual(r[1]["cards"], ["music_party"])
        self.assertEqual(r[1]["groups"], ["music"])                # (the animations group has no match: gone)
        self.assertEqual(r[2]["cards"], ["aurora"])
        self.assertEqual(r[2]["groups"], ["anim"])

    def test_the_group_name_finds_its_looks(self):
        r = run([{"type": "music"}])
        self.assertEqual(r[0]["cards"], ["music_fire", "music_party", "music_vu"])

    def test_no_match_says_so_and_clear_brings_everything_back(self):
        r = run([{"type": "zzz"}, {"clear": 1}])
        self.assertEqual(r[0]["cards"], [])
        self.assertEqual(r[0]["groups"], [])
        self.assertTrue(r[0]["emptyShown"])
        self.assertEqual(r[0]["emptyText"], "No look is called that")
        self.assertEqual(r[0]["status"], "0 looks")
        self.assertEqual((r[1]["value"], r[1]["query"], r[1]["emptyShown"]), ("", "", False))
        self.assertEqual(len(r[1]["cards"]), 8)
        self.assertEqual(r[1]["focus"], "field")                   # (the focus goes back to the field)

    def test_escape_clears_and_is_kept_from_closing_the_panel(self):
        r = run([{"type": "fire"}, {"key": "Escape"}, {"key": "Escape"}])
        self.assertEqual((r[1]["value"], r[1]["query"]), ("", ""))
        self.assertEqual(len(r[1]["cards"]), 8)
        self.assertTrue(r[1]["prevented"] and r[1]["stopped"])
        self.assertFalse(r[2]["prevented"] or r[2]["stopped"])     # (empty field: Esc goes on to close the panel)

    def test_arrow_down_moves_to_the_first_shown_card(self):
        r = run([{"type": "party"}, {"key": "ArrowDown"}])
        self.assertEqual(r[1]["focus"], "music_party")
        self.assertTrue(r[1]["prevented"])
        r = run([{"type": "zzz"}, {"key": "ArrowDown"}])
        self.assertEqual(r[1]["focus"], "field")
        self.assertFalse(r[1]["prevented"])

    def test_enter_picks_the_look_only_when_exactly_one_shows(self):
        r = run([{"type": "fire"}, {"key": "Enter"}, {"type": "aurora"}, {"key": "Enter"}, {"type": ""}, {"key": "Enter"}])
        self.assertEqual(r[1]["calls"], [])                        # (two match)
        self.assertFalse(r[1]["prevented"])
        self.assertEqual(r[3]["calls"], ["aurora"])
        self.assertTrue(r[3]["prevented"])
        self.assertEqual(r[5]["calls"], ["aurora"])                # (no text: nothing is picked)

    def test_the_status_text_changes_only_with_the_count(self):
        r = run([{"type": "fire"}, {"type": "party"}, {"type": "o"}, {"type": ""}])
        self.assertEqual([s["status"] for s in r[:2]], ["2 looks", "1 look"])
        self.assertEqual(r[3]["status"], "")
        self.assertIn('id="fx-find-status" class="sr-only" role="status" aria-live="polite"', INDEX)
        self.assertIn("if (status.textContent !== text) status.textContent = text;", APP)

    def test_the_text_survives_a_redraw_and_a_rebuild(self):
        more = EFFECTS + [{"id": "fireflies", "name": "Fireflies", "group": "animation", "uses": ["speed"]}]
        r = run([{"type": "fire"}, {"redraw": 1}, {"effects": more}])
        self.assertEqual(r[1]["value"], "fire")
        self.assertEqual(r[1]["cards"], ["fire", "music_fire"])
        self.assertEqual(r[1]["focus"], "field")                   # (not stolen)
        self.assertEqual(r[2]["cards"], ["fire", "fireflies", "music_fire"])     # (a new list of looks: cards rebuilt, filter kept)

    def test_looks_hidden_for_the_target_stay_hidden_whatever_is_typed(self):
        r = run([{"hide": "follow"}, {"type": "same"}, {"type": ""}, {"type": "o"}, {"show": "follow"}, {"type": "same"}])
        self.assertEqual(r[1]["cards"], [])
        self.assertTrue(r[1]["emptyShown"])                        # (the only match is not for this target)
        self.assertNotIn("follow", r[2]["cards"])
        self.assertNotIn("follow", r[3]["cards"])
        self.assertEqual(r[5]["cards"], ["follow"])

    def test_a_group_whose_matches_are_all_hidden_for_the_target_hides(self):
        r = run([{"hide": "my_keyboard"}, {"type": "keyboard"}])
        self.assertEqual((r[1]["cards"], r[1]["groups"]), ([], []))

    def test_clicks_on_the_cards_work_as_before(self):
        r = run([{"type": "fire"}, {"click": "fire"}, {"click": "follow"}, {"click": "my_keyboard"}])
        self.assertEqual(r[3]["calls"], ["fire", "follow", "paint"])

    def test_a_jump_to_a_look_clears_a_filter_that_hides_it(self):
        r = run([{"type": "party"}, {"jump": "fire"}])
        self.assertEqual((r[1]["value"], r[1]["query"]), ("", ""))
        self.assertIn("fire", r[1]["cards"])
        self.assertEqual(len(r[1]["cards"]), 8)
        self.assertIn("landed:fire", r[1]["calls"])
        self.assertIn("tab:effects", r[1]["calls"])

    def test_a_panel_opened_anew_starts_without_a_filter(self):
        r = run([{"type": "party"}, {"open": 1}, {"redraw": 1}])
        self.assertEqual((r[1]["query"], r[2]["value"]), ("", ""))
        self.assertEqual(len(r[2]["cards"]), 8)


class LookFilterPageTests(unittest.TestCase):
    def test_the_field_sits_first_in_the_effects_tab_and_looks_like_the_preset_one(self):
        tab = INDEX[INDEX.index('<section id="tab-effects"'):INDEX.index('<section id="tab-native"')]
        self.assertLess(tab.index('id="fx-find-input"'), tab.index('id="fx-speed"'))
        self.assertIn('placeholder="Find a look"', tab)
        self.assertIn('aria-label="Find a look"', tab)
        self.assertIn('type="search"', tab)
        self.assertIn('class="text-input setup-find-input"', tab)
        self.assertIn("No look is called that", tab)
        self.assertIn('id="fx-find-clear"', tab)

    def test_the_cards_keep_their_ids_and_get_a_group(self):
        self.assertIn('"data-fx": e.id, "data-fxgroup":', APP)
        self.assertIn('class: "fx-group", "data-fxgroup": group', APP)
        self.assertIn('title("anim",', APP)
        self.assertIn('title("music",', APP)

    def test_the_filter_is_drawn_after_the_cards_that_hide_for_the_target_and_has_its_own_mark(self):
        body = APP[APP.index("function renderEffects()"):APP.index("function renderFollowCard")]
        self.assertLess(body.index("renderPaintCard();"), body.index("syncLookFind();"))
        self.assertLess(body.index("renderFollowCard();"), body.index("syncLookFind();"))
        self.assertIn(".fx-card[data-fx-off], .fx-group[data-fx-off] { display: none; }", CSS)
        self.assertIn(".fx-card[hidden] { display: none; }", CSS)

    def test_the_field_is_bound_once_at_start(self):
        self.assertIn("  bindLookFind();\n", APP.replace("\r\n", "\n"))


if __name__ == "__main__":
    unittest.main()
