"""Skip the next one: an entry's next moment doesn't run, then it is normal again by itself.

The skip is the day the entry is due ("skip": "2026-12-01") kept on the entry, so a restart keeps it;
a day that has passed is dropped; an entry whose time or days were edited loses it; a paused entry can't
have one; an entry for one date is paused instead; wake-ups that start the evening before and entries just
after midnight skip the right night; sun times work; the window finds the entry again when the list changed
between drawing it and the click; "What's switched on" says what really is next; and the window has the
buttons and words. No real devices and no real clock: every time here is a fixed date and time (Monday
30 November 2026 is the first day), and nothing is started."""
import datetime
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview

UI = Path(__file__).parent.parent / "glowstage" / "ui"
EVERY = list(range(7))
MON_NOON = datetime.datetime(2026, 11, 30, 12, 0)       # (a Monday)


def at(day, hh, mm, ss=10):
    """Day `day` of 2026-11 (30 = Monday), or of 2026-12 beyond that: 31 is 1 December."""
    return datetime.datetime(2026, 11, 30, hh, mm, ss) + datetime.timedelta(days=day - 30)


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

    def entry(self, time="23:00", action="off", **more):
        return {"time": time, "days": list(EVERY), "action": action, "enabled": True, **more}

    def put(self, *items):
        self.m.config.data["schedules"] = list(items)

    def stored(self, index=0):
        return self.m.config.data["schedules"][index]

    def window_copy(self, index=0):
        """The entry as the window has it: a copy of what is stored."""
        return json.loads(json.dumps(self.stored(index)))

    def skip(self, index=0, now=MON_NOON):
        return self.m.skip_next_schedule(index, self.window_copy(index), now)

    def due(self, now):
        return [s["action"] for s in self.m.due_schedules(now, self.fired)]

    def reload(self):
        """A restart: the settings are written out and read back by a new manager."""
        self.m.config.save_now()
        self.m._stop.set()
        self.m = DeviceManager(Config(self.path))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fired = {}


class SkipOne(Base):
    def test_the_skipped_moment_does_not_run_and_the_next_one_does(self):
        self.put(self.entry())
        self.assertEqual(self.skip(), {"skip": "2026-11-30"})
        self.assertEqual(self.due(at(30, 23, 0)), [])
        self.assertEqual(self.due(at(1 + 30, 23, 0)), ["off"])        # (Tuesday: normal again by itself)
        self.assertNotIn("skip", self.stored())

    def test_the_log_says_so_in_one_line(self):
        self.put(self.entry())
        self.skip()
        with self.assertLogs("glowstage.manager", level="INFO") as got:
            self.due(at(30, 23, 0))
            self.due(at(30, 23, 0, 40))                          # (the next round, 30 seconds later: nothing more)
        lines = [r.getMessage() for r in got.records if "Schedule" in r.getMessage()]
        self.assertEqual(lines, ["Schedule 23:00 skipped: skipped by you"])

    def test_run_schedules_runs_nothing_for_it(self):
        self.put(self.entry())
        self.skip()
        with mock.patch.object(self.m, "run_action") as run:
            self.m.run_schedules(at(30, 23, 0), self.fired)
            run.assert_not_called()
            self.m.run_schedules(at(31, 23, 0), self.fired)
            run.assert_called_once_with("off")

    def test_after_the_time_the_skip_is_for_tomorrow(self):
        self.put(self.entry())
        self.assertEqual(self.skip(now=at(30, 23, 30)), {"skip": "2026-12-01"})
        self.assertEqual(self.due(at(31, 23, 0)), [])
        self.assertEqual(self.due(at(32, 23, 0)), ["off"])

    def test_only_one_entry_is_skipped(self):
        self.put(self.entry("23:00", "off"), self.entry("23:00", "preset:Cozy"))
        self.skip(1)
        self.assertEqual(self.due(at(30, 23, 0)), ["off"])

    def test_the_days_an_entry_runs_on_decide_the_day(self):
        self.put(self.entry(days=[4]))       # (Fridays)
        self.assertEqual(self.skip(), {"skip": "2026-12-04"})
        self.assertEqual(self.due(at(34, 23, 0)), [])
        self.assertEqual(self.due(at(41, 23, 0)), ["off"])

    def test_skipping_twice_is_the_same_skip_and_undo_takes_it_back(self):
        self.put(self.entry())
        self.skip()
        self.assertEqual(self.skip(), {"skip": "2026-11-30"})
        self.m.unskip_schedule(0, self.window_copy())
        self.assertNotIn("skip", self.stored())
        self.assertEqual(self.due(at(30, 23, 0)), ["off"])
        self.m.unskip_schedule(0, self.window_copy())        # (nothing to undo: no harm)

    def test_a_restart_keeps_the_skip(self):
        self.put(self.entry())
        self.skip()
        self.reload()
        self.assertEqual(self.stored()["skip"], "2026-11-30")
        self.assertEqual(self.due(at(30, 23, 0)), [])
        self.assertEqual(self.due(at(31, 23, 0)), ["off"])

    def test_a_pc_that_slept_through_the_time_keeps_it_for_that_day_only(self):
        self.put(self.entry())
        self.skip()
        self.assertEqual(self.due(at(30, 23, 30)), [])         # (missed by more than two minutes: nothing to skip, nothing runs)
        self.assertEqual(self.stored()["skip"], "2026-11-30")
        self.assertEqual(self.due(at(31, 8, 0)), [])
        self.assertNotIn("skip", self.stored())                # (a new day: the old skip is gone)
        self.assertEqual(self.due(at(31, 23, 0)), ["off"])

    def test_it_skips_the_entry_and_not_its_action_or_lights(self):
        self.put(self.entry(action="on", lights="room"))
        self.skip()
        self.assertEqual(self.stored()["lights"], "room")


