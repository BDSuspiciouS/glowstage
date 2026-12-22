"""A light's panel takes a part of Home's width, so the tiles wrap and move down: the light you click must stay where it is on
screen (it once ended up below the window). And tools/window_check.py reads what the pages and dialogs say."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI = HERE.parent / "glowstage" / "ui"
CSS = (UI / "style.css").read_text(encoding="utf-8")


def run(**case):
    p = subprocess.run([shutil.which("node"), str(HERE / "panel_in_place_runner.js")], input=json.dumps(case), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheLightYouClickStays(unittest.TestCase):
    def test_a_tile_low_on_the_page(self):
        r = run(closed=663, open=953, selected=["lamp"])
        self.assertEqual((r["before"], r["open"], r["after"]), (663, 663, 663))
        self.assertEqual((r["scrollOpen"], r["scrollAfter"]), (290, 0))

    def test_with_bigger_text_too(self):
        # (what is on screen is bigger than the page's own size, in which it scrolls)
        r = run(closed=500, open=700, selected=["lamp"], zoom=1.5, scroll=100)
        self.assertEqual((r["before"], r["open"], r["after"], r["scrollAfter"]), (600, 600, 600, 100))

    def test_the_buttons_in_the_head_leave_the_page_alone(self):
        r = run(closed=60, open=110, group=False)
        self.assertEqual((r["scrollOpen"], r["scrollAfter"]), (0, 0))

    def test_the_panel_itself_starts_at_its_top(self):
        r = run(closed=663, open=953, selected=["lamp"], visit=["color", "effects", "native"])
        self.assertEqual(r["tabs"], {"color": 0, "effects": 0, "native": 0})      # (also a tab that was hidden when the panel opened)
        r = run(closed=663, open=953, selected=["lamp"], tab="effects", visit=["effects"])
        self.assertEqual(r["tabs"], {"effects": 0})

    def test_a_tab_keeps_its_place_while_the_panel_is_open(self):
        r = run(closed=663, open=953, selected=["lamp"], visit=["effects"], browse=True)
        self.assertEqual(r["browsed"], 300)

    def test_opened_without_a_click_on_the_page(self):
        r = run(closed=663, open=953, focus=False)
        self.assertEqual((r["scrollOpen"], r["scrollAfter"]), (0, 0))

    def test_another_light_picked_while_it_is_open_is_the_one_that_stays(self):
        r = run(closed=663, open=953, selected=["lamp"], then="strip")
        self.assertEqual(r["thenAfter"], r["thenOpen"])

    def test_a_light_scrolled_out_of_sight_moves_nothing(self):
        r = run(closed=663, open=953, selected=["lamp"], scrollTo=2000)
        self.assertEqual(r["scrollAfter"], 2000)


class TheStatusLine(unittest.TestCase):
    def test_a_dot_at_the_start_of_a_line_is_cut_off(self):
        rule = re.search(r"^\.home-status \{([^}]*)\}", CSS, re.M).group(1)
        shift = int(re.search(r"margin-left: -(\d+)px", rule).group(1))
        clip = int(re.search(r"clip-path: inset\(-6px -6px -6px (\d+)px\)", rule).group(1))
        part = re.search(r"^\.home-status \.last-change \{([^}]*)\}", CSS, re.M).group(1)
        left = int(re.search(r"margin: 0 0 0 (\d+)px", part).group(1))
        dot = int(re.search(r"^\.home-status\.has-count \.last-change.*left: -(\d+)px", CSS, re.M).group(1))
        self.assertIn("overflow: visible", part)               # (else the dot is never seen)
        self.assertLess(left - dot, clip - 1)                  # the dot is outside what a line shows
        self.assertGreaterEqual(left - 3, clip)                # the focus ring (2px, and 2px away) is inside it, but for its edge
        self.assertEqual(left + 2, shift)                      # the words line up with the title


class TheWindowCheckReadsTheDialogs(unittest.TestCase):
    TOOL = (HERE.parent / "tools" / "window_check.py").read_text(encoding="utf-8")

    def test_every_dialog_it_opens_is_there(self):
        source = (UI / "app.js").read_text(encoding="utf-8") + (UI / "setup.js").read_text(encoding="utf-8")
        names = re.findall(r'"(open\w+)\(', re.search(r"^DIALOGS = \[(.*?)\]$", self.TOOL, re.M | re.S).group(1))
        self.assertGreater(len(names), 10)
        for name in names:
            self.assertRegex(source, rf"function {name}\(", name)
        # (never the ones that do something when they open: a report is made, the hotkeys pause, a bridge is asked)
        self.assertFalse({"openReport", "openCheck", "openHotkeys", "openHueScenes", "openWizard", "openSupport"} & set(names))

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_what_counts_as_broken(self):
        test = re.search(r"const bad = (/.*?/), out", self.TOOL).group(1)
        lines = ["[object HTMLDivElement],[object HTMLDivElement]", "undefined presets", "NaN%", "null", "false",
                 "Focus", "Nothing", "3 presets, one after the other.", "Nan's lamp", "a false start"]
        p = subprocess.run([shutil.which("node"), "-e", f"console.log(JSON.stringify({json.dumps(lines)}.filter(t => {test}.test(t))))"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(json.loads(p.stdout), lines[:5])


if __name__ == "__main__":
    unittest.main()
