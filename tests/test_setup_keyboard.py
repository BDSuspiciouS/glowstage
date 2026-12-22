"""Setup → Keyboard: the hotkeys and the keys that light up on your keyboard, on a tab of their own. The tab is drawn with
the page's own h() from the real glowstage/ui/setup.js (tests/setup_keyboard_runner.js, run with Node)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_keyboard_runner.js"
COMMANDS = (ROOT / "glowstage" / "ui" / "commands.js").read_text(encoding="utf-8")

MOVED = ["hotkeys", "change-keys", "lock-keys", "mic-mute", "signal-keys", "volume-keys", "timer-keys", "game-keys", "hotkey-glow"]
BOARD = {"id": "kb", "name": "GX87", "keys": True, "state": {"on": True, "mode": "color"}}
STRIP = {"id": "desk", "name": "Desk strip", "keys": False, "state": {}}
KEYS = [{"id": "power", "label": "All lights on or off", "key": "Ctrl+Alt+Shift+L"}]
MANY = KEYS + [{"id": f"x{i}", "label": f"Thing {i}", "key": f"Ctrl+Alt+{i}"} for i in range(9)]
ON = {"hotkeys": True, "hotkey_keys_glow": True, "lock_keys": True, "mic_mute_key": "pause", "signal_keys": True,
      "volume_keys": True, "timer_keys": True, "game_keys": True}


def draw(**case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheTab(unittest.TestCase):
    CASES = [{"settings": s, "devices": d, "keys": KEYS} for s in ({}, ON, {**ON, "hotkeys": False}) for d in ([], [BOARD, STRIP])]

    def test_every_moved_row_is_there_once_in_view_and_not_on_app(self):
        for case in self.CASES:
            with self.subTest(case=case):
                r = draw(**case)
                for key in MOVED:
                    self.assertEqual(r["marks"].count(key), 1, key)
                    self.assertIn(key, r["inView"], key)
                    self.assertNotIn(key, r["appMarks"], key)

    def test_no_text_is_a_slip_of_the_program(self):
        for case in self.CASES:
            with self.subTest(case=case):
                for text in draw(**case)["said"]:
                    self.assertNotRegex(text, r"\[object|\bundefined\b|\bNaN\b|^(null|false|true)$")

    def test_painting_is_offered_for_each_keyboard_that_can_be_painted(self):
        r = draw(devices=[BOARD, STRIP])
        self.assertEqual(r["paint"], ["Paint the keys…"])
        self.assertEqual(r["hints"], [])                       # (no line about a keyboard that isn't there)
        second = {**BOARD, "id": "kb2", "name": "Razer"}
        self.assertEqual(draw(devices=[BOARD, second])["paint"], ["Paint GX87…", "Paint Razer…"])

    def test_without_such_a_keyboard_one_line_says_so_and_what_you_switched_on_stays(self):
        for devices in ([], [STRIP], [{**BOARD, "hidden": True}]):
            with self.subTest(devices=devices):
                r = draw(settings=ON, devices=devices, keys=KEYS)
                self.assertEqual(r["paint"], [])
                self.assertEqual(len(r["hints"]), 1, r["hints"])
                self.assertIn("a keyboard whose keys Glowstage can color one by one", r["hints"][0])
                self.assertTrue(set(MOVED) <= set(r["inView"]))

    def test_the_first_painted_key_switches_the_keyboard_to_its_look(self):
        self.assertEqual(draw(devices=[BOARD], press="Paint the keys…")["calls"], [["openPaintKeys", "kb"]])      # (only looking changes nothing)
        r = draw(devices=[BOARD], press="Paint the keys…", paint=True)
        self.assertEqual(r["calls"], [["openPaintKeys", "kb"],
                                      ["send", ["kb"], {"mode": "effect", "on": True, "effect": "my_keyboard"}, "fx", True]])
        running = {**BOARD, "state": {"on": True, "mode": "effect", "effect": "my_keyboard"}}
        self.assertEqual(draw(devices=[running], press="Paint the keys…", paint=True)["calls"], [["openPaintKeys", "kb"]])

    def test_hotkeys_off_keeps_change_keys_in_view_and_says_the_glow_needs_them(self):
        r = draw(keys=KEYS, taken=[{"key": "Ctrl+Alt+Shift+L", "label": "All lights"}])
        self.assertEqual((r["keys"], r["hints"][:-1]), ([], []))     # (the one hint: no keyboard)
        self.assertIn("change-keys", r["inView"])
        self.assertTrue(any("Needs hotkeys from any program" in s for s in r["subs"]), r["subs"])
        self.assertEqual(draw(press="Change keys")["calls"], [["openHotkeys"]])

    def test_hotkeys_on_show_the_keys_and_the_warning(self):
        r = draw(settings={"hotkeys": True}, keys=KEYS, devices=[BOARD], taken=[{"key": "Ctrl+Alt+Shift+L", "label": "All lights"}])
        self.assertEqual(r["keys"], [["Ctrl+Alt+Shift+L", "All lights on or off"]])
        self.assertIn("Ctrl+Alt+Shift+L (All lights)", r["hints"][0])
        self.assertFalse(any("Needs hotkeys" in s for s in r["subs"]))

    def test_a_long_list_of_keys_is_behind_one_line(self):
        r = draw(settings={"hotkeys": True}, keys=MANY)
        self.assertEqual(len(r["keys"]), 10)
        self.assertIn("Show what each of your 10 hotkeys does", r["folds"])

    def test_each_row_has_a_short_name_and_one_line_and_its_choices_only_while_on(self):
        self.assertEqual(draw(devices=[BOARD])["folds"], [])
        r = draw(settings=ON, devices=[BOARD])
        self.assertEqual(r["folds"], ["Which locks, and their color", "Only during a call, and the color",
                                      "Which key shows which signal", "Color of the volume keys", "More keys, and their color"])
        for line in r["subs"]:
            self.assertLessEqual(len(line.split()), 20, line)

    def test_a_jump_to_a_moved_row_shows_the_keyboard_tab(self):
        for key in MOVED + ["paint-keys"]:
            with self.subTest(row=key):
                r = draw(tab="app", jump=key, devices=[BOARD], settings=ON)
                self.assertEqual(r["before"], {"keyboard": True, "app": False})
                self.assertEqual(r["after"], {"keyboard": False, "app": True, "tab": "keyboard"})

    def test_someone_whose_last_tab_was_app_still_opens_app(self):
        r = draw(tab="app", jump="theme")
        self.assertEqual(r["before"], {"keyboard": True, "app": False})
        self.assertEqual(r["after"]["tab"], "app")

    def test_search_finds_these_on_the_keyboard_tab(self):
        keys = re.findall(r'where: "Setup · Keyboard", go: "([^"]+)"', COMMANDS)
        self.assertEqual(sorted(set(keys)), sorted(MOVED + ["paint-keys"]))
        for key in MOVED:
            self.assertNotIn(f'where: "Setup · App", go: "{key}"', COMMANDS)


if __name__ == "__main__":
    unittest.main()
