"""Schedules that run at a slightly different time each day (a "leeway": up to 5, 15, 30 or 60 minutes later).

The minute is picked once a day for each entry with a hash of the entry and the day (not from random state), so
the same day gives the same minute, also after a restart, and another day gives another. It is only ever later
than the time you set, at most 23:59, and it composes with everything an entry can be: weekdays, a date, "once",
skip the next one, a slow change into a preset, a wake-up (that starts earlier, also just after midnight) and its
preset, which lights, a fade off, and sunrise or sunset with an offset. "Missed by more than two minutes is
skipped" counts from the shifted moment, an entry never runs twice a day, "What's switched on" and the phone's
note say the shifted time, and the window has the choice and today's time.
No real devices and no real clock: every time here is a fixed date and time (Monday 30 November 2026 is the
first day), the manager is only built and never started, and the phone remote never listens."""
import datetime
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview
from glowstage.remote import Remote

UI = Path(__file__).parent.parent / "glowstage" / "ui"
EVERY = list(range(7))
MON_NOON = datetime.datetime(2026, 11, 30, 12, 0)       # (a Monday)
NIGHT = datetime.datetime(2026, 11, 30, 22, 0)


def at(day, hh, mm, ss=10):
    """Day `day` of 2026-11 (30 = Monday), or of 2026-12 beyond that: 31 is 1 December."""
    return datetime.datetime(2026, 11, 30, hh, mm, ss) + datetime.timedelta(days=day - 30)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "config.json"
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def entry(self, time="23:00", action="off", leeway=30, **more):
        item = {"time": time, "days": list(EVERY), "action": action, "enabled": True, **more}
        if leeway:
            item["leeway"] = leeway
        return item

    def put(self, *items):
        self.m.config.data["schedules"] = list(items)

    def stored(self, index=0):
        return self.m.config.data["schedules"][index]

    def shift(self, s, day):
        return self.m.schedule_shift(s, at(day, 0, 0))

    def day_with(self, s, lowest, highest=None, days=range(30, 90)):
        """A day on which the entry's shift is at least `lowest` (and at most `highest`)."""
        for day in days:
            if lowest <= self.shift(s, day) <= (highest if highest is not None else 999):
                return day
        self.fail(f"no day with a shift of {lowest}..{highest}")

    def due(self, now):
        return [s["action"] for s in self.m.due_schedules(now, self.fired)]

    def reload(self):
        """A restart: the settings are written out and read back by a new manager."""
        self.m.config.save_now()
        self.m._stop.set()
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}

    def skip(self, index=0, now=MON_NOON):
        return self.m.skip_next_schedule(index, json.loads(json.dumps(self.stored(index))), now)


