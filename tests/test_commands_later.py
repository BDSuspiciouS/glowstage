"""Telling Glowstage to do something later from Ctrl+K: "at 21:00 cozy", "in 20 min off", "tomorrow 7:00 wake 30".

Three layers, none of them using the real clock: the parser in glowstage/ui/commands.js (run with Node, with a fixed
"now"), the app side that makes the one-day schedule entry and takes it back (manager.add_once_schedule, the Api calls),
and the window's wiring, read from the source. The entry then runs once through due_schedules and shows as ran.
"""

import datetime
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "commands_runner.js"
UI = ROOT / "glowstage" / "ui"

TUESDAY = "2026-12-01T18:30:20"       # (a Tuesday evening)
CTX = {
    "now": TUESDAY,
    "presets": ["Cozy", "Late night", "Movie night", "Focus", "Reading", "Red room"],
    "groups": [{"name": "Desk"}, {"name": "Evening"}],
    "lights": [{"id": "core", "name": "Commander Core", "group": "pc"}, {"id": "kb", "name": "Keyboard", "group": "pc"},
               {"id": "strip", "name": "Desk strip", "group": "room"}, {"id": "mon", "name": "Monitor", "group": "room"}],
    "effects": [], "showOn": False, "focus": {},
}


def run(inputs, now=TUESDAY):
    ctx = {**CTX, "now": now}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"ctx": ctx, "inputs": inputs}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return {text: found for text, found in json.loads(out)}


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class Parsing(unittest.TestCase):
    def check(self, table, now=TUESDAY):
        """table: text -> [(label, when, schedule, lights)] (a refusal: [(message,)])."""
        got = run(list(table), now)
        for text, expected in table.items():
            rows = []
            for r in got[text]:
                a = r["action"]
                rows.append((r["label"],) if "problem" in a else (r["label"], a["when"], a["schedule"], a["lights"]))
            self.assertEqual(rows, [tuple(e) for e in expected], f"for {text!r}")

    def test_at_a_time_of_day(self):
        self.check({
            "at 21:00 cozy": [("At 21:00 today: Cozy", "2026-12-01T21:00", "preset:Cozy", "all")],
            "at 9pm movie night": [("At 21:00 today: Movie night", "2026-12-01T21:00", "preset:Movie night", "all")],
            "at 9:30 pm cozy": [("At 21:30 today: Cozy", "2026-12-01T21:30", "preset:Cozy", "all")],
            "at 9:30PM cozy": [("At 21:30 today: Cozy", "2026-12-01T21:30", "preset:Cozy", "all")],
            "at 23:30 off": [("At 23:30 today: All lights off", "2026-12-01T23:30", "off", "all")],
            "at 7:00 on": [("At 07:00 tomorrow: All lights on", "2026-12-02T07:00", "on", "all")],
            "At 8 reading": [("At 08:00 tomorrow: Reading", "2026-12-02T08:00", "preset:Reading", "all")],
            "at 20.15 focus": [("At 20:15 today: Focus", "2026-12-01T20:15", "preset:Focus", "all")],
            "at noon cozy": [("At 12:00 tomorrow: Cozy", "2026-12-02T12:00", "preset:Cozy", "all")],
            "at midnight off": [("At 00:00 tomorrow: All lights off", "2026-12-02T00:00", "off", "all")],
            "at 22:00 show": [("At 22:00 today: Start the light show", "2026-12-01T22:00", "show", "all")],
        })

    def test_12_hour_times(self):
        self.check({
            "at 12am off": [("At 00:00 tomorrow: All lights off", "2026-12-02T00:00", "off", "all")],
            "at 12pm off": [("At 12:00 tomorrow: All lights off", "2026-12-02T12:00", "off", "all")],
            "at 12:30 pm off": [("At 12:30 tomorrow: All lights off", "2026-12-02T12:30", "off", "all")],
            "at 11pm off": [("At 23:00 today: All lights off", "2026-12-01T23:00", "off", "all")],
            "at 7 am on": [("At 07:00 tomorrow: All lights on", "2026-12-02T07:00", "on", "all")],
            "at 6:45am on": [("At 06:45 tomorrow: All lights on", "2026-12-02T06:45", "on", "all")],
        })

    def test_a_time_that_has_passed_today_is_tomorrow_and_the_row_says_so(self):
        self.check({
            "at 18:29 off": [("At 18:29 tomorrow: All lights off", "2026-12-02T18:29", "off", "all")],
            "at 18:30 off": [("At 18:30 tomorrow: All lights off", "2026-12-02T18:30", "off", "all")],     # (the minute we are in has begun)
            "at 18:31 off": [("At 18:31 today: All lights off", "2026-12-01T18:31", "off", "all")],
            "at 0:05 off": [("At 00:05 tomorrow: All lights off", "2026-12-02T00:05", "off", "all")],
        })

    def test_the_clock_is_the_fixed_one_also_over_a_month_and_year_end(self):
        self.check({"at 7:00 on": [("At 07:00 tomorrow: All lights on", "2027-01-01T07:00", "on", "all")],
                    "at 23:59 off": [("At 23:59 today: All lights off", "2026-12-31T23:59", "off", "all")],
                    "in 20 min off": [("At 00:10 tomorrow: All lights off", "2027-01-01T00:10", "off", "all")]}, "2026-12-31T23:50:10")
        self.check({"at 7:00 on": [("At 07:00 tomorrow: All lights on", "2026-03-01T07:00", "on", "all")]}, "2026-02-28T22:00:00")

    def test_fade_off_is_the_sleep_timer_starting_then(self):
        self.check({
            "at 22:00 fade off 30": [("At 22:00 today: Fade off over 30 minutes", "2026-12-01T22:00", "sleep:30", "all")],
            "at 22:00 fade off 60": [("At 22:00 today: Fade off over 60 minutes", "2026-12-01T22:00", "sleep:60", "all")],
            "at 10pm sleep 15": [("At 22:00 today: Fade off over 15 minutes", "2026-12-01T22:00", "sleep:15", "all")],
            "at 22:00 fade 45 min": [("At 22:00 today: Fade off over 45 minutes", "2026-12-01T22:00", "sleep:45", "all")],
            "at 22:00 fade off": [("At 22:00 today: Fade off over 30 minutes", "2026-12-01T22:00", "sleep:30", "all")],
            "at 22:00 fade off 20": [("A fade off takes 15, 30, 45 or 60 minutes",)],
        })

    def test_wake_is_ready_at_the_time_so_it_starts_earlier(self):
        self.check({
            "at 6:30 wake 30": [("At 06:30 tomorrow: Wake-up ready (starts at 06:00)", "2026-12-02T06:30", "wake:30", "all")],
            "at 19:30 wake 30": [("At 19:30 today: Wake-up ready (starts at 19:00)", "2026-12-01T19:30", "wake:30", "all")],
            "at 19:30 wake up 15": [("At 19:30 today: Wake-up ready (starts at 19:15)", "2026-12-01T19:30", "wake:15", "all")],
            "at 19:30 wake": [("At 19:30 today: Wake-up ready (starts at 19:00)", "2026-12-01T19:30", "wake:30", "all")],
            # (ready later today, but it would have had to start already: tomorrow)
            "at 18:45 wake 30": [("At 18:45 tomorrow: Wake-up ready (starts at 18:15)", "2026-12-02T18:45", "wake:30", "all")],
            "at 21:00 wake 20": [("A wake-up takes 15, 30 or 45 minutes",)],
            "tomorrow 0:10 wake 30": [("At 00:10 tomorrow: Wake-up ready (starts at 23:40)", "2026-12-02T00:10", "wake:30", "all")],
        })

    def test_in_a_while(self):
        self.check({
            "in 20 min off": [("At 18:50 today: All lights off", "2026-12-01T18:50", "off", "all")],
            "in 1h cozy": [("At 19:30 today: Cozy", "2026-12-01T19:30", "preset:Cozy", "all")],
            "in 90 minutes show": [("At 20:00 today: Start the light show", "2026-12-01T20:00", "show", "all")],
            "in 1.5 hours off": [("At 20:00 today: All lights off", "2026-12-01T20:00", "off", "all")],
            "in 1h30m off": [("At 20:00 today: All lights off", "2026-12-01T20:00", "off", "all")],
            "in 1 hour and 30 minutes off": [("At 20:00 today: All lights off", "2026-12-01T20:00", "off", "all")],
            "in half an hour off": [("At 19:00 today: All lights off", "2026-12-01T19:00", "off", "all")],
            "in an hour cozy": [("At 19:30 today: Cozy", "2026-12-01T19:30", "preset:Cozy", "all")],
            "in a minute off": [("At 18:31 today: All lights off", "2026-12-01T18:31", "off", "all")],
            "in 3000 min off": [("At 20:30 on Thursday: All lights off", "2026-12-03T20:30", "off", "all")],
        })

    def test_in_rounds_to_the_minute_and_is_at_least_the_next_minute(self):
        self.check({"in 1 min off": [("At 18:31 today: All lights off", "2026-12-01T18:31", "off", "all")]}, "2026-12-01T18:30:05")
        self.check({"in 1 min off": [("At 18:32 today: All lights off", "2026-12-01T18:32", "off", "all")]}, "2026-12-01T18:30:50")
        self.check({"in 1 min off": [("At 18:31 today: All lights off", "2026-12-01T18:31", "off", "all")]}, "2026-12-01T18:30:00")
        self.check({"in 20 min off": [("At 18:50 today: All lights off", "2026-12-01T18:50", "off", "all")]}, "2026-12-01T18:30:29")
        self.check({"in 20 min off": [("At 18:51 today: All lights off", "2026-12-01T18:51", "off", "all")]}, "2026-12-01T18:30:30")

    def test_tomorrow(self):
        self.check({
            "tomorrow 7:00 wake 30": [("At 07:00 tomorrow: Wake-up ready (starts at 06:30)", "2026-12-02T07:00", "wake:30", "all")],
            "tomorrow at 8 focus": [("At 08:00 tomorrow: Focus", "2026-12-02T08:00", "preset:Focus", "all")],
            "Tomorrow at 9pm cozy": [("At 21:00 tomorrow: Cozy", "2026-12-02T21:00", "preset:Cozy", "all")],
            "tomorrow 18:00 off": [("At 18:00 tomorrow: All lights off", "2026-12-02T18:00", "off", "all")],
        })

    def test_all_lights_the_pcs_the_rooms_or_a_group(self):
        self.check({
            "at 23:00 desk off": [("At 23:00 today: Desk off", "2026-12-01T23:00", "off", "group:Desk")],
            "at 23:00 turn off the evening lights": [("At 23:00 today: Evening off", "2026-12-01T23:00", "off", "group:Evening")],
            "at 7:00 pc on": [("At 07:00 tomorrow: PC lights on", "2026-12-02T07:00", "on", "pc")],
            "at 23:00 room lights off": [("At 23:00 today: Room lights off", "2026-12-01T23:00", "off", "room")],
            "at 23:00 turn everything off": [("At 23:00 today: All lights off", "2026-12-01T23:00", "off", "all")],
            "at 23:00 off keyboard": [("A schedule switches all lights, the PC's, the room's or one of your groups, not Keyboard alone",)],
        })

    def test_a_preset_by_a_part_of_its_name(self):
        self.check({
            "at 21:00 movie": [("At 21:00 today: Movie night", "2026-12-01T21:00", "preset:Movie night", "all")],
            "at 21:00 late": [("At 21:00 today: Late night", "2026-12-01T21:00", "preset:Late night", "all")],
            "at 21:00 the cozy preset": [("At 21:00 today: Cozy", "2026-12-01T21:00", "preset:Cozy", "all")],
            "at 21:00 NIGHT": [("At 21:00 today: Late night", "2026-12-01T21:00", "preset:Late night", "all"),
                               ("At 21:00 today: Movie night", "2026-12-01T21:00", "preset:Movie night", "all")],
        })

    def test_it_says_no_with_a_plain_message(self):
        self.check({
            "at 25:00 off": [("25:00 isn't a time of day",)],
            "at 9:75 off": [("9:75 isn't a time of day",)],
            "at 13pm off": [("13pm isn't a time of day",)],
            "at 0am off": [("0am isn't a time of day",)],
            "at 2026 off": [("Say a time like 21:00, 9:30pm or 7:00",)],
            "at 21:00": [("Say what should happen, like: at 21:00 cozy, or at 23:30 off",)],
            "at 21:00 xyz": [("There's no preset called “xyz”",)],
            "at 21:00 blue": [("There's no preset called “blue”",)],
            "in 5 days off": [("Say how long in minutes or hours, like in 20 min or in 1h",)],
            "in 20 off": [("Say how long in minutes or hours, like in 20 min or in 1h",)],
            "in 20000 min off": [("That's more than a week away. Use Setup → Schedule for a date further ahead",)],
            "in 20 min wake 30": [("That wake-up would have to start before now: choose a later time",)],
            "in 5 min cozy xyz": [("There's no preset called “cozy xyz”",)],
        })

    def test_exactly_a_week_ahead_is_fine_and_a_minute_more_is_not(self):
        self.check({"in 10080 min off": [("At 18:30 on Tuesday: All lights off", "2026-12-08T18:30", "off", "all")]}, "2026-12-01T18:30:10")
        self.check({"in 10081 min off": [("That's more than a week away. Use Setup → Schedule for a date further ahead",)]}, "2026-12-01T18:30:10")

    def test_other_text_is_not_taken_for_a_later_command(self):
        got = run(["at night", "in the dark", "at", "in", "in a bit", "pause tomorrow", "sleep 45", "red", "desk off",
                   "at home red", "in my room blue", "tomorrow cozy", "tomorrow morning"])
        for text in ("at night", "in the dark", "at", "in", "in a bit", "at home red", "tomorrow cozy", "tomorrow morning"):   # ("tomorrow" needs a time to be later: a preset may start with it)
            self.assertFalse(any(r["action"]["type"] == "later" for r in got[text]), text)
        self.assertEqual([r["label"] for r in got["pause tomorrow"]], ["Pause automatic looks until tomorrow"])
        self.assertEqual([r["label"] for r in got["sleep 45"]], ["Sleep timer: 45 minutes"])
        self.assertEqual([r["label"] for r in got["desk off"]], ["Desk off"])

    def test_the_action_carries_the_message_for_the_toast(self):
        got = run(["at 21:00 cozy", "at 6:30 wake 30", "at 22:00 fade off 30", "at 9pm desk off", "at 21:00 xyz"])
        done = {t: rows[0]["action"].get("done") for t, rows in got.items()}
        self.assertEqual(done["at 21:00 cozy"], "Cozy at 21:00 today")
        self.assertEqual(done["at 6:30 wake 30"], "Wake-up ready at 06:30 tomorrow")
        self.assertEqual(done["at 22:00 fade off 30"], "Your lights start fading at 22:00 today")
        self.assertEqual(done["at 9pm desk off"], "Desk off at 21:00 today")
        self.assertIsNone(done["at 21:00 xyz"])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.now = datetime.datetime(2026, 12, 1, 18, 30, 20)
        self.fired = {}

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def add(self, when, action, lights="all", now=None):
        return self.m.add_once_schedule(when, action, lights, now=now or self.now)

    def refused(self, when, action, lights="all", now=None):
        with self.assertRaises(ValueError) as caught:
            self.add(when, action, lights, now)
        return str(caught.exception)

    def schedules(self):
        return self.m.config.data["schedules"]

    def due(self, now):
        return [s["action"] for s in self.m.due_schedules(now, self.fired)]


