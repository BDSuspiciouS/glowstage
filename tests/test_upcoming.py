"""Coming up (upcoming.py): what the lights will still do in the next 24 hours, for Home's card.

Every part is covered on its own and the list as a whole: schedules (a skipped one, a switched-off one,
one for a date, a leeway's minute for the day, sun times, a wake-up), the night limit and quiet hours,
OK to wake, the three timers, Someone's home and the new year countdown; the order, the window across
midnight, and the empty case. No real devices and no real clock: every time here is a fixed date and
time (Monday 30 November 2026 is the first day), and the timers get their moments handed in. Nothing is
started that talks to anything."""
import datetime
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import upcoming as up
from glowstage.api import Api
from glowstage.config import Config
from glowstage.countdown import Countdown
from glowstage.manager import DeviceManager

EVERY = list(range(7))
MON_NOON = datetime.datetime(2026, 11, 30, 12, 0)       # (a Monday)


def at(day, hh, mm, ss=0):
    """Day `day` of 2026-11 (30 = Monday), or of 2026-12 beyond that: 31 is 1 December."""
    return datetime.datetime(2026, 11, 30, hh, mm, ss) + datetime.timedelta(days=day - 30)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.settings = self.m.config.data.setdefault("settings", {})

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def entry(self, time="23:00", action="off", **more):
        return {"time": time, "days": list(EVERY), "action": action, "enabled": True, **more}

    def put(self, *items):
        self.m.config.data["schedules"] = list(items)

    def get(self, now=MON_NOON):
        return up.upcoming(self.m, now)

    def kinds(self, now=MON_NOON):
        return [i["kind"] for i in self.get(now)]