class Picking(Base):
    def test_the_shift_is_within_the_leeway_and_never_negative(self):
        for leeway in (5, 15, 30, 60):
            s = self.entry(leeway=leeway)
            shifts = [self.shift(s, d) for d in range(30, 130)]
            self.assertTrue(all(0 <= v <= leeway for v in shifts), leeway)
            self.assertGreater(len(set(shifts)), 2, f"leeway {leeway} always picks about the same minute")
            self.assertLessEqual(len(set(shifts)), leeway + 1)

    def test_every_minute_of_the_window_can_come_up(self):
        s = self.entry(leeway=5)
        self.assertEqual({self.shift(s, d) for d in range(30, 330)}, set(range(6)))

    def test_without_a_leeway_the_time_is_exact(self):
        s = self.entry(leeway=0)
        self.assertEqual(self.m.schedule_minute(s, at(30, 0, 0)), 23 * 60)
        self.assertEqual(self.m.schedule_shift(s, at(30, 0, 0)), 0)
        self.assertEqual(self.m.schedule_leeway(s), 0)

    def test_an_unknown_leeway_from_a_hand_edited_file_counts_as_exactly(self):
        for bad in (7, "15", True, 15.0, None, -5, 600):
            s = {**self.entry(leeway=0), "leeway": bad}
            self.assertEqual(self.m.schedule_leeway(s), 0, bad)
            self.assertEqual(self.m.schedule_minute(s, at(30, 0, 0)), 23 * 60, bad)

    def test_the_same_day_gives_the_same_minute_all_day(self):
        s = self.entry()
        first = self.m.schedule_minute(s, at(30, 0, 5))
        for hh, mm in ((6, 59), (12, 0), (23, 59)):
            self.assertEqual(self.m.schedule_minute(s, at(30, hh, mm)), first)

    def test_nothing_comes_from_random_state(self):
        s = self.entry()
        with mock.patch("random.random", side_effect=AssertionError("random state used")), \
                mock.patch("random.randint", side_effect=AssertionError("random state used")), \
                mock.patch("random.randrange", side_effect=AssertionError("random state used")):
            first = [self.shift(s, d) for d in range(30, 50)]
        import random
        random.seed(1)
        self.assertEqual([self.shift(s, d) for d in range(30, 50)], first)
        random.seed(2)
        self.assertEqual([self.shift(s, d) for d in range(30, 50)], first)

    def test_a_restart_gives_the_same_minute(self):
        self.put(self.entry())
        before = [self.m.schedule_minute(self.stored(), at(d, 0, 0)) for d in range(30, 60)]
        self.reload()
        self.assertEqual([self.m.schedule_minute(self.stored(), at(d, 0, 0)) for d in range(30, 60)], before)

    def test_another_day_gives_another_minute(self):
        s = self.entry()
        self.assertGreater(len({self.m.schedule_minute(s, at(d, 0, 0)) for d in range(30, 44)}), 3)

    def test_the_minute_is_the_set_time_plus_the_shift(self):
        s = self.entry("22:00", leeway=15)
        for d in range(30, 40):
            self.assertEqual(self.m.schedule_minute(s, at(d, 0, 0)), 22 * 60 + self.shift(s, d))
            self.assertEqual(self.m.schedule_minute(s, at(d, 0, 0), shifted=False), 22 * 60)

    def test_two_entries_at_the_same_time_do_not_always_move_together(self):
        a, b = self.entry("23:00", "off"), self.entry("23:00", "preset:Cozy")
        self.assertNotEqual([self.shift(a, d) for d in range(30, 60)], [self.shift(b, d) for d in range(30, 60)])

    def test_changing_the_weekdays_does_not_move_todays_minute(self):
        a, b = self.entry(), self.entry(days=[0, 1])
        self.assertEqual([self.shift(a, d) for d in range(30, 60)], [self.shift(b, d) for d in range(30, 60)])

    def test_late_in_the_evening_it_stays_on_its_own_day(self):
        s = self.entry("23:50", leeway=60)
        minutes = {self.m.schedule_minute(s, at(d, 0, 0)) for d in range(30, 130)}
        self.assertLessEqual(max(minutes), 1439)
        self.assertGreaterEqual(min(minutes), 23 * 60 + 50)
        self.assertIn(1439, minutes)        # (the shifts that would pass midnight stop at 23:59)

    def test_the_hash_does_not_depend_on_the_pythons_own_string_hashing(self):
        # The same entry and day give the same shift in every run of Python (which seeds str hashes anew each time).
        self.assertEqual(self.m.schedule_shift({"time": "23:00", "action": "off", "leeway": 60}, at(30, 0, 0)),
                         self.m.schedule_shift({"time": "23:00", "action": "off", "leeway": 60}, at(30, 23, 0)))
        self.assertEqual(self.m.schedule_shift({"time": "23:00", "action": "off", "leeway": 60}, at(30, 0, 0)), 40)