class MakingTheEntry(Base):
    def test_a_preset_for_tonight(self):
        entry = self.add("2026-12-01T21:00", "preset:Cozy")
        self.assertEqual(entry, {"time": "21:00", "days": list(range(7)), "action": "preset:Cozy", "enabled": True, "date": "2026-12-01"})
        self.assertEqual(self.schedules(), [entry])

    def test_each_kind_of_action(self):
        self.assertEqual(self.add("2026-12-01T22:00", "sleep:30")["action"], "sleep:30")
        self.assertEqual(self.add("2026-12-02T07:00", "wake:30")["action"], "wake:30")
        self.assertEqual(self.add("2026-12-01T22:30", "show")["action"], "show")
        self.assertEqual(self.add("2026-12-01T23:00", "off")["action"], "off")
        self.assertEqual(self.add("2026-12-02T07:30", "on")["action"], "on")
        self.assertEqual(len(self.schedules()), 5)
        self.assertNotIn("lights", self.schedules()[0])          # (all lights is the default: the entry keeps the plain shape)
        self.assertTrue(all(s.get("date") for s in self.schedules()))

    def test_lights_for_on_and_off(self):
        self.m.config.data["groups"] = [{"name": "Desk", "ids": []}]
        self.assertEqual(self.add("2026-12-01T23:00", "off", "pc")["lights"], "pc")
        self.assertEqual(self.add("2026-12-01T23:05", "off", "room")["lights"], "room")
        self.assertEqual(self.add("2026-12-01T23:10", "on", "group:desk")["lights"], "group:Desk")      # (the group's own spelling)
        self.assertIn("no group called Hallway", self.refused("2026-12-01T23:15", "off", "group:Hallway"))
        self.assertIn("Choose which lights", self.refused("2026-12-01T23:15", "off", "kitchen"))
        self.assertIn("Choose which lights", self.refused("2026-12-01T23:15", "off", 5))
        self.assertIn("Only switching lights", self.refused("2026-12-01T23:15", "preset:Cozy", "pc"))
        self.assertIn("Only switching lights", self.refused("2026-12-01T23:15", "show", "room"))

    def test_the_other_entries_are_kept_as_they_were(self):
        mine = {"time": "23:00", "days": [0, 1, 2], "action": "off", "enabled": True, "leeway": 15, "skip": "2026-12-07"}
        ran = {"time": "08:00", "days": list(range(7)), "action": "on", "enabled": True, "date": "2026-11-30", "ran": "2026-11-30"}
        sun = {"time": "sunset", "offset": -30, "days": [4], "action": "preset:Focus", "enabled": False}
        self.m.config.data["schedules"] = [dict(mine), dict(ran), dict(sun)]
        self.add("2026-12-01T21:00", "preset:Cozy")
        by_time = {s["time"]: s for s in self.schedules()}
        self.assertEqual(sorted(by_time), ["08:00", "21:00", "23:00", "sunset"])
        self.assertEqual(by_time["23:00"], mine)
        self.assertEqual(by_time["08:00"], ran)         # (a once entry that ran stays marked)
        self.assertEqual(by_time["sunset"], sun)

    def test_it_is_a_once_entry_like_any_other(self):
        """The same checks as the Setup list: it is in the order of the day, and Setup's own save keeps it."""
        self.add("2026-12-01T23:00", "off")
        self.add("2026-12-01T21:00", "preset:Cozy")
        self.assertEqual([s["time"] for s in self.schedules()], ["21:00", "23:00"])
        self.m.set_schedules([dict(s) for s in self.schedules()], now=self.now)       # (what the window sends back when anything is changed there)
        self.assertEqual([s["date"] for s in self.schedules()], ["2026-12-01", "2026-12-01"])

    def test_the_same_one_twice_is_refused(self):
        self.add("2026-12-01T21:00", "preset:Cozy")
        self.assertEqual(self.refused("2026-12-01T21:00", "preset:Cozy"), "You already have that scheduled")
        self.add("2026-12-01T21:00", "preset:Focus")        # (another action at the same time is fine)
        self.add("2026-12-01T21:01", "preset:Cozy")
        self.assertEqual(len(self.schedules()), 3)

    def test_an_unknown_preset_is_refused_before_anything_is_saved(self):
        self.assertIn("no preset called Nope", self.refused("2026-12-01T21:00", "preset:Nope"))
        self.assertEqual(self.schedules(), [])

    def test_an_action_that_is_not_one_is_refused(self):
        for action in ("", "wake:20", "sleep:5", "brightness", None, 5, ["off"], "preset:"):
            with self.subTest(action=action):
                self.refused("2026-12-01T21:00", action)
        self.assertEqual(self.schedules(), [])

    def test_when_is_a_date_and_a_minute_and_nothing_else(self):
        for when in ("2026-12-01 21:00", "2026-12-01T21:00:30", "21:00", "2026-12-01", "", None, 5, ["2026-12-01T21:00"],
                     "2026-02-30T10:00", "2026-12-01T25:00", "2026-13-01T10:00", "2026-12-1T21:00", "x" * 5000):
            with self.subTest(when=when):
                self.refused(when, "off")
        self.assertEqual(self.schedules(), [])

    def test_a_time_that_has_passed_is_refused(self):
        self.assertEqual(self.refused("2026-12-01T18:29", "off"), "That time has already passed")
        self.assertEqual(self.refused("2026-12-01T18:30", "off"), "That time has already passed")      # (the minute it is now)
        self.assertEqual(self.refused("2026-11-30T21:00", "off"), "That time has already passed")
        self.add("2026-12-01T18:31", "off")

    def test_up_to_a_week_ahead(self):
        self.add("2026-12-08T18:30", "off")        # (exactly 7 days from this minute)
        self.assertIn("more than 7 days", self.refused("2026-12-08T18:31", "off"))
        self.assertIn("more than 7 days", self.refused("2027-12-01T18:31", "off"))
        self.assertEqual(len(self.schedules()), 1)

    def test_a_wake_up_has_to_start_in_the_future(self):
        self.assertIn("would have to start before now", self.refused("2026-12-01T18:45", "wake:30"))
        self.assertIn("would have to start before now", self.refused("2026-12-01T18:50", "wake:45"))
        self.add("2026-12-01T19:01", "wake:30")        # (starts 18:31)
        self.add("2026-12-02T00:10", "wake:30")        # (starts the evening before, 23:40)
        self.assertEqual(len(self.schedules()), 2)

    def test_the_clock_of_the_window_decides_not_a_date_in_the_year_2000_or_2100(self):
        self.assertIn("already passed", self.refused("2000-01-01T10:00", "off"))
        self.assertIn("more than 7 days", self.refused("2100-01-01T10:00", "off"))
        self.assertIn("more than 7 days", self.refused("9999-12-31T23:59", "off"))