class Schedules(Base):
    def test_nothing_planned_is_an_empty_list(self):
        self.assertEqual(self.get(), [])

    def test_a_schedule_is_listed_with_what_the_window_needs(self):
        self.put(self.entry("22:30"))
        (got,) = self.get()
        self.assertEqual((got["at"], got["when"], got["what"], got["source"], got["kind"], got["ref"], got["canSkip"]),
                         ("2026-11-30T22:30:00", "Today 22:30", "Lights off", "Schedule: 22:30", "schedule", "schedules", True))
        self.assertEqual((got["index"], got["entry"]["time"]), (0, "22:30"))
        self.assertNotIn("skipped", got)

    def test_tomorrow_says_tomorrow(self):
        self.put(self.entry("07:00", "on"))
        (got,) = self.get()
        self.assertEqual((got["when"], got["what"]), ("Tomorrow 07:00", "Lights on"))

    def test_what_each_action_says(self):
        self.m.config.data["groups"] = [{"name": "Desk", "ids": []}]     # (a time for a group that is gone isn't listed)
        self.put(self.entry("13:00", "preset:Cozy"), self.entry("13:10", "preset:Cozy", over=30), self.entry("13:20", "show"),
                 self.entry("13:30", "sleep:30"), self.entry("13:40", "off", lights="pc"), self.entry("13:50", "on", lights="group:Desk"),
                 self.entry("14:00", "off", lights="room"))
        self.assertEqual([i["what"] for i in self.get()],
                         ["Cozy preset", "Cozy preset, over 30 min", "Light show starts", "Fade off over 30 min",
                          "PC lights off", "Desk lights on", "Room lights off"])

    def test_a_single_light_is_named(self):
        self.m.devices["a"] = mock.Mock(name="a")
        self.m.devices["a"].name = "Desk strip"
        self.put(self.entry("13:00", "off", lights="light:a"), self.entry("13:10", "off", lights="light:gone"))
        self.assertEqual([i["what"] for i in self.get()], ["Desk strip off", "A light off"])

    def test_the_window_is_24_hours_across_midnight(self):
        now = at(30, 23, 0)
        self.put(self.entry("23:30"), self.entry("00:30", "on"), self.entry("22:59", "show"), self.entry("23:00", "preset:Cozy"))
        got = self.get(now)
        self.assertEqual([(i["when"], i["what"]) for i in got],
                         [("Today 23:30", "Lights off"), ("Tomorrow 00:30", "Lights on"), ("Tomorrow 22:59", "Light show starts"),
                          ("Tomorrow 23:00", "Cozy preset")])      # (23:00 now is not "coming": it is this very minute; the next one is in exactly 24 hours)
        self.assertEqual(self.get(at(30, 23, 0, 1))[-1]["when"], "Tomorrow 23:00")
        self.assertEqual(len(self.get(at(30, 22, 0))), 4)          # (an hour earlier the 23:00 one is today's)

    def test_after_midnight_it_is_today_again(self):
        self.put(self.entry("06:00", "on"))
        self.assertEqual(self.get(at(31, 0, 10))[0]["when"], "Today 06:00")

    def test_a_daily_entry_is_always_within_the_day(self):
        self.put(self.entry("12:00"))
        self.assertEqual([i["when"] for i in self.get()], ["Tomorrow 12:00"])      # (exactly in 24 hours is still in)

    def test_a_moment_past_24_hours_is_left_out(self):
        self.put(self.entry("12:30", days=[1]))         # (Tuesday: 24.5 hours from Monday noon)
        self.assertEqual(self.get(), [])
        self.put(self.entry("11:59", days=[1]))
        self.assertEqual([i["when"] for i in self.get()], ["Tomorrow 11:59"])

    def test_only_the_days_the_entry_has(self):
        self.put(self.entry("22:00", days=[2]))     # (Wednesday)
        self.assertEqual(self.get(), [])
        self.assertEqual(self.get(at(31, 12, 0)), [])                               # (Tuesday noon: Wednesday 22:00 is 34 hours away)
        self.assertEqual(self.get(at(32, 12, 0))[0]["when"], "Today 22:00")

    def test_a_switched_off_entry_is_left_out(self):
        self.put(self.entry("22:00", enabled=False), self.entry("23:00"))
        self.assertEqual([i["when"] for i in self.get()], ["Today 23:00"])

    def test_a_skipped_entry_is_listed_once_as_skipped(self):
        self.put(self.entry("23:00", skip="2026-11-30"))
        (got,) = self.get()
        self.assertEqual((got["skipped"], got["canSkip"], got["when"]), (True, False, "Today 23:00"))

    def test_a_skip_for_tomorrow_marks_tomorrows_moment(self):
        self.put(self.entry("07:00", skip="2026-12-01"))
        (got,) = self.get()
        self.assertEqual((got["when"], got.get("skipped")), ("Tomorrow 07:00", True))

    def test_a_skip_for_another_day_does_not_mark_this_one(self):
        self.put(self.entry("23:00", skip="2026-12-02"))
        (got,) = self.get()
        self.assertNotIn("skipped", got)

    def test_a_skip_made_by_the_real_action_shows_up(self):
        self.put(self.entry("23:00"))
        self.m.skip_next_schedule(0, dict(self.m.config.data["schedules"][0]), MON_NOON)
        self.assertTrue(self.get()[0]["skipped"])
        self.m.unskip_schedule(0, dict(self.m.config.data["schedules"][0]))
        self.assertNotIn("skipped", self.get()[0])

    def test_an_entry_for_one_date_is_listed_but_cannot_be_skipped_here(self):
        self.put(self.entry("21:00", "preset:Cozy", date="2026-11-30"), self.entry("22:00", "off", date="2026-11-29", ran="2026-11-29"))
        (got,) = self.get()
        self.assertEqual((got["when"], got["canSkip"]), ("Today 21:00", False))

    def test_an_entry_for_a_date_that_has_run_is_left_out(self):
        self.put(self.entry("21:00", "off", date="2026-11-30", ran="2026-11-30"))
        self.assertEqual(self.get(), [])

    def test_an_entry_for_a_date_tomorrow(self):
        self.put(self.entry("07:00", "on", date="12-01"))
        self.assertEqual(self.get()[0]["when"], "Tomorrow 07:00")

    def test_a_leeway_uses_the_minute_picked_for_that_day(self):
        s = self.entry("22:00", leeway=30)
        self.put(s)
        shift = self.m.schedule_shift(s, MON_NOON)
        (got,) = self.get()
        self.assertEqual(got["at"], (at(30, 22, 0) + datetime.timedelta(minutes=shift)).isoformat(timespec="seconds"))

    def test_a_leeway_minute_is_the_one_the_scheduler_uses(self):
        s = self.entry("22:00", leeway=60)
        self.put(s)
        minute = self.m.schedule_minute(s, MON_NOON)
        got = datetime.datetime.fromisoformat(self.get()[0]["at"])
        self.assertEqual(got.hour * 60 + got.minute, minute)

    def test_a_leeway_picks_another_minute_tomorrow(self):
        s = self.entry("22:00", leeway=60)
        shifts = {self.m.schedule_shift(s, MON_NOON + datetime.timedelta(days=k)) for k in range(12)}
        self.assertGreater(len(shifts), 1)

    def test_sun_times_follow_the_sun_and_the_offset(self):
        self.put(self.entry("sunset", "on", offset=-30), self.entry("sunrise", "off", offset=15), self.entry("sunset", "show"))
        got = self.get()
        self.assertEqual([(i["when"], i["source"]) for i in got],
                         [("Today 17:00", "Schedule: sunset-30"), ("Today 17:30", "Schedule: sunset"),
                          ("Tomorrow 07:15", "Schedule: sunrise+15")])

    def test_a_sun_time_that_does_not_happen_is_left_out(self):
        self.m.sun_times = lambda day: ("", "")
        self.put(self.entry("sunset", "on"), self.entry("23:00"))
        self.assertEqual([i["when"] for i in self.get()], ["Today 23:00"])

    def test_a_wake_up_is_listed_at_its_start_and_says_when_it_is_ready(self):
        self.put(self.entry("07:00", "wake:30", then="Focus"))
        (got,) = self.get()
        self.assertEqual((got["when"], got["what"]), ("Tomorrow 06:30", "Wake-up light, ready at 07:00, then Focus"))

    def test_a_wake_up_that_has_begun_is_not_coming_up(self):
        self.put(self.entry("07:00", "wake:30"))
        self.assertEqual([i["when"] for i in self.get(at(31, 6, 40))], ["Tomorrow 06:30"])      # (the next one: tomorrow's)

    def test_a_wake_up_just_after_midnight_starts_the_evening_before(self):
        self.put(self.entry("00:10", "wake:30"))
        (got,) = self.get(at(30, 23, 0))
        self.assertEqual(got["at"], "2026-11-30T23:40:00")

    def test_a_wake_up_with_a_leeway_starts_by_the_picked_minute(self):
        s = self.entry("07:00", "wake:15", leeway=30)
        self.put(s)
        ready = self.m.schedule_minute(s, at(31, 0, 0))
        got = datetime.datetime.fromisoformat(self.get()[0]["at"])
        self.assertEqual(got.hour * 60 + got.minute, ready - 15)

    def test_a_damaged_entry_does_not_hide_the_rest(self):
        self.put({"time": "garbage", "days": EVERY, "action": "off"}, "not an entry", self.entry("23:00"))
        with self.assertLogs("glowstage.upcoming", "WARNING"):
            self.assertEqual([i["when"] for i in self.get()], ["Today 23:00"])

    def test_the_index_and_entry_let_the_window_skip_it(self):
        self.put(self.entry("20:00", "on"), self.entry("23:00"))
        got = self.get()[1]
        self.assertEqual(got["index"], 1)
        self.m.skip_next_schedule(got["index"], got["entry"], MON_NOON)         # (the real action takes them as they are)
        self.assertEqual(self.m.config.data["schedules"][1]["skip"], "2026-11-30")

    def test_schedules_wait_while_someones_home_is_on(self):
        self.put(self.entry("23:00"))
        self.settings["presence"] = {"on": True}
        with mock.patch.object(self.m.presence, "lights", return_value=[]):
            self.assertEqual(self.get(), [])