class Running(Base):
    def test_it_runs_at_its_minute_and_not_at_the_set_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 3)
        k = self.shift(s, day)
        self.assertEqual(self.due(at(day, 23, 0)), [])
        self.assertEqual(self.due(at(day, 23, k - 1)), [])
        self.assertEqual(self.due(at(day, 23, k)), ["off"])
        self.assertEqual(self.due(at(day, 23, k, 40)), [])      # (the next round: once)

    def test_a_shift_of_zero_runs_at_the_set_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 0, 0)
        self.assertEqual(self.due(at(day, 23, 0)), ["off"])

    def test_missed_by_more_than_two_minutes_is_skipped_from_the_shifted_moment(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 5, 25)
        k = self.shift(s, day)
        self.assertEqual(self.due(at(day, 23, k + 3, 0)), [])        # (the PC woke 3 minutes late: nothing runs)
        self.assertEqual(self.due(at(day, 23, 0)), [])
        self.assertEqual(self.due(at(day + 1, 22, 0)), [])
        day2 = self.day_with(s, 5, 25, days=range(day + 1, 120))
        self.assertEqual(self.due(at(day2, 23, self.shift(s, day2) + 1, 30)), ["off"])       # (a minute and a half late is fine)

    def test_it_never_runs_twice_in_a_day_however_the_rounds_fall(self):
        entries = [self.entry("23:00", "off", leeway=60), self.entry("23:50", "preset:Cozy", leeway=60),
                   self.entry("00:20", "preset:Late", leeway=15), self.entry("07:00", "wake:30", leeway=30),
                   self.entry("00:05", "wake:45", leeway=5), self.entry("sunset", "on", leeway=30, offset=30)]
        self.put(*entries)
        runs = []
        start = at(30, 0, 0, 0)
        for step in range(3 * 24 * 240):           # (every 15 seconds for three days)
            now = start + datetime.timedelta(seconds=15 * step)
            runs += [(s["time"], s["action"], now) for s in self.m.due_schedules(now, self.fired)]
        for e in entries:
            mine = [r[2] for r in runs if (r[0], r[1]) == (e["time"], e["action"])]
            self.assertEqual(len(mine), 3, (e["time"], e["action"], mine))
            self.assertEqual(len({m.date() for m in mine}), 3, (e["time"], e["action"], mine))

    def test_it_runs_through_run_schedules_with_the_log_line(self):
        s = self.entry("23:00", "off", leeway=15)
        self.put(s)
        day = self.day_with(s, 2)
        with mock.patch.object(self.m, "run_action") as run:
            self.m.run_schedules(at(day, 23, 0), self.fired)
            run.assert_not_called()
            self.m.run_schedules(at(day, 23, self.shift(s, day)), self.fired)
            run.assert_called_once_with("off")

    def test_someones_home_still_skips_it_for_the_day(self):
        s = self.entry("23:00", "off", leeway=15)
        self.put(s)
        k = self.shift(s, 30)
        with mock.patch.object(self.m, "run_action") as run, \
                mock.patch.object(type(self.m.presence), "active", new_callable=mock.PropertyMock, return_value=True):
            self.m.run_schedules(at(30, 23, k), self.fired)
            self.m.run_schedules(at(30, 23, k, 40), self.fired)
            run.assert_not_called()

    def test_a_restart_in_the_middle_of_the_day_keeps_the_moment(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 4)
        k = self.shift(s, day)
        self.reload()
        self.assertEqual(self.due(at(day, 23, 0)), [])
        self.assertEqual(self.due(at(day, 23, k)), ["off"])

    def test_the_rest_of_the_schedule_is_unchanged_without_a_leeway(self):
        self.put(self.entry("23:00", "off", leeway=0))
        self.assertEqual(self.due(at(30, 23, 0)), ["off"])
        self.assertEqual(self.due(at(31, 23, 1, 59)), ["off"])

    def test_a_weekday_not_in_the_days_does_not_run(self):
        s = self.entry("23:00", "off", leeway=15, days=[1])       # (Tuesdays)
        self.put(s)
        k = self.shift(s, 30)
        self.assertEqual(self.due(at(30, 23, k)), [])
        self.assertEqual(self.due(at(31, 23, self.shift(s, 31))), ["off"])