class TakingItBack(Base):
    def test_undo_removes_just_that_entry(self):
        keep = self.add("2026-12-01T23:00", "off")
        entry = self.add("2026-12-01T21:00", "preset:Cozy")
        self.m.remove_once_schedule(entry)
        self.assertEqual(self.schedules(), [keep])

    def test_undo_twice_says_it_is_gone(self):
        entry = self.add("2026-12-01T21:00", "preset:Cozy")
        self.m.remove_once_schedule(entry)
        with self.assertRaisesRegex(ValueError, "already gone"):
            self.m.remove_once_schedule(entry)

    def test_undo_after_it_ran_leaves_the_entry_and_says_so(self):
        entry = self.add("2026-12-01T21:00", "preset:Cozy")
        self.m.due_schedules(datetime.datetime(2026, 12, 1, 21, 0, 10), self.fired)
        with self.assertRaisesRegex(ValueError, "already run"):
            self.m.remove_once_schedule(entry)
        self.assertEqual(self.schedules()[0]["ran"], "2026-12-01")

    def test_undo_never_removes_a_weekday_entry_that_looks_like_it(self):
        weekday = {"time": "21:00", "days": list(range(7)), "action": "preset:Cozy", "enabled": True}
        self.m.config.data["schedules"] = [dict(weekday)]
        with self.assertRaises(ValueError):
            self.m.remove_once_schedule(dict(weekday))
        self.assertEqual(self.schedules(), [weekday])

    def test_undo_with_something_odd_changes_nothing(self):
        self.add("2026-12-01T21:00", "preset:Cozy")
        before = json.dumps(self.schedules())
        for odd in (None, "", 5, [], {}, {"time": 5}, {"date": "x" * 300, "time": "21:00", "action": "off"},
                    {"time": "21:00", "days": 5, "action": "off", "date": "2026-12-01"}, {"time": "21:00", "days": "ab", "date": "2026-12-01", "action": []}):
            with self.subTest(odd=odd):
                with self.assertRaises(ValueError):
                    self.m.remove_once_schedule(odd)
        self.assertEqual(json.dumps(self.schedules()), before)


