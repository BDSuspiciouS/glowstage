"""Home's presets start with the ones you used last, and stay put while you click them; the Presets page has one way to
save beside the list, and a head that stays on one line or lines up. The strip's code is cut out of glowstage/ui/app.js
and run with Node (tests/preset_home_runner.js); the rest is read as text."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "preset_home_runner.js"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
MOCK = (UI / "mock.js").read_text(encoding="utf-8")
LIST = ["Rainbow", "Warm white", "Focus", "Cozy", "Movie", "Late night"]


def run(presets=LIST, recent=None, steps=()):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"presets": presets, "recent": recent, "steps": list(steps)}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Order(unittest.TestCase):
    def test_used_ones_first_newest_first_then_the_list(self):
        s = run(recent=["Movie", "Cozy"])[0]
        self.assertEqual(s["names"], ["Movie", "Cozy", "Rainbow", "Warm white", "Focus", "Late night"])
        self.assertEqual(s["link"], "All 6 presets")

    def test_no_doubles_and_removed_ones_are_left_out(self):
        s = run(recent=["Cozy", "Gone", "Cozy", "Focus"])[0]
        self.assertEqual(s["names"], ["Cozy", "Focus", "Rainbow", "Warm white", "Movie", "Late night"])

    def test_nothing_used_yet_is_the_list(self):
        self.assertEqual(run(recent=[])[0]["names"], LIST)
        self.assertEqual(run(recent=None)[0]["names"], LIST)

    def test_no_dragging_on_home(self):
        self.assertEqual(run(recent=["Cozy"])[0]["dragged"], 0)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class StaysPut(unittest.TestCase):
    def test_a_click_marks_the_card_where_it_is_and_keeps_the_focus(self):
        first, after = run(recent=["Cozy"], steps=[{"click": "Movie"}])
        self.assertEqual(after["names"], first["names"])
        self.assertEqual(after["active"], ["Movie"])
        self.assertEqual(after["focus"], ["Movie", "card"])

    def test_opening_home_again_puts_it_first(self):
        r = run(recent=["Cozy"], steps=[{"click": "Movie"}, {"go": "presets"}, {"go": "home"}])
        self.assertEqual(r[-1]["names"][:3], ["Movie", "Cozy", "Rainbow"])

    def test_the_window_coming_back_takes_what_was_used_meanwhile(self):
        r = run(recent=["Cozy"], steps=[{"shown": False}, {"used": ["Focus", "Cozy"]}, {"shown": True}])
        self.assertEqual(r[2]["names"][0], "Cozy")          # (not while you look, or while it is away)
        self.assertEqual(r[3]["names"][:2], ["Focus", "Cozy"])

    def test_added_removed_and_renamed_work_it_out_again(self):
        for new, want in ((LIST + ["Mine"], ["Focus", "Cozy"]),
                          ([n for n in LIST if n != "Cozy"], ["Focus", "Rainbow"]),
                          (["Rainbow", "Warm white", "Work", "Cozy", "Movie", "Late night"], ["Cozy", "Rainbow"])):
            r = run(recent=["Cozy"], steps=[{"used": ["Focus", "Cozy"]}, {"presets": new}])
            self.assertEqual(r[-1]["names"][:2], want)
            self.assertEqual(sorted(r[-1]["names"]), sorted(new))

    def test_focus_follows_its_card_when_the_order_changes(self):
        r = run(steps=[{"focusMenu": "Movie"}, {"used": ["Late night"]}, {"presets": LIST + ["Mine"]}])
        self.assertEqual(r[-1]["focus"], ["Movie", "menu"])
        self.assertEqual(r[-1]["names"][0], "Late night")

    def test_nothing_is_drawn_again_without_a_change(self):
        r = run(recent=["Cozy"], steps=[{"used": ["Focus"]}, {"shown": False}])
        self.assertEqual(r[-1]["redraws"], r[0]["redraws"])


class Page(unittest.TestCase):
    def test_the_window_listens_for_coming_back(self):
        self.assertIn('document.addEventListener("visibilitychange", windowShownAgain)', APP)

    def test_the_sample_has_used_presets_from_its_list(self):
        names = json.loads(re.search(r"recent_presets: (\[[^\]]*\])", MOCK).group(1))
        self.assertEqual(len(names), 3)
        for n in names:
            self.assertIn(f'{{ name: "{n}",', MOCK)

    def test_one_way_to_save_beside_the_list_and_one_with_none(self):
        self.assertNotIn("preset-add", APP + CSS)
        self.assertIn('id="save-preset"', HTML)
        page = APP[APP.index("function renderPresetPage() {"):APP.index("function confirmDeletePreset")]
        self.assertRegex(page, r'text: "Save your first preset", onclick: openSavePreset')

    def test_the_head_stays_on_one_line_or_lines_up(self):
        head = HTML[HTML.index('id="page-presets"'):HTML.index('id="preset-list"')]
        self.assertIn('<header class="page-head presets-head">', head)
        self.assertRegex(CSS, r"\.presets-head > div:first-child \{ flex: 999 1 200px; \}")
        self.assertRegex(CSS, r"\.presets-head \.head-actions \{ flex: 1 1 auto; justify-content: flex-end; \}")
        self.assertRegex(CSS, r"\.presets-head \.preset-find \{ flex: 1 1 170px; width: 260px; min-width: 170px; \}")


if __name__ == "__main__":
    unittest.main()
