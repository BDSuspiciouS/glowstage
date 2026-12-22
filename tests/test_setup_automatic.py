"""Setup's Automatic tab is short and shows what is on: a row that is on (or has a problem) stays in view under its
sub-heading, the others sit in that group's own closed fold that names them, and the order holds while you look at the tab.
The section is drawn with Node from the real glowstage/ui/setup.js and the sample data of mock.js
(tests/setup_automatic_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "setup_automatic_runner.js"

# The tab showed about 460 words with everything off before it was folded. With the sample data it is well under this.
WORD_BUDGET = 130
LINE_BUDGET = 95          # (letters of a group's fold line: one line in a window 700 px wide)

NOTHING = {"settings": {"auto_game": "", "auto_video": "", "auto_call": "", "auto_show": False},
           "data": {"appLooks": []}}
TITLES = ["Games, videos and calls", "Music and apps", "Signals", "When you're away or idle", "When you stream or record in OBS"]


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def draw(*steps, query="?mock"):
    return run({"query": query, "steps": list(steps) or [{}]})["seen"]


def groups(drawn):
    return {g["title"]: g for g in drawn["groups"]}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatIsOnShows(unittest.TestCase):
    def test_the_sample_shows_its_two_rows_and_folds_the_rest(self):
        r = draw()[0]
        g = groups(r)
        self.assertEqual([x["title"] for x in r["groups"]][:5], TITLES)
        self.assertEqual(g["Games, videos and calls"]["view"], ["auto_game"])
        self.assertEqual(g["Games, videos and calls"]["folded"], ["auto_video", "auto_call"])
        self.assertEqual(g["Music and apps"]["view"], ["app-looks"])
        self.assertEqual(g["Music and apps"]["folded"], ["auto_show"])
        self.assertEqual(g["Signals"]["view"], [])
        self.assertEqual(g["Signals"]["folded"], ["attention", "sound-alerts", "clap", "net-watch", "rain-watch", "air-watch", "busy"])
        self.assertEqual(g["When you're away or idle"]["folded"], ["away_lights", "idle_dim"])
        self.assertEqual(g["When you stream or record in OBS"]["view"], [])
        self.assertEqual(g["When you stream or record in OBS"]["folded"], ["obs", "auto_live", "obs-scenes"])
        self.assertTrue(r["pause"])

    def test_every_fold_is_closed_and_its_line_names_what_is_inside(self):
        r = draw()[0]
        for key, fold in r["folds"].items():
            self.assertFalse(fold["open"], key)
        lines = [g["fold"] for g in r["groups"] if g["title"] != "A look for each OBS scene"]
        self.assertEqual(lines, ["More: a video, a call", "More: music",
                                 "More: program alerts, doorbell and sounds, clapping, internet, rain, poor air, busy light",
                                 "More: stepping away, idle", "More: connect OBS, a look while on air, a look per scene"])
        for line in lines:
            self.assertLessEqual(len(line), LINE_BUDGET, line)

    def test_signals_that_are_on_are_in_view_with_their_extra_settings(self):
        r = draw(query="?mock&attention&soundalerts&rain&netwatch&obs&idledim&battery=low")[0]
        g = groups(r)
        self.assertEqual(g["Signals"]["view"], ["attention", "sound-alerts", "net-watch", "rain-watch"])
        self.assertEqual(g["Signals"]["folded"], ["clap", "air-watch", "busy"])
        self.assertEqual(g["When you're away or idle"]["view"], ["idle_dim", "battery"])
        self.assertIn("obs", g["When you stream or record in OBS"]["view"])
        self.assertEqual(g["When you stream or record in OBS"]["folded"], [])
        self.assertEqual(r["folds"]["auto:attention-more"], {"line": "All lights · amber · not in full-screen games", "open": False})
        self.assertTrue(r["folds"]["auto:sound-kinds"]["line"].startswith("Listens for: smoke or fire alarm, baby crying"))
        self.assertFalse(r["folds"]["auto:sound-kinds"]["open"])
        # (the baby's lights were removed: said in view, under that closed line)
        self.assertEqual([t for t in r["notes"] if "baby crying were removed" in t][:1],
                         ["The lights chosen for baby crying were removed, so it uses the same as the others."])

    def test_a_row_with_a_problem_that_is_inside_a_fold_opens_it(self):
        first, then = draw({}, {"data": {"clap": {"on": True, "error": "The microphone is busy"}}})
        self.assertFalse(first["folds"]["auto:signals"]["open"])
        self.assertTrue(then["folds"]["auto:signals"]["open"])

    def test_a_row_with_a_problem_shows_in_view(self):
        r = draw({"data": {"clap": {"on": True, "error": "The microphone is busy"}}})[0]
        self.assertIn("clap", groups(r)["Signals"]["view"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheOrderHolds(unittest.TestCase):
    def test_switching_on_or_off_moves_no_row_and_opens_no_fold(self):
        first, then = draw({}, {"settings": {"auto_game": "", "auto_video": "screen", "away_lights": "pc"}})
        for a, b in zip(first["groups"], then["groups"]):
            self.assertEqual((a["view"], a["folded"], a["fold"]), (b["view"], b["folded"], b["fold"]), a["title"])
        self.assertEqual({k: v["open"] for k, v in first["folds"].items()}, {k: v["open"] for k, v in then["folds"].items()})

    def test_leaving_puts_what_is_on_in_view_again(self):
        _, then = draw({}, {"at": {"autoFirst": None}, "settings": {"auto_game": "", "auto_video": "screen"}})
        self.assertEqual(groups(then)["Games, videos and calls"]["view"], ["auto_video"])
        self.assertIn('if (S.setupTab === "automatic" && id !== "automatic") { S.autoFirst = null; S.settingsSig = ""; }',
                      (UI / "setup.js").read_text(encoding="utf-8"))
        self.assertIn("if (page !== S.page) S.autoFirst = null;", (UI / "app.js").read_text(encoding="utf-8"))

    def test_it_is_held_only_while_you_look_at_the_tab(self):
        _, then = draw({"at": {"setupTab": "lights"}}, {"settings": {"auto_game": "", "auto_video": "screen"}})
        self.assertEqual(groups(then)["Games, videos and calls"]["view"], ["auto_video"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class NothingOn(unittest.TestCase):
    def test_the_first_group_shows_its_rows_and_there_is_nothing_to_pause(self):
        r = draw(NOTHING)[0]
        g = groups(r)
        self.assertEqual(g["Games, videos and calls"]["view"], ["auto_game", "auto_video", "auto_call"])
        self.assertEqual(g["Games, videos and calls"]["fold"], "")
        for title in TITLES[1:]:
            self.assertEqual(g[title]["view"], [], title)
            self.assertTrue(g[title]["fold"].startswith("More: "), title)
        self.assertFalse(r["pause"])

    def test_the_first_one_you_switch_on_does_not_push_the_rows_down(self):
        _, then = draw(NOTHING, {"settings": {"auto_game": "screen"}})
        self.assertFalse(then["pause"])

    def test_the_pause_row_stays_when_you_switch_the_last_one_off(self):
        _, then = draw({}, NOTHING)
        self.assertTrue(then["pause"])

    def test_a_pause_still_shows_with_resume(self):
        r = draw({**NOTHING, "data": {"appLooks": [], "autoPaused": 2000000000}})[0]
        self.assertTrue(r["paused"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class JumpsLand(unittest.TestCase):
    def test_every_ctrl_k_row_of_this_tab_opens_its_fold_and_stays_open(self):
        commands = (UI / "commands.js").read_text(encoding="utf-8")
        keys = re.findall(r'where: "Setup · Automatic", go: "([^"]+)"', commands)
        self.assertGreaterEqual(len(keys), 13)
        for jump in run({"query": "?mock&battery", "jump": keys})["jumps"]:
            with self.subTest(row=jump["key"]):
                self.assertTrue(jump["found"])
                self.assertTrue(jump["open"])
                self.assertTrue(jump["stays"])
                self.assertTrue(jump["control"] or jump["heading"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class FewWords(unittest.TestCase):
    def test_the_tab_is_under_its_budget_with_the_sample_data(self):
        self.assertLessEqual(draw()[0]["words"], WORD_BUDGET)


if __name__ == "__main__":
    unittest.main()