class Refused(Base):
    def test_a_paused_entry_can_not_be_skipped(self):
        self.put(self.entry(enabled=False))
        with self.assertRaises(ValueError) as e:
            self.skip()
        self.assertIn("switched off", str(e.exception))
        self.assertNotIn("skip", self.stored())

    def test_an_entry_that_never_comes_has_nothing_to_skip(self):
        self.m.sun_times = lambda day: ("", "")
        self.put(self.entry("sunset", offset=0))
        with self.assertRaises(ValueError):
            self.skip()

    def test_pausing_an_entry_drops_its_skip(self):
        self.put(self.entry())
        self.skip()
        items = [{**self.window_copy(), "enabled": False}]
        self.m.set_schedules(items, now=MON_NOON)
        self.assertNotIn("skip", self.stored())
        self.m.set_schedules([{**items[0], "enabled": True}], now=MON_NOON)       # (and switching it on again doesn't bring it back)
        self.assertNotIn("skip", self.stored())


class KeptOrDropped(Base):
    def test_saving_the_list_again_keeps_the_skip(self):
        self.put(self.entry(), self.entry("07:00", "on"))
        self.skip(0)
        self.m.set_schedules([self.window_copy(0), self.window_copy(1)], now=MON_NOON)
        self.assertEqual([(s["time"], s.get("skip")) for s in self.m.config.data["schedules"]],
                         [("07:00", None), ("23:00", "2026-11-30")])

    def test_another_entry_changing_does_not_touch_it(self):
        self.put(self.entry("22:00", "off"), self.entry("23:00", "preset:Cozy"))
        self.skip(1)
        mine = self.window_copy(1)
        self.m.set_schedules([{**self.window_copy(0), "time": "21:00"}, mine], now=MON_NOON)
        self.assertEqual([s["time"] for s in self.m.config.data["schedules"]], ["21:00", "23:00"])
        self.assertEqual(self.stored(1)["skip"], "2026-11-30")

    def test_editing_the_time_drops_it(self):
        self.put(self.entry())
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "time": "23:30"}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_editing_the_days_drops_it(self):
        self.put(self.entry())
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "days": [0, 1, 2]}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_editing_the_sun_offset_drops_it(self):
        self.put(self.entry("sunset", offset=-30))
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "offset": -15}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_making_it_a_date_entry_drops_it(self):
        self.put(self.entry())
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "date": "12-24"}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_changing_a_wake_up_length_drops_it(self):
        self.put(self.entry("07:00", "wake:30"))
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "action": "wake:45"}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_changing_what_it_does_keeps_it(self):
        self.put(self.entry())
        self.skip()
        self.m.set_schedules([{**self.window_copy(), "action": "preset:Cozy"}], now=MON_NOON)
        self.assertEqual(self.stored()["skip"], "2026-11-30")

    def test_a_skip_the_window_makes_up_is_not_believed(self):
        self.put(self.entry())
        self.m.set_schedules([{**self.window_copy(), "skip": "2026-11-30"}], now=MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_a_skip_in_the_past_is_dropped(self):
        self.put(self.entry())
        self.skip()
        self.m.set_schedules([self.window_copy()], now=at(31, 9, 0))        # (a day later)
        self.assertNotIn("skip", self.stored())

    def test_the_scheduler_drops_a_stale_one_by_itself(self):
        self.put(self.entry(skip="2026-11-20"))
        self.due(MON_NOON)
        self.assertNotIn("skip", self.stored())

    def test_a_skip_that_is_not_a_day_is_dropped(self):
        for bad in ("banana", "2026-13-45", "", 5, None, ["2026-12-01"], "12-01", "2026-12-1"):
            with self.subTest(bad=bad):
                self.put(self.entry(skip=bad))
                self.m.set_schedules([self.window_copy()], now=MON_NOON)
                self.assertNotIn("skip", self.stored())
                self.assertEqual(self.due(MON_NOON), [])           # (and nothing breaks while it is there)

    def test_the_file_holds_a_plain_text_day(self):
        self.put(self.entry())
        self.skip()
        self.m.config.save_now()
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["schedules"][0]["skip"], "2026-11-30")


