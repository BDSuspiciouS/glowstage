import datetime
import json
import tempfile
import unittest
from pathlib import Path

from glowstage import schedule_dates
from glowstage.config import Config
from glowstage.manager import DeviceManager


def at(y, mo, d, hh, mm, ss=10):
    return datetime.datetime(y, mo, d, hh, mm, ss)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def put(self, *items):
        """Entries straight into the settings (what a file holds), for what the scheduler does with them."""
        self.m.config.data["schedules"] = list(items)

    def due(self, now):
        return [s["action"] for s in self.m.due_schedules(now, self.fired)]

    def reload(self):
        """A restart: the settings are written out and read back, with a new manager."""
        self.m.config.save_now()
        self.m._stop.set()
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}


class EveryYear(Base):
    def test_runs_on_its_day_in_two_years_and_not_on_others(self):
        self.put({"time": "08:00", "date": "12-24", "action": "preset:Cozy", "enabled": True})
        for year in (2026, 2027):
            self.assertEqual(self.due(at(year, 12, 23, 8, 0)), [], year)
            self.assertEqual(self.due(at(year, 12, 24, 7, 59, 50)), [], year)
            self.assertEqual(self.due(at(year, 12, 24, 8, 0)), ["preset:Cozy"], year)
            self.assertEqual(self.due(at(year, 12, 24, 8, 0, 40)), [], year)      # once a day
            self.assertEqual(self.due(at(year, 12, 25, 8, 0)), [], year)
            self.assertEqual(self.due(at(year, 6, 24, 8, 0)), [], year)           # (not another month)

    def test_it_is_not_marked_as_ran(self):
        self.put({"time": "08:00", "date": "12-24", "action": "on", "enabled": True})
        self.due(at(2026, 12, 24, 8, 0))
        self.assertNotIn("ran", self.m.config.data["schedules"][0])

    def test_a_pc_that_slept_through_it_does_not_run_it_late(self):
        self.put({"time": "08:00", "date": "12-24", "action": "on", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 24, 8, 5)), [])
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0)), [])

    def test_a_paused_entry_stays_quiet(self):
        self.put({"time": "08:00", "date": "12-24", "action": "on", "enabled": False})
        self.assertEqual(self.due(at(2026, 12, 24, 8, 0)), [])

    def test_sunset_on_a_date(self):
        times = {datetime.date(2026, 12, 24): "16:00", datetime.date(2027, 12, 24): "16:05"}
        self.m.sun_times = lambda day: ("08:30", times.get(day.date(), "17:30"))
        self.m.set_schedules([{"time": "sunset", "offset": -30, "date": "12-24", "action": "preset:Cozy"}])
        self.assertEqual(self.due(at(2026, 12, 24, 15, 29)), [])
        self.assertEqual(self.due(at(2026, 12, 24, 15, 30)), ["preset:Cozy"])
        self.assertEqual(self.due(at(2027, 12, 24, 15, 30)), [])
        self.assertEqual(self.due(at(2027, 12, 24, 15, 35)), ["preset:Cozy"])
        self.assertEqual(self.due(at(2026, 12, 23, 15, 30)), [])

    def test_a_wake_up_just_after_midnight_starts_the_evening_before(self):
        self.put({"time": "00:10", "date": "01-01", "action": "wake:30", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 31, 23, 40)), ["wake:30"])
        self.assertEqual(self.due(at(2027, 1, 1, 23, 40)), [])


class LeapDay(Base):
    def test_feb_29_runs_on_feb_28_in_a_year_without_one(self):
        self.put({"time": "09:00", "date": "02-29", "action": "on", "enabled": True})
        self.assertEqual(self.due(at(2027, 2, 28, 9, 0)), ["on"])      # not a leap year
        self.assertEqual(self.due(at(2027, 3, 1, 9, 0)), [])
        self.assertEqual(self.due(at(2028, 2, 28, 9, 0)), [])          # a leap year: its own day
        self.assertEqual(self.due(at(2028, 2, 29, 9, 0)), ["on"])

    def test_matches(self):
        d = datetime.date
        self.assertTrue(schedule_dates.matches("02-29", d(2025, 2, 28)))
        self.assertFalse(schedule_dates.matches("02-29", d(2024, 2, 28)))
        self.assertTrue(schedule_dates.matches("02-29", d(2024, 2, 29)))
        self.assertFalse(schedule_dates.matches("02-28", d(2025, 3, 1)))
        self.assertTrue(schedule_dates.matches("02-28", d(2024, 2, 28)))

    def test_a_once_entry_needs_a_real_day(self):
        with self.assertRaises(ValueError):
            self.m.set_schedules([{"time": "09:00", "date": "2099-02-29", "action": "on"}])
        self.m.set_schedules([{"time": "09:00", "date": "2096-02-29", "action": "on"}])      # (a leap year)


