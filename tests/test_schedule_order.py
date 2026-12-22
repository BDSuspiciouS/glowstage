"""Setup → Schedule reads like a day: the times stand in order of time of day (a sunrise or sunset at its time today), then
the times for a date, then what is switched off or over; the order holds while you look at it; every switch, Remove and
Skip hits its own entry although the shown order differs from the saved one; and the entry that runs next says so, only
when that is certain. The code is cut out of glowstage/ui/setup.js and run with Node (tests/schedule_order_runner.js).
The clock and the sun times are handed in: nothing depends on the real time."""

import datetime
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from glowstage import upcoming
from glowstage.config import Config
from glowstage.manager import DeviceManager

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "schedule_order_runner.js"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
EVERY = [0, 1, 2, 3, 4, 5, 6]
NOW = "2026-12-22T15:00:00"
SUN = {"sunrise": "08:45", "sunset": "16:30"}


def entry(time, action="off", **more):
    return {"time": time, "days": list(EVERY), "action": action, "enabled": True, **more}


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"now": NOW, **case}), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def page(schedules, steps=(), sun=SUN):
    return run({"data": {"schedules": schedules, "presets": [], "sun": sun, "groups": [], "revision": 1}, "steps": list(steps)})


MIXED = [entry("23:00"), entry("sunset", offset=-30), entry("07:00"), entry("21:30", enabled=False),
         entry("08:00", date="12-31"), entry("20:00", date="2026-12-24"), entry("09:00", date="03-01"),
         entry("06:30", date="2026-12-01", ran="2026-12-01"), entry("sunrise", offset=15), entry("01:00")]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheOrder(unittest.TestCase):
    def test_repeating_by_time_then_dates_by_date_then_off_and_over(self):
        self.assertEqual(page(MIXED)[0]["seen"], [
            "01:00", "07:00", "sunrise", "sunset", "23:00",
            "# On a date", "20:00", "08:00", "09:00",
            "# Switched off", "21:30", "> 1 that is over", "06:30"])

    def test_no_sun_today_counts_as_six_and_eighteen(self):
        items = [entry("18:30"), entry("sunset", offset=0), entry("17:30"), entry("06:30"), entry("sunrise", offset=0), entry("05:30")]
        self.assertEqual(page(items, sun={})[0]["seen"], ["05:30", "sunrise", "06:30", "17:30", "sunset", "18:30"])

    def test_the_same_time_keeps_the_order_of_the_list(self):
        items = [entry("22:00", "on"), entry("sunset", offset=0), entry("16:30")]
        self.assertEqual(page(items)[0]["seen"], ["sunset", "16:30", "22:00"])

    def test_one_or_two_switched_off_show_and_more_fold_away(self):
        two = [entry("08:00"), entry("07:00", enabled=False), entry("09:00", enabled=False)]
        self.assertEqual(page(two)[0]["seen"], ["08:00", "# Switched off", "07:00", "09:00"])
        three = two + [entry("10:00", enabled=False)]
        self.assertEqual(page(three)[0]["seen"], ["08:00", "> 3 switched off", "07:00", "09:00", "10:00"])

    def test_a_folded_away_problem_opens_the_fold(self):
        items = [entry("07:00", "wake:30", then="Gone", enabled=False), entry("08:00", enabled=False), entry("09:00", enabled=False)]
        self.assertEqual(page(items)[0]["seen"][0], "> 3 switched off (open)")

    def test_what_is_over_is_one_closed_line_that_says_when_one_did_not_run(self):
        items = [entry("07:00", date="2026-12-01"), entry("08:00", enabled=False, date="2026-12-02", ran="2026-12-02")]
        self.assertEqual(page(items)[0]["seen"], ["> 2 that are over 1 didn't run", "07:00", "08:00"])

    def test_the_rows_are_numbered_as_they_show(self):
        got = page([entry("23:00"), entry("sunset", offset=0)], steps=[["data", None, [entry("23:00"), entry("sunset", offset=0)]]])
        self.assertEqual(got[1]["names"], ["Schedule entry 1, sunset", "Schedule entry 2, 23:00"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheRightEntry(unittest.TestCase):
    """Saved order: 23:00, sunset, 07:00. Shown: 07:00, sunset, 23:00."""

    LIST = [entry("23:00", "on"), entry("sunset", offset=0), entry("07:00", "show")]

    def sent(self, step):
        got = page([dict(e) for e in self.LIST], [step])
        self.assertEqual(got[0]["seen"], ["07:00", "sunset", "23:00"])
        return got[1]["calls"][0]

    def test_switching_off(self):
        name, items = self.sent(["switch", "07:00", False])
        self.assertEqual(name, "set_schedules")
        self.assertEqual([(e["time"], e["enabled"]) for e in items], [("23:00", True), ("sunset", True), ("07:00", False)])

    def test_removing(self):
        _, items = self.sent(["remove", "07:00"])
        self.assertEqual([e["time"] for e in items], ["23:00", "sunset"])

    def test_changing_a_time(self):
        _, items = self.sent(["time", "23:00", "05:00"])
        self.assertEqual([e["time"] for e in items], ["05:00", "sunset", "07:00"])

    def test_skipping(self):
        name, index, sent = self.sent(["skip", "07:00"])
        self.assertEqual((name, index, sent["time"], sent["action"]), ("skip_next_schedule", 2, "07:00", "show"))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheOrderHolds(unittest.TestCase):
    LIST = [entry("07:00"), entry("12:00"), entry("22:00")]

    def test_a_changed_time_stays_put_until_you_leave(self):
        got = page(self.LIST, [["time", "07:00", "23:30"], ["leave"]])
        self.assertEqual(got[1]["seen"], ["23:30", "12:00", "22:00"])
        self.assertEqual(got[2]["seen"], ["12:00", "22:00", "23:30"])

    def test_switching_off_stays_put_until_you_leave(self):
        got = page(self.LIST, [["switch", "07:00", False], ["leave"]])
        self.assertEqual(got[1]["seen"], ["07:00", "12:00", "22:00"])
        self.assertEqual(got[2]["seen"], ["12:00", "22:00", "# Switched off", "07:00"])

    def test_a_new_time_puts_them_in_order_again_and_is_opened_and_focused(self):
        got = page(self.LIST, [["time", "07:00", "23:30"], ["add"]])
        self.assertEqual(got[2]["seen"], ["12:00", "22:00", "23:00", "23:30"])
        self.assertEqual(got[2]["open"], ["Schedule entry 3, 23:00"])
        self.assertEqual(len(got[2]["landed"]), 1)
        self.assertRegex(got[2]["landed"][0], r'data-fold="sched-t\d+"\] > summary')

    def test_leaving_the_tab_or_the_page_lets_go_of_the_order(self):
        self.assertIn('if (S.setupTab === "schedule" && id !== "schedule") { S.schedFirst = null; S.settingsSig = ""; }', SETUP)
        self.assertIn("if (page !== S.page) S.schedFirst = null;", APP)


def coming(items, index, at, **more):
    return {"kind": "schedule", "at": at, "index": index, "entry": items[index], "when": "", **more}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheNextMark(unittest.TestCase):
    ITEMS = [entry("23:00"), entry("17:00"), entry("07:00", "wake:30")]

    def marks(self, up, items=ITEMS):
        return run({"case": "marks", "data": {"schedules": items}, "upcoming": up})

    def test_today_on_the_first_that_still_runs(self):
        up = [coming(self.ITEMS, 1, "2026-12-22T17:00:00"), coming(self.ITEMS, 0, "2026-12-22T23:00:00")]
        self.assertEqual(self.marks(up), {"1": "Next · today 17:00"})

    def test_tomorrow_and_a_wake_up_says_it_starts(self):
        self.assertEqual(self.marks([coming(self.ITEMS, 2, "2026-12-23T06:30:00")]), {"2": "Next · starts tomorrow 06:30"})

    def test_a_skipped_one_a_past_one_and_other_kinds_are_passed_over(self):
        up = [{"kind": "night_limit", "at": "2026-12-22T15:30:00"}, coming(self.ITEMS, 0, "2026-12-22T14:00:00"),
              coming(self.ITEMS, 1, "2026-12-22T17:00:00", skipped=True), coming(self.ITEMS, 0, "2026-12-22T23:00:00")]
        self.assertEqual(self.marks(up), {"0": "Next · today 23:00"})

    def test_no_mark_when_the_list_no_longer_matches(self):
        up = [coming(self.ITEMS, 1, "2026-12-22T17:00:00"), coming(self.ITEMS, 0, "2026-12-22T23:00:00")]
        changed = [self.ITEMS[0], entry("18:00"), self.ITEMS[2]]
        self.assertEqual(self.marks(up, changed), {})          # (and not on the one after it either)
        self.assertEqual(self.marks([{**up[0], "index": 5}]), {})
        self.assertEqual(self.marks([]), {})

    def test_the_mark_comes_on_its_row_once_the_servers_list_is_in_and_goes_when_that_entry_changes(self):
        up = [coming(self.ITEMS, 1, "2026-12-22T17:00:00")]
        got = run({"data": {"schedules": self.ITEMS, "presets": [], "sun": SUN, "groups": [], "revision": 1}, "upcoming": up,
                   "steps": [["draw"], ["switch", "17:00", False]]})
        self.assertEqual(got[0]["marks"], ["", "", ""])          # (asked for, not answered yet)
        self.assertEqual(got[1]["seen"], ["07:00", "17:00", "23:00"])
        self.assertEqual(got[1]["marks"], ["", "Next · today 17:00", ""])
        self.assertEqual((got[1]["asked"], got[2]["marks"]), (1, ["", "", ""]))

    def test_the_mark_is_there_at_once_when_home_already_has_the_list(self):
        up = [coming(self.ITEMS, 1, "2026-12-22T17:00:00")]
        data = {"schedules": self.ITEMS, "presets": [], "sun": SUN, "groups": [], "revision": 7}
        got = run({"data": data, "upcoming": up, "known": True, "steps": [["draw"]]})
        self.assertEqual(got[0]["marks"], ["", "Next · today 17:00", ""])

    def test_the_servers_list_points_at_the_entry_in_the_saved_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            try:
                m.sun_times = lambda day: ("08:45", "16:30")
                now = datetime.datetime(2026, 12, 22, 15, 0)
                m.set_schedules([entry("23:00"), entry("sunset", offset=30), entry("07:00")], now=now)
                saved = json.loads(json.dumps(m.config.data["schedules"]))
                up = json.loads(json.dumps(upcoming.upcoming(m, now)))
                index = next(i for i, e in enumerate(saved) if e["time"] == "sunset")
                self.assertEqual(self.marks(up, saved), {str(index): "Next · today 17:00"})
            finally:
                m._stop.set()


class TheAddButton(unittest.TestCase):
    def test_one_button_above_the_list(self):
        body = SETUP[SETUP.index("function scheduleSection()"):SETUP.index("function partHead(")]
        self.assertEqual(body.count('"Add a time" }') + body.count('], "Add a time");'), 1)
        self.assertEqual(body.count('class: "form-actions sched-add"'), 1)
        self.assertLess(body.index("sched-add"), body.index("items.length ? list() : null"))
        self.assertIn(".sched-add {", CSS)


if __name__ == "__main__":
    unittest.main()
