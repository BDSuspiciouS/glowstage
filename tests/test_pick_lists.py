"""The dialogs where you tick lights or presets: Save as preset, Make a group, Lights in the show, Copy the look and
Presets in turn. Ticks (not switches), quick choices, a line that counts, and what each one asks of the app."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def light(ident, name, group, on=True, online=True):
    return {"id": ident, "name": name, "group": group, "online": online,
            "state": {"on": on, "color": "#ff8800", "brightness": 80}}


DEVICES = [light("s", "Strip", "room"), light("k", "Keyboard", "pc"), light("f", "Fan", "pc", on=False),
           light("l", "Lamp", "room", online=False)]
GROUPS = [{"name": "Desk", "ids": ["s", "k"]}, {"name": "Gone", "ids": ["zz"]}]


def run(dialog, *steps, **case):
    case = {"devices": DEVICES, "groups": GROUPS, **case, "dialog": dialog, "steps": [list(s) for s in steps]}
    p = subprocess.run([shutil.which("node"), str(HERE / "pick_lists_runner.js")], input=json.dumps(case),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr)
    r = json.loads(p.stdout)
    for text in [r["text"]] + [look["text"] for look in r["looks"]]:
        for bad in ("[object", "undefined", "NaN"):
            assert bad not in text, (bad, text)
    return r


LOOK = ("look",)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SaveAsPreset(unittest.TestCase):
    def test_closed_it_is_a_name_a_line_and_a_button(self):
        r = run("save", LOOK, ("type", "Preset name", "Night"), ("ok",))
        look = r["looks"][0]
        self.assertEqual((look["count"], look["open"], look["okOff"]), ("All 4 lights", "false", False))
        self.assertNotIn("Keyboard", look["text"])
        # (all of them, the ones in your PC first, as before)
        self.assertEqual(r["calls"], [["save_preset", "Night", ["k", "f", "s", "l"]]])

    def test_open_it_lists_the_lights_with_ticks(self):
        r = run("save", ("press", "Choose lights"), LOOK)["looks"][0]
        self.assertEqual((r["open"], r["switches"]), ("true", 0))
        self.assertEqual(r["headings"], ["In your PC", "In your room"])
        self.assertEqual(r["ticked"], ["Keyboard", "Fan", "Strip", "Lamp"])
        self.assertEqual(r["notes"], ["off", "offline"])
        self.assertEqual(r["quick"], ["All", "None", "In your PC", "In your room", "Desk"])

    def test_the_quick_choices_tick_exactly_those(self):
        r = run("save", ("press", "None"), LOOK, ("press", "In your PC"), LOOK, ("press", "Desk"), LOOK,
                ("press", "In your room"), LOOK, ("press", "All"), LOOK)["looks"]
        self.assertEqual([x["ticked"] for x in r], [[], ["Keyboard", "Fan"], ["Keyboard", "Strip"],
                                                    ["Strip", "Lamp"], ["Keyboard", "Fan", "Strip", "Lamp"]])
        self.assertEqual([x["count"] for x in r], ["No lights yet: tick at least one", "2 of 4 lights", "2 of 4 lights",
                                                   "2 of 4 lights", "All 4 lights"])
        self.assertEqual([x["okOff"] for x in r], [True, False, False, False, False])

    def test_fewer_lights_are_counted_and_sent(self):
        r = run("save", ("tick", "Fan", False), LOOK, ("type", "Preset name", "Night"), ("ok",))
        self.assertEqual(r["looks"][0]["count"], "3 of 4 lights")
        self.assertEqual(r["calls"], [["save_preset", "Night", ["k", "s", "l"]]])

    def test_nothing_ticked_is_refused(self):
        r = run("save", ("press", "None"), ("type", "Preset name", "Night"), ("ok",))
        self.assertEqual((r["answers"], r["calls"]), (["Choose at least one light."], []))

    def test_a_name_you_have_already_asks_first_and_can_be_undone(self):
        r = run("save", ("type", "Preset name", " Movie "), ("ok",), LOOK, ("ok",), presets=PRESETS)
        self.assertEqual(r["answers"], ["There is a preset called Movie already. Choose Replace preset to save over it.", True])
        self.assertEqual(r["looks"][0]["ok"], "Replace preset")
        self.assertEqual(r["calls"], [["save_preset", "Movie", ["k", "f", "s", "l"]]])
        self.assertEqual(r["said"], [["Replaced Movie", "Undo"]])

    def test_another_name_takes_the_question_back(self):
        r = run("save", ("type", "Preset name", "Movie"), ("ok",), ("type", "Preset name", "Beat"), LOOK, ("ok",),
                ("type", "Preset name", "Night"), ("ok",), presets=PRESETS)
        self.assertEqual(r["looks"][0]["ok"], "Save preset")
        self.assertEqual([a is True for a in r["answers"]], [False, False, True])
        self.assertEqual([c[1] for c in r["calls"]], ["Night"])
        self.assertEqual(r["said"], [["Saved Night", ""]])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class MakeAGroup(unittest.TestCase):
    def test_a_new_group_starts_empty(self):
        r = run("group", LOOK, ("tick", "Lamp", True), ("tick", "Keyboard", True), LOOK,
                ("type", "Group name", "Bed"), ("ok",))
        first, then = r["looks"]
        self.assertEqual((first["ticked"], first["okOff"], first["count"], first["switches"]),
                         ([], True, "No lights yet: tick at least one", 0))
        self.assertEqual((then["okOff"], then["count"]), (False, "2 of 4 lights"))
        self.assertEqual(r["calls"], [["create_group", "Bed", ["k", "l"]]])

    def test_an_existing_group_has_its_lights_ticked(self):
        r = run("group", LOOK, ("tick", "Fan", True), ("ok",), edit=0)
        self.assertEqual(r["looks"][0]["ticked"], ["Keyboard", "Strip"])
        self.assertEqual(r["calls"], [["set_group_lights", "Desk", ["k", "f", "s"]]])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class LightsInTheShow(unittest.TestCase):
    def test_what_is_unticked_sits_out(self):
        r = run("show", LOOK, ("tick", "Fan", False), ("ok",), excluded=["s"])
        self.assertEqual(r["looks"][0]["ticked"], ["Keyboard", "Fan", "Lamp"])
        self.assertEqual(r["calls"], [["set_show_excluded", ["s", "f"]]])

    def test_no_light_at_all_is_allowed(self):
        r = run("show", ("press", "None"), LOOK, ("ok",))
        look = r["looks"][0]
        self.assertEqual((look["count"], look["okOff"], look["switches"]), ("No lights ticked", False, 0))
        self.assertEqual(r["calls"], [["set_show_excluded", ["s", "k", "f", "l"]]])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class CopyTheLook(unittest.TestCase):
    def test_all_lights_needs_no_ticks(self):
        r = run("look", LOOK, ("ok",), **{"from": "s"})
        self.assertFalse(r["looks"][0]["okOff"])
        self.assertNotIn("Keyboard", r["looks"][0]["text"])
        self.assertEqual(r["calls"], [["use_look_on", "s", {"kind": "all"}, False]])

    def test_picked_lights(self):
        where = "Where to copy this look"
        r = run("look", ("choose", where, "lights"), LOOK, ("tick", "Lamp", True), ("tick", "Keyboard", True), LOOK,
                ("ok",), ("press", "None"), ("choose", where, "pc"), LOOK, **{"from": "s"}, locked=["k"])
        first, then, back = r["looks"]
        self.assertEqual((first["ticked"], first["okOff"], first["count"]), ([], True, "No lights yet: tick at least one"))
        self.assertEqual(first["notes"], ["left alone: changes because you pick it", "off", "offline"])
        self.assertEqual((then["okOff"], then["count"]), (False, "2 of 3 lights"))
        self.assertFalse(back["okOff"])
        self.assertEqual(r["calls"], [["use_look_on", "s", {"kind": "lights", "ids": ["k", "l"]}, False]])


def preset(name, effects=(), yours=False):
    return {"name": name, "effects": list(effects), "yours": yours}


PRESETS = [preset("Focus"), preset("Beat", ["music_pulse"]), preset("My desk", yours=True), preset("Movie")]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class PresetsInTurn(unittest.TestCase):
    def test_the_ticked_come_first_and_names_go_in_your_order(self):
        r = run("cycle", LOOK, ("tick", "My desk", True), LOOK, ("ok",), presets=PRESETS, last=["Movie", "Beat"])
        first, then = r["looks"]
        self.assertEqual(first["headings"], ["In turn", "Yours", "Lighting"])
        self.assertEqual(first["shown"], ["Beat", "Movie", "My desk", "Focus"])
        self.assertEqual(then["shown"], first["shown"])           # (a tick changes the tile, not its place)
        self.assertIn("3 presets, one after the other.", then["text"])
        self.assertEqual(r["calls"], [["start_cycle", ["Beat", "My desk", "Movie"], 10, False]])

    def test_one_tick_is_not_enough(self):
        r = run("cycle", ("tick", "Movie", False), LOOK, ("ok",), presets=PRESETS, last=["Movie", "Beat"])
        self.assertTrue(r["looks"][0]["okOff"])
        self.assertIn("Tick at least two presets.", r["looks"][0]["text"])
        self.assertEqual((r["answers"], r["calls"]), (["Tick at least two presets."], []))

    def test_find_a_preset_comes_with_a_long_list(self):
        self.assertNotIn("Find a preset", run("cycle", presets=PRESETS)["text"])
        many = PRESETS + [preset(f"Scene {i}") for i in range(9)]
        r = run("cycle", ("type", "Find a preset", "mov"), LOOK, ("type", "Find a preset", "zzz"), LOOK,
                ("type", "Find a preset", ""), ("ok",), presets=many, last=["Focus", "Beat"])
        found, nothing = r["looks"]
        self.assertEqual(found["shown"], ["Movie"])
        self.assertEqual(nothing["shown"], [])
        self.assertIn("No preset is called that", nothing["text"])
        self.assertIn("2 presets, one after the other.", nothing["text"])   # (hidden ones stay ticked)
        self.assertEqual(r["calls"][0][1], ["Focus", "Beat"])


if __name__ == "__main__":
    unittest.main()