class Wakes(Base):
    def test_a_wake_up_that_starts_early_skips_its_own_day(self):
        self.put(self.entry("07:00", "wake:30"))
        self.assertEqual(self.skip(now=at(30, 6, 45)), {"skip": "2026-12-01"})       # (today's started at 06:30: the next is tomorrow's)
        self.assertEqual(self.due(at(31, 6, 29)), [])
        self.assertEqual(self.due(at(31, 6, 30)), [])        # (skipped)
        self.assertEqual(self.due(at(32, 6, 30)), ["wake:30"])

    def test_a_wake_up_that_has_not_started_yet_skips_today(self):
        self.put(self.entry("07:00", "wake:30"))
        self.assertEqual(self.skip(now=at(30, 5, 0)), {"skip": "2026-11-30"})
        self.assertEqual(self.due(at(30, 6, 30)), [])
        self.assertEqual(self.due(at(31, 6, 30)), ["wake:30"])

    def test_a_wake_up_after_midnight_starts_the_evening_before_and_skips_that(self):
        self.put(self.entry("00:10", "wake:30"))                 # (starts 23:40 the evening before)
        self.assertEqual(self.skip(), {"skip": "2026-12-01"})    # (the entry is due on Tuesday, it starts Monday evening)
        self.assertEqual(self.due(at(30, 23, 40)), [])
        self.assertEqual(self.due(at(31, 0, 10, 20)), [])        # (not run again just after midnight either)
        self.assertEqual(self.due(at(31, 23, 40)), ["wake:30"])  # (the evening before Wednesday's: normal again)

    def test_without_a_skip_that_same_wake_up_runs(self):
        self.put(self.entry("00:10", "wake:30"))
        self.assertEqual(self.due(at(30, 23, 40)), ["wake:30"])

    def test_an_entry_just_after_midnight_skips_the_next_night(self):
        self.put(self.entry("00:30", "off"))
        self.assertEqual(self.skip(now=at(30, 23, 50)), {"skip": "2026-12-01"})
        self.assertEqual(self.due(at(31, 0, 30)), [])
        self.assertEqual(self.due(at(32, 0, 30)), ["off"])

    def test_an_entry_just_after_midnight_skipped_a_little_before(self):
        self.put(self.entry("00:30", "off"))
        self.assertEqual(self.skip(now=at(31, 0, 10)), {"skip": "2026-12-01"})
        self.assertEqual(self.due(at(31, 0, 30)), [])

    def test_a_wake_up_on_some_days_only(self):
        self.put(self.entry("07:00", "wake:30", days=[0, 1, 2, 3, 4]))      # (workdays)
        self.assertEqual(self.skip(now=at(34, 12, 0)), {"skip": "2026-12-07"})      # (Friday noon: the next is Monday)
        self.assertEqual(self.due(at(37, 6, 30)), [])


