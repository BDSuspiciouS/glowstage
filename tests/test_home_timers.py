"""Home's header: Color & effects, one Timers button with a menu (Focus timer, Countdown, Breathe, Sleep timer) and
All off. The four old buttons stay as unseen buttons with their ids, so every other way in (Ctrl+K, What's new,
the jumps of Coming up and What's switched on) still presses the same handler. A running timer shows on the Timers
button. The code is cut out of glowstage/ui/app.js and run with Node (tests/home_timers_runner.js); the rest is read as text."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "home_timers_runner.js"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")

TITLES = {"focus-timer": "Work and break rounds", "countdown": "A kitchen timer in light", "breathe": "A calm minute of breathing",
          "sleep-timer": "Fade out and switch off after a while"}
IDS = list(TITLES)


def run(data, open_menu=False):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"data": data, "titles": TITLES, "open": open_menu}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def header():
    m = re.search(r'<div id="home-actions" class="head-actions">(.*?)\n        </div>\n      </header>', HTML, re.S)
    return m.group(1)


class Header(unittest.TestCase):
    def test_three_buttons_show(self):
        seen = re.sub(r'<div id="timer-buttons" hidden>.*?</div>', "", header(), flags=re.S)
        self.assertEqual(re.findall(r'<button id="([\w-]+)"', seen), ["all-color", "timers", "all-power"])

    def test_the_old_buttons_are_still_there_with_their_ids_and_handlers(self):
        box = re.search(r'<div id="timer-buttons" hidden>(.*?)</div>', header(), re.S).group(1)
        self.assertEqual(re.findall(r'<button id="([\w-]+)"', box), IDS)
        for ident, handler in zip(IDS, ["openFocus", "openCountdown", "openBreathe", "openSleepTimer"]):
            self.assertIn(f'$("#{ident}").addEventListener("click", {handler})', APP)

    def test_the_timers_button_is_a_menu_button(self):
        tag = re.search(r'<button id="timers"[^>]*>', HTML).group(0)
        for part in ('aria-haspopup="menu"', 'aria-expanded="false"'):
            self.assertIn(part, tag)
        self.assertIn('id="timers-state"', HTML)

    def test_the_jumps_to_a_timer_land_on_the_timers_button(self):
        self.assertIn('el.closest("#timer-buttons")) el = $("#timers")', APP)

    def test_the_menu_is_the_one_of_the_more_buttons(self):
        self.assertIn('openActionMenu(btn, timerItems(), "Timers")', APP)
        self.assertIn('role: "menu"', SETUP)
        self.assertIn('role: "menuitem"', SETUP)
        self.assertIn('e.key === "Escape"', SETUP)
        self.assertIn("closeActionMenu(true)", SETUP)
        self.assertIn('"pointerdown", outside', SETUP)
        self.assertIn('e.key === "ArrowDown"', APP)         # (the down arrow opens it, as on a More button)
        self.assertIn(".pop-item.has-icon", CSS)

    def test_the_row_stays_one_line_where_it_fits(self):
        self.assertRegex(CSS, r"\.head-actions\s*\{[^}]*flex-wrap:\s*wrap")
        self.assertIn("renderTimersButton();", APP)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Behaviour(unittest.TestCase):
    def test_the_menu_lists_the_four_with_icons_and_their_tooltips(self):
        r = run({})
        self.assertEqual([i["text"] for i in r["items"]], ["Focus timer", "Countdown", "Breathe", "Sleep timer"])
        self.assertEqual([i["icon"] for i in r["items"]], ["timer", "timer", "breath", "moon"])
        for item, ident in zip(r["items"], IDS):
            self.assertEqual(item["hint"], TITLES[ident])
            self.assertEqual(item["label"], item["text"])

    def test_choosing_one_presses_the_old_button(self):
        self.assertEqual(run({})["clicks"], IDS)

    def test_the_button_is_quiet_when_nothing_runs(self):
        r = run({"countdown": {"items": []}, "breathe": {"phase": "done"}, "focus": None, "sleep": None})
        self.assertEqual(r["running"], [])
        self.assertEqual(r["button"], {"text": "", "hidden": True, "running": False, "aria": "Timers"})

    def test_one_running_timer_shows_by_name(self):
        for data, name, ident in [({"focus": {"phase": "work"}}, "Focus", "focus-timer"),
                                  ({"countdown": {"items": [{"id": 1}]}}, "Countdown", "countdown"),
                                  ({"breathe": {"phase": "in", "pattern": "x"}}, "Breathe", "breathe"),
                                  ({"sleep": {"until": 1}}, "Sleep", "sleep-timer")]:
            r = run(data)
            self.assertEqual(r["running"], [ident])
            self.assertEqual((r["button"]["text"], r["button"]["hidden"], r["button"]["running"]), (name, False, True))
            self.assertTrue(r["button"]["aria"].startswith("Timers, ") and r["button"]["aria"].endswith(" running"))
            self.assertTrue(next(i for i in r["items"] if i["text"].startswith(name))["hint"].startswith("Running. "))

    def test_several_running_are_counted_and_named_for_a_screen_reader(self):
        r = run({"focus": {"phase": "work"}, "sleep": {"until": 1}})
        self.assertEqual(r["button"]["text"], "2 running")
        self.assertEqual(r["button"]["aria"], "Timers, Focus timer and Sleep timer running")

    def test_the_button_opens_and_closes_the_menu(self):
        self.assertEqual(run({})["toggle"], [["open", "timers", "Timers", 4]])
        self.assertEqual(run({}, open_menu=True)["toggle"], [["close", True]])


if __name__ == "__main__":
    unittest.main()
