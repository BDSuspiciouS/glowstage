"""Setup's Games and Genre AI sections stay calm: every game is one line (fold arrow, dot, name, status, its main control
beside it) that opens to the rest, the games in use come first and the others sit under "N more games", and a game with a
problem doesn't hide it. The sections are drawn with Node from the real glowstage/ui/setup.js (tests/setup_games_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_games_runner.js"

# Setup's Games section showed about 1,260 words (2,300 px) before it was folded; with one line per game it is under 100.
GAMES_BUDGET = 100        # (words you see in the whole section, with every game on)
CARD_BUDGET = 35          # (words you see for one closed game, a note to do something included)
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


def by_id(r):
    return {c["find"]: c for c in r["cards"]}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class EveryGameIsOneLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.drawn = {"off": games(GAMES_OFF), "on": games(GAMES_ON)}

    def each(self):
        for look, r in self.drawn.items():
            for card in r["cards"]:
                with self.subTest(look=look, game=card["find"]):
                    yield r, card

    def test_all_seven_games_are_there(self):
        for look, r in self.drawn.items():
            self.assertEqual(sorted(c["find"] for c in r["cards"]), sorted("game-" + i for i in GAME_IDS), look)
            self.assertEqual(sorted(c["name"] for c in r["cards"]), sorted(GAME_NAMES), look)

    def test_a_line_is_a_dot_a_name_and_a_status_with_one_control_outside_the_fold(self):
        for r, c in self.each():
            self.assertTrue(c["oneLine"])
            self.assertFalse(c["open"])
            self.assertTrue(c["name"] and c["state"] and c["dot"])
            self.assertEqual(len(c["controls"]), 1, c["controls"])
            self.assertEqual(c["controlsInSummary"], 0)

    def test_the_main_control_is_a_connect_button_or_a_switch(self):
        for look, r in self.drawn.items():
            got = {c["find"]: c["controls"][0] for c in r["cards"]}
            switches = {"game-lol", "game-racing", "game-elite", "game-wt"}
            for find, control in got.items():
                self.assertEqual(control, "input:checkbox" if find in switches else "button:button", (look, find))

    def test_the_row_opens_to_the_description_and_how_it_works_with_no_second_fold(self):
        for r, c in self.each():
            self.assertEqual(len(c["line"]), 1)
            self.assertLessEqual(len(c["line"][0].split()), LINE_BUDGET, c["line"][0])
            self.assertGreater(c["bodyWords"], 25)
            # (the racing games keep their long list of ports and steps folded; nothing else folds inside a row)
            self.assertEqual(c["foldsInBody"], ["game-racing-setup"] if c["find"] == "game-racing" else [])

    def test_the_marks_ctrl_k_jumps_to_are_still_there(self):
        for look, r in self.drawn.items():
            for mark in ["game-" + i for i in GAME_IDS] + ["game-gt7"]:
                self.assertIn(mark, r["marks"], (look, mark))

    def test_the_playstation_address_hides_in_a_fold_a_jump_can_open(self):
        for look, r in self.drawn.items():
            self.assertIn("game-gt7", r["inFold"], look)
            self.assertIn("Your PlayStation's address", r["fieldsInFold"], look)
            self.assertIn("Forza port", r["fieldsInFold"], look)

    def test_a_jump_opens_the_row_and_goes_to_its_control(self):
        got = run({"case": "jump", "find": "game-wt", "games": GAMES_OFF, "genre": GENRE})
        self.assertEqual(got, {"opened": True, "focus": "control"})
        nowhere = {**GAMES_OFF, "cs2": {"found": False, "connected": False}}
        got = run({"case": "jump", "find": "game-cs2", "games": nowhere, "genre": GENRE})
        self.assertEqual(got, {"opened": True, "focus": "summary"})
        app = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('typeof gameFocus === "function" && gameFocus(el)', app)


ALL_OFF = {key: ({"found": False, "connected": False} if key in ("cs2", "dota", "rl") else {"on": False}) for key in GAME_IDS}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheOrder(unittest.TestCase):
    ON_THE_TAB = {"page": "setup", "setupTab": "games"}

    def steps(self, *steps):
        return run({"case": "order", "steps": list(steps), "games": {}, "genre": GENRE})["seen"]

    def test_games_found_or_on_come_first_and_the_rest_are_under_one_closed_fold(self):
        r = games({**ALL_OFF, "dota": {"found": True, "connected": False}, "wt": {"on": True}})
        self.assertEqual(r["top"], ["game-dota", "game-wt"])
        self.assertEqual(r["rest"], ["game-cs2", "game-lol", "game-rl", "game-racing", "game-elite"])
        self.assertEqual(r["more"], "5 more games")
        self.assertFalse(r["moreOpen"])

    def test_one_left_over_is_one_more_game(self):
        r = games({**GAMES_ON, "wt": {"on": False}})
        self.assertEqual(r["more"], "1 more game")

    def test_with_nothing_found_or_on_every_game_shows_without_the_fold(self):
        r = games(ALL_OFF)
        self.assertEqual(r["top"], ["game-" + i for i in GAME_IDS])
        self.assertEqual((r["rest"], r["more"]), ([], ""))

    def test_a_switch_you_flip_does_not_move_its_row(self):
        before = {**ALL_OFF, "lol": {"on": True}}
        after = {**ALL_OFF, "lol": {"on": False}, "wt": {"on": True}}
        first, second, later = self.steps({"at": self.ON_THE_TAB, "games": before}, {"games": after},
                                          {"at": {"setupTab": "lights", "gamesFirst": None}})
        self.assertEqual(first["top"], ["game-lol"])
        self.assertEqual((second["top"], second["rest"]), (first["top"], first["rest"]))
        self.assertEqual(later["top"], ["game-wt"])          # (drawn anew, out of sight: in order again)

    def test_the_order_is_held_only_while_you_look_at_the_games_tab(self):
        off = {**ALL_OFF, "lol": {"on": True}}
        on = {**ALL_OFF, "wt": {"on": True}}
        _, seen = self.steps({"at": {"page": "setup", "setupTab": "lights"}, "games": off}, {"games": on})
        self.assertEqual(seen["top"], ["game-wt"])

    def test_leaving_the_tab_or_the_page_puts_the_games_in_order_again(self):
        ui = ROOT / "glowstage" / "ui"
        self.assertIn('if (S.setupTab === "games" && id !== "games") { S.gamesFirst = null; S.settingsSig = ""; }',
                      (ui / "setup.js").read_text(encoding="utf-8"))
        self.assertIn("if (page !== S.page) S.gamesFirst = null;", (ui / "app.js").read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AProblemShows(unittest.TestCase):
    def test_a_racing_problem_is_on_the_closed_line_and_opens_the_row(self):
        r = games({**GAMES_ON, "racing": {"on": True, "problem": "Port 5300 is busy"}})
        c = by_id(r)["game-racing"]
        self.assertIn("Port 5300 is busy", c["state"])
        self.assertIn("is-warn", c["dot"])
        self.assertTrue(c["open"])
        self.assertIn("game-racing", r["top"])

    def test_a_missing_file_says_so_under_the_line(self):
        for key in ("cs2", "dota", "rl"):
            with self.subTest(key):
                state = {**GAMES_ON, key: {"found": True, "connected": True, "fileThere": False}}
                c = by_id(games(state))["game-" + key]
                self.assertEqual(len(c["notes"]), 1)
                self.assertIn("is gone", c["notes"][0])
                self.assertIn("restart the game", c["notes"][0])
                self.assertIn("is-warn", c["dot"])
                self.assertFalse(c["open"])          # (the note on the closed row says it all)

    def test_a_problem_under_the_more_fold_opens_that_fold(self):
        broken = {**ALL_OFF, "lol": {"on": True}}
        now = {**ALL_OFF, "lol": {"on": True}, "racing": {"on": True, "problem": "Port 5300 is busy"}}
        _, seen = run({"case": "order", "games": {}, "genre": GENRE,
                       "steps": [{"at": {"page": "setup", "setupTab": "games"}, "games": broken}, {"games": now}]})["seen"]
        self.assertIn("game-racing", seen["rest"])
        self.assertTrue(seen["moreOpen"])

    def test_a_missing_file_redraws_the_tab(self):
        setup = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
        for key in ("cs2", "dota", "rl"):
            self.assertRegex(setup, key + r': \["found", "connected", "fileThere"')


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class FewWords(unittest.TestCase):
    def test_the_games_section_is_under_its_budget_with_every_game_on_or_off(self):
        for look, state in (("off", GAMES_OFF), ("on", GAMES_ON)):
            self.assertLessEqual(games(state)["visibleWords"], GAMES_BUDGET, look)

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
        self.assertEqual(by_id(off)["game-dota"]["notes"], [])
        self.assertEqual(len(by_id(on)["game-dota"]["notes"]), 1)
        self.assertIn("-gamestateintegration", by_id(on)["game-dota"]["notes"][0])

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