class SunTimes(Base):
    def test_a_sunset_entry_skips_that_days_sunset(self):
        self.put(self.entry("sunset", "preset:Cozy", offset=-30))      # (17:30 - 30 min = 17:00)
        self.assertEqual(self.skip(), {"skip": "2026-11-30"})
        self.assertEqual(self.due(at(30, 16, 59)), [])
        self.assertEqual(self.due(at(30, 17, 0)), [])
        self.assertEqual(self.due(at(31, 17, 0)), ["preset:Cozy"])

    def test_a_day_without_a_sun_time_is_not_the_next_one(self):
        self.m.sun_times = lambda day: ("", "") if day.date() == datetime.date(2026, 12, 1) else ("07:00", "17:30")
        self.put(self.entry("sunset", offset=0))
        self.assertEqual(self.skip(now=at(30, 18, 0)), {"skip": "2026-12-02"})
        self.assertEqual(self.due(at(32, 17, 30)), [])

    def test_a_sunrise_wake_up_starts_early_from_the_sun(self):
        self.put(self.entry("sunrise", "wake:30", offset=0))           # (07:00, starts 06:30)
        self.assertEqual(self.skip(now=at(30, 6, 45)), {"skip": "2026-12-01"})
        self.assertEqual(self.due(at(31, 6, 30)), [])


class DateEntries(Base):
    def test_a_date_every_year_skips_this_years_and_runs_next_years(self):
        self.put(self.entry("08:00", "preset:Cozy", date="12-24"))
        self.assertEqual(self.skip(now=at(30, 12, 0)), {"skip": "2026-12-24"})
        self.assertEqual(self.due(datetime.datetime(2026, 12, 24, 8, 0, 10)), [])
        self.assertEqual(self.due(datetime.datetime(2027, 12, 24, 8, 0, 10)), ["preset:Cozy"])

    def test_the_day_after_the_date_has_passed_it_is_a_year_away(self):
        self.put(self.entry("08:00", "on", date="12-24"))
        self.assertEqual(self.skip(now=datetime.datetime(2026, 12, 24, 9, 0)), {"skip": "2027-12-24"})

    def test_a_once_entry_is_paused_instead(self):
        self.put(self.entry("08:00", "on", date="2026-12-24"))
        self.assertEqual(self.skip(), {"paused": True})
        self.assertFalse(self.stored()["enabled"])
        self.assertNotIn("skip", self.stored())
        self.assertEqual(self.due(datetime.datetime(2026, 12, 24, 8, 0, 10)), [])
        with self.assertRaises(ValueError):                       # (and paused ones can't be skipped)
            self.skip()

    def test_a_once_entry_that_has_run_has_nothing_to_skip(self):
        self.put(self.entry("08:00", "on", date="2026-11-20", ran="2026-11-20"))
        with self.assertRaises(ValueError):
            self.skip()

    def test_a_once_entry_never_keeps_a_skip(self):
        self.put(self.entry("08:00", "on", date="2026-12-24", skip="2026-12-24"))
        self.m.set_schedules([self.window_copy()], now=MON_NOON)
        self.assertNotIn("skip", self.stored())