class NightAndQuiet(Base):
    def test_the_night_limit_starts_and_ends(self):
        self.settings["night_limit"] = {"on": True, "from": "23:00", "to": "07:00", "max": 20}
        got = self.get()
        self.assertEqual([(i["when"], i["what"], i["kind"], i["ref"]) for i in got],
                         [("Today 23:00", "Night limit starts: lights stay under 20%", "night_limit", "night-limit"),
                          ("Tomorrow 07:00", "Night limit ends", "night_limit", "night-limit")])
        self.assertFalse(got[0]["canSkip"])

    def test_the_night_limit_off_is_not_listed(self):
        self.settings["night_limit"] = {"on": False, "from": "23:00", "to": "07:00", "max": 20}
        self.assertEqual(self.get(), [])

    def test_inside_the_night_only_the_end_and_the_next_start_are_ahead(self):
        self.settings["night_limit"] = {"on": True, "from": "23:00", "to": "07:00", "max": 20}
        self.assertEqual([i["when"] for i in self.get(at(31, 1, 0))], ["Today 07:00", "Today 23:00"])

    def test_not_tonight_takes_the_limit_out_of_the_list(self):
        self.settings["night_limit"] = {"on": True, "from": "23:00", "to": "07:00", "max": 20}
        self.settings["night_skip_until"] = at(31, 7, 0).timestamp()
        self.assertEqual(self.get(), [])
        self.assertEqual([i["when"] for i in self.get(at(31, 8, 0))], ["Today 23:00", "Tomorrow 07:00"])      # (the night after it is back)

    def test_quiet_hours_start_and_end(self):
        self.settings["quiet_hours"] = {"on": True, "from": "22:00", "to": "08:00"}
        self.assertEqual([(i["when"], i["kind"], i["ref"]) for i in self.get()],
                         [("Today 22:00", "quiet_hours", "quiet-hours"), ("Tomorrow 08:00", "quiet_hours", "quiet-hours")])

    def test_quiet_hours_that_follow_the_night_limit_use_its_times(self):
        self.settings["night_limit"] = {"on": True, "from": "23:00", "to": "07:00", "max": 20}
        self.settings["quiet_hours"] = {"on": True, "from": "01:00", "to": "02:00", "same_as_night": True}
        got = [i for i in self.get() if i["kind"] == "quiet_hours"]
        self.assertEqual([i["when"] for i in got], ["Today 23:00", "Tomorrow 07:00"])

    def test_quiet_hours_off_are_not_listed(self):
        self.settings["quiet_hours"] = {"on": False, "from": "22:00", "to": "08:00"}
        self.assertEqual(self.get(), [])


