"""Home shows your lights first: one status line (count and the parts that lead somewhere), one "Next:" line for what
is coming up with the rest under "N more", then All lights, the lights, and the presets below them."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "home_first_runner.js"


def page(name):
    return (UI / name).read_text(encoding="utf-8")


def status(data):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"data": data}), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


class TheOrder(unittest.TestCase):
    def test_the_sections_of_home_are_in_this_order(self):
        html = page("index.html")
        home = html[html.index('id="page-home"'):html.index('id="page-presets"')]
        ids = ["home-notes", "master", "home-upcoming", "light-groups", "home-empty", "home-presets-head", "quick-presets"]
        at = [home.index(f'id="{i}"') for i in ids]
        self.assertEqual(at, sorted(at))

    def test_the_status_line_is_one_paragraph_with_its_parts(self):
        html = page("index.html")
        line = html[html.index('<p id="home-sub"'):html.index("</p>", html.index('<p id="home-sub"'))]
        for part in ('id="home-count"', 'id="show-line"', 'id="automatic-line"', 'id="last-change"'):
            self.assertIn(part, line)
        self.assertEqual(line.count("<button"), 3)
        self.assertNotIn("role=", line.split(">", 1)[0])              # (no live region: it would speak at every poll)
        self.assertNotIn("aria-live", line)

    def test_the_light_show_part_opens_its_page_and_the_others_their_lists(self):
        js = page("app.js")
        self.assertIn('$("#show-line").addEventListener("click", () => go("show"))', js)
        self.assertIn('$("#automatic-line").addEventListener("click", openAutomatic)', js)
        self.assertIn('$("#last-change").addEventListener("click", openChanges)', js)

    def test_the_count_is_drawn_without_rewriting_when_it_did_not_change(self):
        js = page("app.js")
        self.assertIn('setText($("#home-count"), count)', js)
        self.assertNotIn('$("#home-sub").textContent', js)

    def test_the_last_change_is_still_reachable_from_the_automatic_list_and_the_search(self):
        js = page("app.js")
        self.assertIn('["changes", "What changed", openChanges]', js[js.index("function whyBody("):js.index("async function openHistory(")])
        self.assertIn('whyBody("automatic", content)', js[js.index("async function openAutomatic("):])
        self.assertIn('add(0, "Why did my lights change?", openChanges', js)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheParts(unittest.TestCase):
    CHANGE = {"what": "Look Candle", "by": "Schedule 19:00", "at": 1767000000}

    def test_automatic_says_how_many(self):
        got = status({"automaticCount": 4, "lastChange": None})
        self.assertEqual((got["automatic"]["hidden"], got["automatic"]["text"]), (False, "4 automatic"))
        self.assertIn("4 automatic things on", got["automatic"]["label"])
        self.assertEqual(status({"automaticCount": 1})["automatic"]["label"], "1 automatic thing on. What's switched on")
        self.assertEqual(status({"automaticCount": 0})["automatic"]["text"], "Nothing automatic")
        self.assertTrue(status({"lastChange": None})["automatic"]["hidden"])

    def test_the_last_change_is_a_short_word_with_the_whole_line_in_its_title(self):
        got = status({"lastChange": self.CHANGE})["last"]
        self.assertEqual((got["hidden"], got["text"]), (False, "Last change"))
        self.assertIn("Look Candle · Schedule 19:00", got["title"])
        self.assertIn("Why did my lights change?", got["title"])
        got = status({"lastChange": {**self.CHANGE, "kind": "signal"}})["last"]
        self.assertEqual(got["text"], "Last signal")

    def test_no_change_no_part(self):
        got = status({"lastChange": None})["last"]
        self.assertEqual((got["hidden"], got["text"], got["title"]), (True, "", ""))


class TheNextLine(unittest.TestCase):
    def test_the_card_has_a_lead_a_fold_and_nothing_when_empty(self):
        js = page("app.js")
        part = js[js.index("function renderUpcoming()"):js.index("/** Ask for the list")]
        self.assertIn("card.hidden = !Array.isArray(list) || !list.length", part)
        self.assertIn("upcomingRow(list[0], on, true)", part)
        self.assertIn("`${rest.length} more`", part)
        self.assertIn("fold.hidden = !rest.length", part)
        self.assertRegex(page("style.css"), r"\.upcoming-fold > summary")

    def test_skip_is_still_the_same_handler_in_the_line_and_in_the_list(self):
        js = page("app.js")
        self.assertEqual(len(re.findall(r"skip: skipUpcoming", js)), 1)          # (one set of handlers for both)
        self.assertIn("fill(lead, upcomingRow(list[0], on, true));", js)
        self.assertIn("fill(box, rest.map(it => upcomingRow(it, on)));", js)


if __name__ == "__main__":
    unittest.main()
