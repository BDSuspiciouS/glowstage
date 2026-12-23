"""A look's settings stay in sight while you try looks: once the top part of the Effects tab has scrolled away, a slim bar
under the sticky head holds the look's name, its speed and "Settings". And the Built-in effects tab speaks the same
language: "Find an effect", a "Now" line, "On" on the effect that runs, speed and palette only while one runs. The code
(glowstage/ui/app.js, with its own h()) runs with Node (tests/look_bar_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "look_bar_runner.js"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")

SUNSET = {"kind": "look", "name": "Sunset"}


def run(**job):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(job), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    for wrong in ("[object", "undefined", "NaN"):
        assert wrong not in out, out
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TheBar(unittest.TestCase):
    def test_it_shows_only_once_the_speed_has_scrolled_under_the_head(self):
        r = run(bar=[{"look": SUNSET, "speed": True, "scroll": 0}, {"scroll": 60}, {"scroll": 80}, {"scroll": 900},
                     {"scroll": 0}])["bar"]
        self.assertEqual([s["shown"] for s in r], [False, False, True, True, False])
        self.assertEqual((r[2]["name"], r[2]["slider"], r[2]["label"]), ("Sunset", True, "Settings of Sunset"))
        # (the room for it counts before it shows: a jump from the top must not end under it)
        self.assertEqual({s["pad"] for s in r}, {"124px"})

    def test_a_look_without_speed_keeps_the_name_and_settings(self):
        r = run(bar=[{"look": SUNSET, "speed": False, "shows": ["#tab-effects .pulse"], "scroll": 50}])["bar"][0]
        self.assertEqual((r["shown"], r["slider"]), (True, False))

    def test_only_a_look_with_something_to_set_has_one(self):
        steps = [{"look": {"kind": "color"}, "speed": True}, {"look": {"kind": "mixed"}, "speed": True},
                 {"look": SUNSET, "speed": True, "mode": "native"}, {"look": SUNSET},
                 {"look": SUNSET, "colors": True}, {"look": SUNSET, "shows": ["#fx-follow"]}]
        r = run(bar=[{**s, "scroll": 900} for s in steps])["bar"]
        self.assertEqual([s["shown"] for s in r], [False, False, False, False, True, True])
        self.assertEqual(r[0]["pad"], "84px")

    def test_it_follows_another_look_at_once(self):
        r = run(bar=[{"look": SUNSET, "speed": True, "scroll": 900}, {"look": {"kind": "look", "name": "Rain"}, "speed": True,
                     "scroll": 900}, {"look": {"kind": "color"}, "scroll": 900}])["bar"]
        self.assertEqual([(s["shown"], s["name"]) for s in r[:2]], [(True, "Sunset"), (True, "Rain")])
        self.assertFalse(r[2]["shown"])

    def test_the_two_speed_sliders_are_one_setting(self):
        r = run(bar=[{"input": 80, "from": "#fx-bar-speed"}, {"input": 20, "from": "#fx-speed"}])["bar"]
        self.assertEqual(r[0]["values"], ["80", "80"])
        self.assertEqual(r[1]["values"], ["20", "20"])
        self.assertEqual(r[0]["sent"], [{"speed": 80, "key": "speed"}])       # (the same send, so the same throttle)
        self.assertEqual(r[0]["said"][0], "80 percent")                        # (the other one says it too)
        body = APP[APP.index("function renderEffects()"):APP.index("function renderFollowCard")]
        self.assertIn("if (s !== held) s.value = held ? held.value : st.speed; rangeText(s);", body)

    def test_settings_goes_back_to_the_top_with_the_keyboard(self):
        r = run(bar=[{"look": SUNSET, "speed": True, "scroll": 900}, {"focus": "#fx-bar-settings", "settings": True},
                     {"scroll": 0}])["bar"]
        self.assertEqual((r[1]["focus"], r[1]["to"]), ("#fx-now", {"top": 0, "behavior": "auto"}))
        self.assertEqual((r[2]["shown"], r[2]["focus"]), (False, "#fx-now"))

    def test_a_bar_that_goes_never_takes_the_keyboard_with_it(self):
        for held, lands in (("#fx-bar-speed", "#fx-speed"), ("#fx-bar-settings", "#fx-now")):
            r = run(bar=[{"look": SUNSET, "speed": True, "scroll": 900}, {"focus": held, "scroll": 0}])["bar"]
            self.assertEqual(r[1]["focus"], lands)
        r = run(bar=[{"look": SUNSET, "speed": True, "scroll": 900},
                     {"focus": "#fx-bar-speed", "look": SUNSET, "colors": True, "scroll": 900}])["bar"]
        self.assertEqual((r[1]["shown"], r[1]["focus"]), (True, "#fx-bar-settings"))


def light(kind="wled", **state):
    return {"id": kind, "name": kind, "kind": kind, "online": True, "hasNative": True,
            "state": {"mode": "color", "native": None, "palette": None, "speed": 50, **state}}


OPTIONS = {"effects": [{"id": "66", "name": "Fire 2012"}, {"id": "9", "name": "Rainbow"}], "palettes": [{"id": 1, "name": "Party"}]}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class BuiltInEffects(unittest.TestCase):
    def test_nothing_of_theirs_runs(self):
        r = run(native=[{"device": light(mode="effect"), "options": OPTIONS, "opened": True}])["native"][0]
        self.assertEqual((r["now"], r["muted"]), ("Effects the light runs by itself.", True))
        self.assertEqual((r["speed"], r["palette"], r["pressed"], r["scrolled"]), (False, False, [], []))

    def test_the_one_that_runs_is_named_marked_and_brought_into_view_once(self):
        step = {"device": light(mode="native", native="66"), "options": OPTIONS}
        r = run(native=[{**step, "opened": True}, step])["native"]
        self.assertEqual((r[0]["now"], r[0]["muted"]), ("Now: Fire 2012", False))
        self.assertEqual(r[0]["pressed"], ["Fire 2012On"])          # ("On" is in every item; CSS shows it on this one)
        self.assertEqual((r[0]["speed"], r[0]["palette"], r[0]["scrolled"], r[1]["scrolled"]), (True, True, ["66"], []))

    def test_speed_and_palette_go_when_it_stops_and_the_keyboard_stays_in_the_tab(self):
        r = run(native=[{"device": light(mode="native", native="66"), "options": OPTIONS},
                        {"device": light(), "options": OPTIONS, "focus": "#native-speed"}])["native"]
        self.assertEqual((r[1]["speed"], r[1]["palette"], r[1]["focus"]), (False, False, "#native-search"))

    def test_the_list_stays_under_the_pointer_when_speed_and_palette_come_and_go(self):
        idle, runs = ({"device": light(**state), "options": OPTIONS} for state in ({}, {"mode": "native", "native": "66"}))
        r = run(native=[idle, idle, runs, runs, idle])["native"]
        self.assertEqual([x["tools"] for x in r], [False, False, True, True, False])
        first = r[0]["tabScroll"]                          # (the list was just made: nothing to hold still yet)
        self.assertEqual([x["tabScroll"] - first for x in r], [0, 0, 78, 78, 0])

    def test_kinds_without_a_speed_stay_without(self):
        for kind in ("nanoleaf", "qmk"):
            r = run(native=[{"device": light(kind, mode="native", native="9"), "options": {**OPTIONS, "palettes": []}}])["native"][0]
            self.assertEqual((r["now"], r["speed"], r["palette"]), ("Now: Rainbow", False, False))


class Markup(unittest.TestCase):
    def test_the_bar_lies_over_the_list_in_the_sticky_head(self):
        head = INDEX[INDEX.index('<div id="fx-head"'):INDEX.index('<p id="fx-now"')]
        for part in ('id="fx-bar"', 'id="fx-bar-speed" min="1" max="100" aria-label="Speed"', ">Settings</button>"):
            self.assertIn(part, head)
        rule = CSS[CSS.index(".fx-bar {"):].split("}")[0]
        for part in ("position: absolute", "top: 100%", "height: 40px"):
            self.assertIn(part, rule)
        self.assertIn("const FX_BAR_HIGH = 40;", APP)
        self.assertIn('.fx-bar[hidden], .fx-bar input[hidden] { display: none; }', CSS)
        # (focus on the head's controls doesn't scroll the list: they lie inside the scroll padding)
        self.assertIn(".fx-head input, .fx-head button { scroll-margin-top: -200px; }", CSS)

    def test_the_color_code_is_never_cut_off(self):
        """A panel of 300 px (a window of 1024) showed "#7C4I": the button beside the box took its room."""
        row = INDEX[INDEX.index('<div class="field-row hex-row">'):]
        self.assertLess(row.index('id="hex"'), row.index('id="eyedropper"'))
        self.assertIn(".hex-row .hex-input { flex: 1 1 92px;", CSS)
        self.assertIn(".hex-row { flex-wrap: wrap;", CSS)

    def test_the_built_in_tab_says_it_like_the_effects_tab(self):
        tab = INDEX[INDEX.index('<section id="tab-native"'):]
        self.assertIn('placeholder="Find an effect" aria-label="Find an effect"', tab)
        self.assertNotIn("Search effects", INDEX)
        self.assertLess(tab.index('id="native-search"'), tab.index('id="native-now"'))
        self.assertIn('.native-item[aria-pressed="true"] .fx-on { display: block; }', CSS)


if __name__ == "__main__":
    unittest.main()