class OkToWake(Base):
    def setUp(self):
        super().setUp()
        self.m.devices["lamp"] = mock.Mock()
        self.settings["ok_to_wake"] = {"on": True, "light": "lamp", "bed": "19:30", "wake": "07:00", "days": EVERY, "dim": 8, "minutes": 30}

    def test_amber_at_bedtime_and_green_at_the_wake_time(self):
        self.assertEqual([(i["when"], i["what"], i["ref"]) for i in self.get()],
                         [("Today 19:30", "Lamp turns amber: stay in bed", "ok-to-wake"),
                          ("Tomorrow 07:00", "Lamp turns green: you can get up", "ok-to-wake")])

    def test_color_blind_signals_say_blue(self):
        self.settings["colorblind_signals"] = True
        self.assertIn("blue", self.get()[1]["what"])

    def test_in_the_night_only_the_wake_time_is_left(self):
        self.assertEqual([i["when"] for i in self.get(at(31, 2, 0))], ["Today 07:00", "Today 19:30"])

    def test_only_the_nights_it_works(self):
        self.settings["ok_to_wake"]["days"] = [1]           # (a Tuesday morning: Monday evening's bedtime)
        self.assertEqual([i["when"] for i in self.get()], ["Today 19:30", "Tomorrow 07:00"])
        self.settings["ok_to_wake"]["days"] = [3]
        self.assertEqual(self.get(), [])

    def test_off_or_no_light_is_not_listed(self):
        self.settings["ok_to_wake"]["on"] = False
        self.assertEqual(self.get(), [])
        self.settings["ok_to_wake"].update(on=True, light="gone")
        self.assertEqual(self.get(), [])


