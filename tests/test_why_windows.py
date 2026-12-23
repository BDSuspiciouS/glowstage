"""The two windows that belong together (What's switched on, Why did my lights change?), run with the page's own h():
tabs between them, a switch that acts at once and goes back when the app says no, headings per day, a cause that goes to
its setting only where it is known, the way back on the changes Undo can reach, and never a word like "undefined"."""
import datetime
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "why_windows_runner.js"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
BAD = re.compile(r"\[object |undefined|NaN|\bnull\b")


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True, encoding="utf-8", timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


GAME = {"id": "auto_game", "title": "A game in full screen", "detail": "When a game is full screen: Gaming.", "go": "auto_game", "off": True}
SHOW = {"id": "show", "title": "Light show", "detail": "Your lights move to the music.", "go": "page:show", "stop": "Stop"}
APPS = {"id": "app_looks", "title": "A look while an app is open", "detail": "1 app: Photoshop.", "go": "app-looks"}
SCHEDULES = {"id": "schedules", "title": "Schedules", "detail": "1 schedule. Next: Cozy at 19:30.", "go": "schedules", "off": True,
             "skip": {"index": 0, "entry": {"time": "19:30"}, "label": "Cozy at 19:30"}}
WAKE = {"id": "wake_up", "title": "Wake up slowly", "detail": "Ready at 07:00.", "go": "schedules", "off": True}


def at(day, hour, minute=0):
    return datetime.datetime(2026, 12, day, hour, minute).timestamp()


