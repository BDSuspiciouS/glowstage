"""The phone page's Lights tab as a calm list (phone.html): one row per light and group with its color, name, state and switch, a switch
that works without opening the row, a tap on the row that opens its controls under it, one row open at a time, an open row that stays
open when the page redraws, the states for on, off, not answering and left alone, and the ARIA of the rows."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage.paths import UI_DIR

PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8").replace("\r\n", "\n")
STYLE = PHONE[PHONE.index("<style>"):PHONE.index("</style>")]
RUNNER = Path(__file__).parent / "phone_lights_runner.js"
NODE = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if os.path.exists(r"C:\Program Files\nodejs\node.exe") else None)

LIGHTS = [
    {"id": "desk", "name": "Desk strip", "on": True, "brightness": 80, "online": True, "color": "#ffb46b"},
    {"id": "lamp", "name": "Lamp", "on": False, "brightness": 40, "online": True, "color": "#ffffff"},
    {"id": "hall", "name": "Hallway", "on": True, "brightness": 60, "online": False, "color": "#ff0000"},
    {"id": "corner", "name": "Corner lamp", "on": True, "brightness": 100, "online": True, "locked": True, "color": "#f2f5ff"},
]
GROUPS = [{"key": "pc", "name": "PC", "on": True, "brightness": 80}, {"key": "room", "name": "Room", "on": False, "brightness": 50}]
STATE = {"lights": LIGHTS, "groups": GROUPS}


def rule(selector: str) -> str:
    return re.search(re.escape(selector) + r"\s*\{([^}]*)\}", STYLE).group(1)


def run(steps=None, state=None) -> dict:
    options = {"state": state or STATE, "steps": steps or []}
    done = subprocess.run([NODE, str(RUNNER), str(UI_DIR / "phone.html"), json.dumps(options)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    out = json.loads(done.stdout)
    if "crash" in out:
        raise AssertionError(out["crash"])
    return out


def row(snap, name, box="lights"):
    return next(r for r in snap[box] if r["name"] == name)


@unittest.skipUnless(NODE, "node is not installed")
class Rows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.start = run()["snapshots"][0]

    def test_one_row_per_light_with_its_color_name_state_and_switch(self):
        self.assertEqual([r["name"] for r in self.start["lights"]], ["Desk strip", "Lamp", "Corner lamp", "Hallway"])     # (one that needs you goes last)
        desk = row(self.start, "Desk strip")
        self.assertEqual(desk["dot"], "#ffb46b")                  # (the light's color now)
        self.assertEqual(desk["state"], "On · 80%")
        self.assertEqual(desk["sw"]["role"], "switch")
        self.assertEqual(desk["sw"]["checked"], "true")

    def test_groups_are_rows_too_with_a_name_a_state_and_a_switch(self):
        self.assertEqual([(r["name"], r["state"]) for r in self.start["groups"]], [("PC", "On · 80%"), ("Room", "Off")])
        for r in self.start["groups"]:
            self.assertEqual(r["sw"]["role"], "switch")
            self.assertIsNone(r["dot"])                           # (a group has no color of its own)
            self.assertIsNone(r["color"])

    def test_the_states_for_on_off_not_answering_and_left_alone(self):
        self.assertEqual(row(self.start, "Desk strip")["state"], "On · 80%")
        self.assertEqual(row(self.start, "Lamp")["state"], "Off")
        hall = row(self.start, "Hallway")
        self.assertEqual(hall["state"], "Not answering")
        self.assertTrue(hall["sw"]["disabled"])
        self.assertTrue(hall["color"]["disabled"])
        self.assertIn("problem", hall["stateClass"])              # (red, and also said in words)
        self.assertEqual(hall["dot"], "")                         # (no color for a light that does not answer)
        self.assertEqual(row(self.start, "Corner lamp")["state"], "Left alone · On · 100%")
        self.assertFalse(row(self.start, "Corner lamp")["sw"]["disabled"])     # (its own row still changes it)

    def test_a_light_that_does_not_answer_says_why_instead_of_a_dead_slider(self):
        hall = row(self.start, "Hallway")
        self.assertFalse(hall["slider"])
        self.assertEqual(hall["reason"], "Glowstage can't reach it. Check that it has power and is connected.")
        desk = row(self.start, "Desk strip")
        self.assertEqual((desk["slider"], desk["reason"]), (True, ""))

    def test_an_off_light_has_no_color_dot_and_a_disabled_slider(self):
        lamp = row(self.start, "Lamp")
        self.assertEqual(lamp["dot"], "")
        self.assertTrue(lamp["range"]["disabled"])
        self.assertEqual(lamp["num"], "off")

    def test_every_row_is_closed_at_first(self):
        for r in self.start["lights"] + self.start["groups"]:
            self.assertEqual(r["main"]["expanded"], "false")
            self.assertTrue(r["bodyHidden"])

    def test_the_brightness_and_color_are_still_there_under_the_row(self):
        desk = row(self.start, "Desk strip")
        self.assertEqual(desk["range"]["label"], "Brightness, Desk strip")
        self.assertEqual(desk["range"]["value"], 80)
        self.assertEqual(desk["color"]["label"], "Color of Desk strip")


@unittest.skipUnless(NODE, "node is not installed")
class Behaviour(unittest.TestCase):
    def test_the_switch_works_without_opening_the_row(self):
        snaps = run(["switch:light:lamp"])["snapshots"]
        self.assertEqual(snaps[-1]["requests"], [{"do": "light", "id": "lamp", "on": True}])
        self.assertTrue(all(r["main"]["expanded"] == "false" for r in snaps[-1]["lights"]))

    def test_a_group_switch_sends_the_group_action(self):
        snaps = run(["switch:group:room"])["snapshots"]
        self.assertEqual(snaps[-1]["requests"], [{"do": "group", "group": "room", "on": True}])

    def test_a_tap_on_the_row_opens_its_controls_and_a_second_tap_closes_them(self):
        snaps = run(["open:light:desk", "open:light:desk"])["snapshots"]
        opened = row(snaps[1], "Desk strip")
        self.assertEqual(opened["main"]["expanded"], "true")
        self.assertFalse(opened["bodyHidden"])
        self.assertEqual(opened["main"]["controls"], opened["bodyId"])
        self.assertEqual(snaps[1]["requests"], [])                 # (opening asks nothing of the PC)
        closed = row(snaps[2], "Desk strip")
        self.assertEqual(closed["main"]["expanded"], "false")
        self.assertTrue(closed["bodyHidden"])

    def test_one_row_is_open_at_a_time_across_lights_and_groups(self):
        snaps = run(["open:light:desk", "open:light:lamp", "open:group:pc"])["snapshots"]
        opened = lambda s: [r["name"] for r in s["lights"] + s["groups"] if r["main"]["expanded"] == "true"]
        self.assertEqual(opened(snaps[1]), ["Desk strip"])
        self.assertEqual(opened(snaps[2]), ["Lamp"])
        self.assertEqual(opened(snaps[3]), ["PC"])

    def test_an_open_row_stays_open_when_the_page_redraws(self):
        snaps = run(["open:light:desk", "state:" + json.dumps({"lights": [dict(LIGHTS[0], brightness=30)] + LIGHTS[1:]}), "poll"])["snapshots"]
        after = row(snaps[-1], "Desk strip")
        self.assertEqual(after["main"]["expanded"], "true")
        self.assertFalse(after["bodyHidden"])
        self.assertEqual(after["state"], "On · 30%")               # (the words are updated in place)

    def test_an_open_row_stays_open_when_the_rows_are_built_again_and_keeps_its_focus(self):
        renamed = [dict(LIGHTS[0], name="Desk strip 2")] + LIGHTS[1:]
        snaps = run(["open:light:desk", "focus:light:desk:range", "state:" + json.dumps({"lights": renamed}), "poll"])["snapshots"]
        after = row(snaps[-1], "Desk strip 2")
        self.assertEqual(after["main"]["expanded"], "true")        # (a new name builds the rows again: the open one is found again)
        self.assertEqual(snaps[-1]["focus"], "lights:Desk strip 2:range")

    def test_a_slider_that_is_held_is_not_rewritten_by_a_redraw(self):
        snaps = run(["open:light:desk", "slide:light:desk:55", "poll"])["snapshots"]
        self.assertEqual(row(snaps[-1], "Desk strip")["range"]["value"], "55")
        self.assertIn({"do": "light_brightness", "id": "desk", "value": 55}, snaps[-1]["requests"])

    def test_a_light_that_drops_off_keeps_its_place_until_the_tab_is_opened_again(self):
        gone = [dict(LIGHTS[0], online=False)] + LIGHTS[1:]
        snaps = run(["tab:lights", "state:" + json.dumps({"lights": gone}), "poll", "tab:home", "tab:lights"])["snapshots"]
        order = lambda s: [r["name"] for r in s["lights"]]
        self.assertEqual(order(snaps[3]), ["Desk strip", "Lamp", "Corner lamp", "Hallway"])
        self.assertEqual(row(snaps[3], "Desk strip")["state"], "Not answering")
        self.assertEqual(order(snaps[-1]), ["Lamp", "Corner lamp", "Desk strip", "Hallway"])

    def test_the_row_that_is_open_goes_when_its_light_goes(self):
        snaps = run(["open:light:lamp", "state:" + json.dumps({"lights": LIGHTS[:1]}), "poll", "state:" + json.dumps({"lights": LIGHTS}), "poll"])["snapshots"]
        self.assertEqual([r["main"]["expanded"] for r in snaps[-1]["lights"]], ["false"] * len(LIGHTS))

    def test_the_tab_has_no_lights_box_before_there_are_lights(self):
        snap = run(state={"lights": [], "groups": []})["snapshots"][0]
        self.assertTrue(snap["lightsHidden"])
        self.assertTrue(snap["groupsHidden"])


@unittest.skipUnless(NODE, "node is not installed")
class Aria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.start = run()["snapshots"][0]

    def test_the_row_is_a_button_named_by_its_name_and_state(self):
        desk = row(self.start, "Desk strip")
        self.assertEqual(desk["main"]["type"], "button")
        self.assertEqual(desk["main"]["expanded"], "false")
        self.assertIsNone(desk["main"]["label"])                   # (no label of its own: the name and the state are its name)
        self.assertEqual(desk["main"]["text"], "Desk strip: On · 80%")
        self.assertEqual(row(self.start, "Hallway")["main"]["text"], "Hallway: Not answering")

    def test_the_switch_is_a_separate_control_with_its_own_label(self):
        desk = row(self.start, "Desk strip")
        self.assertEqual(desk["sw"]["label"], "Desk strip on")
        self.assertEqual(row(self.start, "Lamp")["sw"]["checked"], "false")
        self.assertEqual(row(self.start, "PC", "groups")["sw"]["label"], "PC lights on")

    def test_the_switch_is_not_inside_the_row_button(self):
        build = PHONE[PHONE.index("function makeRow("):PHONE.index("function rowState(")]
        self.assertIn("main.append(name, sep, state)", build)
        self.assertIn("top.append(main, sw)", build)               # (a button inside a button is not allowed)
        self.assertIn('sep.className = "sr-only"', build)          # (a screen reader hears "Desk strip: On · 80%")


class Look(unittest.TestCase):
    def px(self, css: str, prop: str) -> int:
        return int(re.search(prop + r":\s*(\d+)px", css).group(1))

    def test_a_row_is_at_least_48_px_and_its_controls_44(self):
        self.assertGreaterEqual(self.px(rule(".item-top"), "min-height"), 48)
        self.assertGreaterEqual(self.px(rule(".item-main"), "min-height"), 48)
        self.assertGreaterEqual(self.px(rule("\n  .switch"), "height"), 44)
        self.assertGreaterEqual(self.px(rule(".chip"), "min-height"), 44)       # (the color button under a row)

    def test_the_row_has_a_visible_focus_and_a_chevron_that_turns(self):
        self.assertIn(".item-main:focus-visible", STYLE)
        self.assertIn(":focus-visible { outline: 2px solid var(--text)", STYLE)
        self.assertIn(".item-main[aria-expanded=true]::after", STYLE)

    def test_a_closed_body_is_really_hidden_and_the_state_that_does_not_answer_is_not_color_alone(self):
        self.assertIn(".item-body[hidden] { display: none; }", STYLE)
        self.assertIn(".state.problem", STYLE)

    def test_the_tab_keeps_its_ids_and_its_one_heading(self):
        panel = PHONE[PHONE.index('<div id="panel-lights"'):PHONE.index('<div id="panel-more"')]
        for needle in ('id="groups-box"', 'id="groups"', 'id="lights-box"', 'id="lights"', 'id="lights-empty"'):
            self.assertIn(needle, panel)
        self.assertEqual(re.findall(r"<h2[^>]*>([^<]+)</h2>", panel), ["Lights"])


if __name__ == "__main__":
    unittest.main()
