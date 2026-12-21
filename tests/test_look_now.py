"""The panel says which look the lights show now: a "Now" line at the top of the Effects tab (the look's name and icon, a
plain color, or "different looks" for a group), the settings under it that belong to the look, a short line on the Color tab
when picking a color would replace a look, and an "On" in the card of the look that plays. The code (glowstage/ui/app.js)
runs with Node (tests/look_now_runner.js) against a very small stand-in for the page."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "look_now_runner.js"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")

EFFECTS = [
    {"id": "rainbow", "name": "Rainbow wave", "group": "animation", "uses": ["speed"]},
    {"id": "music_show", "name": "Light show", "group": "music", "uses": ["speed"]},
    {"id": "follow", "name": "Same as another light", "group": "animation", "uses": []},
]


def light(id, name, **state):
    return {"id": id, "name": name, "online": True, "state": {"mode": "color", "effect": "rainbow", "native": None, **state}}


DESK = light("desk", "Desk strip", mode="effect", effect="music_show")
WALL = light("wall", "Wall", mode="effect", effect="rainbow")
LAMP = light("lamp", "Lamp")
COPY = light("copy", "Shelf", mode="effect", effect="follow", follow="desk")
NATIVE = light("nat", "Panels", mode="native", native=3)


def run(*cases):
    job = {"effects": EFFECTS, "native": {"nat": {"effects": [{"id": 3, "name": "Northern lights"}]}},
           "cases": [{"devices": devs, "selected": sel} for devs, sel in cases]}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(job), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NowLineTests(unittest.TestCase):
    def test_a_light_with_a_look_names_it_with_its_icon_and_the_color_tab_warns(self):
        r = run(([DESK, LAMP], ["desk"]), ([DESK, WALL], ["wall"]))
        self.assertEqual((r[0]["fx"], r[0]["fxIcon"]), ("Now: Light show", "music"))
        self.assertEqual(r[0]["color"], "Now: Light show. Picking a color replaces it.")
        self.assertEqual((r[1]["fx"], r[1]["fxIcon"]), ("Now: Rainbow wave", "spark"))
        self.assertEqual(r[1]["color"], "Now: Rainbow wave. Picking a color replaces it.")

    def test_a_plain_color_says_so_and_the_color_tab_stays_quiet(self):
        r = run(([DESK, LAMP], ["lamp"]))
        self.assertEqual(r[0]["now"]["kind"], "color")
        self.assertEqual(r[0]["fx"], "Now: a color. Pick a look below.")
        self.assertIsNone(r[0]["color"])

    def test_a_group_with_the_same_look_names_it_and_a_mixed_group_says_so(self):
        same = light("wall2", "Wall 2", mode="effect", effect="rainbow")
        r = run(([WALL, same, LAMP], ["wall", "wall2"]), ([DESK, WALL], ["desk", "wall"]), ([WALL, LAMP], ["wall", "lamp"]))
        self.assertEqual(r[0]["fx"], "Now: Rainbow wave")
        self.assertEqual(r[1]["fx"], "Now: different looks")
        self.assertEqual(r[1]["color"], "Now: different looks. Picking a color replaces them.")
        self.assertEqual(r[2]["fx"], "Now: different looks")          # (a look and a color are different too)

    def test_all_lights_are_the_target_when_nothing_is_selected(self):
        r = run(([DESK, WALL, LAMP], None), ([DESK], None), ([], None))
        self.assertEqual(r[0]["fx"], "Now: different looks")
        self.assertEqual(r[1]["fx"], "Now: Light show")
        self.assertIsNone(r[2]["fx"])                                  # (no lights: nothing to say)

    def test_same_as_another_light_names_the_light_it_follows(self):
        r = run(([DESK, COPY], ["copy"]))
        self.assertEqual(r[0]["fx"], "Now: Same as Desk strip")
        self.assertEqual(r[0]["color"], "Now: Same as Desk strip. Picking a color replaces it.")

    def test_a_built_in_effect_is_named_too(self):
        r = run(([NATIVE], ["nat"]))
        self.assertEqual(r[0]["fx"], "Now: Northern lights")


class MarkupTests(unittest.TestCase):
    def test_the_lines_sit_in_the_tabs_the_find_field_stays_first(self):
        tab = INDEX[INDEX.index('<section id="tab-effects"'):INDEX.index('<section id="tab-native"')]
        self.assertLess(tab.index('id="fx-find-input"'), tab.index('id="fx-now"'))
        self.assertLess(tab.index('id="fx-now"'), tab.index('id="fx-speed"'))
        color = INDEX[INDEX.index('<section id="tab-color"'):INDEX.index('<section id="tab-effects"')]
        self.assertLess(color.index('id="color-now"'), color.index('class="wheel-wrap"'))

    def test_the_tabs_draw_their_line_and_a_plain_color_has_no_speed(self):
        self.assertIn("renderColorNow();", APP[APP.index("function renderColor()"):APP.index("/* ---- synced effects tab")])
        body = APP[APP.index("function renderEffects()"):APP.index("function renderFollowCard")]
        self.assertIn("renderNow(now);", body)
        self.assertRegex(body, r'now\.kind === "color" \? "none"')

    def test_the_active_card_is_pressed_and_says_on(self):
        build = APP[APP.index("function buildEffects()"):APP.index("/* ===== find a look")]
        self.assertIn('class: "fx-on", "aria-hidden": "true", text: "On"', build)     # (a screen reader has aria-pressed)
        body = APP[APP.index("function renderEffects()"):APP.index("function renderFollowCard")]
        self.assertIn('card.setAttribute("aria-pressed"', body)
        self.assertIn('.fx-card[aria-pressed="true"] .fx-on { display: block; }', CSS)
        self.assertIn(".fx-on { display: none;", CSS)


if __name__ == "__main__":
    unittest.main()