NOW = at(22, 20) * 1000


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Windows(unittest.TestCase):
    def clean(self, got):
        for shot in got["shots"]:
            for text in shot["texts"]:
                self.assertNotRegex(text, BAD)

    def test_the_switch_switches_off_at_once_and_on_again(self):
        got = run({"lists": [[GAME, APPS], [APPS], [GAME, APPS]], "steps": [["open", "automatic"], ["switch", 0], ["switch", 0]]})
        first, off, on = got["shots"]
        self.assertEqual(first["rows"][0]["box"], {"checked": True, "name": "A game in full screen", "role": "switch"})
        self.assertEqual(off["rows"][0]["box"]["checked"], False)
        self.assertEqual(off["rows"][0]["parts"]["automatic-detail"], "Off")
        self.assertEqual(off["focus"], "A game in full screen")          # (the focus stays on the switch)
        self.assertEqual(on["rows"][0]["box"]["checked"], True)
        self.assertEqual(on["rows"][0]["parts"]["automatic-detail"], GAME["detail"])
        self.assertIn(["automatic_switch", "auto_game", False], got["calls"])
        self.assertIn(["automatic_switch", "auto_game", True], got["calls"])
        self.assertEqual(got["opened"], 1)                               # (the window is not built again)
        self.clean(got)

    def test_a_refusal_puts_the_switch_back_and_says_why(self):
        got = run({"lists": [[GAME]], "answers": [{"ok": False, "error": "Choose a look from the list"}],
                   "steps": [["open", "automatic"], ["switch", 0]]})
        row = got["shots"][1]["rows"][0]
        self.assertTrue(row["box"]["checked"])
        self.assertEqual(row["parts"]["automatic-detail"], GAME["detail"])
        self.assertEqual(got["toasts"], [["Choose a look from the list", True]])

    def test_each_kind_of_row_has_its_own_right_side(self):
        got = run({"lists": [[SHOW, GAME, APPS, SCHEDULES]], "steps": [["open", "automatic"]]})
        show, game, apps, schedules = got["shots"][0]["rows"]
        self.assertEqual(show["buttons"], ["Light show: open its setting", "Stop: Light show"])
        self.assertIsNone(show["box"])
        self.assertEqual(game["buttons"], ["A game in full screen: open its setting"])
        self.assertEqual(apps["buttons"], ["Settings: A look while an app is open"])
        self.assertIsNone(apps["box"])
        self.assertIn("Skip the next one: Cozy at 19:30", schedules["buttons"])
        self.assertTrue(all(r["role"] == "listitem" for r in got["shots"][0]["rows"]))
        self.clean(got)

    def test_stop_ends_it_and_the_row_stays(self):
        got = run({"lists": [[SHOW, APPS], [APPS]], "steps": [["open", "automatic"], ["press", 0, "Stop"]]})
        row = got["shots"][1]["rows"][0]
        self.assertEqual(row["parts"]["automatic-detail"], "Stopped")
        self.assertEqual(row["buttons"], ["Light show: open its setting"])
        self.assertEqual(got["shots"][1]["focus"], "Light show: open its setting")
        self.assertIn(["automatic_switch", "show", False], got["calls"])

    def test_one_switch_can_take_another_row_along(self):
        got = run({"lists": [[SCHEDULES, WAKE], []], "steps": [["open", "automatic"], ["switch", 0]]})
        schedules, wake = got["shots"][1]["rows"]
        self.assertFalse(wake["box"]["checked"])
        self.assertEqual(wake["parts"]["automatic-detail"], "Off")
        self.assertNotIn("Skip the next one: Cozy at 19:30", schedules["buttons"])

    def test_an_off_row_is_still_there_after_looking_at_another_tab(self):
        got = run({"lists": [[GAME, APPS], [APPS], [APPS]], "changes": [],
                   "steps": [["open", "automatic"], ["switch", 0], ["tab", "changes"], ["tab", "automatic"]]})
        changes, back = got["shots"][2], got["shots"][3]
        self.assertEqual(changes["title"], "Why did my lights change?")
        self.assertEqual(changes["tabs"], [["Switched on", "false"], ["What changed", "true"]])
        self.assertEqual(changes["focus"], "What changed")
        self.assertEqual([r["parts"]["automatic-detail"] for r in back["rows"]], ["Off", APPS["detail"]])
        self.assertEqual(got["closed"], 0)

    def test_an_off_row_is_still_there_when_the_window_is_opened_again(self):
        """So something switched off by mistake can be put back a minute later. What was stopped is gone: it can't be started here."""
        got = run({"lists": [[GAME, SHOW, APPS], [SHOW, APPS], [APPS], [APPS], [GAME, APPS], [GAME, APPS]],
                   "steps": [["open", "automatic"], ["switch", 0], ["press", 1, "Stop"], ["close"], ["open", "automatic"], ["switch", 0], ["close"], ["open", "automatic"]]})
        again, on, last = got["shots"][4], got["shots"][5], got["shots"][7]
        self.assertEqual([r["parts"]["automatic-detail"] for r in again["rows"]], ["Off", APPS["detail"]])
        self.assertFalse(again["rows"][0]["box"]["checked"])
        self.assertTrue(on["rows"][0]["box"]["checked"])
        self.assertEqual([r["parts"]["automatic-detail"] for r in last["rows"]], [GAME["detail"], APPS["detail"]])

    def test_a_row_switched_on_somewhere_else_is_on_again(self):
        got = run({"lists": [[GAME, APPS], [APPS], [GAME, APPS]], "steps": [["open", "automatic"], ["switch", 0], ["close"], ["open", "automatic"]]})
        rows = got["shots"][3]["rows"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["box"]["checked"])

    def test_nothing_automatic(self):
        got = run({"lists": [[]], "steps": [["open", "automatic"]]})
        self.assertIn("Nothing automatic is on.", got["shots"][0]["text"])

    def test_changes_are_grouped_by_day(self):
        changes = [{"at": at(22, 19), "what": "Look Candle", "by": "Schedule 19:00"},
                   {"at": at(22, 18), "what": "A program wants you", "by": "Program flash", "kind": "pulse"},
                   {"at": at(21, 23), "what": "All off", "by": "You, in the window"},
                   {"at": at(15, 8), "what": "All on", "by": "Tray"}]
        got = run({"changes": changes, "steps": [["open", "changes", {"now": NOW}]]})
        shot = got["shots"][0]
        self.assertEqual(shot["heads"], ["Today", "Yesterday", "Tuesday 15 December"])
        first = shot["rows"][0]
        self.assertEqual((first["parts"]["history-what"], first["parts"]["history-by"].rstrip("\u203a")), ("Look Candle", "Schedule 19:00"))
        self.assertRegex(first["parts"]["history-time"], r"\d")
        self.assertEqual(first["buttons"], ["Schedule 19:00: open its setting"])
        self.assertEqual(shot["rows"][1]["buttons"], ["Program flash: open its setting"])
        self.assertIn("Pulse", shot["rows"][1]["text"])
        self.assertEqual(shot["rows"][2]["buttons"], [])                 # (you, in the window: nothing to go to)
        self.clean(got)

    def test_one_day_that_is_today_has_no_heading(self):
        got = run({"changes": [{"at": at(22, 19), "what": "All off", "by": "Phone"}], "steps": [["open", "changes", {"now": NOW}]]})
        self.assertEqual(got["shots"][0]["heads"], [])
        self.assertNotIn("pulse", got["shots"][0]["text"])

    def test_the_button_goes_to_the_setting(self):
        got = run({"changes": [{"at": at(22, 19), "what": "All off", "by": "Night limit"}],
                   "steps": [["open", "changes", {"now": NOW}], ["press", 0, "Night limit"]]})
        self.assertEqual(got["jumps"], ["night-limit"])

    def test_only_a_cause_that_is_certain_gets_a_setting(self):
        known = ["Schedule 19:00", "Game: Counter-Strike 2 is over", "App: Spotify", "OBS scene Chat", "Phone", "Hotkey", "Presets in turn"]
        unknown = ["You, in the window", "Tray", "Command line", "Glowstage itself", "Pulse asked for", "Automatic look", "Undo", "constructor", "Try it in Setup"]
        got = run({"causes": known + unknown})
        self.assertEqual(got["causes"], ["schedules", "game-cs2", "app-looks", "obs-scenes", "phone", "hotkeys", "presets:#take-turns"]
                         + [""] * len(unknown))

    def test_every_setting_a_cause_goes_to_is_there(self):
        app = (UI / "app.js").read_text(encoding="utf-8").replace("\r\n", "\n")
        body = app[app.index("function causeSetting("):app.index("/** The day of a change")]
        keys = set(re.findall(r'(?:: |return )"([a-zA-Z0-9_:#-]+)"', body))
        self.assertGreater(len(keys), 20)
        for key in keys:
            if not key.startswith(("home:", "presets:")):
                self.assertIn(f'"{key}"', SETUP, key)

    def changes(self, changes, steps, redo=(), more=()):
        return run({"data": {"history": {"steps": steps, "redo": list(redo)}}, "changes": changes,
                    "steps": [["open", "changes", {"now": NOW}], *more]})

    def test_the_newest_step_says_undo_and_the_older_ones_go_back(self):
        changes = [{"at": at(22, 19), "what": "Preset Cozy", "by": "You, in the window", "step": 2},
                   {"at": at(22, 18), "what": "Color on Desk", "by": "Phone", "step": 1}]
        steps = [{"id": 2, "what": "Preset Cozy", "at": at(22, 19)}, {"id": 1, "what": "Color on Desk", "at": at(22, 18)}]
        got = self.changes(changes, steps, more=[["press", 1, "Go back"]])
        newest, older = got["shots"][0]["rows"]
        self.assertEqual(newest["buttons"], ["Undo: put your lights back as they were before: Preset Cozy"])
        self.assertEqual(older["buttons"], ["Phone: open its setting",
                                            "Go back: put your lights back as they were before: Color on Desk. The changes after it are taken back too"])
        self.assertIn("Undo", newest["text"])
        self.assertIn("Go back", older["text"])
        self.assertIn("Put your lights back as they were before: Color on Desk. The changes after it are taken back too", got["shots"][0]["texts"])     # (the tooltip)
        self.assertEqual(got["calls"], [["change_log"], ["undoTo", 1]])
        self.assertEqual(got["closed"], 1)
        self.clean(got)

    def test_a_step_without_an_entry_has_its_own_row_at_its_own_time_and_every_step_is_there_once(self):
        changes = [{"at": at(22, 19), "what": "All off", "by": "Phone"},
                   {"at": at(22, 17), "what": "Color on Desk", "by": "You, in the window", "step": 1},
                   {"at": at(22, 16), "what": "All on", "by": "Tray", "step": 99}]        # (a step that is gone meanwhile)
        steps = [{"id": 2, "what": "Breathing exercise", "at": at(22, 18)}, {"id": 1, "what": "Color on Desk", "at": at(22, 17)}]
        got = self.changes(changes, steps)
        rows = got["shots"][0]["rows"]
        self.assertEqual([r["parts"]["history-what"] for r in rows], ["All off", "Breathing exercise", "Color on Desk", "All on"])
        self.assertNotIn("history-by", rows[1]["parts"])
        self.assertEqual(rows[1]["buttons"], ["Undo: put your lights back as they were before: Breathing exercise"])
        self.assertEqual(rows[3]["buttons"], [])
        self.assertEqual(sum("put your lights" in b for r in rows for b in r["buttons"]), 2)
        self.clean(got)

    def test_what_you_undid_stays_on_top(self):
        redo = [{"id": 3, "what": "All off", "at": at(22, 19, 5)}, {"id": 4, "what": "All on", "at": at(22, 19, 6)}]
        got = self.changes([{"at": at(22, 19), "what": "Undo", "by": "You, in the window"}], [], redo, [["press", 0, "Redo"]])
        shot = got["shots"][0]
        self.assertEqual(shot["heads"], ["Undone", "Today"])
        self.assertEqual(shot["rows"][0]["buttons"], ["Redo it: All off"])
        self.assertIn("1 more after it: redo again for the next one.", shot["text"])
        self.assertIn(["redo"], got["calls"])
        self.clean(got)

    def test_nothing_changed_is_one_line(self):
        got = self.changes([], [])
        self.assertEqual(got["shots"][0]["rows"], [])
        self.assertIn("Nothing has changed your lights since Glowstage started.", got["shots"][0]["text"])
        self.assertNotIn("Newest first", got["shots"][0]["text"])

if __name__ == "__main__":
    unittest.main()