class RunningOnce(Base):
    def test_it_runs_at_its_time_once_and_then_says_ran(self):
        self.add("2026-12-01T21:00", "preset:Cozy")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 20, 59, 50)), [])
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 0, 10)), ["preset:Cozy"])
        self.assertEqual(self.schedules()[0]["ran"], "2026-12-01")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 0, 40)), [])
        self.assertEqual(self.due(datetime.datetime(2026, 12, 2, 21, 0, 10)), [])        # (not the next day, nor the next week)
        self.assertEqual(self.due(datetime.datetime(2026, 12, 8, 21, 0, 10)), [])

    def test_a_restart_does_not_run_it_again(self):
        self.add("2026-12-01T21:00", "off")
        self.due(datetime.datetime(2026, 12, 1, 21, 0, 10))
        self.m.config.save_now()
        self.m._stop.set()
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 0, 30)), [])
        self.assertEqual(self.schedules()[0]["ran"], "2026-12-01")

    def test_a_pc_that_slept_through_it_keeps_it_unran_and_runs_nothing_late(self):
        self.add("2026-12-01T21:00", "off")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 5)), [])
        self.assertNotIn("ran", self.schedules()[0])

    def test_tomorrow_morning_wake_up_starts_early_and_runs_once(self):
        self.add("2026-12-02T07:00", "wake:30")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 2, 6, 29, 50)), [])
        self.assertEqual(self.due(datetime.datetime(2026, 12, 2, 6, 30, 5)), ["wake:30"])
        self.assertEqual(self.schedules()[0]["ran"], "2026-12-02")

    def test_a_wake_up_that_starts_the_evening_before(self):
        self.add("2026-12-02T00:10", "wake:30")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 23, 40, 5)), ["wake:30"])

    def test_fade_off_and_the_light_show_run_then(self):
        self.add("2026-12-01T22:00", "sleep:30")
        self.add("2026-12-01T22:30", "show")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 22, 0, 5)), ["sleep:30"])
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 22, 30, 5)), ["show"])

    def test_off_for_a_group_carries_its_lights(self):
        self.m.config.data["groups"] = [{"name": "Desk", "ids": []}]
        self.add("2026-12-01T23:00", "off", "group:Desk")
        due = self.m.due_schedules(datetime.datetime(2026, 12, 1, 23, 0, 5), self.fired)
        self.assertEqual([(s["action"], s["lights"]) for s in due], [("off", "group:Desk")])

    def test_it_goes_after_a_weekday_entry_due_in_the_same_round(self):
        self.m.config.data["schedules"] = [{"time": "21:00", "days": list(range(7)), "action": "off", "enabled": True}]
        self.add("2026-12-01T21:00", "preset:Cozy")
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 0, 5)), ["off", "preset:Cozy"])

    def test_skipping_it_pauses_it_like_any_entry_for_one_date(self):
        entry = self.add("2026-12-01T21:00", "off")
        self.assertEqual(self.m.skip_next_schedule(0, entry, now=self.now), {"paused": True})
        self.assertEqual(self.due(datetime.datetime(2026, 12, 1, 21, 0, 5)), [])

    def test_the_overview_lists_it_as_a_schedule_with_its_time(self):
        self.add("2026-12-01T21:00", "preset:Cozy")
        got = [i for i in automatic_overview(self.m, self.now) if i["id"] == "schedules"]
        self.assertEqual(len(got), 1)
        self.assertIn("1 schedule.", got[0]["detail"])
        self.assertIn("Next: Cozy at 21:00.", got[0]["detail"])
        # (after it ran, it is no longer something that will happen)
        self.due(datetime.datetime(2026, 12, 1, 21, 0, 10))
        later = [i for i in automatic_overview(self.m, datetime.datetime(2026, 12, 1, 21, 5)) if i["id"] == "schedules"]
        self.assertNotIn("Next:", later[0]["detail"] if later else "")


