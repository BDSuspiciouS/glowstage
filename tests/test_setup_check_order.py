"""Check my setup shows what needs you first: problems, then looks, the fine rows in one closed fold below, and the
copied text in the same order (setup.js is drawn with tests/setup_check_runner.js, run with Node)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage import setup_check
from glowstage.setup_check import BAD, OK, UNKNOWN, WARN, Result

HERE = Path(__file__).parent
RUNNER = HERE / "setup_check_runner.js"
WORDS = {"pending": "Checking", "ok": "OK", "warn": "Look at", "bad": "Problem", "unknown": "Couldn't check"}

SAMPLE = [("Lights", "warn"), ("OpenRGB", "bad"), ("Network lights", "ok"), ("Phone remote", "warn"), ("Sound", "ok"),
          ("Screen sync", "ok"), ("Counter-Strike 2", "bad"), ("Updates", "ok"), ("Backups", "ok"), ("Settings file", "ok")]


def rows(spec, level_override=None):
    return [{"id": t.lower().replace(" ", "_"), "title": t, "level": level_override or lv, "word": WORDS[level_override or lv],
             "text": t + " text.", "details": [], "action": None, "tip": ""} for t, lv in spec]


def draw(spec, running=False, level=None):
    r = subprocess.run(["node", str(RUNNER)], input=json.dumps({"rows": rows(spec, level), "running": running}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Window(unittest.TestCase):
    def test_problems_first_then_looks_each_in_their_own_order(self):
        out = draw(SAMPLE)
        self.assertEqual(out["top"], ["OpenRGB", "Counter-Strike 2", "Lights", "Phone remote"])

    def test_the_fine_rows_are_in_one_closed_fold_with_their_count(self):
        out = draw(SAMPLE)
        self.assertEqual(out["fold"], "6 things are fine")
        self.assertFalse(out["foldOpen"])
        self.assertEqual(out["fine"], ["Network lights", "Sound", "Screen sync", "Updates", "Backups", "Settings file"])

    def test_one_fine_row_is_singular(self):
        out = draw([("Lights", "bad"), ("Backups", "ok")])
        self.assertEqual(out["fold"], "1 thing is fine")

    def test_couldnt_check_comes_after_the_looks_and_before_the_fine_ones(self):
        out = draw([("A", "ok"), ("B", "unknown"), ("C", "warn"), ("D", "bad")])
        self.assertEqual(out["top"], ["D", "C", "B"])
        self.assertEqual(out["fold"], "1 thing is fine")

    def test_nothing_to_look_at_folds_all_rows_closed(self):
        out = draw(SAMPLE, level="ok")
        self.assertEqual(out["top"], [])
        self.assertEqual(out["fold"], "All 10 things are fine")
        self.assertFalse(out["foldOpen"])
        self.assertEqual(len(out["fine"]), 10)

    def test_while_it_runs_the_rows_stay_as_they_come_with_no_fold(self):
        spec = [("Lights", "ok"), ("OpenRGB", "bad"), ("Sound", "pending")]
        self.assertEqual(draw(spec, running=True)["top"], ["Lights", "OpenRGB", "Sound"])
        self.assertIsNone(draw(spec, running=True)["fold"])

    def test_a_row_that_became_fine_moves_into_the_fold(self):
        before = draw(SAMPLE)
        after = draw([(t, "ok" if t == "OpenRGB" else lv) for t, lv in SAMPLE])
        self.assertIn("OpenRGB", before["top"])
        self.assertNotIn("OpenRGB", after["top"])
        self.assertEqual(after["fold"], "7 things are fine")
        self.assertIn("OpenRGB", after["fine"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Keyboard(unittest.TestCase):
    """The list is drawn again after a button: the keyboard goes back to that row, never to another row's button."""

    def after(self, key, *rows):
        r = subprocess.run(["node", str(RUNNER)], input=json.dumps({"focus": {"rows": rows, "key": key}}),
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_same_rows_button_when_it_is_still_there(self):
        self.assertEqual(self.after("cs2", ["openrgb", "button"], ["cs2", "button"]), "cs2")

    def test_the_list_when_the_row_is_fixed_gone_or_folded_away(self):
        self.assertEqual(self.after("cs2", ["openrgb", "button"], ["cs2", ""]), "the list")
        self.assertEqual(self.after("cs2", ["openrgb", "button"]), "the list")
        self.assertEqual(self.after("cs2", ["openrgb", "button"], ["cs2", "folded"]), "the list")


class CopiedText(unittest.TestCase):
    def test_every_row_is_in_the_text_in_the_new_order(self):
        results = [Result(k, t, lv, t + " text.") for (t, lv), k in zip(SAMPLE, "abcdefghij")]
        text = setup_check.as_text(results)
        titles = [line.split("] ", 1)[1].split(":")[0] for line in text.splitlines() if line.startswith("[")]
        self.assertEqual(titles, ["OpenRGB", "Counter-Strike 2", "Lights", "Phone remote", "Network lights", "Sound",
                                  "Screen sync", "Updates", "Backups", "Settings file"])

    def test_the_state_keeps_the_checks_order_for_the_window_to_sort(self):
        self.assertEqual(setup_check.NEEDS_FIRST, {BAD: 0, WARN: 1, UNKNOWN: 2})
        self.assertNotIn(OK, setup_check.NEEDS_FIRST)


class Mock(unittest.TestCase):
    def test_the_mock_can_show_nothing_to_look_at(self):
        mock_js = (HERE.parent / "glowstage" / "ui" / "mock.js").read_text(encoding="utf-8")
        self.assertIn("check=fine", mock_js)


if __name__ == "__main__":
    unittest.main()
