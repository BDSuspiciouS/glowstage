"""The opened time of Setup → Schedule: a small form with a word before each line, and one sentence that says what it will do.
The code is cut out of glowstage/ui/setup.js and run with Node (tests/schedule_form_runner.js) with a fixed clock."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

RUNNER = Path(__file__).parent / "schedule_form_runner.js"
CSS = (Path(__file__).parent.parent / "glowstage" / "ui" / "style.css").read_text("utf-8")

EVERY = [0, 1, 2, 3, 4, 5, 6]
WEEK = [0, 1, 2, 3, 4]
NOW = "2026-12-22T15:00:00"        # (a Tuesday)


def entry(time, action, days=EVERY, **more):
    return {"time": time, "days": days, "action": action, "enabled": True, **more}


ENTRIES = [
    entry("07:00", "wake:30", WEEK, then="Focus"),                                # 0
    entry("sunrise", "on", [5, 6], offset=0, lights="group:Desk"),                # 1
    entry("sunset", "preset:Late night", [0, 2, 4], offset=-30, over=30),         # 2
    entry("08:00", "preset:Focus", date="03-14"),                                 # 3
    entry("20:00", "off", date="2026-12-24", lights="pc"),                        # 4
    entry("23:30", "sleep:45"),                                                   # 5
    entry("09:00", "wake:15", [5, 6], then="Old sunrise"),                        # 6
    entry("07:30", "on", WEEK, lights="group:Gone"),                              # 7
    entry("21:00", "preset:Deleted"),                                             # 8
    entry("23:00", "off", skip="2026-12-22"),                                     # 9
    entry("22:00", "on", leeway=15, lights="room"),                               # 10
    entry("10:00", "show", date="2026-12-01"),                                    # 11
    entry("12:00", "off", enabled=False),                                         # 12
    entry("00:10", "wake:30", WEEK),                                              # 13
]
DATA = {"schedules": ENTRIES, "presets": [{"name": "Focus", "effects": []}, {"name": "Late night", "effects": []}],
        "groups": [{"name": "Desk", "ids": []}], "sun": {"sunrise": "08:45", "sunset": "16:30"}, "revision": 1,
        "scheduleToday": [""] * 10 + ["Today at 22:07"]}


def run(case):
    got = subprocess.run([shutil.which("node"), str(RUNNER)], input=json.dumps({"now": NOW, "data": DATA, **case}),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    if got.returncode:
        raise AssertionError(got.stderr)
    return json.loads(got.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        upcoming = [{"kind": "schedule", "index": 0, "entry": ENTRIES[0], "at": "2026-12-23T06:30:00"},
                    {"kind": "schedule", "index": 2, "entry": ENTRIES[2], "at": "2026-12-23T16:00:00"},
                    {"kind": "schedule", "index": 7, "entry": ENTRIES[7], "at": "2026-12-23T07:30:00"},      # (gone: it says nothing about when)
                    {"kind": "schedule", "index": 9, "entry": ENTRIES[9], "at": "2026-12-22T23:00:00", "skipped": True}]
        cls.got = run({"upcoming": upcoming})
        cls.rows = cls.got["rows"]

    def test_every_line_has_its_word(self):
        base = ["When", "Repeat", "Do"]
        for i, row in enumerate(self.rows):
            action = ENTRIES[i]["action"]
            extra = ["How fast"] if action.startswith("preset:") else ["Then"] if action.startswith("wake:") else []
            with self.subTest(entry=i):
                self.assertEqual(row["labels"], base + extra)

    def test_what_it_repeats_on_is_one_of_three(self):
        self.assertEqual([self.rows[i]["kind"] for i in (0, 3, 4)], ["Days of the week", "Every year", "One date"])
        self.assertEqual([self.rows[i]["days"] for i in (0, 3, 4)], [7, 0, 0])
        self.assertIn("Every day Weekdays Weekends", self.rows[0]["editor"])
        self.assertIn("Year", self.rows[4]["controls"])
        self.assertNotIn("Year", self.rows[3]["controls"])

    def test_the_sentence_of_each_kind(self):
        want = [
            "Every weekday, your lights wake up slowly from 06:30, are fully up at 07:00 and end on Focus. Next: tomorrow, starting at 06:30.",
            "Every Saturday and Sunday at sunrise the lights in Desk come on.",
            "Every Monday, Wednesday and Friday 30 min before sunset your lights start changing to Late night, and show it 30 minutes later. Next: tomorrow 16:00.",
            "Every year on 14 March at 08:00 your lights show Focus.",
            "On 24 December 2026 at 20:00 your PC lights go off.",
            "Every day at 23:30 your lights start fading, and they're off at 00:15.",
            "Every Saturday and Sunday, your lights wake up slowly from 08:45, are fully up at 09:00 and end in warm white.",
            "Every weekday at 07:30 nothing happens, because the group Gone is removed.",
            "Every day at 21:00 nothing happens, because the preset Deleted is removed.",
            "Every day at 23:00 your lights go off. Skips 23:00 today.",
            "Every day at 22:00 your room lights come on. Today at 22:07. The time changes a little each day: up to 15 minutes after the time above.",
            "This was for 1 Dec 2026, so it won't run again.",
            "Every day at 12:00 your lights go off. It is switched off, so nothing happens.",
            "Every weekday, your lights wake up slowly from 23:40 the evening before and are fully up at 00:10.",
        ]
        for i, text in enumerate(want):
            with self.subTest(entry=i):
                self.assertEqual(self.rows[i]["sentence"], text)

    def test_warnings_are_clear_and_next_to_their_line(self):
        self.assertIn("Old sunrise is removed", self.rows[6]["warns"][0])
        self.assertIn("That group is removed", self.rows[7]["warns"][0])
        self.assertIn("Deleted is removed", self.rows[8]["warns"][0])
        self.assertIn("Didn't run on 1 Dec 2026", self.rows[11]["warns"][0])
        self.assertEqual(self.rows[0]["warns"], [])

    def test_skip_and_the_leeway(self):
        self.assertEqual(self.rows[9]["skip"], ["Undo skip"])
        self.assertEqual(self.rows[0]["skip"], ["Skip the next one"])
        self.assertEqual(self.rows[4]["skip"], [])                  # (one date: the switch is the way)
        self.assertEqual(self.rows[0]["vary"], {"line": "More: vary the time a little each day", "open": False})
        self.assertTrue(self.rows[10]["vary"]["open"])

    def test_no_sun_today_is_said_and_nothing_is_guessed(self):
        row = run({"data": {**DATA, "sun": {}}})["rows"][2]
        self.assertEqual(row["warns"], ["There is no sunset today, so it doesn't run today."])
        self.assertNotIn("Next", row["sentence"])

    def test_no_stray_values(self):
        for bad in ("[object", "undefined", "NaN"):
            self.assertNotIn(bad, self.got["text"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatIsSaved(unittest.TestCase):
    def saved(self, row, name, value=None):
        got = run({"act": {"row": row, "name": name, "value": value}})
        method, items = got["calls"][0][0], got["calls"][0][1]
        self.assertEqual(method, "set_schedules")
        self.assertEqual(len(items), len(ENTRIES))
        for i, item in enumerate(items):
            if i != row:
                self.assertEqual(item, ENTRIES[i])
        return items[row]

    def test_the_three_choices_save_what_the_list_and_switch_saved(self):
        base = dict(ENTRIES[0])
        self.assertEqual(self.saved(0, "Every year"), {**base, "date": "12-22"})
        self.assertEqual(self.saved(0, "One date"), {**base, "date": "2026-12-22"})
        self.assertEqual(self.saved(3, "One date"), {**ENTRIES[3], "date": "2027-03-14"})
        self.assertEqual(self.saved(4, "Every year"), {**ENTRIES[4], "date": "12-24"})
        self.assertEqual(self.saved(4, "Days of the week"), {k: v for k, v in ENTRIES[4].items() if k != "date"})

    def test_days_and_the_quick_ones(self):
        self.assertEqual(self.saved(0, "Weekends")["days"], [5, 6])
        self.assertEqual(self.saved(0, "Saturday")["days"], [0, 1, 2, 3, 4, 5])

    def test_the_other_controls(self):
        self.assertEqual(self.saved(0, "Preset after the wake-up", ""), {k: v for k, v in ENTRIES[0].items() if k != "then"})
        self.assertEqual(self.saved(2, "How fast the preset arrives", "0"), {k: v for k, v in ENTRIES[2].items() if k != "over"})
        self.assertEqual(self.saved(10, "How exact the time is", "0"), {k: v for k, v in ENTRIES[10].items() if k != "leeway"})
        self.assertEqual(self.saved(5, "What happens", "off"), {**ENTRIES[5], "action": "off"})

    def test_skip_keeps_the_focus_on_the_button(self):
        got = run({"act": {"row": 0, "name": "Skip the next one at 07:00"}})
        self.assertEqual(got["calls"][0], ["skip_next_schedule", 0, ENTRIES[0]])
        self.assertEqual(got["focused"], 1)


class TheStyle(unittest.TestCase):
    def test_the_words_go_above_when_there_is_no_room(self):
        self.assertIn(".sched-form { display: grid; grid-template-columns: 5em minmax(0, 1fr);", CSS)
        self.assertIn("@container (max-width: 480px)", CSS)
        self.assertIn('\n:where(html[data-zoom="150"]) .sched-form', CSS)


if __name__ == "__main__":
    unittest.main()