class TheApiCalls(Base):
    """The window's calls. They use the computer's clock, so the times here are far from now in either direction."""

    def api(self):
        return Api(SimpleNamespace(manager=self.m))

    def soon(self, days=2):
        return (datetime.datetime.now() + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")

    def test_schedule_once_answers_the_entry_and_unschedule_once_removes_it(self):
        got = self.api().schedule_once(self.soon(), "preset:Cozy", "all")
        self.assertTrue(got["ok"], got)
        entry = got["result"]["entry"]
        self.assertEqual((entry["action"], entry["enabled"], entry["days"]), ("preset:Cozy", True, list(range(7))))
        self.assertEqual(entry["date"], self.soon()[:10])
        self.assertEqual(self.schedules(), [entry])
        self.assertEqual(self.api().unschedule_once(entry), {"ok": True, "result": None})
        self.assertEqual(self.schedules(), [])
        again = self.api().unschedule_once(entry)
        self.assertFalse(again["ok"])
        self.assertIn("already gone", again["error"])

    def test_lights_are_optional(self):
        got = self.api().schedule_once(self.soon(), "off")
        self.assertTrue(got["ok"], got)
        self.assertNotIn("lights", got["result"]["entry"])

    def test_it_says_no_in_plain_words(self):
        for args, words in (((self.soon(-1), "off", "all"), "already passed"), ((self.soon(30), "off", "all"), "more than 7 days"),
                            (("2026-12-01", "off", "all"), "date and a time"), ((self.soon(), "preset:Nope", "all"), "no preset"),
                            ((self.soon(), "fly", "all"), "what should happen"), ((self.soon(), "off", "mars"), "Choose which lights"),
                            ((None, None, None), "")):
            with self.subTest(args=args):
                got = self.api().schedule_once(*args)
                self.assertFalse(got["ok"])
                self.assertIn(words, got["error"])
        self.assertEqual(self.schedules(), [])

    def test_a_window_a_version_behind_gets_a_plain_message(self):
        self.assertFalse(self.api().schedule_once()["ok"])
        self.assertFalse(self.api().unschedule_once()["ok"])


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class TheWindow(unittest.TestCase):
    """The wiring, read from the source: what the result row does on Enter and how Undo works."""
    APP = (UI / "app.js").read_text(encoding="utf-8")
    COMMANDS = (UI / "commands.js").read_text(encoding="utf-8")
    MOCK = (UI / "mock.js").read_text(encoding="utf-8")
    SETUP = (UI / "setup.js").read_text(encoding="utf-8")

    def case(self):
        start = self.APP.index('    case "later": {')
        return self.APP[start:self.APP.index('    case "busy":', start)]

    def test_the_command_is_read_first_and_comes_from_the_search_box(self):
        self.assertRegex(self.COMMANDS, r"for \(const f of \[laterCommand, ")
        self.assertIn("Commands.parse(query, commandContext())", self.APP)
        self.assertIn("runCommand(c.action, c.label)", self.APP)

    def test_enter_makes_the_entry_with_the_api_and_a_toast_says_it_with_undo(self):
        body = self.case()
        self.assertIn('callRaw("schedule_once", a.when, a.schedule, a.lights || "all")', body)
        self.assertIn("toast(a.done, false, { label: \"Undo\"", body)
        self.assertIn('callRaw("unschedule_once", entry)', body)
        self.assertIn("entry = r.result.entry", body)

    def test_a_refusal_row_shows_its_message_as_an_error_and_makes_nothing(self):
        body = self.case()
        self.assertRegex(body, r"if \(a\.problem\) return toast\(a\.problem, true\);")
        self.assertLess(body.index("a.problem"), body.index("schedule_once"))

    def test_an_error_from_the_app_is_shown(self):
        body = self.case()
        self.assertIn("(r && r.error) || \"Couldn't schedule that\"", body)

    def test_setup_schedule_reloads_after_making_or_undoing_it(self):
        self.assertEqual(self.case().count('S.settingsSig = "";'), 2)
        self.assertEqual(self.case().count("refresh(true);"), 2)

    def test_setup_shows_a_once_entry_as_ran_afterwards(self):
        self.assertIn("`Ran on ${niceDate(p)}`", self.SETUP)

    def test_the_browser_preview_has_both_calls(self):
        self.assertRegex(self.MOCK, r"\n\s+schedule_once: \(when, action, lights\) =>")
        self.assertRegex(self.MOCK, r"\n\s+unschedule_once: entry =>")

    def test_the_api_has_both_calls_and_the_window_sends_what_they_take(self):
        text = (ROOT / "glowstage" / "api.py").read_text(encoding="utf-8")
        self.assertIn("def schedule_once(self, when, action, lights=\"all\")", text)
        self.assertIn("def unschedule_once(self, entry)", text)
        self.assertIn("ONCE_AHEAD_DAYS = 7", (ROOT / "glowstage" / "manager.py").read_text(encoding="utf-8"))
        self.assertIn("const LATER_DAYS = 7;", self.COMMANDS)

    def test_the_search_finds_schedules_by_later(self):
        self.assertRegex(self.COMMANDS, r'Schedules: a look.*\n\s+words: "[^"]*\blater\b')


if __name__ == "__main__":
    unittest.main()