class Timers(Base):
    def test_the_sleep_timer(self):
        self.m.sleep.until = (MON_NOON + datetime.timedelta(minutes=45)).timestamp()
        (got,) = self.get()
        self.assertEqual((got["when"], got["what"], got["kind"], got["ref"], got["canSkip"]),
                         ("Today 12:45", "Lights fade out and switch off", "sleep", "home:#sleep-timer", False))

    def test_a_sleep_timer_that_is_not_running_is_not_listed(self):
        self.assertEqual(self.get(), [])

    def test_the_focus_timer_says_what_comes_after_the_work(self):
        f = self.m.focus
        f.phase, f.round, f.rounds, f.work, f.rest, f.at = "work", 1, 3, 25, 5, (MON_NOON + datetime.timedelta(minutes=20)).timestamp()
        (got,) = self.get()
        self.assertEqual((got["when"], got["what"], got["ref"]), ("Today 12:20", "Break starts: lights turn soft green", "home:#focus-timer"))
        f.round = 3
        self.assertEqual(self.get()[0]["what"], "Focus ends: lights go back")
        f.phase = "break"
        self.assertEqual(self.get()[0]["what"], "Break ends: back to work")

    def test_a_running_countdown_is_listed_and_a_ringing_one_is_not(self):
        t = [100.0]
        self.m.countdown = Countdown(self.m, clock=lambda: t[0], wall=lambda: MON_NOON.timestamp())
        try:
            self.m.countdown.start(10, "Tea", now=100.0)
            (got,) = self.get()
            self.assertEqual((got["when"], got["what"], got["kind"], got["ref"]),
                             ("Today 12:10", "Tea is done: lights pulse", "countdown", "home:#countdown"))
            self.m.countdown.start(20, "", now=100.0)
            self.assertEqual([i["when"] for i in self.get()], ["Today 12:10", "Today 12:20"])
            self.assertIn("20 min", self.get()[1]["what"])
            self.m.countdown._items[0].ringing_since = 99.0
            self.assertEqual([i["when"] for i in self.get()], ["Today 12:20"])
        finally:
            self.m.countdown.stop()


class AwayAndNewYear(Base):
    def test_someones_home_lists_its_evening(self):
        self.settings["presence"] = {"on": True, "lights": "room", "groups": [], "when": "time", "at": "18:00", "off": "23:30"}
        with mock.patch.object(self.m.presence, "lights", return_value=["a", "b"]):
            got = self.get()
        self.assertEqual([i["kind"] for i in got], ["presence", "presence"])
        self.assertEqual((got[0]["what"], got[1]["what"], got[0]["ref"]), ("Lights come on, as if someone's home", "Lights go off", "presence"))
        self.assertEqual(got[0]["when"][:5], "Today")
        self.assertTrue(0 <= abs((datetime.datetime.fromisoformat(got[0]["at"]) - at(30, 18, 0)).total_seconds()) <= 25 * 60)

    def test_someones_home_after_midnight_still_has_its_off_time(self):
        self.settings["presence"] = {"on": True, "lights": "room", "groups": [], "when": "time", "at": "18:00", "off": "01:00"}
        with mock.patch.object(self.m.presence, "lights", return_value=["a", "b"]):
            got = self.get(at(30, 23, 0))
        self.assertIn("Lights go off", [i["what"] for i in got])

    def test_someones_home_with_no_lights_is_not_listed(self):
        self.settings["presence"] = {"on": True}
        with mock.patch.object(self.m.presence, "lights", return_value=[]):
            self.assertEqual(self.get(), [])

    def test_the_new_year_countdown_on_new_years_eve(self):
        self.settings["newyear_countdown"] = True
        now = datetime.datetime(2026, 12, 31, 18, 0)
        (got,) = self.get(now)
        self.assertEqual((got["at"], got["when"], got["kind"], got["ref"], got["source"]),
                         ("2026-12-31T23:59:50", "Today 23:59", "newyear", "newyear", "New year countdown"))

    def test_the_new_year_countdown_is_only_listed_on_31_december(self):
        self.settings["newyear_countdown"] = True
        self.assertEqual(self.get(datetime.datetime(2026, 12, 30, 23, 59)), [])
        self.assertEqual(self.get(datetime.datetime(2026, 12, 31, 23, 59, 55)), [])      # (it has begun)
        self.assertEqual(self.get(MON_NOON), [])

    def test_the_new_year_countdown_off_is_not_listed(self):
        self.assertEqual(self.get(datetime.datetime(2026, 12, 31, 18, 0)), [])