class FindingTheEntry(Base):
    """The window sends the position and the entry as it drew it; the list may have changed since."""

    def setUp(self):
        super().setUp()
        log = logging.getLogger("glowstage.api")        # (a refused call is logged as a warning: not in the test output)
        was = log.level
        log.setLevel(logging.CRITICAL)
        self.addCleanup(log.setLevel, was)

    def api(self):
        return Api(SimpleNamespace(manager=self.m))

    def skipped(self):
        return [s["time"] for s in self.m.config.data["schedules"] if isinstance(s, dict) and s.get("skip")]

    def test_the_position_and_the_entry_agree(self):
        a, b = self.entry("22:00"), self.entry("23:00", "preset:Cozy")
        self.put(a, b)
        answer = self.api().skip_next_schedule(1, dict(b))
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(self.skipped(), ["23:00"])

    def test_the_list_changed_and_the_entry_moved(self):
        a, b = self.entry("22:00"), self.entry("23:00", "preset:Cozy")
        self.put(a, b)
        drawn = dict(b)                                  # (the window drew b at position 1)
        self.put(b, a)                                   # (then another place saved the list the other way round)
        self.assertTrue(self.api().skip_next_schedule(1, drawn)["ok"])
        self.assertEqual(self.skipped(), ["23:00"])      # (it is b that is skipped, not whatever sits at position 1)

    def test_the_list_shrank_so_the_position_is_gone(self):
        a, b = self.entry("22:00"), self.entry("23:00", "preset:Cozy")
        self.put(a, b)
        drawn = dict(b)
        self.put(b)
        self.assertTrue(self.api().skip_next_schedule(1, drawn)["ok"])
        self.assertEqual(self.skipped(), ["23:00"])

    def test_the_entry_is_gone_so_nothing_is_skipped(self):
        a, b = self.entry("22:00"), self.entry("23:00", "preset:Cozy")
        self.put(a, b)
        drawn = dict(b)
        self.put(a)
        answer = self.api().skip_next_schedule(1, drawn)
        self.assertFalse(answer["ok"])
        self.assertIn("changed", answer["error"])
        self.assertEqual(self.skipped(), [])

    def test_the_entry_was_edited_so_nothing_is_skipped(self):
        a = self.entry("22:00")
        self.put(a)
        drawn = dict(a)
        self.put(self.entry("22:30"))
        self.assertFalse(self.api().skip_next_schedule(0, drawn)["ok"])
        self.assertEqual(self.skipped(), [])

    def test_two_that_look_the_same_are_not_guessed(self):
        self.put(self.entry("22:00"), self.entry("22:00"))
        drawn = self.entry("22:00")
        self.assertTrue(self.api().skip_next_schedule(1, drawn)["ok"])        # (the position still fits: that one)
        self.assertEqual([bool(s.get("skip")) for s in self.m.config.data["schedules"]], [False, True])
        self.assertFalse(self.api().skip_next_schedule(5, drawn)["ok"])       # (the position doesn't fit and two match: nothing)
        self.assertEqual([bool(s.get("skip")) for s in self.m.config.data["schedules"]], [False, True])

    def test_undo_finds_the_entry_the_same_way(self):
        a, b = self.entry("22:00"), self.entry("23:00", "preset:Cozy")
        self.put(a, b)
        api = self.api()
        api.skip_next_schedule(1, dict(b))
        drawn = dict(b)
        self.put(*self.m.config.data["schedules"][::-1])
        self.assertTrue(api.unskip_schedule(1, drawn)["ok"])
        self.assertEqual(self.skipped(), [])

    def test_a_paused_entry_is_an_error_in_plain_words(self):
        self.put(self.entry(enabled=False))
        answer = self.api().skip_next_schedule(0, self.window_copy())
        self.assertFalse(answer["ok"])
        self.assertIn("Switch it on", answer["error"])

    def test_odd_input_is_refused_and_changes_nothing(self):
        self.put(self.entry())
        for index, drawn in ((None, None), (0, "x"), (0, []), (0, {"time": []}), (0, {"days": 5}), ("0", {"days": [[1]]})):
            with self.subTest(index=index, drawn=drawn):
                answer = self.api().skip_next_schedule(index, drawn)
                self.assertFalse(answer["ok"], answer)
                self.assertIsInstance(answer["error"], str)
                self.assertEqual(self.skipped(), [])

    def test_damaged_entries_in_the_file_do_not_stop_it(self):
        self.put("junk", {"time": "23:00"}, self.entry("22:00"))
        self.assertTrue(self.api().skip_next_schedule(2, self.entry("22:00"))["ok"])
        self.assertEqual(self.skipped(), ["22:00"])


