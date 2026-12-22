"""Setup's Automatic tab is one list: every automatic thing is one line with its name, its state and its control. What is on
stands under "On", the rest under "You can also switch on" (with nothing on the list just starts), and a line never moves while
you look at the tab. The section is drawn with Node from the real glowstage/ui/setup.js, the page's own h() and the sample
data of mock.js (tests/setup_automatic_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "setup_automatic_runner.js"

WORD_BUDGET = 145      # (each line says in a few words what the lights do then; words read without opening anything, with the sample data)

ORDER = ["auto_game", "auto_video", "auto_call", "auto_show", "app-looks", "attention", "sound-alerts", "clap", "net-watch",
         "rain-watch", "air-watch", "busy", "away_lights", "idle_dim", "battery", "obs"]
NAMES = ["A game is full screen", "A video is full screen", "You're in a call", "Music plays", "An app is open",
         "A program wants your attention", "Doorbell and other sounds", "Clap twice", "The internet is down", "Rain is on the way",
         "The air outside is poor", "You're busy", "You step away", "You're idle", "Battery", "You stream or record (OBS)"]
INSIDE = ["auto_live", "obs-scenes"]      # (jump targets inside the OBS line)

NOTHING = {"settings": {"auto_game": "", "auto_video": "", "auto_call": "", "auto_show": False, "battery_ease": False, "battery_low": 0},
           "data": {"appLooks": []}}
EVERYTHING = "?mock&attention&soundalerts&clap&netwatch&rain&busy&idledim&battery=low&obs"


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def draw(*steps, query="?mock"):
    return run({"query": query, "steps": list(steps) or [{}]})["seen"]


def lines(drawn):
    return {line["key"]: line for line in drawn["lines"]}


def keys(drawn, group):
    return [line["key"] for line in drawn["lines"] if line["group"] == group]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OneList(unittest.TestCase):
    def test_every_automatic_thing_is_one_line_with_its_own_control(self):
        r = draw(NOTHING, query="?mock&battery")[0]
        self.assertEqual([x["key"] for x in r["lines"]], ORDER)
        self.assertEqual([x["name"] for x in r["lines"]], NAMES)
        got = lines(r)
        for key in ("auto_game", "auto_video", "auto_call", "auto_show", "busy", "away_lights", "idle_dim"):
            self.assertEqual(got[key]["control"], "select", key)
        for key in ("attention", "sound-alerts", "clap", "net-watch", "rain-watch", "air-watch", "battery", "obs"):
            self.assertEqual(got[key]["control"], "switch", key)
        self.assertEqual(got["app-looks"]["control"], "button")
        for line in r["lines"]:
            self.assertTrue(line["label"], line["key"])
        self.assertNotIn("More: ", r["text"])

    def test_a_line_with_nothing_more_to_say_has_no_chevron(self):
        got = lines(draw(NOTHING)[0])
        for key in ("auto_game", "auto_video", "auto_show", "app-looks", "attention", "sound-alerts", "clap", "net-watch",
                    "away_lights", "idle_dim"):
            self.assertIsNone(got[key]["open"], key)
        for key in ("auto_call", "rain-watch", "air-watch", "busy", "obs"):
            self.assertIs(got[key]["open"], False, key)          # (a chevron, closed)

    def test_a_pc_without_a_battery_has_no_battery_line(self):
        self.assertNotIn("battery", [x["key"] for x in draw()[0]["lines"]])

    def test_the_state_says_something_only_when_there_is_something(self):
        got = lines(draw()[0])
        self.assertEqual(got["app-looks"]["state"], "1 app")
        self.assertEqual(got["auto_game"]["state"], "")          # (its choice list says the look)
        self.assertEqual(got["auto_game"]["on"], "preset:Gaming")

    def test_a_switch_that_is_off_says_what_the_lights_do_then(self):
        got = lines(draw(NOTHING)[0])
        for key, does in {"app-looks": "a look for that app", "attention": "your lights pulse", "sound-alerts": "your lights pulse",
                          "clap": "lights on or off", "net-watch": "one light turns orange", "rain-watch": "one light turns blue",
                          "air-watch": "one light changes color", "busy": "one light turns red", "idle_dim": "the lights dim",
                          "obs": "a look while you're live"}.items():
            self.assertEqual(got[key]["state"], does, key)
        for key in ("auto_game", "auto_video", "auto_call", "auto_show", "away_lights"):
            self.assertEqual(got[key]["state"], "", key)          # (the choice list beside it says it)

    def test_nothing_reads_wrong(self):
        for query in ("?mock", EVERYTHING, "?mock&attention=failed&soundalerts&missing", "?mock&paused"):
            for r in draw({}, NOTHING, query=query):
                with self.subTest(query=query):
                    for wrong in ("[object", "undefined", "NaN"):
                        self.assertNotIn(wrong, r["text"])
                        self.assertNotIn(wrong, r["said"])

    def test_every_key_of_the_tab_is_there_exactly_once(self):
        for query in (EVERYTHING, "?mock&battery"):
            for r in draw({}, NOTHING, query=query):
                with self.subTest(query=query):
                    self.assertEqual(sorted(r["keys"]), sorted(ORDER + INSIDE))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TwoGroups(unittest.TestCase):
    def test_a_few_on_stand_on_top(self):
        r = draw()[0]
        self.assertEqual(r["headings"][:2], ["On", "You can also switch on"])
        self.assertEqual(keys(r, "On"), ["auto_game", "app-looks"])
        self.assertEqual(keys(r, "You can also switch on"), [k for k in ORDER if k not in ("auto_game", "app-looks", "battery")])
        self.assertTrue(r["pause"])

    def test_nothing_on_the_list_just_starts(self):
        r = draw(NOTHING)[0]
        self.assertNotIn("On", r["headings"])
        self.assertNotIn("You can also switch on", r["headings"])
        self.assertEqual([x["key"] for x in r["lines"]], [k for k in ORDER if k != "battery"])
        self.assertFalse(r["pause"])

    def test_everything_that_is_on_is_under_on(self):
        r = draw(query=EVERYTHING)[0]
        self.assertEqual(keys(r, "On"), ["auto_game", "app-looks", "attention", "sound-alerts", "clap", "net-watch", "rain-watch",
                                         "busy", "idle_dim", "battery", "obs"])

    def test_a_pause_shows_with_resume(self):
        r = draw({"data": {"appLooks": [], "autoPaused": 2000000000}, "settings": NOTHING["settings"]})[0]
        self.assertTrue(r["paused"])
        self.assertFalse(r["pause"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheOrderHolds(unittest.TestCase):
    def test_switching_on_or_off_moves_no_line(self):
        first, then = draw({}, {"settings": {"auto_game": "", "auto_video": "screen", "away_lights": "pc"}})
        self.assertEqual([(x["key"], x["group"]) for x in first["lines"]], [(x["key"], x["group"]) for x in then["lines"]])

    def test_leaving_puts_what_is_on_on_top_again(self):
        _, then = draw({}, {"at": {"autoFirst": None}, "settings": {"auto_game": "", "auto_video": "screen"}})
        self.assertEqual(keys(then, "On"), ["auto_video", "app-looks"])
        self.assertIn('if (S.setupTab === "automatic" && id !== "automatic") { S.autoFirst = null; S.settingsSig = ""; }',
                      (UI / "setup.js").read_text(encoding="utf-8"))
        self.assertIn("if (page !== S.page) S.autoFirst = null;", (UI / "app.js").read_text(encoding="utf-8"))

    def test_it_is_held_only_while_you_look_at_the_tab(self):
        _, then = draw({"at": {"setupTab": "lights"}}, {"settings": {"auto_game": "", "auto_video": "screen"}})
        self.assertEqual(keys(then, "On"), ["auto_video", "app-looks"])

    def test_the_first_one_you_switch_on_does_not_push_the_lines_down(self):
        _, then = draw(NOTHING, {"settings": {"auto_game": "screen"}})
        self.assertFalse(then["pause"])
        self.assertEqual(then["headings"], draw(NOTHING)[0]["headings"])

    def test_the_pause_row_stays_when_you_switch_the_last_one_off(self):
        _, then = draw({}, NOTHING)
        self.assertTrue(then["pause"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Opening(unittest.TestCase):
    def test_switching_something_on_that_has_settings_opens_it(self):
        cases = [("attention", {"checked": True}, {"settings": {"attention": True}}),
                 ("sound-alerts", {"checked": True}, {"data": {"soundAlerts": {"on": True}}}),
                 ("clap", {"checked": True}, {"data": {"clap": {"on": True}}}),
                 ("net-watch", {"checked": True}, {"settings": {"net_watch": True}}),
                 ("rain-watch", {"checked": True}, {"settings": {"rain_watch": True}}),
                 ("air-watch", {"checked": True}, {"settings": {"air_watch": True}}),
                 ("busy", {"value": "wled:1"}, {"settings": {"busy_light": "wled:1"}}),
                 ("idle_dim", {"value": "10"}, {"settings": {"idle_dim": 10}}),
                 ("obs", {"checked": True}, {"data": {"obs": {"on": True}}})]
        for key, use, after in cases:
            with self.subTest(line=key):
                _, then = draw(NOTHING, {"use": {"key": key, **use}, **after})
                self.assertIs(lines(then)[key]["open"], True)

    def test_a_line_with_a_problem_says_so_and_opens_until_you_close_it(self):
        broken = {"data": {"clap": {"on": True, "error": "The microphone is busy"}}}
        first, then, shut = draw({}, broken, {"close": "clap"})
        self.assertIsNone(lines(first)["clap"]["open"])
        self.assertEqual(lines(then)["clap"]["state"], "Microphone problem")
        self.assertTrue(lines(then)["clap"]["problem"])
        self.assertIs(lines(then)["clap"]["open"], True)
        self.assertIn("The microphone is busy. Switch it off and on again", then["folds"]["auto:clap"]["inside"])
        self.assertIs(lines(shut)["clap"]["open"], False)

    def test_a_problem_when_the_tab_opens_puts_the_line_on_top(self):
        r = draw({"data": {"soundAlerts": {"on": True, "missing": True}}})[0]
        self.assertIn("sound-alerts", keys(r, "On"))
        self.assertEqual(lines(r)["sound-alerts"]["state"], "Microphone not connected")

    def test_what_leaves_the_pc_or_listens_is_said_inside_the_line(self):
        r = draw(query=EVERYTHING)[0]
        for key, needle in [("auto_call", "only checks whether they are in use"), ("rain-watch", "Open-Meteo"),
                            ("air-watch", "rough location"), ("sound-alerts", "nothing is recorded, saved or sent"),
                            ("sound-alerts", "real smoke alarm"), ("clap", "thrown away")]:
            with self.subTest(line=key, note=needle):
                if key == "air-watch" and "auto:air-watch" not in r["folds"]:
                    self.fail("the air line has no chevron")
                self.assertIn(needle, r["folds"]["auto:" + key]["inside"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class JumpsLand(unittest.TestCase):
    def test_every_ctrl_k_row_of_this_tab_opens_its_line_and_it_stays_open(self):
        commands = (UI / "commands.js").read_text(encoding="utf-8")
        wanted = re.findall(r'where: "Setup · Automatic", go: "([^"]+)"', commands)
        self.assertGreaterEqual(len(wanted), 13)
        for query in ("?mock&battery", EVERYTHING):
            for jump in run({"query": query, "jump": wanted})["jumps"]:
                with self.subTest(row=jump["key"], query=query):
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