class Whole(Base):
    def test_everything_together_is_in_order(self):
        self.put(self.entry("22:30", "off"), self.entry("07:00", "wake:30"), self.entry("23:00", skip="2026-11-30"))
        self.settings["night_limit"] = {"on": True, "from": "23:00", "to": "07:00", "max": 30}
        self.settings["quiet_hours"] = {"on": True, "from": "21:00", "to": "08:00"}
        self.m.sleep.until = (MON_NOON + datetime.timedelta(hours=3)).timestamp()
        got = self.get()
        times = [i["at"] for i in got]
        self.assertEqual(times, sorted(times))
        self.assertEqual([(i["when"], i["kind"]) for i in got],
                         [("Today 15:00", "sleep"), ("Today 21:00", "quiet_hours"), ("Today 22:30", "schedule"),
                          ("Today 23:00", "schedule"), ("Today 23:00", "night_limit"), ("Tomorrow 06:30", "schedule"),
                          ("Tomorrow 07:00", "night_limit"), ("Tomorrow 08:00", "quiet_hours")])
        self.assertTrue(got[3]["skipped"])

    def test_a_part_that_fails_is_left_out_not_the_list(self):
        self.put(self.entry("23:00"))
        with mock.patch.object(up, "_night_limit", side_effect=RuntimeError("damaged")):
            with self.assertLogs("glowstage.upcoming", "ERROR"):
                self.assertEqual(self.kinds(), ["schedule"])

    def test_it_is_cheap_with_many_entries(self):
        self.put(*[self.entry(f"{h:02d}:{m:02d}") for h in range(24) for m in (0, 15, 30, 45)], self.entry("21:00", date="2027-06-01"))
        self.assertEqual(len(self.get()), 96)       # (a date a year away is searched for, and found to be too far)


class ApiAnswer(Base):
    def test_the_window_asks_the_api(self):
        self.put(self.entry("12:34"))       # (a daily entry is within a day whatever the time is now)
        answer = Api(SimpleNamespace(manager=self.m)).upcoming()
        self.assertTrue(answer["ok"])
        (got,) = answer["result"]
        self.assertEqual((got["kind"], got["source"]), ("schedule", "Schedule: 12:34"))
        json.dumps(answer)                  # (it goes to the window as it is)


ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "upcoming_runner.js"


def page(name):
    return (UI / name).read_text(encoding="utf-8")