class Once(Base):
    def future(self, days=40):
        return datetime.date.today() + datetime.timedelta(days=days)

    def test_runs_once_and_never_again(self):
        self.put({"time": "20:00", "date": "2026-12-24", "action": "show", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 23, 20, 0)), [])
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0)), ["show"])
        self.assertEqual(self.m.config.data["schedules"][0]["ran"], "2026-12-24")
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0, 30)), [])
        self.assertEqual(self.due(at(2027, 12, 24, 20, 0)), [])        # (the same day next year is not it)

    def test_the_done_mark_survives_a_restart(self):
        self.put({"time": "20:00", "date": "2026-12-24", "action": "show", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0)), ["show"])
        self.reload()
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["schedules"][0]["ran"], "2026-12-24")
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0, 40)), [])    # (a restart inside the same two minutes)
        self.assertEqual(self.due(at(2026, 12, 24, 20, 1, 0)), [])

    def test_the_mark_is_kept_when_the_list_is_saved_again(self):
        self.put({"time": "20:00", "date": "2026-12-24", "action": "show", "enabled": True, "ran": "2026-12-24"})
        self.m.set_schedules(self.m.config.data["schedules"])
        self.assertEqual(self.m.config.data["schedules"][0]["ran"], "2026-12-24")
        self.assertEqual(self.due(at(2026, 12, 24, 20, 0)), [])

    def test_a_new_date_clears_the_mark(self):
        day = self.future().isoformat()
        self.put({"time": "20:00", "date": "2026-12-24", "action": "show", "enabled": True, "ran": "2026-12-24"})
        self.m.set_schedules([{"time": "20:00", "date": day, "action": "show", "ran": "2026-12-24"}])
        self.assertNotIn("ran", self.m.config.data["schedules"][0])

    def test_one_that_was_missed_stays_and_can_be_saved_again(self):
        self.put({"time": "20:00", "date": "2020-01-01", "action": "show", "enabled": True})
        self.m.set_schedules([{"time": "21:00", "date": "2020-01-01", "action": "show"}])      # (an edit of another field)
        self.assertEqual(self.m.config.data["schedules"][0]["date"], "2020-01-01")
        self.assertNotIn("ran", self.m.config.data["schedules"][0])

    def test_a_date_that_has_passed_is_refused(self):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError) as cm:
            self.m.set_schedules([{"time": "20:00", "date": yesterday, "action": "on"}])
        self.assertEqual(str(cm.exception), "That date has already passed")
        self.assertEqual(self.m.config.data["schedules"], [])

    def test_today_and_later_are_accepted(self):
        for day in (datetime.date.today(), self.future()):
            self.m.set_schedules([{"time": "20:00", "date": day.isoformat(), "action": "on"}])
            self.assertEqual(self.m.config.data["schedules"][0]["date"], day.isoformat())

    def test_it_can_be_removed(self):
        self.put({"time": "20:00", "date": "2026-12-24", "action": "show", "enabled": True, "ran": "2026-12-24"})
        self.m.set_schedules([])
        self.assertEqual(self.m.config.data["schedules"], [])


class Together(Base):
    def test_a_date_entry_runs_after_a_weekday_entry_so_it_wins(self):
        day = at(2026, 12, 24, 8, 0)       # a Thursday
        self.put({"time": "08:00", "date": "12-24", "action": "preset:Christmas", "enabled": True},
                 {"time": "08:00", "days": [3], "action": "preset:Work", "enabled": True})
        self.assertEqual(self.due(day), ["preset:Work", "preset:Christmas"])

    def test_the_same_action_on_both_runs_and_marks_the_once_entry(self):
        self.put({"time": "08:00", "days": list(range(7)), "action": "off", "enabled": True},
                 {"time": "08:00", "date": "2026-12-24", "action": "off", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 24, 8, 0)), ["off", "off"])
        self.assertEqual(self.m.config.data["schedules"][1]["ran"], "2026-12-24")

    def test_run_schedules_names_the_cause_and_marks_the_entry(self):
        self.put({"time": "23:00", "date": "2026-12-24", "action": "off", "enabled": True})
        seen = []
        self.m.run_action = lambda a: seen.append((a, getattr(self.m._cause, "text", None)))
        self.m.run_schedules(at(2026, 12, 24, 23, 0), {})
        self.assertEqual([a for a, _ in seen], ["off"])
        self.assertEqual(self.m.config.data["schedules"][0]["ran"], "2026-12-24")

    def test_someones_home_skips_it_but_the_once_entry_counts_as_done(self):
        self.put({"time": "23:00", "date": "2026-12-24", "action": "off", "enabled": True})
        self.m.config.data["settings"]["presence"] = {"on": True}
        self.assertTrue(self.m.presence.active)
        calls = []
        self.m.run_action = calls.append
        self.m.run_schedules(at(2026, 12, 24, 23, 0), {})
        self.assertEqual(calls, [])
        self.assertEqual(self.m.config.data["schedules"][0]["ran"], "2026-12-24")


