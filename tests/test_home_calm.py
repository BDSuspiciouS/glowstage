"""Home with fewer buttons: a group's tile is built and behaves like a light's tile (a click opens the panel), and the titles
"In your PC" and "In your room" are the buttons that open the panel for those lights."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI = HERE.parent / "glowstage" / "ui"
CSS = (UI / "style.css").read_text(encoding="utf-8")

DEVICES = [{"id": "tower", "group": "pc"}, {"id": "lamp"}, {"id": "strip", "state": {"on": False}}]
GROUPS = [{"name": "Desk", "ids": ["tower", "lamp", "strip"]}, {"name": "Gone", "ids": ["nothing"]}]


def draw(**case):
    p = subprocess.run([shutil.which("node"), str(HERE / "home_calm_runner.js")], input=json.dumps({"devices": DEVICES, "groups": GROUPS, **case}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AGroupsTile(unittest.TestCase):
    def test_it_has_no_button_row_and_is_built_like_a_lights_tile(self):
        r = draw()
        c = r["cards"]["Desk"]
        self.assertEqual((c["role"], c["name"], c["openTag"]), ("group", "Desk", "button"))
        self.assertEqual(c["buttons"], ["tile-text tile-open", "tile-power is-on"])
        self.assertEqual(c["openName"], "Desk, 2 of 3 on, open color and effects")
        self.assertEqual(c["pressed"], "false")
        self.assertNotIn("is-selected", c["classes"])
        self.assertNotIn("Color & effects", r["text"])
        for bad in ("[object", "undefined", "NaN"):
            self.assertNotIn(bad, r["text"])

    def test_a_click_on_it_opens_the_panel_for_the_group(self):
        for part in ("card", "tile-open", "tile-meta", "tile-icon"):
            r = draw(click=["Desk", part], redraw=True)
            self.assertEqual(r["opened"], [{"selected": ["tower", "lamp", "strip"], "targetName": "Desk"}], part)
            c = r["cards"]["Desk"]
            self.assertIn("is-selected", c["classes"])
            self.assertEqual(c["pressed"], "true")
        self.assertEqual(draw(click=["Desk", "card"])["focus"], "tile-text tile-open")      # (the panel gives it back on closing)

    def test_the_power_button_and_the_slider_do_not_open_it(self):
        for part in ("tile-power", "slider"):
            self.assertEqual(draw(click=["Desk", part])["opened"], [], part)

    def test_lights_left_alone_are_left_out(self):
        r = draw(locked=["lamp"], click=["Desk", "card"])
        self.assertEqual(r["opened"][0]["selected"], ["tower", "strip"])
        r = draw(locked=["tower", "lamp", "strip"], click=["Desk", "card"])
        self.assertEqual(r["opened"], [])
        self.assertEqual(r["toasts"], ["Every light in this group is left alone. Pick one to change it."])

    def test_a_group_whose_lights_are_gone_cannot_be_opened(self):
        r = draw(click=["Gone", "card"])
        self.assertEqual((r["opened"], r["toasts"]), ([], []))
        c = r["cards"]["Gone"]
        self.assertTrue(c["disabled"])
        self.assertEqual(c["openName"], "Gone, no lights right now")

    def test_its_style_is_that_of_a_tile(self):
        self.assertIsNone(re.search(r"^\.group-card[ .]*\{", CSS, re.M))       # (no own gap or slider height: as high as a light's tile)
        self.assertNotIn(".group-card .slider", CSS)
        self.assertNotIn(".group-card .btn", CSS)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheSectionTitles(unittest.TestCase):
    def test_the_title_is_the_button_inside_the_heading(self):
        r = draw()
        self.assertEqual([h["inside"] for h in r["heads"]], ["h2", "h2"])
        self.assertEqual([h["label"] for h in r["heads"]], ["Color and effects for the lights in your PC", "Color and effects for the lights in your room"])
        self.assertEqual([h["text"] for h in r["heads"]], ["In your PC1›", "In your room2›"])
        self.assertTrue(all(h["title"] for h in r["heads"]))
        self.assertEqual(r["headButtons"][1:], [["section-open", "tile-power is-on"]] * 2)       # (and no "Color & effects" beside the power button)

    def test_a_click_opens_the_panel_for_those_lights(self):
        r = draw(click=["head", 1], targetName="Desk")
        self.assertEqual(r["opened"], [{"selected": ["lamp", "strip"], "targetName": ""}])     # (not named after the group that was open before)
        r = draw(locked=["tower"], click=["head", 0])
        self.assertEqual((r["opened"], r["toasts"]), ([], ["Every light here is left alone. Pick one to change it."]))

    def test_it_shows_it_has_the_focus_and_stays_visible_in_contrast_themes(self):
        self.assertIn(".section-open:hover", CSS[CSS.index("forced-colors: active"):])
        self.assertIn(":focus-visible { outline: 2px solid var(--text)", CSS)


if __name__ == "__main__":
    unittest.main()
