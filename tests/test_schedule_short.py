"""Setup → Schedule is short: the times are one tight list with the clock in a column of its own, what is over is one closed
line, the parts under the times that are on are in view and the others are behind one line that names them, and leaving the
tab closes those folds again. The code is cut out of glowstage/ui/setup.js and drawn with the page's real h()
(tests/schedule_short_runner.js); the dates used are far from today, so nothing depends on the clock."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "schedule_short_runner.js"
SETUP = (UI / "setup.js").read_text("utf-8")
APP = (UI / "app.js").read_text("utf-8")
CSS = (UI / "style.css").read_text("utf-8")
EVERY = [0, 1, 2, 3, 4, 5, 6]
PARTS = ["Night limit", "Quiet hours", "OK to wake", "Break reminders", "While you're away", "New Year's Eve"]
KINDS = [{"key": "look", "title": "Look away", "on": False, "every": 20, "choices": [20], "hint": "Look far away."}]


def entry(time, **more):
    return {"time": time, "days": EVERY, "action": "off", "enabled": True, **more}


def page(schedules=(), steps=(), **data):
    case = {"data": {"schedules": list(schedules), "presets": [], "groups": [], "devices": [], "settings": {},
                     "sun": {"sunrise": "08:45", "sunset": "16:30"}, "revision": 1,
                     "breakReminders": {"on": False, "kinds": KINDS, "lights": "", "groups": []}, **data},
            "steps": list(steps)}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True, encoding="utf-8",
                         check=True, cwd=ROOT).stdout
    return json.loads(out)


NIGHT = {"on": True, "from": "23:00", "to": "07:00", "max": 30, "choices": [30]}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheList(unittest.TestCase):
    def test_the_clock_stands_in_its_own_column(self):
        got = page([entry("07:00"), entry("sunset", offset=-30)])[0]
        self.assertEqual(got["rows"], [["07:00", "Every day · Lights off"], ["16:00", "30 min before sunset · Every day · Lights off"]])

    def test_how_it_works_is_beside_the_add_button(self):
        got = page([entry("07:00")])[0]
        self.assertEqual(got["addLine"], [["button", "details"], "Add another time"])

    def test_what_is_over_is_one_closed_line_with_its_remove_buttons_inside(self):
        got = page([entry("07:00"), entry("08:00", date="2001-01-01", ran="2001-01-01")])[0]
        self.assertEqual(got["past"], {"line": "1 that is over", "open": False, "rows": 1})
        two = page([entry("08:00", date="2001-01-01", ran="2001-01-01"), entry("09:00", date="2001-01-02")])[0]
        self.assertEqual(two["past"]["line"], "2 that are over 1 didn't run")
        self.assertIsNone(page([entry("07:00")])[0]["past"])

    def test_nothing_shows_as_an_object_or_an_empty_value(self):
        got = page([entry("07:00"), entry("sunset", date="2001-01-01"), entry("09:00", enabled=False)], night=NIGHT)[0]
        for bad in ("[object", "undefined", "NaN", "null"):
            self.assertNotIn(bad, got["text"])

    def test_after_a_remove_the_focus_goes_to_the_row_that_follows(self):
        got = page([entry("07:00"), entry("08:00"), entry("09:00")], steps=[["remove", 1]])[1]
        self.assertEqual([r[0] for r in got["rows"]], ["07:00", "09:00"])
        self.assertEqual(got["focused"], [f'#set-schedule details[data-fold="sched-{got["keys"][1]}"] > summary'])

    def test_after_removing_the_last_one_it_goes_to_the_row_before(self):
        got = page([entry("07:00"), entry("08:00")], steps=[["remove", 1]])[1]
        self.assertEqual(got["focused"], [f'#set-schedule details[data-fold="sched-{got["keys"][0]}"] > summary'])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheParts(unittest.TestCase):
    def test_all_off_is_one_line_that_names_them(self):
        got = page()[0]
        self.assertEqual(got["inView"], [])
        self.assertEqual(got["more"]["line"], "More: night limit, quiet hours, OK to wake, break reminders, while you're away, New Year's Eve")
        self.assertFalse(got["more"]["open"])
        self.assertEqual(got["more"]["parts"], PARTS)

    def test_what_is_on_is_in_view_with_its_settings_open(self):
        got = page(night=NIGHT, settings={"newyear_countdown": True},
                   breakReminders={"on": True, "kinds": [{**KINDS[0], "on": True}], "lights": "", "groups": []})[0]
        self.assertEqual(got["inView"], ["Night limit", "Break reminders", "New Year's Eve"])
        self.assertEqual(got["more"]["line"], "More: quiet hours, OK to wake, while you're away")
        self.assertEqual(got["partsOpen"], ["night", "breaks", "newyear"])

    def test_a_row_stays_where_it_is_while_you_switch_it(self):
        got = page(steps=[["data", {"night": NIGHT}]])
        self.assertEqual(got[1]["inView"], [])
        self.assertIn("Night limit", got[1]["more"]["parts"])
        self.assertEqual(got[1]["partsOpen"], ["night"])
        back = page(night=NIGHT, steps=[["data", {"night": {**NIGHT, "on": False}}]])
        self.assertEqual(back[1]["inView"], ["Night limit"])

    def test_leaving_the_tab_closes_the_folds_and_picks_again(self):
        got = page([entry("08:00", date="2001-01-01", ran="2001-01-01")],
                   steps=[["open", "sched-more"], ["open", "sched-past"], ["open", "sched-quiet"], ["data", {"night": NIGHT}], ["leave", None]])
        self.assertTrue(got[3]["more"]["open"] and got[3]["past"]["open"])
        self.assertFalse(got[5]["more"]["open"] or got[5]["past"]["open"])
        self.assertEqual(got[5]["inView"], ["Night limit"])
        self.assertEqual(got[5]["partsOpen"], ["night"])


class TheRest(unittest.TestCase):
    def test_leaving_the_tab_or_the_page_forgets_what_was_in_view(self):
        self.assertIn('if (S.setupTab === "schedule" && id !== "schedule") S.schedParts = null;', SETUP)
        self.assertIn("if (page !== S.page) S.schedParts = null;", APP)

    def test_a_redraw_keeps_the_focus_on_a_line_that_opens_a_fold(self):
        self.assertIn('el.tagName === "SUMMARY" ? el.parentElement.getAttribute("data-fold") : ""', SETUP)
        self.assertIn('details[data-fold="${loc.fold.replace(', SETUP)       # (escaped: a light's key holds its id)

    def test_the_times_are_one_list_and_an_app_look_keeps_its_card(self):
        self.assertRegex(CSS, r"#set-schedule \.sched-list \{ gap: 0;")
        self.assertRegex(CSS, r"#set-schedule \.sched-row \{[^}]*border-top: 1px solid var\(--line\)")
        self.assertRegex(CSS, r"\.sched-clock \{[^}]*tabular-nums")


if __name__ == "__main__":
    unittest.main()