class WithTheOtherEntryKinds(Base):
    def test_a_slow_change_starts_at_the_shifted_time(self):
        s = self.entry("21:30", "preset:Cozy", leeway=15, over=30)
        self.put(s)
        day = self.day_with(s, 3)
        k = self.shift(s, day)
        with mock.patch.object(self.m, "run_action") as run:
            self.m.run_schedules(at(day, 21, 30), self.fired)
            run.assert_not_called()
            self.m.run_schedules(at(day, 21, 30 + k), self.fired)
            run.assert_called_once_with("preset:Cozy", over=30)

    def test_a_wake_up_moves_as_a_whole(self):
        s = self.entry("07:00", "wake:30", leeway=15)
        self.put(s)
        day = self.day_with(s, 4, 15)
        k = self.shift(s, day)
        self.assertEqual(self.due(at(day, 6, 30)), [])             # (the unshifted start)
        self.assertEqual(self.due(at(day, 6, 30 + k)), ["wake:30"])       # (starts 30 minutes before the shifted end)
        self.assertEqual(self.m.schedule_minute(s, at(day, 0, 0)), 7 * 60 + k)

    def test_a_wake_up_ends_on_its_preset_and_is_started_with_it(self):
        s = self.entry("07:00", "wake:30", leeway=15, then="Focus")
        self.put(s)
        day = self.day_with(s, 2)
        with mock.patch.object(self.m, "run_action") as run:
            self.m.run_schedules(at(day, 6, 30 + self.shift(s, day)), self.fired)
            run.assert_called_once_with("wake:30", then="Focus")

    def test_a_wake_up_just_after_midnight_starts_the_evening_before_shifted(self):
        s = self.entry("00:10", "wake:30", leeway=15)             # (starts 23:40 the evening before, 23:40 to 23:55 with the leeway)
        self.put(s)
        day = self.day_with(s, 4, 15, days=range(31, 90))         # (the entry is due on `day`)
        k = self.shift(s, day)
        self.assertEqual(self.due(at(day - 1, 23, 40)), [])
        self.assertEqual(self.due(at(day - 1, 23, 40 + k)), ["wake:30"])
        self.assertEqual(self.due(at(day, 0, 10 + k, 20)), [])     # (not run again after midnight)
        self.assertEqual(self.due(at(day, 0, 10, 20)), [])

    def test_a_wake_up_of_the_evening_before_is_not_blocked_by_the_one_that_began_after_midnight(self):
        # With a leeway the same entry starts after midnight on one day (a late minute: 00:10 + 25 - 30) and the evening before
        # on the next (an early minute): two different wake-ups, two days of the same name. Both have to run.
        s = self.entry("00:10", "wake:30", leeway=30)
        self.put(s)
        day = next(d for d in range(31, 120) if self.shift(s, d - 1) >= 20 and self.shift(s, d) < 20)
        late, early = self.shift(s, day - 1), self.shift(s, day)
        self.assertEqual(self.due(at(day - 1, 0, late - 20)), ["wake:30"])               # (day - 1's own wake-up, just after midnight)
        self.assertEqual(self.due(at(day - 1, 23, 40 + early)), ["wake:30"])             # (day's, the evening before)
        self.assertEqual(self.due(at(day - 1, 23, 40 + early, 40)), [])                  # (and still once)

    def test_an_entry_just_after_midnight_runs_on_its_own_night_later(self):
        s = self.entry("00:30", "off", leeway=60)             # (00:30 to 01:30)
        self.put(s)
        day = self.day_with(s, 10, days=range(31, 90))
        minute = 30 + self.shift(s, day)
        self.assertEqual(self.due(at(day - 1, 23, 59)), [])    # (not the evening before: that is for a wake-up)
        self.assertEqual(self.due(at(day, 0, 30)), [])
        self.assertEqual(self.due(at(day, minute // 60, minute % 60)), ["off"])
        self.assertEqual(self.due(at(day, minute // 60, minute % 60, 50)), [])

    def test_which_lights_still_go_with_the_entry(self):
        s = self.entry("23:30", "off", leeway=15, lights="room")
        self.put(s)
        day = self.day_with(s, 2)
        with mock.patch.object(self.m, "run_action") as run:
            self.m.run_schedules(at(day, 23, 30 + self.shift(s, day)), self.fired)
            run.assert_called_once_with("off", "room")

    def test_a_fade_off_starts_at_the_shifted_time(self):
        s = self.entry("23:00", "sleep:30", leeway=30)
        self.put(s)
        day = self.day_with(s, 2)
        with mock.patch.object(self.m.sleep, "start") as start:
            self.m.run_schedules(at(day, 23, 0), self.fired)
            start.assert_not_called()
            self.m.run_schedules(at(day, 23, self.shift(s, day)), self.fired)
            start.assert_called_once_with(30)

    def test_a_sunset_entry_adds_the_shift_to_the_sun_and_its_offset(self):
        s = self.entry("sunset", "preset:Cozy", leeway=15, offset=-30)       # (17:30 - 30 min = 17:00)
        self.put(s)
        day = self.day_with(s, 3)
        k = self.shift(s, day)
        self.assertEqual(self.m.schedule_minute(s, at(day, 0, 0)), 17 * 60 + k)
        self.assertEqual(self.due(at(day, 17, 0)), [])
        self.assertEqual(self.due(at(day, 17, k)), ["preset:Cozy"])

    def test_the_sun_moving_through_the_year_moves_it_too(self):
        s = self.entry("sunset", "off", leeway=15)
        self.m.sun_times = lambda day: ("08:00", "16:00") if day.month == 12 else ("06:00", "21:00")
        a, b = self.m.schedule_minute(s, at(30, 0, 0)), self.m.schedule_minute(s, at(31, 0, 0))
        self.assertTrue(21 * 60 <= a <= 21 * 60 + 15)
        self.assertTrue(16 * 60 <= b <= 16 * 60 + 15)

    def test_a_day_without_a_sunset_has_no_moment_and_no_crash(self):
        s = self.entry("sunset", "off", leeway=30)
        self.put(s)
        self.m.sun_times = lambda day: ("", "")
        self.assertIsNone(self.m.schedule_minute(s, at(30, 0, 0)))
        self.assertEqual(self.due(at(30, 17, 30)), [])
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), "")

    def test_a_late_sunset_stays_on_its_day(self):
        s = self.entry("sunset", "off", leeway=60, offset=120)
        self.m.sun_times = lambda day: ("04:00", "23:30")
        self.assertTrue(all(self.m.schedule_minute(s, at(d, 0, 0)) == 1439 for d in range(30, 40)))
        self.put(s)
        self.assertEqual(self.due(at(30, 23, 59, 5)), ["off"])
        self.assertEqual(self.due(at(31, 0, 0, 5)), [])

    def test_an_entry_for_a_date_gets_its_own_shift_that_day(self):
        s = self.entry("20:00", "preset:Party", leeway=15, date="12-03")
        self.put(s)
        k = self.shift(s, 33)                        # (3 December)
        self.assertEqual(self.due(at(32, 20, 0)), [])
        self.assertEqual(self.due(at(33, 20, k)), ["preset:Party"])
        self.assertEqual(self.due(at(34, 20, self.shift(s, 34))), [])        # (not on the 4th)

    def test_an_entry_for_one_day_runs_once_and_is_marked(self):
        s = self.entry("20:00", "preset:Party", leeway=15, date="2026-12-03")
        self.put(s)
        k = self.shift(s, 33)
        self.assertEqual(self.due(at(33, 20, k)), ["preset:Party"])
        self.assertEqual(self.stored()["ran"], "2026-12-03")
        self.assertEqual(self.due(at(33, 20, k, 40)), [])
        self.reload()
        self.assertEqual(self.due(at(33, 20, k, 50)), [])

    def test_a_date_entry_runs_after_a_weekday_entry_due_in_the_same_round(self):
        weekday = self.entry("20:00", "off", leeway=15)
        dated = self.entry("20:00", "preset:Party", leeway=15, date="12-03")
        self.put(dated, weekday)
        k = max(self.shift(weekday, 33), self.shift(dated, 33))        # (3 December: both are due, each at its own minute)
        got = [a for m in range(0, k + 1) for a in self.due(at(33, 20, m))]
        self.assertEqual(sorted(got), ["off", "preset:Party"])
        if self.shift(weekday, 33) == self.shift(dated, 33):           # (the same minute: the date goes last)
            self.assertEqual(got, ["off", "preset:Party"])


class WithSkip(Base):
    def test_a_skip_skips_that_days_shifted_moment(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        k = self.shift(s, 30)
        self.assertEqual(self.skip(), {"skip": "2026-11-30"})
        self.assertEqual(self.due(at(30, 23, k)), [])
        self.assertNotIn("skip", self.stored())
        self.assertEqual(self.due(at(31, 23, self.shift(s, 31))), ["off"])         # (normal again the next day)

    def test_a_skip_after_the_shifted_time_is_for_tomorrow(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 3)
        k = self.shift(s, day)
        today, tomorrow = at(day, 0, 0).date().isoformat(), at(day + 1, 0, 0).date().isoformat()
        self.assertEqual(self.skip(now=at(day, 23, k, 30)), {"skip": tomorrow})
        self.assertEqual(self.skip(now=at(day, 23, k - 1, 59)), {"skip": today})

    def test_a_skip_between_the_set_time_and_the_shifted_one_is_still_for_today(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        day = self.day_with(s, 10)
        self.assertEqual(self.m.skip_next_schedule(0, json.loads(json.dumps(s)), at(day, 23, 5, 0)), {"skip": at(day, 0, 0).date().isoformat()})
        self.assertEqual(self.due(at(day, 23, self.shift(s, day))), [])

    def test_a_skip_of_a_wake_up_skips_the_whole_shifted_wake_up(self):
        s = self.entry("07:00", "wake:30", leeway=15)
        self.put(s)
        day = self.day_with(s, 2, days=range(31, 90))
        k = self.shift(s, day)
        self.m.config.data["schedules"][0]["skip"] = at(day, 0, 0).date().isoformat()
        self.assertEqual(self.due(at(day, 6, 30 + k)), [])
        self.assertNotIn("skip", self.stored())

    def test_a_skip_survives_a_restart_and_still_hits_the_shifted_moment(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        self.skip()
        self.reload()
        self.assertEqual(self.stored()["skip"], "2026-11-30")
        self.assertEqual(self.due(at(30, 23, self.shift(self.stored(), 30))), [])
        self.assertEqual(self.due(at(31, 23, self.shift(self.stored(), 31))), ["off"])

    def test_a_skip_is_kept_when_saving_the_same_entry_and_dropped_when_the_leeway_changes(self):
        s = self.entry("23:00", "off", leeway=30)
        self.m.set_schedules([s], MON_NOON)
        self.skip()
        same = json.loads(json.dumps(self.stored()))
        self.m.set_schedules([same], MON_NOON)
        self.assertEqual(self.stored()["skip"], "2026-11-30")
        self.m.set_schedules([{**same, "leeway": 15}], MON_NOON)
        self.assertNotIn("skip", self.stored())
        self.m.set_schedules([self.entry("23:00", "off", leeway=0)], MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_the_action_can_change_under_a_skip(self):
        self.m.set_schedules([self.entry("23:00", "off", leeway=30)], MON_NOON)
        self.skip()
        self.m.set_schedules([{**self.stored(), "action": "on"}], MON_NOON)
        self.assertEqual(self.stored()["skip"], "2026-11-30")

    def test_the_window_finds_the_entry_by_its_leeway_too(self):
        a, b = self.entry("23:00", "off", leeway=15), self.entry("23:00", "off", leeway=30)
        self.put(a, b)
        self.assertEqual(self.m.skip_next_schedule(5, json.loads(json.dumps(b)), MON_NOON), {"skip": "2026-11-30"})
        self.assertNotIn("skip", self.stored(0))
        self.assertEqual(self.stored(1)["skip"], "2026-11-30")


class Saving(Base):
    def test_only_the_offered_values_are_accepted(self):
        for good in (None, 0, 5, 15, 30, 60):
            self.m.set_schedules([{**self.entry(leeway=0), "leeway": good}], MON_NOON)
        for bad in (1, 10, 45, 90, -15, "15", True, False, 15.0, [], {}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.m.set_schedules([{**self.entry(leeway=0), "leeway": bad}], MON_NOON)

    def test_the_message_says_what_to_choose(self):
        with self.assertRaises(ValueError) as e:
            self.m.set_schedules([{**self.entry(leeway=0), "leeway": 10}], MON_NOON)
        self.assertEqual(str(e.exception), "Choose exactly, or up to 5, 15, 30 or 60 minutes later")

    def test_the_field_is_kept_only_when_it_is_set(self):
        self.m.set_schedules([self.entry(leeway=15), self.entry("22:00", leeway=0), {**self.entry("21:00", leeway=0), "leeway": 0}], MON_NOON)
        got = {s["time"]: s for s in self.m.config.data["schedules"]}
        self.assertEqual(got["23:00"]["leeway"], 15)
        self.assertNotIn("leeway", got["22:00"])
        self.assertNotIn("leeway", got["21:00"])

    def test_an_old_entry_is_saved_exactly_as_before(self):
        old = {"time": "23:00", "days": [0, 1, 2], "action": "preset:Cozy", "enabled": True}
        self.m.set_schedules([old], MON_NOON)
        self.assertEqual(self.stored(), old)
        self.m.set_schedules([json.loads(json.dumps(self.stored()))], MON_NOON)
        self.assertEqual(self.stored(), old)

    def test_a_refused_list_changes_nothing(self):
        self.m.set_schedules([self.entry(leeway=15)], MON_NOON)
        with self.assertRaises(ValueError):
            self.m.set_schedules([self.entry(leeway=15), {**self.entry(leeway=0), "leeway": 7}], MON_NOON)
        self.assertEqual(self.stored()["leeway"], 15)
        self.assertEqual(len(self.m.config.data["schedules"]), 1)

    def test_it_goes_with_every_kind_of_entry(self):
        items = [self.entry("23:00", "preset:Cozy", leeway=5, over=15), self.entry("07:00", "wake:30", leeway=15, then="Focus"),
                 self.entry("23:30", "off", leeway=30, lights="room"), self.entry("23:45", "sleep:30", leeway=60),
                 self.entry("sunset", "on", leeway=15, offset=-15), self.entry("20:00", "show", leeway=5, date="12-24")]
        self.m.set_schedules(items, MON_NOON)
        got = self.m.config.data["schedules"]
        self.assertEqual(sorted(s["leeway"] for s in got), [5, 5, 15, 15, 30, 60])
        self.assertEqual([s["leeway"] for s in got if s["action"].startswith("wake:")], [15])

    def test_the_list_keeps_its_order_by_the_set_times_not_the_shifted_ones(self):
        a, b = self.entry("22:00", "off", leeway=60), self.entry("22:20", "on", leeway=0)
        for order in ([a, b], [b, a]):
            self.m.set_schedules(order, MON_NOON)
            self.assertEqual([s["time"] for s in self.m.config.data["schedules"]], ["22:00", "22:20"])

    def test_it_is_saved_in_the_file_and_read_back(self):
        self.m.set_schedules([self.entry(leeway=30)], MON_NOON)
        self.m.config.save_now()
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["schedules"][0]["leeway"], 30)


class TodaysTime(Base):
    def test_the_window_text_says_today_at_the_shifted_time(self):
        s = self.entry("23:00", "off", leeway=30)
        k = self.shift(s, 30)
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), f"Today at 23:{k:02d}")

    def test_the_text_says_tomorrow_or_the_weekday_when_it_is_not_today(self):
        s = self.entry("23:00", "off", leeway=30, days=[1])
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), f"Tomorrow at 23:{self.shift(s, 31):02d}")
        s = self.entry("23:00", "off", leeway=30, days=[4])
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), f"Friday at 23:{self.shift(s, 34):02d}")

    def test_a_wake_up_says_when_it_starts_and_when_it_is_ready(self):
        s = self.entry("07:00", "wake:30", leeway=15)
        k = self.shift(s, 30)
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), f"Today at 06:{30 + k:02d}, ready at 07:{k:02d}")

    def test_a_date_entry_says_its_day(self):
        s = self.entry("20:00", "off", leeway=15, date="12-03")
        self.assertEqual(self.m.schedule_today_text(s, MON_NOON), f"Thursday at 20:{self.shift(s, 33):02d}")

    def test_no_leeway_no_text(self):
        self.assertEqual(self.m.schedule_today_text(self.entry(leeway=0), MON_NOON), "")

    def test_the_texts_follow_the_list_and_a_damaged_entry_has_none(self):
        self.put(self.entry("22:00", leeway=15), self.entry("23:00", leeway=0), {"time": "xx", "leeway": 15, "days": "bad"})
        got = self.m.schedule_today_texts(MON_NOON)
        self.assertEqual(len(got), 3)
        self.assertTrue(got[0].startswith("Today at 22:"))
        self.assertEqual(got[1:], ["", ""])

    def test_the_same_text_after_a_restart(self):
        self.put(self.entry())
        before = self.m.schedule_today_texts(MON_NOON)
        self.reload()
        self.assertEqual(self.m.schedule_today_texts(MON_NOON), before)