def card(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def row(n, **more):
    return {"at": f"2026-11-30T{10 + n:02d}:00:00", "when": f"Today {10 + n}:00", "what": f"Lights off {n}", "source": f"Schedule: {10 + n}:00",
            "kind": "schedule", "ref": "schedules", "canSkip": True, "index": n, "entry": {"time": f"{10 + n}:00"}, **more}


class TheCard(unittest.TestCase):
    """The card on Home: its markup, how it is wired and how it looks (the files are read, as the window loads them)."""

    def test_the_markup_is_a_labelled_section_with_a_list_and_an_empty_state(self):
        html = page("index.html")
        self.assertRegex(html, r'<section id="home-upcoming" class="upcoming" aria-labelledby="upcoming-title" hidden>')
        self.assertIn('<h2 id="upcoming-title" class="sr-only">Coming up</h2>', html)       # (the line has no heading you see, the section keeps its name)
        self.assertIn('<ul id="upcoming-next" class="upcoming-list upcoming-next" aria-label="Next up"></ul>', html)
        self.assertIn('<ul id="upcoming-list" class="upcoming-list" aria-label="Next 24 hours"></ul>', html)
        self.assertRegex(html, r'<details id="upcoming-fold"[^>]*>\s*<summary id="upcoming-more"')       # (the rest is a fold under "N more")
        self.assertNotIn("Nothing planned for the next 24 hours.", html)        # (with nothing coming up the line is not there)
        self.assertLess(html.index('id="master"'), html.index('id="home-upcoming"'))
        self.assertLess(html.index('id="home-upcoming"'), html.index('id="home-presets-head"'))

    def test_it_is_built_from_buttons_not_divs_with_clicks(self):
        js = page("app.js")
        start = js.index("function upcomingRow(")
        body = js[start:js.index("function renderUpcoming()", start)]
        self.assertEqual(body.count('h("button"'), 3)          # (the row, Skip, Undo)
        self.assertNotIn('h("div"', body)
        self.assertIn('"aria-label"', body)

    def test_it_is_asked_for_when_home_shows_once_a_minute_and_after_a_change(self):
        js = page("app.js")
        self.assertIn('callRaw("upcoming")', js)
        self.assertIn('if (page === "home") loadUpcoming();', js)
        self.assertRegex(js, r'setInterval\(\(\) => \{ if \(S\.page === "home" && !document\.hidden\) loadUpcoming\(\); \}, 60000\)')
        self.assertIn("upcomingMaybeStale();", js)
        self.assertIn("S.data.revision === S.upcomingRev", js)
        self.assertIn('callRaw("skip_next_schedule", it.index, it.entry)', js)
        self.assertIn('callRaw("unskip_schedule", it.index, it.entry)', js)

    def test_the_style_ellipsises_and_wraps_and_has_a_focus_ring(self):
        css = page("style.css")
        for part in (".upcoming-what, .upcoming-source { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }",
                     ".upcoming-open:focus-visible { outline: 2px solid var(--text)"):
            self.assertIn(part, css)
        self.assertRegex(css, r"\.upcoming-row \{[^}]*flex-wrap: wrap")
        self.assertRegex(css, r"\.upcoming-open \{[^}]*min-width: 0")

    def test_n_more_is_on_the_line_of_the_next_one_when_there_is_room(self):
        css = page("style.css")
        # (position too: a container by itself doesn't hold what is placed in it)
        self.assertRegex(css, r"\.upcoming \{[^}]*position: relative;[^}]*container-type: inline-size")
        block = css[css.index("@container (min-width: 480px)"):]
        block = block[:block.index("\n}")]
        self.assertRegex(block, r"\.upcoming-fold > \.upcoming-more \{[^}]*position: absolute;[^}]*right: 6px;[^}]*width: 88px")
        self.assertRegex(block, r"\.upcoming-next:has\(\+ \.upcoming-fold:not\(\[hidden\]\)\) \{ padding-right: 98px; \}")   # (its Skip stays clear of it)
        html = page("index.html")
        self.assertRegex(html, r'id="upcoming-next"[^>]*></ul>\s*<details id="upcoming-fold"')      # (next to each other: that is what the + looks at)

    def test_the_mock_has_the_flag_and_documents_it(self):
        mock_js = page("mock.js")
        header = mock_js[:mock_js.index("(() => {")]
        self.assertIn("?upcoming ", header)
        self.assertIn("?upcoming=none", header)
        self.assertIn("upcoming: () => ok(UPCOMING())", mock_js)

    def test_the_api_exposes_it_to_the_window(self):
        self.assertTrue(callable(getattr(Api, "upcoming")))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheCardDrawn(unittest.TestCase):
    def test_the_list_says_where_an_item_comes_from_only_when_that_adds_something(self):
        rows = [row(0),
                row(1),                                                                            # "Schedule: 11:00" at 11:00
                row(2, source="Schedule: sunset-30"),
                row(3, when="Tomorrow 06:30", what="Wake-up light, ready at 07:00", source="Schedule: 07:00"),
                row(4, what="Night limit ends", source="Night limit", canSkip=False),
                row(5, what="Lights off", source="Sleep timer", canSkip=False),
                row(6, source="Schedule: 09:00")]
        got = card({"case": "card", "upcoming": rows})
        said = got["text"][1:]
        self.assertNotIn("Schedule", said[0])
        self.assertIn("Schedule: sunset-30", said[1])
        self.assertNotIn("Schedule", said[2])
        self.assertEqual(said[3].count("Night limit"), 1)
        self.assertIn("Sleep timer", said[4])
        self.assertIn("Schedule: 09:00", said[5])
        self.assertIn("Schedule: 11:00", got["buttons"][1][0]["label"])         # (the name of the button still says it)

    def test_the_list_is_one_line_an_item_with_the_times_in_a_column(self):
        css = page("style.css")
        self.assertRegex(css, r"\.upcoming-time \{[^}]*width: [\d.]+em")
        text = re.search(r"\.upcoming-text \{([^}]*)\}", css).group(1)
        self.assertNotIn("column", text)
        self.assertRegex(css, r"#upcoming-list \.upcoming-open \{[^}]*min-height: 30px")

    def test_one_line_for_the_next_one_and_the_rest_under_n_more(self):
        got = card({"case": "card", "upcoming": [row(n) for n in range(6)]})
        self.assertEqual((got["hidden"], got["lead"], got["rows"], got["more"], got["foldHidden"]), (False, 1, 5, "5 more", False))
        self.assertEqual(set(got["rowTags"]), {"li"})
        self.assertIn("upcoming-lead", got["leadClass"][0])
        self.assertEqual(got["text"][0], "Next:  Today 10:00 · Lights off 0 Skip")
        self.assertNotIn("Schedule: 11:00", got["text"][1])              # (the time is there already)
        self.assertIn("Lights off 5", got["text"][5])

    def test_one_item_has_no_fold(self):
        got = card({"case": "card", "upcoming": [row(1)]})
        self.assertEqual((got["hidden"], got["lead"], got["rows"], got["foldHidden"], got["more"]), (False, 1, 0, True, ""))

    def test_a_row_says_what_a_screen_reader_needs(self):
        got = card({"case": "card", "upcoming": [row(1), row(2, skipped=True, canSkip=False), row(3, canSkip=False, kind="night_limit")]})
        first, skipped, plain = got["buttons"]
        self.assertEqual([b["text"] for b in first], ["Next:  Today 11:00 · Lights off 1", "Skip"])
        self.assertEqual(first[0]["label"], "Lights off 1, Today 11:00, Schedule: 11:00. Open its setting")
        self.assertEqual(first[1]["label"], "Skip: Lights off 1, Today 11:00")
        self.assertEqual([b["text"] for b in skipped], ["Today 12:00 Lights off 2", "Undo"])
        self.assertEqual(skipped[0]["label"], "Lights off 2, Today 12:00, skipped, Schedule: 12:00. Open its setting")
        self.assertEqual(skipped[1]["label"], "Undo skip: Lights off 2, Today 12:00")
        self.assertIn("Skipped", got["text"][1])
        self.assertEqual(len(plain), 1)                          # (a row that can't be skipped has just the one button)

    def test_nothing_coming_up_has_no_line(self):
        got = card({"case": "card", "upcoming": []})
        self.assertTrue(got["hidden"])

    def test_it_waits_for_the_list_and_for_lights(self):
        self.assertTrue(card({"case": "card", "upcoming": None})["hidden"])
        self.assertTrue(card({"case": "card", "upcoming": [row(1)], "lights": 0})["hidden"])

    def test_a_click_opens_the_setting_and_skip_and_undo_are_their_own_buttons(self):
        got = card({"case": "click", "item": row(1)})
        self.assertEqual((got["buttons"], got["opened"], got["skipped"], got["undone"]), (["open", "skip"], ["schedules"], ["Lights off 1"], []))
        got = card({"case": "click", "item": row(2, skipped=True, canSkip=False)})
        self.assertEqual((got["buttons"], got["opened"], got["skipped"], got["undone"]), (["open", "undo"], ["schedules"], [], ["Lights off 2"]))
        self.assertIn("is-skipped", got["rowClass"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheSampleBackend(unittest.TestCase):
    """The mock behind the card in a plain browser (mock.js): the flag, the empty state and a list without the flag."""

    def ask(self, search):
        out = subprocess.run(["node", str(Path(__file__).parent / "upcoming_mock_runner.js"), search], capture_output=True, text=True,
                             encoding="utf-8", check=True, cwd=ROOT).stdout
        answer = json.loads(out)
        self.assertTrue(answer["ok"])
        return answer["result"]

    def test_the_flag_gives_four_rows_and_one_of_them_is_skipped(self):
        rows = self.ask("?upcoming")
        self.assertEqual(len(rows), 4)
        self.assertEqual([r.get("skipped", False) for r in rows].count(True), 1)
        for r in rows:
            self.assertTrue({"at", "when", "what", "source", "kind", "ref", "canSkip"} <= set(r))
        self.assertEqual([r["at"] for r in rows], sorted(r["at"] for r in rows))

    def test_none_gives_the_empty_state(self):
        self.assertEqual(self.ask("?upcoming=none"), [])

    def test_without_the_flag_it_is_worked_out_from_the_sample_schedules(self):
        rows = self.ask("")
        self.assertTrue(rows)
        self.assertEqual([r["at"] for r in rows], sorted(r["at"] for r in rows))
        self.assertTrue(all(r["when"].split()[0] in ("Today", "Tomorrow") for r in rows))


if __name__ == "__main__":
    unittest.main()
