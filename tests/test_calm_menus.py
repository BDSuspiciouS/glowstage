"""Three windows that are easy to read: a preset's own menu, Setup's Change keys and the "?" list of keys.

Each is drawn by calm_menus_runner.js with the page's own h() and openModal (glowstage/ui), over a small stand-in for
the app that keeps the preset list and the hotkeys."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

RUNNER = Path(__file__).with_name("calm_menus_runner.js")
PRESETS = [{"name": "Rainbow"}, {"name": "Desk", "yours": True, "ids": []}, {"name": "Focus"},
           {"name": "Cozy", "yours": True}, {"name": "Night", "yours": True}]


def key(ident, label, keys="", section="actions", default=None, taken=False, **more):
    return {"id": ident, "label": label, "key": keys, "default": keys if default is None else default, "taken": taken,
            "section": section, **more}


def keys(**changes):
    """The actions as hotkeys.py lists them, in short; changes: id → fields to change."""
    out = [key("lights", "All lights on or off", "Ctrl+Alt+Shift+L"), key("pc_power", "The PC's lights on or off"),
           key("brighter", "Brighter", "Ctrl+Alt+Shift+Up"), key("darker", "Darker", "Ctrl+Alt+Shift+Down"),
           key("next_preset", "Next preset"), key("focus", "Focus timer: start it, or stop it"),
           key("breathe", "Breathing exercise: start it, or stop it")]
    out += [key(f"preset_{n}", f"Preset {n}", f"Ctrl+Alt+Shift+{n}", "positions", detail=f"Look {n}") for n in range(1, 10)]
    out += [key("preset:Cozy", "Cozy", "Ctrl+Alt+C", "named", default="")]
    for row in out:
        row.update(changes.get(row["id"], {}))
    return out


def run(case):
    p = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert p.returncode == 0, p.stderr
    states = json.loads(p.stdout)
    for state in states:
        for bad in ("[object", "undefined", "NaN"):
            assert bad not in state["text"] + state["title"] + state["error"], (bad, state["text"])
    return states


def menu(*steps, name="Cozy", **more):
    return run({"dialog": "menu", "menu": name, "presets": PRESETS, "steps": list(steps), **more})


def change(*steps, **more):
    return run({"dialog": "change", "presets": PRESETS, "keys": more.pop("keys", None) or keys(), "steps": list(steps), **more})


def renames(state):
    return [c[1:] for c in state["calls"] if c[0] == "rename_preset"]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class APresetsMenu(unittest.TestCase):
    def test_what_it_shows_and_in_what_order(self):
        s = menu()[0]
        self.assertEqual([b.split("A ")[0] for b in s["buttons"]][:3], ["Rename", "Save my lights into itIt gets your lights as they are now", "Make a copy"])
        self.assertEqual(s["folds"], [["Share or start it from elsewhere", False]])
        self.assertEqual(s["aside"], ["Delete…"])
        self.assertEqual((s["ok"], s["cancel"]), ("Done", False))
        self.assertIn("Number 4 of 5", s["status"])
        self.assertIn("Sets every light", s["text"])
        self.assertIn("Rename", s["disabled"])

    def test_the_key_is_named_only_when_it_works(self):
        by_key = [key("preset:Cozy", "Cozy", "Ctrl+Alt+C", "named")]
        self.assertIn("Ctrl+Alt+C switches it on", menu(keys=by_key, hotkeys=True)[0]["text"])
        self.assertNotIn("switches it on", menu(keys=by_key, hotkeys=False)[0]["text"])
        self.assertNotIn("switches it on", menu(keys=[dict(by_key[0], taken=True)], hotkeys=True)[0]["text"])

    def test_rename_by_its_button(self):
        _, typed, done = menu(["type", "Warm"], ["press", "Rename"])
        self.assertNotIn("Rename", typed["disabled"])
        self.assertEqual(renames(done), [["Cozy", "Warm"]])
        self.assertEqual((done["open"], done["title"]), (True, "Warm"))
        self.assertIn("Rename", done["disabled"])
        self.assertIn("Renamed to Warm", done["toasts"])

    def test_rename_with_enter(self):
        s = menu(["type", "Warm"], ["key", "Enter"])[-1]
        self.assertEqual((renames(s), s["open"]), ([["Cozy", "Warm"]], True))

    def test_done_saves_a_name_that_was_not_saved(self):
        s = menu(["type", "Warm"], ["done"])[-1]
        self.assertEqual((renames(s), s["open"]), ([["Cozy", "Warm"]], False))
        self.assertEqual(renames(menu(["done"])[-1]), [])

    def test_a_name_that_is_not_accepted_stays_and_says_why(self):
        s = menu(["type", "Focus"], ["done"])[-1]
        self.assertTrue(s["open"])
        self.assertIn("already a preset", s["error"])
        s = menu(["type", "  "], ["press", "Rename"])[-1]
        self.assertEqual(s["error"], "Give the preset a name.")

    def test_escape_puts_the_old_name_back_first_and_closing_says_it_was_not_saved(self):
        _, _, once, twice = menu(["type", "Warm"], ["key", "Escape"], ["key", "Escape"])
        self.assertEqual((once["open"], once["input"]), (True, "Cozy"))
        self.assertFalse(twice["open"])
        self.assertIn("Not renamed: it's still Cozy", menu(["type", "Warm"], ["escape"])[-1]["toasts"])

    def test_a_typed_name_goes_first_with_what_you_choose(self):
        s = menu(["type", "Warm"], ["press", "Save my lights into it"])[-1]
        self.assertEqual([c[:2] for c in s["calls"]], [["rename_preset", "Cozy"], ["save_preset", "Warm"]])
        self.assertFalse(s["open"])

    def test_saved_over_it_says_so_with_the_way_back(self):
        _, saved, back = menu(["press", "Save my lights into it"], ["way"])
        self.assertEqual((saved["toasts"][-1], saved["way"]), ("Cozy now has your lights as they are", "Undo"))
        self.assertEqual(back["calls"][-1], ["undo_preset"])
        self.assertEqual((back["toasts"][-1], back["way"]), ("Cozy is back as it was", ""))

    def test_delete_asks_first_and_says_so_with_the_way_back(self):
        _, asked, gone, back = menu(["press", "Delete…"], ["done"], ["way"])
        self.assertEqual((asked["title"], asked["open"], asked["calls"]), ("Delete “Cozy”?", True, []))
        self.assertEqual((gone["open"], gone["calls"]), (False, [["delete_preset", "Cozy"]]))
        self.assertEqual((gone["toasts"][-1], gone["way"]), ("Deleted Cozy", "Undo"))
        self.assertEqual((back["calls"][-1], back["toasts"][-1]), (["undo_preset"], "Cozy is back as it was"))

    def test_a_move_saves_the_typed_name_and_the_window_says_it(self):
        s = menu(["type", "Warm"], ["press", "Move earlier"])[-1]
        self.assertEqual((s["title"], s["open"]), ("Warm", True))
        self.assertEqual([c[0] for c in s["calls"]], ["rename_preset", "move_preset"])

    def test_moving_twice_in_a_row_keeps_the_window_and_the_focus(self):
        _, one, two = menu(["press", "Move earlier"], ["press", "Move earlier"], name="Night")
        self.assertEqual(one["presets"], ["Rainbow", "Desk", "Focus", "Night", "Cozy"])
        self.assertIn("Number 4 of 5", one["status"])
        self.assertEqual(one["focus"], "Move earlier")
        self.assertEqual(two["presets"], ["Rainbow", "Night", "Desk", "Focus", "Cozy"])
        self.assertIn("Number 2 of 5", two["status"])
        self.assertTrue(two["open"])
        self.assertEqual(two["toasts"], [])         # (the line says it; no message per press)
        # (first of your own now: earlier is off, and the focus is on its neighbour)
        self.assertIn("Move earlier", two["disabled"])
        self.assertEqual(two["focus"], "Move to the top")

    def test_to_the_top_switches_off_and_hands_the_focus_on(self):
        s = menu(["press", "Move to the top"], name="Night")[-1]
        self.assertEqual(s["presets"][0], "Night")
        self.assertIn("Move to the top", s["disabled"])
        self.assertEqual(s["focus"], "Move later")

    def test_a_copy_opens_its_own_menu_and_the_other_ways_still_call(self):
        self.assertEqual(menu(["press", "Make a copy"])[-1]["title"], "Cozy copy")
        for button, call in (("Copy as a code", ["copy code", "Cozy"]), ("Copy command", ["copy command", "Cozy"]),
                             ("Desktop shortcut", ["preset_shortcut", "Cozy"])):
            self.assertIn(call, menu(["press", button])[-1]["calls"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ChangeKeys(unittest.TestCase):
    NINE = "Your first nine presets · Ctrl+Alt+Shift+1 to 9"

    def test_what_has_a_key_is_in_view_and_the_rest_is_folded(self):
        s = change()[0]
        self.assertEqual(s["headings"], ["Your keys"])
        self.assertEqual(s["rows"], ["All lights on or off", "Brighter", "Darker", self.NINE, "Cozy"])
        self.assertEqual(s["folds"][1], ["More: next preset, focus timer, breathing exercise…", False])
        self.assertIn("The PC's lights on or off", s["allRows"])
        self.assertTrue(s["find"])
        self.assertIn("Add a key for a preset", s["text"])

    def test_change_shows_the_nine(self):
        s = change(["press", "Change the keys of your first nine presets"])[-1]
        self.assertIn("Preset 1Look 1", s["rows"])
        self.assertIn("Preset 9Look 9", s["rows"])
        self.assertEqual(s["focus"], "preset_1")

    def test_nine_keys_that_are_not_the_defaults_are_nine_rows(self):
        s = change(keys=keys(preset_3={"key": "Ctrl+Alt+3"}))[0]
        self.assertNotIn(self.NINE, s["rows"])
        self.assertIn("Preset 3Look 3", s["rows"])

    def test_a_row_stays_where_it_is(self):
        s = change(["combo", "next_preset", "N"], ["press", "Clear the key for Darker"])
        self.assertNotIn("Next preset", s[1]["rows"])               # (still behind the line, now with its key)
        self.assertEqual(s[1]["allRows"].index("Next preset"), s[0]["allRows"].index("Next preset"))
        self.assertIn(["set_hotkey", "next_preset", "Ctrl+Alt+N"], s[1]["calls"])
        self.assertIn("Darker", s[2]["rows"])
        self.assertEqual(s[2]["focus"], "darker")

    def test_a_preset_you_add_is_in_view(self):
        s = change(["add", "Focus"])[-1]
        self.assertIn("Focus", s["rows"])
        self.assertEqual(s["focus"], "preset:Focus")

    def test_a_taken_key_is_on_top(self):
        s = change(keys=keys(focus={"key": "Ctrl+Alt+F", "taken": True}), hotkeys=True)[0]
        self.assertEqual(s["headings"], ["Check these keys", "Your keys"])
        self.assertEqual(s["rows"][0], "Focus timer: start it, or stop it")
        self.assertIn("Another program already has this key", s["text"])
        # (also one of the nine: then they are not one line)
        s = change(keys=keys(preset_2={"taken": True}), hotkeys=True)[0]
        self.assertEqual(s["rows"][0], "Preset 2Look 2")
        self.assertNotIn(self.NINE, s["rows"])

    def test_find_searches_the_folded_part_too_with_every_word(self):
        _, found, key_text, none, cleared = change(["type", "timer focus"], ["type", "shift+l"], ["type", "zebra"], ["key", "Escape"])
        self.assertEqual(found["rows"], ["Focus timer: start it, or stop it"])
        self.assertIn("1 action", found["status"])
        self.assertEqual(key_text["rows"], ["All lights on or off"])
        self.assertEqual(none["rows"], [])
        self.assertIn("No action is called that", none["status"])
        self.assertTrue(cleared["open"])
        self.assertIn(self.NINE, cleared["rows"])

    def test_no_find_field_for_a_short_list(self):
        self.assertFalse(change(keys=keys()[:12])[0]["find"])

    def test_the_switch_is_the_setting(self):
        start, on, off = change(["switch", True], ["switch", False])
        self.assertEqual(start["switches"], [["Hotkeys from any program", False]])
        self.assertEqual((on["setting"], on["switches"][0][1]), (True, True))
        self.assertIn(["set_setting", "hotkeys", True], on["calls"])
        self.assertEqual((off["setting"], off["switches"][0][1]), (False, False))
        # (paused when the window opened; switching does not resume them behind the window's back)
        self.assertNotIn(["resume_hotkeys"], off["calls"])

    def test_a_refused_switch_goes_back(self):
        s = change(["switch", True], refuse=True)[-1]
        self.assertEqual((s["setting"], s["switches"][0][1]), (False, False))
        self.assertIn("Couldn't save that", s["toasts"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheListOfKeys(unittest.TestCase):
    def shortcuts(self, *steps, **more):
        return run({"dialog": "keys", "keys": keys(), "steps": list(steps), **more})

    def test_two_keys_that_belong_together_share_a_line(self):
        s = self.shortcuts()[0]
        self.assertIn("Z  Shift+Z", s["text"])
        self.assertIn("Ctrl+Alt+Shift+Up / Down", s["text"])
        self.assertEqual(s["headings"], ["In this window", "From any program"])

    def test_switch_on_is_there_only_while_they_are_off(self):
        off, on = self.shortcuts(["press", "Switch on the hotkeys"])
        self.assertIn("Off now", off["text"])
        self.assertTrue(on["setting"])
        self.assertIn("On: they work in games", on["text"])
        self.assertNotIn("Switch on the hotkeys", on["buttons"])
        self.assertNotIn("Switch on the hotkeys", self.shortcuts(hotkeys=True)[0]["buttons"])


if __name__ == "__main__":
    unittest.main()