class OldFiles(Base):
    def test_an_old_entry_without_a_date_is_a_weekday_entry(self):
        self.path.write_text(json.dumps({"schedules": [
            {"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "on", "enabled": True}]}), "utf-8")
        self.m._stop.set()
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        s = self.m.config.data["schedules"][0]
        self.assertNotIn("date", s)
        self.assertEqual(self.due(at(2026, 12, 4, 7, 0)), ["on"])          # a Friday
        self.assertEqual(self.due(at(2026, 12, 5, 7, 0)), [])              # a Saturday
        self.m.set_schedules(self.m.config.data["schedules"])               # (saved again: still the same entry)
        self.assertEqual(self.m.config.data["schedules"][0],
                         {"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "on", "enabled": True})

    def test_a_damaged_date_skips_that_entry_only(self):
        self.put({"time": "07:00", "date": "nonsense", "action": "off", "enabled": True},
                 {"time": "07:00", "date": 5, "action": "off", "enabled": True},
                 {"time": "07:00", "days": list(range(7)), "action": "on", "enabled": True})
        self.assertEqual(self.due(at(2026, 12, 4, 7, 0)), ["on"])


class Validation(Base):
    def test_bad_dates_are_refused(self):
        for bad in ("13-01", "00-10", "01-32", "02-30", "04-31", "2099-02-30", "1999-05-05", "2101-05-05", "12/24",
                    "24-12-2026", "12-4", "abc", "2026-13-01", "2026-12-00", 1224, True, [], {}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.m.set_schedules([{"time": "08:00", "date": bad, "action": "on"}])
        self.assertEqual(self.m.config.data["schedules"], [])

    def test_a_good_date_is_stored_in_one_shape(self):
        self.m.set_schedules([{"time": "08:00", "date": " 7-4 ".replace("7-4", "07-04"), "action": "on", "days": [1]},
                              {"time": "sunrise", "offset": 15, "date": "02-29", "action": "off"}])
        got = {s["date"]: s for s in self.m.config.data["schedules"]}
        self.assertEqual(got["07-04"], {"time": "08:00", "days": list(range(7)), "action": "on", "enabled": True, "date": "07-04"})
        self.assertEqual(got["02-29"]["offset"], 15)

    def test_an_empty_date_is_a_weekday_entry(self):
        self.m.set_schedules([{"time": "08:00", "date": "", "action": "on", "days": [2]}])
        self.assertEqual(self.m.config.data["schedules"][0], {"time": "08:00", "days": [2], "action": "on", "enabled": True})

    def test_the_other_checks_still_apply(self):
        with self.assertRaises(ValueError):
            self.m.set_schedules([{"time": "noon", "date": "12-24", "action": "on"}])
        with self.assertRaises(ValueError):
            self.m.set_schedules([{"time": "08:00", "date": "12-24", "action": "dance"}])

    def test_clean_date(self):
        self.assertEqual(schedule_dates.clean_date("12-24"), "12-24")
        self.assertEqual(schedule_dates.clean_date("2030-01-05"), "2030-01-05")
        self.assertEqual(schedule_dates.clean_date("02-29"), "02-29")
        self.assertIsNone(schedule_dates.once_day("12-24"))

    def test_the_api_adds_and_changes_entries(self):
        from types import SimpleNamespace
        from glowstage.api import Api
        api = Api(SimpleNamespace(manager=self.m, config=self.m.config))
        later = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        got = api.set_schedules([{"time": "08:00", "date": "05-17", "action": "on"},
                                 {"time": "20:00", "date": later, "action": "preset:Party"}])
        self.assertTrue(got["ok"], got)
        self.assertEqual({s["date"] for s in self.m.config.data["schedules"]}, {"05-17", later})
        got = api.set_schedules([{"time": "09:00", "date": "05-18", "action": "off", "enabled": False}])
        self.assertTrue(got["ok"], got)
        self.assertEqual(self.m.config.data["schedules"],
                         [{"time": "09:00", "days": list(range(7)), "action": "off", "enabled": False, "date": "05-18"}])
        got = api.set_schedules([{"time": "09:00", "date": "02-30", "action": "off"}])      # (refused, with a plain message, nothing changed)
        self.assertFalse(got["ok"])
        self.assertIn("February", got["error"])
        self.assertEqual(len(self.m.config.data["schedules"]), 1)


if __name__ == "__main__":
    unittest.main()