class Overview(Base):
    def schedules(self, now=MON_NOON):
        found = [i for i in automatic_overview(self.m, now) if i["id"] == "schedules"]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_next_shows_the_shifted_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        self.assertEqual(self.schedules()["detail"], f"1 schedule. Next: All off at 23:{self.shift(s, 30):02d}.")

    def test_after_todays_moment_next_is_tomorrows_shifted_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        late = at(30, 23, 45, 0)
        self.assertEqual(self.schedules(late)["detail"], f"1 schedule. Next: All off at 23:{self.shift(s, 31):02d} tomorrow.")

    def test_an_entry_without_a_leeway_reads_as_before(self):
        self.put(self.entry("23:00", "off", leeway=0))
        self.assertEqual(self.schedules()["detail"], "1 schedule. Next: All off at 23:00.")

    def test_a_skipped_moment_is_named_with_its_shifted_time(self):
        a, b = self.entry("19:30", "preset:Cozy", leeway=15), self.entry("23:00", "off", leeway=0)
        self.put(a, b)
        self.skip(0)
        self.assertEqual(self.schedules()["detail"], f"2 schedules. Next: All off at 23:00. Skipping Cozy at 19:{30 + self.shift(a, 30)} today.")

    def test_a_wake_up_that_has_begun_is_still_next_until_its_shifted_time(self):
        s = self.entry("07:00", "wake:30", leeway=15)
        self.put(s)
        k = self.shift(s, 31)
        got = self.schedules(at(31, 6, 40 + k, 0))        # (past the shifted start 06:30+k, before the end 07:00+k)
        self.assertEqual(got["detail"], f"1 schedule. Next: Wake-up at 07:{k:02d}.")
        self.assertNotIn("skip", got)                      # (it has begun: nothing to skip)

    def test_the_skip_button_goes_with_the_shifted_next_one(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        self.assertEqual(self.schedules()["skip"]["label"], f"All off at 23:{self.shift(s, 30):02d}")

    def test_the_wake_up_line_says_the_leeway(self):
        self.put(self.entry("07:00", "wake:30", leeway=15))
        got = [i for i in automatic_overview(self.m, MON_NOON) if i["id"] == "wake_up"][0]
        self.assertIn("ready at 07:00 or up to 15 minutes later", got["detail"])
        self.put(self.entry("07:00", "wake:30", leeway=0))
        got = [i for i in automatic_overview(self.m, MON_NOON) if i["id"] == "wake_up"][0]
        self.assertIn("ready at 07:00.", got["detail"])


class OnThePhone(Base):
    def setUp(self):
        super().setUp()
        self.r = Remote(self.m, self.m.config, host="127.0.0.1")

    def tearDown(self):
        self.r.stop()
        with self.m.config.lock:
            self.m.config.closed = True
        super().tearDown()

    def test_the_note_says_the_shifted_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        note = self.r._schedule_note(NIGHT)[0]
        self.assertEqual((note["id"], note["text"], note["action"]), ("skip", f"All off at 23:{self.shift(s, 30):02d}", "Skip the next one"))

    def test_an_entry_whose_shifted_time_is_more_than_two_hours_off_is_no_note(self):
        s = self.entry("00:00", "off", leeway=60)
        self.put(s)
        self.assertEqual(self.r._schedule_note(datetime.datetime(2026, 11, 30, 21, 0)), [])

    def test_the_shifted_moment_can_push_it_out_of_the_two_hours(self):
        s = self.entry("23:50", "off", leeway=60)           # (23:50 to 23:59: just over two hours from 21:45)
        self.put(s)
        self.assertEqual(self.r._schedule_note(datetime.datetime(2026, 11, 30, 21, 45)), [])
        self.assertEqual(len(self.r._schedule_note(datetime.datetime(2026, 11, 30, 22, 0))), 1)

    def test_a_skipped_one_says_so_with_the_shifted_time(self):
        s = self.entry("23:00", "off", leeway=30)
        self.put(s)
        self.skip(now=NIGHT)
        note = self.r._schedule_note(NIGHT)[0]
        self.assertEqual((note["id"], note["text"]), ("unskip", f"Skipping All off at 23:{self.shift(s, 30):02d}"))

    def test_a_wake_up_that_has_begun_has_nothing_to_skip(self):
        s = self.entry("07:00", "wake:30", leeway=15)
        self.put(s)
        k = self.shift(s, 31)
        note = self.r._schedule_note(at(31, 6, 40 + k, 0))[0]
        self.assertEqual((note["id"], note["action"]), ("next", ""))
        self.assertEqual(note["text"], f"Wake-up at 07:{k:02d}")


class TheWindow(unittest.TestCase):
    """The window's source: the choice, its words and name, today's time, the style and the sample data."""

    @classmethod
    def setUpClass(cls):
        read = lambda name: (UI / name).read_text("utf-8")
        cls.setup, cls.mock, cls.css = read("setup.js"), read("mock.js"), read("style.css")
        cls.api = (UI.parent / "api.py").read_text("utf-8")
        cls.config = (UI.parent / "config.py").read_text("utf-8")

    def test_the_labels(self):
        for text in ('[0, "Exactly"]', '[5, "Up to 5 min later"]', '[15, "Up to 15 min later"]',
                     '[30, "Up to 30 min later"]', '[60, "Up to 60 min later"]'):
            self.assertIn(text, self.setup)

    def test_the_select_has_an_accessible_name_and_a_class(self):
        self.assertIn('class: "sched-leeway", "aria-label": "How exact the time is"', self.setup)

    def test_the_choice_is_saved_and_none_is_not_kept(self):
        self.assertIn("if (+e.target.value) s.leeway = +e.target.value; else delete s.leeway; save();", self.setup)
        self.assertIn("selected: v === (s.leeway || 0)", self.setup)

    def test_the_status_line_shows_todays_time_from_the_server(self):
        self.assertIn("(S.data.scheduleToday || [])[i]", self.setup)
        self.assertIn("leewayStatus(s, i) ? h(\"p\", { class: \"muted sched-status sched-leeway-status\"", self.setup)
        self.assertIn("up to ${s.leeway} minutes after the time above", self.setup)
        self.assertIn("d.schedules, d.scheduleToday,", self.setup)        # (the window draws again when today's time changes)

    def test_the_server_sends_it(self):
        self.assertIn('"scheduleToday": self._m.schedule_today_texts()', self.api)

    def test_a_changed_action_keeps_the_leeway_and_skip_sends_it_along(self):
        self.assertNotIn("delete s.leeway; // action", self.setup)
        self.assertIn("const sameEntry = s => { const { skip, ran, ...rest } = s; return rest; };", self.setup)

    def test_the_row_still_wraps(self):
        self.assertIn(".sched-leeway { flex: 0 1 auto; min-width: 0; max-width: 100%; }", self.css)
        self.assertIn(".sched-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }", self.css)

    def test_the_select_sits_on_the_second_line_before_the_skip_button(self):
        second = self.setup.split('h("select", { class: "sched-kind"', 1)[1]
        self.assertLess(second.index("sched-leeway"), second.index("sched-skip"))
        self.assertLess(second.index("dayChips(s)"), second.index("sched-leeway"))

    def test_the_sample_data_has_an_entry_with_one(self):
        self.assertIn("leeway: 15", self.mock)
        self.assertIn("get scheduleToday()", self.mock)

    def test_the_file_says_what_the_field_is(self):
        self.assertIn('optional "leeway": 5 | 15 | 30 | 60', self.config)

    def test_the_choices_in_the_window_are_the_ones_the_server_takes(self):
        self.assertEqual(DeviceManager.LEEWAY_CHOICES, (5, 15, 30, 60))


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
