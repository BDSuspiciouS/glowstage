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

    def test_every_moved_row_is_there_once_and_not_on_app(self):
        for case in self.CASES:
            with self.subTest(case=case):
                r = draw(**case)
                board, on = bool(case["devices"]), bool(case["settings"])
                for key in MOVED:
                    # (without a keyboard to color, only what a light shows too and what is switched on)
                    there = board or on or key in ("hotkeys", "change-keys", "mic-mute")
                    self.assertEqual(r["marks"].count(key), 1 if there else 0, key)
                    self.assertNotIn(key, r["appMarks"], key)
                    # (the two rows that belong to the hotkeys are inside their line)
                    if there:
                        self.assertEqual(key in r["inView"], key not in ("change-keys", "hotkey-glow"), key)

    def test_hotkeys_then_painting_then_the_list_with_what_is_on_first(self):
        r = draw(devices=[BOARD])
        self.assertEqual([x["key"] for x in r["lines"]], ["hotkeys", "paint-keys", "lock-keys", "mic-mute", "signal-keys",
                                                        "volume-keys", "timer-keys", "game-keys"])
        self.assertEqual({x["group"] for x in r["lines"]}, {""})                # (nothing on: the list just starts)
        r = draw(devices=[BOARD], settings={"volume_keys": True, "mic_mute_key": "pause"})
        self.assertEqual([(x["group"], x["key"]) for x in r["lines"]], [
            ("", "hotkeys"), ("", "paint-keys"), ("On", "mic-mute"), ("On", "volume-keys"),
            ("You can also switch on", "lock-keys"), ("You can also switch on", "signal-keys"),
            ("You can also switch on", "timer-keys"), ("You can also switch on", "game-keys")])

    def test_a_switch_does_not_move_its_line_while_you_look(self):
        before = draw(tab="keyboard", devices=[BOARD], settings={"lock_keys": True})
        after = draw(tab="keyboard", devices=[BOARD], settings={"lock_keys": True}, then={"lock_keys": False, "game_keys": True})
        self.assertEqual([(x["group"], x["key"]) for x in after["lines"]], [(x["group"], x["key"]) for x in before["lines"]])
        # (from another tab it is put in order again)
        other = draw(tab="app", devices=[BOARD], settings={"lock_keys": True}, then={"lock_keys": False, "game_keys": True})
        self.assertEqual([x["key"] for x in other["lines"] if x["group"] == "On"], ["game-keys"])

    def test_without_a_keyboard_the_tab_is_short_and_a_line_switched_off_stays_while_you_look(self):
        r = draw(tab="keyboard")
        self.assertEqual([x["key"] for x in r["lines"]], ["hotkeys", "mic-mute"])
        self.assertNotIn("hotkey-glow", r["marks"])
        self.assertIn("a light turns red", r["lines"][1]["text"])
        r = draw(tab="keyboard", settings={"timer_keys": True}, then={"timer_keys": False})
        self.assertIn("timer-keys", [x["key"] for x in r["lines"]])

    def test_the_microphone_line_says_what_is_chosen_and_its_button_opens_it(self):
        line = lambda r: next(x for x in r["lines"] if x["key"] == "mic-mute")
        for settings, text, button in (
                ({}, "a key or a light turns red", "Choose"),
                ({"mic_mute_key": "pause"}, "Pause turns red", "Change"),
                ({"mic_mute_light": "desk"}, "Desk strip turns red", "Change"),
                ({"mic_mute_key": "pause", "mic_mute_light": "desk"}, "Pause and Desk strip turn red", "Change"),
                ({"mic_mute_light": "desk", "colorblind_signals": True}, "Desk strip turns orange", "Change"),
                ({"mic_mute_light": "desk", "mic_mute_color": "#2d9cff"}, "Desk strip turns blue", "Change")):
            with self.subTest(settings=settings):
                got = line(draw(devices=[BOARD, STRIP], settings=settings))
                self.assertEqual(got["text"], "Microphone muted · " + text)
                self.assertEqual(got["buttons"], [button])
                self.assertEqual(got["lists"], ["Key that shows the muted microphone", "Light that shows the muted microphone", "Color"])
                self.assertFalse(got["open"])
        r = draw(devices=[BOARD], press="Choose")
        self.assertIn("auto:mic-mute", r["opened"])
        self.assertIn(["focus", "Key that shows the muted microphone"], r["calls"])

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
                self.assertIn("MCHOSE GX87", r["hints"][0])
                self.assertTrue(set(MOVED) <= set(r["marks"]))

    def test_the_first_painted_key_switches_the_keyboard_to_its_look(self):
        self.assertEqual(draw(devices=[BOARD], press="Paint the keys…")["calls"], [["openPaintKeys", "kb"]])      # (only looking changes nothing)
        r = draw(devices=[BOARD], press="Paint the keys…", paint=True)
        self.assertEqual(r["calls"], [["openPaintKeys", "kb"],
                                      ["send", ["kb"], {"mode": "effect", "on": True, "effect": "my_keyboard"}, "fx", True]])
        running = {**BOARD, "state": {"on": True, "mode": "effect", "effect": "my_keyboard"}}
        self.assertEqual(draw(devices=[running], press="Paint the keys…", paint=True)["calls"], [["openPaintKeys", "kb"]])

    def test_hotkeys_off_keeps_change_keys_and_says_the_glow_needs_them(self):
        r = draw(keys=KEYS, devices=[BOARD], taken=[{"key": "Ctrl+Alt+Shift+L", "label": "All lights"}])
        self.assertEqual((r["keys"], r["hints"]), ([], []))
        self.assertIn("change-keys", r["marks"])
        self.assertFalse(r["lines"][0]["problem"])
        self.assertTrue(any("Needs hotkeys to be on" in s for s in r["subs"]), r["subs"])
        self.assertEqual(draw(press="Change keys")["calls"], [["openHotkeys"]])

    def test_a_key_another_program_has_is_said_on_the_line_which_opens(self):
        r = draw(settings={"hotkeys": True}, keys=KEYS, devices=[BOARD], taken=[{"key": "Ctrl+Alt+Shift+L", "label": "All lights"}])
        self.assertEqual(r["keys"], [["Ctrl+Alt+Shift+L", "All lights on or off"]])
        first = r["lines"][0]
        self.assertEqual(first["text"], "Hotkeys · another program uses Ctrl+Alt+Shift+L")
        self.assertTrue(first["problem"] and first["open"])
        self.assertIn("Ctrl+Alt+Shift+L (All lights)", r["inside"][0])
        self.assertFalse(any("Needs hotkeys" in s for s in r["subs"]))
        fine = draw(settings={"hotkeys": True}, keys=KEYS)["lines"][0]
        self.assertFalse(fine["problem"] or fine["open"])

    def test_a_long_list_of_keys_is_behind_one_line(self):
        r = draw(settings={"hotkeys": True}, keys=MANY)
        self.assertEqual(len(r["keys"]), 10)
        self.assertIn("Show what each of your 10 hotkeys does", r["folds"])

    def test_a_line_has_choices_only_while_it_is_on(self):
        folds = lambda r: [x["key"] for x in r["lines"] if x["fold"]]
        self.assertEqual(folds(draw(devices=[BOARD])), ["hotkeys", "mic-mute"])
        r = draw(settings=ON, devices=[BOARD])
        self.assertEqual(sorted(folds(r)), sorted(["hotkeys", "lock-keys", "mic-mute", "signal-keys", "volume-keys", "timer-keys", "game-keys"]))
        self.assertIn("Works on", " ".join(draw(settings=ON, devices=[BOARD], boards={"keyboards": [{"name": "GX87", "locks": ["Caps Lock"], "keys": ["Esc"]}]})["inside"]))
        for x in draw(devices=[BOARD])["lines"]:
            self.assertLessEqual(len(x["text"].split()), 17, x["text"])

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
