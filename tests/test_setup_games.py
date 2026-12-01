"""Setup's Games and Genre AI sections stay calm: every game is one row of the same shape (name, status, one short line,
its main control), the long explanations sit in a fold, and the words you see without opening anything stay under a budget.
The sections are drawn with Node from the real glowstage/ui/setup.js (tests/setup_games_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_games_runner.js"

# Setup's Games section showed about 1,260 words (2,300 px) before it was folded; a third (about 420) was the aim, it is about 200.
GAMES_BUDGET = 240        # (words you see in the whole section, with every game on; it is about 200 now)
CARD_BUDGET = 45          # (words you see for one game, a note to do something included)
LINE_BUDGET = 14          # (the one line of what the lights do)
GENRE_BUDGET = 60         # (about 40 now)

GAME_IDS = ["cs2", "lol", "dota", "rl", "racing", "elite", "wt"]
GAME_NAMES = ["Counter-Strike 2", "League of Legends", "Dota 2", "Rocket League", "Racing games", "Elite Dangerous", "War Thunder"]

GAMES_OFF = {
    "cs2": {"found": True, "connected": False}, "dota": {"found": True, "connected": False}, "rl": {"found": True, "connected": False},
    "lol": {"on": False}, "elite": {"on": False}, "wt": {"on": False}, "racing": {"on": False}}
GAMES_ON = {
    "cs2": {"found": True, "connected": True, "receiving": False}, "dota": {"found": True, "connected": True, "receiving": False},
    "rl": {"found": True, "connected": True, "receiving": False},
    "lol": {"on": True}, "elite": {"on": True, "running": True, "where": "in supercruise"},
    "wt": {"on": True, "name": "Pilot", "port": 8111, "inVehicle": True, "kind": "tank"},
    "racing": {"on": True, "seen": "Forza Horizon 5", "gt7Address": "192.168.1.20"}}
GENRE = {"state": "idle", "progress": 0, "message": "", "installed": False, "mb": 120, "name": "Discogs-EffNet",
         "maker": "Music Technology Group", "license": "CC BY-NC-SA 4.0", "licenseUrl": "x", "aboutUrl": "y"}


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def games(state):
    return run({"case": "games", "games": state, "genre": GENRE})


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class EveryGameIsOneRow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.drawn = {"off": games(GAMES_OFF), "on": games(GAMES_ON)}

    def each(self):
        for look, r in self.drawn.items():
            for card in r["cards"]:
                with self.subTest(look=look, game=card["find"]):
                    yield r, card

    def test_the_same_seven_games_in_the_same_order(self):
        for look, r in self.drawn.items():
            self.assertEqual([c["find"] for c in r["cards"]], ["game-" + i for i in GAME_IDS], look)
            self.assertEqual([c["name"] for c in r["cards"]], GAME_NAMES, look)

    def test_a_row_has_a_name_a_status_a_dot_one_short_line_and_one_control(self):
        for r, c in self.each():
            self.assertTrue(c["inRow"])
            self.assertTrue(c["name"] and c["state"] and c["dot"])
            self.assertEqual(len(c["lines"]), 1)
            self.assertLessEqual(len(c["lines"][0].split()), LINE_BUDGET, c["lines"][0])
            self.assertEqual(len(c["controls"]), 1, c["controls"])
            self.assertEqual(c["controlFolds"], 0)

    def test_the_main_control_is_a_connect_button_or_a_switch(self):
        for look, r in self.drawn.items():
            got = {c["find"]: c["controls"][0] for c in r["cards"]}
            switches = {"game-lol", "game-racing", "game-elite", "game-wt"}
            for find, control in got.items():
                if find in switches:
                    self.assertEqual(control, "input:checkbox", (look, find))
                else:
                    self.assertEqual(control, "button:button", (look, find))

    def test_the_longer_explanation_of_every_game_is_in_its_how_it_works_fold(self):
        for r, c in self.each():
            self.assertIn("info:game-" + c["find"][5:], c["foldKeys"])
            self.assertGreater(c["foldWords"], 25)
            self.assertGreater(c["foldWords"], c["visibleWords"])

    def test_no_paragraph_is_open_except_the_line_and_a_short_note(self):
        for r, c in self.each():
            for text in c["openHints"]:
                if text != c["lines"][0]:
                    self.assertLessEqual(len(text.split()), 20, text)

    def test_the_marks_ctrl_k_jumps_to_are_still_there(self):
        for look, r in self.drawn.items():
            for mark in ["game-" + i for i in GAME_IDS] + ["game-gt7"]:
                self.assertIn(mark, r["marks"], (look, mark))

    def test_the_playstation_address_hides_in_a_fold_a_jump_can_open(self):
        for look, r in self.drawn.items():
            self.assertIn("game-gt7", r["inFold"], look)
            self.assertIn("Your PlayStation's address", r["fieldsInFold"], look)
            self.assertIn("Forza port", r["fieldsInFold"], look)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class FewWords(unittest.TestCase):
    def test_the_games_section_is_under_its_budget_with_every_game_on_or_off(self):
        for look, state in (("off", GAMES_OFF), ("on", GAMES_ON)):
            r = games(state)
            self.assertLessEqual(r["visibleWords"], GAMES_BUDGET, look)

    def test_one_game_is_under_its_budget(self):
        for look, state in (("off", GAMES_OFF), ("on", GAMES_ON)):
            for c in games(state)["cards"]:
                self.assertLessEqual(c["visibleWords"], CARD_BUDGET, (look, c["find"]))

    def test_the_heading_has_no_paragraph_under_it(self):
        r = games(GAMES_ON)
        self.assertEqual(r["heading"], ["Games"])
        self.assertEqual(r["sectionHints"], 0)

    def test_settings_of_a_game_that_is_off_are_not_shown(self):
        off, on = games(GAMES_OFF), games(GAMES_ON)
        self.assertNotIn("War Thunder port", off["fields"])
        self.assertIn("War Thunder port", on["fields"])
        self.assertIn("Your War Thunder name", on["fields"])

    def test_the_dota_launch_option_is_a_visible_note_only_while_it_is_still_to_do(self):
        off, on = games(GAMES_OFF), games(GAMES_ON)
        dota = lambda r: [c for c in r["cards"] if c["find"] == "game-dota"][0]
        self.assertEqual(len(dota(off)["openHints"]), 1)
        self.assertEqual(len(dota(on)["openHints"]), 2)
        self.assertIn("-gamestateintegration", dota(on)["openHints"][1])

    def test_the_safety_and_what_changes_on_the_pc_facts_are_kept(self):
        import re
        setup = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
        self.assertIn("so it's safe for VAC", setup)
        self.assertIn("PacketSendRate in TAGame/Config/DefaultStatsAPI.ini", setup)
        self.assertIn("Connecting puts one small file in CS2's cfg folder", setup)
        self.assertRegex(setup, re.compile(r"Glowstage never changes game files"))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class GenreAi(unittest.TestCase):
    def draw(self, **over):
        return run({"case": "genre", "genre": {**GENRE, **over}, "games": {}})

    def test_a_heading_one_line_and_the_main_control_stay_visible(self):
        r = self.draw()
        self.assertLessEqual(r["visibleWords"], GENRE_BUDGET)
        self.assertEqual(len(r["hints"]), 1)
        self.assertIn("Get the enhanced genre AI · 120 MB", [b for b in r["buttons"]])
        self.assertNotIn("Get the enhanced genre AI · 120 MB", r["buttonsInFold"])

    def test_the_rest_is_under_how_it_works(self):
        r = self.draw()
        self.assertEqual(r["foldKeys"], ["info:genre"])
        self.assertEqual(r["buttonsInFold"], ["License", "About the model"])

    def test_remove_is_the_main_control_once_it_is_on(self):
        r = self.draw(installed=True, state="done")
        self.assertLessEqual(r["visibleWords"], GENRE_BUDGET)
        self.assertIn("Remove", r["buttons"])
        self.assertNotIn("Remove", r["buttonsInFold"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ControlsDoWhatTheyDid(unittest.TestCase):
    def click(self, find, state=GAMES_OFF, checked=True):
        return run({"case": "click", "find": find, "games": state, "genre": GENRE, "checked": checked})

    def test_connect_calls_the_app_for_each_game(self):
        for find, method in (("game-cs2", "games_connect"), ("game-dota", "games_dota_connect"), ("game-rl", "games_rl_connect")):
            with self.subTest(find):
                r = self.click(find)
                self.assertEqual(r["calls"], [["call", method]])
                self.assertEqual(r["label"], "Connect")
                self.assertEqual(len(r["toasts"]), 1)

    def test_disconnect_calls_the_app_for_each_game(self):
        for find, method in (("game-cs2", "games_disconnect"), ("game-dota", "games_dota_disconnect"), ("game-rl", "games_rl_disconnect")):
            with self.subTest(find):
                r = self.click(find, GAMES_ON)
                self.assertEqual(r["calls"], [["callDone", method]])
                self.assertEqual(r["label"], "Disconnect")

    def test_connect_waits_until_the_game_is_found(self):
        state = {**GAMES_OFF, "cs2": {"found": False, "connected": False}}
        self.assertTrue(self.click("game-cs2", state)["disabled"])

    def test_the_switches_send_what_they_sent(self):
        r = self.click("game-lol")
        self.assertEqual(r["calls"], [["call", "games_lol", True]])
        r = self.click("game-elite", checked=False)
        self.assertEqual(r["calls"], [["call", "games_elite", False]])
        r = self.click("game-racing")
        self.assertEqual(r["calls"], [["callRaw", "games_racing", True, "5300", "20777", "4444", ""]])
        r = self.click("game-wt", GAMES_ON, checked=False)
        self.assertEqual(r["calls"], [["callRaw", "games_wt", False, "8111", "Pilot"]])


if __name__ == "__main__":
    unittest.main()
