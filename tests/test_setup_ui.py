"""Setup page fixes that can be tried without a window: a switch the app turns down goes back, the focus finds its
control again after a redraw, a half-typed time is not drawn over, the Change keys window opens once, and the
buttons name their light. The code is cut out of glowstage/ui/setup.js and run with Node (tests/setup_ui_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_ui_runner.js"


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class RefusedSwitch(unittest.TestCase):
    def test_page_is_drawn_again_when_the_app_says_no(self):
        # (nothing in the state changed, so only a reset signature makes the switch go back to what it was)
        for which in ("appSection", "openrgbSection", "leagueCard", "autoUpdateRows"):
            with self.subTest(which):
                r = run({"case": "refusedSwitch", "which": which})
                self.assertEqual(r["sig"], "")
                self.assertEqual(r["refreshed"], 1)

    def test_no_good_news_after_a_refused_update_switch(self):
        r = run({"case": "refusedSwitch", "which": "autoUpdateRows"})
        self.assertFalse([t for t, _ in r["toasts"] if "Checking once a day" in t])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class FocusAfterRedraw(unittest.TestCase):
    @staticmethod
    def focused(r):
        return [i for i, f in enumerate(r["focused"]) if f]

    def test_the_same_one_of_several_with_one_name(self):
        # three schedules, each with a "What happens" list and an "On" switch: the one you used keeps the focus
        spec = [{"tag": "select", "label": "What happens"}, {"tag": "input", "label": "On"}] * 3
        for pick in (1, 3, 5):
            r = run({"case": "focus", "spec": spec, "pick": pick})
            self.assertTrue(r["found"])
            self.assertEqual(self.focused(r), [pick])

    def test_a_control_with_no_name_and_no_row(self):
        spec = [{"tag": "input"}, {"tag": "select"}, {"tag": "input"}, {"tag": "button"}]
        r = run({"case": "focus", "spec": spec, "pick": 2})
        self.assertEqual(self.focused(r), [2])

    def test_by_row_and_by_id_as_before(self):
        spec = [{"tag": "input", "find": "attention"}, {"tag": "select", "find": "attention"}, {"tag": "input", "id": "phone-link"}]
        self.assertEqual(self.focused(run({"case": "focus", "spec": spec, "pick": 1})), [1])
        self.assertEqual(self.focused(run({"case": "focus", "spec": spec, "pick": 2})), [2])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TypingIsLeftAlone(unittest.TestCase):
    def test_what_counts_as_typing(self):
        types = ["text", "password", "number", "time", "date", "none", "checkbox", "range", "textarea"]
        got = dict(zip(types, run({"case": "isTextLike", "types": types})))
        for t in ("text", "password", "number", "time", "date", "none", "textarea"):
            self.assertTrue(got[t], t)
        for t in ("checkbox", "range"):
            self.assertFalse(got[t], t)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ChangeKeysWindow(unittest.TestCase):
    STATE = {"enabled": True, "presets": [], "actions": [
        {"id": "preset:Late night", "label": "Late night", "key": "Ctrl+1", "taken": True, "section": "actions"},
        {"id": "off", "label": "All off", "key": "Ctrl+2", "taken": False, "section": "actions"}]}

    def test_a_second_press_does_not_open_a_second_window(self):
        r = run({"case": "hotkeys", "state": self.STATE, "gate": True})
        self.assertEqual(r["opened"], 1)
        self.assertEqual(r["resumed"], 1)         # (the one window gave the hotkeys back when it closed)
        self.assertEqual(r["openedAgain"], 2)     # (and it opens again afterwards)

    def test_a_key_that_has_a_message_points_to_it(self):
        r = run({"case": "hotkeys", "state": self.STATE})
        self.assertEqual(len(r["msgs"]), 1)
        (taken_id,) = r["msgs"]
        self.assertNotIn(" ", taken_id)
        by_action = dict(r["keys"])
        self.assertEqual(by_action["preset:Late night"], taken_id)
        self.assertEqual(by_action["off"], "")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ButtonNames(unittest.TestCase):
    def test_each_button_says_which_light_or_bridge(self):
        r = run({"case": "buttonNames"})
        named = {t for t, _ in r["lights"] if t in ("Pair", "Hide", "Forget")}
        self.assertEqual(named, {"Pair", "Hide", "Forget"})
        for text, label in r["lights"]:
            if text in named:
                self.assertIn("Desk strip", label, text)
        for text, label in r["hubs"]:
            if text == "More":                                             # (the menu button: "More for Hue bridge")
                self.assertTrue(label.startswith("More for "), label)
                continue
            self.assertTrue(label.startswith(text), (text, label))
        self.assertTrue(any("Hue bridge" in label for _, label in r["hubs"]))
        self.assertTrue(any(label == "Forget DMX" for _, label in r["hubs"]))      # (a bridge with no name: its kind)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class BalanceFailure(unittest.TestCase):
    def test_a_refused_balance_is_said_once(self):
        r = run({"case": "balance", "drags": [5, 10, 15], "reply": [{"ok": False, "error": "It isn't answering"}]})
        self.assertEqual(r["saves"], 3)
        self.assertEqual(r["toasts"], [["It isn't answering", True]])

    def test_it_is_said_again_after_one_that_worked(self):
        bad = {"ok": False, "error": "nope"}
        r = run({"case": "balance", "drags": [1, 2, 3], "reply": [bad, {"ok": True}, bad]})
        self.assertEqual(len(r["toasts"]), 2)

    def test_nothing_to_say_when_it_works(self):
        r = run({"case": "balance", "drags": [5, 10], "reply": [{"ok": True, "result": None}]})
        self.assertEqual(r["toasts"], [])


if __name__ == "__main__":
    unittest.main()
