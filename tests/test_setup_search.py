"""Setup's "Find a setting" field: the settings Ctrl+K finds, only those, at most eight, in a short list under the
field (reads glowstage/ui/app.js, index.html and style.css; the field itself runs with Node against a small
stand-in for the page, tests/setup_find_field_runner.js)."""

import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "setup_find_field_runner.js"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")


def run(steps):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(steps), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def typed(text):
    return run([{"type": text}])[0]


class Matching(unittest.TestCase):
    def test_empty_field_finds_nothing_and_shows_no_list(self):
        s = typed("   ")
        self.assertEqual(s["rows"], [])
        self.assertTrue(s["popHidden"])
        self.assertEqual(s["expanded"], "false")

    def test_settings_only_with_their_place(self):
        found = run([{"matches": "volume"}])[0]["matches"]
        self.assertTrue(found)
        self.assertEqual(found[0]["go"], "volume-keys")
        for m in found:
            self.assertTrue(m["tag"].startswith("Setup"), m)

    def test_ranked_like_ctrl_k(self):
        self.assertIn("searchMatches(items, query)", APP)
        for q in ("game", "start", "light"):
            names = [m["name"] for m in run([{"matches": q}])[0]["matches"]]
            self.assertLessEqual(len(names), 8)
            self.assertEqual(len(names), len(set(names)))

    def test_at_most_eight(self):
        self.assertEqual(len(typed("a")["rows"]), 8)       # (a letter in many names: more than eight exist)

    def test_rows_show_name_and_where(self):
        row = typed("volume")["rows"][0]
        self.assertEqual(row["where"], "Setup · Keyboard")
        self.assertIn("volume", row["name"].lower())
        self.assertEqual(row["role"], "option")

    def test_nothing_matches(self):
        s = typed("zzqqxx")
        self.assertEqual(s["rows"], [])
        self.assertFalse(s["popHidden"])
        self.assertFalse(s["emptyHidden"])
        self.assertTrue(s["listHidden"])
        self.assertIn('role="status" hidden>Nothing matches that</p>', INDEX)      # (the words are in the page itself)


class Keys(unittest.TestCase):
    def test_arrows_move_and_wrap(self):
        a, b, c, d = run([{"type": "a"}, {"key": "ArrowDown"}, {"key": "ArrowUp"}, {"key": "ArrowUp"}])
        self.assertEqual(a["active"], "setup-find-0")
        self.assertEqual(b["active"], "setup-find-1")
        self.assertEqual(c["active"], "setup-find-0")
        self.assertEqual(d["active"], "setup-find-7")
        self.assertEqual([r["selected"] for r in d["rows"]].count("true"), 1)
        self.assertEqual(d["rows"][7]["selected"], "true")

    def test_enter_runs_the_chosen_row_and_clears(self):
        s = run([{"type": "volume"}, {"key": "Enter"}])[1]
        self.assertEqual(s["calls"], ["volume-keys"])
        self.assertEqual(s["value"], "")
        self.assertTrue(s["popHidden"])
        self.assertEqual(s["expanded"], "false")
        self.assertEqual(s["active"], "")

    def test_enter_on_second_row(self):
        found = run([{"matches": "game"}])[0]["matches"]
        s = run([{"type": "game"}, {"key": "ArrowDown"}, {"key": "Enter"}])[2]
        self.assertEqual(s["calls"], [found[1]["go"]])

    def test_enter_with_nothing_does_nothing(self):
        s = run([{"type": "zzqqxx"}, {"key": "Enter"}])[1]
        self.assertEqual(s["calls"], [])
        self.assertEqual(s["value"], "zzqqxx")

    def test_escape_closes_then_clears(self):
        _, one, two, three = run([{"type": "volume"}, {"key": "Escape"}, {"key": "Escape"}, {"key": "Escape"}])
        self.assertTrue(one["popHidden"])
        self.assertEqual(one["expanded"], "false")
        self.assertEqual(one["value"], "volume")
        self.assertTrue(one["stopped"])
        self.assertEqual(two["value"], "")
        self.assertTrue(two["stopped"])
        self.assertFalse(three["stopped"])            # (nothing left to close: Esc goes on to the window)

    def test_down_reopens_a_closed_list(self):
        s = run([{"type": "volume"}, {"key": "Escape"}, {"key": "ArrowDown"}])[2]
        self.assertFalse(s["popHidden"])
        self.assertEqual(s["expanded"], "true")

    def test_click_runs_that_row(self):
        found = run([{"matches": "game"}])[0]["matches"]
        s = run([{"type": "game"}, {"click": 2}])[1]
        self.assertEqual(s["calls"], [found[2]["go"]])
        self.assertEqual(s["value"], "")
        self.assertTrue(s["popHidden"])

    def test_click_outside_closes_but_keeps_text(self):
        s = run([{"type": "volume"}, {"outside": True}])[1]
        self.assertTrue(s["popHidden"])
        self.assertEqual(s["value"], "volume")

    def test_click_inside_field_keeps_it_open(self):
        s = run([{"type": "volume"}, {"inside": True}])[1]
        self.assertFalse(s["popHidden"])

    def test_focus_with_text_reopens(self):
        s = run([{"type": "volume"}, {"outside": True}, {"focus": True}])[2]
        self.assertFalse(s["popHidden"])


class Markup(unittest.TestCase):
    def test_field_sits_in_setup_header_with_aria(self):
        head = INDEX[INDEX.index('id="page-setup"'):INDEX.index('id="settings-body"')]
        self.assertIn('class="page-head"', head)
        tag = re.search(r'<input id="setup-find-input"[^>]*>', head).group(0)
        for want in ('type="search"', 'role="combobox"', 'placeholder="Find a setting"', 'aria-label="Find a setting"',
                     'aria-expanded="false"', 'aria-controls="setup-find-list"', 'aria-activedescendant=""',
                     'aria-autocomplete="list"', "text-input"):
            self.assertIn(want, tag)
        self.assertIn('<ul id="setup-find-list"', head)
        self.assertIn('role="listbox"', head)
        self.assertIn("Ctrl+K searches everything", head)
        self.assertIn('id="setup-find-empty" class="qs-empty muted" role="status"', head)

    def test_bound_at_start_and_styled(self):
        self.assertIn("bindSetupFind();", APP)
        self.assertIn(".setup-find-pop", CSS)
        self.assertIn(".setup-find-input", CSS)


if __name__ == "__main__":
    unittest.main()