class Overview(Base):
    def setUp(self):
        super().setUp()
        self.put(self.entry("19:30", "preset:Cozy"), self.entry("23:00", "off"))

    def schedules(self, now=MON_NOON):
        found = [i for i in automatic_overview(self.m, now) if i["id"] == "schedules"]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_nothing_skipped_reads_as_before(self):
        self.assertEqual(self.schedules()["detail"], "2 schedules. Next: Cozy at 19:30.")
        self.assertNotIn("Skipping", self.schedules()["detail"])

    def test_the_next_real_one_is_named_and_the_skipped_one_too(self):
        self.skip(0)
        got = self.schedules()
        self.assertEqual(got["detail"], "2 schedules. Next: All off at 23:00. Skipping Cozy at 19:30 today.")

    def test_a_skipped_one_says_tomorrow_when_it_is(self):
        self.skip(1, now=at(30, 23, 30, 0))
        got = self.schedules(at(30, 23, 30, 0))
        self.assertEqual(got["detail"], "2 schedules. Next: Cozy at 19:30 tomorrow. Skipping All off at 23:00 tomorrow.")

    def test_everything_skipped_moves_on_to_tomorrow(self):
        self.skip(0)
        self.skip(1)
        self.assertEqual(self.schedules()["detail"], "2 schedules. Next: Cozy at 19:30 tomorrow. Skipping Cozy at 19:30 today (and 1 more).")

    def test_once_it_has_passed_it_is_not_mentioned(self):
        self.skip(0)
        got = self.schedules(at(30, 20, 0, 0))              # (19:30 is over: the skip is for a moment that is gone)
        self.assertEqual(got["detail"], "2 schedules. Next: All off at 23:00.")
        self.assertEqual(self.schedules(at(31, 8, 0, 0))["detail"], "2 schedules. Next: Cozy at 19:30.")

    def test_the_item_offers_a_skip_for_the_next_real_one(self):
        got = self.schedules()
        self.assertEqual(got["skip"]["index"], 0)
        self.assertEqual(got["skip"]["label"], "Cozy at 19:30")
        self.assertEqual(got["skip"]["entry"]["action"], "preset:Cozy")
        self.skip(0)
        again = self.schedules()["skip"]
        self.assertEqual((again["index"], again["label"]), (1, "All off at 23:00"))

    def test_the_offer_keeps_to_the_item_that_has_one(self):
        self.assertEqual(sorted(self.schedules()), ["detail", "go", "id", "off", "skip", "title"])

    def test_an_entry_for_one_date_gets_no_skip_button(self):
        self.put(self.entry("19:30", "preset:Cozy", date="2026-12-05"))
        got = self.schedules()
        self.assertIn("Next: Cozy at 19:30 on Saturday.", got["detail"])
        self.assertNotIn("skip", got)

    def test_a_date_every_year_shows_in_next_on_its_day(self):
        self.put(self.entry("19:30", "preset:Cozy", date="12-24"))
        self.assertIn("Next: Cozy at 19:30 on Thursday.", self.schedules()["detail"])

    def test_a_paused_one_is_not_counted_or_named(self):
        self.stored(0)["enabled"] = False
        self.stored(0)["skip"] = "2026-11-30"
        self.assertEqual(self.schedules()["detail"], "1 schedule. Next: All off at 23:00.")

    def test_a_wake_up_that_is_under_way_is_still_next(self):
        self.put(self.entry("07:00", "wake:30"))
        self.assertIn("Next: Wake-up at 07:00.", self.schedules(at(30, 6, 45, 0))["detail"].replace("2 schedules", ""))


class TheWindow(unittest.TestCase):
    """The window's source: the buttons, the words, and the calls they make."""

    @classmethod
    def setUpClass(cls):
        read = lambda name: (UI / name).read_text("utf-8")
        cls.setup, cls.app, cls.mock, cls.css = read("setup.js"), read("app.js"), read("mock.js"), read("style.css")
        cls.api = (UI.parent / "api.py").read_text("utf-8")

    def test_the_row_has_the_button_and_its_undo(self):
        for text in ('"Skip the next one"', '"Undo skip"', "`Skips ${skipWhen(s)}.`", '"skip_next_schedule"', '"unskip_schedule"'):
            self.assertIn(text, self.setup)

    def test_the_row_sends_the_position_and_the_entry(self):
        self.assertIn("callRaw(method, i, sameEntry(s))", self.setup)

    def test_no_button_for_a_paused_or_one_time_entry(self):
        self.assertIn("const canSkip = s => s.enabled !== false && !s.ran && !(hasDate(s) && String(s.date).length === 10);", self.setup)
        self.assertIn("canSkip(s) ? (skipWhen(s)", self.setup)

    def test_a_changed_date_forgets_the_skip(self):
        self.assertIn("delete s.ran; delete s.skip; save();", self.setup)

    def test_the_words_for_the_day(self):
        for text in ('"today"', '"tomorrow"', '"on " + DAY_NAMES['):
            self.assertIn(text, self.setup)

    def test_what_is_switched_on_has_the_button_for_the_next_one(self):
        self.assertIn("skip.hidden = entry.off || !it().skip;", self.app)
        self.assertIn('"skip_next_schedule", it.skip.index, it.skip.entry', self.app)
        self.assertIn("Skip the next one", self.app)
        self.assertIn("automatic-buttons", self.css)

    def test_the_sample_data_shows_one_skipped_entry_and_answers_the_calls(self):
        self.assertIn('action: "preset:Late night", enabled: true, skip: mockDay(1)', self.mock)
        self.assertIn("skip_next_schedule:", self.mock)
        self.assertIn("unskip_schedule:", self.mock)
        self.assertIn("Skipping ${name(skipped[0])}", self.mock)

    def test_the_calls_exist_in_the_api(self):
        self.assertIn("def skip_next_schedule(self, index, entry):", self.api)
        self.assertIn("def unskip_schedule(self, index, entry):", self.api)

    def test_the_button_has_its_place_in_the_style(self):
        self.assertIn(".sched-skip", self.css)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
