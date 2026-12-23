"""Setup → Schedule at a glance: every time is one line written from its data (when · days · what), with its switch and its
Remove button beside the line and not inside it, its editor under the line; a time you just added opens at once, and an
open one stays open through a redraw. The six parts under it are one row each: title, a few words, a short state and a
switch, with their options only while they are on (tests/test_schedule_short.py: the list, the folds and what is in view). The code is cut out of glowstage/ui/setup.js and run with Node
(tests/schedule_rows_runner.js); the cases don't depend on the date or the time of day."""

import datetime
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "schedule_rows_runner.js"
EVERY = [0, 1, 2, 3, 4, 5, 6]


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def tomorrow():
    return (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


PRESETS = [{"name": "Focus"}, {"name": "Late night"}]
SUN = {"sunrise": "08:18", "sunset": "16:31"}


def data(schedules, **more):
    return {"schedules": schedules, "presets": PRESETS, "sun": SUN, "groups": [{"name": "Desk"}], **more}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheLines(unittest.TestCase):
    def rows(self, schedules):
        return run({"case": "rows", "data": data(schedules)})["rows"]

    def line(self, entry):
        """The row as it reads: the clock time in its column, then the rest."""
        row = self.rows([entry])[0]
        return f"{row['clock']} | {row['line']}"

    def test_a_fixed_time_with_a_wake_up_that_ends_on_a_preset(self):
        self.assertEqual(self.line({"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "wake:30", "then": "Focus", "enabled": True}),
                         "07:00 | Weekdays · Wake up slowly (30 min), then Focus")

    def test_a_sun_time_with_an_offset_shows_todays_time(self):
        self.assertEqual(self.line({"time": "sunset", "offset": -30, "days": EVERY, "action": "preset:Focus", "enabled": True}),
                         "16:01 | 30 min before sunset · Every day · Focus")

    def test_a_sun_time_without_an_offset_and_some_days(self):
        self.assertEqual(self.line({"time": "sunrise", "offset": 0, "days": [0, 2, 4], "action": "on", "lights": "room", "enabled": True}),
                         "08:18 | At sunrise · Mon, Wed, Fri · Lights on (Room lights)")

    def test_a_sun_time_that_does_not_happen_today_says_so(self):
        r = run({"case": "rows", "data": {**data([{"time": "sunrise", "offset": 15, "days": EVERY, "action": "off", "enabled": True}]), "sun": {}}})
        self.assertEqual((r["rows"][0]["clock"], r["rows"][0]["line"]), ("–", "15 min after sunrise (not today) · Every day · Lights off"))

    def test_weekends(self):
        self.assertEqual(self.line({"time": "09:00", "days": [5, 6], "action": "off", "enabled": True}), "09:00 | Weekends · Lights off")

    def test_a_date_every_year_and_a_date_once(self):
        self.assertEqual(self.line({"time": "08:00", "days": EVERY, "date": "12-31", "action": "preset:Focus", "enabled": True}),
                         "08:00 | Dec 31 · every year · Focus")
        self.assertEqual(self.line({"time": "20:00", "days": EVERY, "date": "2099-12-24", "action": "preset:Focus", "enabled": True}),
                         "20:00 | Dec 24, 2099 · Focus")

    def test_a_preset_that_arrives_slowly(self):
        self.assertEqual(self.line({"time": "21:30", "days": EVERY, "action": "preset:Late night", "over": 30, "enabled": True}),
                         "21:30 | Every day · Late night, over 30 min")

    def test_a_group_and_a_fade(self):
        self.assertEqual(self.line({"time": "07:30", "days": [0, 1, 2, 3, 4], "action": "on", "lights": "group:Desk", "enabled": True}),
                         "07:30 | Weekdays · Lights on (Desk)")
        self.assertEqual(self.line({"time": "23:30", "days": EVERY, "action": "sleep:30", "enabled": True}),
                         "23:30 | Every day · Fade off over 30 minutes")

    def test_a_skipped_time_says_so_next_to_the_line(self):
        row = self.rows([{"time": "23:00", "days": EVERY, "action": "preset:Late night", "enabled": True, "skip": tomorrow()}])[0]
        self.assertEqual((row["clock"], row["line"]), ("23:00", "Every day · Late night"))
        self.assertEqual(row["tags"], ["skips tomorrow"])

    def test_a_paused_time_says_so_and_is_not_a_warning(self):
        row = self.rows([{"time": "07:00", "days": EVERY, "action": "off", "enabled": False}])[0]
        self.assertEqual((row["tags"], row["warns"]), (["paused"], []))

    def test_a_warning_stays_on_the_line(self):
        gone = self.rows([{"time": "09:00", "days": [5, 6], "action": "wake:15", "then": "Old sunrise", "enabled": True}])[0]
        self.assertEqual(gone["warns"], ["preset removed"])
        show = self.rows([{"time": "19:15", "days": EVERY, "action": "preset:Old evening", "enabled": True}])[0]
        self.assertEqual((show["line"], show["warns"]), ("Every day · Old evening", ["", "preset removed"]))
        group = self.rows([{"time": "07:30", "days": EVERY, "action": "on", "lights": "group:Gone", "enabled": True}])[0]
        self.assertEqual(group["warns"], ["", "group removed"])
        self.assertEqual(group["line"], "Every day · Lights on (Gone)")     # (the tag says it once)
        past = self.rows([{"time": "20:00", "days": EVERY, "date": "2001-01-01", "action": "on", "enabled": True}])[0]
        self.assertEqual(past["warns"], ["didn't run"])

    def test_a_time_that_only_explains_has_no_tag(self):
        row = self.rows([{"time": "23:30", "days": EVERY, "action": "sleep:30", "leeway": 15, "enabled": True}])[0]
        self.assertEqual(row["tags"], [])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheRow(unittest.TestCase):
    def setUp(self):
        self.r = run({"case": "rows", "data": data([
            {"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "wake:30", "then": "Focus", "enabled": True},
            {"time": "23:00", "days": EVERY, "action": "preset:Late night", "enabled": True}])})

    def test_the_switch_and_remove_sit_beside_the_line_not_in_it(self):
        for row in self.r["rows"]:
            self.assertEqual((row["switchInSummary"], row["buttonInSummary"]), (0, 0))
            self.assertEqual((row["switchInRow"], row["removeInRow"], row["switchOutside"]), (1, 1, True))

    def test_every_time_starts_closed_with_its_editor_under_the_line(self):
        for row in self.r["rows"]:
            self.assertFalse(row["open"])
            self.assertGreaterEqual(row["editorSelects"], 4)       # (when, what, how fast or then, how exact; days or a date are buttons)
            self.assertTrue(row["fold"].startswith("sched-"))
        self.assertNotEqual(self.r["rows"][0]["fold"], self.r["rows"][1]["fold"])

    def test_the_intro_is_one_short_sentence_and_the_rest_is_under_how_it_works(self):
        self.assertEqual(self.r["intro"], "Your lights change by themselves at these times, as long as Glowstage runs.")
        self.assertIn("info:schedule", self.r["infoFolds"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheKeys(unittest.TestCase):
    A = {"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "wake:30", "enabled": True}
    B = {"time": "23:00", "days": EVERY, "action": "preset:Late night", "enabled": True}
    C = {"time": "12:00", "days": EVERY, "action": "off", "enabled": True}

    def steps(self, steps):
        return run({"case": "redraws", "data": data([]), "steps": steps})

    def test_a_time_you_just_added_opens_at_once(self):
        r = self.steps([{"schedules": [self.A, self.B]}, {"schedules": [self.A, self.B, self.C], "added": True}])
        self.assertEqual([x["open"] for x in r["steps"][0]], [False, False])
        self.assertEqual([x["open"] for x in r["steps"][1]], [False, False, True])

    def test_the_add_button_asks_for_it_and_saves_the_new_time(self):
        r = run({"case": "add", "data": data([self.A])})
        self.assertTrue(r["added"])
        self.assertEqual(r["calls"][0][0], "set_schedules")
        self.assertEqual(len(r["calls"][0][1]), 2)

    def test_a_time_that_appears_by_itself_does_not_open(self):
        r = self.steps([{"schedules": [self.A]}, {"schedules": [self.A, self.C]}])
        self.assertEqual([x["open"] for x in r["steps"][1]], [False, False])

    def test_an_open_time_stays_open_when_it_is_drawn_again_and_when_the_list_reorders(self):
        r = self.steps([{"schedules": [self.A, self.B], "open": [1]}, {"schedules": [self.A, self.B]}, {"schedules": [self.B, self.A]}])
        self.assertEqual([x["open"] for x in r["steps"][1]], [False, True])
        self.assertEqual([x["open"] for x in r["steps"][2]], [True, False])

    def test_a_time_you_edit_keeps_its_editor_open(self):
        later = {**self.B, "time": "23:30", "action": "off"}
        r = self.steps([{"schedules": [self.A, self.B], "open": [1]}, {"schedules": [self.A, later]}])
        self.assertEqual([x["open"] for x in r["steps"][1]], [False, True])
        self.assertEqual(r["steps"][0][1]["fold"], r["steps"][1][1]["fold"])

    def test_a_removed_time_does_not_hand_its_open_state_to_another(self):
        r = self.steps([{"schedules": [self.A, self.B, self.C], "open": [1]}, {"schedules": [self.A, self.C]},
                        {"schedules": [self.A, self.B, self.C]}])
        self.assertEqual([x["open"] for x in r["steps"][1]], [False, False])
        self.assertEqual([x["open"] for x in r["steps"][2]], [False, False, False])
        self.assertEqual(r["unfolded"], [])        # (the removed time took its open state with it)

    def test_switching_a_time_off_or_on_keeps_it_the_same_one(self):
        paused = {**self.A, "enabled": False}
        r = self.steps([{"schedules": [self.A, self.B], "open": [0]}, {"schedules": [paused, self.B]}])
        self.assertTrue(r["steps"][1][0]["open"])
        self.assertEqual(r["steps"][0][0]["fold"], r["steps"][1][0]["fold"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheParts(unittest.TestCase):
    def part(self, name, **more):
        return run({"case": "part", "part": name, "data": {"devices": [], "groups": [], "settings": {}, **more}})

    def test_night_limit(self):
        off = self.part("nightPart")
        self.assertEqual((off["title"], off["state"], off["controls"]), ("Night limit", "Off", 0))
        on = self.part("nightPart", night={"on": True, "from": "23:00", "to": "07:00", "max": 30, "choices": [20, 30]})
        self.assertEqual(on["state"], "On · 23:00–07:00 · up to 30%")
        self.assertGreater(on["controls"], 0)
        self.assertEqual(on["switches"], [{"label": "Keep my lights dim at night", "on": True}])
        self.assertEqual(on["folds"], ["sched-night", "info:night"])
        self.assertEqual(on["inLine"], 0)          # (the line that opens the part holds no controls)
        self.assertEqual(on["find"], ["night-limit"])

    def test_quiet_hours(self):
        off = self.part("quietPart")
        self.assertEqual((off["state"], off["controls"]), ("Off", 0))
        on = self.part("quietPart", quietHours={"on": True, "from": "22:00", "to": "06:30", "baby": True, "scripts": False,
                                                "same_as_night": False, "nightOn": False, "nightHours": ["23:00", "07:00"]})
        self.assertEqual(on["state"], "On · 22:00–06:30")
        self.assertGreater(on["controls"], 0)
        self.assertEqual(on["find"], ["quiet-hours"])

    def test_quiet_hours_that_follow_the_night_limit_show_its_hours(self):
        on = self.part("quietPart", quietHours={"on": True, "from": "22:00", "to": "06:30", "same_as_night": True, "nightOn": True,
                                                "hours": ["23:00", "07:00"], "nightHours": ["23:00", "07:00"], "baby": True, "scripts": False})
        self.assertEqual(on["state"], "On · 23:00–07:00")

    def test_ok_to_wake(self):
        base = {"on": False, "light": "", "bed": "19:30", "wake": "07:00", "days": EVERY, "dim": 8, "minutes": 30,
                "dimChoices": [8], "minutesChoices": [30], "phase": "", "trial": False, "text": ""}
        off = self.part("okToWakePart", okToWake=base)
        self.assertEqual((off["state"], off["controls"]), ("Off", 0))
        self.assertEqual(self.part("okToWakePart", okToWake={**base, "on": True})["state"], "On · choose a light")
        on = self.part("okToWakePart", okToWake={**base, "on": True, "light": "lamp"})
        self.assertEqual(on["state"], "On · 19:30–07:00")
        self.assertGreater(on["controls"], 0)
        self.assertEqual(on["find"], ["ok-to-wake"])

    def test_break_reminders_keep_their_kinds_in_a_fold(self):
        kinds = [{"key": "look", "title": "Look away", "on": False, "every": 20, "choices": [20, 30], "hint": "Look far away."},
                 {"key": "stand", "title": "Stand up and move", "on": False, "every": 60, "choices": [30, 60], "hint": "Stand up."}]
        off = self.part("breakRemindersPart", breakReminders={"on": False, "kinds": kinds, "lights": "", "groups": []})
        self.assertEqual(off["state"], "Off")
        self.assertEqual(off["folds"], ["sched-breaks", "info:breaks"])
        on = self.part("breakRemindersPart", breakReminders={"on": True, "kinds": [{**kinds[0], "on": True}, kinds[1]], "lights": "", "groups": []})
        self.assertEqual(on["state"], "On · 1 of 2")
        self.assertEqual(on["find"], ["break-reminders"])

    def test_while_you_are_away(self):
        off = self.part("awayPart")
        self.assertEqual((off["state"], off["controls"]), ("Off", 0))
        on = self.part("awayPart", presence={"on": True, "lights": "room", "groups": [], "when": "sunset", "at": "17:30", "off": "23:30"})
        self.assertEqual(on["state"], "On · around sunset to 23:30")
        self.assertGreater(on["controls"], 0)
        timed = self.part("awayPart", presence={"on": True, "lights": "room", "groups": [], "when": "time", "at": "17:30", "off": "23:30"})
        self.assertEqual(timed["state"], "On · around 17:30 to 23:30")
        self.assertEqual(on["find"], ["presence"])

    def test_new_years_eve(self):
        off = self.part("newYearPart")
        self.assertEqual((off["title"], off["state"], off["controls"]), ("New Year's Eve", "Off", 0))
        on = self.part("newYearPart", settings={"newyear_countdown": True})
        self.assertEqual(on["state"], "On · 31 December")
        self.assertEqual(on["controls"], 1)        # (Try it now)
        self.assertEqual(on["find"], ["newyear"])
        running = self.part("newYearPart", newYear={"on": False, "phase": "count", "trial": True, "text": "Counting down."})
        self.assertEqual(running["controls"], 1)    # (Stop: it stays while a try runs, even when the switch is off)


class TheStyle(unittest.TestCase):
    CSS = (UI / "style.css").read_text("utf-8")

    def test_the_line_leaves_room_for_the_switch_and_the_buttons_sit_beside_it(self):
        self.assertRegex(self.CSS, r"\.sched-row > \.fold > summary \{[^}]*padding: 0 84px 0 0")
        self.assertRegex(self.CSS, r"\.sched-ctl \{[^}]*position: absolute")
        self.assertRegex(self.CSS, r"\.part-head \{[^}]*display: flex")


if __name__ == "__main__":
    unittest.main()
